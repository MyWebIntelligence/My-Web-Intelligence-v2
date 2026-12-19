"""Study of link coding on a land: `land linkdraw`, `land linkcode`.

`linkdraw` freezes a stratified, seeded sample of the links of a land in a
sheet (CSV) and its manifest (JSON): the evidence a coder needs, the reading
order, the links read twice, the links kept for the decision. It writes
nothing to the base. `linkcode` codes that sheet, by the rules of
`link_precode` (free, no network) or by the model of the settings (paid, under
a cap of calls that covers the retries). The predictions go to a file of
their own: the sheet never holds a prediction.

Each verb prints one machine line, `Report: {json}`, last.
"""
import csv
import hashlib
import json
import math
import os
import random
import tempfile
from collections import Counter, OrderedDict
from typing import Any

import settings

from . import core, link_coding, llm_openrouter, model
from .link_precode import MACRO_CODES, build_f, cit_derived_of, precode, status_of

Row = dict[str, Any]

PROTOCOL = 'link-study-1'
UNIT = ('one ordered pair of pages of the land, whatever the number of '
        'anchors; the evidence is that of the first anchor')
# The two axes are read apart: where the anchor sits, and whether it cites.
LABELS = {
    'version': 'links-1',
    'place': list(MACRO_CODES),
    'cites': ['no', 'undetermined', 'yes'],     # ordered, for the agreement
}
CITES = {'0': 'no', '1': 'yes', 'INDET': 'undetermined'}

# Code of the frame -> name of the stratum.
STRATA = {'0': 'page_only', '1': 'body'}
EXCLUSIONS = ('no_anchor_stored', 'anchor_not_found', 'page_without_html')

SECOND_SHARE = 0.2              # links read twice, per stratum
MAX_PER_STRATUM = 1000
CALLS_PER_LINK = 2              # place, then citation
TURNS = 3                       # tries of one link, all under --max-calls
MAX_CALLS = 100_000
CHARS_PER_TOKEN = 4             # a rule of thumb, announced as an estimate

SHEET_COLUMNS = (
    'item', 'source_id', 'target_id', 'source_url', 'target_url',
    'source_domain', 'target_domain', 'target_title', 'stratum', 'partition',
    'second', 'anchor_text', 'leaf_tag', 'context', 'dom', 'dom_html')
PREDICTION_COLUMNS = ('item', 'status', 'place_code', 'place', 'cites',
                      'confidence')


class Refused(ValueError):
    """The reason why nothing was written."""


def sha256(path: str) -> str:
    """Fingerprint of a file."""
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _report(values: Row) -> None:
    print('Report: ' + json.dumps(values, ensure_ascii=False))


def _land(args: core.Namespace) -> model.Land:
    land = model.Land.get_or_none(model.Land.name == args.name)
    if land is None:
        raise Refused('land "%s" not found' % args.name)
    return land


