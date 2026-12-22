"""Export module for MyWebIntelligence data export functionality.

This module provides the Export class for exporting research land data to various
formats including CSV, GEXF (graph exchange format), and ZIP archives. It supports
multiple export types for different data perspectives:

- Page exports: Expression-level data with metadata and SEO rank information
- Node exports: Domain-level aggregated data
- Media exports: Media links associated with expressions
- Tag exports: Hierarchical tag data in matrix or content format
- Corpus exports: Text corpora with Dublin Core metadata
- Pseudolink exports: Semantic similarity relationships at paragraph, page, and domain levels
- Graph exports: GEXF network graphs for visualization tools like Gephi

All exports support filtering by minimum relevance threshold and are optimized
for large-scale data analysis in digital humanities research.
"""

import csv
import datetime
import json
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
import unicodedata
from lxml import etree
from zipfile import ZipFile

import settings

from . import model
from . import body_links
from . import link_context
from .link_context import extract_all_links, extract_markdown_links


DEFAULT_LINK_PROFILE = 'citation'

# Which structural kinds belong to an exported network. `citation` is the
# default: body plus reference blocks — the links attributable to the text's
# author. Reference blocks stay IN: the ground truth counts them as citations
# (place group EDITORIAL, an older naming), and excluding them
# converts genuine citations into losses. Overridable via settings.link_profiles.
# Similarity methods carried by the pseudolinks export. 'verbatim' is the
# rigorously-identical-text pairing (decision D-2), kept separate from
# 'cosine' so repeated boilerplate cannot drown real proximities.
PSEUDOLINK_METHODS = ('nli', 'cosine', 'cosine_lsh', 'verbatim')

DEFAULT_LINK_PROFILES = {
    'citation': ('body', 'ref'),
    'citation+reco': ('body', 'ref', 'reco'),
    'all': None,
}


def _link_profiles() -> dict:
    return getattr(settings, 'link_profiles', None) or DEFAULT_LINK_PROFILES


class LinkProfileError(ValueError):
    """The link profile of an export does not exist or names an unknown kind."""


def profile_kinds(name: str) -> Optional[Sequence[str]]:
    """The link kinds that a profile keeps, or None when it keeps them all.

    Raises LinkProfileError for a profile that does not exist, and for one of
    `settings.link_profiles` that names anything else than a link kind: the
    names go into the SQL of the exports, and a mistyped one matches no link.
    """
    profiles = _link_profiles()
    if name not in profiles:
        raise LinkProfileError('Unknown link profile "%s" [%s]' % (name, ', '.join(profiles)))
    kinds = profiles[name]
    unknown = [str(kind) for kind in kinds or () if kind not in body_links.KINDS]
    if unknown:
        raise LinkProfileError(
            'Link profile "%s" of settings.link_profiles: unknown link kind(s) %s [%s]'
            % (name, ', '.join(unknown), ', '.join(body_links.KINDS)))
    return kinds


