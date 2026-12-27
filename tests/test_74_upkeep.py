"""Upkeep of a land: `land resolution`, `land redomain`, `land malformed`."""
import csv
import json

import pytest

from mwi import core, upkeep


def args(**kw):
    return core.Namespace(**{'name': 'l', 'limit': None, 'report': None,
                             'dry_run': None, 'expect': None, 'by': None,
                             'by_name': None, **kw})


def report(capsys):
    """The machine line of a command, read back, and all it printed."""
    out = capsys.readouterr().out
    last = out.strip().splitlines()[-1]
    assert last.startswith('Report: '), out
    return json.loads(last[len('Report: '):]), out


def page(m, land, url, domain='old.org', **kw):
    dom, _ = m.Domain.get_or_create(name=domain)
    return m.Expression.create(land=land, url=url, domain=dom,
                               **{'depth': 1, **kw})


@pytest.fixture()
def land(fresh_db):
    m = fresh_db['model']
    return m, m.Land.create(name='l', description='d')


def channel(name):
    """A YouTube watch page as `_sig_itemprop_author` reads it."""
    return ('<html><body><span itemprop="author"><link itemprop="url"'
            ' href="https://www.youtube.com/@%s"></span></body></html>' % name)


class TestResolution:

    WATCH = 'https://www.youtube.com/watch?v=%d&token=secret#t=3'

    @pytest.fixture()
    def corpus(self, land):
        """YouTube: 4 pages, 3 with HTML, 2 of which name their channel.
        Dailymotion: 2 pages, none with HTML. One page on no platform."""
        m, lnd = land
        for n, html in enumerate((channel('Ana'), '<p>rien</p>', None,
                                  channel('Bob'))):
            page(m, lnd, self.WATCH % n, html=html)
        for n in range(2):
            page(m, lnd, 'https://www.dailymotion.com/video/x%d' % n)
        page(m, lnd, 'https://example.org/a', html='<p>a</p>')
        return m, lnd

    def line(self, r, name):
        return next(x for x in r['platforms'] if x['platform'] == name)

    def test_a_platform_without_html_keeps_its_line(self, corpus, capsys):
        assert upkeep.resolution(args()) == 1
        r, _ = report(capsys)
        assert self.line(r, 'dailymotion.com') == {
            'platform': 'dailymotion.com', 'pages': 2, 'with_html': 0,
            'without_html': 2, 'read': 0, 'by_address': 0, 'signal': 0,
            'changed': 0, 'rate_read': None, 'rate_pages': 0.0}

    def test_the_two_rates_computed_by_hand(self, corpus, capsys):
        upkeep.resolution(args())
        r, _ = report(capsys)
        line = self.line(r, 'youtube.com')
        assert (line['pages'], line['with_html'], line['without_html'],
                line['read'], line['signal'], line['changed']) == (
                    4, 3, 1, 3, 2, 2)
        assert (line['rate_read'], line['rate_pages']) == (0.6667, 0.5)
        assert (r['land_pages'], r['pages'], r['without_html'],
                r['rate_pages']) == (7, 6, 3, 0.3333)

    def test_the_limit_bounds_what_is_read_not_what_is_counted(self, corpus,
                                                              capsys):
        upkeep.resolution(args(limit=1))
        line = self.line(report(capsys)[0], 'youtube.com')
        assert (line['pages'], line['with_html'], line['read'],
                line['changed']) == (4, 3, 1, 1)

    def test_a_sample_shows_no_parameter_and_no_text(self, corpus, capsys,
                                                     tmp_path):
        target = tmp_path / 'r.csv'
        upkeep.resolution(args(report=str(target)))
        r, out = report(capsys)
        assert r['samples'][0] == {
            'platform': 'youtube.com', 'page_id': r['samples'][0]['page_id'],
            'address': 'https://www.youtube.com/watch',
            'domain_by_address': 'www.youtube.com',
            'domain_by_html': core.domain_from_url(
                'https://www.youtube.com/@Ana')}
        written = target.read_text(encoding='utf-8')
        assert 'secret' not in out + written
        assert 'itemprop' not in out + written

    def test_the_file_says_what_the_report_says(self, corpus, capsys,
                                                tmp_path):
        target = tmp_path / 'r.csv'
        upkeep.resolution(args(report=str(target)))
        r, _ = report(capsys)
        with open(target, newline='', encoding='utf-8') as handle:
            rows = list(csv.DictReader(handle))
        assert [(x['platform'], int(x['pages']), int(x['changed']),
                 x['rate_read']) for x in rows if x['row'] == 'platform'] == [
            (x['platform'], x['pages'], x['changed'],
             '' if x['rate_read'] is None else str(x['rate_read']))
            for x in r['platforms']]
        assert sum(x['row'] == 'sample' for x in rows) == len(r['samples'])

    def test_three_samples_at_most_by_platform(self, land, capsys):
        m, lnd = land
        for n in range(5):
            page(m, lnd, self.WATCH % n, html=channel('c%d' % n))
        upkeep.resolution(args())
        assert len(report(capsys)[0]['samples']) == 3

    def test_nothing_is_written(self, corpus, capsys):
        before = everything(corpus[0])
        upkeep.resolution(args())
        assert everything(corpus[0]) == before

    def test_an_empty_land_has_a_report_without_line(self, land, capsys):
        assert upkeep.resolution(args()) == 1
        r, _ = report(capsys)
        assert (r['platforms'], r['rate_read'], r['pages']) == ([], None, 0)

    @pytest.mark.parametrize('kw', [{'name': 'absent'}, {'limit': 0}])
    def test_refusals(self, land, capsys, kw):
        assert upkeep.resolution(args(**kw)) == 0
        assert 'Refused: ' in capsys.readouterr().out


