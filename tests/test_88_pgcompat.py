"""A PostgreSQL connection answers like sqlite3 (mwi/pgcompat.py).

Needs a server the tests may write on, named by MWI_TEST_PG_DSN.
"""
import datetime
import json
import logging
import socket
import sqlite3
import struct
import threading
import time
import traceback
from types import SimpleNamespace

import psycopg
import pytest

from mwi import controller, pgcompat, postgresql

PAGES = [
    ("Le Rond-Point des Gilets jaunes", "Une colère", "L’école de la République, 3.14 et www.lemonde.fr"),
    ("Éclairs au café", None, "cœur ouvert ; aujourd'hui l'Éclair passe"),
    ("rond", "point final", "Le rond et le point"),
    ("", "", ""),
    ("Μῆνιν ἄειδε", "Война и мир", "東京タワー 2024-05-01"),
    ("emoji 🙂 seul", "a_b-c/d", "x1y2 42 -19 1e5"),
]
SEARCHES = [
    '"rond"', '"rond-point"', '"rond-poi"*', '"colere"', '"éclair"*', '"ECLAIRS"', '"ecole"',
    '"jaunes" "gilets"', '"gilets jaunes"', '"jaunes gilets"', '"final le"', '"point final"',
    '"lemonde"', '"3.14"', '"14"', '"aujourd\'hui"', '"cœur"', '"coeur"', '"война"', '"μῆνιν"',
    '"東京タワー"', '"2024-05"*', '"a b c d"', '"x1"*', '"19"', '"1e5"', '"!!"', '"rond" "!!"',
    '"absent"', '"rond" "absent"',
]


@pytest.fixture()
def corpus(pg_corpus):
    """A connection to a corpus at the level of the SQL file."""
    from mwi import postgresql
    connection = pgcompat.open_descriptor(pg_corpus)
    connection.executescript("BEGIN;" + postgresql.SCHEMA_FILE.read_text("utf-8") + "COMMIT;")
    connection.path = pg_corpus
    yield connection
    connection.close()


def page(connection, ident, title=None, description=None, readable=None):
    connection.execute(
        "INSERT INTO expression (id, land_id, domain_id, url, title, description, readable,"
        " created_at) VALUES (?, 1, 1, ?, ?, ?, ?, ?)",
        (ident, f"https://a.fr/{ident}", title, description, readable, "2026-01-01 00:00:00"))


@pytest.fixture()
def land(corpus):
    corpus.execute("INSERT INTO land (id, name, description, lang, fullhtml, created_at)"
                   " VALUES (1, 'l', '', 'fr', ?, ?)", (False, "2026-01-01 00:00:00"))
    corpus.execute("INSERT INTO domain (id, name, created_at) VALUES (1, 'a.fr', ?)",
                   ("2026-01-01 00:00:00",))
    return corpus


def _lost(*_):
    raise psycopg.OperationalError("the connection is lost")


class TestTranslation:
    def test_marks_outside_the_literals_only(self):
        text = "SELECT '?', \"a?\", x FROM t WHERE a = ? -- why ?\n AND b LIKE '50%' AND c % 2 = ?"
        assert pgcompat.translate(text, True) == (
            "SELECT '?', \"a?\", x FROM t WHERE a = %s -- why ?\n"
            " AND b LIKE '50%%' AND c %% 2 = %s")

    def test_named_marks_and_casts(self):
        assert pgcompat.translate("SELECT x::text WHERE a = :a_1", True) == (
            "SELECT x::text WHERE a = %(a_1)s")

    def test_a_value_that_may_be_null(self):
        assert pgcompat.translate("a IS ? AND b IS NOT :b AND c IS NOT NULL AND d is ?", True) == (
            "a IS NOT DISTINCT FROM %s AND b IS DISTINCT FROM %(b)s AND c IS NOT NULL"
            " AND d IS NOT DISTINCT FROM %s")

    def test_a_percent_stays_when_nothing_is_bound(self):
        assert pgcompat.translate("SELECT 'a%' WHERE 5 % 2 = 1", False) == (
            "SELECT 'a%' WHERE 5 % 2 = 1")


