"""The crawl asks nothing of the local network (`mwi/local_network.py`).

The servers of these tests listen on 127.0.0.1. Where a test needs a public
page that leads to a local address, 127.0.0.1 is taken for the public one and
127.0.0.2 stays local: a refused address is never connected to.
"""

import asyncio
import json
import shutil
import socket
import subprocess
import unicodedata
from contextlib import asynccontextmanager
from functools import partial
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

import aiohttp
import pytest
import requests
from aiohttp import web
from aiohttp.test_utils import TestServer

from mwi import core, fetcher, local_network
from mwi.fetcher import AiohttpStrategy, CurlCffiStrategy, FetchResult, PlaywrightStrategy

LOCAL = [
    "127.0.0.1", "127.8.9.10", "127.1", "2130706433", "0x7f000001", "localhost",
    "LOCALHOST.", "box.localhost", "0.0.0.0", "10.0.0.1", "172.16.3.4",
    "192.168.1.1", "169.254.169.254", "100.64.0.1", "224.0.0.1", "::1", "::",
    "fe80::1", "fd00::1", "::ffff:127.0.0.1", "64:ff9b::7f00:1",
    # Python 3.10 and 3.11 take the first four for public ones, and every version the last.
    "64:ff9b:1::1", "2002:7f00:1::", "192.0.0.8", "3fff::1", "fec0::1",
    "unix",  # Mercury Parser reads http://unix:/a/file:/path on a socket of the machine
    # The clients decode the host: %XX, then for a browser or curl the letters of Unicode.
    "%31%32%37.0.0.1", "localhos%74", "127%2e0%2e0%2e1", "\uff11\uff12\uff17.0.0.1",
    "127\u30020\u30020\u30021", "\u24dbocalhost",
]
PUBLIC = ["93.184.216.34", "2606:4700::1111", "64:ff9b::5db8:d822",
          "example.org", "10.example.org", "localhost.example.org", "2020.org",
          "%65xample.org", "\u00e9cole.example.org"]

# The standard library and the client that connects do not read the same host.
AMBIGUOUS = ["http://127.0.0.1\\@example.org/", "http://example.org\\@127.0.0.1/",
             "http://127.0.0.1\\.example.org/", "http:\\\\127.0.0.1/", "http:///127.0.0.1/"]


# Taken before the fixture that keeps `requests` on the loopback by the name asked.
REAL_SEND = requests.Session.send


def url_of(host):
    return "http://%s/p" % ("[%s]" % host if ":" in host else host)


@pytest.fixture()
def names(monkeypatch):
    """The addresses each name resolves to; any other name does not resolve."""
    known = {}
    monkeypatch.setattr(local_network, "_addresses", lambda host: known.get(host, []))
    return known


@pytest.fixture()
def one_public(monkeypatch):
    """127.0.0.1 is taken for a public address, any other is judged as usual."""
    real = local_network.is_local_address
    monkeypatch.setattr(local_network, "is_local_address",
                        lambda address: address != "127.0.0.1" and real(address))


@pytest.fixture()
def clean_proxies(monkeypatch):
    for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy",
                 "ALL_PROXY", "no_proxy", "NO_PROXY", "NODE_OPTIONS"):
        monkeypatch.delenv(name, raising=False)


def _is_ip(host):
    try:
        return bool(local_network.ipaddress.ip_address(host))
    except ValueError:
        return False


def serve(scenario):
    """Run `scenario(base address)` next to a server; the paths it was asked."""
    asked = []

    async def page(request):
        asked.append(request.path)
        if "to" in request.query:
            return web.Response(status=302, headers={
                "Location": request.query["to"].format(port=request.url.port),
                "Connection": "close"})  # as for "/leads-back"
        if request.path == "/leads-inside":
            raise web.HTTPFound("http://127.0.0.2:%d/secret" % request.url.port)
        if request.path == "/leads-back":
            # Closed: curl judges the connections it opens, not one it keeps.
            raise web.HTTPFound("http://127.0.0.1:%d/secret" % request.url.port,
                                headers={"Connection": "close"})
        return web.Response(text="<html><title>secret</title></html>",
                            content_type="text/html")

    async def run():
        app = web.Application()
        app.router.add_get("/{path:.*}", page)
        async with TestServer(app, host="127.0.0.1") as server:
            return await scenario("http://127.0.0.1:%d" % server.port)

    return asyncio.run(run()), asked


