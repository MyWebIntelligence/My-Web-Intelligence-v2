"""What the command line refuses, and how it says so: the name of a new land,
a file it cannot read, a database of another program, a merge nobody reviewed.
"""
import os
import re
import sqlite3
import subprocess
import sys
from types import SimpleNamespace

import peewee
import pytest

from mwi import normalize_pipeline
from tests.test_38_normalize_pipeline import _land_with_variants, dedup_rules  # noqa: F401
from tests.test_45_exit_code import REPO_ROOT, _run_mywi
from tests.test_56_write_lock import _write_lock, short_timeout_db  # noqa: F401


def _db_path(env):
    return os.path.join(str(env["data_dir"]), "mwi.db")


class TestNameOfANewLand:
    """The name goes into file names and into one-line messages."""

    @pytest.mark.parametrize("name", [
        "", "   ", "a/b", "../outside", "a\\b", "a\nb", "a\x00b", "a\x7fb",
        "a\x85b", "a\u2028b", "a\udcffb", ".hidden", "x" * 121,
    ])
    def test_a_name_out_of_the_rule_creates_nothing(self, fresh_db, capsys, name):
        model, core = fresh_db["model"], fresh_db["core"]
        capsys.readouterr()

        ret = fresh_db["controller"].LandController.create(
            core.Namespace(name=name, desc="d", lang=["fr"]))

        out = capsys.readouterr().out
        assert ret == 0
        assert out.startswith("Land name refused: ") and out.count("\n") == 1
        assert model.Land.select().count() == 0

    @pytest.mark.parametrize("name", [
        "a", "Gilets jaunes", "Élections 2027", "l'eau", "v1.2", "a_b-c",
        "سترات صفراء", "x" * 120,
    ])
    def test_an_ordinary_name_is_kept_as_it_is(self, fresh_db, name):
        model, core = fresh_db["model"], fresh_db["core"]

        assert fresh_db["controller"].LandController.create(
            core.Namespace(name=name, desc="d", lang=["fr"])) == 1

        assert [land.name for land in model.Land.select()] == [name]

    def test_a_land_already_there_keeps_its_name(self, fresh_db, capsys):
        """The rule is asked at creation only."""
        model, core = fresh_db["model"], fresh_db["core"]
        lands = fresh_db["controller"].LandController
        name = ".old " + "x" * 120
        land = model.Land.create(name=name, description="d", lang="fr")
        domain = model.Domain.create(name="a.eu")
        model.Expression.create(land=land, domain=domain, url="https://a.eu/p",
                                depth=0, relevance=1, fetched_at="2026-01-01")

        assert lands.list(core.Namespace(name=name)) == 1
        assert name in capsys.readouterr().out
        assert lands.export(core.Namespace(name=name, type="pagecsv", minrel=0)) == 1


class TestPathThatCannotBeRead:

    @pytest.mark.parametrize("kind", ["absent", "folder", "binary", "forbidden"])
    def test_one_line_and_nothing_added(self, fresh_db, tmp_path, capsys, kind):
        model, core = fresh_db["model"], fresh_db["core"]
        model.Land.create(name="l", description="d")
        path = tmp_path / "urls.txt"
        if kind == "folder":
            path.mkdir()
        elif kind == "binary":
            path.write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")
        elif kind == "forbidden":
            path.write_text("https://a.eu/p\n")
            path.chmod(0)
            if os.access(path, os.R_OK):
                pytest.skip("this account reads every file")
        capsys.readouterr()

        ret = fresh_db["controller"].LandController.addurl(
            core.Namespace(land="l", urls="https://a.eu/typed", path=str(path)))

        captured = capsys.readouterr()
        assert ret == 0
        assert captured.err.startswith("--path: cannot read the file (")
        assert captured.err.count("\n") == 1
        assert model.Expression.select().count() == 0

    @pytest.mark.parametrize("line", ["9" * 5000, "9" * 19], ids=["5000 digits", "19 digits"])
    def test_a_number_no_page_can_have(self, tmp_path, capsys, line):
        """The other files of --path hold numbers: Python refuses to read the
        first one, SQLite to take the second."""
        from mwi import core
        path = tmp_path / "ids.txt"
        path.write_text("1\n%s\n" % line)

        assert core.read_ids_file(str(path)) is None
        assert "every line must be a positive number" in capsys.readouterr().out

    def test_in_a_real_process(self, fresh_db, tmp_path):
        fresh_db["model"].Land.create(name="l", description="d")

        proc = _run_mywi(["land", "addurl", "--land=l",
                          "--path=%s" % (tmp_path / "absent.txt")], _db_path(fresh_db))

        assert proc.returncode == 1
        assert proc.stderr == "--path: cannot read the file (FileNotFoundError)\n"