class TestValues:
    def test_what_goes_in_comes_out_as_sqlite_would_give_it(self, corpus):
        moment = datetime.datetime(2026, 1, 2, 3, 4, 5, 7000)
        sent = (moment, moment.replace(microsecond=0), datetime.date(2026, 1, 2), True, 7,
                2**63 - 1, 0.1, "é\x00t", b"\x00\xff", None)
        columns = "a TEXT, b TEXT, c TEXT, d BIGINT, e BIGINT, f BIGINT, g DOUBLE PRECISION, h TEXT"
        corpus.execute(f"CREATE TABLE probe ({columns}, i BYTEA, j TEXT)")
        corpus.execute("INSERT INTO probe VALUES (?,?,?,?,?,?,?,?,?,?)", sent)
        assert corpus.execute("SELECT * FROM probe").fetchone() == (
            "2026-01-02 03:04:05.007000", "2026-01-02 03:04:05", "2026-01-02", 1, 7,
            2**63 - 1, 0.1, "é\ufffdt", b"\x00\xff", None)

    def test_computed_values(self, corpus):
        row = corpus.execute(
            "SELECT 1 = 1, SUM(x), AVG(x), ROUND(AVG(x), 2), ROUND(AVG(y), 3), GROUP_CONCAT(z)"
            " FROM (SELECT 1 AS x, CAST(0.12345 AS DOUBLE PRECISION) AS y, 'a' AS z"
            " UNION ALL SELECT 2, 0.12345, 'b') AS t").fetchone()
        assert row == (1, 3, 1.5, 1.5, 0.123, "a,b")
        assert [type(value) for value in row] == [int, int, float, float, float, str]

    def test_an_integer_past_64_bits_is_said_before_the_server(self, corpus):
        with pytest.raises(OverflowError, match="SQLite INTEGER"):
            corpus.execute("SELECT ? + 1", (2**63,))

    def test_rows_read_by_name_and_position(self, corpus):
        corpus.row_factory = sqlite3.Row
        row = corpus.execute("SELECT 1 AS a, 'x' AS b").fetchone()
        assert (row[0], row["b"], row["B"], row.keys(), dict(row), tuple(row), len(row)) == (
            1, "x", "x", ["a", "b"], {"a": 1, "b": "x"}, (1, "x"), 2)
        with pytest.raises(IndexError):
            row["c"]
        assert dict(corpus.execute("SELECT 'k', 2").fetchall()) == {"k": 2}

    def test_lists_of_ids_and_dates(self, corpus):
        assert [r[0] for r in corpus.execute(
            "SELECT value FROM json_each(?) ORDER BY 1", ("[3, 1]",))] == [1, 3]
        earlier, unreadable = corpus.execute(
            "SELECT julianday(?) < julianday(?), julianday(?)",
            ("2026-01-01 10:00:00", "2026-01-01T11:00:00", "soon")).fetchone()
        assert (earlier, unreadable) == (1, None)