def domains(m, lnd):
    return {e.url: e.domain.name for e in m.Expression.select()
            .where(m.Expression.land == lnd)}


def everything(m):
    """Every row of the base: what a preview must leave alone."""
    return {table: sorted(map(repr, m.DB.execute_sql('SELECT * FROM "%s"' % table).fetchall()))
            for table in m.DB.get_tables() if not table.startswith('expression_fts')}


def preview(capsys, verb, **kw):
    assert verb(args(dry_run='TRUE', **kw)) == 1
    return report(capsys)[0]


class TestRedomain:

    @pytest.fixture()
    def corpus(self, land):
        """Two pages filed under another domain, one well filed, one whose
        domain was read in its HTML, one without host; and in another land,
        a page with the same address, filed under the same wrong domain."""
        m, lnd = land
        page(m, lnd, 'https://a.org/1', 'old.org')
        page(m, lnd, 'https://x.com/Ana/status/1', 'old.org')
        page(m, lnd, 'https://b.org/1', 'b.org')
        page(m, lnd, 'https://www.youtube.com/watch?v=1',
             core.domain_from_url('https://www.youtube.com/@Ana'),
             html=channel('Ana'))
        page(m, lnd, 'pas une adresse', 'old.org')
        other = m.Land.create(name='autre', description='d')
        page(m, other, 'https://a.org/1', 'old.org')
        return m, lnd, other

    def test_a_dry_run_says_everything_and_writes_nothing(self, corpus,
                                                          capsys, tmp_path):
        m, lnd, _ = corpus
        before, target = domains(m, lnd), tmp_path / 'p.csv'
        whole = everything(m)
        r = preview(capsys, upkeep.redomain, report=str(target))
        assert (r['pages'], r['to_move'], r['kept_html'], r['refused']) == (
            5, 2, 1, 1)
        assert {'old': 'old.org', 'new': 'a.org', 'pages': 1} in r['top']
        assert domains(m, lnd) == before
        assert everything(m) == whole
        with open(target, newline='', encoding='utf-8') as handle:
            rows = list(csv.DictReader(handle))
        assert [x['decision'] for x in rows] == ['move', 'move', 'kept_html',
                                                 'refused']

    def test_the_plan_is_applied_to_this_land_only(self, corpus, capsys):
        m, lnd, other = corpus
        ids = [e.id for e in m.Expression.select().order_by(m.Expression.id)]
        plan = preview(capsys, upkeep.redomain)['plan']
        assert upkeep.redomain(args(expect=plan, by_name='Ana')) == 1
        r, _ = report(capsys)
        assert (r['moved'], r['skipped']) == (2, 0)
        after = domains(m, lnd)
        assert after['https://a.org/1'] == 'a.org'
        assert after['https://b.org/1'] == 'b.org'
        assert after['pas une adresse'] == 'old.org'
        assert domains(m, other) == {'https://a.org/1': 'old.org'}
        assert ids == [e.id for e in
                       m.Expression.select().order_by(m.Expression.id)]
        entry = m.Journal.get(m.Journal.action == 'redomain')
        assert (entry.entity, entry.actor_name) == ('land', 'Ana')

    def test_only_the_domain_of_a_page_changes(self, corpus, capsys):
        m, lnd, _ = corpus
        moved = m.Expression.get(m.Expression.url == 'https://a.org/1',
                                 m.Expression.land == lnd)
        m.Paragraph.create(expression=moved, domain=moved.domain, text='un',
                           para_index=0, text_hash='h')
        m.ExpressionLink.create(source=moved, target=moved.id + 1)
        rows = 'SELECT * FROM expression WHERE id = ?'
        con = m.DB.connection()
        names = [c[0] for c in con.execute(rows, (moved.id,)).description]
        before = con.execute(rows, (moved.id,)).fetchone()
        upkeep.redomain(args(
            expect=preview(capsys, upkeep.redomain)['plan']))
        after = con.execute(rows, (moved.id,)).fetchone()
        assert [n for n, a, b in zip(names, before, after) if a != b] == [
            'domain_id']
        assert m.Paragraph.select().where(
            m.Paragraph.expression == moved).count() == 1
        assert m.ExpressionLink.select().count() == 1

    def test_a_plan_is_required(self, corpus, capsys):
        m, lnd, _ = corpus
        before = domains(m, lnd)
        assert upkeep.redomain(args()) == 0
        assert '--expect' in capsys.readouterr().out
        assert domains(m, lnd) == before

    @pytest.mark.parametrize('change', ['added', 'gone', 'moved'])
    def test_an_outdated_plan_moves_nothing(self, corpus, capsys, change):
        m, lnd, _ = corpus
        plan = preview(capsys, upkeep.redomain)['plan']
        first = m.Expression.get(m.Expression.url == 'https://a.org/1',
                                 m.Expression.land == lnd)
        if change == 'added':
            page(m, lnd, 'https://c.org/1', 'old.org')
        elif change == 'gone':
            first.delete_instance()
        else:
            first.domain = m.Domain.create(name='ailleurs.org')
            first.save()
        before = domains(m, lnd)
        assert upkeep.redomain(args(expect=plan)) == 0
        assert 'changed since the preview' in capsys.readouterr().out
        assert domains(m, lnd) == before

    def test_the_plan_of_another_land_moves_nothing(self, corpus, capsys):
        m, _, other = corpus
        plan = preview(capsys, upkeep.redomain)['plan']
        assert upkeep.redomain(args(name='autre', expect=plan)) == 0
        assert domains(m, other) == {'https://a.org/1': 'old.org'}

    def interrupted(self, m, lnd, capsys, monkeypatch):
        """A run cut after its first batch of two pages, out of five."""
        for n in range(5):
            page(m, lnd, 'https://c%d.org/' % n, 'old.org')
        monkeypatch.setattr(upkeep, 'BATCH', 2)
        plan = preview(capsys, upkeep.redomain)['plan']
        journal, calls = upkeep.trash.journal, []

        def cut(*a, **kw):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt
            journal(*a, **kw)

        with monkeypatch.context() as patch:
            patch.setattr(upkeep.trash, 'journal', cut)
            with pytest.raises(KeyboardInterrupt):
                upkeep.redomain(args(expect=plan))
        capsys.readouterr()
        return plan

    def left(self, m):
        return (m.Expression.select().join(m.Domain)
                .where(m.Domain.name == 'old.org').count())

    def test_a_run_cut_between_two_batches_resumes(self, land, capsys,
                                                   monkeypatch):
        m, lnd = land
        plan = self.interrupted(m, lnd, capsys, monkeypatch)
        assert self.left(m) == 3  # the second batch was undone whole
        assert upkeep.redomain(args(expect=plan)) == 1
        r, _ = report(capsys)
        assert (r['already_moved'], r['moved'], self.left(m)) == (2, 3, 0)
        # Asked once more, it has nothing left to do and says so.
        assert upkeep.redomain(args(expect=plan)) == 1
        assert report(capsys)[0]['moved'] == 0

    def test_a_resumption_does_not_slide_to_another_plan(self, land, capsys,
                                                         monkeypatch):
        m, lnd = land
        plan = self.interrupted(m, lnd, capsys, monkeypatch)
        page(m, lnd, 'https://new.org/', 'old.org')
        assert upkeep.redomain(args(expect=plan)) == 0
        assert self.left(m) == 4

    def test_pages_that_lose_their_account_are_counted(self, land, capsys):
        m, lnd = land
        page(m, lnd, 'https://twitter.com/intent/tweet?text=a', 'twitter.com/intent')
        assert preview(capsys, upkeep.redomain)['less_precise'] == 1

    def test_the_channel_the_page_named_is_kept(self, land, capsys):
        # The crawl reads the channel of a video in its page, not in its
        # address (2026-12-21): a recompute from the address keeps it.
        m, lnd = land
        page(m, lnd, 'https://www.youtube.com/watch?v=1', 'youtube.com/@Ana')
        values = preview(capsys, upkeep.redomain)
        assert (values['to_move'], values['kept_html'], values['less_precise']) == (0, 1, 0)

    def test_unknown_land(self, land, capsys):
        assert upkeep.redomain(args(name='absent', dry_run='TRUE')) == 0
        assert 'Refused: ' in capsys.readouterr().out


