"""Scoped saves: a command writes the columns it changes, not the whole row.

Peewee's `save()` without `only=` issues an UPDATE of every column from the
values the object held when it was loaded. Eleven such saves wrote an
expression loaded before a slow step (a relevance recomputation, a fetch, an
extraction): whatever another writer stored in the row during that step, in
any column, was written back to its former value without an error.

Each test here loads the row the way the command does, changes one column
through a second, plain `sqlite3` connection while the command is between its
load and its save, and reads the row afterwards: the foreign edit must still
be there, next to what the command computed.

A land of a single expression on purpose: with several rows, a commit from
another connection while the engine iterates its SELECT fails the next write
at once with "database is locked", which is another defect than this one.
"""
import asyncio
import datetime
import sqlite3

import pytest

from mwi import normalize_pipeline

# Listed platform for `update_heuristic`, as in tests/test_33.
PLATFORMS = {
    "youtube.com": {"url": r"(youtube\.com/@[A-Za-z0-9_.-]+)",
                    "html": "ldjson_author"},
}


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _one_expression(env, url="https://example.com/a", domain="example.com",
                    **fields):
    """Land `scoped` holding a single expression. Returns (land, expression)."""
    m = env["model"]
    land = m.Land.create(name="scoped", description="t", lang="fr")
    host = m.Domain.create(name=domain)
    expression = m.Expression.create(land=land, domain=host, url=url,
                                     **dict({'depth': 0}, **fields))
    return land, expression


def _edit_elsewhere(env, expression_id, **columns):
    """Write columns of one expression through a second connection, as
    another process does while a command holds the row in memory."""
    other = sqlite3.connect(env["model"].DB.database)
    try:
        assignments = ", ".join("%s = ?" % name for name in columns)
        other.execute("UPDATE expression SET %s WHERE id = ?" % assignments,
                      list(columns.values()) + [expression_id])
        other.commit()
    finally:
        other.close()


def _stored(env, expression):
    """The row as the file holds it now."""
    return env["model"].Expression.get_by_id(expression.id)


def test_land_relevance_keeps_a_concurrent_readable_edit(fresh_db,
                                                         monkeypatch):
    core = fresh_db["core"]
    land, expression = _one_expression(fresh_db, readable="old text",
                                       relevance=1)

    def relevance_after_an_edit(dictionary, loaded):
        _edit_elsewhere(fresh_db, loaded.id, readable="edited text")
        return 3

    monkeypatch.setattr(core, "expression_relevance", relevance_after_an_edit)

    core.land_relevance(land)

    stored = _stored(fresh_db, expression)
    assert stored.readable == "edited text"
    assert stored.relevance == 3


def test_consolidate_keeps_a_concurrent_readable_edit(fresh_db, monkeypatch):
    core = fresh_db["core"]
    land, expression = _one_expression(
        fresh_db, readable="old text", relevance=1,
        readable_at=datetime.datetime.now())

    def relevance_after_an_edit(dictionary, loaded):
        _edit_elsewhere(fresh_db, loaded.id, readable="edited text")
        return 3

    monkeypatch.setattr(core, "expression_relevance", relevance_after_an_edit)

    processed, errors = _run(core.consolidate_land(land))

    assert (processed, errors) == (1, 0)
    stored = _stored(fresh_db, expression)
    assert stored.readable == "edited text"
    assert stored.relevance == 3


def test_consolidate_without_llm_keeps_a_concurrent_verdict(fresh_db,
                                                            monkeypatch):
    """Without `--llm` consolidate computes no verdict: the one that
    `land llm validate` stores meanwhile is not its to write back."""
    core = fresh_db["core"]
    land, expression = _one_expression(
        fresh_db, readable="old text", relevance=1,
        readable_at=datetime.datetime.now())

    def relevance_after_a_verdict(dictionary, loaded):
        _edit_elsewhere(fresh_db, loaded.id, validllm="oui",
                        validmodel="org/model")
        return 3

    monkeypatch.setattr(core, "expression_relevance",
                        relevance_after_a_verdict)

    processed, errors = _run(core.consolidate_land(land))

    assert (processed, errors) == (1, 0)
    stored = _stored(fresh_db, expression)
    assert (stored.validllm, stored.validmodel) == ("oui", "org/model")
    assert stored.relevance == 3