class TestDatabaseErrorsReachingMain:

    @pytest.mark.parametrize("error", [
        peewee.OperationalError("database is locked"),
        peewee.OperationalError("attempt to write a readonly database"),
        peewee.OperationalError("database or disk is full"),
        peewee.OperationalError("disk I/O error"),
        peewee.OperationalError("unable to open database file"),
        peewee.DatabaseError("file is not a database"),
        peewee.DatabaseError("database disk image is malformed"),
        sqlite3.OperationalError("database is locked"),
        sqlite3.DatabaseError("malformed database schema (x)"),
    ], ids=str)
    def test_the_state_of_the_file_is_one_line(self, monkeypatch, capsys, error):
        import mywi
        from mwi import cli

        def fail():
            raise error
        monkeypatch.setattr(cli, "command_input", fail)

        assert mywi.main() == 1
        captured = capsys.readouterr()
        assert captured.err == "Database error: %s\n" % error
        assert captured.out == ""

    @pytest.mark.parametrize("hides", [
        "cannot rollback - no transaction is active", "no such savepoint: s1"])
    def test_an_undone_transaction_does_not_hide_it(self, monkeypatch, capsys, hides):
        """SQLite undoes the transaction by itself; Peewee then asks for it, in vain."""
        import mywi
        from mwi import cli

        def fail():
            try:
                raise peewee.OperationalError("disk I/O error")
            except peewee.OperationalError:
                raise peewee.OperationalError(hides)
        monkeypatch.setattr(cli, "command_input", fail)

        assert mywi.main() == 1
        assert capsys.readouterr().err == "Database error: disk I/O error\n"

    @pytest.mark.parametrize("error", [
        TypeError("a defect met while the error was handled"),
        peewee.OperationalError("cannot rollback - no transaction is active"),
    ], ids=["another error", "nothing hidden"])
    def test_a_defect_behind_it_keeps_its_traceback(self, monkeypatch, error):
        import mywi
        from mwi import cli

        def fail():
            if isinstance(error, TypeError):
                try:
                    raise peewee.OperationalError("disk I/O error")
                except peewee.OperationalError:
                    raise error
            raise error
        monkeypatch.setattr(cli, "command_input", fail)

        with pytest.raises(type(error)):
            mywi.main()

    @pytest.mark.parametrize("error", [
        TypeError("unsupported operand"),
        ValueError("not a usage error"),
        peewee.IntegrityError("NOT NULL constraint failed: land.name"),
        peewee.OperationalError("no such column: nmae"),
        peewee.OperationalError('near "SELCT": syntax error'),
        sqlite3.ProgrammingError("Cannot operate on a closed database."),
    ], ids=str)
    def test_a_defect_of_the_code_keeps_its_traceback(self, monkeypatch, error):
        import mywi
        from mwi import cli

        def fail():
            raise error
        monkeypatch.setattr(cli, "command_input", fail)

        with pytest.raises(type(error)):
            mywi.main()

    def test_setup_on_a_text_file(self, fresh_db, tmp_path):
        """`db setup` reads no schema level first: the error reached the shell."""
        path = tmp_path / "notes.db"
        path.write_text("not a database\n" * 8)

        proc = _run_mywi(["db", "setup"], path, stdin="Y\n")

        assert proc.returncode == 1
        assert proc.stderr == "Database error: file is not a database\n"
        assert path.read_text() == "not a database\n" * 8


def _accounts_database(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT)")
    con.execute("CREATE TABLE sessions (id TEXT)")
    con.execute("INSERT INTO users (username) VALUES ('someone')")
    con.commit()
    con.close()


def _make(path, *statements):
    con = sqlite3.connect(path)
    for statement in statements:
        con.execute(statement)
    con.commit()
    con.close()


def _leave_a_hot_journal(path):
    """What a program killed in the middle of a write leaves."""
    con = sqlite3.connect(path, isolation_level=None)
    con.execute("PRAGMA cache_size = 1")
    con.execute("BEGIN")
    con.execute("UPDATE users SET username = 'half written'")
    con.executemany("INSERT INTO sessions VALUES (?)", [("x" * 4000,)] * 50)
    files = [(name, open(name, "rb").read()) for name in (str(path), "%s-journal" % path)]
    con.execute("ROLLBACK")
    con.close()
    for name, content in files:
        with open(name, "wb") as out:
            out.write(content)


LAND = ("CREATE TABLE land (id INTEGER PRIMARY KEY, name TEXT, description TEXT,"
        " lang TEXT, created_at DATETIME)")