class Export:
    """Export class for generating various data export formats from land data.

    This class handles exporting research land data to multiple formats including
    CSV, GEXF (graph format), and ZIP archives with text corpora. It supports
    filtering by relevance threshold and includes specialized exports for pages,
    domains, media, tags, and semantic links.

    Attributes:
        gexf_ns: XML namespace mappings for GEXF format.
        type: Export type identifier (e.g., 'pagecsv', 'nodegexf').
        land: Land model instance for the export.
        relevance: Minimum relevance score threshold for filtering expressions.
    """
    gexf_ns = {None: 'http://www.gexf.net/1.2draft', 'viz': 'http://www.gexf.net/1.1draft/viz'}
    # Declared, not initialised: `land = None` made every `self.land.get_id()`
    # an error against an Optional the constructor always assigns anyway. The
    # declaration says what the attribute IS; __init__ says what it holds.
    type: str
    land: model.Land
    relevance: int

    def __init__(self, export_type: str, land: model.Land, minimum_relevance: int,
                 fullhtml: bool = False, link_profile: str = DEFAULT_LINK_PROFILE,
                 method=None, resolve_twins: bool = False,
                 ids: Optional[List[int]] = None):
        """Initialize an Export instance with specified parameters.

        Args:
            export_type: The format type for export (e.g., 'pagecsv', 'gexf', 'corpus').
            land: The Land model instance representing the research project.
            minimum_relevance: Minimum relevance score threshold for including expressions.
            fullhtml: When True (and export_type == 'nodelinkcsv'), emit the
                raw-HTML link network files (*fullhtml.csv) instead of the
                MyWI ones. Ignored otherwise.
            link_profile: which structural link kinds belong to the exported
                network (sprint body-links). For the exports that filter
                their links (PROFILED_TYPES), an unknown name or an unknown
                kind raises LinkProfileError before anything is written: a
                network exported under another profile than the one asked is
                a wrong result. The other exports do not read it.
            method: for pseudolinks, restrict the export to one similarity
                method. None (default) exports them all. Unknown names fall
                back to all with a warning. NEVER interpolated into SQL: it is
                only ever looked up in PSEUDOLINK_METHODS.
            resolve_twins: nodelinkcsv only. When True, a body link stored
                towards an out-of-network twin of a corpus page (same page,
                URL variant: trailing slash, www, scheme, case) is re-attached
                to that page. See `_resolved_link_edges`. False (default)
                keeps the historical output byte for byte.
            ids: the numbers a file named, for SELECTION_TYPES (pages) and
                for the `citations` tag export (excerpts). They take the
                place of the threshold: the export holds these rows and no
                other, whatever their relevance.

        Notes:
            The export_type determines which write method will be called.
            Only expressions with relevance >= minimum_relevance are included.
        """
        self.type = export_type
        self.land = land
        self.relevance = minimum_relevance
        self.fullhtml = fullhtml
        self.method = method
        self.resolve_twins = resolve_twins
        self.ids = ids
        self.link_profile = link_profile
        # The raw network of `fullhtml` is never filtered by a profile.
        if export_type in self.PROFILED_TYPES and not (fullhtml and export_type == 'nodelinkcsv'):
            profile_kinds(link_profile)

    # The types that read the stored links, each under a link profile.
    PROFILED_TYPES = ('nodelinkcsv', 'nodesjson', 'pagesjson', 'nodegexf', 'pagegexf')

    def _kind_clause(self) -> Optional[str]:
        """SQL predicate for the active link profile, or None when unfiltered.

        NULL is always accepted: every edge written before migration 014 has
        no kind, and an export must not exclude them retroactively.

        `profile_kinds` lets through the kinds of `body_links.KINDS` only —
        the profile NAME is user input, but it is only ever used as a dict key.
        """
        kinds = profile_kinds(self.link_profile)
        if kinds is None:
            return None
        quoted = ', '.join("'{}'".format(k) for k in kinds)
        return "(link.kind IS NULL OR link.kind IN ({}))".format(quoted)

    # The land exports of chosen pages (C4j): the columns of pagecsv and
    # fullpagecsv, for the numbers of a file instead of a threshold.
    SELECTION_TYPES = ('selectioncsv', 'fullselectioncsv')

    # The types whose writer derives several files from the base name:
    # `<base>_<part>.csv` for nodelinkcsv, `<base>_<nnnnn>.zip` for corpus.
    MULTI_FILE_TYPES = ('nodelinkcsv', 'corpus')

    @staticmethod
    def extension(export_type: str) -> str:
        """The extension that `write` appends to the base name of an export.

        `.csv` for the CSV types, the three `pseudolinks*` included, `.gexf`,
        `.json` for the two force-graph types (nodesjson, pagesjson), `.zip`
        for corpus and htmldump; '' for a type outside these.
        """
        if export_type.endswith('csv') or export_type.startswith('pseudolinks'):
            return '.csv'
        if export_type.endswith('gexf'):
            return '.gexf'
        if export_type.endswith('corpus') or export_type == 'htmldump':
            return '.zip'
        if export_type.endswith('json'):
            return '.json'
        return ''

    @classmethod
    def written_path(cls, export_type: str, base: str) -> str:
        """The path that `write(export_type, base)` writes; for the types of
        MULTI_FILE_TYPES, the base followed by the pattern of their parts."""
        if export_type in cls.MULTI_FILE_TYPES:
            return base + '_*' + cls.extension(export_type)
        return base + cls.extension(export_type)

    def write(self, export_type: str, filename):
        """Proxy method that dispatches to appropriate format-specific writer.

        Args:
            export_type: The export format type (e.g., 'pagecsv', 'nodegexf', 'corpus').
            filename: Base filename without extension (extension added automatically).

        Returns:
            int: Number of records/items written to the output file.

        Notes:
            Appends the extension given by `extension` and calls the
            corresponding write_{export_type} method.
        """
        call_write = getattr(self, 'write_' + export_type)
        return call_write(filename + self.extension(export_type))

    def _scope(self, column: str, threshold: str = 'relevance') -> str:
        """The predicate of the rows exported, with one parameter (`_scope_value`).

        The named numbers when there are some, the relevance threshold
        otherwise. `json_each` takes any count of them in one parameter.
        """
        if self.ids is None:
            return '%s >= ?' % threshold
        return '%s IN (SELECT value FROM json_each(?))' % column

    def _scope_value(self):
        """The parameter of `_scope`."""
        return self.relevance if self.ids is None else json.dumps(self.ids)

    def get_sql_cursor(self, sql, column_map):
        """Build and execute SQL query with column mapping.

        Args:
            sql: SQL query template with {} placeholder for column definitions.
            column_map: Dictionary mapping output column names to SQL expressions.

        Returns:
            Database cursor object for iterating over query results.

        Notes:
            Automatically injects land_id and minimum relevance parameters.
            Formats column_map as "sql_expression AS output_name" clauses.
        """
        cols = ",\n".join(["{1} AS {0}".format(*i) for i in column_map.items()])
        reads_links = 'FROM expressionlink AS link' in sql
        clause = self._kind_clause() if reads_links else None
        if clause is not None:
            # One substitution, one place: the six link queries all route
            # through here. The whole-page network (*fullhtml.csv) executes
            # its SQL directly and is therefore never filtered by a profile.
            sql = sql.replace(
                'FROM expressionlink AS link',
                'FROM (SELECT * FROM expressionlink AS link '
                'WHERE {}) AS link'.format(clause))
        return model.DB.execute_sql(sql.format(cols), (self.land.get_id(), self._scope_value()))

    def write_pagecsv(self, filename) -> int:
        """Write page data to CSV file with SEO rank metadata.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of expression records written.

        Notes:
            Includes expression metadata, domain information, tags, and SEO rank data.
            SEO rank payload is parsed from JSON and flattened into additional columns.
            Missing or unknown values are normalized to 'na'.
        """
        col_map = {
            'id': 'e.id',
            'url': 'e.url',
            'title': 'e.title',
            'description': 'e.description',
            'keywords': 'e.keywords',
            'published_at': 'e.published_at',
            'relevance': 'e.relevance',
            'depth': 'e.depth',
            'domain_id': 'e.domain_id',
            'domain_name': 'd.name',
            'domain_description': 'd.description',
            'domain_keywords': 'd.keywords',
            'tags': 'GROUP_CONCAT(DISTINCT t.name)'
        }
        sql = """
            SELECT
                {}
            FROM expression AS e
            JOIN domain AS d ON d.id = e.domain_id
            LEFT JOIN taggedcontent tc ON tc.expression_id = e.id
            LEFT JOIN tag t ON t.id = tc.tag_id
            WHERE e.land_id = ? AND %s
            GROUP BY e.id
            -- O05: total ordering, by contract. Without it the row
            -- order is whatever the query plan happens to be, and a
            -- reproducible tool cannot rest on that.
            ORDER BY e.id
        """ % self._scope('e.id')
        records, seorank_keys = self._fetch_page_rows_with_seorank(col_map, sql)
        base_keys = list(col_map.keys())
        header = base_keys + seorank_keys

        count = 0
        with open(filename, 'w', newline='\n', encoding='utf-8') as file:
            writer = csv.writer(file, quoting=csv.QUOTE_ALL)
            if records:
                writer.writerow(header)
                for base_data, seorank_payload in records:
                    row = [self._normalize_value(base_data.get(key)) for key in base_keys]
                    row.extend(self._normalize_value(seorank_payload.get(key))
                               for key in seorank_keys)
                    writer.writerow(row)
                    count += 1
        return count

    def write_fullpagecsv(self, filename) -> int:
        """Write full page data including readable content to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of expression records written.

        Notes:
            Similar to write_pagecsv but includes the readable field.
            Contains full extracted content from Mercury Parser.
        """
        col_map = {
            'id': 'e.id',
            'url': 'e.url',
            'title': 'e.title',
            'description': 'e.description',
            'keywords': 'e.keywords',
            'readable': 'e.readable',
            'published_at': 'e.published_at',
            'relevance': 'e.relevance',
            'depth': 'e.depth',
            'domain_id': 'e.domain_id',
            'domain_name': 'd.name',
            'domain_description': 'd.description',
            'domain_keywords': 'd.keywords',
            'tags': 'GROUP_CONCAT(DISTINCT t.name)'
        }
        sql = """
            SELECT
                {}
            FROM expression AS e
            JOIN domain AS d ON d.id = e.domain_id
            LEFT JOIN taggedcontent tc ON tc.expression_id = e.id
            LEFT JOIN tag t ON t.id = tc.tag_id
            WHERE e.land_id = ? AND %s
            GROUP BY e.id
            -- O05: total ordering, by contract. Without it the row
            -- order is whatever the query plan happens to be, and a
            -- reproducible tool cannot rest on that.
            ORDER BY e.id
        """ % self._scope('e.id')
        cursor = self.get_sql_cursor(sql, col_map)
        return self.write_csv(filename, col_map.keys(), cursor)

    def write_selectioncsv(self, filename) -> int:
        """Write the named pages with the columns of `pagecsv`."""
        return self.write_pagecsv(filename)

    def write_fullselectioncsv(self, filename) -> int:
        """Write the named pages with the columns of `fullpagecsv`."""
        return self.write_fullpagecsv(filename)

    def write_nodecsv(self, filename) -> int:
        """Write domain-level aggregated data to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of domain records written.

        Notes:
            Aggregates expressions by domain with counts and average relevance.
            Each row represents a unique domain in the land.
        """
        col_map = {
            'id': 'd.id',
            'name': 'd.name',
            'title': 'd.title',
            'description': 'd.description',
            'keywords': 'd.keywords',
            'expressions': 'COUNT(*)',
            'average_relevance': 'ROUND(AVG(e.relevance), 2)'
        }
        sql = """
            SELECT
                {}
            FROM domain AS d
            JOIN expression AS e ON e.domain_id = d.id
            WHERE land_id = ? AND e.relevance >= ?
            GROUP BY d.id
            -- O05: total ordering, by contract. Without it the row
            -- order is whatever the query plan happens to be, and a
            -- reproducible tool cannot rest on that.
            ORDER BY d.id
        """
        cursor = self.get_sql_cursor(sql, col_map)
        return self.write_csv(filename, col_map.keys(), cursor)

    def write_nodesjson(self, filename) -> int:
        """Write the domain graph as a force-graph {nodes, links} JSON file.

        A node is a domain of the land carrying at least one expression with
        relevance >= minrel. Node variables = 9 analytical fields (union of the
        two domain node exports, the technical http_status is dropped) plus
        ``corpus``, the sorted list of the domain's expressions filtered by
        minrel, each a nested object ``{title, urlarticle, description,
        published_at}`` (raw values ; ``null`` when absent). Links mirror
        _write_domainlinks (directed inter-domain edges, value = page-to-page
        link count). Deterministic ordering throughout.

        Args:
            filename: Path to output JSON file.

        Returns:
            int: Number of domain nodes written (0 for an empty graph).
        """
        node_cols = {
            'id': 'd.id',
            'name': 'd.name',
            'title': 'd.title',
            'description': 'd.description',
            'keywords': 'd.keywords',
            'nbexpressions': 'COUNT(e.id)',
            'average_relevance': 'ROUND(AVG(e.relevance), 2)',
            'first_expression_date': 'MIN(e.published_at)',
            'last_expression_date': 'MAX(e.published_at)',
        }
        node_sql = """
            SELECT {}
            FROM domain AS d
            JOIN expression AS e ON e.domain_id = d.id
            WHERE e.land_id = ? AND e.relevance >= ?
            GROUP BY d.id
            ORDER BY nbexpressions DESC, d.id
        """
        nodes = [
            dict(zip(node_cols.keys(), row))
            for row in self.get_sql_cursor(node_sql, node_cols)
        ]

        # corpus : one nested {title, urlarticle, description, published_at}
        # object per expression, sorted by (domain_id, url) then grouped in
        # Python (deterministic order ; SQLite GROUP_CONCAT has no guaranteed
        # ordering). Raw values are kept — None serialises to JSON null.
        corpus_cols = {
            'domain_id': 'e.domain_id',
            'title': 'e.title',
            'urlarticle': 'e.url',
            'description': 'e.description',
            'published_at': 'e.published_at',
        }
        corpus_sql = """
            SELECT {}
            FROM expression AS e
            WHERE e.land_id = ? AND e.relevance >= ?
            ORDER BY e.domain_id, e.url
        """
        corpus_by_domain: Dict[Any, List[Dict[str, Any]]] = {}
        for domain_id, title, urlarticle, description, published_at in \
                self.get_sql_cursor(corpus_sql, corpus_cols):
            corpus_by_domain.setdefault(domain_id, []).append({
                'title': title,
                'urlarticle': urlarticle,
                'description': description,
                'published_at': published_at,
            })
        for node in nodes:
            node['corpus'] = corpus_by_domain.get(node['id'], [])

        # inter-domain links (logic of _write_domainlinks, with a deterministic
        # tiebreaker so the output is byte-identical for identical data).
        link_cols = {'source': 'e1.domain_id', 'target': 'e2.domain_id',
                     'value': 'COUNT(*)'}
        link_sql = """
            WITH idx(x) AS (
                SELECT id FROM expression
                WHERE land_id = ? AND relevance >= ?
            )
            SELECT {}
            FROM expressionlink AS link
            JOIN expression AS e1 ON e1.id = link.source_id
            JOIN expression AS e2 ON e2.id = link.target_id
            WHERE link.source_id IN idx
              AND link.target_id IN idx
              AND e1.domain_id != e2.domain_id
            GROUP BY e1.domain_id, e2.domain_id
            ORDER BY value DESC, e1.domain_id, e2.domain_id
        """
        links = [
            dict(zip(link_cols.keys(), row))
            for row in self.get_sql_cursor(link_sql, link_cols)
        ]

        graph = {'nodes': nodes, 'links': links}
        with open(filename, 'w', encoding='utf-8') as file:
            json.dump(graph, file, ensure_ascii=False)
        return len(nodes)

    def write_pagesjson(self, filename) -> int:
        """Write the page graph as a force-graph {nodes, links} JSON file.

        A node is an Expression. Variables = those of write_pagecsv (without
        ``depth`` nor ``readable``), with ``tags`` as a sorted array and
        ``seorank`` as a nested object ({} when absent). Raw values are kept:
        missing fields serialise to JSON ``null`` (never the CSV ``na``
        sentinel). Links are page-to-page edges of the closed minrel network
        (no aggregation, intra-domain edges kept). Deterministic ordering.

        Args:
            filename: Path to output JSON file.

        Returns:
            int: Number of page nodes written (0 for an empty graph).
        """
        page_cols = {
            'id': 'e.id',
            'url': 'e.url',
            'title': 'e.title',
            'description': 'e.description',
            'keywords': 'e.keywords',
            'published_at': 'e.published_at',
            'relevance': 'e.relevance',
            'domain_id': 'e.domain_id',
            'domain_name': 'd.name',
            'domain_description': 'd.description',
            'domain_keywords': 'd.keywords',
            'tags': 'GROUP_CONCAT(DISTINCT t.name)',
        }
        page_sql = """
            SELECT {}
            FROM expression AS e
            JOIN domain AS d ON d.id = e.domain_id
            LEFT JOIN taggedcontent tc ON tc.expression_id = e.id
            LEFT JOIN tag t ON t.id = tc.tag_id
            WHERE e.land_id = ? AND relevance >= ?
            GROUP BY e.id
            ORDER BY e.id
        """
        # Reuse the existing SEO Rank parser (export.py): records is a list of
        # (raw base_data, seorank_payload dict).
        records, _ = self._fetch_page_rows_with_seorank(page_cols, page_sql)
        nodes = []
        for base, seorank in records:
            node = dict(base)                  # raw values -> None becomes JSON null
            node['tags'] = sorted(base['tags'].split(',')) if base.get('tags') else []
            node['seorank'] = seorank or {}    # nested object, {} when absent
            nodes.append(node)

        # page-to-page links (closed minrel network) ; no aggregation,
        # intra-domain kept, self-loops (source == target) excluded.
        link_cols = {'source': 'link.source_id', 'target': 'link.target_id'}
        link_sql = """
            WITH idx(x) AS (
                SELECT id FROM expression
                WHERE land_id = ? AND relevance >= ?
            )
            SELECT {}
            FROM expressionlink AS link
            WHERE link.source_id IN idx AND link.target_id IN idx
              AND link.source_id != link.target_id
            ORDER BY link.source_id, link.target_id
        """
        links = [
            dict(zip(link_cols.keys(), row))
            for row in self.get_sql_cursor(link_sql, link_cols)
        ]

        graph = {'nodes': nodes, 'links': links}
        with open(filename, 'w', encoding='utf-8') as file:
            json.dump(graph, file, ensure_ascii=False)
        return len(nodes)

    def write_mediacsv(self, filename) -> int:
        """Write media links to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of media records written.

        Notes:
            Exports all media associated with expressions in the land.
            Includes media ID, expression ID, URL, and type.
        """
        col_map = {
            'id': 'm.id',
            'expression_id': 'm.expression_id',
            'url': 'm.url',
            'type': 'm.type'
        }
        sql = """
            SELECT
                {}
            FROM media AS m
            JOIN expression AS e ON e.id = m.expression_id
            WHERE e.land_id = ? AND e.relevance >= ?
            GROUP BY m.id
            -- O05: total ordering, by contract. Without it the row
            -- order is whatever the query plan happens to be, and a
            -- reproducible tool cannot rest on that.
            ORDER BY m.id
        """
        cursor = self.get_sql_cursor(sql, col_map)
        return self.write_csv(filename, col_map.keys(), cursor)

    def write_nodelinkcsv(self, filename) -> int:
        """Export 4 CSV files: page nodes/links and domain nodes/links.

        Args:
            filename: Base path for output CSV files.

        Returns:
            int: Total number of records written across the 4 files.

        Notes:
            Without --fullhtml: the 4 MyWI files (_pagesnodes.csv,
            _pageslinks.csv, _domainnodes.csv, _domainlinks.csv) from
            ExpressionLink. With --fullhtml: the 4 raw-HTML link-network
            files (*fullhtml.csv) INSTEAD — the flag switches which network
            is exported, it is not additive. Export twice to get both.
        """
        # Remove the .csv extension added by `write` to create our own names;
        # only at the end, a folder of the path may contain ".csv".
        base = filename.removesuffix('.csv')

        total = 0
        # --fullhtml is a SWITCH between the two networks, not an add-on: with
        # the flag, emit ONLY the 4 raw-HTML link-network files; without it,
        # emit the 4 MyWI (ExpressionLink) files. Run the export twice (with
        # and without --fullhtml) to obtain both networks for comparison.
        if getattr(self, 'fullhtml', False):
            # Opt-in raw-HTML link network (sprint fullhtml-linknetwork).
            # Closed network: every <a href> of expression.html restricted to
            # in-land targets; weight = anchor multiplicity; in_mywi flags edges
            # also present in ExpressionLink. Node files reuse the base writers
            # (same node set as the MyWI graph -> directly comparable).
            total += self._write_pagesnodes(f"{base}_pagesnodesfullhtml.csv")
            total += self._write_pageslinksfullhtml(f"{base}_pageslinksfullhtml.csv")
            total += self._write_domainnodes(f"{base}_domainnodesfullhtml.csv")
            total += self._write_domainlinksfullhtml(f"{base}_domainlinksfullhtml.csv")
        else:
            total += self._write_pagesnodes(f"{base}_pagesnodes.csv")
            total += self._write_pageslinks(f"{base}_pageslinks.csv")
            total += self._write_domainnodes(f"{base}_domainnodes.csv")
            total += self._write_domainlinks(f"{base}_domainlinks.csv")

        return total

    def _write_pagesnodes(self, filename) -> int:
        """Write expression nodes to CSV file with all fields and SEO rank data.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of expression records written.

        Notes:
            Includes all Expression fields plus dynamically parsed SEO rank JSON.
            Uses the same pattern as write_pagecsv for SEO rank handling.
        """
        col_map = {
            'id': 'e.id',
            'url': 'e.url',
            'domain_id': 'e.domain_id',
            'domain_name': 'd.name',
            'title': 'e.title',
            'description': 'e.description',
            'keywords': 'e.keywords',
            'lang': 'e.lang',
            'relevance': 'e.relevance',
            'depth': 'e.depth',
            'http_status': 'e.http_status',
            'created_at': 'e.created_at',
            'published_at': 'e.published_at',
            'fetched_at': 'e.fetched_at',
            'approved_at': 'e.approved_at',
            'readable_at': 'e.readable_at',
            'validllm': 'e.validllm',
            'validmodel': 'e.validmodel'
        }
        sql = """
            SELECT {}
            FROM expression AS e
            JOIN domain AS d ON d.id = e.domain_id
            WHERE e.land_id = ? AND e.relevance >= ?
            ORDER BY e.relevance DESC, e.id
        """
        # Use _fetch_page_rows_with_seorank to parse the seorank JSON field
        records, seorank_keys = self._fetch_page_rows_with_seorank(col_map, sql)
        base_keys = list(col_map.keys())
        header = base_keys + seorank_keys

        count = 0
        with open(filename, 'w', newline='\n', encoding='utf-8') as file:
            writer = csv.writer(file, quoting=csv.QUOTE_ALL)
            if records:
                writer.writerow(header)
                for base_data, seorank_payload in records:
                    row = [self._normalize_value(base_data.get(key)) for key in base_keys]
                    row.extend(self._normalize_value(seorank_payload.get(key))
                               for key in seorank_keys)
                    writer.writerow(row)
                    count += 1
        print(f"  - {filename.rsplit('_', 1)[-1]}: {count} expressions")
        return count

    def _write_pageslinks(self, filename) -> int:
        """Write expression links to CSV file (all links including intra-domain).

        Self-loops (source == target) are never exported: they come from pages
        referencing their own URL (permalinks, share links), not real edges.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of link records written.
        """
        if self.resolve_twins:
            return self._write_pageslinks_resolved(filename)
        col_map = {
            'source_id': 'link.source_id',
            'source_url': 'e1.url',
            'source_domain_id': 'e1.domain_id',
            'target_id': 'link.target_id',
            'target_url': 'e2.url',
            'target_domain_id': 'e2.domain_id',
            # sprint link-context (migration 012) — dom_html exclu (trop lourd)
            'context': 'link.context',
            'dom': 'link.dom',
            # sprint body-links (migration 014) — NULL vaut body
            'kind': "COALESCE(link.kind, 'body')"
        }
        sql = """
            WITH idx(x) AS (
                SELECT id FROM expression
                WHERE land_id = ? AND relevance >= ?
            )
            SELECT {}
            FROM expressionlink AS link
            JOIN expression AS e1 ON e1.id = link.source_id
            JOIN expression AS e2 ON e2.id = link.target_id
            WHERE link.source_id IN idx AND link.target_id IN idx
              AND link.source_id != link.target_id
            ORDER BY link.source_id, link.target_id
        """
        cursor = self.get_sql_cursor(sql, col_map)
        count = self.write_csv(filename, col_map.keys(), cursor)
        print(f"  - pageslinks.csv: {count} links")
        return count

    def _write_domainnodes(self, filename) -> int:
        """Write domain nodes with aggregated statistics to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of domain records written.

        Notes:
            Aggregations: nbexpressions (count), average_relevance (mean),
            first_expression_date (min published_at), last_expression_date (max published_at).
        """
        col_map = {
            'id': 'd.id',
            'name': 'd.name',
            'title': 'd.title',
            'description': 'd.description',
            'http_status': 'd.http_status',
            'nbexpressions': 'COUNT(e.id)',
            'average_relevance': 'ROUND(AVG(e.relevance), 2)',
            'first_expression_date': 'MIN(e.published_at)',
            'last_expression_date': 'MAX(e.published_at)'
        }
        sql = """
            SELECT {}
            FROM domain AS d
            JOIN expression AS e ON e.domain_id = d.id
            WHERE e.land_id = ? AND e.relevance >= ?
            GROUP BY d.id
            ORDER BY nbexpressions DESC, d.id
        """
        cursor = self.get_sql_cursor(sql, col_map)
        count = self.write_csv(filename, col_map.keys(), cursor)
        print(f"  - {filename.rsplit('_', 1)[-1]}: {count} domains")
        return count

    def _write_domainlinks(self, filename) -> int:
        """Write aggregated inter-domain links to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of domain link records written.

        Notes:
            Excludes intra-domain links (source_domain != target_domain).
            link_count represents number of page-level links between domains.
        """
        if self.resolve_twins:
            return self._write_domainlinks_resolved(filename)
        col_map = {
            'source_domain_id': 'e1.domain_id',
            'source_domain_name': 'd1.name',
            'target_domain_id': 'e2.domain_id',
            'target_domain_name': 'd2.name',
            'link_count': 'COUNT(*)'
        }
        sql = """
            WITH idx(x) AS (
                SELECT id FROM expression
                WHERE land_id = ? AND relevance >= ?
            )
            SELECT {}
            FROM expressionlink AS link
            JOIN expression AS e1 ON e1.id = link.source_id
            JOIN expression AS e2 ON e2.id = link.target_id
            JOIN domain AS d1 ON d1.id = e1.domain_id
            JOIN domain AS d2 ON d2.id = e2.domain_id
            WHERE link.source_id IN idx
              AND link.target_id IN idx
              AND e1.domain_id != e2.domain_id
            GROUP BY e1.domain_id, e2.domain_id
            -- O05: DESC on the count alone leaves every tie to the plan.
            ORDER BY link_count DESC, e1.domain_id, e2.domain_id
        """
        cursor = self.get_sql_cursor(sql, col_map)
        count = self.write_csv(filename, col_map.keys(), cursor)
        print(f"  - domainlinks.csv: {count} domain links")
        return count

    # ------------------------------------------------------------------  #
    # Twin re-attachment (--resolve-twins)                                #
    # ------------------------------------------------------------------  #

    def _closed_network_nodes(self):
        """Index, url and domain of every expression qualifying by minrel.

        Iterated, not fetchall()'d, and drained before returning: MWI uses one
        shared DB connection.
        """
        idx: link_context.UrlIndex = ({}, {}, {})
        url_of: Dict[int, str] = {}
        domain_of: Dict[int, Any] = {}
        cur = model.DB.execute_sql(
            "SELECT id, url, domain_id FROM expression "
            "WHERE land_id = ? AND relevance >= ?",
            (self.land.get_id(), self.relevance))
        for eid, url, domain_id in cur:
            url_of[eid] = url
            domain_of[eid] = domain_id
            link_context.add_to_url_index(idx, eid, url)
        return idx, url_of, domain_of

    def _resolved_link_edges(self, idx, in_net, apply_profile: bool
                             ) -> List[Tuple[int, int, int, Optional[str]]]:
        """Body edges of the closed network, twins re-attached.

        The crawl places a link on a fiche by EXACT normalized URL, and the
        normalizer preserves the trailing slash by default. A link written
        `.../page/` while the corpus page is `.../page` therefore lands on a
        second fiche that is never crawled (relevance NULL): the closed network
        drops the edge, while the raw-HTML pass, which resolves through the
        tolerant 3-key ladder, finds the same link and files it raw-only.
        Measured on a research corpus (export 2026-09-20): 3 298 body edges,
        90 % of them by trailing slash alone.

        Every ExpressionLink row whose source qualifies but whose target does
        not is resolved here through that same ladder, on the same perimeter:
        unify the ladder, never the perimeter. A target the ladder cannot
        place (miss or ambiguous key) stays out; a resolution onto the source
        itself is a self-loop and is dropped.

        When several rows land on one (source, target), the direct edge and
        one or more twins, ONE edge survives: best structural kind first
        (KIND_RANK: a menu occurrence never cancels a body citation), the
        direct row before a twin on a tie, then the lowest stored target id.
        The profile, when applied, filters the SURVIVING kind with the same
        NULL-is-body rule as `_kind_clause`.

        Returns (source_id, target_id, stored_target_id, kind) tuples, sorted.
        stored_target_id names the ExpressionLink row that supplies context
        and dom; it equals target_id for a direct edge.
        """
        rank = body_links.KIND_RANK
        worst = max(rank.values()) + 1
        best: Dict[Tuple[int, int], tuple] = {}
        resolved: Dict[int, Optional[int]] = {}
        direct_pairs: Set[Tuple[int, int]] = set()
        outside_rows = placed_rows = 0
        # Nothing in this loop touches the connection, so draining the cursor
        # lazily is safe on the single shared connection.
        cur = model.DB.execute_sql(
            "WITH idx(x) AS (SELECT id FROM expression "
            "WHERE land_id = ? AND relevance >= ?) "
            "SELECT link.source_id, link.target_id, link.kind, t.url "
            "FROM expressionlink AS link "
            "JOIN expression AS t ON t.id = link.target_id "
            "WHERE link.source_id IN idx",
            (self.land.get_id(), self.relevance))
        for sid, stored, kind, turl in cur:
            if stored in in_net:
                tid, twin = stored, 0
                direct_pairs.add((sid, tid))
            else:
                outside_rows += 1
                if stored not in resolved:
                    resolved[stored] = (link_context.resolve_url_in_index(idx, turl)
                                        if turl else None)
                tid, twin = resolved[stored], 1
                if tid is None:
                    continue
                placed_rows += 1
            if tid == sid:
                continue
            key = (rank.get(kind or body_links.KIND_DEFAULT, worst), twin, stored)
            current = best.get((sid, tid))
            if current is None or key < current[0]:
                best[(sid, tid)] = (key, stored, kind)

        kinds = profile_kinds(self.link_profile) if apply_profile else None
        edges = []
        added = upgraded = 0
        for (sid, tid), (_, stored, kind) in best.items():
            if kinds is not None and kind is not None and kind not in kinds:
                continue
            edges.append((sid, tid, stored, kind))
            if stored != tid:
                if (sid, tid) in direct_pairs:
                    upgraded += 1
                else:
                    added += 1
        edges.sort()
        self._twin_stats = {
            'outside_rows': outside_rows, 'placed_rows': placed_rows,
            'twin_nodes': sum(1 for t in resolved.values() if t is not None),
            'added_edges': added, 'upgraded_edges': upgraded,
        }
        print(f"      resolve-twins: {added} edges re-attached, {upgraded} "
              f"direct edges taking a better-ranked twin kind "
              f"({self._twin_stats['twin_nodes']} twin fiches placed)")
        return edges

    def _write_pageslinks_resolved(self, filename) -> int:
        """`_write_pageslinks` with twins re-attached. Same header, same order."""
        idx, url_of, domain_of = self._closed_network_nodes()
        edges = self._resolved_link_edges(idx, set(url_of), apply_profile=True)
        header = ['source_id', 'source_url', 'source_domain_id', 'target_id',
                  'target_url', 'target_domain_id', 'context', 'dom', 'kind']

        def rows():
            for sid, tid, stored, kind in edges:
                found = model.DB.execute_sql(
                    "SELECT context, dom FROM expressionlink "
                    "WHERE source_id = ? AND target_id = ?", (sid, stored)).fetchone()
                context, dom = found if found else (None, None)
                yield [sid, url_of[sid], domain_of[sid], tid, url_of[tid],
                       domain_of[tid], context, dom, kind or body_links.KIND_DEFAULT]

        count = self.write_csv(filename, header, rows())
        print(f"  - pageslinks.csv: {count} links")
        return count

    def _write_domainlinks_resolved(self, filename) -> int:
        """`_write_domainlinks` rolled up from the re-attached page edges."""
        idx, url_of, domain_of = self._closed_network_nodes()
        edges = self._resolved_link_edges(idx, set(url_of), apply_profile=True)
        counts: Dict[Tuple[Any, Any], int] = {}
        for sid, tid, _, _ in edges:
            pair = (domain_of[sid], domain_of[tid])
            if pair[0] != pair[1]:
                counts[pair] = counts.get(pair, 0) + 1
        names: Dict[Any, str] = {}
        cur = model.DB.execute_sql(
            "SELECT DISTINCT d.id, d.name FROM expression AS e "
            "JOIN domain AS d ON d.id = e.domain_id "
            "WHERE e.land_id = ? AND e.relevance >= ?",
            (self.land.get_id(), self.relevance))
        for did, name in cur:
            names[did] = name
        # Same total order as the SQL writer: count DESC, then the domain pair.
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        header = ['source_domain_id', 'source_domain_name', 'target_domain_id',
                  'target_domain_name', 'link_count']
        count = self.write_csv(filename, header, (
            [sd, names.get(sd), td, names.get(td), n] for (sd, td), n in ordered))
        print(f"  - domainlinks.csv: {count} domain links")
        return count

    # ------------------------------------------------------------------  #
    # Raw-HTML link network (sprint fullhtml-linknetwork)                 #
    # ------------------------------------------------------------------  #

    def _fullhtml_lookup(self, idx, href):
        """Resolve a raw href to an in-land expression id (closed network).

        Delegates to the shared 3-key ladder. The export used to carry its own
        line-for-line copy of it (sprint body-links T1); there is now exactly
        one implementation, in `link_context`.

        Note what is deliberately NOT shared: the PERIMETER of the index. The
        export indexes only expressions at `relevance >= minrel`, because this
        file is a closed network whose edges must land on nodes present in its
        own node file; `consolidate` indexes the whole land instead, because it
        resolves in order to avoid creating a duplicate. Unify the ladder,
        never the perimeter.
        """
        return link_context.resolve_url_in_index(idx, href)

    def _write_pageslinksfullhtml(self, filename) -> int:
        """Union of the citation (ExpressionLink) and raw-HTML link graphs.

        Closed network: both endpoints are in-land expressions qualifying by
        minrel (same node set as _pageslinks). One row per distinct edge:

        - edges from ExpressionLink (the Trafilatura-readable / body graph) ->
          weightbody=1, weighthtml=0 (in_mwi=1);
        - edges found ONLY in the raw <a href> of expression.html, not in
          ExpressionLink -> weightbody=0, weighthtml=<raw anchor multiplicity>
          (in_mwi=0). The two sets are disjoint.

        With resolve_twins, an ExpressionLink edge towards an out-of-network
        twin counts as a body edge of the corpus page it names
        (`_resolved_link_edges`), so the raw pass no longer re-emits it as
        raw-only.

        Every emitted edge also carries citation (1/0): 1 iff the link appears
        in the SOURCE expression's readable markdown. Independent from
        weightbody — an ExpressionLink row can come from the crawl BS4
        fallback (raw HTML anchors) while the readable lacks the link.
        readable NULL/empty -> citation=0. The citation pass never creates
        edges: a link present only in the readable emits no row.

        Self-loops are dropped (in-page '#' anchors / self-references, not real
        links). Columns use Gephi naming (Source/Target/Weight, Weight empty)
        plus weightbody/weighthtml/citation and the source/target url+domain.

        ALL lookups are preloaded before the streaming cursor opens: MWI uses
        one shared DB connection, so no second statement / lazy FK access may
        run during iteration. Side effect: stashes the inter-domain accumulator
        on self for _write_domainlinksfullhtml (avoids a second HTML pass).
        """
        land_id = self.land.get_id()
        minrel = self.relevance

        # --- preload lookups (drained BEFORE the streaming cursor opens) ---
        # O03: ONE query with a LEFT JOIN instead of two, and iterated rather
        # than fetchall()'d. The domain table was loaded WHOLE — 25 101 rows
        # for the 1 992 domains actually used by one land — while only the
        # names of the corpus domains can ever be printed. Measured: preload
        # peak 12.6 -> 9.9 MB on 40 456 edges.
        #
        # What this does NOT do, and must not be claimed: the O(N+E)
        # structures below (idx, url_of, mywi_page_edges, kind_of...) stay
        # resident by construction — this export builds a graph. The gain is
        # on the preload, not on the run.
        #
        # LEFT JOIN, not JOIN: an expression whose domain row vanished must
        # still appear, with an empty name, rather than drop out of the graph.
        idx: link_context.UrlIndex = ({}, {}, {})
        url_of, domain_of, domain_name = {}, {}, {}
        cur = model.DB.execute_sql(
            "SELECT e.id, e.url, e.domain_id, d.name "
            "FROM expression AS e "
            "LEFT JOIN domain AS d ON d.id = e.domain_id "
            "WHERE e.land_id = ? AND e.relevance >= ?", (land_id, minrel))
        for eid, url, domain_id, dname in cur:
            url_of[eid] = url
            domain_of[eid] = domain_id
            if domain_id is not None:
                domain_name[domain_id] = dname
            link_context.add_to_url_index(idx, eid, url)

        mywi_page_edges = set()
        kind_of = {}
        if self.resolve_twins:
            # Never profile-filtered: this file is the whole-page comparator.
            for s, t, _, k in self._resolved_link_edges(
                    idx, set(url_of), apply_profile=False):
                mywi_page_edges.add((s, t))
                kind_of[(s, t)] = k or 'body'
        else:
            # Iterated, not fetchall()'d. `add_to_url_index` is not called
            # here and nothing in this loop touches the connection, so
            # draining lazily is safe on the single shared connection.
            cur = model.DB.execute_sql(
                "WITH idx(x) AS (SELECT id FROM expression "
                "WHERE land_id = ? AND relevance >= ?) "
                "SELECT source_id, target_id, kind FROM expressionlink "
                "WHERE source_id IN idx AND target_id IN idx", (land_id, minrel))
            for s, t, k in cur:
                mywi_page_edges.add((s, t))
                kind_of[(s, t)] = k or 'body'

        # 0) citation lookup: (sid, tid) edges whose link appears in the
        #    source's readable markdown, resolved through the SAME 3-key
        #    ladder as the raw-HTML pass. Drained fully before the next
        #    statement (single shared DB connection); only int pairs are
        #    kept, readable texts are transient row-by-row.
        readable_edges = set()
        cur = model.DB.execute_sql(
            "SELECT id, url, readable FROM expression "
            "WHERE land_id = ? AND relevance >= ? "
            "AND readable IS NOT NULL AND readable != ''", (land_id, minrel))
        for sid, surl, readable in cur:
            for href in extract_markdown_links(readable, surl):
                tid = self._fullhtml_lookup(idx, href)
                if tid is not None and tid != sid:
                    readable_edges.add((sid, tid))

        # --- emission: union of the citation graph (ExpressionLink = body)
        #     and the raw-only edges found ONLY in the full HTML.
        # weightbody = 1 for an edge present in ExpressionLink (in_mwi=1);
        # weighthtml = raw <a> multiplicity for an edge present ONLY in the
        # raw HTML (in_mwi=0). The two sets are disjoint (the streaming pass
        # skips edges already in mywi_page_edges). Self-loops are dropped:
        # they come from in-page '#' anchors / self-references, not real
        # hyperlinks (audit: ~96% of the raw weight was self-loop noise).
        # Gephi-standard edge columns Source/Target/Weight; Weight is left
        # empty so Gephi defaults it to 1.0 — the analytic signal lives in
        # weightbody/weighthtml.
        header = ['Source', 'Target', 'Weight', 'weightbody', 'weighthtml',
                  'citation', 'source_url', 'source_domain_id',
                  'target_url', 'target_domain_id', 'kind']
        # (sd, td) -> [in_mwi (Σweightbody), out_mwi (Σweighthtml)]
        domain_acc: Dict[Any, List[int]] = {}
        body_edges = rawonly_edges = citation_edges = count = 0
        pages_total = pages_with_html = 0

        with open(filename, 'w', newline='\n', encoding='utf-8') as file:
            writer = csv.writer(file, quoting=csv.QUOTE_ALL)
            writer.writerow(header)

            # 1) citation edges (ExpressionLink, both endpoints qualified by
            #    minrel). No DB cursor here — reads only preloaded sets.
            # O05: sorted(), never the raw set. The hash of an (int, int)
            # tuple is not salted, so this LOOKS deterministic today — it is
            # not: the order still depends on insertion history and on the
            # hash table's growth.
            for sid, tid in sorted(mywi_page_edges):
                if sid == tid:
                    continue
                sdom, td = domain_of.get(sid), domain_of.get(tid)
                citation = 1 if (sid, tid) in readable_edges else 0
                citation_edges += citation
                writer.writerow([sid, tid, '', 1, 0, citation,
                                 url_of.get(sid), sdom, url_of.get(tid), td,
                                 kind_of.get((sid, tid), 'body')])
                count += 1
                body_edges += 1
                if td is not None and sdom != td:
                    domain_acc.setdefault((sdom, td), [0, 0])[0] += 1

            # 2) raw-only edges — single streaming pass over stored HTML (the
            #    only live DB statement; no DB access inside the loop).
            # O05: `WHERE id IN (subquery) ORDER BY id`, not a bare
            # `ORDER BY id` on the filtered scan — this shape follows the
            # primary key and adds no TEMP B-TREE (checked with EXPLAIN
            # QUERY PLAN).
            src_cursor = model.DB.execute_sql(
                "SELECT id, url, domain_id, html FROM expression "
                "WHERE id IN (SELECT id FROM expression "
                "             WHERE land_id = ? AND relevance >= ?) "
                "ORDER BY id", (land_id, minrel))
            for sid, surl, sdom, shtml in src_cursor:
                pages_total += 1
                if not shtml:
                    continue
                pages_with_html += 1
                per_target: Dict[int, int] = {}
                for href in extract_all_links(shtml, surl):
                    tid = self._fullhtml_lookup(idx, href)
                    if tid is not None:
                        per_target[tid] = per_target.get(tid, 0) + 1
                for tid, weighthtml in per_target.items():
                    if sid == tid or (sid, tid) in mywi_page_edges:
                        continue
                    td = domain_of.get(tid)
                    citation = 1 if (sid, tid) in readable_edges else 0
                    citation_edges += citation
                    # raw-only edge: no ExpressionLink row, hence no zone.
                    # Empty, never 'body' — a link absent from the body has
                    # no structural kind to report.
                    writer.writerow([sid, tid, '', 0, weighthtml, citation,
                                     surl, sdom, url_of.get(tid), td, ''])
                    count += 1
                    rawonly_edges += 1
                    if td is not None and sdom != td:
                        domain_acc.setdefault((sdom, td), [0, 0])[1] += weighthtml

        self._fullhtml_domain_acc = domain_acc
        self._fullhtml_domain_name = domain_name

        # --- coverage report ---
        self._fullhtml_stats = {
            'pages_total': pages_total, 'pages_with_html': pages_with_html,
            'body_edges': body_edges, 'rawonly_edges': rawonly_edges,
            'total_edges': body_edges + rawonly_edges,
            'citation_edges': citation_edges,
        }
        pct = (100.0 * pages_with_html / pages_total) if pages_total else 0.0
        print(f"  - pageslinksfullhtml.csv: {count} edges "
              f"({pages_with_html}/{pages_total} pages have stored HTML, {pct:.1f}%)")
        print(f"      MyWI/body (in_mwi=1): {body_edges} | "
              f"fullhtml-only (in_mwi=0): {rawonly_edges} | "
              f"total: {body_edges + rawonly_edges}")
        print(f"      citation (link in readable): {citation_edges} | "
              f"non-citation: {count - citation_edges}")
        if pages_with_html == 0:
            print("      WARNING: no stored HTML for this land — crawl with "
                  "--fullhtml=TRUE or run 'land consolidate' on a "
                  "fullhtml-crawled land. Raw link network is empty.")
        return count

    def _write_domainlinksfullhtml(self, filename) -> int:
        """Inter-domain link graph rolled up from the raw-HTML page edges.

        Drains the accumulator built by _write_pageslinksfullhtml (no second
        HTML pass). Inter-domain only. Columns (Gephi naming): Source, Target,
        Weight (left empty), in_mwi (Σ weightbody of the page edges between the
        domain pair) and out_mwi (Σ weighthtml).
        """
        domain_acc = getattr(self, '_fullhtml_domain_acc', {})
        domain_name = getattr(self, '_fullhtml_domain_name', {})
        header = ['Source', 'Target', 'Weight', 'in_mwi', 'out_mwi',
                  'source_domain_name', 'target_domain_name']
        # O05: `reverse=True` on the weight alone leaves every tie to the
        # dict's insertion order. Negate the weight and close the key on the
        # domain pair instead, so ties sort ascending and reproducibly.
        rows = sorted(domain_acc.items(),
                      key=lambda kv: (-(kv[1][0] + kv[1][1]), kv[0]))
        count = 0
        with open(filename, 'w', newline='\n', encoding='utf-8') as file:
            writer = csv.writer(file, quoting=csv.QUOTE_ALL)
            writer.writerow(header)
            for (sd, td), (in_mwi, out_mwi) in rows:
                writer.writerow([sd, td, '', in_mwi, out_mwi,
                                 domain_name.get(sd), domain_name.get(td)])
                count += 1
        print(f"  - domainlinksfullhtml.csv: {count} domain links")
        return count

    @staticmethod
    def write_csv(filename, keys, cursor):
        """Write database cursor results to CSV file.

        Args:
            filename: Path to output CSV file.
            keys: List of column header names.
            cursor: Database cursor with query results.

        Returns:
            int: Number of rows written (excluding header).

        Notes:
            All fields are quoted using csv.QUOTE_ALL.
            Encoding is UTF-8 with Unix-style line endings.
        """
        count = 0
        with open(filename, 'w', newline='\n', encoding="utf-8") as file:
            writer = csv.writer(file, quoting=csv.QUOTE_ALL)
            header = False
            for row in cursor:
                if not header:
                    writer.writerow(keys)
                    header = True
                writer.writerow(row)
                count += 1
        file.close()
        return count

    def _fetch_page_rows_with_seorank(self, column_map: dict, sql: str):
        """Fetch page rows with parsed SEO rank data.

        Args:
            column_map: Dictionary mapping output column names to SQL expressions.
            sql: SQL query template with {} placeholder for column definitions.

        Returns:
            tuple: A tuple containing:
                - list: Records as (base_data, seorank_payload) tuples.
                - list: Sorted list of unique SEO rank keys found across all rows.

        Notes:
            Automatically adds '_seorank' to column map for fetching raw JSON.
            SEO rank payload is parsed from JSON and separated from base data.
            Keys are collected from all rows to ensure consistent column ordering.
        """
        select_map = dict(column_map)
        select_map['_seorank'] = 'e.seorank'
        cursor = self.get_sql_cursor(sql, select_map)
        rows = cursor.fetchall()

        records = []
        seorank_keys: Set[str] = set()
        for row in rows:
            data = dict(zip(select_map.keys(), row))
            payload = self._parse_seorank_payload(data.pop('_seorank', None))
            if payload:
                seorank_keys.update(payload.keys())
            base_data = {key: data.get(key) for key in column_map.keys()}
            records.append((base_data, payload))

        return records, sorted(seorank_keys)

    @staticmethod
    def _parse_seorank_payload(payload) -> dict:
        """Safely decode raw SEO rank JSON payload into flat dictionary.

        Args:
            payload: Raw SEO rank data (may be None, memoryview, bytes, or string).

        Returns:
            dict: Parsed JSON data with string keys, or empty dict if parsing fails.

        Notes:
            Handles multiple input types: None, memoryview, bytes, and strings.
            Returns empty dict for None, empty, or malformed JSON.
            All keys are converted to strings for consistent ordering.
        """
        if payload is None:
            return {}
        if isinstance(payload, memoryview):
            payload = payload.tobytes()
        if isinstance(payload, bytes):
            payload = payload.decode('utf-8', errors='ignore')
        payload = str(payload).strip()
        if not payload:
            return {}
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            return {}
        if not isinstance(data, dict):
            return {}
        # Ensure keys are strings for consistent header ordering
        return {str(key): value for key, value in data.items()}

    @staticmethod
    def _normalize_value(value):
        """Normalize export values for consistent CSV output.

        Args:
            value: Value to normalize (any type).

        Returns:
            Normalized value as string, number, or 'na' for missing/empty values.

        Notes:
            Converts memoryview and bytes to UTF-8 strings.
            Serializes lists and dicts to JSON (or 'na' if empty).
            Preserves int and float types unchanged.
            Maps None, empty strings, and 'unknown' to 'na'.
        """
        if value is None:
            return 'na'
        if isinstance(value, memoryview):
            value = value.tobytes().decode('utf-8', errors='ignore')
        if isinstance(value, bytes):
            value = value.decode('utf-8', errors='ignore')
        if isinstance(value, (list, dict)):
            if not value:
                return 'na'
            value = json.dumps(value, ensure_ascii=False)
        if isinstance(value, (int, float)):
            return value
        val_str = str(value).strip()
        if not val_str:
            return 'na'
        if val_str.lower() == 'unknown':
            return 'na'
        return val_str

    def write_pagegexf(self, filename) -> int:
        """Write page-level network graph to GEXF format.

        Args:
            filename: Path to output GEXF file.

        Returns:
            int: Number of expression nodes written.

        Notes:
            Creates directed graph with expressions as nodes and links as edges.
            Includes SEO rank metadata as dynamic attributes.
            Edges only connect expressions from different domains.
            Uses GEXF 1.2 format compatible with network analysis tools like Gephi.
        """
        count = 0
        base_attributes = [
            ('title', 'string'),
            ('description', 'string'),
            ('keywords', 'string'),
            ('domain_id', 'string'),
            ('relevance', 'integer'),
            ('depth', 'integer')]

        node_map = {
            'id': 'e.id',
            'url': 'e.url',
            'title': 'e.title',
            'description': 'e.description',
            'keywords': 'e.keywords',
            'relevance': 'e.relevance',
            'depth': 'e.depth',
            'domain_id': 'e.domain_id',
            'domain_name': 'd.name',
            'domain_title': 'd.title',
            'domain_description': 'd.description',
            'domain_keywords': 'd.keywords'
        }
        sql = """
            SELECT
                {}
            FROM expression AS e
            JOIN domain AS d ON d.id = e.domain_id
            WHERE land_id = ? AND relevance >= ?
            -- O05: total ordering of the emitted nodes.
            ORDER BY e.id
        """
        records, seorank_keys = self._fetch_page_rows_with_seorank(node_map, sql)

        extra_attributes = [(key, 'string') for key in seorank_keys]
        gexf_attributes = base_attributes + extra_attributes
        gexf, nodes, edges = self.get_gexf(gexf_attributes)

        for base_data, seorank_payload in records:
            row = dict(base_data)
            row['url'] = self._normalize_value(row.get('url'))
            row['relevance'] = self._normalize_value(row.get('relevance'))
            for attr_name, _ in base_attributes:
                row[attr_name] = self._normalize_value(row.get(attr_name))
            for key in seorank_keys:
                row[key] = self._normalize_value(seorank_payload.get(key))

            self.gexf_node(row, nodes, gexf_attributes, ('url', 'relevance'))
            count += 1

        edge_map = {
            'source_id': 'link.source_id',
            'source_domain_id': 'e1.domain_id',
            'target_id': 'link.target_id',
            'target_domain_id': 'e2.domain_id'
        }
        sql = """
            WITH idx(x) AS (
                SELECT
                    id
                FROM expression
                WHERE land_id = ? AND relevance >= ?
            )
            SELECT
                {}
            FROM expressionlink AS link
            JOIN expression AS e1 ON e1.id = link.source_id
            JOIN expression AS e2 ON e2.id = link.target_id
            WHERE
                source_id IN idx
                AND target_id IN idx
                AND source_domain_id != target_domain_id
            -- O05: `link.` prefix, not `expressionlink.` — the alias survives
            -- the sub-select substitution of get_sql_cursor (link profiles).
            ORDER BY link.source_id, link.target_id
        """
        cursor = self.get_sql_cursor(sql, edge_map)

        for row in cursor:
            row = dict(zip(edge_map.keys(), row))
            self.gexf_edge([row['source_id'], row['target_id'], 1], edges)

        tree = etree.ElementTree(gexf)
        tree.write(filename, xml_declaration=True, pretty_print=True, encoding='utf-8')
        return count

    def _pseudolink_method_clause(self) -> str:
        """Build the IN(...) list of similarity methods for pseudolinks.

        The user-supplied `--method` is only ever used as a LOOKUP KEY in
        PSEUDOLINK_METHODS, never interpolated: the emitted fragment is always
        made of module constants (database.md, SQL boundary rule).
        """
        wanted = (self.method or '').strip().lower()
        methods = list(PSEUDOLINK_METHODS)
        if wanted and wanted != 'all':
            if wanted in PSEUDOLINK_METHODS:
                methods = [wanted]
            else:
                print('Unknown --method "%s"; exporting every method [%s]'
                      % (self.method, ', '.join(PSEUDOLINK_METHODS)))
        return ', '.join("'%s'" % m for m in methods)

    def write_pseudolinks(self, filename) -> int:
        """Write paragraph-level semantic links to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of paragraph similarity records written.

        Notes:
            Exports semantic relationships between paragraphs based on NLI/embedding similarity.
            Columns: Source_ParagraphID, Target_ParagraphID, RelationScore (-1|0|1),
            ConfidenceScore, Source_Text, Target_Text, Source_ExpressionID, Target_ExpressionID.
            Includes 'nli', 'cosine', 'cosine_lsh' and 'verbatim'
            similarities; `Method` says which one produced each row, so the
            researcher can separate VERBATIM circulation (rigorously identical
            text, decision D-2) from semantic proximity. `--method=NAME`
            restricts the export to one of them -- useful because on a land
            full of repeated boilerplate the verbatim rows can dominate the
            file by orders of magnitude.
            Results ordered by descending score.
        """
        col_map = {
            'Source_ParagraphID': 'p1.id',
            'Target_ParagraphID': 'p2.id',
            'RelationScore': 's.score',
            'ConfidenceScore': 'COALESCE(s.score_raw, s.score)',
            'Method': 's.method',
            'Source_Text': 'p1.text',
            'Target_Text': 'p2.text',
            'Source_ExpressionID': 'e1.id',
            'Target_ExpressionID': 'e2.id',
        }
        sql = """
            SELECT
                {}
            FROM paragraph_similarity AS s
            JOIN paragraph AS p1 ON p1.id = s.source_paragraph_id
            JOIN paragraph AS p2 ON p2.id = s.target_paragraph_id
            JOIN expression AS e1 ON e1.id = p1.expression_id
            JOIN expression AS e2 ON e2.id = p2.expression_id
            WHERE e1.land_id = ?
              AND MIN(e1.relevance, e2.relevance) >= ?
              AND e2.land_id = e1.land_id
              AND s.method IN (%s)
            -- O05: the score ties constantly, and since D-2 the SAME pair can
            -- carry two methods. Order on the full key.
            ORDER BY s.score DESC, p1.id, p2.id, s.method
        """ % self._pseudolink_method_clause()
        cursor = self.get_sql_cursor(sql, col_map)
        return self.write_csv(filename, col_map.keys(), cursor)

    def write_pseudolinkspage(self, filename) -> int:
        """Write page-level aggregated semantic links to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of expression-level aggregated similarity records written.

        Notes:
            Aggregates paragraph similarities into undirected edges between expressions.
            Columns: Source_ExpressionID, Target_ExpressionID, Source_DomainID, Target_DomainID,
            PairCount, EntailCount, NeutralCount, ContradictCount, AvgRelationScore, AvgConfidence.
            Uses canonical ordering (smaller ID first) to avoid duplicate edges.
            Results ordered by descending PairCount.
        """
        col_map = {
            'Source_ExpressionID': 'CASE WHEN e1.id <= e2.id THEN e1.id ELSE e2.id END',
            'Target_ExpressionID': 'CASE WHEN e1.id <= e2.id THEN e2.id ELSE e1.id END',
            'Source_DomainID': 'CASE WHEN e1.id <= e2.id THEN e1.domain_id ELSE e2.domain_id END',
            'Target_DomainID': 'CASE WHEN e1.id <= e2.id THEN e2.domain_id ELSE e1.domain_id END',
            'PairCount': 'COUNT(*)',
            'Weight': 'COUNT(*)',
            'EntailCount': 'SUM(CASE WHEN s.score = 1 THEN 1 ELSE 0 END)',
            'NeutralCount': 'SUM(CASE WHEN s.score = 0 THEN 1 ELSE 0 END)',
            'ContradictCount': 'SUM(CASE WHEN s.score = -1 THEN 1 ELSE 0 END)',
            'AvgRelationScore': 'ROUND(AVG(s.score), 6)',
            'AvgConfidence': 'ROUND(AVG(COALESCE(s.score_raw, s.score)), 6)'
        }
        sql = """
            SELECT
                {}
            FROM paragraph_similarity AS s
            JOIN paragraph AS p1 ON p1.id = s.source_paragraph_id
            JOIN paragraph AS p2 ON p2.id = s.target_paragraph_id
            JOIN expression AS e1 ON e1.id = p1.expression_id
            JOIN expression AS e2 ON e2.id = p2.expression_id
            WHERE e1.land_id = ?
              AND MIN(e1.relevance, e2.relevance) >= ?
              AND e2.land_id = e1.land_id
              AND s.method IN ('nli', 'cosine', 'cosine_lsh')
            GROUP BY
              CASE WHEN e1.id <= e2.id THEN e1.id ELSE e2.id END,
              CASE WHEN e1.id <= e2.id THEN e2.id ELSE e1.id END
            HAVING PairCount > 0
            ORDER BY PairCount DESC, Source_ExpressionID, Target_ExpressionID
        """
        cursor = self.get_sql_cursor(sql, col_map)
        return self.write_csv(filename, col_map.keys(), cursor)

    def write_pseudolinksdomain(self, filename) -> int:
        """Write domain-level aggregated semantic links to CSV file.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: Number of domain-level aggregated similarity records written.

        Notes:
            Aggregates paragraph similarities into undirected edges between domains.
            Columns: Source_DomainID, Source_Domain, Target_DomainID, Target_Domain,
            PairCount, EntailCount, NeutralCount, ContradictCount, AvgRelationScore, AvgConfidence.
            Uses canonical ordering (smaller domain ID first) to avoid duplicate edges.
            Intra-domain pairs (same domain on both sides) are excluded: they
            would render as self-loops in the domain graph.
            Results ordered by descending PairCount.
        """
        col_map = {
            'Source_DomainID': 'CASE WHEN e1.domain_id <= e2.domain_id THEN e1.domain_id ELSE '
            'e2.domain_id END',
            'Source_Domain': 'CASE WHEN e1.domain_id <= e2.domain_id THEN d1.name ELSE d2.name END',
            'Target_DomainID': 'CASE WHEN e1.domain_id <= e2.domain_id THEN e2.domain_id ELSE '
            'e1.domain_id END',
            'Target_Domain': 'CASE WHEN e1.domain_id <= e2.domain_id THEN d2.name ELSE d1.name END',
            'PairCount': 'COUNT(*)',
            'Weight': 'COUNT(*)',
            'EntailCount': 'SUM(CASE WHEN s.score = 1 THEN 1 ELSE 0 END)',
            'NeutralCount': 'SUM(CASE WHEN s.score = 0 THEN 1 ELSE 0 END)',
            'ContradictCount': 'SUM(CASE WHEN s.score = -1 THEN 1 ELSE 0 END)',
            'AvgRelationScore': 'ROUND(AVG(s.score), 6)',
            'AvgConfidence': 'ROUND(AVG(COALESCE(s.score_raw, s.score)), 6)'
        }
        sql = """
            SELECT
                {}
            FROM paragraph_similarity AS s
            JOIN paragraph AS p1 ON p1.id = s.source_paragraph_id
            JOIN paragraph AS p2 ON p2.id = s.target_paragraph_id
            JOIN expression AS e1 ON e1.id = p1.expression_id
            JOIN expression AS e2 ON e2.id = p2.expression_id
            JOIN domain AS d1 ON d1.id = e1.domain_id
            JOIN domain AS d2 ON d2.id = e2.domain_id
            WHERE e1.land_id = ?
              AND MIN(e1.relevance, e2.relevance) >= ?
              AND e2.land_id = e1.land_id
              AND e1.domain_id != e2.domain_id
              AND s.method IN ('nli', 'cosine', 'cosine_lsh')
            GROUP BY
              CASE WHEN e1.domain_id <= e2.domain_id THEN e1.domain_id ELSE e2.domain_id END,
              CASE WHEN e1.domain_id <= e2.domain_id THEN e2.domain_id ELSE e1.domain_id END
            HAVING PairCount > 0
            ORDER BY PairCount DESC, Source_DomainID, Target_DomainID
        """
        cursor = self.get_sql_cursor(sql, col_map)
        return self.write_csv(filename, col_map.keys(), cursor)

    def write_nodegexf(self, filename) -> int:
        """Write domain-level network graph to GEXF format.

        Args:
            filename: Path to output GEXF file.

        Returns:
            int: Number of domain nodes written.

        Notes:
            Creates directed graph with domains as nodes and aggregated links as edges.
            Edge weights represent the count of inter-domain links.
            Only includes edges between different domains.
            Uses GEXF 1.2 format compatible with network analysis tools like Gephi.
        """
        count = 0
        gexf_attributes = [
            ('title', 'string'),
            ('description', 'string'),
            ('keywords', 'string'),
            ('expressions', 'integer'),
            ('average_relevance', 'float')]

        gexf, nodes, edges = self.get_gexf(gexf_attributes)

        node_map = {
            'id': 'd.id',
            'name': 'd.name',
            'title': 'd.title',
            'description': 'd.description',
            'keywords': 'd.keywords',
            'expressions': 'COUNT(*)',
            'average_relevance': 'ROUND(AVG(e.relevance), 2)'
        }
        sql = """
            SELECT
                {}
            FROM domain AS d
            JOIN expression AS e ON e.domain_id = d.id
            WHERE land_id = ? AND relevance >= ?
            -- O05: GROUP BY d.id, not d.name — two domains can share a name
            -- after a merge, and the id is the identity that closes the order.
            GROUP BY d.id
            ORDER BY d.id
        """
        cursor = self.get_sql_cursor(sql, node_map)

        for row in cursor:
            self.gexf_node(
                dict(zip(node_map.keys(), row)),
                nodes,
                gexf_attributes,
                ('name', 'average_relevance'))
            count += 1

        edge_map = {
            'source_id': 'link.source_id',
            'source_domain_id': 'e1.domain_id',
            'target_id': 'link.target_id',
            'target_domain_id': 'e2.domain_id',
            'weight': 'COUNT(*)'
        }
        sql = """
            WITH idx(x) AS (
                SELECT
                    id
                FROM expression
                WHERE land_id = ? AND relevance >= ?
            )
            SELECT
                {}
            FROM expressionlink AS link
            JOIN expression AS e1 ON e1.id = link.source_id
            JOIN expression AS e2 ON e2.id = link.target_id
            WHERE
                source_id IN idx
                AND target_id IN idx
                AND source_domain_id != target_domain_id
            GROUP BY source_domain_id, target_domain_id
            -- O05: total ordering of the emitted edges.
            ORDER BY source_domain_id, target_domain_id
        """
        cursor = self.get_sql_cursor(sql, edge_map)

        for row in cursor:
            row = dict(zip(edge_map.keys(), row))
            self.gexf_edge([row['source_domain_id'], row['target_domain_id'], row['weight']], edges)

        tree = etree.ElementTree(gexf)
        tree.write(filename, xml_declaration=True, pretty_print=True, encoding='utf-8')
        return count

    def get_gexf(self, attributes: list) -> tuple:
        """Initialize GEXF XML structure with metadata and attribute definitions.

        Args:
            attributes: List of (name, type) tuples defining node attributes.

        Returns:
            tuple: Three-element tuple containing:
                - gexf: Root GEXF element.
                - nodes: Nodes container element.
                - edges: Edges container element.

        Notes:
            Creates GEXF 1.2 static directed graph structure.
            Includes meta element with creation date and creator.
            Attribute types: 'string', 'integer', 'float', etc.
        """
        date = datetime.datetime.now().strftime("%Y-%m-%d")
        gexf = etree.Element(
            'gexf',
            nsmap=self.gexf_ns,
            attrib={'version': '1.2'})
        etree.SubElement(
            gexf,
            'meta',
            attrib={'lastmodifieddate': date, 'creator': 'MyWebIntelligence'})
        graph = etree.SubElement(
            gexf,
            'graph',
            attrib={'mode': 'static', 'defaultedgetype': 'directed'})
        attr = etree.SubElement(
            graph,
            'attributes',
            attrib={'class': 'node'})
        for i, attribute in enumerate(attributes):
            etree.SubElement(
                attr,
                'attribute',
                attrib={'id': str(i), 'title': attribute[0], 'type': attribute[1]})
        nodes = etree.SubElement(graph, 'nodes')
        edges = etree.SubElement(graph, 'edges')
        return gexf, nodes, edges

    def gexf_node(self, row: dict, nodes, attributes: list, keys: tuple):
        """Create and append GEXF node element from data row.

        Args:
            row: Dictionary containing node data.
            nodes: Parent nodes container element.
            attributes: List of (name, type) tuples for attribute definitions.
            keys: Tuple of (label_key, size_key) for node label and visual size.

        Notes:
            Node ID comes from row['id'].
            Label and size are determined by keys parameter.
            All attributes in the list are added as attvalue elements.
            Size uses viz namespace for visual rendering in graph tools.
        """
        label_key, size_key = keys
        node = etree.SubElement(
            nodes,
            'node',
            attrib={'id': str(row['id']), 'label': row[label_key]})
        etree.SubElement(
            node,
            '{%s}size' % self.gexf_ns['viz'],
            attrib={'value': str(row[size_key])})
        attvalues = etree.SubElement(node, 'attvalues')
        try:
            for i, attribute in enumerate(attributes):
                etree.SubElement(
                    attvalues,
                    'attvalue',
                    attrib={'for': str(i), 'value': str(row[attribute[0]])})
        except ValueError:
            print(row)

    def gexf_edge(self, values, edges):
        """Create and append GEXF edge element from values.

        Args:
            values: List/tuple with [source_id, target_id, weight].
            edges: Parent edges container element.

        Notes:
            Edge ID is constructed as "source_target" concatenation.
            Weight attribute represents edge strength or count.
            All edges are directed as per graph defaultedgetype.
        """
        etree.SubElement(
            edges,
            'edge',
            attrib={
                'id': "%s_%s" % (values[0], values[1]),
                'source': str(values[0]),
                'target': str(values[1]),
                'weight': str(values[2])})

    def export_tags(self, filename):
        """Export tag data in matrix or content format.

        Args:
            filename: Path to output CSV file.

        Returns:
            int: the number of data rows written, header excluded: one per
            expression for the matrix, one per tagged excerpt for the
            content. 0 when no row passed the threshold (the file then holds
            its header alone) or when the export type is not recognized (no
            file is written).

        Notes:
            Matrix type: Creates tag co-occurrence matrix with expressions as rows.
            Content type: Exports tagged content snippets with hierarchical tag paths.
            Citations type: one row per excerpt with its source (page, media,
            publication date), its place and its coder; `ids` narrows it to
            the named excerpts. An absent value is empty, a zero stays 0.
            Tag paths are constructed using recursive CTE with '_' separator.
            Only includes tags associated with expressions meeting relevance threshold.
            An expression whose relevance is NULL never meets it.
            `tagged_content_counts` tells how many excerpts the threshold kept
            and left out.
        """
        if self.type == 'matrix':
            sql = """
            WITH RECURSIVE tagPath AS (
                SELECT id,
                       name
                FROM tag
                WHERE parent_id IS NULL
                UNION ALL
                SELECT t.id,
                       p.name || '_' || t.name
                FROM tagPath AS p
                JOIN tag AS t ON p.id = t.parent_id
            )
            SELECT tc.expression_id,
                   tp.name AS path,
                   COUNT(*) AS content
            FROM tag AS t
            JOIN tagPath AS tp ON tp.id = t.id
            JOIN taggedcontent tc ON tc.tag_id = t.id
            JOIN expression e ON e.id = tc.expression_id
            WHERE t.land_id = ?
                AND e.relevance >= ?
            GROUP BY tc.expression_id, path
            -- O05: `path` closes the key. t.parent_id / t.sorting are bare
            -- columns under a GROUP BY, so two sibling tags at the same
            -- sorting rank tie and the header column order drifts.
            ORDER BY tc.expression_id, t.parent_id, t.sorting, path
            """

            cursor = model.DB.execute_sql(sql, (self.land.get_id(), self.relevance))

            tags = []
            rows = []

            for row in cursor:
                if row[1] not in tags:
                    tags.append(row[1])
                rows.append(row)
            default_matrix = dict(zip(tags, [0] * len(tags)))

            expression_id = None
            matrix = {}

            for row in rows:
                if row[0] != expression_id:
                    expression_id = row[0]
                    matrix[expression_id] = default_matrix.copy()
                matrix[expression_id][row[1]] = row[2]

            with open(filename, 'w', newline='\n', encoding="utf-8") as file:
                writer = csv.writer(file, quoting=csv.QUOTE_ALL)
                writer.writerow(['expression_id'] + tags)
                for (expression_id, data) in matrix.items():
                    writer.writerow([expression_id] + list(data.values()))
                return len(matrix)
        elif self.type == 'content':
            sql = """
            WITH RECURSIVE tagPath AS (
                SELECT id,
                       name
                FROM tag
                WHERE parent_id IS NULL
                UNION ALL
                SELECT t.id,
                       p.name || '_' || t.name
                FROM tagPath AS p
                JOIN tag AS t ON p.id = t.parent_id
            )
            SELECT
                tp.name AS path,
                tc.text AS content,
                tc.expression_id
            FROM taggedcontent AS tc
            JOIN tag AS t ON t.id = tc.tag_id
            JOIN tagPath AS tp ON tp.id = t.id
            JOIN expression AS e ON e.id = tc.expression_id
            WHERE t.land_id = ?
                AND e.relevance >= ?
            -- O05: two snippets of the same tag tie on (parent, sorting).
            ORDER BY t.parent_id, t.sorting, tc.expression_id, tc.id
            """

            cursor = model.DB.execute_sql(sql, (self.land.get_id(), self.relevance))

            with open(filename, 'w', newline='\n', encoding="utf-8") as file:
                writer = csv.writer(file, quoting=csv.QUOTE_ALL)
                writer.writerow(['path', 'content', 'expression_id'])
                count = 0
                for row in cursor:
                    writer.writerow(row)
                    count += 1
                return count
        elif self.type == 'citations':
            return self._write_citations(filename)
        return 0

    def _write_citations(self, filename) -> int:
        """Write the excerpts of the land, each with its source and its coder.

        Without `ids`, the excerpts `content` exports: at or above the
        threshold, under a tag that has a path. With `ids`, these excerpts of
        the land and no other; one whose tag has lost its root has no path.
        """
        col_map = {
            'citation_id': 'tc.id',
            'tag_id': 't.id',
            'tag': 't.name',
            'tag_path': 'tp.name',
            'content': 'tc.text',
            'expression_id': 'e.id',
            'title': 'e.title',
            'url': 'e.url',
            'domain_id': 'e.domain_id',
            'domain_name': 'd.name',
            'published_at': 'e.published_at',
            'relevance': 'e.relevance',
            'from_char': 'tc.from_char',
            'to_char': 'tc.to_char',
            'anchor': 'tc.anchor',
            'coded_at': 'tc.created_at',
            'coded_by': 'tc.created_by_name',
        }
        sql = """
            WITH RECURSIVE tagPath AS (
                SELECT id,
                       name
                FROM tag
                WHERE parent_id IS NULL
                UNION ALL
                SELECT t.id,
                       p.name || '_' || t.name
                FROM tagPath AS p
                JOIN tag AS t ON p.id = t.parent_id
            )
            SELECT
                {}
            FROM taggedcontent AS tc
            JOIN tag AS t ON t.id = tc.tag_id
            %s JOIN tagPath AS tp ON tp.id = t.id
            JOIN expression AS e ON e.id = tc.expression_id
            LEFT JOIN domain AS d ON d.id = e.domain_id
            WHERE t.land_id = ? AND %s
            ORDER BY t.parent_id, t.sorting, tc.expression_id, tc.id
        """ % ('' if self.ids is None else 'LEFT', self._scope('tc.id', 'e.relevance'))
        return self.write_csv(filename, col_map.keys(), self.get_sql_cursor(sql, col_map))

    def tagged_content_counts(self) -> Tuple[int, int]:
        """Count the tagged excerpts of the land that the threshold keeps.

        Returns:
            tuple: (kept, left_out). `kept` counts the `taggedcontent` rows of
            the land's tags whose expression has a relevance at or above the
            threshold and whose tag has a path to a root tag, the excerpts
            behind either tag export; `left_out` the others, NULL relevance
            included, and those of a tag whose parent is missing, which the
            exports cannot write.
        """
        total, kept = model.DB.execute_sql(
            """
            WITH RECURSIVE tagPath AS (
                SELECT id
                FROM tag
                WHERE parent_id IS NULL
                UNION ALL
                SELECT t.id
                FROM tagPath AS p
                JOIN tag AS t ON p.id = t.parent_id
            )
            SELECT COUNT(*),
                   COALESCE(SUM(tp.id IS NOT NULL AND e.relevance >= ?), 0)
            FROM taggedcontent AS tc
            JOIN tag AS t ON t.id = tc.tag_id
            LEFT JOIN tagPath AS tp ON tp.id = t.id
            JOIN expression AS e ON e.id = tc.expression_id
            WHERE t.land_id = ?
            """,
            (self.relevance, self.land.get_id())).fetchone()
        return kept, total - kept

    def write_corpus(self, filename) -> int:
        """Write text corpus as multiple ZIP archives with batching.

        Args:
            filename: Path given by `write`, ending in `.zip`; the suffix is
                stripped at the end of the name to give the base of the
                archives.

        Returns:
            int: Total number of expressions exported across all batches.

        Notes:
            Creates multiple ZIP files with max 1000 expressions each.
            Files named as {base}_00001.zip, {base}_00002.zip, etc.
            Each text file contains Dublin Core metadata header and readable content.
            Filenames follow pattern: {id}-{slugified-title}.txt.
            Uses UTF-8 encoding for all text files.
        """
        col_map = {
            'id': 'e.id',
            'url': 'e.url',
            'title': 'e.title',
            'description': 'e.description',
            'readable': 'e.readable',
            'domain': 'd.name',
            'published_at': 'e.published_at',
        }
        sql = """
            SELECT
                {}
            FROM expression AS e
            JOIN domain AS d ON d.id = e.domain_id
            LEFT JOIN taggedcontent tc ON tc.expression_id = e.id
            LEFT JOIN tag t ON t.id = tc.tag_id
            WHERE e.land_id = ? AND relevance >= ?
            GROUP BY e.id
            -- O05: the zip is written in batches of 1000, so this order also
            -- decides WHICH expression lands in corpus_00001 vs _00002.
            ORDER BY e.id
        """

        cursor = self.get_sql_cursor(sql, col_map)
        count = 0
        batch_size = 1000
        batch_count = 0
        current_batch = 0

        # Enlever l'extension .zip du nom de fichier de base, en fin de chaîne
        # seulement : un dossier du chemin peut contenir ".zip".
        base_filename = filename.removesuffix('.zip')

        arch: Optional[ZipFile] = None

        for row in cursor:
            # Créer un nouveau ZIP toutes les 1000 expressions
            if current_batch == 0:
                batch_count += 1
                if arch:
                    arch.close()

                # Créer le nom du fichier avec numérotation : nom_00001.zip, nom_00002.zip, etc.
                batch_filename = f"{base_filename}_{batch_count:05d}.zip"
                arch = ZipFile(batch_filename, 'w')
                print(f"Création du fichier ZIP : {batch_filename}")

            count += 1
            current_batch += 1

            row = dict(zip(col_map.keys(), row))
            txt_filename = '{}-{}.txt'.format(row.get('id'), self.slugify(row.get('title') or ''))
            data = self.to_metadata(row) + (row.get('readable') or '')
            # The first row of every batch opens `arch` (current_batch == 0 on
            # entry); the assert states that invariant rather than hiding it.
            assert arch is not None
            arch.writestr(txt_filename, data)

            # Reset le compteur de batch si on atteint 1000
            if current_batch >= batch_size:
                current_batch = 0

        # Fermer le dernier ZIP
        if arch:
            arch.close()

        print(f"Export terminé : {count} expressions réparties dans {batch_count} fichiers ZIP")
        return count

    def slugify(self, string):
        """Convert string to URL-safe slug.

        Args:
            string: Input string to slugify.

        Returns:
            str: Slugified string with only lowercase alphanumeric and hyphens.

        Notes:
            Normalizes Unicode characters using NFKD normalization.
            Removes non-ASCII characters and converts to lowercase.
            Replaces non-alphanumeric sequences with single hyphens.
            Strips leading and trailing hyphens.
        """
        slug = unicodedata.normalize('NFKD', string)
        slug = str(slug.encode('ascii', 'ignore').lower())
        slug = re.sub(r'[^a-z0-9]+', '-', slug).strip('-')

        return re.sub(r'[-]+', '-', slug)

    def to_metadata(self, row) -> str:
        """Generate Dublin Core metadata header for corpus text files.

        Args:
            row: Dictionary containing expression data (title, description, id, domain, url).

        Returns:
            str: Formatted Dublin Core metadata block with YAML-style delimiters.

        Notes:
            Uses Dublin Core metadata standard for digital resources.
            Populated fields: Title, Date (day of publication, when known),
            Description, Identifier, Publisher, Source.
            Empty fields included for completeness: Creator, Contributor, Coverage,
            Subject, Type, Format, Language, Relation, Rights.
            Wrapped in YAML-style triple-dash delimiters. Values are written as
            JSON strings, which YAML reads: a quote or a line break in a title
            does not break the header.
        """
        fields = {
            'Title': row.get('title'), 'Creator': '', 'Contributor': '',
            'Coverage': '', 'Date': str(row.get('published_at') or '')[:10],
            'Description': row.get('description'), 'Subject': '', 'Type': '',
            'Format': '', 'Identifier': row.get('id'), 'Language': '',
            'Publisher': row.get('domain'), 'Relation': '', 'Rights': '',
            'Source': row.get('url'),
        }
        lines = ['%s: %s' % (name, json.dumps('' if value is None else str(value),
                                              ensure_ascii=False))
                 for name, value in fields.items()]
        return '\n'.join(['---', *lines, '---', ''])

    def write_htmldump(self, filename) -> int:
        """Export raw HTML archives as a zip with one .html per expression.

        Sprint-html E. Each expression with a non-NULL `html` column and
        `relevance >= self.relevance` is written as `{id}.html` inside the
        zip. A `manifest.csv` next to it lists id, url, http_status,
        fetch_method, fetched_at and byte size for downstream tooling.

        Args:
            filename: Output zip path (the .zip extension is already in
                place — see `Export.write()` dispatch).

        Returns:
            int: Number of .html files written. 0 if no expression in the
                Land has stored HTML.

        Notes:
            Skips expressions where ``html IS NULL``. Useful to share a
            reproducible corpus archive of crawled HTML for replication
            (R, Python, Gephi, manual audit). The relevance filter
            mirrors other exports — pass ``--minrel=0`` to include all.
        """
        import zipfile
        import csv
        import io

        # O05: order the manifest and the zip entries. Both filters stay in
        # the sub-select — test_08 counts exactly the expressions that have
        # stored HTML and pass minrel.
        rows = (model.Expression
                .select(model.Expression, model.Domain.name.alias('domain_name'))
                .join(model.Domain)
                .where((model.Expression.land == self.land)
                       & (model.Expression.html.is_null(False))
                       & (model.Expression.relevance >= self.relevance))
                .order_by(model.Expression.id))

        n = 0
        with zipfile.ZipFile(filename, 'w', zipfile.ZIP_DEFLATED) as zf:
            manifest = io.StringIO()
            writer = csv.writer(manifest)
            writer.writerow([
                'id', 'url', 'http_status', 'fetch_method',
                'fetched_at', 'relevance', 'size_bytes',
            ])
            for expr in rows:
                html = expr.html or ''
                zf.writestr(f"{expr.id}.html", html)
                writer.writerow([
                    expr.id, expr.url, expr.http_status,
                    expr.fetch_method,
                    expr.fetched_at.isoformat() if expr.fetched_at else '',
                    expr.relevance,
                    len(html.encode('utf-8')),
                ])
                n += 1
            zf.writestr('manifest.csv', manifest.getvalue())
        return n


def longest_ending(export_type: str, fullhtml: bool) -> str:
    """The longest end that `Export.write(export_type, base)` gives a file."""
    part = {'nodelinkcsv': '_domainlinksfullhtml' if fullhtml else '_domainlinks',
            'corpus': '_00001'}.get(export_type, '')
    return part + Export.extension(export_type)
