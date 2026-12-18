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
import json
from collections import defaultdict
from typing import Any
from urllib.parse import urlsplit

from . import core, model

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
