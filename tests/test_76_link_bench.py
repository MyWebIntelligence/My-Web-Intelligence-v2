"""Reference set of a link study and its bench: `linkreference`, `linkbench`."""
import csv
import json
import sqlite3

import pytest

from mwi import link_bench, link_study
from tests.test_75_link_study import land  # noqa: F401  (the ring of pages)
from tests.test_75_link_study import args, report


def codes_of(sheet, path, strata=None, **changed):
    """Every link of the text cites, every link of a menu does not."""
    with open(sheet, newline='', encoding='utf-8') as handle:
        rows = list(csv.DictReader(handle))
    codes = {r['item']: {'place': 'EDITORIAL', 'cites': 'yes'}
             if r['stratum'] == 'body' else {'place': 'NAV', 'cites': 'no'}
             for r in rows}
    path.write_text(json.dumps({
        'sheet_sha256': link_study.sha256(sheet), 'minrel': 1,
        'strata': strata or {'body': 12, 'page_only': 12},
        'codes': {**codes, **changed}}), encoding='utf-8')
    return rows


@pytest.fixture()
def study(land, tmp_path, capsys):  # noqa: F811
    """Four links of each stratum, drawn and coded."""
    sheet = str(tmp_path / 'sheet.csv')
    assert link_study.linkdraw(args(sheet=sheet)) == 1
    capsys.readouterr()
    codes = tmp_path / 'codes.json'
    rows = codes_of(sheet, codes)
    return land[0], sheet, str(codes), rows


def freeze(study, path, capsys, **kw):
    _, sheet, codes, _ = study
    done = link_bench.linkreference(args(**{
        'sheet': sheet, 'expect': link_study.sha256(sheet), 'codes': codes,
        'reference': str(path), **kw}))
    return done, capsys.readouterr().out


def run(path, capsys, **kw):
    done = link_bench.linkbench(args(**{
        'reference': str(path), 'expect': link_study.sha256(str(path)),
        'variant': 'current', 'profile': 'citation', 'partition': 'tuning',
        **kw}))
    if done:
        return report(capsys)
    return capsys.readouterr().out


class TestReference:

    def test_links_pages_and_addresses_in_one_file(self, study, tmp_path,
                                                   capsys):
        path, manifest = tmp_path / 'r.sqlite', tmp_path / 'm.json'
        done, out = freeze(study, path, capsys, manifest=str(manifest))
        values = json.loads(out.splitlines()[-1][len('Report: '):])
        assert done == 1 and json.loads(manifest.read_text()) == values
        assert values['reference_sha256'] == link_study.sha256(str(path))
        assert (values['items'], values['positives'], values['nodes']) == (
            8, 4, 12)
        assert values['strata'] == {
            s: {'population': 12, 'tuning': 2, 'decision': 2}
            for s in ('body', 'page_only')}
        with sqlite3.connect(path) as con:
            assert con.execute('SELECT count(*) FROM page').fetchone()[0] == (
                values['pages'])

    def test_the_same_study_gives_the_same_file(self, study, tmp_path, capsys):
        one, two = tmp_path / '1.sqlite', tmp_path / '2.sqlite'
        freeze(study, one, capsys)
        freeze(study, two, capsys)
        assert one.read_bytes() == two.read_bytes()

    def test_a_published_reference_is_never_replaced(self, study, tmp_path,
                                                     capsys):
        path = tmp_path / 'r.sqlite'
        freeze(study, path, capsys)
        before = path.read_bytes()
        done, out = freeze(study, path, capsys)
        assert done == 0 and 'not replaced' in out
        assert path.read_bytes() == before

    def test_what_left_is_counted_with_its_reason(self, study, tmp_path,
                                                  capsys):
        m, sheet, _, rows = study
        codes = tmp_path / 'other.json'
        codes_of(sheet, codes, **{
            rows[0]['item']: {'place': 'OTHER', 'cites': 'undetermined'}})
        gone = rows[1]['source_id']
        same_page = sum(1 for r in rows[1:] if r['source_id'] == gone)
        m.DB.execute_sql('UPDATE expression SET html = NULL WHERE id = ?',
                         (gone,))
        _, out = freeze(study, tmp_path / 'r.sqlite', capsys,
                        codes=str(codes))
        values = json.loads(out.splitlines()[-1][len('Report: '):])
        assert values['excluded'] == {'undetermined': 1,
                                      'page_without_html': same_page}
        assert values['items'] == 8 - 1 - same_page

    @pytest.mark.parametrize('broken, reason', [
        ({'sheet_sha256': 'x'}, 'another sheet'),
        ({'codes': {}}, 'do not cover'),
        ({'strata': {'body': 1}}, 'population'),
    ])
    def test_codes_that_do_not_fit_are_refused(self, study, tmp_path, capsys,
                                               broken, reason):
        _, _, codes, _ = study
        given = json.loads(open(codes, encoding='utf-8').read())
        other = tmp_path / 'other.json'
        other.write_text(json.dumps({**given, **broken}), encoding='utf-8')
        path = tmp_path / 'r.sqlite'
        done, out = freeze(study, path, capsys, codes=str(other))
        assert done == 0 and reason in out and not path.exists()


