"""Security guards of fetching, installation and outputs."""

import asyncio
import gzip
import stat
import sys
from pathlib import Path
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from mwi import core, fetcher
from mwi.fetcher import (
    AiohttpStrategy, ArchiveOrgStrategy, CurlCffiStrategy, _ArchiveOrgBreaker)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


def fetch_page(handler, strategy=AiohttpStrategy):
    """What a strategy makes of a page served by a real server."""
    async def run():
        app = web.Application()
        app.router.add_get("/p", handler)
        async with TestServer(app) as server, aiohttp.ClientSession() as session:
            reader = strategy(session) if strategy is AiohttpStrategy else strategy()
            return await reader.fetch(str(server.make_url("/p")))
    return asyncio.run(run())


@pytest.mark.parametrize("strategy", [AiohttpStrategy, CurlCffiStrategy])
class TestPageSizeLimit:
    """A page is third-party content: its size is bounded while it is read."""

    @pytest.fixture(autouse=True)
    def the_server_is_public(self, monkeypatch):
        """It listens on 127.0.0.1, which the second strategy does not read."""
        monkeypatch.setattr(fetcher.local_network, "is_local_address",
                            lambda address: address != "127.0.0.1")

    def test_a_small_compressed_page_that_grows(self, strategy):
        packed = gzip.compress(b"x" * (fetcher.MAX_PAGE_BYTES + 1))
        assert len(packed) < 100_000

        async def handler(_request):
            return web.Response(body=packed, headers={
                "Content-Encoding": "gzip", "Content-Type": "text/html"})

        result = fetch_page(handler, strategy)
        assert result.html is None
        assert "bytes" in result.error
        # Not a code that sends the page to a heavier strategy, unbounded.
        assert result.status_code == "200"
        assert result.status_code not in fetcher.DEFAULT_RETRY_STATUS_CODES

    def test_a_page_whose_size_is_not_announced(self, strategy):
        sent = []

        async def handler(request):
            response = web.StreamResponse(headers={"Content-Type": "text/html"})
            response.enable_chunked_encoding()
            await response.prepare(request)
            for _ in range(200):
                await response.write(b"x" * 1_000_000)
                sent.append(1)
            return response

        assert fetch_page(handler, strategy).html is None
        assert len(sent) < 100

    def test_a_page_at_the_limit_is_kept_whole(self, strategy):
        async def handler(_request):
            return web.Response(body=b"x" * fetcher.MAX_PAGE_BYTES, content_type="text/html")

        assert len(fetch_page(handler, strategy).html) == fetcher.MAX_PAGE_BYTES

    @pytest.mark.parametrize("content_type, body, text", [
        ("text/html; charset=iso-8859-1", "été".encode("latin-1"), "été"),
        ("text/html; charset=utf-8", "été".encode(), "été"),
        ("text/html", "été".encode(), "été"),
        ("text/html; charset=no-such-charset", "été".encode(), "été"),
        ("text/html; charset=windows-1251", "лето".encode("cp1251"), "лето"),
        # Codecs of Python, no charset of the web. Decoding punycode takes a
        # time that grows with the square of the size: hours for 20 MB.
        ("text/html; charset=punycode", "été-abc".encode(), "été-abc"),
        ("text/html; charset=unicode_escape", b"a\\u0041", "a\\u0041"),
        ("text/html; charset=zlib", "été".encode(), "été"),
    ])
    def test_the_text_is_decoded(self, strategy, content_type, body, text):
        async def handler(_request):
            return web.Response(body=body, headers={"Content-Type": content_type})

        assert fetch_page(handler, strategy).html == text


class TestArchiveOrgAddress:
    def test_the_address_is_encoded_and_asked_over_https(self):
        """Unencoded, `&page=2` became a parameter of archive.org, which
        answered with the snapshot of another page."""
        _ArchiveOrgBreaker.reset()
        asked = []

        def get(address, **kwargs):
            asked.append(address)
            raise OSError("no network in the tests")

        with patch("mwi.fetcher.requests.get", get):
            asyncio.run(ArchiveOrgStrategy().fetch("https://x.org/a?id=1&page=2#b"))
        assert asked == ["https://archive.org/wayback/available"
                         "?url=https%3A%2F%2Fx.org%2Fa%3Fid%3D1%26page%3D2"]


class TestEmbeddingResetName:
    def test_an_empty_name_deletes_nothing(self, fresh_db, capsys):
        """`--name=""`, from an empty shell variable, deleted every land."""
        controller, model = fresh_db["controller"], fresh_db["model"]
        land = model.Land.create(name="l", description="d")
        domain = model.Domain.create(name="x.org")
        page = model.Expression.create(land=land, domain=domain, url="https://x.org/1")
        model.Paragraph.create(expression=page, domain=domain, para_index=0, text="t", text_hash="h")
        ret = controller.EmbeddingController.reset(core.Namespace(name="", force=True))
        assert ret == 0
        assert model.Paragraph.select().count() == 1
        assert "--name" in capsys.readouterr().out


