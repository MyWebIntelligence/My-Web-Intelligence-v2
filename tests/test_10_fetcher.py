"""Unit tests for the fetch pipeline (mwi.fetcher).

Sprint-cloudflare Sprint 1 — locks the refactored fetch behavior so
upcoming strategies (curl_cffi, Playwright HTML) can plug in without
regressing the baseline.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp
import pytest

from mwi.fetcher import (
    AiohttpStrategy,
    ArchiveOrgStrategy,
    CurlCffiStrategy,
    FetchResult,
    _ArchiveOrgBreaker,
    default_chain,
    fetch_html,
)


def run(coro):
    """Tiny helper since the project does not use pytest-asyncio."""
    return asyncio.new_event_loop().run_until_complete(coro)


@pytest.fixture(autouse=True)
def no_real_curl_session(monkeypatch):
    """No test here opens a real curl_cffi session.

    A 403 sends the default chain to `CurlCffiStrategy`, which imports
    `curl_cffi` when it runs: with the library installed, a test that leaves
    the strategy real makes a network call. The session is refused, and a
    test that asked for one fails at teardown.
    """
    try:
        from curl_cffi import requests as curl_requests
    except ImportError:
        yield []
        return
    opened = []

    class _Refused:
        def __init__(self, *args, **kwargs):
            opened.append(args)
            raise OSError("no real curl_cffi session in the tests")

    monkeypatch.setattr(curl_requests, 'AsyncSession', _Refused)
    yield opened
    assert not opened, "a test opened a real curl_cffi session"


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------

class _MockResponse:
    def __init__(self, status, content_type='text/html', text=''):
        self.status = status
        self.headers = {'content-type': content_type}
        self.charset = None
        self.content = self
        self._text = text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def iter_chunked(self, _size):
        yield self._text.encode()


def _snapshot(url, html):
    """What `trafilatura.fetch_response` returns for a page."""
    return SimpleNamespace(status=200, url=url, data=html.encode())


class _MockSession:
    """Minimal aiohttp.ClientSession stand-in."""

    def __init__(self, response=None, exc=None):
        self._response = response
        self._exc = exc

    def get(self, url, **kwargs):
        if self._exc is not None:
            raise self._exc
        return self._response


# ---------------------------------------------------------------------------
# FetchResult dataclass
# ---------------------------------------------------------------------------

class TestFetchResult:
    def test_minimal_construction(self):
        r = FetchResult(url='https://x.test', status_code='200',
                        html='<html/>', method_used='aiohttp')
        assert r.error is None
        assert r.html == '<html/>'

    def test_error_field_optional(self):
        r = FetchResult(url='u', status_code='000', html=None,
                        method_used='aiohttp', error='boom')
        assert r.error == 'boom'


# ---------------------------------------------------------------------------
# AiohttpStrategy
# ---------------------------------------------------------------------------

class TestAiohttpStrategy:
    def test_success_returns_html(self):
        session = _MockSession(_MockResponse(200, 'text/html; charset=utf-8',
                                             '<html><body>ok</body></html>'))
        result = run(AiohttpStrategy(session).fetch('https://ok.test'))
        assert result.status_code == '200'
        assert result.html == '<html><body>ok</body></html>'
        assert result.method_used == 'aiohttp'
        assert result.error is None

    def test_non_html_content_type_yields_no_html(self):
        session = _MockSession(_MockResponse(200, 'application/pdf', ''))
        result = run(AiohttpStrategy(session).fetch('https://pdf.test'))
        assert result.status_code == '200'
        assert result.html is None

    def test_403_preserves_status(self):
        session = _MockSession(_MockResponse(403, 'text/html', ''))
        result = run(AiohttpStrategy(session).fetch('https://forbidden.test'))
        assert result.status_code == '403'
        assert result.html is None
        assert result.method_used == 'aiohttp'

    def test_client_error_yields_000(self):
        session = _MockSession(exc=aiohttp.ClientError('connection refused'))
        result = run(AiohttpStrategy(session).fetch('https://dead.test'))
        assert result.status_code == '000'
        assert result.html is None
        assert result.error and 'connection refused' in result.error

    def test_unknown_exception_yields_err(self):
        session = _MockSession(exc=RuntimeError('weird'))
        result = run(AiohttpStrategy(session).fetch('https://broken.test'))
        assert result.status_code == 'ERR'
        assert result.html is None
        assert result.error == 'weird'


# ---------------------------------------------------------------------------
# ArchiveOrgStrategy (no real network)
# ---------------------------------------------------------------------------

class TestArchiveOrgStrategy:
    def setup_method(self):
        _ArchiveOrgBreaker.reset()

    def test_skips_archive_wrapper_input(self):
        url = 'https://web.archive.org/web/2020/https://example.com/'
        result = run(ArchiveOrgStrategy().fetch(url))
        assert result is None

    def test_skips_when_breaker_open(self):
        for _ in range(_ArchiveOrgBreaker.OPEN_THRESHOLD):
            _ArchiveOrgBreaker.record_failure()
        result = run(ArchiveOrgStrategy().fetch('https://x.test'))
        assert result is None

    def test_returns_html_when_snapshot_available(self):
        # Mock both: requests.get for /wayback/available, trafilatura.fetch_response for snapshot
        snapshot_url = 'https://web.archive.org/web/20210101000000/https://x.test/'
        snapshot_html = '<html><body>archived</body></html>'

        class _MockArchiveResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {'archived_snapshots': {'closest': {'url': snapshot_url}}}

        with patch('mwi.fetcher.requests.get', return_value=_MockArchiveResp()):
            with patch('trafilatura.fetch_response', return_value=_snapshot(snapshot_url, snapshot_html)):
                result = run(ArchiveOrgStrategy().fetch('https://x.test'))
        assert result is not None
        assert result.html == snapshot_html
        assert result.method_used == 'archive_org'
        assert _ArchiveOrgBreaker.failures == 0  # success closes

    def test_no_snapshot_does_not_trip_breaker(self):
        """Wayback answering 'no snapshot for this URL' is a neutral
        outcome — the API worked, it just has no data. A Land full of
        dead URLs without archive coverage must NOT open the breaker
        and lock out URLs that DO have snapshots.
        """
        class _MockArchiveResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {'archived_snapshots': {}}

        with patch('mwi.fetcher.requests.get', return_value=_MockArchiveResp()):
            for _ in range(_ArchiveOrgBreaker.OPEN_THRESHOLD + 3):
                result = run(ArchiveOrgStrategy().fetch('https://dead.test'))
                assert result is None
        assert _ArchiveOrgBreaker.failures == 0
        assert not _ArchiveOrgBreaker.is_open()

    def test_network_error_still_trips_breaker(self):
        """Real archive.org outages (network exception, timeout) must
        keep tripping the breaker — that's the original purpose."""
        with patch('mwi.fetcher.requests.get',
                   side_effect=Exception('archive.org timeout')):
            for _ in range(_ArchiveOrgBreaker.OPEN_THRESHOLD):
                result = run(ArchiveOrgStrategy().fetch('https://x.test'))
                assert result is None
        assert _ArchiveOrgBreaker.is_open()