class TestWhatIsLocal:
    @pytest.mark.parametrize("host", LOCAL)
    def test_a_local_address_is_no_page(self, host, names):
        assert local_network.refused(url_of(host))
        assert not core.is_crawlable(url_of(host))

    @pytest.mark.parametrize("host", PUBLIC)
    def test_a_public_one_is(self, host, names):
        assert not local_network.refused(url_of(host))
        assert core.is_crawlable(url_of(host))

    @pytest.mark.parametrize("url", AMBIGUOUS)
    def test_an_address_read_two_ways_is_local_if_one_is(self, url, names):
        assert local_network.refused(url)
        assert not core.is_crawlable(url)

    def test_a_backslash_after_the_host_changes_nothing(self, names):
        url = "https://www.example.org/a\\b?c=\\127.0.0.1"
        assert not local_network.refused(url)
        assert core.is_crawlable(url)

    def test_the_path_and_the_query_say_nothing_of_the_host(self, names):
        url = "https://www.example.org/%31%32%37.0.0.1/caf%C3%A9?u=http%3A%2F%2Flocalhost%2F"
        assert not local_network.refused(url)
        assert core.is_crawlable(url)

    def test_a_name_is_judged_on_every_address_it_has(self, names):
        names["inside.example.org"] = ["93.184.216.34", "192.168.1.7"]
        names["www.example.org"] = ["93.184.216.34"]
        assert local_network.refused("https://inside.example.org/")
        assert not local_network.refused("https://www.example.org/")

    @pytest.mark.real_names
    def test_a_name_is_looked_up_for_real(self, monkeypatch):
        def resolve(host, *_args, **_kwargs):
            if host != "box.example.org":
                raise socket.gaierror(socket.EAI_NONAME, "unknown name")
            return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fe80::1%en0", 0, 0, 4))]
        monkeypatch.setattr(local_network.socket, "getaddrinfo", resolve)
        assert local_network.refused("http://box.example.org/")
        assert not local_network.refused("http://unknown.example.org/")

    def test_the_links_of_a_page_are_not_looked_up(self, monkeypatch):
        """A page holds hundreds of them: only the address itself is read."""
        def never(_host):
            raise AssertionError("name looked up")
        monkeypatch.setattr(local_network, "_addresses", never)
        assert core.is_crawlable("https://www.example.org/")

    @pytest.mark.parametrize("host, local", [
        ("a." * 126 + "a", False), ("a." * 126 + "a.", False), ("a." * 126 + "aa", True),
        # Public names whose writing takes three to twelve signs a letter.
        ("%61%2E" * 126 + "%61", False), ("%C3%A9" * 60 + ".example.org", False),
        ("%F0%A0%80%80" * 10 + ".example.org", False),
        ("a" + "%CC%81%CC%96" * 5000, True), ("\ufdfa" * 5000, True)],
        ids=["253", "253 and a dot", "254", "253 encoded", "accents", "ideograms",
             "20000 encoded", "5000 letters"])
    def test_a_host_too_long_is_no_name(self, names, monkeypatch, host, local):
        """It is refused before what costs the square of its length."""
        real = unicodedata.normalize

        def bounded(form, text):
            assert len(text) <= 253 + len(".")
            return real(form, text)
        url = "http://%s/p" % host
        urlsplit(url)  # the standard library normalizes too, once
        monkeypatch.setattr(local_network.unicodedata, "normalize", bounded)
        assert local_network.refused(url) == local_network.not_to_ask(url) == local
        assert core.is_crawlable(url) != local

    def test_an_address_without_a_host_does_not_raise(self, names):
        for url in ("http://", "data:text/html,x", "http://[bad/", ""):
            assert not local_network.refused(url)

    def test_the_setting_allows_them(self, names, monkeypatch):
        monkeypatch.setattr(local_network.settings, "crawl_allow_local_addresses",
                            True, raising=False)
        assert not local_network.refused("http://127.0.0.1/p")
        assert core.is_crawlable("http://127.0.0.1/p")


class TestTheCascade:
    @staticmethod
    def fetch(url, strategy):
        async def scenario(base):
            async with aiohttp.ClientSession(connector=local_network.connector()) as session:
                reader = strategy(session) if strategy is AiohttpStrategy else strategy()
                return await reader.fetch(url(base))
        return serve(scenario)

    def test_nothing_is_asked_of_a_local_address(self):
        result, asked = self.fetch(lambda base: base + "/p", AiohttpStrategy)
        assert (result.html, result.status_code, asked) == (None, "000", [])
        assert "local network" in result.error

    def test_the_setting_lets_it_through(self, monkeypatch):
        monkeypatch.setattr(local_network.settings, "crawl_allow_local_addresses",
                            True, raising=False)
        result, asked = self.fetch(lambda base: base + "/p", AiohttpStrategy)
        assert (result.status_code, asked) == ("200", ["/p"])

    def test_a_redirection_inside_is_not_followed(self, one_public):
        result, asked = self.fetch(lambda base: base + "/leads-inside", AiohttpStrategy)
        assert result.html is None
        assert asked == ["/leads-inside"]

    @pytest.mark.parametrize("host", [
        "%31%32%37.0.0.1", "localhos%74", "127%2e0%2e0%2e1", "\uff11\uff12\uff17.0.0.1"])
    @pytest.mark.parametrize("scheme", ["http://", ""])
    def test_no_strategy_asks_a_local_host_written_otherwise(self, scheme, host):
        """curl decodes it, and takes `http` when there is no scheme."""
        async def scenario(base):
            async with aiohttp.ClientSession(connector=local_network.connector()) as session:
                return await fetcher.fetch_html(
                    "%s%s:%s/p" % (scheme, host, base.rsplit(":", 1)[1]), session,
                    strategies=[AiohttpStrategy(session), CurlCffiStrategy()],
                    retry_codes=frozenset({"000", "ERR"}))

        result, asked = serve(scenario)
        assert (result.html, asked) == (None, [])

    @pytest.mark.parametrize("address, following", [("10.0.0.5", 0), ("93.184.216.34", 1)])
    def test_no_other_service_learns_a_local_name(self, names, address, following):
        """The last strategy sends the address to archive.org."""
        names["intranet.example.org"] = [address]
        calls = []

        class Fails(fetcher.FetchStrategy):
            async def fetch(self, url):
                return FetchResult(url, "000", None, "aiohttp", "refused")

        class Archive(fetcher.FetchStrategy):
            async def fetch(self, url):
                calls.append(url)

        result = asyncio.run(fetcher.fetch_html(
            "https://intranet.example.org/", None, strategies=[Fails(), Archive()]))
        assert result.status_code == "000"
        assert len(calls) == following


