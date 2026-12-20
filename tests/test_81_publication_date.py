"""The publication date of a page, read by every crawl.

The crawl kept the title, the language and the text of a page and dropped
the date Trafilatura reads with them: only a search result or `land
readable` ever dated a page. The date is the one the page declares; a guess
(1 January of a year met in the page) is worse than none.
"""
import asyncio
import datetime
from unittest.mock import patch

import pytest

TEXT = "<p>" + "Le maire a présenté son programme aux habitants. " * 12 + "</p>"
DECLARED = ('<meta property="article:published_time"'
            ' content="2024-03-05T08:30:00+01:00">')
DAY = datetime.datetime(2024, 3, 5)


@pytest.fixture(autouse=True)
def _no_model(monkeypatch):
    import settings
    monkeypatch.setattr(settings, 'openrouter_enabled', False, raising=False)


def _html(head: str = "", body: str = TEXT) -> str:
    return (f'<html lang="fr"><head><title>Programme</title>{head}</head>'
            f'<body><article><h1>Programme</h1>{body}</article>'
            '<footer>© 2019 Le Journal</footer></body></html>')


def _crawl(env, name, html, *, stored=None, function='crawl_expression_with_media_analysis',
           url=None):
    from mwi.fetcher import FetchResult
    m, core = env["model"], env["core"]
    land = m.Land.create(name=name, description="t", lang="fr")
    domain = m.Domain.create(name=f"{name}.example")
    expr = m.Expression.create(land=land, domain=domain, depth=0, published_at=stored,
                               url=url or f"https://{name}.example/article")

    async def fetch(url, session=None, **kw):
        return FetchResult(url=url, status_code='200', html=html, method_used='aiohttp')

    with patch.object(core, 'fetch_html', side_effect=fetch):
        asyncio.run(getattr(core, function)(expr, [], session=None))
    return m.Expression.get_by_id(expr.id)


@pytest.mark.parametrize('function', ['crawl_expression_with_media_analysis',
                                      'crawl_expression'])
def test_a_crawl_stores_the_date_the_page_declares(fresh_db, function):
    page = _crawl(fresh_db, "declared", _html(DECLARED), function=function)
    assert page.readable
    assert page.published_at == DAY


def test_the_structured_data_of_a_newspaper_is_read(fresh_db):
    data = ('<script type="application/ld+json">{"@type": "NewsArticle",'
            ' "datePublished": "2024-03-05T08:30:00+01:00",'
            ' "dateModified": "2024-04-01T10:00:00+01:00"}</script>')
    assert _crawl(fresh_db, "jsonld", _html(data)).published_at == DAY


def test_a_year_met_in_the_page_is_no_date(fresh_db):
    """Unknown stays empty: no 1 January guessed from a footer."""
    page = _crawl(fresh_db, "unknown", _html())
    assert page.readable
    assert page.published_at is None


def test_the_version_of_the_site_is_no_date(fresh_db):
    """A time met in the code of a page is the one of its build: a video site
    gave the same day to every video."""
    code = "<script>window.__BUILD_VERSION__='v2024-03-05T14:28:41.546Z'</script>"
    read = fresh_db["core"].publication_date
    assert read(_html(code), "https://video.example/1") is None
    assert read(_html(code + DECLARED), "https://video.example/1") == DAY


def test_the_date_is_kept_when_the_text_is_not_readable(fresh_db):
    page = _crawl(fresh_db, "notext", _html(DECLARED, "<p>Abonnés</p>"))
    assert not page.readable
    assert page.published_at == DAY


@pytest.mark.parametrize('stored,kept', [
    (datetime.datetime(2024, 3, 1), datetime.datetime(2024, 3, 1)),
    (datetime.datetime(2024, 3, 9), DAY),
])
def test_the_earlier_date_wins_over_the_one_of_the_search(fresh_db, stored, kept):
    assert _crawl(fresh_db, "earlier", _html(DECLARED), stored=stored).published_at == kept


def test_a_page_without_a_date_keeps_the_one_of_the_search(fresh_db):
    stored = datetime.datetime(2024, 3, 1)
    assert _crawl(fresh_db, "search", _html(), stored=stored).published_at == stored


def test_readable_reads_the_stored_page_the_same_way(fresh_db):
    code = "<script>var built = '2024-03-05T14:28:41Z'</script>"
    from mwi.readable_pipeline import MercuryReadablePipeline
    pipeline = MercuryReadablePipeline()
    for head, date in ((DECLARED, "2024-03-05"), ("", None), (code, None)):
        result = asyncio.run(pipeline._extract_from_stored_html(
            "https://stored.example/article", _html(head)))
        assert result.date_published == date


@pytest.mark.parametrize('html', [None, "", "<html>", "\x00"])
def test_nothing_to_read_is_no_date(fresh_db, html):
    assert fresh_db["core"].publication_date(html, "https://a.example/") is None
