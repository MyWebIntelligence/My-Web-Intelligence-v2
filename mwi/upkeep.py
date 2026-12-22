"""Upkeep of a land: `land resolution`, `land redomain`, `land malformed`,
`land unshorten`.

`resolution` measures, platform by platform, what the stored HTML adds to the
address when a page is given its domain; it writes nothing. `redomain` and
`malformed` work in two steps: a dry run computes a plan and its fingerprint,
a real run takes that fingerprint with `--expect` and refuses when the plan it
computes again is another one.

Each verb prints one machine line, `Report: {json}`, last, where the credentials
of an address are masked; `--report PATH` also writes every row as CSV, whole.
"""
import asyncio
import contextlib
import csv
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from typing import Any
from urllib.parse import urlsplit

import aiohttp
from peewee import fn

import settings

from . import core, model, shorteners, trash
from .redaction import redact_domain, redact_text, redact_url

Row = dict[str, Any]

SAMPLES = 3  # pages shown per platform by `land resolution`


class Refused(ValueError):
    """The reason why nothing was written."""


def _land(args: core.Namespace) -> model.Land:
    land = model.Land.get_or_none(model.Land.name == args.name)
    if land is None:
        raise Refused('land "%s" not found' % args.name)
    return land


def _write_csv(args: core.Namespace, columns: tuple, rows: list) -> None:
    """Write the rows to `--report`, when it is given."""
    path = getattr(args, 'report', None)
    if not path:
        return
    with open(path, 'w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, columns, restval='')
        writer.writeheader()
        writer.writerows(rows)


def _report(values: Row) -> None:
    print('Report: ' + json.dumps(values, ensure_ascii=False))


def bare_address(url: str) -> str:
    """An address without its query, fragment or credentials."""
    parts = urlsplit(url)
    host = parts.netloc.rsplit('@', 1)[-1]
    return '%s://%s%s' % (parts.scheme, host, parts.path)


def _platform(url: str, suffixes: list) -> str | None:
    """The platform of the heuristics table that hosts `url`, or None."""
    host = core._host_key(url)
    return next((s for s in suffixes
                 if host == s or host.endswith('.' + s)), None)


def _share(part: int, whole: int) -> float | None:
    """A rate, or None when there is nothing to measure it on."""
    return round(part / whole, 4) if whole else None


RESOLUTION_COUNTS = ('pages', 'with_html', 'without_html', 'read',
                     'by_address', 'signal', 'changed')
RESOLUTION_COLUMNS = (
    'row', 'platform', *RESOLUTION_COUNTS, 'rate_read', 'rate_pages',
    'page_id', 'address', 'domain_by_address', 'domain_by_html')


def resolution(args: core.Namespace) -> int:
    """Measure what stored HTML adds to the domain of platform pages.

    Every page of the land hosted by a platform of the heuristics table is
    counted, with or without HTML: a platform without any HTML keeps its
    line, and its rate is unknown, not zero.

    Args:
        args: `name` (land), `limit` (pages whose HTML is read; the others
            are still counted), `report` (CSV path).

    Returns:
        int: 1, with the report printed; 0 when the land is unknown or the
        limit is below 1. Nothing is written to the base.
    """
    try:
        land = _land(args)
        limit = getattr(args, 'limit', None)
        if limit is not None and limit < 1:
            raise Refused('--limit must be at least 1')
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    con = model.DB.connection()
    # In table order, as `core._platform_rule` does: the first suffix wins.
    suffixes = list(core._platform_heuristics())
    found: dict = defaultdict(lambda: dict.fromkeys(RESOLUTION_COUNTS, 0))
    samples: dict = defaultdict(list)
    read = 0
    pages = con.execute(
        "SELECT id, url, html IS NOT NULL AND html <> '' FROM expression"
        ' WHERE land_id = ? ORDER BY id', (land.id,)).fetchall()
    for ident, url, has_html in pages:
        platform = _platform(url, suffixes)
        if platform is None:
            continue
        line = found[platform]
        line['pages'] += 1
        line['with_html' if has_html else 'without_html'] += 1
        by_address = core.domain_from_url(url)
        line['by_address'] += '/' in by_address
        if not has_html or (limit is not None and read >= limit):
            continue
        read += 1
        line['read'] += 1
        html = con.execute('SELECT html FROM expression WHERE id = ?',
                           (ident,)).fetchone()[0]
        by_html = core.domain_from_html(url, html)
        if by_html is None:
            continue
        line['signal'] += 1
        if by_html == by_address:
            continue
        line['changed'] += 1
        if len(samples[platform]) < SAMPLES:
            samples[platform].append({
                'page_id': ident, 'address': bare_address(url),
                'domain_by_address': by_address, 'domain_by_html': by_html})
    platforms = [
        {'platform': name, **line,
         'rate_read': _share(line['changed'], line['read']),
         'rate_pages': _share(line['changed'], line['pages'])}
        for name, line in sorted(found.items(),
                                 key=lambda kv: (-kv[1]['pages'], kv[0]))]
    shown = [{'platform': line['platform'], **sample}
             for line in platforms for sample in samples[line['platform']]]
    _write_csv(args, RESOLUTION_COLUMNS,
               [{'row': 'platform', **line} for line in platforms]
               + [{'row': 'sample', **line} for line in shown])
    totals = {key: sum(line[key] for line in found.values())
              for key in RESOLUTION_COUNTS}
    print('%d page(s) in the land, %d on %d listed platform(s)'
          % (len(pages), totals['pages'], len(platforms)))
    _report({'land_pages': len(pages), **totals,
             'rate_read': _share(totals['changed'], totals['read']),
             'rate_pages': _share(totals['changed'], totals['pages']),
             'platforms': platforms,
             'samples': [{**line, 'domain_by_address': redact_domain(line['domain_by_address']),
                          'domain_by_html': redact_domain(line['domain_by_html'])}
                         for line in shown]})
    return 1


# --- land redomain ----------------------------------------------------------

BATCH = 500  # pages written, and journaled, in one transaction
TOP = 25  # transitions shown on screen; the file holds every row
REDOMAIN_COLUMNS = ('page_id', 'address', 'old_domain', 'new_domain',
                    'decision')


def _redomain_rows(con: sqlite3.Connection, land_id: int) -> tuple:
    """The pages whose stored domain is not the one their address gives.

    Returns:
        The number of pages read, and one row per differing page with its
        decision: `move`; `kept_html` when the stored domain is the one the
        stored HTML gives (`heuristic update --html`), or an author the page
        named when it was read and its address does not (a YouTube video,
        `core.found_in_page`); `refused` when the address has no host to make
        a domain of.
    """
    rows = []
    pages = con.execute(
        'SELECT e.id, e.url, e.domain_id, d.name FROM expression e'
        ' LEFT JOIN domain d ON d.id = e.domain_id'
        ' WHERE e.land_id = ? ORDER BY e.id', (land_id,)).fetchall()
    for ident, url, old_id, old in pages:
        new = core.domain_from_url(url)
        if new == old:
            continue
        decision = 'move'
        if not new:
            decision = 'refused'
        elif core._is_opaque(url):
            html = con.execute('SELECT html FROM expression WHERE id = ?',
                               (ident,)).fetchone()[0]
            if html and core.domain_from_html(url, html) == old:
                decision = 'kept_html'
            elif core.found_in_page(url, old):
                decision = 'kept_html'
        rows.append({'page_id': ident, 'address': url, 'old_id': old_id,
                     'old_domain': old, 'new_domain': new,
                     'decision': decision})
    return len(pages), rows


def plan_fingerprint(land: str, moves: list) -> str:
    """Digest of a plan: the land, then `id|address|old|new` by number."""
    lines = [land] + ['%d|%s|%s|%s' % (r['page_id'], r['address'],
                                       r['old_domain'], r['new_domain'])
                      for r in sorted(moves, key=lambda r: r['page_id'])]
    return hashlib.sha256('\n'.join(lines).encode()).hexdigest()[:16]


def _already_moved(con: sqlite3.Connection, land_id: int, plan: str,
                   left: set) -> list:
    """The pages an interrupted run of `plan` moved, with their former domain.

    Read from the journal, where each batch wrote the former domain of its
    pages. `left` are the pages that still differ: they are not done.
    """
    former = {}
    for (detail,) in con.execute(
            "SELECT detail FROM journal WHERE action = 'redomain'"
            ' AND land_id = ? ORDER BY id', (land_id,)):
        entry = json.loads(detail)
        if entry['plan'] == plan:
            former.update({ident: old for ident, old in entry['moved']})
    done = []
    for ident, old_id in former.items():
        found = con.execute(
            'SELECT e.url, d.name, (SELECT name FROM domain WHERE id = ?)'
            ' FROM expression e JOIN domain d ON d.id = e.domain_id'
            ' WHERE e.id = ? AND e.land_id = ?',
            (old_id, ident, land_id)).fetchone()
        if found is not None and ident not in left:
            done.append({'page_id': ident, 'address': found[0],
                         'new_domain': found[1], 'old_domain': found[2]})
    return done


def _domain_id(con: sqlite3.Connection, name: str) -> int:
    found = con.execute('SELECT id FROM domain WHERE name = ?',
                        (name,)).fetchone()
    return found[0] if found else model.Domain.create(name=name).id


def redomain(args: core.Namespace) -> int:
    """Give the pages of a land the domain their address gives.

    A dry run computes the plan, writes nothing and prints its fingerprint.
    A real run needs it in `expect`: the plan is computed again, and any
    page added, gone or changed since refuses the whole run. Pages are then
    written by batches of 500, each in its own transaction with its line in
    the journal, and only while their address and former domain are those of
    the plan. A run cut between two batches resumes with the same `expect`:
    the journal says what was done, and what was done plus what is left must
    be the confirmed plan.

    Args:
        args: `name` (land), `dry_run`, `expect` (fingerprint), `report`
            (CSV path), `by` and `by_name`.

    Returns:
        int: 1 when the plan was shown or applied; 0 with the reason when the
        land is unknown or the plan is not the one expected.
    """
    con = model.DB.connection()
    dry = core.get_dryrun(args)
    try:
        land = _land(args)
        read, rows = _redomain_rows(con, land.id)
        moves = [r for r in rows if r['decision'] == 'move']
        plan = plan_fingerprint(land.name, moves)
        done: list = []
        if not dry:
            expect = getattr(args, 'expect', None)
            if not expect:
                raise Refused('give the fingerprint of the dry run with'
                              ' --expect')
            if expect != plan:
                done = _already_moved(con, land.id, expect,
                                      {r['page_id'] for r in rows})
                if not done or plan_fingerprint(land.name,
                                                done + moves) != expect:
                    raise Refused('the plan changed since the preview'
                                  ' (fingerprint %s): preview again' % plan)
                plan = expect
                print('Resuming: %d page(s) already moved' % len(done))
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    moved = skipped = 0
    for start in range(0, 0 if dry else len(moves), BATCH):
        written = []
        with trash.transaction(con):
            for r in moves[start:start + BATCH]:
                count = con.execute(
                    'UPDATE expression SET domain_id = ? WHERE id = ?'
                    ' AND land_id = ? AND url = ? AND domain_id IS ?',
                    (_domain_id(con, r['new_domain']), r['page_id'], land.id,
                     r['address'], r['old_id'])).rowcount
                if count:
                    written.append([r['page_id'], r['old_id']])
                else:
                    skipped += 1
            trash.journal(con, args, trash.stamp(trash.utc_now()), 'redomain',
                          land.id, land.id, land.name,
                          {'plan': plan, 'moved': written}, entity='land')
        moved += len(written)
        print('Moved: %d/%d' % (moved, len(moves)), flush=True)
    _write_csv(args, REDOMAIN_COLUMNS,
               [{key: r[key] for key in REDOMAIN_COLUMNS} for r in rows])
    counts = Counter((r['old_domain'], r['new_domain']) for r in moves)
    top = sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))[:TOP]
    _report({
        'dry_run': dry, 'plan': plan, 'pages': read, 'to_move': len(moves),
        'kept_html': sum(r['decision'] == 'kept_html' for r in rows),
        'refused': sum(r['decision'] == 'refused' for r in rows),
        'less_precise': sum('/' in (r['old_domain'] or '')
                            and '/' not in r['new_domain'] for r in moves),
        'transitions': len(counts),
        'top': [{'old': old and redact_domain(old), 'new': redact_domain(new), 'pages': n}
                for (old, new), n in top],
        **({} if dry else {'moved': moved, 'already_moved': len(done),
                           'skipped': skipped})})
    return 1