class TestMalformed:

    BAD = 'https://a.org/%s)(b'

    @pytest.fixture()
    def corpus(self, land):
        """Malformed addresses: one unused, one coded, one cited, one read,
        one given by hand; and a well formed one, unused too."""
        m, lnd = land
        p = {key: page(m, lnd, self.BAD % key)
             for key in ('unused', 'coded', 'cited')}
        p['read'] = page(m, lnd, self.BAD % 'read', readable='texte')
        p['seed'] = page(m, lnd, self.BAD % 'seed', depth=0)
        p['sound'] = page(m, lnd, 'https://a.org/c_(d)')
        tag = m.Tag.create(land=lnd, name='t', sorting=0, color='#000000')
        m.TaggedContent.create(tag=tag, expression=p['coded'], text='x',
                               from_char=0, to_char=1)
        m.ExpressionLink.create(source=p['read'], target=p['cited'])
        return m, lnd, p

    def test_every_address_has_its_reason(self, corpus, capsys, tmp_path):
        m, _, p = corpus
        target = tmp_path / 'm.csv'
        count = m.Expression.select().count()
        r = preview(capsys, upkeep.malformed, report=str(target))
        assert {key: r[key] for key in ('malformed', 'removable', 'read',
                                        'protected', 'seed', 'cited')} == {
            'malformed': 5, 'removable': 1, 'read': 1, 'protected': 1,
            'seed': 1, 'cited': 1}
        assert (r['shown'][0]['page_id'], r['shown'][0]['decision']) == (
            p['unused'].id, 'remove')
        assert m.Expression.select().count() == count
        with open(target, newline='', encoding='utf-8') as handle:
            rows = {int(x['page_id']): x for x in csv.DictReader(handle)}
        assert rows[p['cited'].id]['reason'] == 'cited'
        assert rows[p['cited'].id]['cited_by'] == '1'

    @pytest.mark.parametrize('address,bad', [
        ('https://a.org/x](y', True), ('https://a.org/x)[y', True),
        ('https://a.org/(x', True), ('javascript:void(0)', True),
        ('https://a.org/(x)', False), ('https://a.org/x)', False)])
    def test_the_signs_of_a_malformed_address(self, land, capsys, address,
                                              bad):
        page(*land, address)
        assert preview(capsys, upkeep.malformed)['malformed'] == bad

    def test_only_the_unused_go_and_they_go_to_the_trash(self, corpus,
                                                         capsys):
        m, lnd, p = corpus
        plan = preview(capsys, upkeep.malformed)['plan']
        assert upkeep.malformed(args(expect=plan, by_name='Ana')) == 1
        assert report(capsys)[0]['removed'] == 1
        assert {e.id for e in m.Expression.select()} == {
            p[key].id for key in ('coded', 'cited', 'read', 'seed', 'sound')}
        assert m.ExpressionLink.select().count() == 1
        entry = m.RemovedExpression.get()
        assert (entry.url, entry.removed_by_name) == (p['unused'].url, 'Ana')
        assert upkeep.trash.restore(args(ids=str(entry.id))) == 1
        assert m.Expression.get_or_none(
            m.Expression.url == p['unused'].url) is not None

    @pytest.mark.parametrize('change', ['coded', 'cited', 'assigned'])
    def test_a_page_protected_since_refuses_everything(self, corpus, capsys,
                                                       change):
        m, lnd, p = corpus
        page(m, lnd, self.BAD % 'second')
        plan = preview(capsys, upkeep.malformed)['plan']
        if change == 'coded':
            m.TaggedContent.create(tag=m.Tag.get(), expression=p['unused'],
                                   text='x', from_char=0, to_char=1)
        elif change == 'cited':
            m.ExpressionLink.create(source=p['sound'], target=p['unused'])
        else:
            m.ExpressionState.create(expression=p['unused'], assigned_to='u')
        count = m.Expression.select().count()
        assert upkeep.malformed(args(expect=plan)) == 0
        assert 'changed since the preview' in capsys.readouterr().out
        assert m.Expression.select().count() == count
        assert m.RemovedExpression.select().count() == 0

    def test_a_plan_is_required(self, corpus, capsys):
        m, _, _ = corpus
        assert upkeep.malformed(args()) == 0
        assert '--expect' in capsys.readouterr().out
        assert m.RemovedExpression.select().count() == 0

    def test_another_land_is_not_touched(self, corpus, capsys):
        m, _, _ = corpus
        other = m.Land.create(name='autre', description='d')
        kept = page(m, other, self.BAD % 'unused')
        upkeep.malformed(args(
            expect=preview(capsys, upkeep.malformed)['plan']))
        assert m.Expression.get_or_none(
            m.Expression.id == kept.id) is not None

    def test_a_base_without_cascades_is_refused(self, corpus, capsys,
                                                monkeypatch):
        plan = preview(capsys, upkeep.malformed)['plan']

        def lacking(con):
            raise upkeep.trash.Refused('this base lacks the cascades')

        monkeypatch.setattr(upkeep.trash, 'check_keys', lacking)
        assert upkeep.malformed(args(expect=plan)) == 0
        assert 'cascades' in capsys.readouterr().out