@pytest.mark.parametrize("loaded, meanwhile, relevance", [
    (None, "non", 0),
    ("non", "oui", 3),
], ids=["rejected_meanwhile", "accepted_meanwhile"])
def test_consolidate_score_follows_a_concurrent_verdict(fresh_db, monkeypatch,
                                                        loaded, meanwhile,
                                                        relevance):
    """The verdict stored meanwhile is kept by the scoped save, and the score
    written follows it: `validllm='non'` gives 0, whatever verdict the row
    carried when consolidate loaded it."""
    core = fresh_db["core"]
    land, expression = _one_expression(
        fresh_db, readable="old text", relevance=1, validllm=loaded,
        readable_at=datetime.datetime.now())

    def relevance_after_a_verdict(dictionary, loaded_row):
        _edit_elsewhere(fresh_db, loaded_row.id, validllm=meanwhile,
                        validmodel="org/model")
        return 3

    monkeypatch.setattr(core, "expression_relevance",
                        relevance_after_a_verdict)

    processed, errors = _run(core.consolidate_land(land))

    assert (processed, errors) == (1, 0)
    stored = _stored(fresh_db, expression)
    assert stored.validllm == meanwhile
    assert stored.relevance == relevance


def test_consolidate_reads_the_verdict_inside_its_write(fresh_db, monkeypatch):
    """A verdict stored when the write of the expression opens still decides
    the score: the verdict is read inside that transaction, not before."""
    core, m = fresh_db["core"], fresh_db["model"]
    land, expression = _one_expression(
        fresh_db, readable="old text", relevance=1,
        readable_at=datetime.datetime.now())
    monkeypatch.setattr(core, "expression_relevance", lambda d, e: 3)
    real_atomic = m.DB.atomic
    calls = []

    def atomic_after_a_verdict(*args, **kwargs):
        if not calls:
            _edit_elsewhere(fresh_db, expression.id, validllm="non",
                            validmodel="org/model")
        calls.append(1)
        return real_atomic(*args, **kwargs)

    monkeypatch.setattr(m.DB, "atomic", atomic_after_a_verdict)

    processed, errors = _run(core.consolidate_land(land))

    assert (processed, errors) == (1, 0)
    stored = _stored(fresh_db, expression)
    assert stored.validllm == "non"
    assert stored.relevance == 0


def test_consolidate_with_llm_still_writes_its_verdict(fresh_db, monkeypatch):
    """Guard, green before and after: the verdict of `--llm` is among the
    columns consolidate writes."""
    core = fresh_db["core"]
    from mwi import llm_openrouter
    land, expression = _one_expression(
        fresh_db, readable="old text", relevance=1,
        readable_at=datetime.datetime.now())
    monkeypatch.setattr(core.settings, "openrouter_model", "org/model",
                        raising=False)
    monkeypatch.setattr(core.settings, "openrouter_readable_min_chars", 0,
                        raising=False)
    monkeypatch.setattr(llm_openrouter, "is_relevant_via_openrouter",
                        lambda land, expr, issue_mode=None: False)

    processed, errors = _run(core.consolidate_land(land, llm_revalidate=True))

    assert (processed, errors) == (1, 0)
    stored = _stored(fresh_db, expression)
    assert (stored.validllm, stored.validmodel) == ("non", "org/model")
    assert stored.relevance == 0


def test_heuristic_update_writes_the_domain_only(fresh_db, monkeypatch):
    core = fresh_db["core"]
    monkeypatch.setattr(core.settings, "platform_heuristics", PLATFORMS,
                        raising=False)
    land, expression = _one_expression(
        fresh_db, url="https://www.youtube.com/@franceinfo/videos",
        domain="www.youtube.com", readable="old text")
    real_domain_from_url = core.domain_from_url

    def domain_after_an_edit(url):
        _edit_elsewhere(fresh_db, expression.id, readable="edited text")
        return real_domain_from_url(url)

    monkeypatch.setattr(core, "domain_from_url", domain_after_an_edit)

    updated = core.update_heuristic(land)

    assert updated == 1
    stored = _stored(fresh_db, expression)
    assert stored.readable == "edited text"
    assert stored.domain.name == "youtube.com/@franceinfo"