# --- land malformed ---------------------------------------------------------

SHOWN = 50  # addresses shown on screen; the file holds every one
MALFORMED_COLUMNS = ('page_id', 'address', 'reason', 'cited_by', 'decision')
# The order is the rule: an address has the first reason that fits.
KEPT = ('read', 'protected', 'seed', 'cited')


def _malformed_rows(land: model.Land) -> list:
    """Every malformed address of the land, with what is made of it.

    Malformed: `)(`, `](`, `)[` or `javascript:` in the address, or more
    opening than closing parentheses. Only a page that was never read,
    that no researcher touched (`model.protected`), that no one asked for
    (depth 0) and that no page cites is `unused`, hence removable.
    """
    page = model.Expression
    cited = (model.ExpressionLink
             .select(fn.COUNT(model.ExpressionLink.source))
             .where(model.ExpressionLink.target == page.id))
    opened, closed = (fn.LENGTH(page.url)
                      - fn.LENGTH(fn.REPLACE(page.url, mark, ''))
                      for mark in '()')
    signs = opened > closed
    for sign in (')(', '](', ')[', 'javascript:'):
        signs |= page.url.contains(sign)
    rows = []
    for r in (page
              .select(page.id, page.url, page.depth,
                      page.readable.is_null(False).alias('was_read'),
                      model.protected().alias('held'),
                      cited.alias('cited_by'))
              .where((page.land == land) & signs)
              .order_by(page.id).dicts()):
        reason = ('read' if r['was_read'] else 'protected' if r['held']
                  else 'seed' if r['depth'] == 0
                  else 'cited' if r['cited_by'] else 'unused')
        rows.append({'page_id': r['id'], 'address': r['url'],
                     'reason': reason, 'cited_by': r['cited_by'],
                     'decision': 'keep' if reason in KEPT else 'remove'})
    return rows