class TestBench:

    @pytest.fixture()
    def reference(self, study, tmp_path, capsys):
        path = tmp_path / 'r.sqlite'
        freeze(study, path, capsys)
        return path

    def test_every_link_of_the_page_keeps_the_menus_too(self, reference,
                                                        capsys):
        """`raw` keeps all: 2 of the text right, 2 of the menus wrong."""
        r = run(reference, capsys, variant='raw', profile='all')
        body, menu = r['strata']['body'], r['strata']['page_only']
        assert (body['tp'], body['fp'], body['fn'], body['tn']) == (2, 0, 0, 0)
        assert (menu['tp'], menu['fp'], menu['fn'], menu['tn']) == (0, 2, 0, 0)
        assert (body['precision'], body['recall']) == (1.0, 1.0)
        # Nothing cites in a menu: no recall there, rather than zero.
        assert (menu['precision'], menu['recall']) == (0.0, None)
        # Weights 12/2 on both sides: 12 right out of 24 kept.
        assert r['weighted']['precision'] == 0.5
        assert r['weighted']['recall'] == 1.0

    def test_unequal_strata_weigh_what_they_stand_for(self, study, tmp_path,
                                                      capsys):
        """2 right links stand for 30, 2 wrong ones for 10: 30 / 40."""
        _, sheet, _, _ = study
        codes = tmp_path / 'uneven.json'
        codes_of(sheet, codes, strata={'body': 30, 'page_only': 10})
        path = tmp_path / 'uneven.sqlite'
        freeze(study, path, capsys, codes=str(codes))
        r = run(path, capsys, variant='raw', profile='all')
        assert r['weighted']['precision'] == 0.75

    def test_the_same_run_gives_the_same_outcomes(self, reference, tmp_path,
                                                  capsys):
        before = reference.read_bytes()
        one, two = (run(reference, capsys, report=str(tmp_path / name),
                        manifest=str(tmp_path / (name + '.json')))
                    for name in ('a', 'b'))
        assert one['outcomes_sha256'] == two['outcomes_sha256']
        assert {**one, 'seconds': 0} == {**two, 'seconds': 0}
        assert json.loads((tmp_path / 'b.json').read_text()) == two
        assert reference.read_bytes() == before
        with open(tmp_path / 'a', newline='', encoding='utf-8') as handle:
            assert len(list(csv.DictReader(handle))) == one['items'] == 4

    def test_an_empty_half_is_said(self, reference, tmp_path, capsys):
        other = tmp_path / 'half.sqlite'
        other.write_bytes(reference.read_bytes())
        with sqlite3.connect(other) as con:
            con.execute("UPDATE gold SET partition = 'tuning' "
                        "WHERE stratum = 'body'")
        con.close()
        r = run(other, capsys, partition='decision', variant='raw',
                profile='all')
        assert r['strata']['body']['n'] == 0
        assert r['strata']['body']['precision'] is None
        assert r['empty_strata'] == ['body']
        assert set(r['weighted'].values()) == {None}

    @pytest.mark.parametrize('kw, reason', [
        ({'expect': 'x'}, 'not the one that was published'),
        ({'expect': None}, '--expect is required'),
        ({'variant': 'best'}, '--variant must be one of'),
        ({'profile': 'x'}, '--profile must be one of'),
        ({'partition': None}, '--partition must be one of'),
        ({'reference': '/nowhere'}, 'no such file'),
    ])
    def test_refusals(self, reference, capsys, kw, reason):
        assert reason in run(reference, capsys, **kw)

    def test_the_command_line_reaches_the_bench(self, reference, capsys):
        from mwi import cli
        assert cli.command_run({
            'object': 'land', 'verb': 'linkbench', 'reference': str(reference),
            'expect': link_study.sha256(str(reference)), 'variant': 'md+html',
            'profile': 'citation+reco', 'partition': 'decision'}) == 1
        r = report(capsys)
        assert (r['variant'], r['profile'], r['items']) == (
            'md+html', 'citation+reco', 4)