HISTORY = "CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT)"
OURS = {
    "no table": (),
    "a table of someone else": (LAND, "CREATE TABLE notes (a)"),
    "capitals": (LAND.upper(), "CREATE TABLE NOTES (a)"),
    # Left by the `db setup` of an earlier version, stopped after its drops.
    "half built": (HISTORY, "INSERT INTO schema_migrations VALUES"
                            " ('018_phase_c_schema', '2026-12-01')",
                   "CREATE TABLE notes (a)"),
}
THEIRS = {
    "tag and media": ("CREATE TABLE tag (id, name)", "CREATE TABLE media (id, url)"),
    "word": ("CREATE TABLE word (id, term, lemma)",),
    "domain": ("CREATE TABLE domain (id, name)",),
    "journal": ("CREATE TABLE journal (id, at)",),
    "land and expression": ("CREATE TABLE land (id, name, capital)",
                            "CREATE TABLE expression (id, text)"),
    "a history of its own": (HISTORY, "INSERT INTO schema_migrations VALUES"
                                      " ('20260101120000', '')", "CREATE TABLE tag (id)"),
    "a history without a version": ("CREATE TABLE schema_migrations (id)",),
}


class TestDatabaseOfAnotherProgram:

    @pytest.mark.parametrize("argv", [
        ["db", "setup"], ["db", "migrate"], ["land", "list"], ["settings", "show"],
    ], ids=" ".join)
    def test_no_command_opens_it(self, fresh_db, tmp_path, argv):
        path = tmp_path / "admin.db"
        _accounts_database(path)
        before = path.read_bytes()

        proc = _run_mywi(argv, path, stdin="Y\n")

        assert proc.returncode == 1
        assert proc.stderr == "--db: not a MyWebIntelligence database: %s\n" % path
        assert proc.stdout == ""
        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.glob("admin.db*")] == ["admin.db"]

    def test_setup_refuses_it_in_the_data_folder_too(self, fresh_db, tmp_path):
        """No --db: the file is the one of the data folder. It is asked before
        the engine opens it, which would turn it into a WAL database."""
        path = tmp_path / "mwi.db"
        _accounts_database(path)
        before = path.read_bytes()

        proc = subprocess.run([sys.executable, "mywi.py", "db", "setup"], cwd=REPO_ROOT,
                              env={**os.environ, "MYWI_DATA_DIR": str(tmp_path)},
                              input="Y\n", capture_output=True, text=True)

        assert proc.returncode == 1
        assert proc.stdout == "[setup] Error: %s is a database of another program\n" % path
        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.glob("mwi.db*")] == ["mwi.db"]

    def test_setup_asks_again_when_the_file_cannot_be_read_only(
            self, fresh_db, tmp_path):
        """An interrupted transaction left its journal: only a connection that
        may write reads the file."""
        path = tmp_path / "mwi.db"
        _accounts_database(path)
        _leave_a_hot_journal(path)

        proc = _run_mywi(["db", "setup"], path, stdin="Y\n")

        assert proc.returncode == 1
        assert proc.stdout.endswith(
            "[setup] Error: %s is a database of another program\n" % path)
        with sqlite3.connect(path) as con:
            assert con.execute("PRAGMA journal_mode").fetchone() == ("delete",)
            assert con.execute("SELECT username FROM users").fetchall() == [("someone",)]

    @pytest.fixture
    def switch(self, fresh_db):
        from mwi import cli, model
        original = model.DB.database
        yield cli._switch_database
        if not model.DB.is_closed():
            model.DB.close()
        model.DB.init(original, pragmas=model.SQLITE_PRAGMAS)

    @pytest.mark.parametrize("statements", OURS.values(), ids=OURS)
    def test_a_database_of_the_engine_is_taken(self, switch, tmp_path, statements):
        from mwi import model
        path = str(tmp_path / "corpus.db")
        _make(path, *statements)

        switch(path)

        assert model.DB.database == path

    def test_the_schema_before_the_last_migration_is_taken(self, switch, tmp_path):
        from mwi import model
        path = str(tmp_path / "corpus.db")
        con = sqlite3.connect(path)
        with open(os.path.join(os.path.dirname(__file__), "fixtures",
                               "schema_017.sql"), encoding="utf-8") as schema:
            con.executescript(schema.read())
        con.close()

        switch(path)

        assert model.DB.database == path

    @pytest.mark.parametrize("statements", THEIRS.values(), ids=THEIRS)
    def test_a_table_name_does_not_make_it_ours(self, switch, tmp_path, statements):
        path = str(tmp_path / "library.db")
        _make(path, *statements)

        with pytest.raises(SystemExit, match="not a MyWebIntelligence database"):
            switch(path)

    def test_an_empty_file_is_taken(self, switch, tmp_path):
        from mwi import model
        path = tmp_path / "new.db"
        path.touch()

        switch(str(path))

        assert model.DB.database == str(path)


