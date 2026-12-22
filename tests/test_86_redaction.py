"""What the terminal and the logs show of an address, of an exception, of a key.

Only the display is masked: the last class checks that the base and the
exports keep the addresses whole.
"""
import asyncio
import csv
import glob
import io
import logging
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
import requests

from mwi import redaction
from mwi.redaction import redact_text, redact_url

ROOT = Path(__file__).resolve().parents[1]
KEY = "k3y-0f-the-settings"


@pytest.fixture
def key_of_the_settings(monkeypatch):
    monkeypatch.setattr(redaction.settings, "seorank_api_key", KEY, raising=False)


class TestAnAddress:
    @pytest.mark.parametrize("url", [
        "https://x.org/a?fbclid=IwAR0abc&utm_source=news&utm_campaign=c",
        "https://x.org/a?id=42&page=2&q=climat&lang=fr#section-2",
        "https://x.org/a?keyword=auth&keywords=token&author=key&tokens=3",
        "https://x.org/article.php?sid=2001&code=33000&design=1&passage=2",
        "https://x.org/a?monkey=1&authors=b&signatures=9&hotkeys=1",
        "https://medium.com/@someone/a-title",
        "https://www.google.com/maps/@44.83,-0.57,13z",
        "https://x.org/token/secret=no/key",
        "https://x.org/a?token=&b=1",
        "https://x.org/a?api%5Fversion=2&auth%6Fr=b&%6Beyword=c&email=a%40b.org",
        "https://twitter.com/share?url=https://lemonde.fr&via=@lemondefr",
        "https://x.org/s?u=https%3A%2F%2Flemonde.fr%26via%3D%40lemondefr",
        "https://x.org/s?u=https%253A%252F%252Fa.fr%252F%2540b",
        "http://localhost:8888/search?format=json",
        "",
    ])
    def test_an_ordinary_address_is_shown_whole(self, url):
        assert redact_url(url) == url
        assert redact_text(url) == url

    @pytest.mark.parametrize("name", [
        "key", "token", "secret", "auth", "password", "signature", "api_key", "apikey",
        "apiKey", "APIKey", "api-key", "access_token", "accessToken", "auth_token",
        "client_secret", "sig", "pwd", "passwd", "mdp", "PHPSESSID", "session_id",
        "X-Amz-Signature", "X-Amz-Credential", "X-Amz-Security-Token", "AWSAccessKeyId",
        "oauth_signature", "user[password]", "user%5Btoken%5D", "jwt",
        "api%5Fkey", "api%255fkey", "%74oken", "%61%75%74%68", "Authorization",
        "X-Authorization", "authorisation", "authentication", "bearer",
    ])
    def test_the_value_of_a_sensitive_parameter_is_masked(self, name):
        assert (redact_url(f"https://x.org/a?id=1&{name}=v%26a+l;u e&utm_source=n#top")
                == f"https://x.org/a?id=1&{name}=***&utm_source=n#top")

    def test_the_fragment_and_the_path_parameters_too(self):
        assert (redact_url("https://x.org/cb#access_token=abc&state=9")
                == "https://x.org/cb#access_token=***&state=9")
        assert redact_url("https://x.org/a;jsessionid=ABC") == "https://x.org/a;jsessionid=***"

    @pytest.mark.parametrize("credentials", [
        "ana:hunter2", "tok3n", "a:p@ss", "ana:", "a:p&b=1", "a:p%2Fs%40s", 'a:p"w'])
    def test_the_credentials_are_masked(self, credentials):
        assert (redact_url(f"https://{credentials}@x.org:8443/a?b=1")
                == "https://***@x.org:8443/a?b=1")

    def test_an_address_carried_by_another_one(self):
        assert (redact_url("https://archive.org/wayback/available?url="
                           "https%3A%2F%2Fana%3Apw%40x.org%2Fa%3Fid%3D1%26token%3Dabc%26b%3D2")
                == "https://archive.org/wayback/available?url="
                   "https%3A%2F%2F***%40x.org%2Fa%3Fid%3D1%26token%3D***%26b%3D2")
        # Encoded twice: the `&` of the value is one level below the next one.
        assert (redact_url("https://a.org/?u=x%253Ftoken%253Dab%25252Bc%2526b%253D2&k=1")
                == "https://a.org/?u=x%253Ftoken%253D***%2526b%253D2&k=1")

    @pytest.mark.parametrize("credentials", [
        "ana:hunter2", "a:p@ss", "a:p%2Fs%40s", "a:p&s", "tok3n"])
    @pytest.mark.parametrize("times", [0, 1, 2, 3, 5])
    def test_the_credentials_of_an_address_carried_by_another_one(self, credentials, times):
        address, shown = f"https://{credentials}@x.org/a", "https://***@x.org/a"
        for _ in range(times):
            address, shown = quote(address, safe=""), quote(shown, safe="*")
        carrier = "https://y.org/s?u=%s&via=@z"
        assert redact_url(carrier % address) == carrier % shown
        assert redact_text(carrier % address) == carrier % shown

    def test_a_name_encoded_in_an_address_carried_by_another_one(self):
        assert (redact_url("https://y.org/?u=x%3Fapi%5Fkey%3Dabc%26b%3D2&k=1")
                == "https://y.org/?u=x%3Fapi%5Fkey%3D***%26b%3D2&k=1")

    def test_what_is_no_address_passes(self):
        assert redact_url(None) == "None"
        assert redact_url("http://[bad/?token=abc") == "http://[bad/?token=***"