class TestTheCommands:
    """Each reading of the network goes through the guard."""

    @staticmethod
    def page_of(env, url):
        model = env["model"]
        land = model.Land.create(name="l", description="d")
        domain = model.Domain.create(name="127.0.0.1")
        return land, model.Expression.create(land=land, domain=domain, url=url, depth=0)

    def test_land_crawl(self, fresh_db, monkeypatch):
        monkeypatch.setattr(fetcher.settings, "crawl_fallback_archive_org", True, raising=False)

        async def scenario(base):
            land, page = self.page_of(fresh_db, base + "/p")
            await fresh_db["core"].crawl_land(land)
            return fresh_db["model"].Expression.get_by_id(page.id)

        page, asked = serve(scenario)
        assert (page.http_status, page.readable, asked) == ("000", None, [])

    def test_land_medianalyse(self, fresh_db):
        async def scenario(base):
            land, page = self.page_of(fresh_db, "https://example.org/")
            media = fresh_db["model"].Media.create(
                expression=page, url=base + "/i.jpg", type="img")
            await fresh_db["core"].medianalyse_land(land)
            return fresh_db["model"].Media.get_by_id(media.id)

        media, asked = serve(scenario)
        assert asked == []
        assert "local network" in media.analysis_error

    def test_land_reanalyze(self, fresh_db):
        model = fresh_db["model"]

        def reanalyze():
            # It runs its own loop, hence a thread, whose connection it closes.
            try:
                return fresh_db["controller"].LandController.reanalyze(
                    core.Namespace(name="l"))
            finally:
                model.DB.close()

        async def scenario(base):
            _land, page = self.page_of(fresh_db, "https://example.org/")
            media = model.Media.create(expression=page, url=base + "/i.jpg", type="img")
            assert await asyncio.to_thread(reanalyze) == 1
            return model.Media.get_by_id(media.id)

        media, asked = serve(scenario)
        assert asked == []
        assert "local network" in media.analysis_error

    def test_the_pages_of_a_platform(self, monkeypatch):
        async def scenario(base):
            monkeypatch.setattr(core, "_missing_targets", lambda *_a, **_k: [base + "/p"])
            return await core.fetch_missing_opaque_html()

        assert serve(scenario) == ({}, [])

    def test_a_direct_request_carries_the_guard(self, fresh_db, names, monkeypatch):
        env_core, given = fresh_db["core"], []

        def get(url, **options):
            if "www.example.org" in url and "archive.org" not in url:
                given.append(options.get("hooks"))
            raise requests.ConnectionError("down")
        monkeypatch.setattr(env_core.requests, "get", get)
        monkeypatch.setattr(env_core, "_fetch_url_with_retry_and_timeout",
                            lambda *_args, **_kwargs: None)
        fresh_db["model"].Domain.create(name="www.example.org")
        env_core.crawl_domains()
        of_the_crawl = len(given)
        env_core.extract_metadata("www.example.org")
        assert of_the_crawl and len(given) == of_the_crawl + 1
        assert all(hooks == fetcher.PAGE_HOOKS for hooks in given)
        env_core.extract_metadata("127.0.0.1/www.example.org")
        assert len(given) == of_the_crawl + 1

    def test_domain_crawl(self, fresh_db, names, monkeypatch):
        env_core, model = fresh_db["core"], fresh_db["model"]

        def never(*_args, **_kwargs):
            raise AssertionError("request sent")
        monkeypatch.setattr(env_core.trafilatura, "fetch_response", never)
        monkeypatch.setattr(env_core.requests, "get", never)
        names["intranet.example.org"] = ["10.0.0.5"]
        model.Domain.create(name="intranet.example.org")
        assert env_core.crawl_domains() == 0
        domain = model.Domain.get()
        assert (domain.http_status, domain.title) == ("000", None)
        assert domain.fetched_at is not None

    def test_a_domain_page_that_led_inside_is_dropped(self, names, monkeypatch):
        answer = SimpleNamespace(status=200, url="http://192.168.1.1/login",
                                 data=b"<html><title>Router</title></html>")
        monkeypatch.setattr(core.trafilatura, "fetch_response", lambda url, decode: answer)
        assert core._fetch_url_with_retry_and_timeout(
            "https://example.org", max_retries=1) is None
        answer.url = "https://www.example.org/"
        assert core._fetch_url_with_retry_and_timeout(
            "https://example.org", max_retries=1) == answer.data.decode()

    @pytest.mark.parametrize("hooks", [local_network.REQUESTS_HOOKS, fetcher.PAGE_HOOKS],
                             ids=["the guard", "the guard and the size"])
    def test_requests_stops_before_a_local_address(self, hooks, one_public):
        async def scenario(base):
            with pytest.raises(requests.RequestException, match="local network"):
                await asyncio.to_thread(
                    requests.get, base + "/leads-inside", timeout=5, hooks=hooks)
            return await asyncio.to_thread(
                requests.get, base + "/p", timeout=5, hooks=hooks)

        answer, asked = serve(scenario)
        assert answer.status_code == 200
        assert asked == ["/leads-inside", "/p"]

    def test_mercury_is_not_started(self, monkeypatch):
        from mwi.readable_pipeline import MercuryReadablePipeline

        async def never(*_args, **_kwargs):
            raise AssertionError("asked")
        pipeline = MercuryReadablePipeline()
        monkeypatch.setattr(pipeline, "_run_mercury", never)
        monkeypatch.setattr(pipeline, "_fetch_wayback_first_snapshot", never)
        result = asyncio.run(pipeline._extract_with_mercury("http://127.0.0.1/p"))
        assert "local network" in result.error