@pytest.mark.parametrize('reset_status,status_after', [
    pytest.param(False, '404', id="rename"),
    pytest.param(True, None, id="rename_reset_status"),
])
def test_normalize_rename_keeps_a_concurrent_edit(fresh_db, reset_status,
                                                  status_after):
    """`http_status` and `fetched_at` are written under `reset_status` only:
    without it, a status stored meanwhile by a crawl survives the rename."""
    m = fresh_db["model"]
    _, expression = _one_expression(
        fresh_db, url="http://www.a.eu/p", domain="www.a.eu",
        readable="old text", http_status='200',
        fetched_at=datetime.datetime.now())
    loaded = m.Expression.get_by_id(expression.id)
    _edit_elsewhere(fresh_db, expression.id, readable="edited text",
                    http_status='404')

    normalize_pipeline._rename_one(loaded, "https://a.eu/p", reset_status)

    stored = _stored(fresh_db, expression)
    assert stored.readable == "edited text"
    assert stored.http_status == status_after
    assert (stored.fetched_at is None) == reset_status
    assert stored.url == "https://a.eu/p"
    assert stored.original_url == "http://www.a.eu/p"
    assert stored.domain.name == "a.eu"


def _pair(env, canonical_fields, duplicate_fields):
    """A canonical row and its duplicate, both reloaded from the file."""
    m = env["model"]
    land, canonical = _one_expression(env, url="https://a.eu/p",
                                      domain="a.eu", **canonical_fields)
    duplicate = m.Expression.create(
        land=land, domain=canonical.domain, url="http://www.a.eu/p",
        **dict({'depth': 0}, **duplicate_fields))
    return (m.Expression.get_by_id(canonical.id),
            m.Expression.get_by_id(duplicate.id))


def test_normalize_backfill_writes_the_filled_fields_only(fresh_db):
    canonical, duplicate = _pair(fresh_db, {'readable': "old text"},
                                 {'readable': "other text", 'title': "T"})
    _edit_elsewhere(fresh_db, canonical.id, readable="edited text")

    filled = normalize_pipeline._backfill_if_empty(canonical, duplicate)

    assert filled == 1
    stored = _stored(fresh_db, canonical)
    assert stored.readable == "edited text"
    assert stored.title == "T"


@pytest.mark.parametrize('link', [
    pytest.param("https://example.com/a", id="same_url"),
    pytest.param("https://example.com/a?utm_source=news", id="other_form_of_the_url"),
])
def test_urlist_writes_the_title_and_the_date_only(fresh_db, monkeypatch, link):
    """`land urlist` fills the title and the date of a page the land holds:
    found under its own URL, or under another form of it, which
    `add_expression` normalises and returns loaded. The other columns, edited
    meanwhile by another connection, are not written back."""
    controller, core, m = (fresh_db["controller"], fresh_db["core"],
                           fresh_db["model"])
    url = "https://example.com/a"
    _one_expression(fresh_db, url=url)
    monkeypatch.setattr(controller.settings, "SERPAPI_API_KEY", "k",
                        raising=False)
    monkeypatch.setattr(core, "fetch_serpapi_url_list", lambda **kwargs: [
        {"position": 1, "title": "T", "link": link, "date": "2024-04-02"}])
    real_prefer = core.prefer_earlier_datetime

    def prefer_after_an_edit(current, candidate):
        row = m.Expression.get(m.Expression.url == url)
        _edit_elsewhere(fresh_db, row.id, readable="edited text")
        return real_prefer(current, candidate)

    monkeypatch.setattr(core, "prefer_earlier_datetime", prefer_after_an_edit)

    ret = controller.LandController.urlist(
        core.Namespace(name="scoped", query="q"))

    assert ret == 1
    stored = m.Expression.get(m.Expression.url == url)
    assert stored.readable == "edited text"
    assert stored.title == "T"
    assert stored.published_at == datetime.datetime(2024, 4, 2)


