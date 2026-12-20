"""Search provenance and dated queries in the history (C4c, X2).

`search run` writes the providers asked for, the launch time and one
`expressionquery` row per stored result, prints the query id and the count
of results the engine refused. `land urlist` writes one `searchquery` per
date window (with its `searchresultlog` and `expressionquery` rows), prints
its id, and counts an URL already known under its normalized form as
skipped. Neither route adds a term to the dictionary. No network: the
multi-API router is replaced by fake providers, SerpAPI by the `_http_get`
seam of `mwi.serpapi_router`.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import re
from typing import List, Optional

import pytest

from mwi import serpapi_router
from mwi.search import SearchResult, SearchRouter
from mwi.search.models import ProviderStatus
from mwi.search.providers.base import BaseProvider


# ---------------------------------------------------------------------------
# search run
# ---------------------------------------------------------------------------

class _FakeProvider(BaseProvider):
    """Canned results, or a failure, without any network call."""

    def __init__(self, name: str, urls: List[str], fail: bool = False) -> None:
        super().__init__()
        self.name = name
        self._urls = urls
        self._fail = fail
        self.called_at: Optional[datetime.datetime] = None

    def is_configured(self) -> bool:
        return True

    async def search(self, session, query, num=20, language="fr"):
        self.called_at = datetime.datetime.now()
        await asyncio.sleep(0.01)
        if self._fail:
            self._mark_error(ProviderStatus.ERROR, "simulated failure")
            return []
        self._mark_call()
        self.last_status = ProviderStatus.OK
        return [SearchResult(url=u, title=f"T{i}", snippet=f"S{i}",
                             rank=i + 1, providers=self.name)
                for i, u in enumerate(self._urls)]


def _router(*providers: _FakeProvider) -> SearchRouter:
    router = SearchRouter()
    for provider in providers:
        router.register(provider)
    return router


@pytest.fixture()
def search_land(fresh_db):
    m = fresh_db["model"]
    land = m.Land.create(name="LProv", description="d", lang="fr")
    return {**fresh_db, "land": land}


def _run(env, monkeypatch, router, **kwargs):
    controller = env["controller"]
    core = env["core"]
    SC = controller.SearchController
    monkeypatch.setattr(SC, "_build_router", lambda: router)
    args = dict(land="LProv", query="q", limit=10, strategy="fallback",
                language="fr", providers=None)
    args.update(kwargs)
    return SC.run(core.Namespace(**args))


def _dictionary_counts(m):
    return m.Word.select().count(), m.LandDictionary.select().count()


class TestSearchRunProvenance:

    def test_providers_requested_lists_the_asked_providers(
            self, search_land, monkeypatch):
        m = search_land["model"]
        router = _router(_FakeProvider("searxng", ["https://a.example/1"]),
                         _FakeProvider("brave", []))
        assert _run(search_land, monkeypatch, router,
                    providers="Brave, searxng,brave") == 1
        sq = m.SearchQuery.get()
        assert sq.providers_requested == "brave+searxng"

    def test_providers_requested_defaults_to_every_registered_provider(
            self, search_land, monkeypatch):
        m = search_land["model"]
        router = _router(_FakeProvider("searxng", ["https://a.example/1"]),
                         _FakeProvider("brave", []))
        assert _run(search_land, monkeypatch, router) == 1
        assert m.SearchQuery.get().providers_requested == "searxng+brave"

    def test_created_at_is_the_launch_before_the_search(
            self, search_land, monkeypatch):
        m = search_land["model"]
        provider = _FakeProvider("searxng", ["https://a.example/1"])
        assert _run(search_land, monkeypatch, _router(provider)) == 1
        sq = m.SearchQuery.get()
        assert provider.called_at is not None
        assert sq.created_at <= provider.called_at
        assert sq.created_at < sq.completed_at

    def test_one_expressionquery_per_stored_result_none_for_refused(
            self, search_land, monkeypatch, capsys):
        m = search_land["model"]
        router = _router(_FakeProvider("searxng", [
            "https://a.example/1",
            "https://a.example/2",
            "https://a.example/doc.pdf",  # not crawlable: refused
        ]))
        assert _run(search_land, monkeypatch, router) == 1
        sq = m.SearchQuery.get()
        rows = list(m.ExpressionQuery.select()
                    .where(m.ExpressionQuery.searchquery == sq)
                    .order_by(m.ExpressionQuery.expression))
        logs = list(m.SearchResultLog.select()
                    .where(m.SearchResultLog.search_query == sq))
        assert len(logs) == 2
        assert len(rows) == 2
        assert {r.expression_id for r in rows} == {
            log.expression_id for log in logs}
        assert all(r.depth == 0 for r in rows)
        assert all(r.found_at is not None for r in rows)
        out = capsys.readouterr().out
        assert ("[search run] 1 refused (removed from this land or not "
                "crawlable).") in out

    def test_two_results_folded_into_one_page_give_one_row(
            self, search_land, monkeypatch):
        m = search_land["model"]
        router = _router(_FakeProvider("searxng", [
            "https://a.example/p",
            "https://a.example/p?utm_source=news",
        ]))
        assert _run(search_land, monkeypatch, router) == 1
        assert m.Expression.select().count() == 1
        assert m.SearchResultLog.select().count() == 1
        assert m.ExpressionQuery.select().count() == 1

    def test_known_page_is_tied_to_the_new_query(
            self, search_land, monkeypatch):
        m = search_land["model"]
        router = _router(_FakeProvider("searxng", ["https://a.example/1"]))
        assert _run(search_land, monkeypatch, router, query="q1") == 1
        router2 = _router(_FakeProvider("searxng", ["https://a.example/1"]))
        assert _run(search_land, monkeypatch, router2, query="q2") == 1
        assert m.ExpressionQuery.select().count() == 2
        assert m.Expression.select().count() == 1

    def test_query_id_line_gives_the_real_id(
            self, search_land, monkeypatch, capsys):
        m = search_land["model"]
        router = _router(_FakeProvider("searxng", ["https://a.example/1"]))
        assert _run(search_land, monkeypatch, router) == 1
        out = capsys.readouterr().out
        match = re.search(r"^\[search run\] query id=(\d+)$", out, re.M)
        assert match is not None
        assert int(match.group(1)) == m.SearchQuery.get().id
        # The existing lines are unchanged.
        assert ("[search run] 1 URLs from providers — 1 new in Land, "
                "0 already present.") in out
        assert ("[search run] 0 refused (removed from this land or not "
                "crawlable).") in out

    def test_no_term_added_to_the_dictionary(self, search_land, monkeypatch):
        m = search_land["model"]
        before = _dictionary_counts(m)
        router = _router(_FakeProvider("searxng", ["https://a.example/1"]))
        assert _run(search_land, monkeypatch, router,
                    query="humanités numériques") == 1
        assert _dictionary_counts(m) == before

    def test_empty_success_and_total_failure_each_write_a_readable_query(
            self, search_land, monkeypatch):
        m = search_land["model"]
        assert _run(search_land, monkeypatch,
                    _router(_FakeProvider("searxng", [])),
                    query="empty") == 1
        assert _run(search_land, monkeypatch,
                    _router(_FakeProvider("searxng", [], fail=True)),
                    query="failed") == 1
        empty = m.SearchQuery.get(m.SearchQuery.query == "empty")
        failed = m.SearchQuery.get(m.SearchQuery.query == "failed")
        assert empty.num_collected == failed.num_collected == 0
        assert empty.providers_requested == failed.providers_requested == "searxng"
        e = json.loads(empty.usage_report)["searxng"]
        f = json.loads(failed.usage_report)["searxng"]
        assert (e["calls"], e["errors"], e["status"]) == (1, 0, "ok")
        assert (f["calls"], f["errors"], f["status"]) == (0, 1, "error")
        assert m.ExpressionQuery.select().count() == 0


# ---------------------------------------------------------------------------
# land urlist
# ---------------------------------------------------------------------------

def _payload(*entries):
    """SerpAPI-shaped payload; each entry is (position, link)."""
    return {"organic_results": [
        {"position": pos, "title": f"Title {link}", "link": link, "date": None}
        for pos, link in entries]}


@pytest.fixture()
def urlist_land(fresh_db, monkeypatch):
    controller = fresh_db["controller"]
    m = fresh_db["model"]
    monkeypatch.setattr(controller.settings, "SERPAPI_API_KEY", "fake-key",
                        raising=False)
    monkeypatch.setattr(serpapi_router, "_jitter_sleep", lambda _b: None)
    land = m.Land.create(name="LUrl", description="d", lang="fr")
    return {**fresh_db, "land": land}


def _urlist(env, **kwargs):
    args = dict(object="land", verb="urlist", name="LUrl", query="q",
                engine="google", sleep=0.0)
    args.update(kwargs)
    return env["cli"].command_run(args)


def _three_months(fake):
    """Route the Jan / Feb / Mar 2024 windows of a google query to `fake`."""
    def fake_http_get(params):
        tbs = str(params.get("tbs", ""))
        month = re.search(r"cd_min:(\d\d)/", tbs)
        return fake(int(month.group(1)) if month else None)
    return fake_http_get


class TestUrlistTrace:

    def test_a_period_is_one_query_made_of_several_windows(
            self, urlist_land, monkeypatch, capsys):
        m = urlist_land["model"]

        def by_month(month):
            if month == 1:
                return _payload((1, "https://a.example/jan1"),
                                (4, "https://a.example/both"))
            if month == 2:
                return {"error": "Google hasn't returned any results for this query."}
            return _payload((2, "https://a.example/both"),
                            (3, "https://a.example/mar1"))

        monkeypatch.setattr(serpapi_router, "_http_get", _three_months(by_month))
        assert _urlist(urlist_land, datestart="2024-01-01",
                       dateend="2024-03-31", timestep="month") == 1

        sq = m.SearchQuery.get()
        assert m.SearchQuery.select().count() == 1
        assert (sq.strategy, sq.providers_requested, sq.language,
                sq.num_requested) == ("urlist", "serpapi:google", "fr", 0)
        assert sq.date_from == datetime.datetime(2024, 1, 1)
        assert sq.date_to == datetime.datetime(2024, 3, 31)
        assert sq.created_at <= sq.completed_at
        # The query starts before its pages are created: they are new to it.
        page = m.Expression.get(m.Expression.url == "https://a.example/jan1")
        assert sq.created_at <= page.created_at

        # An address two windows bring is logged once, at its best rank.
        logs = {log.url: log.rank_min for log in m.SearchResultLog.select()}
        assert logs == {"https://a.example/jan1": 1, "https://a.example/both": 2,
                        "https://a.example/mar1": 3}
        assert sq.num_collected == 3
        assert m.ExpressionQuery.select().count() == 3

        usage = json.loads(sq.usage_report)
        assert list(usage) == ["serpapi"]
        serpapi = usage["serpapi"]
        assert (serpapi["calls"], serpapi["errors"], serpapi["status"]) == (
            3, 0, "ok")
        assert serpapi["windows"] == {
            "step": "month", "asked": 3, "done": 3, "failed": 0}

        out = capsys.readouterr().out
        assert re.findall(r"^\[urlist\] query id=(\d+)$", out, re.M) == [str(sq.id)]

    def test_an_abandoned_window_leaves_the_query_not_completed(
            self, urlist_land, monkeypatch):
        m = urlist_land["model"]

        def by_month(month):
            if month == 2:
                raise serpapi_router.TransientSearchError("HTTP 503")
            return _payload((1, f"https://a.example/{month}"))

        monkeypatch.setattr(serpapi_router, "_http_get", _three_months(by_month))
        assert _urlist(urlist_land, datestart="2024-01-01",
                       dateend="2024-03-31", timestep="month") == 1
        sq = m.SearchQuery.get()
        assert sq.completed_at is None
        assert sq.num_collected == 2
        serpapi = json.loads(sq.usage_report)["serpapi"]
        assert (serpapi["calls"], serpapi["errors"], serpapi["status"]) == (
            2, 1, "error")
        assert serpapi["windows"] == {
            "step": "month", "asked": 3, "done": 2, "failed": 1}

    def test_an_interruption_keeps_the_windows_already_read(
            self, urlist_land, monkeypatch):
        m = urlist_land["model"]

        def by_month(month):
            if month == 2:
                raise KeyboardInterrupt
            return _payload((1, f"https://a.example/{month}"))

        monkeypatch.setattr(serpapi_router, "_http_get", _three_months(by_month))
        with pytest.raises(KeyboardInterrupt):
            _urlist(urlist_land, datestart="2024-01-01",
                    dateend="2024-03-31", timestep="month")
        sq = m.SearchQuery.get()
        # The period asked for, and how far it went.
        assert sq.date_to == datetime.datetime(2024, 3, 31)
        assert (sq.num_collected, sq.completed_at) == (1, None)
        assert json.loads(sq.usage_report)["serpapi"]["windows"] == {
            "step": "month", "asked": 3, "done": 1, "failed": 0}

    def test_a_second_launch_is_a_second_query(self, urlist_land, monkeypatch):
        m = urlist_land["model"]
        monkeypatch.setattr(
            serpapi_router, "_http_get",
            lambda p: _payload((1, "https://a.example/1")))
        for _ in range(2):
            assert _urlist(urlist_land, datestart="2024-01-01",
                           dateend="2024-02-29", timestep="month") == 1
        assert [q.num_collected for q in m.SearchQuery.select()] == [1, 1]

    def test_ranks_and_provenance(self, urlist_land, monkeypatch):
        m = urlist_land["model"]
        payload = _payload((5, "https://a.example/x"),
                           (None, "https://a.example/y"),
                           (7, "https://a.example/x"))
        monkeypatch.setattr(serpapi_router, "_http_get", lambda p: payload)
        assert _urlist(urlist_land) == 1
        sq = m.SearchQuery.get()
        logs = {log.url: log for log in m.SearchResultLog.select()}
        assert set(logs) == {"https://a.example/x", "https://a.example/y"}
        # Position returned by SerpAPI, else arrival order; best rank kept.
        assert logs["https://a.example/x"].rank_min == 5
        assert logs["https://a.example/y"].rank_min == 2
        assert all(log.providers == "serpapi:google" for log in logs.values())
        assert all(log.search_query_id == sq.id for log in logs.values())
        assert all(log.expression_id is not None for log in logs.values())
        rows = list(m.ExpressionQuery.select())
        assert {r.expression_id for r in rows} == {
            log.expression_id for log in logs.values()}
        assert all(r.depth == 0 and r.searchquery_id == sq.id for r in rows)
        assert sq.num_collected == 2

    def test_url_known_under_its_normalized_form_is_skipped(
            self, urlist_land, monkeypatch, capsys):
        m = urlist_land["model"]
        core = urlist_land["core"]
        core.add_expression(urlist_land["land"], "https://a.example/page")
        payload = _payload((1, "https://a.example/page?utm_source=news"))
        monkeypatch.setattr(serpapi_router, "_http_get", lambda p: payload)
        assert _urlist(urlist_land) == 1
        out = capsys.readouterr().out
        assert "[urlist] Added 0 new URLs, skipped 1" in out
        assert m.Expression.select().count() == 1
        # The known page is still tied to the query that found it again.
        assert m.ExpressionQuery.select().count() == 1
        assert m.SearchQuery.get().num_collected == 1

    def test_without_dates_a_single_query(self, urlist_land, monkeypatch,
                                          capsys):
        m = urlist_land["model"]
        payload = _payload((1, "https://a.example/1"))
        monkeypatch.setattr(serpapi_router, "_http_get", lambda p: payload)
        assert _urlist(urlist_land, engine="bing") == 1
        sq = m.SearchQuery.get()
        assert sq.date_from is None and sq.date_to is None
        assert sq.completed_at is not None
        assert "windows" not in json.loads(sq.usage_report)["serpapi"]
        assert sq.providers_requested == "serpapi:bing"
        assert m.SearchResultLog.get().providers == "serpapi:bing"
        out = capsys.readouterr().out
        assert f"[urlist] query id={sq.id}" in out

    def test_no_term_added_to_the_dictionary(self, urlist_land, monkeypatch):
        m = urlist_land["model"]
        before = _dictionary_counts(m)
        payload = _payload((1, "https://a.example/1"))
        monkeypatch.setattr(serpapi_router, "_http_get", lambda p: payload)
        assert _urlist(urlist_land, query="humanités numériques") == 1
        assert _dictionary_counts(m) == before

    def test_total_failure_keeps_the_query_and_fails(
            self, urlist_land, monkeypatch):
        m = urlist_land["model"]

        def always_down(_month):
            raise serpapi_router.TransientSearchError("HTTP 503")

        monkeypatch.setattr(serpapi_router, "_http_get",
                            _three_months(always_down))
        assert _urlist(urlist_land, datestart="2024-01-01",
                       dateend="2024-03-31", timestep="month") == 0
        sq = m.SearchQuery.get()
        assert sq.completed_at is None
        serpapi = json.loads(sq.usage_report)["serpapi"]
        assert (serpapi["errors"], serpapi["status"]) == (3, "error")
        assert serpapi["windows"]["failed"] == 3

    def test_immediate_fatal_error_is_traced(self, urlist_land, monkeypatch):
        m = urlist_land["model"]
        monkeypatch.setattr(
            serpapi_router, "_http_get",
            lambda p: {"error": "You have reached your monthly searches limit."})
        assert _urlist(urlist_land) == 0
        sq = m.SearchQuery.get()
        assert sq.completed_at is None
        assert sq.num_collected == 0
        usage = json.loads(sq.usage_report)["serpapi"]
        assert (usage["calls"], usage["errors"], usage["status"]) == (
            0, 1, "quota_exceeded")

    def test_patched_fetch_returning_a_list_is_traced_once(
            self, urlist_land, monkeypatch):
        """External callers that replace the fetch with a plain list (no
        window hook) still leave one query, its usage unknown."""
        controller = urlist_land["controller"]
        m = urlist_land["model"]
        monkeypatch.setattr(
            controller.core, "fetch_serpapi_url_list",
            lambda **kwargs: [{"position": 1, "title": "T",
                               "link": "https://a.example/1", "date": None}])
        assert _urlist(urlist_land) == 1
        sq = m.SearchQuery.get()
        assert sq.usage_report is None
        assert sq.num_collected == 1
        assert m.ExpressionQuery.select().count() == 1


def test_report_hook_counts_the_pages_served(monkeypatch):
    """`run_search` hands each window over with the pages SerpAPI served."""
    first = _payload((1, "https://a.example/1"))
    first["serpapi_pagination"] = {
        "next_offset": 10, "next_link": "https://serpapi.com/search?start=10"}
    pages = iter([first, _payload((11, "https://a.example/11"))])
    monkeypatch.setattr(serpapi_router, "_http_get", lambda p: next(pages))
    monkeypatch.setattr(serpapi_router, "_jitter_sleep", lambda _b: None)
    reports = []
    serpapi_router.run_search(serpapi_router.SearchRequest(
        api_key="fake", query="x", engine="google",
        window_report_hook=lambda ws, we, res, out: reports.append(
            (ws, we, len(res), out.calls, out.errors, out.status,
             out.completed))))
    assert reports == [(None, None, 2, 2, 0, "ok", True)]


# ---------------------------------------------------------------------------
# X14: found_at is naive UTC, whatever the host's time zone
# ---------------------------------------------------------------------------

@pytest.fixture()
def far_time_zone():
    """Run the test in a zone 14 hours ahead of UTC, then restore the zone."""
    import os
    import time
    before = os.environ.get("TZ")
    os.environ["TZ"] = "Pacific/Kiritimati"
    time.tzset()
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = before
        time.tzset()


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _assert_found_at_is_utc(m):
    rows = list(m.ExpressionQuery.select())
    assert rows
    # The zone is far from UTC: local time cannot pass for UTC here.
    assert abs((datetime.datetime.now() - _utc_now()).total_seconds()) > 3600
    for row in rows:
        assert abs((row.found_at - _utc_now()).total_seconds()) < 60


class TestFoundAtIsUtc:

    def test_search_run(self, search_land, monkeypatch, far_time_zone):
        m = search_land["model"]
        router = _router(_FakeProvider("searxng", ["https://a.example/1"]))
        assert _run(search_land, monkeypatch, router) == 1
        _assert_found_at_is_utc(m)

    def test_land_urlist(self, urlist_land, monkeypatch, far_time_zone):
        m = urlist_land["model"]
        payload = _payload((1, "https://a.example/1"))
        monkeypatch.setattr(serpapi_router, "_http_get", lambda p: payload)
        assert _urlist(urlist_land) == 1
        _assert_found_at_is_utc(m)


# ---------------------------------------------------------------------------
# X15: one lookup of the SerpAPI key, MWI_SERPAPI_API_KEY as the last source
# ---------------------------------------------------------------------------

def _only_mwi_serpapi_key(controller, monkeypatch):
    """Empty every other source of the key, on every live settings object."""
    import sys
    for obj in {id(o): o for o in (sys.modules.get("settings"),
                                   controller.settings) if o is not None}.values():
        monkeypatch.setattr(obj, "SERPAPI_API_KEY", "", raising=False)
        monkeypatch.setattr(obj, "serpapi_api_key", "", raising=False)
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    monkeypatch.setenv("MWI_SERPAPI_API_KEY", "fake-mwi-key")


class TestSerpApiKeyFromMwiVariable:

    def test_search_check_says_serpapi_configured(self, fresh_db, monkeypatch,
                                                  capsys):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        _only_mwi_serpapi_key(controller, monkeypatch)
        from mwi.search.providers.serpapi import SerpApiProvider
        assert SerpApiProvider().is_configured()
        assert controller.SearchController.check(core.Namespace()) == 1
        out = capsys.readouterr().out
        assert re.search(r"^serpapi\s+yes$", out, re.M)
        assert "fake-mwi-key" not in out

    def test_land_urlist_passes_the_key_check(self, fresh_db, monkeypatch,
                                              capsys):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        _only_mwi_serpapi_key(controller, monkeypatch)
        ret = controller.LandController.urlist(
            core.Namespace(name="missing_land_x", query="q"))
        assert ret == 0
        out = capsys.readouterr().out
        assert "key missing" not in out
        assert "not found" in out
        assert "fake-mwi-key" not in out

    def test_without_any_source_both_say_missing(self, fresh_db, monkeypatch,
                                                 capsys):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        _only_mwi_serpapi_key(controller, monkeypatch)
        monkeypatch.delenv("MWI_SERPAPI_API_KEY")
        from mwi.search.providers.serpapi import SerpApiProvider
        assert not SerpApiProvider().is_configured()
        assert controller.LandController.urlist(
            core.Namespace(name="missing_land_x", query="q")) == 0
        assert "key missing" in capsys.readouterr().out
