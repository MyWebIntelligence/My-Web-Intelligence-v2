"""Write lock: a declared busy timeout, and lock failures reported apart.

The engine assumed it was the only writer of its SQLite file and nothing said
how long a write would wait for another one. The pragma set carried no
`busy_timeout`, so the effective delay was whatever the driver defaulted to,
and the suite only ever simulated a lock by mocking an exception: no test
held the write lock of the engine's file from a second connection.

Here the lock is real. A second, plain `sqlite3` connection takes it with
`BEGIN IMMEDIATE`; under WAL the engine can still read, and its first write
waits for the busy timeout and then fails with "database is locked".

Timing bounds are wide on purpose (0.15 s to 2 s around a 200 ms timeout) and
every hand-over between two connections goes through an `Event`.
"""
import contextlib
import sqlite3
import sys
import threading
import time
from datetime import datetime

import pytest
from peewee import IntegrityError, OperationalError

from mwi import normalize_pipeline

SHORT_TIMEOUT_MS = 200

PAGE_HTML = """<!DOCTYPE html><html lang="fr"><head>
<title>Une page avec une image</title></head><body><article>
<p>Premier paragraphe de prose, assez long pour que l extraction le retienne
comme du contenu principal et non comme du gabarit de navigation.</p>
<p><img src="/img/photo.jpg" alt="photo"> Second paragraphe, encore de la
prose pour depasser confortablement le seuil des cent caracteres exige avant
d accepter une extraction locale.</p>
</article></body></html>"""

# PAGE_HTML with a link in the body text.
LINKED_PAGE_HTML = PAGE_HTML.replace(
    "</article>",
    '<p>Un troisieme paragraphe cite <a href="https://autre-site.example/article">'
    'un article d un autre site</a> au fil du texte.</p></article>')


@contextlib.contextmanager
def _write_lock(path):
    """Hold the write lock from a second connection for the `with` body."""
    other = sqlite3.connect(path, isolation_level=None)
    try:
        other.execute("BEGIN IMMEDIATE")
        try:
            yield other
        finally:
            other.execute("ROLLBACK")
    finally:
        other.close()


@pytest.fixture()
def short_timeout_db(fresh_db):
    """`fresh_db` reopened with a 200 ms busy timeout, restored afterwards."""
    model = fresh_db["model"]
    path = model.DB.database
    model.DB.close()
    model.DB.init(path, pragmas=dict(model.SQLITE_PRAGMAS,
                                     busy_timeout=SHORT_TIMEOUT_MS))
    yield fresh_db
    if not model.DB.is_closed():
        model.DB.close()
    model.DB.init(path, pragmas=model.SQLITE_PRAGMAS)


@pytest.fixture()
def dedup_rules(monkeypatch):
    """force_https + strip_www + strip, the collision configuration of
    tests/test_38_normalize_pipeline.py."""
    from mwi import url_normalizer
    monkeypatch.setattr(url_normalizer.settings, 'url_normalization',
                        {'force_https': True, 'strip_www': True,
                         'trailing_slash': 'strip'}, raising=False)


def _page(model, name, **fields):
    """A land holding one expression; returns (land, expression)."""
    land = model.Land.create(name=name, description="t", lang="fr")
    domain = model.Domain.create(name="%s.example" % name.replace("_", "-"))
    expr = model.Expression.create(
        land=land, domain=domain, url="https://%s/page" % domain.name,
        depth=0, **fields)
    return land, expr


def _crawl(env, name):
    return env["controller"].LandController.crawl(
        env["core"].Namespace(name=name, limit=0, http=None, depth=None))


def _consolidate_args(core, name):
    return core.Namespace(name=name, limit=0, depth=None, minrel=0)


def _serve(core, monkeypatch, html):
    """Make the crawl fetch `html` without touching the network."""
    from mwi.fetcher import FetchResult

    async def fake_fetch(url, session=None, **kwargs):
        return FetchResult(url=url, status_code='200', html=html,
                           method_used='aiohttp')

    monkeypatch.setattr(core, "fetch_html", fake_fetch)


