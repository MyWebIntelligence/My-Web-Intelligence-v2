"""Study of link coding: `land linkdraw` and `land linkcode`."""
import csv
import json

import pytest

from mwi import core, link_coding, link_study

PAGES = 12
REST = (', le texte examiné par les députés ne règle pas la question de la '
        'responsabilité des auteurs.')


def args(**kw):
    return core.Namespace(**{
        'name': 'l', 'limit': 4, 'seed': 7, 'minrel': 1, 'sheet': None,
        'manifest': None, 'expect': None, 'method': None, 'dry_run': None,
        'max_calls': None, 'report': None, **kw})


def report(capsys):
    out = capsys.readouterr().out
    last = out.strip().splitlines()[-1]
    assert last.startswith('Report: '), out
    return json.loads(last[len('Report: '):])


def rows_of(path):
    with open(path, newline='', encoding='utf-8') as handle:
        return list(csv.DictReader(handle))


@pytest.fixture()
def land(fresh_db):
    """Twelve pages in a ring. Each cites the next one in its text (a stored
    link, page 0's without its place) and names the one after in its menu."""
    m = fresh_db['model']
    lnd = m.Land.create(name='l', description='d')
    pages = []
    for n in range(PAGES):
        dom = m.Domain.create(name='site%d.org' % n)
        pages.append(m.Expression.create(
            land=lnd, domain=dom, url='https://site%d.org/a' % n, depth=0,
            title='Page %d' % n, relevance=5, http_status='200'))
    for n, page in enumerate(pages):
        cited, named = (pages[(n + k) % PAGES] for k in (1, 2))
        block = '<p>Selon <a href="%s">la source %d</a>%s</p>' % (
            cited.url, n, REST)
        page.html = ('<html><body><ul class="menu"><li class="menu-item">'
                     '<a href="%s">Rubrique</a></li></ul>'
                     '<div class="entry-content">%s</div></body></html>'
                     % (named.url, block))
        page.save()
        m.ExpressionLink.create(
            source=page, target=cited,
            context='Selon [la source %d](%s)%s' % (n, cited.url, REST),
            dom=None if n == 0 else 'html > body > div.entry-content > p',
            dom_html=None if n == 0 else block)
    return m, lnd


@pytest.fixture()
def drawn(land, tmp_path, capsys):
    sheet = str(tmp_path / 'sheet.csv')
    assert link_study.linkdraw(args(
        sheet=sheet, manifest=str(tmp_path / 'm.json'))) == 1
    return sheet, report(capsys)


class TestDraw:

    def test_the_counts_of_each_stratum(self, drawn, tmp_path):
        sheet, r = drawn
        assert (r['links'], r['items'], r['second']) == (24, 8, 2)
        assert r['partitions'] == {'tuning': 4, 'decision': 4}
        for name in ('page_only', 'body'):
            line = r['strata'][name]
            assert (line['population'], line['drawn'], line['second']) == (
                12, 4, 1)
        assert json.loads((tmp_path / 'm.json').read_text()) == r
        assert r['sheet_sha256'] == link_study.sha256(sheet)

    def test_no_prediction_in_the_sheet(self, drawn):
        rows = rows_of(drawn[0])
        assert tuple(rows[0]) == link_study.SHEET_COLUMNS
        assert not {'place', 'place_code', 'cites', 'status',
                    'confidence', 'precode'} & set(rows[0])
        assert [r['item'] for r in rows] == [str(n) for n in range(1, 9)]
        assert sorted(r['second'] for r in rows if r['second']) == ['1', '2']

    def test_the_same_seed_gives_the_same_bytes(self, drawn, tmp_path, capsys):
        sheet, first = drawn
        for seed, same in ((7, True), (8, False)):
            other = str(tmp_path / ('s%d.csv' % seed))
            link_study.linkdraw(args(sheet=other, seed=seed))
            again = report(capsys)
            assert (again['sheet_sha256'] == first['sheet_sha256']) is same
            assert again['frame_sha256'] == first['frame_sha256']

    def test_a_larger_draw_holds_the_smaller_one(self, drawn, tmp_path):
        other = str(tmp_path / 'more.csv')
        link_study.linkdraw(args(sheet=other, limit=6))

        def pairs(path):
            return {(r['source_id'], r['target_id']) for r in rows_of(path)}
        assert pairs(drawn[0]) < pairs(other)

    def test_a_link_without_its_place_is_left_out_and_counted(
            self, land, tmp_path, capsys):
        link_study.linkdraw(args(sheet=str(tmp_path / 's.csv'), limit=12))
        body = report(capsys)['strata']['body']
        assert (body['population'], body['examined'], body['drawn'],
                body['excluded']) == (12, 12, 11, {'no_anchor_stored': 1})

    def test_the_refusals_write_nothing(self, land, drawn, tmp_path, capsys):
        sheet = drawn[0]
        before = link_study.sha256(sheet)
        new = str(tmp_path / 'new.csv')
        for kw in ({'sheet': sheet}, {'sheet': None},
                   {'sheet': new, 'limit': 0}, {'sheet': new, 'limit': None},
                   {'sheet': new, 'limit': 1001}, {'sheet': new, 'name': 'x'},
                   {'sheet': new, 'minrel': 99}):
            assert link_study.linkdraw(args(**kw)) == 0, kw
            assert 'Refused: ' in capsys.readouterr().out
        assert link_study.sha256(sheet) == before
        assert not (tmp_path / 'new.csv').exists()


