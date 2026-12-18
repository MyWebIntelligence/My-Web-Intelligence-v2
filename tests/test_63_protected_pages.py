"""Protected pages: what a researcher made is never rewritten nor deleted.

A page is protected when it is coded (a `taggedcontent` row), corrected
(`expressiontext.corrected_at`), marked to review or assigned
(`expressionstate`). One predicate of the model, `protected`, decides it;
the crawl (every selection, `--http` and `--retry-status` included), `land
readable`, `land normalize`, `land delete --maxrel` and `--prune-orphans`
leave such a page as it is. A relevance computed again sets
`expressiontext.relevance_stale` back to 0.
"""
import asyncio
from datetime import datetime
from unittest.mock import patch

import pytest

from mwi import normalize_pipeline


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture()
def pages(fresh_db):
    """A land with six fetched pages of status 403 and relevance 0: one
    plain, one coded, one corrected, one to review, one assigned, and one
    whose text revision moved without a correction."""
    m = fresh_db["model"]
    land = m.Land.create(name='p', description='d')
    domain = m.Domain.create(name='p.org')
    made = {}
    for key in ('plain', 'coded', 'corrected', 'review', 'assigned',
                'revised'):
        made[key] = m.Expression.create(
            land=land, domain=domain, url='https://p.org/%s' % key,
            http_status='403', relevance=0, depth=0, readable='texte %s' % key,
            fetched_at=datetime.now(), readable_at=datetime.now())
    tag = m.Tag.create(land=land, name='t', sorting=0, color='#000000')
    m.TaggedContent.create(tag=tag, expression=made['coded'], text='texte',
                           from_char=0, to_char=5)
    m.ExpressionText.create(expression=made['corrected'], revision=1,
                            corrected_at='2026-12-16 10:00:00',
                            corrected_by='u1', corrected_by_name='Ana',
                            relevance_stale=1)
    m.ExpressionState.create(expression=made['review'], to_review=1)
    m.ExpressionState.create(expression=made['assigned'], assigned_to='u2')
    made['revised'].readable = 'texte réécrit'
    made['revised'].save()
    # A state row with nothing set protects nothing.
    m.ExpressionState.create(expression=made['plain'], to_review=0)
    return fresh_db, land, made


PROTECTED = {'coded', 'corrected', 'review', 'assigned'}


class TestPredicate:

    def test_the_four_marks_protect_and_nothing_else(self, pages):
        env, _land, made = pages
        m = env["model"]

        ids = {row[0] for row in m.protected_ids().tuples()}

        assert ids == {made[key].id for key in PROTECTED}
        for key, page in made.items():
            assert m.is_protected(page.id) is (key in PROTECTED), key


class TestCrawl:

    def test_retry_status_skips_and_counts_protected_pages(self, pages,
                                                           capsys):
        env, land, made = pages
        core = env["core"]
        seen = []

        async def fake(expr, dictionary, session, store_html=False,
                       issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake):
            run(core.crawl_land(land, retry_status=['403']))

        assert sorted(seen) == ['https://p.org/plain', 'https://p.org/revised']
        assert '4 protected page(s) skipped' in capsys.readouterr().out

    def test_a_page_protected_during_the_fetch_keeps_its_text(self, pages):
        # The crawl saves after the fetch: a page assigned meanwhile keeps
        # its text, its fetch columns are written.
        env, land, made = pages
        m, core = env["model"], env["core"]
        page = m.Expression.get_by_id(made['plain'].id)
        page.readable = 'texte du crawl'
        page.http_status = '200'
        m.ExpressionState.update(assigned_to='u3').where(
            m.ExpressionState.expression == page.id).execute()

        core._save_crawled(page, [m.Expression.http_status])

        stored = m.Expression.get_by_id(page.id)
        assert (stored.readable, stored.http_status) == ('texte plain', '200')

    def test_http_selection_skips_protected_pages(self, pages):
        env, land, _made = pages
        core = env["core"]
        seen = []

        async def fake(expr, dictionary, session, store_html=False,
                       issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake):
            run(core.crawl_land(land, http='403'))

        assert sorted(seen) == ['https://p.org/plain', 'https://p.org/revised']