def _saving_worker():
    """Double of the crawl worker that writes like the real one: soft
    signature and one save(), as in tests/test_41_batch_pagination.py."""
    async def worker(expr, dictionary, session, **kwargs):
        expr.fetched_at = datetime.now()
        expr.http_status = '200'
        expr.save()
        return 1
    return worker


class _Element:
    async def get_attribute(self, name):
        return "https://cdn.example/dynamic.jpg" if name == 'src' else None


class _OneImagePage:
    """Playwright page stub: one <img> once the scripts have run."""

    async def goto(self, url, **kwargs):
        return None

    async def wait_for_load_state(self, *args, **kwargs):
        return None

    async def wait_for_timeout(self, *args):
        return None

    async def query_selector_all(self, selector):
        return [_Element()] if selector == 'img[src]' else []


class _Pool:
    """Stand-in for the shared BrowserPool."""

    @contextlib.asynccontextmanager
    async def page(self):
        yield _OneImagePage()

    async def shutdown(self):
        return None


class TestBusyTimeout:

    def test_timeout_is_declared_and_effective(self, fresh_db):
        model = fresh_db["model"]

        effective = model.DB.execute_sql("PRAGMA busy_timeout").fetchone()[0]

        assert "busy_timeout" in model.SQLITE_PRAGMAS, (
            "no busy_timeout in SQLITE_PRAGMAS; the connection waits "
            "%s ms by default" % effective)
        assert effective == model.SQLITE_PRAGMAS["busy_timeout"]
        assert effective > 0
        # The delay that both READMEs and the changelog announce.
        assert effective == 5000

    def test_switch_database_applies_it(self, fresh_db, tmp_path, monkeypatch):
        """--db reopens the file under the same set. Read back with a value
        that is not the driver default, or a declared timeout could not be
        told from an inherited one."""
        cli = fresh_db["cli"]
        model = fresh_db["model"]
        assert "busy_timeout" in model.SQLITE_PRAGMAS
        monkeypatch.setitem(model.SQLITE_PRAGMAS, "busy_timeout", 1234)
        other = tmp_path / "other.db"
        other.write_bytes(b"")

        cli._switch_database(str(other))
        try:
            effective = model.DB.execute_sql(
                "PRAGMA busy_timeout").fetchone()[0]
        finally:
            model.DB.close()

        assert effective == 1234

    def test_a_held_lock_raises_after_the_timeout(self, short_timeout_db):
        model = short_timeout_db["model"]

        with _write_lock(model.DB.database):
            started = time.monotonic()
            with pytest.raises(OperationalError, match="locked"):
                model.Domain.create(name="held.example")
            waited = time.monotonic() - started

        assert 0.15 <= waited <= 2.0, waited
        assert model.Domain.select().count() == 0

    def test_a_short_lock_is_waited_out(self, fresh_db):
        """A lock shorter than the timeout costs a wait, not a failure."""
        model = fresh_db["model"]
        path = model.DB.database
        held, writing, errors = threading.Event(), threading.Event(), []

        def hold():
            try:
                with _write_lock(path):
                    held.set()
                    writing.wait(5)
                    # A timed hold, not a hand-over: nobody sets this event.
                    threading.Event().wait(0.3)
            except Exception as exc:
                errors.append(exc)
                held.set()

        holder = threading.Thread(target=hold)
        holder.start()
        try:
            assert held.wait(5), "the second connection never took the lock"
            started = time.monotonic()
            writing.set()
            model.Domain.create(name="waited.example")
            waited = time.monotonic() - started
        finally:
            writing.set()
            holder.join(5)

        assert errors == []
        assert 0.15 <= waited <= 2.0, waited
        assert model.Domain.select().where(
            model.Domain.name == "waited.example").count() == 1