class Hops:
    """A site whose pages lead to one another, for the clients that follow."""

    HOPS = {
        "/": "/fr/", "/fr/": None, "/slow": "/slow",
        "/blank": " ", "/nowhere": "",  # an empty `Location`, then none
        "/one": "/two", "/two": "/fr/", "/three": "/one", "/loop": "/loop",
        "/same-host": "//127.0.0.1:{port}/fr/",
        "/inside": "http://localhost:{port}/secret",
        "/inside-then-relative": "http://localhost:{port}/login", "/login": "/secret",
        "/inside-no-scheme": "//localhost:{port}/secret",
        "/inside-second": "/inside",
        "/inside-encoded": "http://localhos%74:{port}/secret",
        "/inside-encoded-dots": "//127%2e0%2e0%2e2:{port}/secret",
        "/inside-no-host": "localhost.:{port}/secret",
        "/name-without-scheme": "inside.example.org:{port}/secret",
        "/other-scheme": "ftp://127.0.0.1:{port}/secret",
        # The local addresses curl asks by itself when a redirection names them.
        "/inside-zeros": "http://0.0.0.0:{port}/secret",
        "/inside-zero": "http://0:{port}/secret", "/inside-short": "http://0.0:{port}/secret",
        "/inside-mapped": "http://[::ffff:127.0.0.1]:{port}/secret",
        "/zeros-second": "/inside-zeros",
        "/upper-case": "HTTP://127.0.0.1:{port}/fr/",
        "/spaces": "http://127.0.0.1:{port}/a b?c=d e", "/a b": None,
        "/spaces-relative": "/a b?c=d e",
        "/inside-spaces": "http://localhost:{port}/a b",
        "/encoded-path": "/caf%C3%A9/%31%32%37.0.0.1?u=%2F", "/caf\u00e9/127.0.0.1": None,
    }
    INSIDE = [
        "/inside", "/inside-then-relative", "/inside-no-scheme", "/inside-second",
        "/inside-encoded", "/inside-encoded-dots", "/inside-no-host", "/name-without-scheme",
        "/other-scheme", "/inside-zeros", "/inside-zero", "/inside-short", "/inside-mapped",
        "/zeros-second", "/inside-spaces"]

    @classmethod
    def read(cls, path, reader):
        """What `reader` returns, and the (host, path, headers) of what it asked."""
        asked = []

        async def answer(request):
            asked.append((request.host.split(":")[0], request.raw_path, dict(request.headers)))
            if request.path == "/slow":
                await asyncio.sleep(0.3)
            location = cls.HOPS.get(request.path)
            if location is not None:
                # Not `HTTPFound`, which writes the address again its own way.
                headers = {"Set-Cookie": "hop=1; Path=/"}
                if location:
                    headers["Location"] = location.format(port=request.url.port)
                return web.Response(status=int(request.query.get("status", 302)),
                                    headers=headers, text="moved")
            return web.Response(text="<html><title>%s</title>\u00e9</html>" % request.path,
                                content_type="text/html")

        async def run():
            app = web.Application()
            app.router.add_get("/{path:.*}", answer)
            async with TestServer(app, host="127.0.0.1") as server:
                return await asyncio.to_thread(
                    reader, "http://127.0.0.1:%d%s" % (server.port, path))

        return asyncio.run(run()), asked

    @staticmethod
    def without_port(asked):
        return [(host, path, {**headers, "Host": host}) for host, path, headers in asked]