class TestSetupIsOneTransaction:

    @pytest.mark.parametrize("step", ["create_tables", "ensure_schema_018", "stamp_all"])
    def test_stopped_halfway_it_leaves_the_corpus(self, fresh_db, tmp_path, monkeypatch,
                                                  step):
        from migrations import migrate
        model, controller = fresh_db["model"], fresh_db["controller"]
        setup = lambda: controller.DbController.setup(fresh_db["core"].Namespace())  # noqa: E731
        path = _db_path(fresh_db)
        model.Land.create(name="kept", description="d", lang="fr")
        _write(path, "CREATE TABLE notes (a)", timeout=5)

        def schema():
            with sqlite3.connect(path) as con:
                return con.execute("SELECT name, sql FROM sqlite_master ORDER BY 1").fetchall()
        before = schema()

        def stop(*args, **kwargs):
            raise KeyboardInterrupt
        with monkeypatch.context() as patch:
            owner = {"create_tables": model.DB, "ensure_schema_018": model,
                     "stamp_all": migrate.MigrationManager}[step]
            patch.setattr(owner, step, stop)
            with pytest.raises(KeyboardInterrupt):
                setup()

        assert [land.name for land in model.Land.select()] == ["kept"]
        assert schema() == before
        assert _run_mywi(["land", "list"], path).returncode == 0
        # And it can be done again, the added table notwithstanding.
        proc = _run_mywi(["db", "setup"], path, stdin="Y\n")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert model.Land.select().count() == 0


def _write(path, sql, timeout=0):
    """One write of another program."""
    con = sqlite3.connect(path, timeout=timeout)
    try:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute(sql)
        con.commit()
    finally:
        con.close()


VARIANTS = ["https://a.eu/p", "http://www.a.eu/p", "http://www.a.eu/q"]


