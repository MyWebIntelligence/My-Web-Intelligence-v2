"""The size of a page is bounded on the ways of reading that go through
trafilatura (`domain crawl`, the copy of archive.org) and `requests`."""

import asyncio
import gzip
import tracemalloc
import zlib

import pytest
import requests
import trafilatura
from aiohttp import web
from aiohttp.test_utils import TestServer
from trafilatura.utils import decode_file

from mwi import fetcher, local_network
from mwi.fetcher import ArchiveOrgStrategy, _ArchiveOrgBreaker

HTML = "<html><head><title>été</title></head><body>page</body></html>"
PACKED = gzip.compress(HTML.encode())
DEFLATED = zlib.compress(HTML.encode())


def bomb(wbits=31, size=200_000_000):
    """`size` bytes compressed as gzip (31) or zlib (15)."""
    packer, piece = zlib.compressobj(9, zlib.DEFLATED, wbits), b"x" * 1_000_000
    packed = [packer.compress(piece) for _ in range(size // len(piece))]
    return b"".join([*packed, packer.flush()])


def served(ask, body, moved=b"", **answer):
    """What `ask(address)` makes of a real server that answers `body`, and at
    `/moved` a redirection to it whose own body is `moved`."""
    async def handler(request):
        if request.path == "/moved":
            return web.Response(status=301, body=moved, headers={
                "Location": "/", "Content-Encoding": "gzip"})
        return web.Response(body=body, **answer)

    async def run():
        app = web.Application()
        app.router.add_get("/{path:.*}", handler)
        async with TestServer(app) as server:
            return await asyncio.to_thread(ask, str(server.make_url("/")))
    return asyncio.run(run())


@pytest.fixture(autouse=True)
def loopback_allowed(monkeypatch):
    monkeypatch.setattr(local_network.settings, "crawl_allow_local_addresses", True,
                        raising=False)


class TestASecondDecompression:
    """Trafilatura opens a body that begins as a compressed file, whatever the
    server says of it: this second opening is bounded too."""

    @pytest.mark.parametrize("wbits", [31, 15], ids=["gzip", "zlib"])
    def test_a_file_that_grows_is_left(self, wbits, capsys):
        packed = bomb(wbits)
        assert len(packed) < 1_000_000
        tracemalloc.start()
        try:
            assert served(fetcher.download_page, packed) is None
            assert tracemalloc.get_traced_memory()[1] < 100_000_000
        finally:
            tracemalloc.stop()
        assert "Page left unread" in capsys.readouterr().out

    @pytest.mark.parametrize("body, page", [(bomb(), None), (PACKED, HTML)],
                             ids=["that grows", "ordinary"])
    def test_the_copy_of_archive_org(self, body, page, monkeypatch):
        class Found:
            def __init__(self, address):
                self.address = address

            def raise_for_status(self):
                return None

            def json(self):
                return {"archived_snapshots": {"closest": {"url": self.address}}}

        def ask(address):
            monkeypatch.setattr(fetcher.requests, "get", lambda *_a, **_k: Found(address))
            return asyncio.run(ArchiveOrgStrategy().fetch("https://x.org/"))

        monkeypatch.setattr(_ArchiveOrgBreaker, "failures", 0)
        result = served(ask, body)
        assert (result and result.html) == page

    @pytest.mark.parametrize("body", [
        HTML.encode(), HTML.encode("latin-1"), ("лето " * 40).encode("cp1251"),
        PACKED, gzip.compress(HTML.encode("latin-1")), PACKED + PACKED, PACKED + b"\0\0",
        PACKED + b"trailing", PACKED[:-9], gzip.compress(PACKED), b"\x1f\x8b\x08 no such file",
        DEFLATED, DEFLATED + b"trailing", DEFLATED[:-2],
    ], ids=[
        "utf-8", "latin-1", "cp1251",
        "gzip", "gzip of latin-1", "two gzip members", "gzip padded",
        "gzip and more", "gzip cut", "gzip twice", "not gzip",
        "zlib", "zlib and more", "zlib cut",
    ])
    def test_any_other_page_reads_as_trafilatura_reads_it(self, body):
        page = served(fetcher.download_page, body)
        assert page == served(trafilatura.fetch_url, body) == decode_file(body)

    def test_an_answer_that_is_no_page(self):
        assert served(fetcher.download_page, HTML.encode(), status=404) is None
        assert served(fetcher.download_page, b"short") is None
        assert served(fetcher.download_page, b"") is None


class TestAPageReadByRequests:
    """`domain crawl` falls back on `requests`: the same limit holds there."""

    def test_a_small_compressed_page_that_grows(self):
        with pytest.raises(fetcher.PageTooLarge):
            served(lambda base: requests.get(base, hooks=fetcher.PAGE_HOOKS, timeout=5),
                   bomb(), headers={"Content-Encoding": "gzip"})

    @pytest.mark.parametrize("answer", [
        {"content_type": "text/html"},
        {"content_type": "text/html", "charset": "latin-1"},
        {"content_type": "application/xhtml+xml"},
        {"status": 404},
    ], ids=["html", "html with a charset", "xhtml", "404"])
    def test_any_other_page_reads_the_same(self, answer):
        body = HTML.encode("latin-1")
        bounded, plain = served(lambda base: [
            requests.get(base, timeout=5, **options)
            for options in ({"hooks": fetcher.PAGE_HOOKS}, {})], body, **answer)
        assert (bounded.status_code, bounded.url) == (plain.status_code, plain.url)
        assert (bounded.content, bounded.text) == (body, plain.text)

    @pytest.mark.parametrize("moved", [bomb(), b"no gzip"], ids=["that grows", "broken"])
    def test_the_body_of_a_redirection_is_not_read(self, moved):
        answer = served(lambda base: requests.get(
            base + "moved", hooks=fetcher.PAGE_HOOKS, timeout=5), HTML.encode(), moved)
        assert answer.content == HTML.encode()
        assert [step.content for step in answer.history] == [b""]

    def test_every_page_of_domain_crawl(self, fresh_db, monkeypatch):
        """The probe reads no body, the other requests carry the bound."""
        core, asked = fresh_db["core"], []

        class Found:
            status_code, ok, text = 200, True, HTML
            headers = {"Content-Type": "text/html"}

            def __init__(self, url):
                self.url = url

            def raise_for_status(self):
                return None

            def json(self):
                return {"archived_snapshots": {"closest": {
                    "available": True, "url": "https://web.archive.org/web/2020/x"}}}

        def get(url, **options):
            asked.append((url, options.get("hooks") == fetcher.PAGE_HOOKS,
                          options.get("stream", False)))
            if archive_down and "archive.org" in url:
                raise requests.ConnectionError("down")
            return Found(url)

        monkeypatch.setattr(core.requests, "get", get)
        for page, archive_down in ((HTML, False), (None, False), (None, True)):
            monkeypatch.setattr(core, "_fetch_url_with_retry_and_timeout",
                                lambda *_a, **_k: page)
            fresh_db["model"].Domain.delete().execute()
            fresh_db["model"].Domain.create(name="x.org")
            assert core.crawl_domains() == 1
        core.extract_metadata("x.org")
        lookup = ("https://archive.org/wayback/available?url=https%3A%2F%2Fx.org", False, False)
        assert asked == [
            ("https://x.org", False, True),
            lookup, ("https://web.archive.org/web/2020/x", True, False),
            lookup, ("https://x.org", True, False),
            ("https://x.org", True, False),
        ]