class TestCurl(Hops):
    """`CurlCffiStrategy` follows the redirections itself: each address is judged
    before it is asked, then the one the connection reached."""

    @pytest.fixture(autouse=True)
    def no_proxy(self, clean_proxies):
        """That of the machine would be asked for 0.0.0.0 in the place of curl."""

    @classmethod
    def fetch(cls, path, **options):
        return cls.read(path, lambda url: asyncio.run(CurlCffiStrategy(**options).fetch(url)))

    @staticmethod
    def allow(monkeypatch):
        """curl then follows by itself."""
        monkeypatch.setattr(local_network.settings, "crawl_allow_local_addresses",
                            True, raising=False)

    @staticmethod
    def is_refused(result):
        return (result.html, result.status_code, result.error) == (
            None, "000", local_network.REFUSED)

    @pytest.mark.parametrize("path", Hops.INSIDE)
    def test_nothing_is_asked_of_a_local_address(self, one_public, capsys, path):
        result, asked = self.fetch(path)
        assert {host for host, *_rest in asked} == {"127.0.0.1"}
        assert self.is_refused(result)
        assert local_network.REFUSED in capsys.readouterr().out

    def test_nor_at_the_first_address(self):
        result, asked = self.fetch("/fr/")
        assert self.is_refused(result) and asked == []

    @pytest.mark.parametrize("path, hops", [
        ("/fr/", 0), ("/", 1), ("/same-host", 1), ("/upper-case", 1), ("/encoded-path", 1),
        ("/spaces", 1), ("/spaces-relative", 1),
        ("/one", 2), ("/three", 3), ("/one?status=301", 2), ("/?status=300", 1),
        ("/?status=303", 1), ("/?status=307", 1), ("/?status=308", 1)])
    def test_a_public_site_is_read_as_curl_does(self, one_public, monkeypatch, path, hops):
        """The same requests, cookies included, and the same page."""
        result, asked = self.fetch(path)
        self.allow(monkeypatch)
        expected, asked_by_curl = self.fetch(path)
        assert (result.status_code, result.html) == ("200", expected.html)
        assert "</title>\u00e9" in result.html
        assert self.without_port(asked) == self.without_port(asked_by_curl)
        assert len(asked) == hops + 1
        assert asked[-1][2].get("Cookie") == ("hop=1" if hops else None)

    @pytest.mark.parametrize("path, status, requests_sent", [
        ("/blank", "302", 1), ("/nowhere", "302", 1), ("/loop", "ERR", 31)])
    def test_a_redirection_without_an_end(self, one_public, monkeypatch, path, status,
                                          requests_sent):
        """As curl does by itself, thirty redirections at most."""
        result, asked = self.fetch(path)
        assert (result.html, result.status_code, len(asked)) == (None, status, requests_sent)
        self.allow(monkeypatch)
        result, asked = self.fetch(path)
        assert (result.html, result.status_code, len(asked)) == (None, status, requests_sent)

    def test_the_time_is_that_of_the_whole(self, one_public):
        result, asked = self.fetch("/slow", timeout=0.7)
        assert (result.html, result.status_code) == (None, "ERR")
        assert len(asked) <= 3

    def test_the_size_is_that_of_each_answer(self, one_public, monkeypatch):
        size = len(self.fetch("/one")[0].html.encode())
        monkeypatch.setattr(fetcher, "MAX_PAGE_BYTES", size)
        assert len(self.fetch("/one")[0].html.encode()) == size
        monkeypatch.setattr(fetcher, "MAX_PAGE_BYTES", size - 1)
        result, _asked = self.fetch("/one")
        assert (result.html, result.status_code) == (None, "200")
        assert "page over" in result.error

    @pytest.mark.parametrize("path", ["/fr/", "/one"])
    def test_a_name_that_changes_its_address_is_dropped(self, monkeypatch, path):
        """It was a public one when it was judged; the connection reached another."""
        monkeypatch.setattr(local_network, "not_to_ask", lambda _url: False)
        result, asked = self.fetch(path)
        assert self.is_refused(result) and len(asked) == 1

    def test_the_credentials_stay_on_their_server(self, one_public, monkeypatch):
        async def answer(request):
            sent.append((request.path, request.headers.get("Authorization")))
            if "to" in request.query:
                return web.Response(status=302, headers={"Location": request.query["to"]})
            return web.Response(text="<html>page</html>", content_type="text/html")

        async def run():
            here, there = web.Application(), web.Application()
            for app in (here, there):
                app.router.add_get("/{path:.*}", answer)
            async with (TestServer(here, host="127.0.0.1") as here,
                        TestServer(there, host="127.0.0.1") as there):
                url = "http://127.0.0.1:%d/last" % here.port
                for port, path in ((there.port, "other"), (here.port, "same"), (here.port, "")):
                    url = "http://127.0.0.1:%d/%s?to=%s" % (port, path, quote(url, safe=""))
                return await CurlCffiStrategy().fetch(url.replace("://", "://ana:pw@", 1))

        basic = "Basic YW5hOnB3"
        for _follower in ("the engine", "curl"):
            sent = []
            assert asyncio.run(run()).html
            assert sent == [("/", basic), ("/same", basic), ("/other", None), ("/last", None)]
            self.allow(monkeypatch)

    def test_behind_a_proxy_the_names_are_judged(self, monkeypatch):
        """It opens the connections, and its own address may be local."""
        async def scenario(base):
            monkeypatch.setenv("http_proxy", base)
            return [await CurlCffiStrategy().fetch("http://www.example.org/go?to=" + quote(to))
                    for to in ("http://example.org/p", "http://0.0.0.0/secret")]

        (public, local), asked = serve(scenario)
        assert "secret" in public.html
        assert self.is_refused(local)
        assert asked == ["/go", "/p", "/go"]

    def test_a_host_the_proxy_is_not_used_for_is_judged(self, monkeypatch):
        monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        self.test_a_name_that_changes_its_address_is_dropped(monkeypatch, "/fr/")