class TestReadable:

    def test_protected_pages_are_not_selected(self, pages):
        env, land, made = pages
        m = env["model"]
        from mwi.readable_pipeline import MercuryReadablePipeline
        m.Expression.update(readable_at=None).execute()

        ids = MercuryReadablePipeline()._get_expressions_to_process(
            land, None, None)

        assert sorted(ids) == sorted([made['plain'].id, made['revised'].id])

    def test_a_page_protected_after_its_selection_is_not_written(self, pages):
        # The run selects its pages at the start and may last hours: a page
        # coded meanwhile is checked again inside the write transaction.
        env, land, made = pages
        m, core = env["model"], env["core"]
        from mwi.readable_pipeline import (ExpressionUpdate,
                                           MercuryReadablePipeline)
        page = m.Expression.get_by_id(made['plain'].id)
        update = ExpressionUpdate(
            expression_id=page.id,
            field_updates={'readable': (page.readable, 'texte réécrit')},
            media_additions=[], link_additions=[], update_reason='test')
        tag = m.Tag.get(m.Tag.land == land)
        m.TaggedContent.create(tag=tag, expression=page, text='texte',
                               from_char=0, to_char=5)

        written = run(MercuryReadablePipeline(llm_enabled=False)._apply_updates(
            page, update, core.get_land_dictionary(land)))

        assert written is False
        assert m.Expression.get_by_id(page.id).readable == 'texte plain'


class TestRelevanceStale:

    def test_land_relevance_marks_the_relevance_fresh(self, pages):
        env, land, made = pages
        m, core = env["model"], env["core"]

        core.land_relevance(land)

        assert m.ExpressionText.get_by_id(
            made['corrected'].id).relevance_stale == 0

    def test_a_score_of_an_older_text_keeps_the_relevance_stale(self, pages):
        # Consolidate scores the text loaded at the start of its batch: a
        # correction saved before the score is written keeps the flag at 1.
        env, _land, made = pages
        m = env["model"]
        page_id = made['corrected'].id

        m.relevance_computed(page_id, 'texte chargé avant la correction')
        assert m.ExpressionText.get_by_id(page_id).relevance_stale == 1

        m.relevance_computed(page_id, 'texte corrected')
        assert m.ExpressionText.get_by_id(page_id).relevance_stale == 0

    def test_consolidate_marks_the_relevance_fresh(self, pages):
        env, land, made = pages
        m, core = env["model"], env["core"]

        run(core.consolidate_land(land))

        row = m.ExpressionText.get_by_id(made['corrected'].id)
        assert row.relevance_stale == 0
        # The text itself is not touched.
        assert m.Expression.get_by_id(
            made['corrected'].id).readable == 'texte corrected'


class TestDelete:

    def test_maxrel_keeps_protected_pages_and_says_so(self, pages, capsys):
        env, land, made = pages
        m, core, controller = env["model"], env["core"], env["controller"]

        dry = controller.LandController.delete(
            core.Namespace(name='p', maxrel=1, dry_run="TRUE"))
        simulated = capsys.readouterr().out
        ret = controller.LandController.delete(
            core.Namespace(name='p', maxrel=1, force=True))
        applied = capsys.readouterr().out

        scope = ('2 crawled expression(s) with relevance < 1 in land "p",'
                 ' 4 protected page(s) kept')
        assert dry == 1 and ret == 1
        assert scope in simulated
        assert scope in applied
        assert '2 expression(s) deleted' in applied
        left = {page.url for page in m.Expression.select()}
        assert left == {made[key].url for key in PROTECTED}

    @pytest.mark.parametrize('options, count', [
        ({'maxrel': 1}, 2),
        ({'prune_orphans': True}, 1),
        ({'maxrel': 1, 'prune_orphans': True}, 3),
        ({}, 7),
    ])
    def test_expect_binds_a_deletion_to_its_preview(self, pages, capsys,
                                                    options, count):
        """The dry run gives the count, protected pages left out, and the
        deletion refuses any other one without writing (C4i, AG10)."""
        env, land, made = pages
        m, core, controller = env["model"], env["core"], env["controller"]
        m.Expression.create(land=land, domain=made['plain'].domain, depth=1,
                            url='https://p.org/orphan')

        controller.LandController.delete(
            core.Namespace(name='p', dry_run="TRUE", **options))
        assert '[dry-run] --expect=%d' % count in capsys.readouterr().out

        refused = controller.LandController.delete(core.Namespace(
            name='p', force=True, expect=str(count + 1), **options))
        assert refused == 0
        assert ('%d expression(s) to delete, %d expected: nothing deleted'
                % (count, count + 1)) in capsys.readouterr().out
        assert m.Expression.select().count() == 7

        done = controller.LandController.delete(core.Namespace(
            name='p', force=True, expect=str(count), **options))
        assert done == 1
        assert m.Expression.select().count() == 7 - count

    @pytest.mark.parametrize('value', ['', 'x', '-1', '2.0'])
    def test_expect_that_is_no_count_deletes_nothing(self, pages, capsys,
                                                     value):
        env, _land, _made = pages
        m, core, controller = env["model"], env["core"], env["controller"]
        ret = controller.LandController.delete(
            core.Namespace(name='p', force=True, expect=value))
        assert ret == 0
        assert '--expect takes the count' in capsys.readouterr().out
        assert m.Expression.select().count() == 6

    def test_prune_orphans_spares_a_protected_orphan(self, fresh_db):
        m, core = fresh_db["model"], fresh_db["core"]
        land = m.Land.create(name='o', description='d')
        domain = m.Domain.create(name='o.org')
        kept = m.Expression.create(land=land, domain=domain,
                                   url='https://o.org/kept', depth=1)
        gone = m.Expression.create(land=land, domain=domain,
                                   url='https://o.org/gone', depth=1)
        m.ExpressionState.create(expression=kept, assigned_to='u1')

        projected, _ = core.prune_orphan_expressions(land, dry_run=True)
        deleted, _ = core.prune_orphan_expressions(land, dry_run=False)

        assert projected == deleted == 1
        assert [p.url for p in m.Expression.select()] == [kept.url]
        assert gone.url not in {p.url for p in m.Expression.select()}

    def test_deleting_a_whole_land_counts_what_goes(self, pages, capsys):
        env, _land, _made = pages
        core, controller = env["core"], env["controller"]

        ret = controller.LandController.delete(
            core.Namespace(name='p', dry_run="TRUE"))

        out = capsys.readouterr().out
        assert ret == 1
        assert ('(6 expression(s), of which 4 protected, 1 tagged'
                ' content(s), 1 assigned page(s), 0 page(s) in the trash)'
                ) in out