class TestClosingOptimize:
    """`cli.call` closes every command on `PRAGMA optimize`. Under a lock
    held by another writer it waited the whole busy timeout a second time,
    after the command had paid it on its own writes, and then gave up."""

    OPTIMIZE_TIMEOUT_MS = 1000

    def test_a_held_lock_costs_no_second_delay(self, fresh_db, capsys):
        model, cli = fresh_db["model"], fresh_db["cli"]
        path = model.DB.database
        model.DB.close()
        model.DB.init(path, pragmas=dict(
            model.SQLITE_PRAGMAS, busy_timeout=self.OPTIMIZE_TIMEOUT_MS))
        try:
            # Tables this connection has queried, without statistics: the
            # ones `PRAGMA optimize` analyses, under the write lock.
            land, first = _page(model, "lock_optimize")
            for i in range(30):
                model.Expression.create(
                    land=land, domain=first.domain, depth=0,
                    url="https://lock-optimize.example/%d" % i)
            assert model.Expression.select().where(
                model.Expression.land == land).count() == 31
            capsys.readouterr()

            with _write_lock(path):
                started = time.monotonic()
                cli._refresh_planner_statistics()
                waited = time.monotonic() - started
            delay = model.DB.execute_sql("PRAGMA busy_timeout").fetchone()[0]
        finally:
            if not model.DB.is_closed():
                model.DB.close()
            model.DB.init(path, pragmas=model.SQLITE_PRAGMAS)

        assert capsys.readouterr().out.splitlines() == [
            "PRAGMA optimize skipped (database is locked)"]
        assert waited < self.OPTIMIZE_TIMEOUT_MS / 1000 / 2, waited
        # The connection keeps its delay for whatever runs after.
        assert delay == self.OPTIMIZE_TIMEOUT_MS