def _write_whole(path: str, columns: tuple, rows: list[Row]) -> None:
    """Write a CSV in one piece: a stopped run leaves no partial file."""
    with open(path + '.part', 'w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    os.replace(path + '.part', path)


# ---------------------------------------------------------------- linkdraw

def frame_of(land: model.Land, minrel: int) -> tuple[list[Row], str]:
    """The links of the land as `--fullhtml` exports them, in a total order.

    Returns:
        tuple: the rows sorted by source then target, and the fingerprint of
        what the draw depends on (pairs and strata).
    """
    from .export import Export
    with tempfile.TemporaryDirectory(prefix='mwi_frame_') as folder:
        path = os.path.join(folder, 'links.csv')
        Export('nodelinkcsv', land, minrel,
               fullhtml=True)._write_pageslinksfullhtml(path)
        rows = link_coding.load_frame(path)
    digest = hashlib.sha256()
    for row in rows:
        digest.update(('%s\t%s\t%s\n' % (
            row['Source'], row['Target'], row['weightbody'])).encode())
    return rows, digest.hexdigest()


class _Evidence:
    """Reads the evidence of a link, and says why it has none."""

    KEPT = 50                   # parsed pages held at once

    def __init__(self) -> None:
        self.names = {r[0]: r[1] for r in model.DB.execute_sql(
            'SELECT id, name FROM domain')}
        self.pages: OrderedDict[int, tuple] = OrderedDict()

    def _page(self, sid: int) -> tuple:
        if sid not in self.pages:
            row = model.DB.execute_sql(
                'SELECT url, html FROM expression WHERE id = ?',
                (sid,)).fetchone()
            self.pages[sid] = (
                link_coding.build_source_dommap(row[1], row[0])
                if row and row[1] else (None, None))
            while len(self.pages) > self.KEPT:
                self.pages.popitem(last=False)
        self.pages.move_to_end(sid)
        return self.pages[sid]

    def read(self, edge: Row) -> tuple[Row | None, str]:
        sid, tid = int(edge['Source']), int(edge['Target'])
        body = edge['weightbody'] == '1'
        source, target = (
            self.names.get(link_coding._int(edge[key])) or ''
            for key in ('source_domain_id', 'target_domain_id'))
        if body:
            found = link_coding.assemble_evidence(
                edge, dom_row=link_coding._body_dom_row(sid, tid),
                src_domain=source, tgt_domain=target)
            reason = 'no_anchor_stored'
        else:
            dommap, index = self._page(sid)
            found = link_coding.assemble_evidence(
                edge, dommap=dommap, hp_index=index,
                src_domain=source, tgt_domain=target)
            reason = ('page_without_html' if dommap is None
                      else 'anchor_not_found')
        if found['ctx_source'] == 'indet':
            return None, reason
        title = model.DB.execute_sql(
            'SELECT title FROM expression WHERE id = ?', (tid,)).fetchone()
        return {
            'source_id': sid, 'target_id': tid,
            'source_url': edge['source_url'], 'target_url': edge['target_url'],
            'source_domain': source, 'target_domain': target,
            'target_title': (title and title[0]) or '',
            'anchor_text': found['anchor_text'], 'leaf_tag': found['leaf_tag'],
            'context': found['context'], 'dom': found['dom'],
            'dom_html': found['dom_html']}, ''


def draw(frame: list[Row], seed: int, per_stratum: int,
         read: Any) -> tuple[list[Row], Row]:
    """Draw up to `per_stratum` links with evidence in each stratum.

    The permutation of a stratum depends on the seed and the stratum only, so
    a larger draw holds the smaller one. A link without evidence is left out
    with its reason and the next one takes its place. Half of each stratum is
    kept for the decision, and a fifth (one at least) is read twice.

    Args:
        frame: the links, in a total order.
        seed: the seed of every draw below.
        per_stratum: links aimed at in each stratum.
        read: gives the evidence of a link, or None and the reason.

    Returns:
        tuple: the rows in reading order, numbered from 1, and the counts of
        each stratum, an empty one included.
    """
    chosen: list[Row] = []
    counts: Row = {}
    for code, stratum in STRATA.items():
        pool = [r for r in frame if r['weightbody'] == code]
        random.Random('%s:%s' % (seed, stratum)).shuffle(pool)
        kept: list[Row] = []
        left: Counter = Counter()
        for edge in pool:
            if len(kept) == per_stratum:
                break
            found, reason = read(edge)
            if found is None:
                left[reason] += 1
            else:
                kept.append({**found, 'stratum': stratum, 'second': ''})
        # The permutation already is random: ranks are enough to split it.
        for rank, row in enumerate(kept):
            row['partition'] = 'decision' if rank % 2 else 'tuning'
        again = math.ceil(len(kept) * SECOND_SHARE)
        for row in random.Random('%s:%s:second' % (seed, stratum)).sample(
                kept, again):
            row['second'] = 'x'
        counts[stratum] = {
            'population': len(pool), 'examined': len(kept) + sum(left.values()),
            'drawn': len(kept), 'second': again,
            'excluded': {r: left[r] for r in EXCLUSIONS if left[r]}}
        chosen += kept
    random.Random('%s:order' % seed).shuffle(chosen)
    for number, row in enumerate(chosen, 1):
        row['item'] = number
    twice = [r for r in chosen if r['second']]
    random.Random('%s:second order' % seed).shuffle(twice)
    for number, row in enumerate(twice, 1):
        row['second'] = number
    return chosen, counts


def linkdraw(args: core.Namespace) -> int:
    """Freeze a sample of the links of a land, with its manifest.

    Args:
        args: `name` (land), `limit` (links per stratum), `seed`, `minrel`,
            `sheet` (CSV to write), `manifest` (JSON to write).

    Returns:
        int: 1, with the manifest printed; 0 when nothing could be drawn. The
        base is only read.
    """
    try:
        land = _land(args)
        limit = getattr(args, 'limit', None)
        if limit is None or not 1 <= limit <= MAX_PER_STRATUM:
            raise Refused('--limit (links per stratum) must be 1 to %d'
                          % MAX_PER_STRATUM)
        sheet = getattr(args, 'sheet', None)
        if not sheet:
            raise Refused('--sheet PATH is required')
        if os.path.exists(sheet):
            raise Refused('the sheet exists: a frozen sample is not replaced')
        seed = getattr(args, 'seed', None)
        seed = 42 if seed is None else seed
        minrel = getattr(args, 'minrel', None)
        minrel = 1 if minrel is None else minrel
        frame, fingerprint = frame_of(land, minrel)
        rows, strata = draw(frame, seed, limit, _Evidence().read)
        if not rows:
            raise Refused('no link with evidence: %s'
                          % json.dumps(strata, ensure_ascii=False))
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    _write_whole(sheet, SHEET_COLUMNS, rows)
    values = {
        'protocol': PROTOCOL, 'unit': UNIT, 'labels': LABELS,
        'seed': seed, 'per_stratum': limit, 'minrel': minrel,
        'links': len(frame), 'frame_sha256': fingerprint,
        'items': len(rows), 'second': sum(1 for r in rows if r['second']),
        'partitions': {p: sum(1 for r in rows if r['partition'] == p)
                       for p in ('tuning', 'decision')},
        'strata': strata, 'sheet_sha256': sha256(sheet)}
    if getattr(args, 'manifest', None):
        with open(args.manifest, 'w', encoding='utf-8') as handle:
            json.dump(values, handle, ensure_ascii=False, indent=2)
            handle.write('\n')
    print('%d links drawn out of %d' % (len(rows), len(frame)))
    _report(values)
    return 1


# ---------------------------------------------------------------- linkcode

def load_sheet(path: str | None, expected: str | None) -> list[Row]:
    """The rows of a frozen sheet; refused when its fingerprint is another."""
    if not path or not os.path.isfile(path):
        raise Refused('--sheet PATH: no such file')
    if not expected:
        raise Refused('--expect is required: the fingerprint of the sheet')
    if sha256(path) != expected:
        raise Refused('the sheet is not the one that was drawn')
    with open(path, newline='', encoding='utf-8') as handle:
        return list(csv.DictReader(handle))


def by_rules(row: Row) -> Row:
    """Code a link with the rules of `link_precode`: free, always the same."""
    facts = build_f(row['dom'], row['dom_html'], row['context'],
                    row['source_url'], row['target_url'],
                    src_domain=row['source_domain'],
                    tgt_domain=row['target_domain'])
    found = precode(facts)
    cites = cit_derived_of(status_of(found['code'], found['ref_target']))
    return {'item': row['item'], 'status': 'coded',
            'place_code': found['code'],
            'place': link_coding.macro_of(found['code']),
            'cites': CITES[str(cites)], 'confidence': found['confidence']}


def _evidence(row: Row) -> Row:
    """What the prompts read; neither the stratum nor the rules' verdict."""
    return {**{k: row[k] for k in ('source_url', 'target_url', 'target_title',
                                   'dom', 'dom_html', 'context', 'leaf_tag',
                                   'anchor_text')},
            'source_actor': row['source_domain'], 'target_typeactor': '',
            'is_external': row['source_domain'] != row['target_domain']}


def by_model(rows: list[Row], project: Row, name: str,
             max_calls: int) -> tuple[list[Row], Row]:
    """Code links with one model, never past `max_calls` requests.

    A link takes two calls, and only starts when both fit under the cap. A
    link whose answer is missing or unreadable waits for the next turn, so
    the retries spend the same cap and stop after `TURNS` turns.
    """
    budget = link_coding._Budget(max_calls)
    found: dict[str, Row] = {}
    waiting = rows
    turns = 0
    while waiting and turns < TURNS:
        if budget.calls + CALLS_PER_LINK > max_calls:
            break
        turns += 1
        failed = []
        for n, row in enumerate(waiting):
            if budget.calls + CALLS_PER_LINK > max_calls:
                failed += waiting[n:]
                break
            evidence = _evidence(row)
            place = link_coding.judge_location(evidence, name, budget, 1)
            cites = link_coding.judge_citation(evidence, project, name,
                                               budget, 1)
            if place is None or cites is None:
                failed.append(row)
                continue
            found[row['item']] = {
                'item': row['item'], 'status': 'coded',
                'place_code': place['code'], 'place': place['macro'],
                'cites': CITES[str(cites['cit'])],
                'confidence': place['confidence']}
        waiting = failed
    coded = [found.get(r['item'], {'item': r['item'], 'status': 'not_coded'})
             for r in rows]
    return coded, {'calls': budget.calls, 'turns': turns,
                   'tokens': dict(llm_openrouter.usage_totals)}


def linkcode(args: core.Namespace) -> int:
    """Code a frozen sheet by the rules or by the model of the settings.

    Args:
        args: `name` (land), `sheet` and `expect` (its fingerprint), `method`
            (`rules` or `llm`), `max_calls` (required by a real `llm` run),
            `dry_run` (counts the calls, sends nothing), `report` (CSV).

    Returns:
        int: 1, with the report printed; 0 when nothing was coded. The base is
        only read.
    """
    try:
        land = _land(args)
        rows = load_sheet(getattr(args, 'sheet', None),
                          getattr(args, 'expect', None))
        method = getattr(args, 'method', None) or 'rules'
        if method not in ('rules', 'llm'):
            raise Refused('--method must be rules or llm')
        dry_run = core.get_dryrun(args)
        values: Row = {
            'protocol': PROTOCOL, 'labels': LABELS['version'],
            'method': method, 'sheet_sha256': args.expect, 'items': len(rows),
            'dry_run': dry_run}
        if method == 'rules':
            coded = [] if dry_run else [by_rules(r) for r in rows]
            values |= {'model': None, 'calls': 0}
        else:
            coded = _paid(args, land, rows, dry_run, values)
    except Refused as exc:
        print('Refused: %s' % exc)
        return 0
    if not dry_run:
        values['coded'] = sum(1 for r in coded if r['status'] == 'coded')
        values['not_coded'] = len(coded) - values['coded']
        if getattr(args, 'report', None):
            _write_whole(args.report, PREDICTION_COLUMNS, coded)
            values['predictions_sha256'] = sha256(args.report)
    print('%s: %d links' % ('Estimate' if dry_run else 'Coded', len(rows)))
    _report(values)
    return 1


def _paid(args: core.Namespace, land: model.Land, rows: list[Row],
          dry_run: bool, values: Row) -> list[Row]:
    """The `llm` method: its estimate, or its run under an explicit cap."""
    name = getattr(settings, 'openrouter_model', '') or ''
    if not getattr(settings, 'openrouter_enabled', False) or not name:
        raise Refused('OpenRouter is off or has no model in the settings')
    project = {'name': land.name, 'description': land.description or '',
               'keywords': ', '.join(llm_openrouter._get_land_terms(land))}
    needed = len(rows) * CALLS_PER_LINK
    values['model'] = name
    if dry_run:
        chars = sum(len(link_coding.build_ploc_prompt(_evidence(r)))
                    + len(link_coding.build_pcit_prompt(_evidence(r), project))
                    for r in rows)
        values |= {'calls': needed, 'calls_with_retries': needed * TURNS,
                   'prompt_tokens': math.ceil(chars / CHARS_PER_TOKEN)}
        return []
    cap = getattr(args, 'max_calls', None)
    if cap is None or not CALLS_PER_LINK <= cap <= MAX_CALLS:
        raise Refused('--max-calls must be %d to %d'
                      % (CALLS_PER_LINK, MAX_CALLS))
    if not getattr(settings, 'openrouter_api_key', ''):
        raise Refused('OpenRouter has no key in the settings')
    coded, spent = by_model(rows, project, name, cap)
    values |= {'max_calls': cap, **spent}
    return coded
