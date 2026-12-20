"""Tests for the --retry-status CLI flag (sprint-403 Sprint 5).

Locks the contract that crawl_land selects expressions by http_status when
retry_status is provided, ignoring fetched_at. This is the backfill mode
used to retry the cascade (e.g. all 403s) on previously crawled URLs.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import patch


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _seed_land(m, name, status_map):
    """Create a land with expressions whose http_status follows status_map.

    status_map: list of (url_suffix, http_status, depth) tuples.
    All expressions have fetched_at set (to prove we ignore it).
    """
    domain = m.Domain.create(name=f"{name}.com")
    land = m.Land.create(name=name, description="t", lang="fr")
    exprs = []
    for suffix, status, depth in status_map:
        e = m.Expression.create(
            land=land, domain=domain,
            url=f"https://{name}.com/{suffix}",
            http_status=status,
            depth=depth,
            fetched_at=datetime.now(),
        )
        exprs.append(e)
    return land, exprs


class TestRetryStatusSelection:
    """crawl_land selects the right rows when retry_status is set."""

    def test_single_code_selects_only_matching_status(self, fresh_db):
        m = fresh_db["model"]
        core = fresh_db["core"]
        land, _ = _seed_land(m, "rs_single", [
            ("a", "200", 0),
            ("b", "403", 0),
            ("c", "403", 0),
            ("d", "404", 0),
        ])

        seen = []

        async def fake_with_media(expr, dictionary, session, store_html=False, issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake_with_media):
            run(core.crawl_land(land, retry_status=['403']))

        assert sorted(seen) == [
            "https://rs_single.com/b",
            "https://rs_single.com/c",
        ]

    def test_multiple_codes_union(self, fresh_db):
        m = fresh_db["model"]
        core = fresh_db["core"]
        land, _ = _seed_land(m, "rs_multi", [
            ("a", "200", 0),
            ("b", "403", 0),
            ("c", "429", 0),
            ("d", "404", 0),
            ("e", "503", 0),
        ])

        seen = []

        async def fake_with_media(expr, dictionary, session, store_html=False, issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake_with_media):
            run(core.crawl_land(land, retry_status=['403', '429', '503']))

        assert sorted(seen) == [
            "https://rs_multi.com/b",
            "https://rs_multi.com/c",
            "https://rs_multi.com/e",
        ]

    def test_retry_status_ignores_fetched_at(self, fresh_db):
        """All seeded expressions have fetched_at set; retry_status must still pick them."""
        m = fresh_db["model"]
        core = fresh_db["core"]
        land, _ = _seed_land(m, "rs_fetched", [
            ("a", "403", 0),
            ("b", "403", 0),
        ])
        # Sanity: fetched_at IS set
        assert m.Expression.select().where(
            m.Expression.land == land,
            m.Expression.fetched_at.is_null(False),
        ).count() == 2

        seen = []

        async def fake_with_media(expr, dictionary, session, store_html=False, issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake_with_media):
            run(core.crawl_land(land, retry_status=['403']))

        assert len(seen) == 2

    def test_retry_status_respects_limit(self, fresh_db):
        m = fresh_db["model"]
        core = fresh_db["core"]
        land, _ = _seed_land(m, "rs_limit", [
            ("a", "403", 0),
            ("b", "403", 0),
            ("c", "403", 0),
            ("d", "403", 0),
        ])

        seen = []

        async def fake_with_media(expr, dictionary, session, store_html=False, issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake_with_media):
            run(core.crawl_land(land, limit=2, retry_status=['403']))

        assert len(seen) == 2

    def test_retry_status_takes_precedence_over_http(self, fresh_db):
        """When both http and retry_status are provided, retry_status wins."""
        m = fresh_db["model"]
        core = fresh_db["core"]
        land, _ = _seed_land(m, "rs_prec", [
            ("a", "200", 0),
            ("b", "403", 0),
            ("c", "429", 0),
        ])

        seen = []

        async def fake_with_media(expr, dictionary, session, store_html=False, issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake_with_media):
            run(core.crawl_land(land, http='200', retry_status=['403', '429']))

        # http=200 ignored; retry_status drives selection
        assert sorted(seen) == [
            "https://rs_prec.com/b",
            "https://rs_prec.com/c",
        ]

    def test_no_retry_status_falls_back_to_fetched_at_null(self, fresh_db):
        """Default behaviour preserved: expressions never fetched."""
        m = fresh_db["model"]
        core = fresh_db["core"]
        domain = m.Domain.create(name="rs_default.com")
        land = m.Land.create(name="rs_default", description="t", lang="fr")
        # one fetched, one pending
        m.Expression.create(land=land, domain=domain,
                            url="https://rs_default.com/done",
                            http_status="200", depth=0,
                            fetched_at=datetime.now())
        m.Expression.create(land=land, domain=domain,
                            url="https://rs_default.com/pending",
                            depth=0)

        seen = []

        async def fake_with_media(expr, dictionary, session, store_html=False, issue_mode=None):
            seen.append(expr.url)
            return 1

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=fake_with_media):
            run(core.crawl_land(land))

        assert seen == ["https://rs_default.com/pending"]


    def test_retry_before_leaves_the_pages_already_retried(self, fresh_db):
        """Runs chained under one --retry-before move on: a page fetched again since,
        still in error, is not selected twice; a 403 never dated is selected."""
        m = fresh_db["model"]
        core = fresh_db["core"]
        land, exprs = _seed_land(m, "rs_before", [
            ("a", "403", 0), ("b", "403", 0), ("c", "403", 0), ("d", "200", 0)])
        m.Expression.update(fetched_at=datetime.now() - timedelta(days=1)).execute()
        m.Expression.update(fetched_at=None).where(
            m.Expression.id == exprs[2].id).execute()
        before = datetime.now()
        seen = []

        async def still_in_error(expr, dictionary, session, store_html=False, issue_mode=None):
            seen.append(expr.url)
            m.Expression.update(fetched_at=datetime.now()).where(
                m.Expression.id == expr.id).execute()
            return 0

        with patch.object(core, 'crawl_expression_with_media_analysis',
                          side_effect=still_in_error):
            totals = [run(core.crawl_land(land, limit=2, retry_status=['403'],
                                          retry_before=before)) for _ in range(3)]

        assert [url.rsplit("/", 1)[-1] for url in seen] == ["a", "b", "c"]
        assert totals == [(0, 2), (0, 1), (0, 0)]


class TestRetryBeforeOption:
    """--retry-before: an ISO date, read on the clock fetched_at is written with."""

    @staticmethod
    def _crawl(fresh_db, name, **options):
        core, controller = fresh_db["core"], fresh_db["controller"]
        fresh_db["model"].Land.create(name=name, description="t", lang="fr")
        received = []

        async def fake_crawl(land, *args, **kwargs):
            received.append(kwargs)
            return 0, 0

        with patch.object(core, 'crawl_land', side_effect=fake_crawl):
            code = controller.LandController.crawl(core.Namespace(name=name, **options))
        return code, received

    def test_a_dated_instant_becomes_the_local_clock(self, fresh_db):
        instant = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
        _, received = self._crawl(fresh_db, "rb_utc", retry_status="403",
                                  retry_before=instant.isoformat())
        assert received[0]['retry_before'] == instant.astimezone().replace(tzinfo=None)

    def test_absent_nothing_changes(self, fresh_db):
        _, received = self._crawl(fresh_db, "rb_none", retry_status="403")
        assert received[0]['retry_before'] is None

    def test_refused_without_codes_or_unreadable(self, fresh_db, capsys):
        code, received = self._crawl(fresh_db, "rb_alone", retry_before="2026-12-20")
        assert (code, received) == (0, [])
        code, received = self._crawl(fresh_db, "rb_bad", retry_status="403",
                                     retry_before="hier")
        assert (code, received) == (0, [])
        out = capsys.readouterr().out
        assert "--retry-before requires --retry-status" in out
        assert "--retry-before is not an ISO date" in out


class TestControllerParsing:
    """The CSV-to-list transformation used by LandController.crawl."""

    @staticmethod
    def _parse(raw):
        """Mirror of the parsing block in LandController.crawl."""
        if not raw:
            return None
        out = [s.strip() for s in raw.split(',') if s.strip()]
        return out or None

    def test_csv_with_spaces(self):
        assert self._parse("403, 429 ,406") == ['403', '429', '406']

    def test_single_code(self):
        assert self._parse("403") == ['403']

    def test_empty_string_is_none(self):
        assert self._parse("") is None

    def test_only_separators_is_none(self):
        assert self._parse(" , , ") is None

    def test_none_input_is_none(self):
        assert self._parse(None) is None
