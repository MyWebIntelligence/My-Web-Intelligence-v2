"""Pages of platforms: shortened addresses, channels read in the page, walls.

A shortened address (t.co, bit.ly, youtu.be...) is a wrapper, not a page: the
page takes the address it leads to and keeps the short one as its origin. A
platform whose address does not name its author (a YouTube video) takes its
domain from the page it was read from. X serves a notice instead of a post to
a client without JavaScript: that notice is not the text of a page.
"""
import asyncio
import datetime
import re
from argparse import Namespace
from unittest.mock import patch

import aiohttp
import pytest
from aioresponses import aioresponses

DEST = "https://www.lemonde.fr/politique/article/2019/01/05/gilets-jaunes.html"
WORDS = "Le maire a présenté son programme aux habitants de la ville. " * 6
ARTICLE = (f"<html lang='fr'><head><title>Article</title></head><body><article>"
           f"<h1>Article</h1><p>{WORDS}</p><p>{WORDS}</p></article></body></html>")
WATCH = ("<html lang='fr'><head><title>Vidéo</title></head><body>"
         "<span itemprop='author' itemscope itemtype='http://schema.org/Person'>"
         "<link itemprop='url' href='http://www.youtube.com/@rtl_france'>"
         "<link itemprop='name' content='RTL'></span>"
         f"<article><p>{WORDS}</p><p>{WORDS}</p></article></body></html>")
WALL = ("We’ve detected that JavaScript is disabled in this browser. Please "
        "enable JavaScript or switch to a supported browser to continue using "
        "x.com. You can see a list of supported browsers in our Help Center.")
WALL_PAGE = (f"<html><head><title>X</title></head><body><article><p>{WALL}</p>"
             "<p>Terms of Service Privacy Policy Cookie Policy</p></article>"
             "</body></html>")


# --- the address a shortened one leads to ---------------------------------

def test_the_known_shorteners_are_recognised():
    from mwi import shorteners
    for url in ("https://t.co/abc", "http://bit.ly/x", "https://youtu.be/ID",
                "https://www.goo.gl/x", "https://amzn.to/x", "https://lnkd.in/x"):
        assert shorteners.is_short(url), url
    for url in ("https://www.lemonde.fr/x", "https://x.com/a/status/1",
                "https://notbit.ly.example/x", "https://www.youtube.com/watch?v=x"):
        assert not shorteners.is_short(url), url


def test_youtu_be_is_rewritten_into_the_address_of_the_video_without_network():
    from mwi import shorteners
    assert shorteners.rewrite("https://youtu.be/NPLdqhuClvI?t=12") == \
        "https://www.youtube.com/watch?v=NPLdqhuClvI"
    assert shorteners.rewrite("https://youtu.be/") is None
    assert shorteners.rewrite("https://t.co/abc") is None


def test_the_redirection_page_of_t_co_gives_its_target():
    from mwi import shorteners
    page = ('<head><noscript><META http-equiv="refresh" content="0;URL=' + DEST
            + '"></noscript><title>' + DEST + '</title></head><script>'
            'window.opener = null; location.replace("https:\\/\\/www.lemonde.fr'
            '\\/a.html")</script>')
    assert shorteners.refresh_target(page) == DEST
    script_only = '<script>location.replace("https:\\/\\/www.lemonde.fr\\/a.html")</script>'
    assert shorteners.refresh_target(script_only) == "https://www.lemonde.fr/a.html"
    assert shorteners.refresh_target("<html><body>rien</body></html>") is None


def _resolve(url, setup):
    from mwi import shorteners

    async def run():
        async with aiohttp.ClientSession() as session:
            return await shorteners.resolve(url, session)

    with aioresponses() as m:
        setup(m)
        return asyncio.run(run())


def test_a_redirection_is_read_without_following_the_destination():
    found = _resolve("https://t.co/abc", lambda m: m.get(
        "https://t.co/abc", status=301, headers={"Location": DEST}))
    assert found == DEST


def test_a_chain_of_shorteners_is_followed_to_its_end():
    def setup(m):
        m.get("https://bit.ly/x", status=301, headers={"Location": "https://t.co/abc"})
        m.get("https://t.co/abc", status=200, body=(
            '<meta http-equiv="refresh" content="0;URL=' + DEST + '">'),
            content_type="text/html")
    assert _resolve("https://bit.ly/x", setup) == DEST