def test_the_backup_of_a_settings_file_is_readable_by_its_owner_only(tmp_path):
    """The copy made before a new `.env` is written holds the same keys."""
    import install_utils
    out = tmp_path / ".env"
    out.write_text("KEY=1")
    out.chmod(0o644)
    backup = Path(install_utils.backup_file(str(out)))
    assert backup.read_text() == "KEY=1"
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600


def test_the_env_file_is_readable_by_its_owner_only(tmp_path):
    """It holds the API keys, and used to be readable by every local account."""
    import importlib.util
    path = Path(__file__).resolve().parents[1] / "scripts" / "install-docker-compose.py"
    spec = importlib.util.spec_from_file_location("install_docker_compose", path)
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    out = tmp_path / ".env"
    out.write_text("old")
    out.chmod(0o644)
    installer.write_env_file({}, str(out))
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_the_settings_file_is_readable_by_its_owner_only(tmp_path):
    """The installers write the keys typed in it, as in the `.env`."""
    import install_utils
    out = tmp_path / "settings.py"
    for _ in ("created", "replaced"):
        install_utils.write_settings({"serpapi_api_key": "k"}, str(out))
        assert stat.S_IMODE(out.stat().st_mode) == 0o600
        out.chmod(0o644)
    assert "serpapi_api_key" in out.read_text()


class TestAddurlFromAFile:
    def test_a_line_that_is_no_address_is_not_printed(self, fresh_db, tmp_path, capsys):
        """`--path` given a file of keys printed each of its lines."""
        controller, model = fresh_db["controller"], fresh_db["model"]
        model.Land.create(name="l", description="d")
        given = tmp_path / "f.txt"
        given.write_text("API_KEY=FAKE-1\n\nhttps://x.org/a.pdf\nwww.x.org/FAKE-2\n")
        capsys.readouterr()
        controller.LandController.addurl(
            core.Namespace(land="l", urls=None, path=str(given)))
        out = capsys.readouterr().out
        assert "FAKE" not in out
        assert "Refused line 1: not an http(s) address" in out
        assert "Refused line 4: not an http(s) address" in out
        assert "Refused URL: https://x.org/a.pdf (not crawlable)" in out
        assert "0 URLs already in land l, 3 refused" in out

    def test_an_address_typed_by_hand_is_still_named(self, fresh_db, capsys):
        controller, model = fresh_db["controller"], fresh_db["model"]
        model.Land.create(name="l", description="d")
        controller.LandController.addurl(
            core.Namespace(land="l", urls="www.x.org", path=None))
        assert "Refused URL: www.x.org (not crawlable)" in capsys.readouterr().out


class TestOutputFiles:
    """`--mapping-out`, `--report` and `--manifest` write a new file."""

    @pytest.mark.parametrize("option, verb", [
        ("mapping_out", "normalize"), ("report", "resolution"), ("manifest", "linkdraw")])
    def test_a_file_already_there_is_kept(self, fresh_db, capsys, option, verb):
        """`--mapping-out=mwi.db` left a base of 44 bytes."""
        from mwi import cli
        model = fresh_db["model"]
        model.Land.create(name="l", description="d")
        base = model.DB.database
        before = Path(base).read_bytes()[:15]
        ret = cli.dispatch(core.Namespace(
            object="land", verb=verb, name="l", dry_run="TRUE", limit=1, **{option: base}))
        assert ret == 0
        assert "already exists" in capsys.readouterr().out
        assert Path(base).read_bytes()[:15] == before
        assert model.Land.select().count() == 1

    def test_a_link_to_nowhere_is_not_followed(self, fresh_db, tmp_path):
        from mwi import cli
        fresh_db["model"].Land.create(name="l", description="d")
        link = tmp_path / "report.csv"
        link.symlink_to(tmp_path / "elsewhere.csv")
        assert cli.dispatch(core.Namespace(
            object="land", verb="resolution", name="l", limit=1, report=str(link))) == 0
        assert not (tmp_path / "elsewhere.csv").exists()

    def test_a_new_file_is_written(self, fresh_db, tmp_path):
        from mwi import cli
        fresh_db["model"].Land.create(name="l", description="d")
        out = tmp_path / "map.csv"
        cli.dispatch(core.Namespace(
            object="land", verb="normalize", name="l", dry_run="TRUE", mapping_out=str(out)))
        assert out.read_text().startswith("\"old_id\"")