def malformed(args: core.Namespace) -> int:
    """Examine the malformed addresses of a land, send the unused ones to
    the trash.

    Removing a target is not removing a link: no link to a page still cited
    is touched, and the page stays. `land consolidate` rebuilds the links of
    the citing pages; an address it leaves uncited becomes removable.

    A dry run gives every address its reason and prints the fingerprint of
    the removal. A real run needs it in `expect`, and computes reasons and
    fingerprint again inside the write transaction: an address coded or
    cited since refuses the whole removal. Removed pages go to the trash
    (`land restore`), and their address stays out of the land.

    Args:
        args: `name` (land), `dry_run`, `expect` (fingerprint), `report`
            (CSV path), `by` and `by_name`.

    Returns:
        int: 1 when the plan was shown or applied; 0 with the reason when the
        land is unknown, the base lacks its cascades, or the addresses are
        not those of the preview.
    """
    con = model.DB.connection()
    dry = core.get_dryrun(args)
    now = trash.utc_now()
    try:
        land = _land(args)
        expect = getattr(args, 'expect', None)
        if not dry and not expect:
            raise Refused('give the fingerprint of the dry run with --expect')
        with contextlib.nullcontext() if dry else trash.transaction(con):
            rows = _malformed_rows(land)
            pages = trash.impact(con, land.id, [
                r['page_id'] for r in rows if r['decision'] == 'remove'])
            plan = trash.fingerprint(pages)
            if not dry:
                if expect != plan:
                    raise Refused('the addresses changed since the preview'
                                  ' (fingerprint %s): preview again' % plan)
                trash.archive_pages(con, args, land.id, pages, now)
    except (Refused, trash.Refused) as exc:
        print('Refused: %s' % exc)
        return 0
    _write_csv(args, MALFORMED_COLUMNS, rows)
    reasons = Counter(r['reason'] for r in rows)
    _report({
        'dry_run': dry, 'plan': plan, 'malformed': len(rows),
        'removable': reasons['unused'],
        **{reason: reasons[reason] for reason in KEPT},
        'shown': [{**r, 'address': redact_url(r['address'])}
                  for r in sorted(rows, key=lambda r: (r['decision'] == 'keep',
                                                       r['page_id']))[:SHOWN]],
        **({} if dry else {'removed': len(pages)})})
    return 1