class TestTrafilatura(Hops):
    """`download_page`: each hop is judged on its whole address, before it is asked."""

    @pytest.fixture(autouse=True)
    def fresh_pools(self, monkeypatch):
        from trafilatura import downloads
        monkeypatch.setattr(downloads, "HTTP_POOL", None)
        monkeypatch.setattr(downloads, "NO_CERT_POOL", None)

    @classmethod
    def read(cls, path, reader=fetcher.download_page):
        return super().read(path, reader)

    @pytest.mark.parametrize("no_ssl", [False, True], ids=["", "after an SSL error"])
    @pytest.mark.parametrize("path", Hops.INSIDE)
    def test_nothing_is_asked_of_a_local_address(self, one_public, monkeypatch, capsys,
                                                 path, no_ssl):
        monkeypatch.setattr(core.trafilatura, "fetch_response",
                            partial(core.trafilatura.fetch_response, no_ssl=no_ssl))
        page, asked = self.read(path)
        assert page is None
        assert {host for host, *_rest in asked} == {"127.0.0.1"}
        assert local_network.REFUSED in capsys.readouterr().out

    @pytest.mark.parametrize("path, hops", [
        ("/fr/", 0), ("/", 1), ("/same-host", 1), ("/upper-case", 1), ("/encoded-path", 1),
        ("/one", 2), ("/three", None), ("/loop", None)])
    def test_a_public_site_is_read_as_trafilatura_does(self, one_public, path, hops):
        """The same requests, the same page, the same number of hops."""
        expected, asked_before = self.read(path, core.trafilatura.fetch_url)
        page, asked = self.read(path)
        assert page == expected
        assert (page is None) == (hops is None)
        assert self.without_port(asked) == self.without_port(asked_before)
        if hops is not None:
            assert "</title>\u00e9" in page and len(asked) == hops + 1

    def test_the_reason_shows_no_credentials(self, capsys):
        judged = local_network._judged(lambda *_args, **_options: None)
        for url in ("http://ana:hunter2@localhost/a?token=t0k3n", "ana:hunter2@localhost/a"):
            with pytest.raises(requests.RequestException) as refusal:
                judged("GET", url)
            shown = str(refusal.value) + capsys.readouterr().out
            assert "***@localhost/a" in shown
            assert "hunter2" not in shown and "t0k3n" not in shown

    def test_the_setting_lets_it_through(self, one_public, monkeypatch):
        monkeypatch.setattr(local_network.settings, "crawl_allow_local_addresses",
                            True, raising=False)
        page, asked = self.read("/inside-then-relative")
        assert "/secret" in page and len(asked) == 3