class TestLockErrors:
    """A write lost to a lock was one more page error and the command still
    reported success. It is now counted apart, printed after the unchanged
    summary, and the command fails (controller code 0, process exit 1)."""

    def test_is_lock_error_recognises_only_lock_failures(self,
                                                         short_timeout_db):
        model = short_timeout_db["model"]

        with _write_lock(model.DB.database):
            with pytest.raises(OperationalError) as caught:
                model.Domain.create(name="real.example")

        assert model.is_lock_error(caught.value) is True
        assert model.is_lock_error(
            OperationalError("database table is locked")) is True
        assert model.is_lock_error(
            OperationalError("no such table: land")) is False
        assert model.is_lock_error(
            IntegrityError("UNIQUE constraint failed: land.name")) is False
        assert model.is_lock_error(
            RuntimeError("database is locked")) is False

    def test_crawl_reports_and_fails(self, short_timeout_db, monkeypatch,
                                     capsys):
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        _land, expr = _page(m, "lock_crawl")
        monkeypatch.setattr(core, "crawl_expression_with_media_analysis",
                            _saving_worker())

        with _write_lock(m.DB.database):
            ret = _crawl(short_timeout_db, "lock_crawl")

        out = capsys.readouterr().out
        assert "0 expressions processed (1 errors)" in out
        assert "Lock errors (database is locked): 1" in out
        assert (out.index("0 expressions processed (1 errors)")
                < out.index("Lock errors (database is locked): 1"))
        assert ret == 0
        assert m.Expression.get_by_id(expr.id).fetched_at is None

    def test_consolidate_reports_and_fails(self, short_timeout_db, capsys):
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        controller = short_timeout_db["controller"]
        _page(m, "lock_consolidate", readable_at=datetime.now(), relevance=4,
              readable="Un paragraphe sans lien, extrait avant le verrou.")

        with _write_lock(m.DB.database):
            ret = controller.LandController.consolidate(
                _consolidate_args(core, "lock_consolidate"))

        out = capsys.readouterr().out
        assert "0 expressions consolidated (1 errors, minrel=0)" in out
        assert "Lock errors (database is locked): 1" in out
        assert (out.index("0 expressions consolidated (1 errors, minrel=0)")
                < out.index("Lock errors (database is locked): 1"))
        assert ret == 0

    def test_readable_reports_and_fails(self, short_timeout_db, monkeypatch,
                                        capsys):
        """The readable pipeline counted the lost write as one more page
        error and the command still succeeded. The lock is held around the
        writes of one page of two: the other one goes through, so the
        failure is the lock's alone, not that of a run without success."""
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        controller = short_timeout_db["controller"]
        land, locked = _page(m, "lock_readable", fetched_at=datetime.now(),
                             http_status="200")
        other = m.Expression.create(
            land=land, domain=locked.domain, depth=0,
            url="https://lock-readable.example/other",
            fetched_at=datetime.now(), http_status="200")
        from mwi.readable_pipeline import MercuryReadablePipeline, MercuryResult

        async def extract(self, url):
            return MercuryResult(title="Un titre", markdown="Un texte lisible.")

        real_apply = MercuryReadablePipeline._apply_updates

        async def apply_under_lock(self, expression, update, dictionary):
            if expression.id != locked.id:
                return await real_apply(self, expression, update, dictionary)
            with _write_lock(m.DB.database):
                return await real_apply(self, expression, update, dictionary)

        monkeypatch.setattr(MercuryReadablePipeline, "_extract_with_mercury",
                            extract)
        monkeypatch.setattr(MercuryReadablePipeline, "_apply_updates",
                            apply_under_lock)

        ret = controller.LandController.readable(core.Namespace(
            name="lock_readable", limit=0, depth=None, merge="smart_merge",
            llm="false"))

        out = capsys.readouterr().out
        assert "1 expressions processed (1 errors)" in out
        assert "Lock errors (database is locked): 1" in out
        assert (out.index("1 expressions processed (1 errors)")
                < out.index("Lock errors (database is locked): 1"))
        assert ret == 0
        assert m.Expression.get_by_id(locked.id).readable_at is None
        assert m.Expression.get_by_id(other.id).readable_at is not None

    def test_normalize_reports_and_fails(self, short_timeout_db, dedup_rules,
                                         capsys):
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        controller = short_timeout_db["controller"]
        land = m.Land.create(name="lock_normalize", description="t", lang="fr")
        domain = m.Domain.create(name="a.eu")
        expr = m.Expression.create(land=land, domain=domain, depth=0,
                                   url="http://www.a.eu/solo")

        with _write_lock(m.DB.database):
            ret = controller.LandController.normalize(
                core.Namespace(name="lock_normalize"))

        out = capsys.readouterr().out
        assert "renamed: 0, merged: 0" in out
        assert "Skipped (errors / disappeared): 1" in out
        assert "Lock errors (database is locked): 1" in out
        # After the last line of the summary, not only after its first.
        assert (out.index("Skipped (errors / disappeared): 1")
                < out.index("Lock errors (database is locked): 1"))
        assert ret == 0
        assert m.Expression.get_by_id(expr.id).url == "http://www.a.eu/solo"

    def test_normalize_merge_reports_and_fails(self, short_timeout_db,
                                               dedup_rules, capsys):
        """The destructive half of the command: a merge lost to the lock is
        neither done nor announced as done, and the duplicate is still
        there."""
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        controller = short_timeout_db["controller"]
        land = m.Land.create(name="lock_merge", description="t", lang="fr")
        domain = m.Domain.create(name="a.eu")
        _canonical, duplicate = [
            m.Expression.create(land=land, domain=domain, url=url, depth=0)
            for url in ("https://a.eu/p", "http://www.a.eu/p")]

        with _write_lock(m.DB.database):
            ret = controller.LandController.normalize(
                core.Namespace(name="lock_merge"))

        out = capsys.readouterr().out
        assert "renamed: 0, merged: 0" in out
        assert "Skipped (errors / disappeared): 1" in out
        assert "Lock errors (database is locked): 1" in out
        assert ret == 0
        assert m.Expression.get_or_none(
            m.Expression.id == duplicate.id) is not None

    def test_normalize_counts_every_lock_failure(self, short_timeout_db,
                                                 dedup_rules, capsys):
        """N is a number of lock failures, not 0 or 1. A merge whose edge
        collides with an edge of the canonical row meets the lock twice: the
        absorption of the edge metadata swallows the first failure, the
        merge stops on the second."""
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        controller = short_timeout_db["controller"]
        land = m.Land.create(name="lock_twice", description="t", lang="fr")
        domain = m.Domain.create(name="a.eu")
        canonical, duplicate, citing = [
            m.Expression.create(land=land, domain=domain, url=url, depth=0)
            for url in ("https://a.eu/p", "http://www.a.eu/p",
                        "https://a.eu/s")]
        m.ExpressionLink.create(source=citing, target=canonical)
        m.ExpressionLink.create(source=citing, target=duplicate,
                                context="le contexte du doublon")

        with _write_lock(m.DB.database):
            ret = controller.LandController.normalize(
                core.Namespace(name="lock_twice"))

        out = capsys.readouterr().out
        assert "link metadata absorption skipped: database is locked" in out
        assert "renamed: 0, merged: 0" in out
        assert "Skipped (errors / disappeared): 1" in out
        assert "Lock errors (database is locked): 2" in out
        assert (out.index("Skipped (errors / disappeared): 1")
                < out.index("Lock errors (database is locked): 2"))
        assert ret == 0
        assert sorted((link.source_id, link.target_id)
                      for link in m.ExpressionLink.select()) == sorted(
            [(citing.id, canonical.id), (citing.id, duplicate.id)])

    def test_main_exits_one_with_a_lock_line(self, short_timeout_db,
                                             monkeypatch, capsys):
        """Through the real entry point. `--db` reopens the file under
        model.SQLITE_PRAGMAS, so the short delay is set there: a timeout
        given to DB.init would be discarded by the switch."""
        import mywi
        m = short_timeout_db["model"]
        _page(m, "lock_main", readable_at=datetime.now(), relevance=4,
              readable="Un paragraphe sans lien, extrait avant le verrou.")
        path = m.DB.database

        with monkeypatch.context() as patched:
            patched.setitem(m.SQLITE_PRAGMAS, "busy_timeout", SHORT_TIMEOUT_MS)
            patched.setattr(sys, "argv", ["mywi.py", "land", "consolidate",
                                          "--name=lock_main", "--db", path])
            with _write_lock(path):
                code = mywi.main()

        out = capsys.readouterr().out
        assert "Lock errors (database is locked): 1" in out
        assert code == 1

    def test_a_page_error_is_not_a_lock_error(self, fresh_db, monkeypatch,
                                              capsys):
        """An extraction failure stays a page error, whatever its wording:
        the command keeps its success code and prints no lock line. A second
        page goes through, since a run where every page fails is a failure
        of its own."""
        m, core = fresh_db["model"], fresh_db["core"]
        land, failing = _page(m, "page_error")
        m.Expression.create(land=land, domain=failing.domain, depth=0,
                            url="https://page-error.example/other")
        saving_worker = _saving_worker()

        async def failing_worker(expr, dictionary, session, **kwargs):
            if expr.id == failing.id:
                raise RuntimeError("extraction failed: content locked by a wall")
            return await saving_worker(expr, dictionary, session, **kwargs)

        monkeypatch.setattr(core, "crawl_expression_with_media_analysis",
                            failing_worker)

        ret = _crawl(fresh_db, "page_error")

        out = capsys.readouterr().out
        assert "1 expressions processed (1 errors)" in out
        assert "Lock errors" not in out
        assert ret == 1

    def test_a_normalize_failure_is_not_a_lock_error(self, fresh_db,
                                                     dedup_rules,
                                                     monkeypatch, capsys):
        """The same guard for `land normalize`: a rename that fails for
        another reason is skipped, whatever its wording, and the command
        keeps its success code. A second rename goes through, since a run
        where every change fails is a failure of its own."""
        m, core = fresh_db["model"], fresh_db["core"]
        controller = fresh_db["controller"]
        land = m.Land.create(name="plain_failure", description="t", lang="fr")
        domain = m.Domain.create(name="a.eu")
        solo = m.Expression.create(land=land, domain=domain, depth=0,
                                   url="http://www.a.eu/solo")
        m.Expression.create(land=land, domain=domain, depth=0,
                            url="http://www.a.eu/other")
        real_rename = normalize_pipeline._rename_one

        def failing_rename(expr, new_url, reset_status):
            if expr.id == solo.id:
                raise RuntimeError("rename refused: row locked by a rule")
            return real_rename(expr, new_url, reset_status)

        monkeypatch.setattr(normalize_pipeline, "_rename_one", failing_rename)

        ret = controller.LandController.normalize(
            core.Namespace(name="plain_failure"))

        out = capsys.readouterr().out
        assert "renamed: 1, merged: 0" in out
        assert "Skipped (errors / disappeared): 1" in out
        assert "Lock errors" not in out
        assert ret == 1