# ---------------------------------------------------------------------------
# fetch_html orchestrator
# ---------------------------------------------------------------------------

class TestFetchHtmlOrchestrator:
    def setup_method(self):
        _ArchiveOrgBreaker.reset()

    def test_aiohttp_success_short_circuits(self):
        session = _MockSession(_MockResponse(200, 'text/html',
                                             '<html>live</html>'))
        result = run(fetch_html('https://live.test', session=session))
        assert result.status_code == '200'
        assert result.html == '<html>live</html>'
        assert result.method_used == 'aiohttp'

    def test_403_then_archive_reports_rescue_status(self):
        """When the live URL is forbidden but archive.org rescues us, the
        recorded status_code reflects the rescue (200), not the original
        403. The signal "primary aiohttp failed" is preserved via
        method_used != 'aiohttp'.
        """
        session = _MockSession(_MockResponse(403, 'text/html', ''))

        snapshot_url = 'https://web.archive.org/web/2020/https://forb.test/'
        snapshot_html = '<html>archived</html>'

        class _MockArchiveResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {'archived_snapshots': {'closest': {'url': snapshot_url}}}

        async def curl_also_refused(self, url):
            # The 403 brings the default chain to curl_cffi: a double, which
            # gets the same answer, stands for the network call.
            return FetchResult(url=url, status_code='403', html=None,
                               method_used='curl_cffi')

        with patch.object(CurlCffiStrategy, 'fetch', curl_also_refused):
            with patch('mwi.fetcher.requests.get', return_value=_MockArchiveResp()):
                with patch('trafilatura.fetch_response', return_value=_snapshot(snapshot_url, snapshot_html)):
                    result = run(fetch_html('https://forb.test', session=session))
        assert result.status_code == '200'           # rescue status reported
        assert result.html == snapshot_html          # archive's HTML
        assert result.method_used == 'archive_org'   # who provided the body

    def test_all_fail_returns_first_result(self):
        """When no strategy yields HTML, the orchestrator returns the
        first attempt's result (its status_code is the most truthful)."""
        session = _MockSession(_MockResponse(404, 'text/html', ''))
        # archive returns no snapshot
        with patch('mwi.fetcher.requests.get') as mocked_get:
            mocked_get.return_value.raise_for_status = lambda: None
            mocked_get.return_value.json = lambda: {'archived_snapshots': {}}
            result = run(fetch_html('https://gone.test', session=session))
        assert result.status_code == '404'
        assert result.html is None
        assert result.method_used == 'aiohttp'


# ---------------------------------------------------------------------------
# default_chain: the archive.org fallback can be turned off (C4d, Y14)
# ---------------------------------------------------------------------------

class TestDefaultChainArchiveOrgSetting:
    """`crawl_fallback_archive_org` keeps archive.org last in the chain by
    default; set to False, the chain never reaches archive.org, so a page
    that is not 200 HTML costs no request outside its own host."""

    @staticmethod
    def _names():
        async def _build():
            async with aiohttp.ClientSession() as s:
                return [strategy.name for strategy in default_chain(s)]
        return run(_build())

    def test_archive_org_last_when_the_setting_is_absent(self, monkeypatch):
        import settings
        monkeypatch.delattr(settings, 'crawl_fallback_archive_org', raising=False)
        assert self._names()[-1] == 'archive_org'

    def test_archive_org_last_when_the_setting_is_true(self):
        with patch('mwi.fetcher.settings.crawl_fallback_archive_org', True, create=True):
            assert self._names()[-1] == 'archive_org'

    def test_no_archive_org_when_the_setting_is_false(self):
        with patch('mwi.fetcher.settings.crawl_fallback_archive_org', False, create=True):
            names = self._names()
        assert 'archive_org' not in names
        assert names[0] == 'aiohttp'

    def test_a_404_asks_nothing_of_archive_org_when_off(self):
        session = _MockSession(_MockResponse(404, 'text/html', ''))
        with patch('mwi.fetcher.settings.crawl_fallback_archive_org', False, create=True):
            with patch('mwi.fetcher.requests.get') as mocked_get:
                result = run(fetch_html('https://gone.test', session=session))
        mocked_get.assert_not_called()
        assert (result.status_code, result.html, result.method_used) == ('404', None, 'aiohttp')