class TestAText:
    def test_the_message_of_requests(self):
        shown = redact_text(requests.ConnectionError(
            "HTTPSConnectionPool(host='serpapi.com', port=443): Max retries exceeded with "
            "url: /search?engine=google&q=climat&api_key=abcdef (Caused by NewConnectionError"
            "('refused'))"))
        assert "abcdef" not in shown
        assert "q=climat&api_key=*** (Caused by" in shown

    def test_the_punctuation_after_an_address_stays(self):
        assert (redact_text("403 (https://ana:pw@x.org/a?token=abc), then 'https://y.org?key=d'.")
                == "403 (https://***@x.org/a?token=***), then 'https://y.org?key=***'.")

    def test_a_text_without_address_stays(self):
        line = "sorted(rows, key=len); max_tokens=16, author=b; token: none"
        assert redact_text(line) == line

    @pytest.mark.parametrize("text", [
        '{"url":"https://a.org","mail":"bob@c.org"}', "<a href=https://a.org>bob@c.org</a>"])
    def test_an_address_ends_at_a_quote_or_a_bracket(self, text):
        assert redact_text(text) == text

    def test_the_token_of_a_service(self, monkeypatch):
        monkeypatch.setenv("HF_TOKEN", "hf_0123456789")
        assert redact_text("401 for hf_0123456789 (header: 'Bearer hf_0123456789')") == (
            "401 for *** (header: 'Bearer ***')")

    def test_the_keys_of_the_settings_wherever_they_are(self, key_of_the_settings, monkeypatch):
        monkeypatch.setenv("BRAVE_API_KEY", "br/ave+0123456789")
        assert (redact_text(f"HTTPError: 500 for url: https://seo.example/api2/{KEY}/https://x.org")
                == "HTTPError: 500 for url: https://seo.example/api2/***/https://x.org")
        assert redact_url(f"https://seo.example/{KEY}/p") == "https://seo.example/***/p"
        assert redact_text("header br/ave+0123456789, br%2Fave%2B0123456789") == (
            "header ***, ***")

    def test_a_key_read_with_its_line_end(self, monkeypatch):
        monkeypatch.setattr(redaction.settings, "openrouter_api_key", "sk-0123456789\n",
                            raising=False)
        assert redact_text("in header value: 'Bearer sk-0123456789\\n'") == (
            "in header value: 'Bearer ***\\n'")

    def test_a_value_too_short_to_be_a_key_masks_no_word(self, monkeypatch):
        monkeypatch.setattr(redaction.settings, "serpapi_api_key", "test", raising=False)
        assert redact_text("the latest test") == "the latest test"

    @pytest.mark.parametrize("start, piece", [
        ("", "?"), ("", "&token"), ("", "?token="), ("", "?token=) "), ("", "://"),
        ("", "%3A%2F%2F"), ("?", "a"), ("?", "api"), ("https://", "a@"), ("https://", "a"),
        ("%3A%2F%2F", "a%3A"), ("?token=", ")"), ("?a", "%5B"), ("?u=", "%26token%3Db"),
        ("?a", "%25"), ("?", "%2561"), ("=https://a", "&a"), ("=", "a"), ("", "=a://"),
        ("%3A%2F%2F", "%26a"), ("%3A%2F%2Fa", "%40"), ("%", "25"), ("", "a://b"),
        ("".join(f"%{'25' * level}3A%{'25' * level}2F%{'25' * level}2F" for level in range(300)),
         "a%3A"),
    ])
    def test_a_hostile_address_costs_a_time_of_its_length(self, start, piece):
        hostile = start + piece * (400_000 // len(piece))
        began = time.perf_counter()
        redact_url(hostile)
        redact_text(hostile)
        assert time.perf_counter() - began < 3


class TestTheLogs:
    def _logged(self, name, level, *message):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        log = logging.getLogger(name)
        before = log.level
        log.addHandler(handler)
        log.setLevel(logging.DEBUG)
        try:
            log.log(level, *message)
        finally:
            log.removeHandler(handler)
            log.setLevel(before)
        return stream.getvalue()

    @pytest.mark.parametrize("name", [
        "mwi.search", "mwi.search.router", "mwi.readable_pipeline", "trafilatura.downloads",
        "trafilatura.core", "trafilatura.external", "trafilatura.utils", "urllib3.connection",
        "urllib3.poolmanager", "urllib3.util.retry"])
    def test_a_warning_is_masked(self, name):
        import mwi.readable_pipeline  # noqa: F401  its logger takes the filter
        import mwi.search.router  # noqa: F401
        shown = self._logged(name, logging.WARNING, "download error: %s %s",
                             "https://x.org/a?token=abc", ValueError("/a?token=abc&b=1"))
        assert shown == "download error: https://x.org/a?token=*** /a?token=***&b=1\n"

    def test_the_requests_themselves_traced(self, key_of_the_settings):
        """`urllib3` names each address it asks at the DEBUG level: that of SEO
        Rank holds the key in its path."""
        shown = self._logged("urllib3.connectionpool", logging.DEBUG,
                             '%s://%s:%s "%s %s %s" %s %s', "https", "seo.example", 443,
                             "GET", f"/api2/{KEY}/https://x.org", "HTTP/1.1", 200, 12)
        assert KEY not in shown and "/api2/***/https://x.org" in shown

    # The identifiers are not the bare names: `serpapi` is also a marker.
    @pytest.mark.parametrize("provider", ["searxng", "brave", "serper", "serpapi", "tavily"],
                             ids="search by {}".format)
    def test_a_search_provider_that_fails(self, provider, caplog):
        import aiohttp
        from mwi.controller import SearchController

        class Session:
            def get(self, url, **_options):
                raise aiohttp.ClientError(f"cannot reach {url}?q=climat&api_key=abcdef")
            post = get

        cls = dict(SearchController._all_providers())[provider]
        adapter = (cls(base_url="http://searx.example") if provider == "searxng"
                   else cls(api_key="abcdef"))
        with caplog.at_level(logging.DEBUG):
            asyncio.run(adapter.search(Session(), "climat"))
        assert "q=climat&api_key=***" in caplog.text
        assert "abcdef" not in caplog.text


class TestSeoRank:
    """The service takes its key in the path of the address: no other way."""

    def test_no_output_holds_the_key(self, key_of_the_settings, monkeypatch, capsys, caplog):
        from mwi import core, provider_check

        class Service(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_response(status)
                self.end_headers()
                self.wfile.write(f"no such rank: {self.path}".encode())

            def log_message(self, *_args):
                pass

        asked, status = [], 200
        server = HTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for name, value in (("seorank_api_base_url", f"http://127.0.0.1:{server.server_port}"),
                            ("seorank_max_retries", 2), ("seorank_retry_backoff", 0)):
            monkeypatch.setattr(core.settings, name, value, raising=False)
        check = SimpleNamespace(providers="seorank")
        try:
            with caplog.at_level(logging.DEBUG):
                for status in (200, 500, 403):
                    assert core.fetch_seorank_for_url("https://x.org/a?token=t0k3n", KEY) is None
                    assert provider_check.check(check) == 1
        finally:
            server.shutdown()
            server.server_close()
        with caplog.at_level(logging.DEBUG):  # nobody listens any more
            assert core.fetch_seorank_for_url("https://x.org/a?token=t0k3n", KEY) is None
            assert provider_check.check(check) == 1
        assert len(asked) == 7 and all(path.startswith(f"/{KEY}/") for path in asked)
        shown = capsys.readouterr().out + caplog.text
        assert "/***/https://x.org/a?token=***" in shown  # the request traced by urllib3
        assert "HTTP error" in shown and '"status": "unreachable"' in shown
        assert KEY not in shown and "t0k3n" not in shown


class TestTheCommands:
    URL = "https://ana:hunter2@x.org/a?id=7&token=t0k3n&utm_source=news"
    SHOWN = "https://***@x.org/a?id=7&token=***&utm_source=news"

    def _clean(self, out):
        assert "t0k3n" not in out and "hunter2" not in out, out
        return out

    def test_the_fetch_of_a_page(self, capsys, monkeypatch):
        import aiohttp
        from mwi import fetcher

        class Session:
            def get(self, url, **_options):
                raise self.error

        for error in (aiohttp.ClientError(f"for {self.URL}"), RuntimeError(f"for {self.URL}")):
            Session.error = error
            result = asyncio.run(fetcher.AiohttpStrategy(Session()).fetch(self.URL))
            # What is returned is no display: it stays whole.
            assert result.url == self.URL and "t0k3n" in result.error

        def down(*_args, **_options):
            raise requests.ConnectionError("url: /wayback/available?url=x.org%3Ftoken%3Dt0k3n")
        monkeypatch.setattr(fetcher.requests, "get", down)
        fetcher._ArchiveOrgBreaker.reset()
        asyncio.run(fetcher.ArchiveOrgStrategy().fetch(self.URL))
        fetcher._ArchiveOrgBreaker.reset()
        out = self._clean(capsys.readouterr().out)
        assert out.count(self.SHOWN) >= 6

    def test_the_crawl_of_a_land(self, fresh_db, monkeypatch, capsys):
        core, model = fresh_db["core"], fresh_db["model"]
        land = model.Land.create(name="l", description="d", lang="fr")
        assert core.add_expression(land, self.URL)
        stored = model.Expression.get().url
        assert "t0k3n" in stored

        async def fails(*_args, **_options):
            raise ValueError(f"cannot read {self.URL}")
        monkeypatch.setattr(core, "fetch_html", fails)
        asyncio.run(core.crawl_land(land))
        out = self._clean(capsys.readouterr().out)
        assert "Crawling expression" in out and "Error crawling" in out
        assert model.Expression.get().url == stored

    @pytest.mark.parametrize("case", [
        "read", "read by the archive", "read directly", "all fail", "all raise", "refused",
        "not saved", "not HTML", "empty", "unreadable metadata", "not processed"])
    def test_the_crawl_of_a_domain(self, fresh_db, monkeypatch, capsys, case):
        """A name may hold credentials: it is the whole authority of an address."""
        core, model = fresh_db["core"], fresh_db["model"]
        name = "ana:hunter2@x.org"
        model.Domain.create(name=name)
        page = "" if case == "empty" else "<html><body><p>Bonjour</p></body></html>"
        raises = case == "all raise"

        def read(url, timeout=None):
            if raises:
                raise RuntimeError(f"for {url}")
            return None if case in ("all fail", "read by the archive", "read directly",
                                    "not HTML") else page

        def get(url, **options):
            if raises:
                raise (requests.Timeout if "http://" in url else RuntimeError)(f"for {url}")
            found = {"archived_snapshots": {"closest": {
                "available": True, "url": f"https://web.archive.org/web/1/https://{name}/"}}}
            kind = "text/plain" if case in ("all fail", "not HTML") else "text/html"
            return SimpleNamespace(
                url=url, text=page, status_code=200, ok=True, headers={"Content-Type": kind},
                json=lambda: found if case in ("read by the archive", "not HTML") else {},
                raise_for_status=lambda: None)

        def fails(*_args, **_options):
            raise ValueError(f"for https://{name}/")
        monkeypatch.setattr(core, "_fetch_url_with_retry_and_timeout", read)
        monkeypatch.setattr(core.requests, "get", get)
        if case == "refused":
            monkeypatch.setattr(core.local_network, "refused", lambda _url: True)
        elif case == "not saved":
            monkeypatch.setattr(core, "_restore_hand_edits", fails)
        elif case == "unreadable metadata":
            monkeypatch.setattr(core.trafilatura, "extract_metadata", fails)
        elif case == "not processed":
            monkeypatch.setattr(core, "get_title", fails)
        core.crawl_domains()
        if case == "empty":
            core.process_domain_content(model.Domain.get(), page, f"https://{name}", "TEST")
        assert "***@x.org" in self._clean(capsys.readouterr().out)
        stored = model.Domain.get()
        assert stored.name == name
        if case in ("read", "read by the archive", "read directly"):
            assert stored.title == f"Website: {name}"  # the base keeps it whole

    def test_a_domain_that_changes_its_name(self, fresh_db, capsys):
        core, model = fresh_db["core"], fresh_db["model"]
        land = model.Land.create(name="l", description="d", lang="fr")
        old = model.Domain.create(name="bob:hunter2@old.org")
        for url in (self.URL, "https://www.youtube.com/@someone"):
            model.Expression.create(land=land, domain=old, url=url)
        core.update_heuristic(only_listed=False, dry_run=True)
        core.update_heuristic(only_listed=False)
        out = self._clean(capsys.readouterr().out)
        assert out.count("'***@old.org' -> '***@x.org'") == 4
        assert "ana:hunter2@x.org" in {row.name for row in model.Domain.select()}

    def test_the_repair_of_an_archived_domain(self, fresh_db, monkeypatch, capsys):
        model, controller = fresh_db["model"], fresh_db["controller"]
        land = model.Land.create(name="l", description="d", lang="fr")
        archive = model.Domain.create(name="web.archive.org")
        model.Expression.create(land=land, domain=archive,
                                url=f"https://web.archive.org/web/2020/{self.URL}")
        for dryrun in (True, False):
            controller.DbController.fix_archive_domains(SimpleNamespace(dryrun=dryrun))
        out = self._clean(capsys.readouterr().out)
        assert "Would create new domain: ***@x.org" in out
        assert "Created new domain: ***@x.org" in out
        assert "ana:hunter2@x.org" in {row.name for row in model.Domain.select()}

    def test_land_addurl_and_normalize(self, fresh_db, capsys):
        model, controller = fresh_db["model"], fresh_db["controller"]
        land = model.Land.create(name="l", description="d", lang="fr")
        add = SimpleNamespace(land="l", urls=self.URL, path=None)
        controller.LandController.addurl(add)
        controller.LandController.addurl(add)
        domain = model.Domain.get()
        model.Expression.create(land=land, domain=domain, depth=0,
                                url="http://y.org/a/?utm_source=n&token=t0k3n")
        from mwi import normalize_pipeline
        normalize_pipeline.normalize_land(land, dry_run=True, verbose=True)
        normalize_pipeline.normalize_land(land, dry_run=False, verbose=True)
        out = self._clean(capsys.readouterr().out)
        # The lines MyWebAPI counts keep their beginning.
        assert f"\nAlready in land: {self.SHOWN}" in out
        assert out.startswith(f"Added URL: {self.SHOWN} to land l\n")
        assert "RENAME http://y.org/a/?utm_source=n&token=***" in out
        kept = [row.url for row in model.Expression.select().order_by(model.Expression.id)]
        assert len(kept) == 2 and all("token=t0k3n" in url for url in kept)

    def test_the_gate_of_openrouter(self, capsys, monkeypatch):
        from mwi import llm_openrouter
        page = SimpleNamespace(url=self.URL)
        for answer in ("yes", "no", "maybe"):
            llm_openrouter._gate_verdict(answer, page)
        monkeypatch.setattr(llm_openrouter, "_gate_prompt", lambda *_a: "prompt")

        def fails(_prompt):
            raise requests.HTTPError(f"401 for url: {self.URL}")
        monkeypatch.setattr(llm_openrouter, "ask_openrouter_yesno", fails)
        llm_openrouter.is_relevant_via_openrouter(None, page)
        asyncio.run(llm_openrouter.is_relevant_via_openrouter_async(None, page))
        assert self._clean(capsys.readouterr().out).count(self.SHOWN) == 7

    def test_embedding_check_shows_no_credentials(self, fresh_db, monkeypatch, capsys):
        controller = fresh_db["controller"]
        monkeypatch.setattr(controller.settings, "embed_provider", "ollama", raising=False)
        monkeypatch.setattr(controller.settings, "embed_ollama_base_url", self.URL,
                            raising=False)
        controller.EmbeddingController.check(SimpleNamespace())
        assert f"Ollama base: {self.SHOWN}" in self._clean(capsys.readouterr().out)

    def test_an_error_nobody_catches(self, tmp_path):
        """The trace keeps its frames; its message loses the key."""
        script = tmp_path / "run.py"
        script.write_text(
            "import sys\n"
            "import mywi\n"
            "from mwi import cli\n"
            "def fails():\n"
            "    raise ValueError('401 for url: https://g.example/m?key=abcdef&b=1')\n"
            "cli.command_input = fails\n"
            "mywi.main()\n")
        done = subprocess.run(
            [sys.executable, str(script)], capture_output=True, text=True, timeout=120,
            env={**os.environ, "PYTHONPATH": str(ROOT), "MYWI_DATA_DIR": str(tmp_path)})
        assert done.returncode == 1
        assert "abcdef" not in done.stderr
        assert "in fails" in done.stderr
        assert done.stderr.endswith("ValueError: 401 for url: https://g.example/m?key=***&b=1\n")


class TestOnlyTheDisplay:
    def test_the_base_and_the_export_keep_the_address(self, fresh_db, monkeypatch, capsys):
        core, model = fresh_db["core"], fresh_db["model"]
        land = model.Land.create(name="l", description="d", lang="fr")
        core.add_expression(land, "https://x.org/a?token=t0k3n&id=1")
        stored = model.Expression.get()
        model.Expression.update(relevance=3, http_status="200", title="t").execute()
        assert core.export_land(land, "pagecsv", 1) == 1
        (written,) = glob.glob(os.path.join(str(fresh_db["data_dir"]), "export_land_l_*"))
        with open(written, encoding="utf-8", newline="") as file:
            (row,) = csv.DictReader(file)
        assert row["url"] == stored.url and "token=t0k3n" in stored.url