def _variants(fresh_db, urls):
    model, core = fresh_db['model'], fresh_db['core']
    fresh_db['controller'].LandController.create(
        core.Namespace(name='L', desc='d', lang=['fr']))
    land = model.Land.get(model.Land.name == 'L')
    domain, _ = model.Domain.get_or_create(name='a.eu')
    return land, [model.Expression.create(land=land, domain=domain, url=url,
                                          depth=0, relevance=1)
                  for url in urls]


@pytest.fixture
def dedup_rules(monkeypatch):
    from mwi import url_normalizer
    monkeypatch.setattr(url_normalizer.settings, 'url_normalization',
                        {'force_https': True, 'strip_www': True,
                         'trailing_slash': 'strip'}, raising=False)


class TestNormalize:

    def test_a_duplicate_marked_to_review_is_kept(self, fresh_db,
                                                  dedup_rules):
        model = fresh_db['model']
        land, made = _variants(fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        model.ExpressionState.create(expression=made[1], to_review=1)

        totals = normalize_pipeline.normalize_land(land)

        assert (totals['merged'], totals['annotated_kept']) == (0, 1)
        assert model.Expression.select().count() == 2

    def test_a_protected_canonical_page_is_not_filled_with_text(
            self, fresh_db, dedup_rules):
        model = fresh_db['model']
        land, made = _variants(fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        canonical, duplicate = made
        model.ExpressionState.create(expression=canonical, assigned_to='u1')
        model.Expression.update(readable='texte du doublon',
                                http_status='200').where(
            model.Expression.id == duplicate.id).execute()

        totals = normalize_pipeline.normalize_land(land)

        assert totals['merged'] == 1
        kept = model.Expression.get_by_id(canonical.id)
        assert (kept.readable, kept.http_status) == (None, '200')

    def test_a_merge_carries_the_provenance_to_the_canonical_page(
            self, fresh_db, dedup_rules):
        model = fresh_db['model']
        land, made = _variants(fresh_db, ['https://a.eu/p', 'http://www.a.eu/p'])
        first = model.SearchQuery.create(land=land, query='a',
                                         strategy='fallback')
        second = model.SearchQuery.create(land=land, query='b',
                                          strategy='fallback')
        canonical, duplicate = made
        model.ExpressionQuery.create(expression=canonical, searchquery=first,
                                     depth=2, found_at='2026-03-01 10:00:00')
        model.ExpressionQuery.create(expression=duplicate, searchquery=first,
                                     depth=1, found_at='2026-04-01 10:00:00')
        model.ExpressionQuery.create(expression=duplicate, searchquery=second,
                                     depth=0, found_at='2026-02-01 10:00:00')

        totals = normalize_pipeline.normalize_land(land)

        assert totals['merged'] == 1
        rows = model.DB.execute_sql(
            "SELECT expression_id, searchquery_id, depth, found_at"
            " FROM expressionquery ORDER BY searchquery_id").fetchall()
        assert rows == [
            (canonical.id, first.id, 1, '2026-03-01 10:00:00'),
            (canonical.id, second.id, 0, '2026-02-01 10:00:00'),
        ]
