"""The media of a page are those its text quotes.

A second harvest opened each relevant page in a headless browser and stored
every image it showed: menus, logos, advertisements, thumbnails of other
articles. It is gone; nothing outside the extracted text is a media.
"""
import asyncio
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest

HOST = "https://media-text.example"
WORDS = "Le maire a présenté son programme aux habitants de la ville. " * 6
PAGE = f"""<html lang="fr"><head><title>Programme</title></head><body>
<nav><a href="/"><img src="/icons/menu.svg" alt="menu"></a></nav>
<article><h1>Programme</h1><p>{WORDS}</p>
<figure><img src="/photos/maire.jpg" alt="le maire"></figure><p>{WORDS}</p>
<p><img src="/photos/place.gif" data-src="/photos/salle.jpg" alt="la salle"></p>
<p>{WORDS}</p></article>
<footer><img src="/icons/partner.png" alt="partenaire"></footer></body></html>"""


class _Element:
    async def get_attribute(self, name):
        return "/ads/banner.png"


class _Page:
    async def goto(self, url, **kw):
        return None

    async def wait_for_load_state(self, *a, **kw):
        return None

    async def wait_for_timeout(self, *a):
        return None

    async def query_selector_all(self, selector):
        return [_Element()]


class _Pool:
    """A browser that shows one more image than the text of the page."""
    pages = 0

    @asynccontextmanager
    async def page(self):
        self.pages += 1
        yield _Page()

    async def shutdown(self):
        return None


@pytest.mark.parametrize('function', ['crawl_expression_with_media_analysis',
                                      'crawl_expression'])
def test_a_crawl_stores_the_media_of_the_text_alone(fresh_db, monkeypatch,
                                                    function):
    from mwi.browser_pool import BrowserPool
    from mwi.fetcher import FetchResult
    m, core = fresh_db["model"], fresh_db["core"]
    pool = _Pool()
    monkeypatch.setattr(BrowserPool, "_instance", pool)
    monkeypatch.setattr(core.settings, "openrouter_enabled", False, raising=False)
    # A settings.py written before still carries the former switch.
    monkeypatch.setattr(core.settings, "dynamic_media_extraction", True,
                        raising=False)
    monkeypatch.setattr(core, "expression_relevance", lambda dictionary, page: 1)
    land = m.Land.create(name="media_text", description="t", lang="fr")
    page = m.Expression.create(
        land=land, domain=m.Domain.create(name="media-text.example"), depth=0,
        url=HOST + "/article")

    async def fetch(url, session=None, **kw):
        return FetchResult(url=url, status_code='200', html=PAGE,
                           method_used='aiohttp')

    with patch.object(core, 'fetch_html', side_effect=fetch):
        assert asyncio.run(getattr(core, function)(page, [], session=None)) == 1

    stored = sorted(str(media.url) for media in m.Media.select())
    assert stored == [HOST + "/photos/maire.jpg", HOST + "/photos/salle.jpg"]
    text = m.Expression.get_by_id(page.id).readable
    assert all(url.removeprefix(HOST) in text for url in stored)
    assert pool.pages == 0


PHOTO = "https://cdn.example/Photos/aBcD-Maire.jpg"


def _read(env, monkeypatch, name, *stored):
    """Crawl a page whose text quotes PHOTO, with the media rows it held."""
    from mwi.fetcher import FetchResult
    m, core = env["model"], env["core"]
    monkeypatch.setattr(core.settings, "openrouter_enabled", False, raising=False)
    page = m.Expression.create(
        land=m.Land.create(name=name, description="t", lang="fr"), depth=0,
        domain=m.Domain.create(name=f"{name}.example"),
        url=f"https://{name}.example/article")
    rows = [m.Media.create(expression=page, url=url, type='img', width=640)
            for url in stored]
    html = PAGE.replace("/photos/maire.jpg", PHOTO)

    async def fetch(url, session=None, **kw):
        return FetchResult(url=url, status_code='200', html=html,
                           method_used='aiohttp')

    with patch.object(core, 'fetch_html', side_effect=fetch):
        assert asyncio.run(core.crawl_expression_with_media_analysis(
            page, [], session=None)) == 1
    return rows, [media for media in m.Media.select()
                  .where(m.Media.expression == page.id)
                  if str(media.url).lower() == PHOTO.lower()]


def test_the_address_of_a_media_keeps_its_case(fresh_db, monkeypatch):
    """Many sites answer 404 to the address of an image put in lowercase."""
    _, found = _read(fresh_db, monkeypatch, "media-case")
    assert [media.url for media in found] == [PHOTO]


def test_a_media_stored_in_lowercase_gets_its_address_back(fresh_db, monkeypatch):
    """The row stays, with its number and its measures: only its address changes."""
    (row,), found = _read(fresh_db, monkeypatch, "media-lower", PHOTO.lower())
    assert [(media.id, media.url, media.width) for media in found] == [
        (row.id, PHOTO, 640)]
