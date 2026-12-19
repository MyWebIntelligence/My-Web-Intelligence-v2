"""Reference set of a link study, and its bench: `land linkreference`, `land linkbench`.

`linkreference` turns the settled codes of a study into one immutable file: the
links with their codes, stratum and half, the stored HTML of their source
pages, the addresses of the closed network. `linkbench` replays one extraction
variant on that file, offline, with the functions of `benchmark_body_links`.
Two runs compare when they name the same fingerprint: there is nothing else to
compare. Neither verb writes to the base; `linkbench` does not even read it.

Each verb prints one machine line, `Report: {json}`, last.
"""
import csv
import hashlib
import json
import math
import os
import platform
import sqlite3
import time
import zlib
from collections import Counter

import settings
import trafilatura

from . import __version__, core, model
from . import benchmark_body_links as bench
from .link_study import (CITES, LABELS, STRATA, Refused, Row, _land, _report,
                         load_sheet, sha256)

FORMAT = 'link-reference-1'
PARTITIONS = ('tuning', 'decision')
EXCLUSIONS = ('undetermined', 'page_changed', 'page_without_html')
OUTCOME_COLUMNS = ('source_url', 'target_url', 'stratum', 'gold', 'predicted',
                   'kind', 'outcome')
# `page` and `node` are those of the bench corpus: its readers open this file.
SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE stratum (name TEXT PRIMARY KEY, population INTEGER NOT NULL);
CREATE TABLE gold (item INTEGER PRIMARY KEY, source_url TEXT NOT NULL,
                   target_url TEXT NOT NULL, stratum TEXT NOT NULL,
                   partition TEXT NOT NULL, place TEXT NOT NULL,
                   cites TEXT NOT NULL, gold INTEGER NOT NULL,
                   anchor_tag TEXT NOT NULL, external INTEGER NOT NULL);
CREATE TABLE node (id INTEGER PRIMARY KEY, url TEXT NOT NULL);
CREATE TABLE page (url TEXT PRIMARY KEY, html BLOB NOT NULL,
                   encoding TEXT NOT NULL, sha256 TEXT NOT NULL,
                   bytes INTEGER NOT NULL);
