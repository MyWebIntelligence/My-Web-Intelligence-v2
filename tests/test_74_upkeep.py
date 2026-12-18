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
        con = corpus[0].DB.connection()
        before = con.total_changes
        upkeep.resolution(args())
        assert con.total_changes == before

    def test_an_empty_land_has_a_report_without_line(self, land, capsys):
        assert upkeep.resolution(args()) == 1
        r, _ = report(capsys)
        assert (r['platforms'], r['rate_read'], r['pages']) == ([], None, 0)

    @pytest.mark.parametrize('kw', [{'name': 'absent'}, {'limit': 0}])
    def test_refusals(self, land, capsys, kw):
        assert upkeep.resolution(args(**kw)) == 0
        assert 'Refused: ' in capsys.readouterr().out