class TestTheReportLine:
    """It is shown: no credentials there. The file of `--report` keeps them."""

    def test_the_names_of_the_domains(self, land, capsys, tmp_path):
        m, lnd = land
        page(m, lnd, 'https://ana:hunter2@www.youtube.com/watch?v=1',
             'bob:hunter2@old.org', html=channel('Ana'))
        path = tmp_path / 'r.csv'
        assert upkeep.resolution(args(report=str(path))) == 1
        r, out = report(capsys)
        assert 'hunter2' not in out
        assert r['samples'][0]['domain_by_address'] == '***@www.youtube.com'
        assert 'ana:hunter2@www.youtube.com' in path.read_text(encoding='utf-8')

        assert upkeep.redomain(args(dry_run=True, report=str(path))) == 1
        r, out = report(capsys)
        assert 'hunter2' not in out
        assert r['top'] == [{'old': '***@old.org', 'new': '***@www.youtube.com', 'pages': 1}]
        text = path.read_text(encoding='utf-8')
        assert 'bob:hunter2@old.org' in text and 'ana:hunter2@www.youtube.com' in text
        assert upkeep.redomain(args(expect=r['plan'])) == 1
        assert 'hunter2' not in report(capsys)[1]
        assert m.Expression.get().domain.name == 'ana:hunter2@www.youtube.com'

    def test_two_names_shown_alike_keep_their_lines(self, land, capsys):
        m, lnd = land
        for n, old in enumerate(('ana:one@old.org', 'ana:two@old.org')):
            page(m, lnd, 'https://new.org/%d' % n, old)
        upkeep.redomain(args(dry_run=True))
        r, _ = report(capsys)
        assert (r['transitions'], [line['pages'] for line in r['top']]) == (2, [1, 1])

    @pytest.mark.sqlite_only
    def test_a_page_without_a_domain(self, land, capsys):
        m, lnd = land
        page(m, lnd, 'https://new.org/a')
        m.DB.execute_sql('PRAGMA foreign_keys = OFF')
        m.DB.execute_sql('UPDATE expression SET domain_id = 999')
        upkeep.redomain(args(dry_run=True))
        assert report(capsys)[0]['top'] == [{'old': None, 'new': 'new.org', 'pages': 1}]

    def test_the_malformed_addresses(self, land, capsys, tmp_path):
        m, lnd = land
        url = 'https://ana:hunter2@h.org/a](b?id=7&token=t0k3n'
        page(m, lnd, url)
        path = tmp_path / 'r.csv'
        assert upkeep.malformed(args(dry_run=True, report=str(path))) == 1
        r, _ = report(capsys)
        assert [line['address'] for line in r['shown']] == [
            'https://***@h.org/a](b?id=7&token=***']
        assert url in path.read_text(encoding='utf-8')
        assert m.Expression.get().url == url
