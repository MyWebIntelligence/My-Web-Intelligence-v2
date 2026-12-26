"""Retroactive URL normalization pipeline.

The on-line equivalent of `mwi.url_normalizer` is applied at insertion time
(`core.add_expression`). This module handles the **retroactive** case:
walking an existing Land and bringing every Expression up to the current
canonicalization rules.

Expressions are planned **by canonical-URL group**: every variant whose
normalization yields the same target URL belongs to one group.

  * **Rename** — the group's single member (or its promoted winner, see
    below) gets UPDATE'd in place, `original_url` populated. Optionally
    clear `http_status` / `fetched_at` so the crawl picks them up again.
  * **Merge** — when a row already holds the canonical URL, every variant
    is merged into it: remap every `ExpressionLink` touching the duplicate
    to the canonical, drop self-loops and pre-existing duplicates,
    backfill the canonical's empty content fields from the duplicate
    (never overwriting), then delete the redundant Expression. CASCADE
    removes the duplicate's Media and Paragraph rows; its search
    provenance is carried to the canonical first. A protected duplicate
    (`model.protected`: coded, corrected, to review or assigned) is not
    merged: tagged excerpts are manual annotations that nothing recomputes,
    their offsets point into the duplicate's own readable text, and a mark
    or an assignment names that page. That row keeps its URL, its links and
    its excerpts, stays out of the mapping and is counted in
    `annotated_kept`, again on each later run. It leaves the plan before
    `--limit` slices it, so the limit bears on merges that can run.
  * **Promotion** — when several variants converge on a canonical URL that
    exists on NO row (e.g. http/www variants with force_https/strip_www
    newly enabled), the richest variant (html > readable > relevance >
    fetched_at > smallest id) is renamed to the canonical URL and the
    others are merged into it. Without this, all variants would be
    renamed to the same URL without ever being merged (Expression.url is
    a non-unique index).
  * **Trash** — a canonical URL held by `removedexpression` (removed from
    the land, or purged and kept as an exclusion) is taken by no page: its
    rename, or its promotion with the merges into the winner, is refused
    and counted in `refused_removed`, in a simulation as in a real run,
    and read again in the transaction of each rename (C4e, Z7). The trash
    is compared on its normalized addresses: it keeps the raw address of
    the page removed.

The mapping reports an operation of a real run after it succeeded, never
before: a rename or a merge that fails or is refused is not in it (C4e,
Z6). A winner whose promotion failed keeps its variant address: the merges
into it are skipped. A simulation reports its plan.

A run that was reviewed (`--expect`, or the question at a terminal) is one
write transaction, from the check of the plan to the last merge: whole or not
at all. Without a review each pair is processed in its own `DB.atomic()`: the
run is interruptible and re-runnable (converges). Chains (Wayback of
Wayback that span multiple Expressions) are resolved before any
modification — structurally impossible since `normalize_url` is
idempotent, kept as defense in depth.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from . import core, model
from .redaction import redact_text, redact_url
from .url_normalizer import normalize_url


def _promotion_key(row: Dict) -> Tuple:
    """Sort key electing the richest variant of a collision group.

    html beats readable beats relevance beats fetched_at; ties break on the
    smallest id (via -id under max()). What the winner lacks, the merge
    backfill recovers from the losers.
    """
    return (bool(row['has_html']), bool(row['has_readable']),
            row['relevance'] or 0, row['fetched_at'] is not None,
            -row['id'])


def _collect_pairs(land: model.Land) -> Tuple[List[Tuple[int, str, str, bool]],
                                              List[Tuple[int, str, int, str]],
                                              Dict[str, int]]:
    """Plan the normalization by canonical-URL group. Returns three values:

    - `to_rename`: tuples (expr_id, old_url, new_url, promoted). The row is
      UPDATE'd in place; `promoted` marks the winner of a collision group.
    - `to_merge`: tuples (dup_id, dup_url, canon_id, canon_url). The
      duplicate is merged into the canonical row and deleted.
    - `stats`: {'collision_groups': N} — groups with several variants.

    Only planning columns are selected (ids, urls, presence flags) — the
    html/readable payloads of the whole land are never materialized in RAM.
    Rows already holding their canonical URL are stable (normalize_url is
    idempotent) and never appear in a variant group; when SEVERAL rows share
    the same already-canonical URL (legacy exact duplicates), the richest one
    is kept and its siblings are merged into it.
    """
    Expr = model.Expression
    rows = list(Expr.select(
        Expr.id, Expr.url,
        Expr.html.is_null(False).alias('has_html'),
        (Expr.readable.is_null(False) & (Expr.readable != ''))
        .alias('has_readable'),
        Expr.relevance, Expr.fetched_at,
    ).where(Expr.land == land).dicts())

    by_url: Dict[str, List[Dict]] = {}
    for r in rows:
        by_url.setdefault(r['url'], []).append(r)
    url_to_row: Dict[str, Dict] = {u: rs[0] for u, rs in by_url.items()}

    groups: Dict[str, List[Dict]] = {}
    for r in rows:
        new_url = normalize_url(r['url'])
        if new_url != r['url']:
            groups.setdefault(new_url, []).append(r)

    to_rename: List[Tuple[int, str, str, bool]] = []
    to_merge: List[Tuple[int, str, int, str]] = []
    collision_groups = 0

    # Legacy exact duplicates of an already-canonical URL: keep the richest
    # row, merge its siblings into it. Rows whose URL still changes are
    # covered by the variant groups below.
    for url, dup_rows in by_url.items():
        if len(dup_rows) < 2 or normalize_url(url) != url:
            continue
        winner = max(dup_rows, key=_promotion_key)
        url_to_row[url] = winner   # variant merges must target the winner
        for m_row in dup_rows:
            if m_row['id'] != winner['id']:
                to_merge.append((m_row['id'], m_row['url'],
                                 winner['id'], url))
        collision_groups += 1

    for new_url, members in groups.items():
        holder = url_to_row.get(new_url)
        if holder is not None:
            # a row already holds the canonical URL: merge every variant
            for m_row in members:
                to_merge.append((m_row['id'], m_row['url'],
                                 holder['id'], new_url))
        else:
            # no holder: promote the richest variant, merge the others
            winner = max(members, key=_promotion_key)
            to_rename.append((winner['id'], winner['url'], new_url,
                              len(members) > 1))
            for m_row in members:
                if m_row['id'] != winner['id']:
                    to_merge.append((m_row['id'], m_row['url'],
                                     winner['id'], new_url))
        if len(members) > 1:
            collision_groups += 1

    # Sorted by id: _collect_pairs walks dicts built from a SELECT with no
    # ORDER BY, so without this the plan order -- and therefore the mapping,
    # the execution order and the --limit slice -- would depend on SQLite's
    # query plan. The key is total: an id belongs to exactly one of the two
    # lists (a group winner is renamed, a duplicate is merged, never both).
    to_rename.sort(key=lambda row: row[0])
    merged = sorted(_resolve_chains(to_merge), key=lambda row: row[0])
    return to_rename, merged, {'collision_groups': collision_groups}


def _resolve_chains(
    pairs: List[Tuple[int, str, int, str]]
) -> List[Tuple[int, str, int, str]]:
    """Resolve duplicate→canonical chains so each merge target is stable.

    If A→B and B→C are both candidate merges, deleting B before merging A
    would create a dangling reference; walk the chain so A merges directly
    into C. Since `normalize_url` is idempotent a merge target can never be
    a duplicate itself — kept as defense in depth. Drops cycles.
    """
    direct = {d: (c, cu) for d, _du, c, cu in pairs}
    dup_url = {d: du for d, du, _c, _cu in pairs}
    dup_ids = set(direct.keys())

    resolved = []
    for dup_id in direct:
        seen = {dup_id}
        # Optional[int]: the cycle guard below sets it to None to signal
        # "drop this chain", which is exactly what the checker flagged.
        canon_id: Optional[int]
        canon_id, canon_url = direct[dup_id]
        while canon_id in dup_ids:
            if canon_id in seen:  # cycle
                canon_id = None
                break
            seen.add(canon_id)
            canon_id, canon_url = direct[canon_id]
        if canon_id is None or canon_id == dup_id:
            continue
        resolved.append((dup_id, dup_url[dup_id], canon_id, canon_url))
    return resolved


def _trash_addresses(land: model.Land, after: int = 0) -> Tuple[Set[str], int]:
    """The normalized addresses of the trash of `land` (`removedexpression`)
    whose row id is above `after`, and the largest id read (`after` when
    there is none).

    The trash keeps the raw address of the page removed, often a variant on
    a land not normalized yet: compared on its normalized form, it refuses
    the canonical address of that page as well. Ids only grow
    (AUTOINCREMENT): a second read with `after` takes the rows put in the
    trash since the first.
    """
    trash = model.RemovedExpression
    addresses: Set[str] = set()
    last = after
    for row_id, url in (trash.select(trash.id, trash.url)
                        .where((trash.land == land) & (trash.id > after))
                        .tuples()):
        addresses.add(normalize_url(url))
        last = max(last, row_id)
    return addresses, last


def _rename_one(expr: model.Expression, new_url: str, reset_status: bool) -> None:
    """Rename an Expression in place to its canonical URL.

    Updates `domain` because the new URL may have a different host, and
    fills `original_url` for provenance. Only those columns are written,
    with `http_status` and `fetched_at` under `reset_status`: the rest of
    the row may have been changed by another writer since it was loaded.
    """
    written = [model.Expression.url, model.Expression.domain,
               model.Expression.original_url]
    raw_url = expr.url
    domain_name = core.get_domain_name(new_url)
    domain, _ = model.Domain.get_or_create(name=domain_name)
    expr.url = new_url
    expr.domain = domain
    if expr.original_url is None:
        expr.original_url = raw_url
    if reset_status:
        expr.http_status = None
        expr.fetched_at = None
        written += [model.Expression.http_status, model.Expression.fetched_at]
    expr.save(only=written)


# Content/metadata fields copied to the canonical when its own value is
# empty and the duplicate's is not. relevance is deliberately excluded:
# `land consolidate` recomputes it deterministically from the merged content.
_BACKFILL_FIELDS = ('html', 'readable', 'title', 'description', 'keywords',
                    'lang', 'published_at', 'fetched_at', 'http_status',
                    'fetch_method', 'readable_at', 'approved_at', 'seorank')
# The text of a page and what is derived from it: a protected canonical page
# (`model.protected`) keeps them as they are, empty ones included.
_TEXT_FIELDS = frozenset({'html', 'readable', 'title', 'description',
                          'keywords', 'lang', 'readable_at', 'approved_at'})


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _backfill_if_empty(canonical: model.Expression,
                       duplicate: model.Expression,
                       reset_status: bool = False) -> int:
    """Fill the canonical's empty fields from the duplicate before deletion.

    Never overwrites a non-empty canonical field. With reset_status, the
    fetch-state fields stay untouched (a merge must not undo the reset
    applied to renamed expressions). (validllm, validmodel) move as a pair
    so the verdict stays traceable to the model that produced it.
    depth takes the minimum (the page is reachable at the shallowest depth
    observed). Returns the number of fields filled. Only the columns filled
    here are written: a non-empty field of the canonical is left as another
    writer may have set it since the row was loaded. A protected canonical
    page keeps its text fields (`_TEXT_FIELDS`), empty or not: filling them
    would rewrite what a researcher works on.
    """
    filled = 0
    written: List[str] = []
    skip = {'fetched_at', 'http_status'} if reset_status else set()
    if model.is_protected(canonical.id):
        skip |= _TEXT_FIELDS
    for field in _BACKFILL_FIELDS:
        if field in skip:
            continue
        if _is_empty(getattr(canonical, field)) and \
                not _is_empty(getattr(duplicate, field)):
            setattr(canonical, field, getattr(duplicate, field))
            written.append(field)
            filled += 1
    if _is_empty(canonical.validllm) and not _is_empty(duplicate.validllm):
        canonical.validllm = duplicate.validllm
        canonical.validmodel = duplicate.validmodel
        written += ['validllm', 'validmodel']
        filled += 1
    if duplicate.depth is not None and (canonical.depth is None
                                        or duplicate.depth < canonical.depth):
        canonical.depth = duplicate.depth
        written.append('depth')
        filled += 1
    if filled:
        canonical.save(only=written)
    return filled


_LINK_BACKFILL_FIELDS = ('context', 'dom', 'dom_html', 'kind_rule', 'origin')


def _absorb_link(survivor, doomed, lock_sink=None) -> None:
    """Fold a losing edge's metadata into the surviving one before deletion.

    When two expressions merge, an edge of the duplicate can collide with an
    edge of the canonical on the composite primary key. The loser is deleted —
    silently taking its ``context``/``dom`` with it since migration 012, and
    its ``kind`` since 014. Keeping a ``nav`` edge while destroying the
    ``body`` one would turn a URL canonicalisation into a precision
    regression, so the best kind wins and empty fields are filled in.

    A merge must not fail over metadata: an error is printed and let go. A
    lock failure is swallowed like the rest, after being handed to
    ``lock_sink``: the merge goes on, but the metadata it lost was lost to
    another writer. An error of the file itself (a full disk) is raised, and
    any error once SQLite has undone the transaction (no memory left): the
    deletions to come would be written alone.
    """
    try:
        from . import body_links
        changed = {}
        best = body_links.KIND_RANK.get(
            survivor.kind or body_links.KIND_DEFAULT, 0)
        challenger = body_links.KIND_RANK.get(
            doomed.kind or body_links.KIND_DEFAULT, 0)
        if challenger < best:
            changed['kind'] = doomed.kind
            changed['kind_rule'] = doomed.kind_rule
        for field in _LINK_BACKFILL_FIELDS:
            if field in changed:
                continue
            if _is_empty(getattr(survivor, field, None)) and \
                    not _is_empty(getattr(doomed, field, None)):
                changed[field] = getattr(doomed, field)
        if changed:
            link_model = model.ExpressionLink
            # A savepoint: the merge goes on after a failure caught here.
            with model.DB.atomic():
                link_model.update(**changed).where(
                    (link_model.source == survivor.source_id)
                    & (link_model.target == survivor.target_id)).execute()
    except Exception as exc:
        if not model.DB.connection().in_transaction or (
                model.is_file_error(exc) and not model.is_lock_error(exc)):
            raise
        if lock_sink is not None and model.is_lock_error(exc):
            lock_sink(exc)
        print(f"  link metadata absorption skipped: {redact_text(exc)}")


# The rows that go with the pages of `gone`, one line each, by page. A row that
# ties two of these pages is given once, so that a sum counts rows.
_LOSSES = {
    'media_lost': 'SELECT expression_id AS page FROM media'
                  ' WHERE expression_id IN (SELECT id FROM gone)',
    'paragraphs_lost': 'SELECT expression_id AS page FROM paragraph'
                       ' WHERE expression_id IN (SELECT id FROM gone)',
    'embeddings_lost': 'SELECT p.expression_id AS page FROM paragraph p'
                       ' JOIN paragraph_embedding e ON e.paragraph_id = p.id'
                       ' WHERE p.expression_id IN (SELECT id FROM gone)',
    'similarities_lost': 'SELECT s.expression_id AS page FROM paragraph s'
                         ' JOIN paragraph_similarity x ON x.source_paragraph_id = s.id'
                         ' WHERE s.expression_id IN (SELECT id FROM gone)'
                         ' UNION ALL SELECT t.expression_id FROM paragraph t'
                         ' JOIN paragraph_similarity x ON x.target_paragraph_id = t.id'
                         ' JOIN paragraph s ON s.id = x.source_paragraph_id'
                         ' WHERE t.expression_id IN (SELECT id FROM gone)'
                         ' AND s.expression_id NOT IN (SELECT id FROM gone)',
    'tagged_lost': 'SELECT expression_id AS page FROM taggedcontent'
                   ' WHERE expression_id IN (SELECT id FROM gone)',
    # Not lost by cascade: a merge moves them first, or drops them when the
    # canonical page has them already.
    'links_touched': 'SELECT source_id AS page FROM expressionlink'
                     ' WHERE source_id IN (SELECT id FROM gone)'
                     ' UNION ALL SELECT target_id FROM expressionlink'
                     ' WHERE target_id IN (SELECT id FROM gone)'
                     ' AND source_id NOT IN (SELECT id FROM gone)',
}


def _cascade_counts(expression_ids: Iterable[int]) -> Dict[int, Dict[str, int]]:
    """Count, page by page, the rows that deleting these pages removes.

    One query per table whatever the number of pages: the plan of a large
    land is made again inside the write transaction that applies it.
    """
    ids = list(expression_ids)
    counts = {ident: dict.fromkeys(_LOSSES, 0) for ident in ids}
    for key, rows in _LOSSES.items():
        for page, count in model.DB.execute_sql(
                'WITH gone(id) AS (SELECT value FROM json_each(?))'
                ' SELECT page, COUNT(*) FROM (%s) GROUP BY page' % rows,
                (json.dumps(ids),)):
            counts[page][key] = count
    return counts


def _merge_one(duplicate: model.Expression,
               canonical: model.Expression,
               reset_status: bool = False,
               lock_sink=None) -> Optional[Dict[str, int]]:
    """Remap links from duplicate → canonical, backfill the canonical's
    empty fields from the duplicate, then delete the duplicate.

    Returns None, having written nothing, when the duplicate is protected
    (`model.protected`: coded, corrected, to review or assigned). The
    plan leaves such a duplicate out; this is the guard against a mark
    written since the plan was made, not a second plan.
    The count opens the caller's transaction: from its first read on, SQLite
    refuses either this merge or the other writer.

    ``lock_sink`` goes to `_absorb_link`, the one step that swallows its
    own failures."""
    # What the delete below takes by CASCADE, counted before any write.
    doomed = _cascade_counts([duplicate.id])[duplicate.id]
    if model.is_protected(duplicate.id):
        return None

    Link = model.ExpressionLink
    remapped_in = dropped_in = remapped_out = dropped_out = 0

    # Incoming: target=duplicate → target=canonical
    incoming = list(Link.select().where(Link.target == duplicate))
    for link in incoming:
        src_id = link.source_id
        if src_id == canonical.id:
            Link.delete().where((Link.source == src_id)
                                & (Link.target == duplicate)).execute()
            dropped_in += 1
            continue
        survivor = Link.get_or_none((Link.source == src_id)
                                    & (Link.target == canonical))
        if survivor is not None:
            _absorb_link(survivor, link, lock_sink)
            Link.delete().where((Link.source == src_id)
                                & (Link.target == duplicate)).execute()
            dropped_in += 1
        else:
            Link.update(target=canonical).where(
                (Link.source == src_id)
                & (Link.target == duplicate)).execute()
            remapped_in += 1

    # Outgoing: source=duplicate → source=canonical
    outgoing = list(Link.select().where(Link.source == duplicate))
    for link in outgoing:
        tgt_id = link.target_id
        if tgt_id == canonical.id:
            Link.delete().where((Link.source == duplicate)
                                & (Link.target == tgt_id)).execute()
            dropped_out += 1
            continue
        survivor = Link.get_or_none((Link.source == canonical)
                                    & (Link.target == tgt_id))
        if survivor is not None:
            _absorb_link(survivor, link, lock_sink)
            Link.delete().where((Link.source == duplicate)
                                & (Link.target == tgt_id)).execute()
            dropped_out += 1
        else:
            Link.update(source=canonical).where(
                (Link.source == duplicate)
                & (Link.target == tgt_id)).execute()
            remapped_out += 1

    backfilled = _backfill_if_empty(canonical, duplicate, reset_status)

    # Provenance (migration 018): the queries that brought the duplicate
    # brought the canonical page, at the smallest depth and the earliest
    # date of the two. The duplicate's own rows then go by CASCADE.
    model.DB.execute_sql(
        "INSERT INTO expressionquery (expression_id, searchquery_id, depth,"
        " found_at) SELECT ?, searchquery_id, depth, found_at"
        " FROM expressionquery WHERE expression_id = ? AND true"
        " ON CONFLICT (expression_id, searchquery_id) DO UPDATE SET"
        " depth = CASE WHEN excluded.depth < expressionquery.depth"
        " THEN excluded.depth ELSE expressionquery.depth END,"
        " found_at = CASE WHEN excluded.found_at < expressionquery.found_at"
        " THEN excluded.found_at ELSE expressionquery.found_at END",
        (canonical.id, duplicate.id))

    duplicate.delete_instance()  # CASCADE on Media/Paragraph

    return {
        'remapped_in': remapped_in,
        'dropped_in': dropped_in,
        'remapped_out': remapped_out,
        'dropped_out': dropped_out,
        **doomed,
        'backfilled': backfilled,
    }


def plan_fingerprint(land: model.Land, reset_status: bool,
                     to_rename: List[Tuple[int, str, str, bool]],
                     to_merge: List[Tuple[int, str, int, str]],
                     doomed: Dict[int, Dict[str, int]]) -> str:
    """Digest of what a run is about to do, in the order it does it, with
    what each page merged takes away (`_LOSSES`)."""
    lines = ['%s|%d' % (land.name, reset_status)]
    lines += ['%d|%s|%s' % row[:3] for row in to_rename]
    lines += ['%d|%s|%d|%s|%s' % (*row, '|'.join(map(str, doomed[row[0]].values())))
              for row in to_merge]
    return hashlib.sha256('\n'.join(lines).encode()).hexdigest()[:16]


class _Plan(NamedTuple):
    """What a run is about to do, `limit` applied."""
    to_rename: List[Tuple[int, str, str, bool]]
    to_merge: List[Tuple[int, str, int, str]]
    losses: Dict[int, Dict[str, int]]
    annotated: List[Tuple[int, str, int, str]]
    refused: List[Tuple[str, str]]
    trash_read: int
    collision_groups: int
    summary: str
    fingerprint: str


def _make_plan(land: model.Land, limit: int, reset_status: bool) -> _Plan:
    """Read the land and decide every rename and merge. Writes nothing."""
    to_rename, to_merge, plan_stats = _collect_pairs(land)

    # The one count of the plan, per duplicate: what its merge would delete.
    # A duplicate that carries tagged excerpts leaves the plan here, in both
    # modes and before `limit` slices it: the budget goes to merges that can
    # run, and reruns converge.
    doomed = _cascade_counts(row[0] for row in to_merge)
    protected = {ident for ident, in model.protected_ids().where(
        model.Expression.land == land).tuples()}
    annotated = [row for row in to_merge if row[0] in protected]
    to_merge = [row for row in to_merge if row[0] not in protected]
    # A canonical URL of the trash is taken by no page (Z7): its rename,
    # or its promotion and the merges into the winner, leave the plan here,
    # in both modes and before `limit`.
    in_trash, trash_read = _trash_addresses(land)
    trashed = {row[0] for row in to_rename if row[2] in in_trash}
    refused = ([(row[1], row[2]) for row in to_rename if row[0] in trashed]
               + [(row[1], row[3]) for row in to_merge if row[2] in trashed])
    to_rename = [row for row in to_rename if row[0] not in trashed]
    to_merge = [row for row in to_merge if row[2] not in trashed]
    kept_note = (f', {len(annotated)} annotated duplicates kept'
                 if annotated else '')
    summary = (f'  {len(to_rename)} URLs to rename, {len(to_merge)} duplicates to merge'
               f' ({plan_stats["collision_groups"]} collision groups){kept_note}.')

    if limit:
        # A cap on GROUPS, not on elementary operations. The previous formula
        # spent the budget on renames first, so on a land with more pending
        # renames than `limit` no merge ever ran -- and merges are the risky
        # half (edge remapping, backfill, cascading delete), precisely the one
        # an operator slices in order to rehearse. Selecting whole groups also
        # preserves the invariant that a collision group is never split.
        keep_canonical = {row[2] for row in to_rename[:limit]}
        keep_canonical |= {row[3] for row in to_merge[:limit]}
        chosen = sorted(keep_canonical)[:limit]
        to_rename = [row for row in to_rename if row[2] in chosen]
        to_merge = [row for row in to_merge if row[3] in chosen]

    return _Plan(to_rename, to_merge, doomed, annotated, refused, trash_read,
                 plan_stats['collision_groups'], summary,
                 plan_fingerprint(land, reset_status, to_rename, to_merge, doomed))


def normalize_land(land: model.Land,
                   dry_run: bool = False,
                   limit: int = 0,
                   reset_status: bool = False,
                   verbose: bool = False,
                   mapping_sink=None,
                   expect: Optional[str] = None,
                   review: Optional[Callable[[_Plan], Any]] = None,
                   ) -> Optional[Dict[str, int]]:
    """Apply the URL normalization pipeline retroactively to a Land.

    `review` receives the plan of a simulation, or that of a real run when
    there is anything to do; no lock is held meanwhile. A real run is reviewed
    when it answers True, or when `expect` gives the fingerprint of a
    simulation. It is then one write transaction: the plan is made again under
    the lock, nothing is written unless it is the one reviewed, and an
    interruption undoes all of it. None is returned when the plan is another
    one or when `review` answers False. Without a review, each rename and each
    merge is a transaction of its own, and an interruption keeps those made.

    Returns a dict with operation counts. When `dry_run=True`, no DB write
    occurs. A simulation counts the plan (`renamed`, `promoted`, `merged`,
    `collision_groups`), the rows the merges would delete by CASCADE
    (`media_lost`, `paragraphs_lost`, `embeddings_lost`, `similarities_lost`,
    `tagged_lost`) and the links they would move or drop (`links_touched`).
    It remaps no link and backfills nothing: `remapped_*`, `dropped_*` and
    `backfilled` stay at 0 and mean "not simulated", not "none".

    `annotated_kept` counts the duplicates left unmerged because they are
    protected (`model.protected`: coded, corrected, to review or
    assigned), in a simulation as in a real run. They leave the plan
    before `limit` applies: `limit` caps groups that can be merged, and
    `annotated_kept` covers the whole land on every run. They are not sent
    to `mapping_sink`. A real run counts again at the head of each merge
    transaction (`_merge_one`): a duplicate annotated since the plan is kept
    and counted too, and its row is not sent to the sink. `tagged_lost`
    therefore stays at 0.

    `refused_removed` counts the operations refused because their
    canonical URL is an address of the trash (`_trash_addresses`, on the
    normalized form of its addresses): a rename, or a promotion and the
    merges of its group into the winner.
    They leave the plan before `limit` applies and are not sent to
    `mapping_sink`. A real run reads the trash again in the transaction of
    each rename: a rename refused then is counted too, and the merges into
    that row are left as they are.

    `mapping_sink` receives, in a real run, the operations that succeeded,
    after their transaction; in a simulation, the plan.

    `skipped` counts the renames and merges that failed or found their row
    gone, and the merges into a winner whose promotion failed: that row
    keeps its variant address, so nothing is merged into it.

    `lock_errors` counts the writes that failed on a lock held by another
    writer (`model.is_lock_error`). A rename or a merge it stopped is in
    `skipped` as well; a link whose metadata could not be absorbed is counted
    here only, since its merge went on.
    """
    print(f'Scanning land "{land.name}" for URL normalization...', flush=True)
    if dry_run or expect is None:
        plan = _make_plan(land, limit, reset_status)
        print(plan.summary, flush=True)
        if dry_run or review is None or not plan.to_rename + plan.to_merge:
            if dry_run and review is not None:
                review(plan)
            return _apply_plan(land, plan, dry_run, reset_status, verbose, mapping_sink)
        if not review(plan):
            return None
        expect = plan.fingerprint
    with model.DB.atomic('IMMEDIATE'):
        plan = _make_plan(land, limit, reset_status)
        if plan.fingerprint != expect:
            print(f'Refused: the plan is not the one expected (fingerprint '
                  f'{plan.fingerprint}): preview again', flush=True)
            return None
        return _apply_plan(land, plan, dry_run, reset_status, verbose, mapping_sink)


def _apply_plan(land: model.Land, plan: _Plan, dry_run: bool, reset_status: bool,
                verbose: bool, mapping_sink) -> Dict[str, int]:
    """Do what the plan says, or count it (`dry_run`); see `normalize_land`."""
    to_rename, to_merge, doomed = plan.to_rename, plan.to_merge, plan.losses
    annotated, refused, trash_read = plan.annotated, plan.refused, plan.trash_read
    in_one = model.DB.in_transaction()

    totals = {
        'renamed': 0,
        'promoted': 0,
        'merged': 0,
        'collision_groups': plan.collision_groups,
        'remapped_in': 0,
        'dropped_in': 0,
        'remapped_out': 0,
        'dropped_out': 0,
        'media_lost': 0,
        'paragraphs_lost': 0,
        'embeddings_lost': 0,
        'similarities_lost': 0,
        'tagged_lost': 0,
        'links_touched': 0,
        'backfilled': 0,
        'skipped': 0,
        'lock_errors': 0,
        'annotated_kept': 0,
        'refused_removed': len(refused),
    }

    def _emit(old_id, new_id, old_url, canonical_url):
        """Report one id/url change. A sink, not a path: the pipeline stays
        free of file I/O so a test can pass `list.append`."""
        if mapping_sink is not None:
            mapping_sink((old_id, new_id, old_url, canonical_url))

    def _count_lock(exc):
        """Count one failure when it is a lock held by another writer."""
        if model.is_lock_error(exc):
            totals['lock_errors'] += 1

    def _stop_on_file_error(exc):
        """Undo a run made in one transaction when the file fails, not the
        page (a full disk). SQLite may have rolled back the transaction by
        then: what comes next would be written without what came before."""
        connection = model.DB.connection()
        if not in_one or (connection.in_transaction and not model.is_file_error(exc)):
            return
        if not connection.in_transaction:
            connection.execute('BEGIN')  # `atomic` has one to roll back.
        raise model.file_error_behind(exc) or exc

    def _keep(dup_url, canonical_url):
        """Count one annotated duplicate left as it is."""
        totals['annotated_kept'] += 1
        if verbose:
            print(f'  KEEP {redact_url(dup_url)}\n      annotated duplicate of '
                  f'{redact_url(canonical_url)}', flush=True)

    if verbose:
        for old_url, canonical_url in refused:
            print(f'  REFUSE {redact_url(old_url)}\n      -> {redact_url(canonical_url)} '
                  f'(address in the trash)', flush=True)

    # Rows whose rename the trash refused during the run, or whose rename
    # failed: they keep their variant address, and no merge goes into them.
    refused_rows: Set[int] = set()
    failed_rows: Set[int] = set()
    for expr_id, old_url, new_url, promoted in to_rename:
        label = 'PROMOTE' if promoted else 'RENAME'
        if dry_run:
            # old_id == new_id marks a renaming: the row survives, its URL
            # moved. A simulation reports its plan.
            _emit(expr_id, expr_id, old_url, new_url)
            totals['renamed'] += 1
            totals['promoted'] += 1 if promoted else 0
            if verbose:
                print(f'  {label} {redact_url(old_url)}\n      -> {redact_url(new_url)}',
                      flush=True)
            continue
        expr = model.Expression.get_or_none(model.Expression.id == expr_id)
        if expr is None:
            totals['skipped'] += 1
            continue
        try:
            with model.DB.atomic():
                removed = new_url in _trash_addresses(land, trash_read)[0]
                if not removed:
                    _rename_one(expr, new_url, reset_status)
            if removed:
                totals['refused_removed'] += 1
                refused_rows.add(expr_id)
                continue
            _emit(expr_id, expr_id, old_url, new_url)
            totals['renamed'] += 1
            totals['promoted'] += 1 if promoted else 0
            if verbose:
                print(f'  {label} {redact_url(old_url)} -> {redact_url(new_url)}', flush=True)
        except Exception as exc:
            print(f'  ! rename failed for id={expr_id}: {redact_text(exc)}', flush=True)
            totals['skipped'] += 1
            _count_lock(exc)
            _stop_on_file_error(exc)
            # A promoted winner keeps its variant address: no merge into it.
            failed_rows.add(expr_id)

    # Neither reported to the sink nor merged, whatever `limit` is.
    for _dup_id, dup_url, _canon_id, canon_url in annotated:
        _keep(dup_url, canon_url)

    for dup_id, dup_url, canon_id, canon_url in to_merge:
        if dry_run:
            _emit(dup_id, canon_id, dup_url, canon_url)
            totals['merged'] += 1
            for k, count in doomed[dup_id].items():
                totals[k] += count
            if verbose:
                print(f'  MERGE {redact_url(dup_url)}\n      -> {redact_url(canon_url)}',
                      flush=True)
            continue
        if canon_id in refused_rows:
            totals['refused_removed'] += 1
            continue
        if canon_id in failed_rows:
            print(f'  ! merge skipped for id={dup_id}: the rename of '
                  f'id={canon_id} failed', flush=True)
            totals['skipped'] += 1
            continue
        # Re-fetch by id: sees the state accumulated by previous merges
        # into the same canonical, and skips rows that disappeared.
        duplicate = model.Expression.get_or_none(model.Expression.id == dup_id)
        canonical = model.Expression.get_or_none(model.Expression.id == canon_id)
        if duplicate is None or canonical is None:
            totals['skipped'] += 1
            continue
        try:
            with model.DB.atomic():
                stats = _merge_one(duplicate, canonical, reset_status,
                                   lock_sink=_count_lock)
            if stats is None:
                # Annotated since the plan was made: kept like the others.
                _keep(dup_url, canon_url)
                continue
            _emit(dup_id, canon_id, dup_url, canon_url)
            totals['merged'] += 1
            for k in ('remapped_in', 'dropped_in', 'remapped_out',
                      'dropped_out', 'media_lost', 'paragraphs_lost',
                      'embeddings_lost', 'similarities_lost',
                      'tagged_lost', 'links_touched', 'backfilled'):
                totals[k] += stats[k]
            if verbose:
                print(f'  MERGE {redact_url(dup_url)} -> {redact_url(canon_url)} '
                      f'(in {stats["remapped_in"]}+{stats["dropped_in"]} / '
                      f'out {stats["remapped_out"]}+{stats["dropped_out"]})',
                      flush=True)
        except Exception as exc:
            print(f'  ! merge failed for id={dup_id}: {redact_text(exc)}', flush=True)
            totals['skipped'] += 1
            _count_lock(exc)
            _stop_on_file_error(exc)

    return totals