def test_normalize_backfill_still_persists_every_field(fresh_db):
    """Guard, green before and after: a column left out of the scoped save
    would be filled in memory and never stored, without an error."""
    moment = datetime.datetime(2026, 1, 2, 3, 4, 5)
    carried = dict(
        html="<html>H</html>", readable="Readable", title="Title",
        description="Description", keywords="k1, k2", lang="fr",
        published_at=moment, fetched_at=moment, http_status='200',
        fetch_method="aiohttp", readable_at=moment, approved_at=moment,
        seorank='{"rank": 1}', validllm="oui", validmodel="org/model")
    assert set(normalize_pipeline._BACKFILL_FIELDS) <= set(carried)
    canonical, duplicate = _pair(fresh_db, {'depth': 3},
                                 dict(carried, depth=1))

    filled = normalize_pipeline._backfill_if_empty(canonical, duplicate)

    # Thirteen fields, the verdict pair counted once, and the depth.
    assert filled == len(normalize_pipeline._BACKFILL_FIELDS) + 2
    stored = _stored(fresh_db, canonical)
    assert {name: getattr(stored, name) for name in carried} == carried
    assert stored.depth == 1


PAGE_HTML = """<!DOCTYPE html><html lang="fr"><head>
<title>Une page de prose</title>
<meta name="description" content="Une description de la page.">
<meta name="keywords" content="prose, page">
</head><body><article>
<p>Premier paragraphe de prose, assez long pour que l extraction le retienne
comme du contenu principal et non comme du gabarit de navigation.</p>
<p>Second paragraphe, encore de la prose pour depasser confortablement le
seuil des cent caracteres exige avant d accepter une extraction locale.</p>
</article></body></html>"""

# Too short for either extractor: the crawl ends on its failure branch.
EMPTY_PAGE_HTML = ("<!DOCTYPE html><html><head><title>Vide</title></head>"
                   "<body><p>Rien.</p></body></html>")

CRAWL_WORKERS = ['crawl_expression_with_media_analysis', 'crawl_expression']


def _fetch_after(env, monkeypatch, html, edit):
    """Replace the fetch of the crawl: the page comes back once `edit()` has
    run, as when another process writes while the crawl is on the network."""
    from mwi.fetcher import FetchResult
    core = env["core"]

    async def fetch(url, session=None, **kwargs):
        edit()
        return FetchResult(url=url, status_code='200', html=html,
                           method_used='aiohttp')

    monkeypatch.setattr(core, "fetch_html", fetch)
    # No LLM gate and no headless browser, whatever settings.py says.
    monkeypatch.setattr(core.settings, "openrouter_enabled", False,
                        raising=False)
    monkeypatch.setattr(core.settings, "dynamic_media_extraction", False,
                        raising=False)


@pytest.mark.parametrize('worker', CRAWL_WORKERS)
def test_crawl_keeps_a_concurrent_seorank_edit(fresh_db, monkeypatch, worker):
    m, core = fresh_db["model"], fresh_db["core"]
    land, expression = _one_expression(fresh_db, seorank='{"rank": 1}')
    loaded = m.Expression.get_by_id(expression.id)
    _fetch_after(fresh_db, monkeypatch, PAGE_HTML,
                 lambda: _edit_elsewhere(fresh_db, loaded.id,
                                         seorank='{"rank": 2}'))

    ret = _run(getattr(core, worker)(
        loaded, core.get_land_dictionary(land), None))

    assert ret == 1
    stored = _stored(fresh_db, expression)
    assert stored.seorank == '{"rank": 2}'
    assert "Premier paragraphe" in stored.readable
    assert stored.http_status == '200'


@pytest.mark.parametrize('worker', CRAWL_WORKERS)
def test_failed_extraction_keeps_the_stored_readable(fresh_db, monkeypatch,
                                                     worker):
    """A page without usable text: the crawl records the fetch (date, status,
    method, raw HTML under `store_html`) and leaves the text to whoever
    wrote it last."""
    m, core = fresh_db["model"], fresh_db["core"]
    land, expression = _one_expression(fresh_db, readable="old text")
    loaded = m.Expression.get_by_id(expression.id)
    _fetch_after(fresh_db, monkeypatch, EMPTY_PAGE_HTML,
                 lambda: _edit_elsewhere(fresh_db, loaded.id,
                                         readable="edited text"))

    ret = _run(getattr(core, worker)(
        loaded, core.get_land_dictionary(land), None, store_html=True))

    assert ret == 0
    stored = _stored(fresh_db, expression)
    assert stored.readable == "edited text"
    assert stored.html == EMPTY_PAGE_HTML
    assert (stored.http_status, stored.fetch_method) == ('200', 'aiohttp')
    assert stored.fetched_at is not None