# --- land unshorten ---------------------------------------------------------

UNSHORTEN_COLUMNS = ('page_id', 'address', 'destination', 'decision', 'into_id')
DECISIONS = ('renamed', 'merged', 'unresolved', 'protected', 'removed',
             'not_crawlable', 'error')


def _short_pages(land: model.Land) -> list:
    """(id, address) of the pages of the land at a shortened address, by number."""
    query = (model.Expression.select(model.Expression.id, model.Expression.url)
             .where(model.Expression.land == land)
             .order_by(model.Expression.id).tuples())
    return [(ident, str(url)) for ident, url in query if shorteners.is_short(str(url))]


def _walled_pages(land: model.Land) -> list:
    """The pages of the land, not protected, whose text is the notice of X."""
    text = model.Expression.readable
    query = (model.Expression.select()
             .where(model.Expression.land == land, text.is_null(False),
                    fn.length(text) < core._X_NOTICE_LENGTH,
                    ~model.protected())
             .order_by(model.Expression.id))
    return [page for page in query
            if core.is_walled(str(page.url), str(page.readable))]


async def _follow_all(pages: list) -> list:
    """Follow the shortened address of each page; one row per page."""
    rows: list = []
    semaphore = asyncio.Semaphore(max(1, int(settings.parallel_connections)))
    async with aiohttp.ClientSession() as session:
        async def one(ident: int) -> None:
            async with semaphore:
                page = model.Expression.get_or_none(model.Expression.id == ident)
                if page is None:
                    return
                row = {'page_id': ident, 'address': str(page.url),
                       'destination': '', 'into_id': ''}
                try:
                    decision, kept = await core.follow_short_address(
                        page, session, reset_status=page.fetched_at is not None)
                except Exception as exc:  # one page, not the run
                    print(f'Page #{ident} not followed: {redact_text(exc)}')
                    decision, kept = 'error', page
                if decision in ('renamed', 'merged'):
                    row['destination'] = str(kept.url)
                if decision == 'merged':
                    row['into_id'] = kept.id
                rows.append({**row, 'decision': decision})
        await asyncio.gather(*(one(ident) for ident, _ in pages))
    return sorted(rows, key=lambda r: r['page_id'])