def test_a_relative_location_is_read_against_the_shortener():
    found = _resolve("https://bit.ly/x", lambda m: m.get(
        "https://bit.ly/x", status=302, headers={"Location": "/y"}))
    assert found is None  # https://bit.ly/y is still short: no end reached
    found = _resolve("https://amzn.to/x", lambda m: m.get(
        "https://amzn.to/x", status=301,
        headers={"Location": "https://www.amazon.fr/dp/B01"}))
    assert found == "https://www.amazon.fr/dp/B01"


def test_an_unanswered_shortener_gives_no_destination():
    from aiohttp import ClientConnectionError
    assert _resolve("https://t.co/abc", lambda m: m.get(
        "https://t.co/abc", exception=ClientConnectionError("down"))) is None
    assert _resolve("https://t.co/abc", lambda m: m.get(
        "https://t.co/abc", status=404)) is None


# --- the page takes the address it leads to --------------------------------

def _land(m, name="platform_pages"):
    return m.Land.create(name=name, description="t", lang="fr")


def _page(m, land, url, domain, depth=1, **fields):
    return m.Expression.create(land=land, domain=m.Domain.get_or_create(name=domain)[0],
                               url=url, depth=depth, **fields)


def _follow(core, page, destination):
    async def resolve(url, session, **kw):
        return destination

    with patch("mwi.shorteners.resolve", side_effect=resolve):
        return asyncio.run(core.follow_short_address(page, session=None))


