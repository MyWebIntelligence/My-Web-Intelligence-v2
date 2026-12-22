"""What the command line refuses, and how it says so: the name of a new land,
a file it cannot read, a database of another program, a merge nobody reviewed.
"""
import os
import sqlite3

import peewee
import pytest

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