class TestNormalizeIsReviewed:
    """A merge deletes a page: a real run is bound to a dry run, or asked for."""

    @pytest.fixture
    def land(self, fresh_db, dedup_rules):  # noqa: F811
        return _land_with_variants(fresh_db, VARIANTS)

    def run(self, env, **options):
        return env["controller"].LandController.normalize(
            env["core"].Namespace(name="L", **options))

    def urls(self, env):
        return sorted(row.url for row in env["model"].Expression.select())

    def plan(self, env, capsys, **options):
        """The fingerprint a dry run prints."""
        capsys.readouterr()
        assert self.run(env, dry_run="TRUE", **options) == 1
        return re.search(r"^\[dry-run\] --expect=([0-9a-f]{16}) binds the run to this plan$",
                         capsys.readouterr().out, re.MULTILINE).group(1)

    def terminal(self, monkeypatch, env, answer):
        """A person at the keyboard; returns the questions asked."""
        asked = []

        def confirm(message):
            asked.append(message)
            return answer
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
        monkeypatch.setattr(env["core"], "confirm", confirm)
        return asked

    def test_the_plan_of_the_dry_run_is_applied(self, fresh_db, land, capsys):
        plan = self.plan(fresh_db, capsys)
        assert self.plan(fresh_db, capsys) == plan

        assert self.run(fresh_db, expect=plan) == 1

        assert "Warning" not in capsys.readouterr().out
        assert self.urls(fresh_db) == ["https://a.eu/p", "https://a.eu/q"]

    def test_another_plan_writes_nothing(self, fresh_db, land, tmp_path, capsys):
        plan = self.plan(fresh_db, capsys)
        page = fresh_db["model"].Expression.get(url="http://www.a.eu/q")
        page.url = "http://www.a.eu/r"
        page.save()
        before = self.urls(fresh_db)
        mapping = tmp_path / "mapping.csv"

        assert self.run(fresh_db, expect=plan, mapping_out=str(mapping)) == 0

        assert "Refused: the plan is not the one expected" in capsys.readouterr().out
        assert self.urls(fresh_db) == before
        # The same command can name the same file again.
        assert not mapping.exists()

    def children(self, env, kind, page, other):
        """One more row of `kind`, that the merge of `page` deletes or moves."""
        model = env["model"]

        def paragraph(of):
            row, _ = model.Paragraph.get_or_create(
                expression=of, para_index=0, defaults={
                    "domain": of.domain, "text": "x", "text_hash": "hash %d" % of.id})
            return row
        if kind == "media":
            model.Media.create(expression=page, url="https://a.eu/i.png", type="img")
        elif kind == "paragraph":
            paragraph(page)
        elif kind == "embedding":
            model.ParagraphEmbedding.create(paragraph=paragraph(page), embedding="[1]",
                                            norm=1.0, model_name="m")
        elif kind == "similarity from":
            model.ParagraphSimilarity.create(
                source_paragraph=paragraph(page), target_paragraph=paragraph(other),
                score=1.0, method="cosine")
        elif kind == "similarity to":
            model.ParagraphSimilarity.create(
                source_paragraph=paragraph(other), target_paragraph=paragraph(page),
                score=1.0, method="cosine")
        elif kind == "link from":
            model.ExpressionLink.create(source=page, target=other)
        elif kind == "link to":
            model.ExpressionLink.create(source=other, target=page)

    KINDS = ["media", "paragraph", "embedding", "similarity from", "similarity to",
             "link from", "link to"]

    @pytest.mark.parametrize("kind", KINDS)
    def test_what_a_merge_deletes_is_part_of_the_plan(self, fresh_db, land, capsys, kind):
        """The page merged gains a row after the preview: another plan."""
        _, (_, duplicate, other) = land
        if not kind.startswith(("media", "paragraph", "link")):
            self.children(fresh_db, "paragraph", duplicate, other)
            self.children(fresh_db, "paragraph", other, other)
        plan = self.plan(fresh_db, capsys)
        self.children(fresh_db, kind, duplicate, other)

        assert self.run(fresh_db, expect=plan) == 0

        assert "Refused: the plan is not the one expected" in capsys.readouterr().out
        assert self.urls(fresh_db) == sorted(VARIANTS)

    def test_a_row_of_a_page_that_stays_is_not(self, fresh_db, land, capsys):
        _, (canonical, _, renamed) = land
        plan = self.plan(fresh_db, capsys)
        for page in (canonical, renamed):
            self.children(fresh_db, "media", page, canonical)

        assert self.run(fresh_db, expect=plan) == 1

    def test_the_losses_are_counted_page_by_page(self, fresh_db, dedup_rules,  # noqa: F811
                                                 capsys):
        """The same totals, on other pages: another plan."""
        _, pages = _land_with_variants(fresh_db, [
            "https://a.eu/p", "http://www.a.eu/p", "http://a.eu/p"])
        self.children(fresh_db, "media", pages[1], pages[0])
        plan = self.plan(fresh_db, capsys)
        fresh_db["model"].Media.update(expression=pages[2]).execute()

        assert self.run(fresh_db, expect=plan) == 0

    def test_the_preview_says_what_the_run_deletes(self, fresh_db, dedup_rules,  # noqa: F811
                                                   capsys):
        """The same counts, table by table, in the simulation and in the run. Two
        pages merged share a similarity and a link: each is counted once."""
        _, pages = _land_with_variants(fresh_db, [
            "https://a.eu/p", "http://www.a.eu/p", "http://a.eu/p", "https://a.eu/s"])
        for kind in self.KINDS:
            self.children(fresh_db, kind, pages[1], pages[3])
        self.children(fresh_db, "similarity from", pages[1], pages[2])
        self.children(fresh_db, "link from", pages[1], pages[2])
        capsys.readouterr()

        assert self.run(fresh_db, dry_run="TRUE") == 1
        seen = capsys.readouterr().out
        assert self.run(fresh_db, force=True) == 1
        done = capsys.readouterr().out

        def losses(out):
            return [line for line in out.splitlines() if "Cascade-deleted" in line]
        assert losses(seen) == losses(done) == [
            "  Cascade-deleted Media: 1",
            "  Cascade-deleted Paragraph: 2",
            "  Cascade-deleted ParagraphEmbedding: 1",
            "  Cascade-deleted ParagraphSimilarity: 3",
            "  Cascade-deleted TaggedContent: 0"]
        assert ("  Links of the merged pages: 3, moved to the page kept or dropped"
                " when it has them") in seen.splitlines()

    @pytest.mark.parametrize("options", [{"limit": 1}, {"reset_status": "TRUE"}],
                             ids=["limit", "reset_status"])
    def test_the_options_of_the_dry_run_are_part_of_it(self, fresh_db, land, capsys,
                                                       options):
        plan = self.plan(fresh_db, capsys, **options)

        assert self.run(fresh_db, expect=plan) == 0
        assert self.urls(fresh_db) == sorted(VARIANTS)
        assert self.run(fresh_db, expect=plan, **options) == 1

    def test_a_person_who_declines_changes_nothing(self, fresh_db, land, monkeypatch,
                                                   capsys):
        asked = self.terminal(monkeypatch, fresh_db, False)

        assert self.run(fresh_db) == 0

        assert len(asked) == 1
        assert asked[0].startswith(
            "1 page(s) will be renamed, 1 merged into another and deleted, with 0 media, "
            "0 paragraph(s), 0 embedding(s) and 0 similarity(ies), type 'Y'")
        assert "Aborted" in capsys.readouterr().out.splitlines()
        assert self.urls(fresh_db) == sorted(VARIANTS)

    def test_a_person_who_accepts(self, fresh_db, land, monkeypatch):
        asked = self.terminal(monkeypatch, fresh_db, True)

        assert self.run(fresh_db) == 1

        assert len(asked) == 1
        assert self.urls(fresh_db) == ["https://a.eu/p", "https://a.eu/q"]

    def test_no_question_when_it_is_answered_or_pointless(self, fresh_db, land,
                                                          monkeypatch, capsys):
        plan = self.plan(fresh_db, capsys)
        asked = self.terminal(monkeypatch, fresh_db, False)

        assert self.run(fresh_db, expect="0" * 16, force=True) == 0
        assert self.urls(fresh_db) == sorted(VARIANTS)
        assert self.run(fresh_db, dry_run="TRUE") == 1
        assert self.run(fresh_db, expect=plan) == 1
        assert self.run(fresh_db) == 1      # nothing left to do
        assert asked == []

    def test_force_asks_nothing(self, fresh_db, land, monkeypatch, capsys):
        asked = self.terminal(monkeypatch, fresh_db, False)

        assert self.run(fresh_db, force=True) == 1

        assert asked == []
        assert "Warning" not in capsys.readouterr().out
        assert self.urls(fresh_db) == ["https://a.eu/p", "https://a.eu/q"]

    def test_a_program_that_gives_nothing_is_refused(self, fresh_db, tmp_path):
        """The way a script launches it: stdin closed, neither --expect nor
        --force. Nobody reviewed the plan: nothing is written."""
        model = fresh_db["model"]
        land, _ = _land_with_variants(fresh_db, ["https://a.eu/p", "https://a.eu/p#top"])

        mapping = tmp_path / "map.csv"

        proc = _run_mywi(["land", "normalize", "--name=L", f"--mapping-out={mapping}"],
                         _db_path(fresh_db), stdin="")

        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert ("Refused: the plan was not reviewed, give the --expect of its dry run, "
                "or --force") in proc.stdout.splitlines()
        assert model.Expression.select().count() == 2
        assert list(tmp_path.glob("map*")) == []

        proc = _run_mywi(["land", "normalize", "--name=L", "--force"],
                         _db_path(fresh_db), stdin="")

        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "Done. renamed: 0, merged: 1" in proc.stdout.splitlines()
        assert model.Expression.select().count() == 1

    # The plan is compared and applied in one write transaction, whether the dry run
    # or the question showed it: all of it is done, or nothing.

    @pytest.fixture(params=["expect", "terminal"])
    def reviewed(self, request, fresh_db, land, monkeypatch, capsys):
        """The options of a run whose plan was seen, one way or the other."""
        if request.param == "expect":
            return {"expect": self.plan(fresh_db, capsys)}
        self.terminal(monkeypatch, fresh_db, True)
        return {}

    def nothing_left(self, tmp_path):
        return [p.name for p in tmp_path.glob("*.csv*")] == []

    @pytest.mark.parametrize("change", [
        "UPDATE expression SET url = 'https://a.eu/other' WHERE url = 'http://www.a.eu/p'",
        "INSERT INTO expression (land_id, url, domain_id, created_at, depth, relevance)"
        " SELECT land_id, 'https://a.eu/q', domain_id, created_at, 0, 1 FROM expression LIMIT 1",
        "INSERT INTO media (expression_id, url, type)"
        " SELECT id, 'https://a.eu/i.png', 'img' FROM expression WHERE url = 'http://www.a.eu/p'",
    ], ids=["an address", "a page", "a media"])
    def test_a_base_changed_during_the_question(self, fresh_db, land, monkeypatch, capsys,
                                                tmp_path, change):
        """The question waits as long as the person does, and holds no lock."""
        self.terminal(monkeypatch, fresh_db, True)

        def confirm(message):
            _write(_db_path(fresh_db), change)
            return True
        monkeypatch.setattr(fresh_db["core"], "confirm", confirm)
        capsys.readouterr()

        assert self.run(fresh_db, mapping_out=str(tmp_path / "mapping.csv")) == 0

        out = capsys.readouterr().out
        assert "Refused: the plan is not the one expected (fingerprint " in out
        assert "Done." not in out
        assert "http://www.a.eu/q" in self.urls(fresh_db)
        assert len(self.urls(fresh_db)) == 3 + ("INTO expression" in change)
        assert self.nothing_left(tmp_path)

    @pytest.mark.parametrize("step", ["plan_fingerprint", "_rename_one", "_merge_one"])
    def test_nobody_writes_from_the_check_to_the_end(self, fresh_db, land, reviewed,
                                                     monkeypatch, step):
        refused = []
        real = getattr(normalize_pipeline, step)

        def then_another_writes(*args, **kwargs):
            done = real(*args, **kwargs)
            try:
                _write(_db_path(fresh_db), "UPDATE land SET description = 'written'")
            except sqlite3.OperationalError as exc:
                refused.append(str(exc))
            return done
        monkeypatch.setattr(normalize_pipeline, step, then_another_writes)

        assert self.run(fresh_db, **reviewed) == 1

        assert refused == ["database is locked"]
        assert self.urls(fresh_db) == ["https://a.eu/p", "https://a.eu/q"]

    def test_a_run_that_breaks_writes_nothing(self, fresh_db, land, reviewed, monkeypatch,
                                              tmp_path):
        """The rename is done when the merge is stopped: it is undone, and no
        table says otherwise."""
        mapping = tmp_path / "mapping.csv"
        seen = []

        def stop(*args, **kwargs):
            seen.append(mapping.exists())
            raise KeyboardInterrupt
        monkeypatch.setattr(normalize_pipeline, "_merge_one", stop)

        with pytest.raises(KeyboardInterrupt):
            self.run(fresh_db, mapping_out=str(mapping), **reviewed)

        assert seen == [False]      # No table under its name before the end.
        assert self.urls(fresh_db) == sorted(VARIANTS)
        assert self.nothing_left(tmp_path)

    def test_a_table_is_there_once_the_run_is_done(self, fresh_db, land, reviewed, tmp_path):
        mapping = tmp_path / "mapping.csv"

        assert self.run(fresh_db, mapping_out=str(mapping), **reviewed) == 1

        assert len(mapping.read_text().splitlines()) == 3
        assert [p.name for p in tmp_path.glob("*.csv*")] == ["mapping.csv"]

    def test_ctrl_c_at_the_question(self, fresh_db, land, monkeypatch, tmp_path):
        self.terminal(monkeypatch, fresh_db, True)

        def confirm(message):
            raise KeyboardInterrupt
        monkeypatch.setattr(fresh_db["core"], "confirm", confirm)

        with pytest.raises(KeyboardInterrupt):
            self.run(fresh_db, mapping_out=str(tmp_path / "mapping.csv"))

        assert self.urls(fresh_db) == sorted(VARIANTS)
        assert self.nothing_left(tmp_path)

    @pytest.mark.parametrize("options", [{"dry_run": "TRUE"}, {"force": True}],
                             ids=["preview", "no review"])
    def test_ctrl_c_before_anything_is_done(self, fresh_db, land, monkeypatch, tmp_path,
                                            options):
        def stop(*args, **kwargs):
            raise KeyboardInterrupt
        monkeypatch.setattr(normalize_pipeline, "_trash_addresses", stop)

        with pytest.raises(KeyboardInterrupt):
            self.run(fresh_db, mapping_out=str(tmp_path / "mapping.csv"), **options)

        assert self.nothing_left(tmp_path)

    def test_the_table_of_a_killed_run_is_not_written_over(self, fresh_db, land, reviewed,
                                                           tmp_path, capsys):
        """A run killed right after its transaction left it, and it is the only one."""
        left = tmp_path / "mapping.partial.csv"
        left.write_text("the pages merged")

        assert self.run(fresh_db, mapping_out=str(tmp_path / "mapping.csv"), **reviewed) == 0

        assert "Cannot write mapping to %s" % left in capsys.readouterr().out
        assert left.read_text() == "the pages merged"
        assert self.urls(fresh_db) == sorted(VARIANTS)

    def test_a_base_held_by_another_program(self, short_timeout_db, land, reviewed,  # noqa: F811
                                            tmp_path, capsys):
        with _write_lock(_db_path(short_timeout_db)):
            assert self.run(short_timeout_db, mapping_out=str(tmp_path / "mapping.csv"),
                            **reviewed) == 0

        assert "Lock errors (database is locked): 1" in capsys.readouterr().out.splitlines()
        assert self.urls(short_timeout_db) == sorted(VARIANTS)
        assert self.nothing_left(tmp_path)

    @pytest.mark.parametrize("sql", [
        "UPDATE land SET description = ?", "INSERT INTO filler (a) VALUES (?)"],
        ids=["the statement is undone", "the transaction is undone"])
    def test_a_full_disk_undoes_the_run(self, fresh_db, land, reviewed, monkeypatch,
                                        tmp_path, sql):
        """SQLite undoes the statement or the whole transaction: in the second case
        the merges to come would be written alone."""
        model = fresh_db["model"]
        model.DB.execute_sql("CREATE TABLE filler (a)")

        def fill(*args, **kwargs):
            model.DB.execute_sql("PRAGMA max_page_count = 1")   # No more than now.
            model.DB.execute_sql(sql, ("x" * 10 ** 6,))
        monkeypatch.setattr(normalize_pipeline, "_rename_one", fill)

        with pytest.raises(peewee.OperationalError, match="is full"):
            self.run(fresh_db, mapping_out=str(tmp_path / "mapping.csv"), **reviewed)

        assert self.urls(fresh_db) == sorted(VARIANTS)
        assert self.nothing_left(tmp_path)

    @pytest.mark.parametrize("failure", ["a full disk", "no memory left"])
    def test_sqlite_gives_up_while_two_links_become_one(
            self, fresh_db, land, reviewed, monkeypatch, tmp_path, capsys, failure):
        """What a link holds is copied before it is deleted, and a copy that fails is
        let go: not when SQLite has undone the transaction, the rest would be written."""
        model = fresh_db["model"]
        kept, double, page = (model.Expression.get(url=url) for url in (
            "https://a.eu/p", "http://www.a.eu/p", "http://www.a.eu/q"))
        for target, kind in ((kept, "nav"), (double, "body")):
            model.ExpressionLink.create(source=page, target=target, kind=kind)
        model.DB.execute_sql("CREATE TABLE filler (a)")
        links = "SELECT source_id, target_id, kind FROM expressionlink ORDER BY 1, 2"
        before = model.DB.execute_sql(links).fetchall()
        if "expect" in reviewed:
            reviewed["expect"] = self.plan(fresh_db, capsys)

        def fail(**changed):
            if failure == "no memory left":     # The error names no file.
                model.DB.connection().rollback()
                raise MemoryError
            model.DB.execute_sql("PRAGMA max_page_count = 1")   # No more than now.
            model.DB.execute_sql("INSERT INTO filler (a) VALUES (?)", ("x" * 10 ** 6,))
        monkeypatch.setattr(model.ExpressionLink, "update", fail)

        with pytest.raises((peewee.OperationalError, MemoryError)):
            self.run(fresh_db, mapping_out=str(tmp_path / "mapping.csv"), **reviewed)

        assert self.urls(fresh_db) == sorted(VARIANTS)
        assert model.DB.execute_sql(links).fetchall() == before
        assert self.nothing_left(tmp_path)

    @pytest.mark.parametrize("wanted", [VARIANTS, VARIANTS[:2]], ids=["a rename", "a merge"])
    def test_ctrl_c_once_the_run_is_saved(self, fresh_db, dedup_rules, monkeypatch,  # noqa: F811
                                          capsys, tmp_path, wanted):
        """Python hears it when COMMIT returns: the table of what was done is kept."""
        _land_with_variants(fresh_db, wanted)
        plan = self.plan(fresh_db, capsys)
        database = fresh_db["model"].DB
        save = type(database).commit

        def saved_then_stopped(self):
            save(self)
            raise KeyboardInterrupt
        monkeypatch.setattr(type(database), "commit", saved_then_stopped)
        mapping = tmp_path / "mapping.csv"

        with pytest.raises(KeyboardInterrupt):
            self.run(fresh_db, expect=plan, mapping_out=str(mapping))

        assert "http://www.a.eu/p" not in self.urls(fresh_db)
        assert len(mapping.read_text().splitlines()) == len(wanted)
        assert [p.name for p in tmp_path.glob("*.csv*")] == ["mapping.csv"]

    def test_ctrl_c_just_before_the_run_is_saved(self, fresh_db, land, monkeypatch, capsys,
                                                 tmp_path):
        """The changes are seen from the connection, and never saved."""
        plan = self.plan(fresh_db, capsys)
        database = fresh_db["model"].DB

        def stopped(self):
            raise KeyboardInterrupt
        monkeypatch.setattr(type(database), "commit", stopped)

        with pytest.raises(KeyboardInterrupt):
            self.run(fresh_db, expect=plan, mapping_out=str(tmp_path / "mapping.csv"))

        assert self.nothing_left(tmp_path)
        database.rollback()
        assert self.urls(fresh_db) == sorted(VARIANTS)

    def test_a_change_that_fails_leaves_the_others(self, fresh_db, land, reviewed,
                                                   monkeypatch):
        """An error on one page is counted, as in a run without a review."""
        def refuse(*args, **kwargs):
            raise RuntimeError("this page only")
        monkeypatch.setattr(normalize_pipeline, "_rename_one", refuse)

        assert self.run(fresh_db, **reviewed) == 1

        assert self.urls(fresh_db) == ["http://www.a.eu/q", "https://a.eu/p"]