def answer(prompt, **kw):
    """A provider that never leaves the test."""
    if 'ACTE DE CITATION' in prompt:
        return '{"cit": 1, "cit_type": "ACTOR", "confidence": 0.9}'
    return '{"code": "NAV", "status": "A", "confidence": 0.8}'


@pytest.fixture()
def provider(monkeypatch):
    s = link_study.settings
    monkeypatch.setattr(s, 'openrouter_enabled', True, raising=False)
    monkeypatch.setattr(s, 'openrouter_model', 'test/model', raising=False)
    monkeypatch.setattr(s, 'openrouter_api_key', 'k', raising=False)
    monkeypatch.setattr(link_coding, '_RETRY_BASE_DELAY', 0)
    sent = []

    def use(reply):
        def ask(prompt, **kw):
            sent.append((prompt, kw))
            return reply(prompt, **kw)
        monkeypatch.setattr(link_coding.llm_openrouter, 'ask_openrouter_chat',
                            ask)
        return sent
    return use


class TestCode:

    def code(self, drawn, **kw):
        return link_study.linkcode(args(**{
            'sheet': drawn[0], 'expect': drawn[1]['sheet_sha256'], **kw}))

    def test_the_rules_code_every_link_without_a_call(
            self, drawn, provider, tmp_path, capsys):
        sent = provider(answer)
        path = str(tmp_path / 'p.csv')
        assert self.code(drawn, report=path) == 1
        r = report(capsys)
        assert (r['method'], r['coded'], r['not_coded'], r['calls']) == (
            'rules', 8, 0, 0)
        assert not sent
        places = {p['item']: p for p in rows_of(path)}
        for row in rows_of(drawn[0]):
            found = places[row['item']]
            assert (found['place'], found['cites']) == (
                ('EDITORIAL', 'yes') if row['stratum'] == 'body'
                else ('NAV', 'no'))
        assert r['predictions_sha256'] == link_study.sha256(path)

    def test_the_estimate_sends_nothing(self, drawn, provider, capsys):
        sent = provider(answer)
        assert self.code(drawn, method='llm', dry_run='TRUE') == 1
        r = report(capsys)
        assert (r['calls'], r['calls_with_retries'], r['model']) == (
            16, 48, 'test/model')
        assert r['prompt_tokens'] > 1000
        assert not sent

    def test_no_call_without_a_cap(self, drawn, provider, tmp_path, capsys):
        sent = provider(answer)
        for cap in (None, 0, 1, 100_001):
            assert self.code(drawn, method='llm', max_calls=cap) == 0
            assert 'Refused: --max-calls' in capsys.readouterr().out
        assert not sent

    def test_the_model_under_its_cap(self, drawn, provider, tmp_path, capsys):
        sent = provider(answer)
        path = str(tmp_path / 'p.csv')
        assert self.code(drawn, method='llm', max_calls=16, report=path) == 1
        r = report(capsys)
        assert (r['calls'], r['coded'], len(sent)) == (16, 8, 16)
        assert {(p['place'], p['cites']) for p in rows_of(path)} == {
            ('NAV', 'yes')}
        # The stratum and the verdict of the rules never reach the model.
        assert not any('page_only' in p or 'triggered_rule' in p
                       for p, _ in sent)

    def test_the_retries_spend_the_same_cap(self, drawn, provider, tmp_path,
                                            capsys):
        def broken(prompt, **kw):
            raise OSError('unreachable')
        sent = provider(broken)
        path = str(tmp_path / 'p.csv')
        assert self.code(drawn, method='llm', max_calls=21, report=path) == 1
        r = report(capsys)
        assert (r['calls'], r['coded'], r['not_coded']) == (20, 0, 8)
        assert len(sent) == 20
        assert {p['status'] for p in rows_of(path)} == {'not_coded'}
        assert self.code(drawn, method='llm', max_calls=1000) == 1
        assert report(capsys)['calls'] == 16 * link_study.TURNS

    def test_another_sheet_is_refused(self, drawn, capsys):
        for kw in ({'expect': None}, {'expect': 'a' * 64},
                   {'sheet': '/nowhere.csv'}, {'method': 'cosine'}):
            assert self.code(drawn, **kw) == 0, kw
            assert 'Refused: ' in capsys.readouterr().out
        with open(drawn[0], 'a', encoding='utf-8') as handle:
            handle.write('9,1,2\n')
        assert self.code(drawn) == 0

    def test_a_provider_that_is_off_is_refused(self, drawn, provider,
                                               monkeypatch, capsys):
        sent = provider(answer)
        monkeypatch.setattr(link_study.settings, 'openrouter_api_key', '')
        assert self.code(drawn, method='llm', max_calls=16) == 0
        monkeypatch.setattr(link_study.settings, 'openrouter_enabled', False)
        assert self.code(drawn, method='llm', dry_run='TRUE') == 0
        assert not sent


def test_the_cli_reaches_both_verbs(drawn, tmp_path, monkeypatch, capsys):
    from mwi import cli
    sheet = str(tmp_path / 'cli.csv')
    monkeypatch.setattr('sys.argv', [
        'mywi.py', 'land', 'linkdraw', '--name=l', '--limit=3', '--seed=1',
        '--sheet=' + sheet])
    assert cli.command_input() == 1
    found = report(capsys)['sheet_sha256']
    monkeypatch.setattr('sys.argv', [
        'mywi.py', 'land', 'linkcode', '--name=l', '--sheet=' + sheet,
        '--expect=' + found, '--method=rules'])
    assert cli.command_input() == 1
    assert report(capsys)['coded'] == 6