def unshorten(args: core.Namespace) -> int:
    """Give the pages of a land at a shortened address the address it leads
    to, then take away the text of the pages that hold the notice of X.

    A dry run counts both, asks no shortener and writes nothing. A real run
    asks each shortener where it leads (`core.follow_short_address`): the
    page is renamed, or merged into the page of the land at its destination,
    each in its own transaction; a page already read is read again by the
    next crawl. Merges are not reversible: back the database up first.
    `--report` writes one row per shortened page.

    Args:
        args: `name` (land), `dry_run`, `limit` (pages followed at most),
            `report` (CSV path).

    Returns:
        int: 1 when the counts were shown or the run done; 0 with the reason
        when the land is unknown.
    """
    try:
        land = _land(args)
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    dry = core.get_dryrun(args)
    limit = core.get_arg_option('limit', args, set_type=int, default=None)
    pages = _short_pages(land)
    if limit:
        pages = pages[:limit]
    if dry:
        hosts = Counter(shorteners.host(url) for _, url in pages)
        _report({'dry_run': True, 'short': len(pages),
                 'hosts': dict(sorted(hosts.items(), key=lambda kv: (-kv[1], kv[0]))),
                 'walls': len(_walled_pages(land))})
        return 1
    rows = asyncio.run(_follow_all(pages))
    _write_csv(args, UNSHORTEN_COLUMNS, rows)
    emptied = 0
    for page in _walled_pages(land):
        with model.DB.atomic('IMMEDIATE'):
            if model.is_protected(page.id):
                continue
            page.save(only=core.empty_text(page))
            emptied += 1
    decisions = Counter(r['decision'] for r in rows)
    _report({'dry_run': False, 'short': len(pages),
             **{decision: decisions[decision] for decision in DECISIONS},
             'emptied': emptied})
    return 1