class TestTheConnection:
    """What urllib3 opens, for `requests` and trafilatura, is judged on the address
    it reaches, whatever the name or the spelling that led there."""

    @pytest.fixture(autouse=True)
    def every_name_leads_here(self, monkeypatch, clean_proxies):
        """`refused` finds no local address, then the name has one: `_addresses`
        is that of the tests, which says nothing."""
        from trafilatura import downloads
        real = socket.getaddrinfo
        monkeypatch.setattr(socket, "getaddrinfo", lambda host, *args, **options: real(
            "127.0.0.1" if str(host).rstrip(".").endswith("example.org") else host,
            *args, **options))
        monkeypatch.setattr(requests.Session, "send", REAL_SEND)
        monkeypatch.setattr(downloads, "HTTP_POOL", None)
        monkeypatch.setattr(downloads, "NO_CERT_POOL", None)

    @staticmethod
    def with_requests(url):
        try:
            return local_network.get(url, timeout=5, hooks=fetcher.PAGE_HOOKS).text
        except requests.RequestException as error:
            return error

    @pytest.mark.parametrize("reader", ["with_requests", "download_page"])
    @pytest.mark.parametrize("host", [
        "www.example.org", "www.example.org.", "%77ww.example.org", "%31%32%37.0.0.1",
        "localhos%74", "127%2e0%2e0%2e1"])
    def test_a_name_that_leads_here(self, host, reader, caplog):
        read = getattr(self, reader, None) or fetcher.download_page

        async def scenario(base):
            url = "http://%s:%s/p" % (host, base.rsplit(":", 1)[1])
            return await asyncio.to_thread(read, url)

        found, asked = serve(scenario)
        assert asked == []
        assert local_network.REFUSED in (caplog.text if found is None else str(found))

    def test_over_https_too(self, caplog):
        """Closed before the TLS handshake: the server sees no byte."""
        with socket.create_server(("127.0.0.1", 0)) as server:
            url = "https://www.example.org:%d/p" % server.getsockname()[1]
            assert local_network.REFUSED in str(self.with_requests(url))
            assert fetcher.download_page(url) is None
            assert local_network.REFUSED in caplog.text
            for _ in range(2):
                connection, _peer = server.accept()
                with connection:
                    connection.settimeout(5)
                    assert connection.recv(1) == b""

    @pytest.mark.parametrize("reader", ["with_requests", "download_page"])
    @pytest.mark.parametrize("scheme", ["http://", "//", ""])
    def test_a_redirection_to_a_name_that_leads_here(self, scheme, reader, monkeypatch):
        """The first connection is taken for a public one."""
        read = getattr(self, reader, None) or fetcher.download_page
        real, reached = local_network.is_local_address, []

        def judge(address):
            local = real(address)
            reached.append(address)
            return local and len(reached) > 1
        monkeypatch.setattr(local_network, "is_local_address", judge)

        async def scenario(base):
            port = base.rsplit(":", 1)[1]
            return await asyncio.to_thread(read, "http://www.example.org:%s/go?to=%s" % (
                port, quote("%sinside.example.org:%s/secret" % (scheme, port), safe="")))

        found, asked = serve(scenario)
        assert asked == ["/go"]
        if reader == "download_page":
            assert found is None
        else:  # `requests` reads no host in an address without a scheme: it stops by itself.
            assert type(found) is (requests.exceptions.ConnectionError if scheme
                                   else requests.exceptions.InvalidSchema)

    def test_a_public_address_is_read(self, one_public):
        async def scenario(base):
            url = "http://www.example.org:%s/p" % base.rsplit(":", 1)[1]
            return [await asyncio.to_thread(read, url)
                    for read in (self.with_requests, fetcher.download_page)]

        pages, asked = serve(scenario)
        assert all("secret" in page for page in pages) and asked == ["/p", "/p"]

    def test_the_setting_lets_it_through(self, monkeypatch):
        monkeypatch.setattr(local_network.settings, "crawl_allow_local_addresses",
                            True, raising=False)
        self.test_a_public_address_is_read(None)

    def test_the_proxy_is_not_judged(self, monkeypatch):
        """It opens the connections, and its own address may be local."""
        async def scenario(base):
            monkeypatch.setenv("http_proxy", base)
            return await asyncio.to_thread(self.with_requests, "http://www.example.org/p")

        page, asked = serve(scenario)
        assert "secret" in page and len(asked) == 1

    def test_the_other_requests_of_the_process_are_not_touched(self):
        """A service named in the settings (Ollama, SearXNG) may be local."""
        local_network.guard_trafilatura()

        async def scenario(base):
            return await asyncio.to_thread(requests.get, base + "/p", timeout=5)

        answer, asked = serve(scenario)
        assert answer.status_code == 200 and asked == ["/p"]


@pytest.mark.skipif(shutil.which("node") is None, reason="no Node here")
class TestNode:
    """`mwi/node_guard.js`, loaded by Node before Mercury Parser."""

    @staticmethod
    def get(url, env):
        """What Node reads at `url`, one redirection followed as Mercury does."""
        script = """const get = (u, n) => require('http').get(u, r => n && r.headers.location
            ? get(r.resume().headers.location, n - 1) : r.on('data', d => process.stdout.write(d)))
            .on('error', e => process.stdout.write(e.message)); get(process.argv[1], 1)"""
        return subprocess.run(["node", "-e", script, url], env=env, timeout=30,
                              capture_output=True, text=True).stdout

    def test_it_judges_as_the_engine_does(self, tmp_path):
        script = tmp_path / "judge.js"
        script.write_text("const { isLocal } = require(process.argv[2]); console.log("
                          "JSON.stringify(process.argv.slice(3).map(isLocal)))")
        given = [host for host in LOCAL + PUBLIC if _is_ip(host)] + [
            "fe80::1%en0", "192.0.2.1", "198.18.0.1", "240.0.0.1", "255.255.255.255",
            "172.32.0.1", "100.128.0.1", "11.0.0.1", "2001:db8::1", "ff02::1",
            "2a00:1450:4007:80e::200e", "::ffff:8.8.8.8", "::ffff:0:10.0.0.1"]
        for block in (*local_network._LOCAL_BLOCKS, *local_network._IPV4_CARRIERS):
            for edge in (block[0], block[-1]):
                given += [str(edge + step) for step in (-1, 0, 1)
                          if 0 <= int(edge) + step < 2 ** edge.max_prefixlen]
        out = subprocess.run(["node", str(script), str(local_network.NODE_GUARD), *given],
                             capture_output=True, text=True, check=True).stdout
        assert dict(zip(given, json.loads(out))) == {
            host: local_network.is_local_address(host) for host in given}

    @pytest.mark.parametrize("url", [
        "{base}/p", "http://localhost:{port}/p", "http://127.1:{port}/p",
        "http://%31%32%37.0.0.1:{port}/p", "http://localhos%74:{port}/p"])
    def test_node_opens_no_local_connection(self, url, clean_proxies):
        async def scenario(base):
            port = base.rsplit(":", 1)[1]
            return await asyncio.to_thread(
                self.get, url.format(base=base, port=port), local_network.node_environment())

        assert serve(scenario) == (local_network.REFUSED, [])

    @pytest.mark.parametrize("call", [
        "http.get({ socketPath: file })", "net.connect(file)", "net.connect({ path: file })",
        "new net.Socket().connect(file)"])
    def test_node_opens_no_socket_of_the_machine(self, call, clean_proxies):
        """There is none at that address: without the guard, Node says so (ENOENT)."""
        script = ("const [http, net, file] = [require('http'), require('net'), '/no/such.sock'];"
                  + call + ".on('error', e => process.stdout.write(e.message))")
        said = subprocess.run(["node", "-e", script], env=local_network.node_environment(),
                              timeout=30, capture_output=True, text=True).stdout
        assert said == local_network.REFUSED

    def test_without_it_the_page_is_read(self):
        """The witness of the test above."""
        async def scenario(base):
            return await asyncio.to_thread(self.get, base + "/leads-back", None)

        page, asked = serve(scenario)
        assert "secret" in page and asked == ["/leads-back", "/secret"]

    def test_mercury_is_started_with_it(self, monkeypatch, clean_proxies):
        from mwi.readable_pipeline import MercuryReadablePipeline
        given = []

        async def start(*_argv, **options):
            given.append(options["env"])
            raise OSError("not started")
        monkeypatch.setattr(asyncio, "create_subprocess_exec", start)
        asyncio.run(MercuryReadablePipeline(max_retries=1)._run_mercury("https://example.org/"))
        assert str(local_network.NODE_GUARD.as_posix()) in given[0]["NODE_OPTIONS"]

    def test_the_options_of_the_user_are_kept(self, monkeypatch, clean_proxies):
        monkeypatch.setenv("NODE_OPTIONS", "--no-warnings")
        assert local_network.node_environment()["NODE_OPTIONS"].startswith("--no-warnings ")

    @pytest.mark.parametrize("case", ["allowed", "proxy"])
    def test_an_intranet_or_a_proxy_goes_without(self, monkeypatch, clean_proxies, case):
        """The proxy opens the connections, and its own address may be local."""
        if case == "proxy":
            monkeypatch.setenv("https_proxy", "http://10.0.0.1:3128")
        else:
            monkeypatch.setattr(local_network.settings, "crawl_allow_local_addresses",
                                True, raising=False)
        assert local_network.node_environment() is None


