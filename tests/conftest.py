import os
import shutil
import importlib
import sys
import json
import uuid
from datetime import datetime
from unittest.mock import Mock

import aiohttp
import aioresponses.core
import pytest


class _MockedResponse(aiohttp.ClientResponse):
    """The response aioresponses builds, with the writer aiohttp 3.14 requires.

    aioresponses 0.7.9 does not pass ``stream_writer``. Remove this class once
    a release does.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("stream_writer", Mock(output_size=0))
        super().__init__(*args, **kwargs)


aioresponses.core.ClientResponse = _MockedResponse


# =============================================================================
# Helper Functions
# =============================================================================

def check_mercury_installed():
    """Vérifie si mercury-parser CLI est disponible."""
    return shutil.which("mercury-parser") is not None


def load_fixture(filename):
    """Charge un fichier fixture JSON/text depuis tests/fixtures/."""
    fixtures_dir = os.path.join(os.path.dirname(__file__), "fixtures")
    path = os.path.join(fixtures_dir, filename)
    with open(path, "r", encoding="utf-8") as f:
        if filename.endswith(".json"):
            return json.load(f)
        else:
            return f.read()


# =============================================================================
# PostgreSQL
# =============================================================================
#
# MWI_TEST_PG_DSN names a server the tests may write on: every corpus is a
# schema of its own, dropped after the test. With MWI_TEST_ENGINE=postgresql,
# `fresh_db` gives a corpus of that server instead of a SQLite file, and the
# whole suite judges the engine on PostgreSQL (except the marker sqlite_only).

PG_DSN = os.environ.get("MWI_TEST_PG_DSN", "")
ON_POSTGRESQL = os.environ.get("MWI_TEST_ENGINE") == "postgresql"


@pytest.fixture()
def pg_corpus(tmp_path, monkeypatch):
    """The path of a descriptor whose schema does not exist yet."""
    if not PG_DSN:
        if ON_POSTGRESQL:
            pytest.fail("MWI_TEST_ENGINE=postgresql needs MWI_TEST_PG_DSN")
        pytest.skip("MWI_TEST_PG_DSN is not set")
    from psycopg.conninfo import conninfo_to_dict
    from mwi import pgcompat
    server = conninfo_to_dict(PG_DSN)
    schema = "mwi_test_" + uuid.uuid4().hex[:16]
    servers = tmp_path / "postgres_servers.json"
    servers.write_text(json.dumps({"format": 1, "servers": {"test": server}}))
    monkeypatch.setenv(pgcompat.SERVERS_FILE_VARIABLE, str(servers))
    descriptor = tmp_path / "mwi.mwipg"
    descriptor.write_text(json.dumps({
        "format": 1, "engine": "postgresql", "server": "test", "schema": schema}))
    pgcompat.create_schema(server, schema)
    yield str(descriptor)
    pgcompat.close_idle()
    with pgcompat.open_server(server) as raw:
        raw.execute("DROP SCHEMA IF EXISTS %s CASCADE" % schema)


# =============================================================================
# Pytest Markers Configuration
# =============================================================================

def pytest_configure(config):
    """Configure custom pytest markers."""
    config.addinivalue_line(
        "markers", "sqlite_only: about the SQLite file itself (pragmas, files, old migrations)"
    )
    config.addinivalue_line(
        "markers", "serpapi: requires MWI_SERPAPI_API_KEY environment variable"
    )
    config.addinivalue_line(
        "markers", "seorank: requires MWI_SEORANK_API_KEY environment variable"
    )
    config.addinivalue_line(
        "markers", "openrouter: requires MWI_OPENROUTER_API_KEY environment variable"
    )
    config.addinivalue_line(
        "markers", "mercury: requires mercury-parser CLI installed"
    )
    config.addinivalue_line(
        "markers", "playwright: requires playwright browsers installed"
    )
    config.addinivalue_line(
        "markers", "integration: slow integration tests hitting real services"
    )
    config.addinivalue_line(
        "markers", "slow: tests taking more than 5 seconds"
    )
    config.addinivalue_line(
        "markers", "real_names: the test replaces the name lookup itself"
    )


def pytest_runtest_setup(item):
    """Skip tests based on markers if requirements are not met."""
    # Check SerpAPI key
    if "serpapi" in item.keywords:
        if not os.environ.get("MWI_SERPAPI_API_KEY"):
            pytest.skip("MWI_SERPAPI_API_KEY not set")

    # Check SEO Rank key
    if "seorank" in item.keywords:
        if not os.environ.get("MWI_SEORANK_API_KEY"):
            pytest.skip("MWI_SEORANK_API_KEY not set")

    # Check OpenRouter key
    if "openrouter" in item.keywords:
        if not os.environ.get("MWI_OPENROUTER_API_KEY"):
            pytest.skip("MWI_OPENROUTER_API_KEY not set")

    # Check Mercury Parser
    if "mercury" in item.keywords:
        if not check_mercury_installed():
            pytest.skip("mercury-parser not installed")

    # Check Playwright
    if "playwright" in item.keywords:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            pytest.skip("playwright not installed")


# =============================================================================
# Base Fixtures
# =============================================================================

# Markers of the tests that may reach a real service (they run only when the
# key they name is in the environment of the run).
REAL_NETWORK_MARKERS = ('integration', 'seorank', 'openrouter', 'serpapi')


class ExternalNetworkBlocked(RuntimeError):
    """A test sent a `requests` call to a host outside the loopback."""


def _loopback_host(host):
    """Tell whether `host` is localhost, an address of 127.0.0.0/8 or ::1."""
    import ipaddress
    if not host:
        return False
    if host.lower() == 'localhost':
        return True
    try:
        return ipaddress.ip_address(host.strip('[]')).is_loopback
    except ValueError:
        return False


@pytest.fixture(autouse=True)
def no_external_requests(request, monkeypatch):
    """Refuse every `requests` call to a host outside the loopback (C4f, Q18).

    `requests.get`, `requests.post` and every session go through
    `Session.send`: the guard sits there, so a test that replaces
    `requests.get` with a fake still reaches its fake. A refused call raises
    `ExternalNetworkBlocked`, and the test fails at teardown even when the
    code under test swallowed the exception (the OpenRouter gate prints and
    returns None): a test that would have paid a service cannot pass.
    Tests carrying a marker of REAL_NETWORK_MARKERS are exempt. The refused
    calls are kept in `request.node.blocked_requests` ("METHOD host").
    """
    if any(request.node.get_closest_marker(name) for name in REAL_NETWORK_MARKERS):
        yield
        return
    import requests
    from urllib.parse import urlsplit

    blocked: list = []
    request.node.blocked_requests = blocked
    real_send = requests.Session.send
    test_id = request.node.nodeid

    def guarded_send(self, prepared, **kwargs):
        host = urlsplit(prepared.url).hostname
        if not _loopback_host(host):
            blocked.append(f'{prepared.method} {host}')
            raise ExternalNetworkBlocked(
                f'{test_id}: requests call to the external host {host!r} refused')
        return real_send(self, prepared, **kwargs)

    monkeypatch.setattr(requests.Session, 'send', guarded_send)
    yield
    if blocked:
        pytest.fail(f'{test_id} tried to reach external host(s): {", ".join(blocked)}',
                    pytrace=False)


@pytest.fixture(autouse=True)
def no_name_lookup(request, monkeypatch):
    """No test asks a name server which address a host has.

    The names of the tests are fictitious: none is one of the local network.
    `real_names` leaves the lookup to the test.
    """
    if request.node.get_closest_marker('real_names') is None:
        from mwi import local_network
        monkeypatch.setattr(local_network, '_addresses', lambda host: [])


@pytest.fixture(autouse=True)
def fakes_of_requests_get(monkeypatch):
    """A test that replaces `requests.get` with a fake replaces that of the
    pages of the web too (`local_network.get`, the same call)."""
    import requests
    from mwi import local_network
    real_get, get_page = requests.get, local_network.get

    def get(url, **options):
        return (get_page if requests.get is real_get else requests.get)(url, **options)
    monkeypatch.setattr(local_network, 'get', get)


@pytest.fixture(autouse=True)
def network_safe_settings(monkeypatch):
    """Force network-safe flags regardless of the user's local settings.py.

    A local settings.py with crawl_fallback_playwright=True makes the fetch
    cascade launch a real Chromium (BrowserPool singleton) inside tests; a
    later crawl_land() running on another event loop then deadlocked in
    BrowserPool.shutdown() (suite hang observed 2026-06-10, e.g.
    test_10_fetcher + test_14_retry_status in the same process).

    A local settings.py with openrouter_enabled=True (and a real key) makes
    crawl tests call the live OpenRouter gate: each run spends API credits
    and the LLM verdict flips relevance to 0 nondeterministically (flaky
    test_28 observed 2026-06-11). Tests for the gate itself mock the HTTP
    layer and monkeypatch the flag ON explicitly.

    Several `settings` module objects can coexist in a session (test_env
    pops and re-imports `settings`, but mwi.fetcher/mwi.browser_pool keep
    their original reference), so every live object is patched. Tests that
    need these features ON monkeypatch them explicitly.
    """
    seen = {}
    for name in ('mwi.fetcher', 'mwi.browser_pool', 'mwi.core',
                 'mwi.llm_openrouter', 'settings'):
        mod = sys.modules.get(name)
        target = getattr(mod, 'settings', mod) if name != 'settings' else mod
        if target is not None:
            seen[id(target)] = target
    for obj in seen.values():
        monkeypatch.setattr(obj, 'crawl_fallback_playwright', False, raising=False)
        monkeypatch.setattr(obj, 'openrouter_enabled', False, raising=False)


@pytest.fixture()
def test_env(tmp_path, monkeypatch):
    """Isolate data location and return imported modules (cli, controller, core, model).
    Sets MWI_DATA_LOCATION to a temporary directory before importing project modules.
    """
    # Point app to an isolated temp data directory
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    # NOTE: nothing reads MWI_DATA_LOCATION — the code reads MYWI_DATA_DIR.
    # The real isolation comes from patching settings.data_location a few
    # lines below; this variable was decorative and is now at least named
    # after the one the code actually looks up.
    monkeypatch.setenv("MYWI_DATA_DIR", str(data_dir))

    # NOTE (2026-06-11): this fixture used to pop settings/mwi.* from
    # sys.modules before re-importing. The pop never actually re-imported
    # anything (`from mwi import core` returns the stale attribute of the
    # `mwi` package), but it left sys.modules['mwi.core'] empty — so any
    # later full-path import (e.g. readable_pipeline's local
    # `from .core import add_expression`) created a SECOND mwi.core module,
    # and mocks patched on one object were invisible to the other
    # (test-ordering failures in TestLandCrawlMocked). Modules are now kept
    # stable and isolation is applied on the live settings objects directly.
    from mwi import cli as _cli
    from mwi import controller as _controller
    from mwi import model as _model
    from mwi import core as _core
    import settings as _settings

    # Force isolation + network-safe flags on every live settings object
    # (mwi modules may hold a reference distinct from sys.modules['settings']).
    seen = {}
    for obj in (_settings, getattr(_controller, 'settings', None),
                getattr(_core, 'settings', None)):
        if obj is not None:
            seen[id(obj)] = obj
    for obj in seen.values():
        obj.data_location = str(data_dir)
        obj.crawl_fallback_playwright = False

    # Return modules and the data dir for convenience
    return {
        "cli": _cli,
        "controller": _controller,
        "model": _model,
        "core": _core,
        "data_dir": data_dir,
    }


@pytest.fixture()
def fresh_db(test_env, monkeypatch, request):
    """Create/drop tables for a clean DB using DbController.setup with auto-confirm.
    Returns the same dict as test_env.
    """
    core = test_env["core"]
    controller = test_env["controller"]
    data_dir = test_env["data_dir"]
    # Ensure DB file exists and (re)init peewee DB to this path
    db_path = os.path.join(str(data_dir), "mwi.db")
    if not os.path.exists(db_path):
        open(db_path, "a").close()
    model = test_env["model"]
    # Rebind DB in case it captured an older path
    if ON_POSTGRESQL:
        db_path = request.getfixturevalue("pg_corpus")
    model.use_database(db_path)
    try:
        model.DB.connect(reuse_if_open=True)
    except Exception:
        # Connection may be opened lazily later
        pass
    # Auto-confirm destructive actions (patch both module refs)
    monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)
    monkeypatch.setattr(controller.core, "confirm", lambda msg: True, raising=True)
    # Setup database (drop + create tables)
    ret = controller.DbController.setup(core.Namespace())
    assert ret == 1
    yield test_env
    if ON_POSTGRESQL:
        model.use_database(os.path.join(str(data_dir), "mwi.db"))


# =============================================================================
# Advanced Fixtures
# =============================================================================

@pytest.fixture()
def sample_html_content():
    """Retourne le contenu HTML de test pour les tests de crawl."""
    return load_fixture("sample_html_page.html")


@pytest.fixture()
def populated_land(fresh_db):
    """Crée un land avec données complètes pour tests d'export.

    Crée:
    - 1 land avec terms
    - 2 domains
    - 20 expressions avec relevance variée
    - 10 expression links
    - 5 media
    """
    controller = fresh_db["controller"]
    model = fresh_db["model"]
    core = fresh_db["core"]

    # Créer land
    name = "test_export_land"
    controller.LandController.create(
        core.Namespace(name=name, desc="Test export land", lang=["fr"])
    )
    land = model.Land.get(model.Land.name == name)

    # Ajouter terms
    controller.LandController.addterm(
        core.Namespace(land=name, terms="test, keyword, research")
    )

    # Créer domains
    domain1 = model.Domain.create(name="example.com")
    domain2 = model.Domain.create(name="test.org")

    # Créer expressions avec relevance variée
    expressions = []
    for i in range(20):
        expr = model.Expression.create(
            land=land,
            domain=domain1 if i % 2 == 0 else domain2,
            url=f"https://example.com/page{i}",
            title=f"Page {i} test keyword",
            description=f"Description with research keyword {i}",
            readable=f"Content test keyword research " * 50,
            relevance=i,
            depth=i % 3,
            http_status="200",
            fetched_at=datetime.now(),
            readable_at=datetime.now()
        )
        expressions.append(expr)

    # Créer ExpressionLinks
    for i in range(10):
        model.ExpressionLink.create(
            source=expressions[i],
            target=expressions[(i + 1) % 20]
        )

    # Créer Media
    for i in range(5):
        model.Media.create(
            expression=expressions[i],
            url=f"https://example.com/image{i}.jpg",
            type="img",  # valeur de domaine réelle : img/video/audio, jamais image
            width=800,
            height=600,
            analyzed_at=datetime.now()
        )

    return {
        "land": land,
        "expressions": expressions,
        "domains": [domain1, domain2],
        "name": name,
        "controller": controller,
        "model": model,
        "core": core,
        "data_dir": fresh_db["data_dir"]
    }


def pytest_collection_modifyitems(items):
    """On PostgreSQL, leave out what only concerns a SQLite file."""
    if ON_POSTGRESQL:
        skip = pytest.mark.skip(reason="about the SQLite file itself")
        for item in items:
            if item.get_closest_marker("sqlite_only"):
                item.add_marker(skip)
