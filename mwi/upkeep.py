"""Upkeep of a land: `land resolution`, `land redomain`, `land malformed`.

`resolution` measures, platform by platform, what the stored HTML adds to the
address when a page is given its domain; it writes nothing. `redomain` and
`malformed` work in two steps: a dry run computes a plan and its fingerprint,
a real run takes that fingerprint with `--expect` and refuses when the plan it
computes again is another one.

Each verb prints one machine line, `Report: {json}`, last; `--report PATH`
also writes every row as CSV.
"""
import csv
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from typing import Any
from urllib.parse import urlsplit

from . import core, model, trash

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
             'platforms': platforms, 'samples': shown})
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
        stored HTML gives (`heuristic update --html`); `refused` when the
        address has no host to make a domain of.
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
        'top': [{'old': old, 'new': new, 'pages': n}
                for (old, new), n in top],
        **({} if dry else {'moved': moved, 'already_moved': len(done),
                           'skipped': skipped})})
    return 1