class TestTheBrowser:
    def test_a_page_asks_nothing_of_the_local_network(self, names):
        names["www.example.org"] = ["93.184.216.34"]
        seen = []

        class Route:
            def __init__(self, url):
                self.request = SimpleNamespace(url=url)

            async def abort(self, *_reason):
                seen.append(("stopped", self.request.url))

            async def continue_(self):
                seen.append(("sent", self.request.url))

        for url in ("https://www.example.org/a.js", "http://192.168.1.1/x", "data:,x"):
            asyncio.run(local_network.guard_route(Route(url)))
        assert seen == [("sent", "https://www.example.org/a.js"),
                        ("stopped", "http://192.168.1.1/x"), ("sent", "data:,x")]

    @pytest.mark.parametrize("first, then, kept", [
        ("93.184.216.34", None, True),
        ("93.184.216.34", "93.184.216.35", True),
        ("[fe80::1]", None, False),
        ("192.168.1.1", None, False),
        ("93.184.216.34", "192.168.1.1", False)])
    def test_a_page_that_led_inside_is_dropped(self, names, first, then, kept):
        """Chromium follows a redirection without asking the guard again, that
        of the address given or of one a script asked for: what the script
        read there may be in the text of the page."""
        class Answer:
            status = 200

            def __init__(self, server, navigation):
                self.server, self.frame = server, "main"
                self.request = SimpleNamespace(is_navigation_request=lambda: navigation)

            async def server_addr(self):
                return {"ipAddress": self.server, "port": 80}

        class Page:
            main_frame = "main"

            def on(self, event, heard):
                assert event == "response"
                self.heard = heard

            async def goto(self, *_args, **_kwargs):
                answer = Answer(first, navigation=True)
                self.heard(answer)
                return answer

            async def wait_for_load_state(self, *_args, **_kwargs):
                if then:
                    self.heard(Answer(then, navigation=False))

            async def content(self):
                return "<html>page</html>"

        class Pool:
            @asynccontextmanager
            async def page(self):
                yield Page()

        result = asyncio.run(PlaywrightStrategy(pool=Pool()).fetch("https://www.example.org/"))
        assert (result.html is not None) == kept

    @pytest.mark.playwright
    def test_chromium_reads_no_local_page(self, one_public):
        """The real browser: a local page, a redirection and a script."""
        from mwi.browser_pool import BrowserPool

        async def scenario(base):
            pool = BrowserPool()
            strategy = PlaywrightStrategy(pool=pool, timeout_sec=10)
            try:
                port = base.rsplit(":", 1)[1]
                return [await strategy.fetch(url) for url in (
                    base + "/p", "http://127.0.0.2:%s/secret" % port,
                    "http://localhost:%s/secret" % port, "http://localhos%%74:%s/secret" % port,
                    "http://127%%2e0%%2e0%%2e2:%s/secret" % port, base + "/leads-inside")]
            finally:
                await pool.shutdown()

        (page, *local, redirected), asked = serve(scenario)
        assert "secret" in page.html
        assert [r.html for r in local] == [None] * 4
        assert redirected.html is None
        # The redirection alone is asked, where 127.0.0.2 answers (Linux).
        assert asked.count("/secret") <= 1