@pytest.mark.parametrize('worker', CRAWL_WORKERS)
def test_crawl_still_persists_every_column_it_computes(fresh_db, monkeypatch,
                                                       worker):
    """Guard, green before and after: a column left out of the scoped save
    would be computed and never stored, without an error."""
    m, core = fresh_db["model"], fresh_db["core"]
    land, expression = _one_expression(fresh_db)
    loaded = m.Expression.get_by_id(expression.id)
    _fetch_after(fresh_db, monkeypatch, PAGE_HTML, lambda: None)
    monkeypatch.setattr(core, "expression_relevance",
                        lambda dictionary, expression: 2)

    ret = _run(getattr(core, worker)(
        loaded, core.get_land_dictionary(land), None, store_html=True))

    assert ret == 1
    stored = _stored(fresh_db, expression)
    assert stored.html == PAGE_HTML
    assert "Premier paragraphe" in stored.readable
    assert stored.title == "Une page de prose"
    assert stored.description == "Une description de la page."
    assert stored.keywords == "prose, page"
    assert stored.lang == "fr"
    assert stored.relevance == 2
    assert (stored.http_status, stored.fetch_method) == ('200', 'aiohttp')
    for stamp in ('fetched_at', 'readable_at', 'approved_at'):
        assert getattr(stored, stamp) is not None, stamp


def _update(expression, **field_updates):
    from mwi.readable_pipeline import ExpressionUpdate
    return ExpressionUpdate(
        expression_id=expression.id, field_updates=field_updates,
        media_additions=[], link_additions=[], update_reason="test")


def test_readable_keeps_a_concurrent_seorank_edit(fresh_db):
    from mwi.readable_pipeline import MercuryReadablePipeline
    m, core = fresh_db["model"], fresh_db["core"]
    land, expression = _one_expression(fresh_db, readable="old text",
                                       seorank='{"rank": 1}')
    loaded = m.Expression.get_by_id(expression.id)
    update = _update(loaded, readable=("old text", "new readable text"))
    _edit_elsewhere(fresh_db, loaded.id, seorank='{"rank": 2}')

    _run(MercuryReadablePipeline()._apply_updates(
        loaded, update, core.get_land_dictionary(land)))

    stored = _stored(fresh_db, expression)
    assert stored.seorank == '{"rank": 2}'
    assert stored.readable == "new readable text"
    assert stored.readable_at is not None


def test_readable_without_a_new_text_leaves_the_relevance_alone(fresh_db):
    """The relevance is recomputed when the text changed, and written then
    only: a title alone does not bring the loaded relevance back."""
    from mwi.readable_pipeline import MercuryReadablePipeline
    m, core = fresh_db["model"], fresh_db["core"]
    land, expression = _one_expression(fresh_db, readable="old text",
                                       relevance=1)
    loaded = m.Expression.get_by_id(expression.id)
    update = _update(loaded, title=(None, "A title"))
    _edit_elsewhere(fresh_db, loaded.id, relevance=5)

    _run(MercuryReadablePipeline()._apply_updates(
        loaded, update, core.get_land_dictionary(land)))

    stored = _stored(fresh_db, expression)
    assert stored.relevance == 5
    assert stored.title == "A title"
    assert stored.readable_at is not None


def test_a_failed_readable_attempt_writes_its_timestamp_only(fresh_db,
                                                             monkeypatch):
    from mwi.readable_pipeline import MercuryReadablePipeline, MercuryResult
    m, core = fresh_db["model"], fresh_db["core"]
    land, expression = _one_expression(fresh_db, readable="old text")
    loaded = m.Expression.get_by_id(expression.id)
    pipeline = MercuryReadablePipeline()

    async def extraction_fails_after_an_edit(url):
        _edit_elsewhere(fresh_db, loaded.id, readable="edited text")
        return MercuryResult(error="mercury unavailable")

    monkeypatch.setattr(pipeline, "_extract_with_mercury",
                        extraction_fails_after_an_edit)

    result = _run(pipeline._process_single_expression(
        loaded, core.get_land_dictionary(land)))

    assert result is None
    stored = _stored(fresh_db, expression)
    assert stored.readable == "edited text"
    assert stored.readable_at is not None