"""


# ----------------------------------------------------------- linkreference

def load_codes(path: str | None, sheet_sha256: str,
               rows: list[Row]) -> tuple[Row, dict[str, Row]]:
    """The settled codes of a sheet: one per link, with the labels of the study."""
    if not path or not os.path.isfile(path):
        raise Refused('--codes PATH: no such file')
    with open(path, encoding='utf-8') as handle:
        given = json.load(handle)
    if given.get('sheet_sha256') != sheet_sha256:
        raise Refused('the codes are those of another sheet')
    codes = given.get('codes') or {}
    if set(codes) != {r['item'] for r in rows}:
        raise Refused('the codes do not cover the sheet, link for link')
    for code in codes.values():
        if (code.get('place') not in LABELS['place']
                or code.get('cites') not in CITES.values()):
            raise Refused('unknown label in the codes')
    if set(given.get('strata') or {}) != set(STRATA.values()):
        raise Refused('the codes do not give the population of each stratum')
    return given, codes


def _kept(rows: list[Row], codes: dict[str, Row]
          ) -> tuple[list[tuple], dict[str, bytes], Row]:
    """The links of the reference, their pages, and why the others are out.

    A link the study could not settle has no truth to measure against. A page
    moved or emptied since the draw is not the one that was read.
    """
    pages: dict[str, bytes] = {}
    gold: list[tuple] = []
    left: Counter[str] = Counter()
    for row in sorted(rows, key=lambda r: int(r['item'])):
        code = codes[row['item']]
        if code['cites'] == 'undetermined':
            left['undetermined'] += 1
            continue
        url = row['source_url']
        if url not in pages:
            found = model.DB.execute_sql(
                'SELECT url, html FROM expression WHERE id = ?',
                (int(row['source_id']),)).fetchone()
            if found is None or found[0] != url:
                left['page_changed'] += 1
                continue
            if not found[1]:
                left['page_without_html'] += 1
                continue
            html = found[1]
            pages[url] = (html.encode('utf-8') if isinstance(html, str)
                          else bytes(html))
        gold.append((
            int(row['item']), url, row['target_url'], row['stratum'],
            row['partition'], code['place'], code['cites'],
            int(code['place'] == 'EDITORIAL' and code['cites'] == 'yes'),
            row['leaf_tag'], int(row['source_domain'] != row['target_domain'])))
    return gold, pages, {r: left[r] for r in EXCLUSIONS if left[r]}


def linkreference(args: core.Namespace) -> int:
    """Freeze the codes of a study as a reference set, in a file of its own.

    Args:
        args: `name` (land), `sheet` and `expect` (its fingerprint), `codes`
            (JSON: `sheet_sha256`, `minrel`, `strata` with the population of
            each, `codes` by item), `reference` (file to write, never
            replaced), `manifest` (JSON to write).

    Returns:
        int: 1, with the manifest printed; 0 when nothing was written. The
        base is only read.
    """
    try:
        land = _land(args)
        rows = load_sheet(getattr(args, 'sheet', None),
                          getattr(args, 'expect', None))
        given, codes = load_codes(getattr(args, 'codes', None), args.expect, rows)
        path = getattr(args, 'reference', None)
        if not path:
            raise Refused('--reference PATH is required')
        if os.path.exists(path):
            raise Refused('the reference exists: a published one is not replaced')
        gold, pages, left = _kept(rows, codes)
        if not gold:
            raise Refused('no link left: %s' % json.dumps(left))
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    nodes = model.DB.execute_sql(
        'SELECT id, url FROM expression WHERE land_id = ? AND relevance >= ? '
        'ORDER BY id', (land.id, given['minrel'])).fetchall()
    draft = path + '.part'
    if os.path.exists(draft):           # left by a run that was stopped
        os.remove(draft)
    out = sqlite3.connect(draft)
    try:
        out.executescript(SCHEMA)
        out.executemany('INSERT INTO meta VALUES (?, ?)', sorted({
            'format': FORMAT, 'labels': LABELS['version'],
            'minrel': str(given['minrel']),
            'sheet_sha256': args.expect}.items()))
        out.executemany('INSERT INTO stratum VALUES (?, ?)',
                        sorted(given['strata'].items()))
        out.executemany('INSERT INTO gold VALUES (?,?,?,?,?,?,?,?,?,?)', gold)
        out.executemany('INSERT INTO node VALUES (?, ?)', nodes)
        out.executemany('INSERT INTO page VALUES (?, ?, ?, ?, ?)', [
            (url, zlib.compress(raw, 6), 'zlib',
             hashlib.sha256(raw).hexdigest(), len(raw))
            for url, raw in sorted(pages.items())])
        out.commit()
    finally:
        out.close()
    os.replace(draft, path)
    values = {
        'format': FORMAT, 'labels': LABELS['version'],
        'sheet_sha256': args.expect, 'reference_sha256': sha256(path),
        'items': len(gold), 'positives': sum(g[7] for g in gold),
        'excluded': left, 'pages': len(pages), 'nodes': len(nodes),
        'bytes': os.path.getsize(path), 'minrel': given['minrel'],
        'strata': {s: {'population': given['strata'][s], **{
            p: sum(1 for g in gold if g[3] == s and g[4] == p)
            for p in PARTITIONS}} for s in STRATA.values()}}
    if getattr(args, 'manifest', None):
        _write_json(args.manifest, values)
    print('%d links of %d in the reference' % (len(gold), len(rows)))
    _report(values)
    return 1


def _write_json(path: str, values: Row) -> None:
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(values, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


# --------------------------------------------------------------- linkbench

def extractor_sha256() -> str:
    """Fingerprint of the code under test: two versions of it do not compare."""
    digest = hashlib.sha256()
    folder = os.path.dirname(os.path.abspath(__file__))
    for name in ('body_links.py', 'link_context.py', 'benchmark_body_links.py'):
        with open(os.path.join(folder, name), 'rb') as handle:
            digest.update(handle.read())
    return digest.hexdigest()


def gold_of(conn: sqlite3.Connection, partition: str
            ) -> tuple[list[bench.GoldRow], dict[str, int]]:
    """The links of one half, weighted by what that half stands for."""
    populations = dict(conn.execute('SELECT name, population FROM stratum'))
    found = conn.execute(
        'SELECT source_url, target_url, place, cites, gold, stratum, '
        'anchor_tag, external FROM gold WHERE partition = ? '
        'ORDER BY source_url, target_url', (partition,)).fetchall()
    sizes = Counter(r[5] for r in found)
    return [bench.GoldRow(
        source_url=source, target_url=target, place_group=place,
        place_code=place, cites=int(cites == 'yes'), gold=gold,
        place_agreement='', cites_agreement='', stratum=stratum,
        stratum_sample_n=sizes[stratum],
        stratum_population_n=populations[stratum],
        anchor_tag=tag, external_target=external)
        for source, target, place, cites, gold, stratum, tag, external
        in found], populations


def _number(value: float) -> float | None:
    """A rate, or None: an undefined one is said, never written as NaN."""
    return None if math.isnan(value) else round(value, 4)


def measure(result: bench.BenchResult, populations: dict[str, int]) -> Row:
    """The counts and rates of each stratum, then the weighted ones.

    The weighted rates speak for the whole frame: they have no value when a
    stratum that holds links has none in this half.
    """
    strata: Row = {}
    for name in STRATA.values():
        seen = Counter(result.outcome(r) for r in result.rows
                       if r.stratum == name)
        kept, true = seen['TP'] + seen['FP'], seen['TP'] + seen['FN']
        strata[name] = {
            'population': populations[name], 'n': sum(seen.values()),
            **{k.lower(): seen[k] for k in ('TP', 'FP', 'FN', 'TN')},
            'precision': round(seen['TP'] / kept, 4) if kept else None,
            'recall': round(seen['TP'] / true, 4) if true else None}
    empty = [s for s, v in strata.items() if v['population'] and not v['n']]
    weighted = {name: None if empty else _number(getattr(result, name))
                for name in ('precision', 'precision_ci', 'recall',
                             'recall_ci')}
    return {'strata': strata, 'empty_strata': empty, 'weighted': weighted}


def linkbench(args: core.Namespace) -> int:
    """Replay one extraction variant on one half of a reference set, offline.

    Args:
        args: `reference` and `expect` (its fingerprint), `variant`,
            `profile`, `partition`, `report` (CSV: the outcome of each link),
            `manifest` (JSON to write: the metrics).

    Returns:
        int: 1, with the metrics printed; 0 when nothing was measured.
    """
    try:
        path = getattr(args, 'reference', None)
        if not path or not os.path.isfile(path):
            raise Refused('--reference PATH: no such file')
        if not getattr(args, 'expect', None):
            raise Refused('--expect is required: the fingerprint of the '
                          'reference')
        if sha256(path) != args.expect:
            raise Refused('the reference is not the one that was published')
        variant = getattr(args, 'variant', None) or 'current'
        profile = getattr(args, 'profile', None) or 'citation'
        partition = getattr(args, 'partition', None) or ''
        for value, known, flag in ((variant, bench.VARIANTS, 'variant'),
                                   (profile, bench.PROFILES, 'profile'),
                                   (partition, PARTITIONS, 'partition')):
            if value not in known:
                raise Refused('--%s must be one of %s'
                              % (flag, ', '.join(known)))
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    started = time.monotonic()
    counters = bench.Counters()
    conn = bench.open_corpus(path)
    try:
        rows, populations = gold_of(conn, partition)
        kept, kinds = bench.predict(conn, bench.load_node_index(conn), rows,
                                    variant=variant, counters=counters,
                                    profile=profile)
    finally:
        conn.close()
    result = bench.score(rows, kept, kinds)
    values: Row = {
        'format': FORMAT, 'reference_sha256': args.expect,
        'partition': partition, 'variant': variant, 'profile': profile,
        'items': len(rows), **measure(result, populations),
        'pages': counters.pages, 'pages_without_html': counters.pages_no_html,
        'favor_recall': (variant == 'current' and bool(
            getattr(settings, 'link_favor_recall', True))),
        'engine': __version__, 'extractor_sha256': extractor_sha256(),
        'python': platform.python_version(),
        'trafilatura': getattr(trafilatura, '__version__', 'unknown'),
        'seconds': round(time.monotonic() - started, 3)}
    if getattr(args, 'report', None):
        _write_outcomes(args.report, result)
        values['outcomes_sha256'] = sha256(args.report)
    if getattr(args, 'manifest', None):
        _write_json(args.manifest, values)
    print('%d links measured' % len(rows))
    _report(values)
    return 1


def _write_outcomes(path: str, result: bench.BenchResult) -> None:
    """One line per link, in the order of its addresses; written whole."""
    with open(path + '.part', 'w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(OUTCOME_COLUMNS)
        for row in result.rows:
            writer.writerow([
                row.source_url, row.target_url, row.stratum, row.gold,
                int(row.key in result.kept), result.kinds.get(row.key, ''),
                result.outcome(row)])
    os.replace(path + '.part', path)