class TestSchema:
    def test_the_questions_asked_to_sqlite_are_answered(self, corpus):
        tables = {r[0] for r in corpus.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        assert {"land", "expression", "expression_fts", "journal"} <= tables
        assert [r[1] for r in corpus.execute("PRAGMA table_info('landdictionary')")] == [
            "land_id", "word_id"]
        assert [r[5] for r in corpus.execute("PRAGMA table_info(landdictionary)")] == [1, 2]
        assert corpus.execute("PRAGMA table_info(nowhere)").fetchall() == []
        keys = {(r[3], r[2], r[6]) for r in corpus.execute("PRAGMA foreign_key_list('tag')")}
        assert keys == {("land_id", "land", "CASCADE"), ("parent_id", "tag", "CASCADE")}

    def test_an_unknown_pragma_is_an_error(self, corpus):
        with pytest.raises(sqlite3.NotSupportedError):
            corpus.execute("PRAGMA optimize")

    def test_the_tables_are_those_of_the_models(self, corpus):
        """Names, order of the columns, keys and unique indexes: the models decide."""
        from mwi import model
        for one in model.BaseModel.__subclasses__():
            table = one._meta.table_name
            rows = corpus.execute(f"PRAGMA table_info('{table}')").fetchall()
            assert [r[1] for r in rows] == [f.column_name for f in one._meta.sorted_fields], table
            required = {r[1] for r in rows if r[3]}
            assert required == {f.column_name for f in one._meta.sorted_fields if not f.null}, table
            keys = {(r[3], r[2], r[6]) for r in corpus.execute(
                f"PRAGMA foreign_key_list('{table}')")}
            assert keys == {(f.column_name, f.rel_model._meta.table_name, f.on_delete or "NO ACTION")
                            for f in one._meta.refs}, table


class TestFullText:
    def test_the_same_pages_as_the_index_of_sqlite(self, land):
        reference = sqlite3.connect(":memory:")
        reference.execute("CREATE VIRTUAL TABLE expression_fts USING fts5(title, description,"
                          " readable, tokenize='unicode61 remove_diacritics 2')")
        for number, texts in enumerate(PAGES, 1):
            reference.execute("INSERT INTO expression_fts(rowid, title, description, readable)"
                              " VALUES (?, ?, ?, ?)", (number, *texts))
            page(land, number, *texts)
        statement = "SELECT rowid FROM expression_fts WHERE expression_fts MATCH ? ORDER BY rowid"
        for asked in SEARCHES:
            assert land.execute(statement, (asked,)).fetchall() == reference.execute(
                statement, (asked,)).fetchall(), asked

    def test_the_index_follows_the_page(self, land):
        found = "SELECT COUNT(*) FROM expression_fts WHERE expression_fts MATCH ?"
        page(land, 1, "avant")
        land.execute("UPDATE expression SET title = ? WHERE id = 1", ("après",))
        assert [land.execute(found, (f'"{w}"',)).fetchone()[0] for w in ("avant", "apres")] == [0, 1]
        land.execute("DELETE FROM expression WHERE id = 1")
        assert land.execute("SELECT COUNT(*) FROM expression_fts").fetchone()[0] == 0

    def test_a_page_past_the_limit_of_the_index_is_written(self, land, caplog):
        """Three long fields: 250 000 characters of each are still too many."""
        long = " ".join(f"mot{n}" for n in range(200_000))
        with caplog.at_level(logging.WARNING):
            page(land, 1, long.replace("mot", "t"), long.replace("mot", "d"), long)
        assert "is findable by its first" in caplog.text
        found = "SELECT COUNT(*) FROM expression_fts WHERE expression_fts MATCH ?"
        assert land.execute(found, ('"mot5" "t5" "d5"',)).fetchone()[0] == 1
        assert land.execute("SELECT LENGTH(readable) FROM expression").fetchone()[0] == len(long)


    @pytest.mark.parametrize("asked", ["rond", '"rond" OR "point"', '"rond', '"a" -"b"'])
    def test_a_search_outside_the_quotes_is_an_error(self, land, asked):
        with pytest.raises(sqlite3.OperationalError, match="syntax error in the search"):
            land.execute("SELECT 1 FROM expression_fts WHERE expression_fts MATCH ?", (asked,))


class TestTransactions:
    def test_a_lone_write_waits_for_the_writer(self, land):
        """A page read then rewritten under the lock loses nothing written meanwhile."""
        page(land, 1, "un")
        other = pgcompat.open_descriptor(land.path, timeout=0.2)
        land.execute("BEGIN IMMEDIATE")
        for statement in ("UPDATE expression SET title = ?",
                          "WITH one AS (SELECT 1) UPDATE expression SET title = ?"):
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                other.execute(statement, ("perdu",))
            assert not other.in_transaction
        assert other.execute("SELECT title FROM expression").fetchone()[0] == "un"
        land.execute("COMMIT")
        done = other.execute("UPDATE expression SET title = ? RETURNING id", ("deux",))
        assert (done.fetchall(), done.rowcount, other.in_transaction) == ([(1,)], 1, False)
        assert land.execute("SELECT title FROM expression").fetchone()[0] == "deux"
        other.executemany("UPDATE expression SET title = ? WHERE id = ?", [("trois", 1), ("x", 2)])
        assert land.execute("SELECT title FROM expression").fetchone()[0] == "trois"
        other.close()

    def test_a_lone_write_that_fails_leaves_no_transaction(self, land):
        page(land, 1, "un")
        with pytest.raises(sqlite3.IntegrityError):
            page(land, 1, "deux")
        assert not land.in_transaction

    def test_a_refused_row_is_not_quoted(self, land):
        """A trace ends in a log, read by more people than the corpus."""
        add = "INSERT INTO domain (id, name, created_at) VALUES (%d, 'secret', %s)"
        land.execute(add % (8, "'x'"))
        for statement, words in (
                (add % (9, "'x'"), "duplicate"), (add % (9, "NULL"), "null value")):
            with pytest.raises(sqlite3.IntegrityError, match=words) as refused:
                land.execute(statement)
            assert "secret" not in "".join(traceback.format_exception(
                refused.type, refused.value, refused.value.__traceback__))

    def test_one_writer_at_a_time_and_the_words_of_sqlite(self, corpus):
        other = pgcompat.open_descriptor(corpus.path, timeout=0.2)
        corpus.execute("BEGIN IMMEDIATE")
        assert corpus.in_transaction
        with pytest.raises(sqlite3.OperationalError, match="database is locked") as refused:
            other.execute("BEGIN IMMEDIATE")
        assert refused.value.sqlite_errorname == "SQLITE_BUSY"
        assert not other.in_transaction
        corpus.execute("COMMIT")
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
        other.close()

    def test_what_is_read_after_the_lock_is_up_to_date(self, land):
        """The second writer waits, then reads what the first one committed."""
        page(land, 1, "un")
        land.execute("BEGIN IMMEDIATE")
        seen = []

        def second():
            other = pgcompat.open_descriptor(land.path)
            other.execute("BEGIN IMMEDIATE")
            seen.append(other.execute("SELECT title FROM expression").fetchone()[0])
            other.execute("COMMIT")
            other.close()

        thread = threading.Thread(target=second)
        thread.start()
        thread.join(0.3)
        assert thread.is_alive()
        land.execute("UPDATE expression SET title = 'deux'")
        land.execute("COMMIT")
        thread.join(10)
        assert seen == ["deux"]

    def test_a_failed_transaction_is_never_reported_as_written(self, land):
        land.execute("BEGIN")
        page(land, 1, "un")
        with pytest.raises(sqlite3.IntegrityError):
            page(land, 1, "deux")
        with pytest.raises(sqlite3.OperationalError, match="nothing was written"):
            land.execute("COMMIT")
        assert not land.in_transaction
        assert land.execute("SELECT COUNT(*) FROM expression").fetchone()[0] == 0

    def test_a_server_lost_halfway_leaves_nothing(self, land):
        page(land, 1, "un")
        lost = pgcompat.open_descriptor(land.path)
        lost.execute("BEGIN IMMEDIATE")
        lost.execute("UPDATE expression SET title = 'deux'")
        land.execute("SELECT pg_terminate_backend(CAST(? AS INTEGER))", (lost.raw.info.backend_pid,))
        for statement in ("UPDATE expression SET title = 'trois'", "COMMIT"):
            with pytest.raises(sqlite3.OperationalError) as refused:
                lost.execute(statement)
            assert pgcompat.is_unavailable(refused.value)
        lost.close()
        assert land.execute("SELECT title FROM expression").fetchone()[0] == "un"


class TestCompacting:
    """The server keeps a deleted row as long as an older transaction could read it."""

    @pytest.fixture()
    def emptied(self, corpus):
        """A corpus of 4 MB that nothing needs any more, but an older transaction."""
        corpus.execute("CREATE TABLE heavy AS SELECT n, repeat(md5(n::text), 30) AS text"
                       " FROM generate_series(1, 4000) AS n")
        older = pgcompat.open_descriptor(corpus.path, readonly=True)
        older.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
        older.execute("SELECT 1").fetchone()  # A state to read, and no table held.
        corpus.execute("DELETE FROM heavy")
        yield corpus, older
        older.close()

    def test_it_waits_for_the_older_transactions(self, emptied, monkeypatch, capsys):
        corpus, older = emptied
        monkeypatch.setattr(postgresql.time, "sleep", lambda _: older.execute("ROLLBACK"))
        before, after = postgresql.compact(corpus)
        assert before - after > 3_000_000
        assert "another command" not in capsys.readouterr().out

    def test_it_says_when_one_of_them_lasts(self, emptied, monkeypatch, capsys):
        corpus, _ = emptied
        monkeypatch.setattr(postgresql, "OLDER_WORK", 0.3)
        before, after = postgresql.compact(corpus)
        assert before - after < 3_000_000
        assert "another command has been at work" in capsys.readouterr().out

    def test_a_table_in_use_is_left_and_named(self, emptied, monkeypatch, capsys):
        corpus, older = emptied
        monkeypatch.setattr(postgresql, "OLDER_WORK", 0.3)
        corpus.execute("PRAGMA busy_timeout = 100")
        older.execute("SELECT count(*) FROM land").fetchone()
        postgresql.compact(corpus)
        assert "in use by another command: land\n" in capsys.readouterr().out


class TestOpening:
    def test_read_only(self, corpus):
        reader = pgcompat.open_descriptor(corpus.path, readonly=True)
        with pytest.raises(sqlite3.Error, match="read-only"):
            reader.execute("DELETE FROM land")
        reader.close()

    def test_a_kept_connection_is_used_again_without_its_settings(self, corpus):
        first = pgcompat.open_descriptor(corpus.path, keep=True)
        raw = first.raw
        first.execute("PRAGMA busy_timeout = 1")
        first.close()
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            first.execute("SELECT 1")
        second = pgcompat.open_descriptor(corpus.path, keep=True)
        assert second.raw is raw
        assert second.execute("SHOW lock_timeout").fetchone()[0] == "5s"
        assert second.execute("SELECT current_schema()").fetchone()[0] == corpus.schema
        second.close()

    def test_a_connection_left_in_a_transaction_is_not_kept(self, corpus):
        first = pgcompat.open_descriptor(corpus.path, keep=True)
        first.execute("BEGIN")
        first.close()
        assert first.raw.closed

    def test_what_is_kept_is_bounded_for_all_the_corpora_together(self, corpus, monkeypatch):
        """The bound is that of the process, not of each corpus, mode or server."""
        pgcompat.close_idle()
        monkeypatch.setattr(pgcompat, "KEPT", 3)
        opened = [pgcompat.open_descriptor(corpus.path, readonly=n % 2 == 0, keep=True)
                  for n in range(5)]
        for connection in opened:
            connection.close()
        assert [c.raw.closed for c in opened] == [True, True, False, False, False]
        again = pgcompat.open_descriptor(corpus.path, readonly=True, keep=True)
        assert again.raw is opened[4].raw
        again.close()

    def test_a_connection_unused_for_long_is_closed_by_the_next(self, corpus, monkeypatch):
        pgcompat.close_idle()
        old = pgcompat.open_descriptor(corpus.path, readonly=True, keep=True)
        young = pgcompat.open_descriptor(corpus.path, keep=True)
        now = time.monotonic()
        monkeypatch.setattr(pgcompat.time, "monotonic", lambda: now - pgcompat.IDLE_SECONDS)
        old.close()
        monkeypatch.setattr(pgcompat.time, "monotonic", lambda: now)
        assert not old.raw.closed
        young.close()
        assert (old.raw.closed, young.raw.closed) == (True, False)

    def test_a_large_result_is_read_while_other_statements_run(self, corpus):
        rows = corpus.stream("SELECT n FROM generate_series(1, ?) AS n", (500,), size=100)
        total = 0
        for (n,) in rows:
            total += corpus.execute("SELECT ? * 2", (n,)).fetchone()[0]
        assert total == 500 * 501

    def test_a_reading_left_halfway_never_touches_the_next_caller(self, corpus):
        pgcompat.close_idle()
        left = pgcompat.open_descriptor(corpus.path, keep=True)
        dropped, resumed = (
            left.stream("SELECT n FROM generate_series(1, 1000) AS n", size=10) for _ in "ab")
        next(dropped), next(resumed)
        left.close()
        caller = pgcompat.open_descriptor(corpus.path, keep=True)
        assert caller.raw is left.raw
        caller.execute("BEGIN")
        dropped.close()
        with pytest.raises(sqlite3.ProgrammingError):
            list(resumed)
        assert not caller.in_error
        caller.execute("COMMIT")
        caller.close()

    @pytest.mark.parametrize("statement", ["SELECT 1", "PRAGMA foreign_keys"])
    def test_a_closed_cursor_answers_as_that_of_sqlite(self, corpus, statement):
        cursor = corpus.execute(statement)
        cursor.close()
        cursor.close()
        for ask in (cursor.fetchone, cursor.fetchall, cursor.fetchmany, lambda: next(cursor),
                    lambda: list(cursor), lambda: cursor.execute(statement),
                    lambda: cursor.executemany("SELECT ?", [(1,)])):
            with pytest.raises(sqlite3.ProgrammingError,
                               match=r"^Cannot operate on a closed cursor\.$"):
                ask()

    def test_a_commit_of_a_failed_transaction_on_a_lost_server(self, corpus):
        corpus.execute("BEGIN")
        with pytest.raises(sqlite3.Error):
            corpus.execute("SELECT 1 / 0")
        with pgcompat.open_server(pgcompat.read_server("test")) as other:
            other.execute("SELECT pg_terminate_backend(%s::integer, 5000)", (corpus.raw.info.backend_pid,))
        with pytest.raises(sqlite3.OperationalError) as lost:
            corpus.execute("COMMIT")
        assert pgcompat.is_unavailable(lost.value)

    @pytest.mark.parametrize("statement", ["BEGIN IMMEDIATE", "UPDATE t SET a = 1"])
    def test_a_server_lost_before_the_rollback_of_a_failure(self, statement):
        """The error of the ROLLBACK is one of sqlite3 too."""
        cursor = SimpleNamespace(execute=_lost, description=None)
        info = SimpleNamespace(transaction_status=pgcompat.TransactionStatus.IDLE)

        def execute(sent):
            if sent == "ROLLBACK":
                _lost()
            info.transaction_status = pgcompat.TransactionStatus.INTRANS
            if statement == "BEGIN IMMEDIATE":
                _lost()

        raw = SimpleNamespace(cursor=lambda: cursor, execute=execute, info=info)
        with pytest.raises(sqlite3.OperationalError) as lost:
            pgcompat.Connection(raw, "s").execute(statement)
        assert pgcompat.is_unavailable(lost.value)

    @pytest.mark.parametrize(("text", "said"), [
        ('[]', 'has no "servers" object'),
        ('{"servers": []}', 'has no "servers" object'),
        ('{"format": 1}', 'has no "servers" object'),
        ('{"servers": {"x": []}}', "x: its entry is not an object"),
        ('{"servers": {"x": 5}}', "x: its entry is not an object"),
        ('{"servers": {"x": {"hots": "h", "db": "d"}}}', "x: unknown key: 'db', 'hots'"),
    ])
    def test_a_file_of_servers_badly_formed_is_said(self, tmp_path, text, said):
        servers = tmp_path / "s.json"
        servers.write_text(text)
        with pytest.raises(pgcompat.DescriptorError, match=said):
            pgcompat.read_server("x", servers)

    def test_what_the_api_keeps_beside_a_server_is_not_sent(self, tmp_path):
        servers = tmp_path / "s.json"
        servers.write_text(json.dumps({"format": 1, "servers": {"x": {
            "host": "h", "label": "l", "origin": "created", "state": "ready", "reason": None,
            "created_at": "2026-01-01T00:00:00+00:00"}}}))
        assert pgcompat.read_server("x", servers) == {"host": "h"}

    def test_a_server_that_proves_nothing_never_gets_the_password_in_clear(self):
        """Any machine that answers at the address could ask for it."""
        said = []

        def ask(listener):
            for _ in range(1):
                link, _ = listener.accept()
                with link:
                    link.settimeout(3)
                    link.recv(8)  # The client offers to encrypt.
                    link.sendall(b"N")
                    link.recv(1024)  # The account and the database.
                    link.sendall(b"R" + (8).to_bytes(4, "big") + (3).to_bytes(4, "big"))
                    said.append(link.recv(1024))

        with socket.create_server(("127.0.0.1", 0)) as listener:
            server = {"host": "127.0.0.1", "port": listener.getsockname()[1],
                      "user": "u", "dbname": "d", "password": "hidden-word"}
            asked = threading.Thread(target=ask, args=(listener,), daemon=True)
            asked.start()
            with pytest.raises(sqlite3.OperationalError):
                pgcompat.open_server(server)
            asked.join(10)
        assert said == [b""] * 1

    def test_a_server_that_does_not_answer(self, tmp_path):
        servers = tmp_path / "s.json"
        servers.write_text(json.dumps({"servers": {"x": {
            "host": "127.0.0.1", "port": 1, "user": "u", "password": "hidden-word"}}}))
        path = tmp_path / "c.mwipg"
        path.write_text(json.dumps({
            "format": 1, "engine": "postgresql", "server": "x", "schema": "c"}))
        with pytest.raises(sqlite3.OperationalError) as refused:
            pgcompat.open_descriptor(path, servers_file=servers)
        assert pgcompat.is_unavailable(refused.value)
        assert "hidden-word" not in str(refused.value)
        assert refused.value.__cause__ is None

    def test_what_the_server_refuses_is_said(self, corpus):
        server = pgcompat.read_server("test")
        with pytest.raises(sqlite3.OperationalError, match="password authentication failed"):
            pgcompat.open_server({**server, "password": "wrong"})
        with pytest.raises(sqlite3.OperationalError, match='database "absent" does not exist'):
            pgcompat.open_server({**server, "dbname": "absent"})

    def test_a_new_corpus_leaves_what_it_did_not_create(self, corpus):
        """`db setup` again, in a schema that holds the function of someone else."""
        from mwi import model, postgresql
        corpus.execute("CREATE FUNCTION of_someone() RETURNS int LANGUAGE sql AS 'SELECT 7'")
        base = postgresql.PostgresqlCorpus(corpus.path)
        base.connect()
        postgresql.create_corpus(
            base, [one._meta.table_name for one in model.BaseModel.__subclasses__()])
        assert base.execute_sql("SELECT of_someone()").fetchone()[0] == 7
        base.close()

    def test_setup_says_what_is_wrong_with_the_descriptor(self, tmp_path, monkeypatch, capsys):
        from mwi import controller, core, model
        monkeypatch.delenv(pgcompat.SERVERS_FILE_VARIABLE, raising=False)
        path = tmp_path / "c.mwipg"
        path.write_text(json.dumps({
            "format": 1, "engine": "postgresql", "server": "x", "schema": "c"}))
        before = model.DB.database
        model.use_database(str(path))
        try:
            assert controller.DbController.setup(core.Namespace()) == 0
        finally:
            model.use_database(before)
        assert "Error: MWI_PG_SERVERS_FILE is not set" in capsys.readouterr().out

    @pytest.mark.parametrize("schema", ["public", "pg_x", "A", "a-b", "", "x" * 64, 'a"b', "1a"])
    def test_a_schema_that_is_not_a_corpus_is_refused(self, tmp_path, schema):
        path = tmp_path / "c.mwipg"
        path.write_text(json.dumps({
            "format": 1, "engine": "postgresql", "server": "x", "schema": schema}))
        with pytest.raises(pgcompat.DescriptorError):
            pgcompat.read_descriptor(path)


def test_the_number_of_the_last_write_moves_with_any_of_them(pg_corpus, test_env):
    model = test_env['model']
    model.use_database(pg_corpus)
    with model.DB.atomic('IMMEDIATE'):
        controller.DbController.build_schema(controller._migration_module())
    connection = pgcompat.open_descriptor(pg_corpus, readonly=False)

    def last():
        return connection.execute('SELECT last_value FROM mwi_writes').fetchone()[0]

    seen = [last()]
    for statement in ("INSERT INTO domain (name, created_at) VALUES ('a.org', 'x')",
                      "UPDATE domain SET title = 't'", 'DELETE FROM domain'):
        connection.execute(statement)
        seen.append(last())
    assert seen == sorted(set(seen))
    connection.execute('SELECT * FROM domain').fetchall()
    assert last() == seen[-1]
    connection.close()


def test_a_server_that_would_change_the_texts_is_refused(pg_corpus):
    server = pgcompat.read_server(pgcompat.read_descriptor(pg_corpus)[0])
    with pgcompat.open_server(server) as raw:
        raw.execute("CREATE DATABASE mwi_try_ascii ENCODING 'SQL_ASCII' LOCALE 'C' TEMPLATE template0")
        try:
            with pytest.raises(pgcompat.DescriptorError, match="in UTF8: PostgreSQL .*SQL_ASCII"):
                pgcompat.open_server({**server, "dbname": "mwi_try_ascii"})
        finally:
            raw.execute("DROP DATABASE mwi_try_ascii WITH (FORCE)")


def test_a_server_that_lets_in_then_says_nothing_is_not_waited_for(monkeypatch):
    """A pooler whose own server is frozen does it: no limit kept by the server would end."""
    monkeypatch.setattr(pgcompat, "PROBE_SECONDS", 1.0)
    listener, kept = socket.create_server(("127.0.0.1", 0)), []

    def message(kind, body):
        return kind + struct.pack("!i", len(body) + 4) + body

    def serve():
        while True:
            try:
                link, _ = listener.accept()
            except OSError:
                return
            kept.append(link)
            link.recv(4096)
            said = message(b"R", struct.pack("!i", 0))
            for name, value in ((b"server_version", b"18.0"), (b"server_encoding", b"UTF8"),
                                (b"client_encoding", b"UTF8")):
                said += message(b"S", name + b"\0" + value + b"\0")
            link.sendall(said + message(b"Z", b"I"))

    threading.Thread(target=serve, daemon=True).start()
    server = {"host": "127.0.0.1", "port": listener.getsockname()[1], "dbname": "x",
              "user": "x", "sslmode": "disable"}
    refused = []

    def ask():
        try:
            pgcompat.connect(server, "mwi_x").execute("SELECT 1").fetchone()
        except sqlite3.Error as error:
            refused.append(error)

    asking = threading.Thread(target=ask, daemon=True)
    asking.start()
    asking.join(10)
    listener.close()
    for link in kept:
        link.close()
    assert len(refused) == 1
    assert pgcompat.is_unavailable(refused[0]), refused
