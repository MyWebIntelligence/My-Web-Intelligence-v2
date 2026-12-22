"""What the command line refuses, and how it says so: the name of a new land,
a file it cannot read, a database of another program, a merge nobody reviewed.
"""
import os
import re
import sqlite3
import sys
from types import SimpleNamespace

import peewee
import pytest

from tests.test_38_normalize_pipeline import _land_with_variants, dedup_rules  # noqa: F401
from tests.test_45_exit_code import _run_mywi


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

    def test_setup_refuses_it_in_the_data_folder_too(self, fresh_db, tmp_path, capsys):
        """No --db: the file is the one of the data folder. Its history table
        has the name of the engine's, not its columns."""
        from mwi import model
        path = str(tmp_path / "mwi.db")
        _accounts_database(path)
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE schema_migrations (id INTEGER)")
        con.commit()
        con.close()
        original = model.DB.database
        model.DB.close()
        model.DB.init(path, pragmas=model.SQLITE_PRAGMAS)
        try:
            # `fresh_db` answers Y to every question.
            assert fresh_db["controller"].DbController.setup(
                fresh_db["core"].Namespace()) == 0
            assert set(model.DB.get_tables()) == {
                "users", "sessions", "schema_migrations", "sqlite_sequence"}
        finally:
            model.DB.close()
            model.DB.init(original, pragmas=model.SQLITE_PRAGMAS)
        assert "of another program" in capsys.readouterr().out

    @pytest.fixture
    def switch(self, fresh_db):
        from mwi import cli, model
        original = model.DB.database
        yield cli._switch_database
        if not model.DB.is_closed():
            model.DB.close()
        model.DB.init(original, pragmas=model.SQLITE_PRAGMAS)

    @pytest.mark.parametrize("tables", [
        (),
        ("land", "expression", "added_by_hand"),
        ("Land", "Expression", "Added"),
        # Left by a `db setup` stopped between its drops and its creations.
        ("word", "schema_migrations"),
    ], ids=["no table", "a table of someone else", "capitals", "half built"])
    def test_a_database_of_the_engine_is_taken(self, switch, tmp_path, tables):
        from mwi import model
        path = str(tmp_path / "corpus.db")
        con = sqlite3.connect(path)
        for table in tables:
            con.execute("CREATE TABLE %s (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                        " version TEXT)" % table)
        con.commit()
        con.close()

        switch(path)

        assert model.DB.database == path

    def test_an_empty_file_is_taken(self, switch, tmp_path):
        from mwi import model
        path = tmp_path / "new.db"
        path.touch()

        switch(str(path))

        assert model.DB.database == str(path)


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
        assert "1 page(s) will be renamed, 1 merged into another and deleted" in asked[0]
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

    def test_a_program_that_gives_nothing_is_warned_and_served(self, fresh_db):
        """The way a pilot launches it: stdin closed, neither --expect nor
        --force. The run goes on, and says that nobody reviewed it."""
        model = fresh_db["model"]
        land, _ = _land_with_variants(fresh_db, ["https://a.eu/p", "https://a.eu/p#top"])

        proc = _run_mywi(["land", "normalize", "--name=L"], _db_path(fresh_db), stdin="")

        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "Done. renamed: 0, merged: 1" in proc.stdout.splitlines()
        assert sum(line.startswith("Warning: plan applied without a review")
                   for line in proc.stdout.splitlines()) == 1
        assert model.Expression.select().count() == 1