class TestSwallowedLockErrors:
    """Three helpers catch every exception and carry on. A lock that hits
    them, then lets go, leaves a page counted as processed with a row
    missing: the lock is reported all the same. The lock is held around the
    helper only, so nothing else fails."""

    def test_a_lock_swallowed_by_media_extraction_is_reported(
            self, short_timeout_db, monkeypatch, capsys):
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        _page(m, "lock_media")
        _serve(core, monkeypatch, PAGE_HTML)
        real_create, raised = m.Media.create, []

        def create_under_lock(**fields):
            """Wherever the content extraction writes its media row."""
            with _write_lock(m.DB.database):
                try:
                    return real_create(**fields)
                except OperationalError as exc:
                    raised.append(exc)
                    raise

        monkeypatch.setattr(m.Media, "create", create_under_lock)

        ret = _crawl(short_timeout_db, "lock_media")

        out = capsys.readouterr().out
        assert len(raised) == 1, "the media row never met the lock"
        assert "1 expressions processed (0 errors)" in out
        assert "Lock errors (database is locked): 1" in out
        assert ret == 0

    def test_a_lock_on_the_media_rows_keeps_the_text_and_the_links(
            self, short_timeout_db, monkeypatch, capsys):
        """The text and the links of the page are retained before its media
        rows are written: the lock costs the page those rows alone. The page
        used to be stored without its text, and the next `land crawl` skips
        a page it has fetched."""
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        land, expr = _page(m, "lock_media_text")
        short_timeout_db["controller"].LandController.addterm(
            core.Namespace(land="lock_media_text", terms="paragraphe"))
        _serve(core, monkeypatch, LINKED_PAGE_HTML)
        real_create = m.Media.create

        def create_under_lock(**fields):
            with _write_lock(m.DB.database):
                return real_create(**fields)

        monkeypatch.setattr(m.Media, "create", create_under_lock)

        ret = _crawl(short_timeout_db, "lock_media_text")

        out = capsys.readouterr().out
        assert "1 expressions processed (0 errors)" in out
        assert "Lock errors (database is locked): 1" in out
        assert ("Media or link extraction failed for "
                "https://lock-media-text.example/page, readable text kept: "
                "database is locked") in out
        assert "Trafilatura failed" not in out
        # The media rows are written in the save of the page, after its
        # protection check (C4d, K6): the extraction succeeded before them.
        assert (out.index("Trafilatura succeeded")
                < out.index("Media or link extraction failed"))
        assert ret == 0
        stored = m.Expression.get_by_id(expr.id)
        assert "Premier paragraphe" in (stored.readable or ""), out
        assert stored.relevance > 0
        assert stored.relevance == core.expression_relevance(
            core.get_land_dictionary(land), stored)
        assert m.ExpressionLink.select().where(
            m.ExpressionLink.source == expr.id).count() == 1
        assert m.Media.select().where(m.Media.expression == expr.id).count() == 0

        # The remedy the troubleshooting section gives: land consolidate
        # writes back the media rows that the readable text references.
        monkeypatch.setattr(m.Media, "create", real_create)
        assert short_timeout_db["controller"].LandController.consolidate(
            _consolidate_args(core, "lock_media_text")) == 1
        assert [str(media.url) for media in m.Media.select().where(
            m.Media.expression == expr.id)] == [
            "https://lock-media-text.example/img/photo.jpg"]

    def test_a_lock_swallowed_by_dynamic_media_is_reported(
            self, short_timeout_db, monkeypatch, capsys):
        from mwi.browser_pool import BrowserPool
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        _page(m, "lock_dynamic")
        _serve(core, monkeypatch, PAGE_HTML)
        monkeypatch.setattr(core.settings, "dynamic_media_extraction", True,
                            raising=False)
        monkeypatch.setattr(core, "PLAYWRIGHT_AVAILABLE", True)
        monkeypatch.setattr("mwi.browser_pool.PLAYWRIGHT_AVAILABLE", True)
        monkeypatch.setattr(BrowserPool, "_instance", _Pool())
        monkeypatch.setattr(core, "expression_relevance",
                            lambda dictionary, expression: 1)
        real_extract = core.extract_dynamic_medias

        async def extract_under_lock(url, expression):
            with _write_lock(m.DB.database):
                return await real_extract(url, expression)

        monkeypatch.setattr(core, "extract_dynamic_medias", extract_under_lock)

        ret = _crawl(short_timeout_db, "lock_dynamic")

        out = capsys.readouterr().out
        assert ("Error during dynamic media extraction for "
                "https://lock-dynamic.example/page: database is locked") in out
        assert "1 expressions processed (0 errors)" in out
        assert "Lock errors (database is locked): 1" in out
        assert ret == 0

    @pytest.mark.parametrize('direction', ['incoming', 'outgoing'])
    def test_a_lock_swallowed_by_link_absorption_is_reported(
            self, short_timeout_db, dedup_rules, monkeypatch, capsys,
            direction):
        """A merge absorbs a colliding edge at two places: the edges that
        point at the duplicate, then the edges that leave it."""
        m, core = short_timeout_db["model"], short_timeout_db["core"]
        controller = short_timeout_db["controller"]
        land = m.Land.create(name="lock_absorb", description="t", lang="fr")
        domain = m.Domain.create(name="a.eu")
        canonical, duplicate, other = [
            m.Expression.create(land=land, domain=domain, url=url, depth=0)
            for url in ("https://a.eu/p", "http://www.a.eu/p",
                        "https://a.eu/s")]
        if direction == 'incoming':
            m.ExpressionLink.create(source=other, target=canonical)
            m.ExpressionLink.create(source=other, target=duplicate,
                                    context="le contexte du doublon")
            surviving = (other.id, canonical.id)
        else:
            m.ExpressionLink.create(source=canonical, target=other)
            m.ExpressionLink.create(source=duplicate, target=other,
                                    context="le contexte du doublon")
            surviving = (canonical.id, other.id)
        real_absorb = normalize_pipeline._absorb_link

        def absorb_under_lock(*args, **kwargs):
            with _write_lock(m.DB.database):
                return real_absorb(*args, **kwargs)

        monkeypatch.setattr(normalize_pipeline, "_absorb_link",
                            absorb_under_lock)

        ret = controller.LandController.normalize(
            core.Namespace(name="lock_absorb"))

        out = capsys.readouterr().out
        assert "link metadata absorption skipped: database is locked" in out
        assert "renamed: 0, merged: 1" in out
        assert "Lock errors (database is locked): 1" in out
        assert ret == 0
        assert m.Expression.get_or_none(
            m.Expression.id == duplicate.id) is None
        assert [(link.source_id, link.target_id)
                for link in m.ExpressionLink.select()] == [surviving]