def test_a_short_page_takes_the_address_it_leads_to(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co")
    decision, kept = _follow(core, page, DEST)
    assert decision == "renamed" and kept.id == page.id
    row = m.Expression.get_by_id(page.id)
    assert row.url == DEST
    assert row.original_url == "https://t.co/abc"
    assert row.domain.name == "www.lemonde.fr"


def test_a_short_page_merges_into_the_page_it_leads_to(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    source = _page(m, land, "https://www.ouest-france.fr/a", "www.ouest-france.fr", depth=0)
    short = _page(m, land, "https://t.co/abc", "t.co")
    target = _page(m, land, DEST, "www.lemonde.fr", depth=2)
    m.ExpressionLink.create(source=source, target=short)
    decision, kept = _follow(core, short, DEST)
    assert decision == "merged" and kept.id == target.id
    assert m.Expression.get_or_none(m.Expression.id == short.id) is None
    links = [(link.source_id, link.target_id) for link in m.ExpressionLink.select()]
    assert links == [(source.id, target.id)]


def test_a_destination_in_the_trash_leaves_the_short_page_as_it_is(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co")
    now = datetime.datetime.now()
    m.RemovedExpression.create(land=land, url=DEST, original_id=999, removed_at=now,
                               expires_at=now, schema_level="018")
    decision, kept = _follow(core, page, DEST)
    assert decision == "removed" and kept.id == page.id
    assert m.Expression.get_by_id(page.id).url == "https://t.co/abc"


def test_a_protected_short_page_is_left_as_it_is(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co")
    m.ExpressionState.create(expression=page, to_review=1)
    decision, _ = _follow(core, page, DEST)
    assert decision == "protected"
    assert m.Expression.get_by_id(page.id).url == "https://t.co/abc"


def test_an_unresolved_short_page_is_left_as_it_is(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co")
    decision, kept = _follow(core, page, None)
    assert decision == "unresolved" and kept.id == page.id
    assert m.Expression.get_by_id(page.id).url == "https://t.co/abc"


def test_youtu_be_merges_into_the_video_without_a_request(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    short = _page(m, land, "https://youtu.be/NPLdqhuClvI", "youtu.be")
    video = _page(m, land, "https://www.youtube.com/watch?v=NPLdqhuClvI",
                  "www.youtube.com")

    async def resolve(url, session, **kw):
        raise AssertionError("no request for youtu.be")

    with patch("mwi.shorteners.resolve", side_effect=resolve):
        decision, kept = asyncio.run(core.follow_short_address(short, session=None))
    assert decision == "merged" and kept.id == video.id


def test_the_reset_asks_the_next_crawl_to_read_the_destination(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co", http_status="200",
                 fetched_at=datetime.datetime.now())

    async def resolve(url, session, **kw):
        return DEST

    with patch("mwi.shorteners.resolve", side_effect=resolve):
        asyncio.run(core.follow_short_address(page, session=None, reset_status=True))
    row = m.Expression.get_by_id(page.id)
    assert row.http_status is None and row.fetched_at is None


# --- the crawl -------------------------------------------------------------

def _crawl(core, page, pages):
    from mwi.fetcher import FetchResult
    fetched = []

    async def fetch(url, session=None, **kw):
        fetched.append(url)
        return FetchResult(url=url, status_code='200', html=pages[url],
                           method_used='aiohttp')

    async def resolve(url, session, **kw):
        return DEST

    with patch.object(core, 'fetch_html', side_effect=fetch), \
            patch("mwi.shorteners.resolve", side_effect=resolve):
        result = asyncio.run(core.crawl_expression_with_media_analysis(
            page, [], session=None))
    return result, fetched


@pytest.fixture()
def crawl_db(fresh_db, monkeypatch):
    core = fresh_db["core"]
    monkeypatch.setattr(core.settings, "openrouter_enabled", False, raising=False)
    monkeypatch.setattr(core, "expression_relevance", lambda dictionary, page: 1)
    return fresh_db


def test_the_crawl_reads_the_destination_of_a_short_page(crawl_db):
    m, core = crawl_db["model"], crawl_db["core"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co")
    result, fetched = _crawl(core, page, {DEST: ARTICLE})
    assert result == 1 and fetched == [DEST]
    row = m.Expression.get_by_id(page.id)
    assert row.url == DEST and row.domain.name == "www.lemonde.fr"
    assert row.readable and "programme" in row.readable


def test_the_crawl_reads_nothing_of_a_short_page_merged(crawl_db):
    m, core = crawl_db["model"], crawl_db["core"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co")
    _page(m, land, DEST, "www.lemonde.fr")
    result, fetched = _crawl(core, page, {})
    assert result == 1 and fetched == []
    assert m.Expression.get_or_none(m.Expression.id == page.id) is None


def test_the_crawl_takes_the_channel_of_a_video_from_its_page(crawl_db):
    m, core = crawl_db["model"], crawl_db["core"]
    land = _land(m)
    url = "https://www.youtube.com/watch?v=Ro_N_DDqLOg"
    page = _page(m, land, url, "www.youtube.com")
    assert _crawl(core, page, {url: WATCH})[0] == 1
    assert m.Expression.get_by_id(page.id).domain.name == "www.youtube.com/@rtl_france"


def test_the_crawl_keeps_no_text_of_a_wall_of_x(crawl_db):
    m, core = crawl_db["model"], crawl_db["core"]
    land = _land(m)
    url = "https://x.com/camille_exemple/status/1"
    page = _page(m, land, url, "x.com/camille_exemple", readable=WALL, relevance=1,
                 readable_at=datetime.datetime.now(),
                 approved_at=datetime.datetime.now())
    assert _crawl(core, page, {url: WALL_PAGE})[0] == 0
    row = m.Expression.get_by_id(page.id)
    assert row.readable is None and row.relevance is None
    assert row.readable_at is None and row.approved_at is None
    assert row.http_status == '200'


def test_a_wall_is_told_from_a_page_quoting_the_notice():
    from mwi import core
    assert core.is_walled("https://x.com/a/status/1", WALL)
    assert core.is_walled("https://twitter.com/a/status/1", WALL)
    assert not core.is_walled("https://www.lemonde.fr/a", WALL)
    assert not core.is_walled("https://x.com/a/status/1", WALL + " " + WORDS * 3)


# --- domains found in the page survive a recompute from the address --------

def test_redomain_keeps_the_channel_found_in_the_page(fresh_db, capsys):
    from mwi import upkeep
    m = fresh_db["model"]
    land = _land(m)
    video = _page(m, land, "https://www.youtube.com/watch?v=x", "www.youtube.com/@rtl_france")
    upkeep.redomain(Namespace(name=land.name, dry_run="TRUE", report=None))
    assert '"to_move": 0' in capsys.readouterr().out
    assert m.Expression.get_by_id(video.id).domain.name == "www.youtube.com/@rtl_france"


def test_an_old_name_that_is_no_author_is_not_kept(fresh_db):
    from mwi import core
    assert not core.found_in_page("https://twitter.com/intent/tweet?text=a",
                                  "twitter.com/intent")
    assert not core.found_in_page("https://www.youtube.com/watch?v=x",
                                  "www.youtube.com/channel")
    assert core.found_in_page("https://www.youtube.com/watch?v=x",
                              "www.youtube.com/@rtl_france")
    assert core.found_in_page("https://www.youtube.com/watch?v=x",
                              "www.youtube.com/@ChaîneÉtéExemple")
    assert not core.found_in_page("https://www.lemonde.fr/a", "www.youtube.com/@rtl")


def test_heuristic_update_by_address_keeps_the_channel_found_in_the_page(fresh_db):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    video = _page(m, land, "https://www.youtube.com/watch?v=x", "www.youtube.com/@rtl_france")
    assert core.update_heuristic(land) == 0
    assert m.Expression.get_by_id(video.id).domain.name == "www.youtube.com/@rtl_france"


# --- land unshorten: the pages already stored ------------------------------

def _unshorten(upkeep, land, dry_run, tmp_path=None, destinations=None):
    async def resolve(url, session, **kw):
        return (destinations or {}).get(url)

    report = str(tmp_path / "unshorten.csv") if tmp_path else None
    with patch("mwi.shorteners.resolve", side_effect=resolve):
        return upkeep.unshorten(Namespace(name=land.name, dry_run=dry_run,
                                          report=report, limit=None))


def test_unshorten_previews_without_network_and_writes_nothing(fresh_db, capsys):
    from mwi import upkeep
    m = fresh_db["model"]
    land = _land(m)
    page = _page(m, land, "https://t.co/abc", "t.co")
    wall = _page(m, land, "https://x.com/a/status/1", "x.com/a", readable=WALL)
    assert _unshorten(upkeep, land, "TRUE", destinations=None) == 1
    out = capsys.readouterr().out
    assert '"short": 1' in out and '"walls": 1' in out
    assert m.Expression.get_by_id(page.id).url == "https://t.co/abc"
    assert m.Expression.get_by_id(wall.id).readable == WALL


def test_unshorten_resolves_the_short_pages_and_empties_the_walls(
        fresh_db, tmp_path, capsys):
    from mwi import upkeep
    m = fresh_db["model"]
    land = _land(m)
    read = _page(m, land, "https://t.co/abc", "t.co", http_status="200",
                 fetched_at=datetime.datetime.now(), readable=WALL)
    unread = _page(m, land, "https://bit.ly/x", "bit.ly")
    lost = _page(m, land, "https://t.co/gone", "t.co")
    wall = _page(m, land, "https://x.com/a/status/1", "x.com/a", readable=WALL,
                 relevance=1)
    kept = _page(m, land, "https://x.com/b/status/2", "x.com/b", readable=WALL)
    m.ExpressionState.create(expression=kept, to_review=1)
    destinations = {"https://t.co/abc": DEST,
                    "https://bit.ly/x": "https://www.liberation.fr/a"}
    assert _unshorten(upkeep, land, "FALSE", tmp_path, destinations) == 1
    out = capsys.readouterr().out
    assert '"renamed": 2' in out and '"unresolved": 1' in out
    assert '"emptied": 1' in out
    first = m.Expression.get_by_id(read.id)
    assert first.url == DEST and first.http_status is None
    assert m.Expression.get_by_id(unread.id).domain.name == "www.liberation.fr"
    assert m.Expression.get_by_id(lost.id).url == "https://t.co/gone"
    assert m.Expression.get_by_id(wall.id).readable is None
    assert m.Expression.get_by_id(kept.id).readable == WALL
    lines = (tmp_path / "unshorten.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "page_id,address,destination,decision,into_id"
    assert len(lines) == 4


def test_unshorten_refuses_an_unknown_land(fresh_db, capsys):
    from mwi import upkeep
    assert upkeep.unshorten(Namespace(name="absent", dry_run="TRUE", report=None,
                                      limit=None)) == 0
    assert "not found" in capsys.readouterr().out


def test_a_consent_screen_gives_no_domain():
    # Google answers a client in Europe with its consent screen: its
    # canonical address is that screen's, not the article's.
    from mwi import core
    page = ("<html><head><link rel='canonical' href='https://consent.google.com/ml"
            "?continue=https://news.google.com/articles/x'></head><body></body></html>")
    assert core.domain_from_html("https://news.google.com/articles/x", page) is None
    youtube = ("<html><body><span itemprop='author'><link itemprop='url' "
               "href='https://consent.youtube.com/m'></span></body></html>")
    assert core.domain_from_html("https://www.youtube.com/watch?v=x", youtube) is None


OEMBED = re.compile(r"^https://www\.youtube\.com/oembed\?.*$")


def _channels(core, land, limit=10):
    return asyncio.run(core.fetch_missing_channels(land, limit=limit))


def test_a_video_takes_its_channel_from_oembed(fresh_db):
    # 2026-12-21: YouTube answered 429 to the reading of its pages; its
    # oEmbed answer names the channel in a few bytes.
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    page = _page(m, land, "https://www.youtube.com/watch?v=b", "www.youtube.com")
    with aioresponses() as mocked:
        mocked.get(OEMBED, payload={"author_url": "https://www.youtube.com/@rtl_france"})
        authors = _channels(core, land)
    assert authors == {str(page.url): "https://www.youtube.com/@rtl_france"}
    assert core.update_heuristic(land, use_html=True, author_map=authors) == 1
    assert m.Expression.get_by_id(page.id).domain.name == "www.youtube.com/@rtl_france"


def test_an_accented_channel_is_kept_whole():
    from mwi import core
    url = "https://www.youtube.com/watch?v=a"
    assert (core.channel_from_author(url, "https://www.youtube.com/@ChaîneÉtéExemple")
            == "www.youtube.com/@ChaîneÉtéExemple")


def test_a_relative_author_is_read_from_the_oembed_endpoint():
    # 2026-12-21: 8 answers of 1 519 named "/@nytimes"; a page on
    # m.youtube.com must not make a channel of its own host.
    from mwi import core
    for url in ("https://www.youtube.com/watch?v=a", "https://m.youtube.com/watch?v=a"):
        assert core.channel_from_author(url, "/@nytimes") == "www.youtube.com/@nytimes"


def test_an_author_of_another_site_is_not_a_channel():
    from mwi import core
    url = "https://www.youtube.com/watch?v=a"
    assert core.channel_from_author(url, "https://consent.youtube.com/m") is None
    assert core.channel_from_author(url, "https://example.org/@x") is None
    assert core.channel_from_author(url, "https://www.youtube.com/") is None


def test_the_catch_up_asks_again_no_video_whose_channel_is_known(fresh_db):
    # A run bounded by --limit must move on to the videos left.
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    _page(m, land, "https://www.youtube.com/watch?v=a", "www.youtube.com/@rtl_france")
    _page(m, land, "https://www.youtube.com/watch?v=b", "www.youtube.com")
    with aioresponses() as mocked:
        mocked.get(OEMBED, payload={"author_url": "https://www.youtube.com/@x"})
        authors = _channels(core, land, limit=1)
        asked = sum(len(calls) for calls in mocked.requests.values())
    assert list(authors) == ["https://www.youtube.com/watch?v=b"]
    assert asked == 1


def test_a_refused_or_removed_video_gives_no_channel(fresh_db, capsys):
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    _page(m, land, "https://www.youtube.com/watch?v=a", "www.youtube.com")
    _page(m, land, "https://www.youtube.com/watch?v=b", "www.youtube.com")
    _page(m, land, "https://www.youtube.com/watch?v=c", "www.youtube.com")
    with aioresponses() as mocked:
        mocked.get(OEMBED, status=429)
        mocked.get(OEMBED, status=404)
        mocked.get(OEMBED, exception=aiohttp.ClientConnectionError("down"))
        assert _channels(core, land) == {}
    out = capsys.readouterr().out
    assert "0 channel(s) read, 1 refused (429), 1 without author, 1 error(s)" in out


def test_the_page_of_a_video_is_no_longer_fetched(fresh_db):
    # Its channel comes from oEmbed: fetching the page drew the 429.
    from mwi.fetcher import FetchResult
    m, core = fresh_db["model"], fresh_db["core"]
    land = _land(m)
    _page(m, land, "https://www.youtube.com/watch?v=b", "www.youtube.com")
    _page(m, land, "https://www.dailymotion.com/video/x1", "www.dailymotion.com")
    fetched = []

    async def fetch(url, session=None, **kw):
        fetched.append(url)  # an exception here would be swallowed and logged
        return FetchResult(url=url, status_code='200', html=WATCH, method_used='aiohttp')

    with patch.object(core, 'fetch_html', side_effect=fetch):
        html_map = asyncio.run(core.fetch_missing_opaque_html(land, limit=5))
    # The video of a platform without oEmbed is still read in its page.
    assert fetched == ["https://www.dailymotion.com/video/x1"] == list(html_map)
