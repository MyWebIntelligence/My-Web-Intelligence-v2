"""Schema level: table names the engine declares, migrations that agree.

Fourteen models made the schema before migration 018, which adds seven.
Six of the fourteen declared their table name; the other eight took it
from Peewee's naming convention, among them `taggedcontent`,
`searchquery` and `searchresultlog`, which `mwi/export.py` and the API read in
raw SQL. A name that a library option decides is not a contract.

The model files are read by `ast` and the dependency files by regular
expressions: a test that imported the answer could not see what is written.

The migrations are loaded by path, as the manager loads them, and run on a
database built for the test: an older table written out in DDL, or the
schema of `fresh_db`.

The second half is about the level itself: the history that `db setup`
writes, the check every command makes before it opens the database, and the
guard of the deletes that count on a cascade of the file. A database that
lags, or a table without its keys, is made from the one of `fresh_db`.
"""
import ast
import hashlib
import importlib.util
import os
import re
import shutil
import sqlite3
import types
from datetime import datetime
from pathlib import Path

import peewee
import pytest

from tests.second_connection import ON_POSTGRESQL

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_TABLES = {
    'Land': 'land',
    'Domain': 'domain',
    'Expression': 'expression',
    'ExpressionLink': 'expressionlink',
    'Word': 'word',
    'LandDictionary': 'landdictionary',
    'Media': 'media',
    'Paragraph': 'paragraph',
    'ParagraphEmbedding': 'paragraph_embedding',
    'ParagraphSimilarity': 'paragraph_similarity',
    'Tag': 'tag',
    'TaggedContent': 'taggedcontent',
    'SearchQuery': 'searchquery',
    'SearchResultLog': 'searchresultlog',
    # Migration 018
    'ExpressionState': 'expressionstate',
    'LandState': 'landstate',
    'ExpressionText': 'expressiontext',
    'ExpressionQuery': 'expressionquery',
    'Journal': 'journal',
    'RemovedExpression': 'removedexpression',
    'RemovedLink': 'removedlink',
}


def _model_classes():
    """(class name, declares `table_name`) for each `BaseModel` subclass,
    read from the source of `mwi/model.py`."""
    tree = ast.parse((ROOT / "mwi" / "model.py").read_text(encoding="utf-8"))
    found = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        if not any(isinstance(base, ast.Name) and base.id == 'BaseModel'
                   for base in node.bases):
            continue
        declared = False
        for inner in node.body:
            if isinstance(inner, ast.ClassDef) and inner.name == 'Meta':
                declared = any(
                    isinstance(stmt, ast.Assign)
                    and any(isinstance(target, ast.Name)
                            and target.id == 'table_name'
                            for target in stmt.targets)
                    for stmt in inner.body)
        found.append((node.name, declared))
    return found


def _version(text):
    return tuple(int(part) for part in text.split('.'))


def _load_migration(name):
    path = ROOT / "migrations" / name
    spec = importlib.util.spec_from_file_location(name[:-3], str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _columns(db, table):
    """{column name: declared type} of `table`."""
    return {row[1]: row[2] for row in
            db.execute_sql("PRAGMA table_info('%s')" % table).fetchall()}


# `media` as a database had it before the content columns: neither
# `content_tags` nor `nsfw_score`.
MEDIA_DDL_WITHOUT_CONTENT_COLUMNS = """
CREATE TABLE media (
    id INTEGER PRIMARY KEY,
    expression_id INTEGER NOT NULL REFERENCES expression(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    type VARCHAR(30) NOT NULL,
    image_hash VARCHAR(64), analyzed_at DATETIME
)
"""


def _media_db_without_content_columns(tmp_path):
    db = peewee.SqliteDatabase(str(tmp_path / "old.db"),
                               pragmas={'foreign_keys': 1})
    db.connect()
    db.execute_sql("CREATE TABLE expression (id INTEGER PRIMARY KEY, url TEXT)")
    db.execute_sql(MEDIA_DDL_WITHOUT_CONTENT_COLUMNS)
    db.execute_sql("INSERT INTO expression (id, url) VALUES (1, 'a')")
    for i in range(3):
        db.execute_sql(
            "INSERT INTO media (expression_id, url, type, image_hash)"
            " VALUES (1, ?, 'img', ?)", ("https://x/%d.jpg" % i, "h%d" % i))
    return db


class TestTableNames:

    def test_every_model_declares_its_table_name(self):
        classes = _model_classes()

        missing = [name for name, declared in classes if not declared]

        assert classes, "no BaseModel subclass found in mwi/model.py"
        assert missing == [], (
            "models without Meta.table_name: %s" % ", ".join(missing))

    def test_peewee_floor_is_the_locked_major(self):
        """The floor announced a major the suite never ran: `>=3.15.0`
        against a lock at 4.1.0."""
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        example = (ROOT / "pyproject.example.toml").read_text(
            encoding="utf-8")
        lock = (ROOT / "uv.lock").read_text(encoding="utf-8")

        # `"peewee>=`, not `peewee`: pyproject also lists "peewee.*" for mypy.
        floor = re.search(r'"peewee>=([0-9.]+)"', pyproject)
        example_floor = re.search(r'"peewee>=([0-9.]+)"', example)
        locked = re.search(r'^name = "peewee"\nversion = "([0-9.]+)"', lock,
                           re.MULTILINE)
        recorded = re.search(
            r'\{ name = "peewee", specifier = ">=([0-9.]+)" \}', lock)
        assert floor, "no `peewee>=` floor in pyproject.toml"
        assert example_floor, "no `peewee>=` floor in pyproject.example.toml"
        assert locked, "no locked peewee version in uv.lock"
        assert recorded, "no peewee specifier recorded in uv.lock"

        assert _version(floor.group(1))[0] == _version(locked.group(1))[0], (
            "pyproject.toml asks for peewee>=%s, uv.lock pins %s"
            % (floor.group(1), locked.group(1)))
        assert _version(floor.group(1)) <= _version(locked.group(1))
        # `uv sync --locked` refuses a lock whose copy of the specifier
        # differs from pyproject.toml.
        assert recorded.group(1) == floor.group(1)
        assert example_floor.group(1) == floor.group(1)

    def test_tables_match_the_literal_list(self, test_env):
        """Guard, green before and after: declaring a name must not change
        it. The list is literal on purpose."""
        model = test_env["model"]

        actual = {name: getattr(model, name)._meta.table_name
                  for name, _ in _model_classes()}

        assert actual == EXPECTED_TABLES


MIGRATION_017 = '017_add_media_content_columns'
CONTENT_COLUMNS = ('content_tags', 'nsfw_score')


def _forget_migration(model, version):
    """Take `version` out of the history, if a history exists at all."""
    if 'schema_migrations' in model.DB.get_tables():
        model.DB.execute_sql(
            "DELETE FROM schema_migrations WHERE version = ?", (version,))


def _recorded_versions(model):
    return {row[0] for row in model.DB.execute_sql(
        "SELECT version FROM schema_migrations").fetchall()}


@pytest.mark.sqlite_only
class TestMigration017:
    """`media.content_tags` and `media.nsfw_score` are in the model and the
    media analysis writes them, but no migration created them."""

    def test_adds_both_columns_and_is_idempotent(self, fresh_db, tmp_path,
                                                 monkeypatch, capsys):
        m = fresh_db["model"]
        built = _columns(m.DB, 'media')
        db = _media_db_without_content_columns(tmp_path)
        try:
            migration = _load_migration(MIGRATION_017 + '.py')
            monkeypatch.setattr(m, "DB", db)

            def rows():
                return db.execute_sql(
                    "SELECT id, expression_id, url, type, image_hash"
                    " FROM media ORDER BY id").fetchall()

            before = rows()

            migration.upgrade()
            capsys.readouterr()
            migration.upgrade()
            second_run = capsys.readouterr().out

            # The three rows, with the values they had.
            assert len(before) == 3
            assert rows() == before
            cols = _columns(db, 'media')
            # Same declared types as the table the model builds.
            assert ({name: cols.get(name) for name in CONTENT_COLUMNS}
                    == {name: built[name] for name in CONTENT_COLUMNS})
            assert db.execute_sql(
                "SELECT COUNT(*) FROM media").fetchone()[0] == 3
            assert db.execute_sql(
                "SELECT COUNT(*) FROM media"
                " WHERE content_tags IS NULL AND nsfw_score IS NULL"
            ).fetchone()[0] == 3
            assert db.execute_sql("PRAGMA foreign_key_check").fetchall() == []
            assert second_run.count('already exists') == 2
            assert chr(0x2014) not in second_run  # no em dash in messages
        finally:
            db.close()

    def test_an_alter_error_is_not_swallowed(self, fresh_db, tmp_path,
                                             monkeypatch):
        """Only the duplicate column is the idempotent case. Any other
        failure of the ALTER raises: swallowed, it would let the manager
        record 017 on a database that did not get the columns."""
        m = fresh_db["model"]
        db = peewee.SqliteDatabase(str(tmp_path / "old.db"),
                                   pragmas={'foreign_keys': 1})
        db.connect()
        try:
            db.execute_sql(
                "CREATE TABLE expression (id INTEGER PRIMARY KEY, url TEXT)")
            migration = _load_migration(MIGRATION_017 + '.py')
            monkeypatch.setattr(m, "DB", db)

            with pytest.raises(peewee.OperationalError,
                               match="no such table"):
                migration.upgrade()
        finally:
            db.close()

    def test_db_migrate_restores_them(self, fresh_db):
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        for column in CONTENT_COLUMNS:
            m.DB.execute_sql("ALTER TABLE media DROP COLUMN %s" % column)
        _forget_migration(m, MIGRATION_017)
        assert not set(CONTENT_COLUMNS) & set(_columns(m.DB, 'media'))

        ret = controller.DbController.migrate(core.Namespace())

        assert ret == 1
        assert set(CONTENT_COLUMNS) <= set(_columns(m.DB, 'media'))
        assert MIGRATION_017 in _recorded_versions(m)

    def test_a_database_that_has_them_only_records_the_version(self,
                                                               fresh_db):
        """The case of a database that already carries both columns: the
        migration leaves `media` as it is and enters the history."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        _forget_migration(m, MIGRATION_017)

        def media_ddl():
            return m.DB.execute_sql(
                "SELECT sql FROM sqlite_master"
                " WHERE type = 'table' AND name = 'media'").fetchone()[0]

        before = media_ddl()

        ret = controller.DbController.migrate(core.Namespace())

        assert ret == 1
        assert media_ddl() == before
        assert MIGRATION_017 in _recorded_versions(m)


MIGRATION_013 = '013_add_expression_indexes.py'

# The five column sequences that migration 013 serves, under its own names.
COMPOSITES_OF_013 = {
    'idx_expression_land_relevance': ('land_id', 'relevance', 'id'),
    'idx_expression_land_status': ('land_id', 'http_status'),
    'idx_expression_land_depth': ('land_id', 'depth'),
    'idx_expression_land_domain': ('land_id', 'domain_id'),
    'idx_expression_land_fetchm': ('land_id', 'fetch_method'),
}

# `expression` as a database imported from the legacy system had it: every
# column the composites need, and no index at all.
EXPRESSION_DDL_WITHOUT_INDEXES = """
CREATE TABLE expression (
    id INTEGER PRIMARY KEY,
    land_id INTEGER NOT NULL,
    url TEXT NOT NULL,
    domain_id INTEGER NOT NULL,
    http_status VARCHAR(3),
    relevance INTEGER,
    depth INTEGER,
    fetch_method VARCHAR(32)
)
"""


def _expression_db_without_indexes(tmp_path):
    db = peewee.SqliteDatabase(str(tmp_path / "old.db"),
                               pragmas={'foreign_keys': 1})
    db.connect()
    db.execute_sql(EXPRESSION_DDL_WITHOUT_INDEXES)
    return db


def _indexes(db, table):
    """{index name: (column, ...)} for every index of `table`."""
    found = {}
    for row in db.execute_sql("PRAGMA index_list('%s')" % table).fetchall():
        info = db.execute_sql("PRAGMA index_info('%s')" % row[1]).fetchall()
        found[row[1]] = tuple(col[2] for col in sorted(info))
    return found


def _indexed_twice(indexes):
    """{column sequence: [index names]} for each sequence indexed twice."""
    by_columns = {}
    for name, columns in indexes.items():
        by_columns.setdefault(columns, []).append(name)
    return {columns: sorted(names) for columns, names in by_columns.items()
            if len(names) > 1}


@pytest.mark.sqlite_only
class TestMigration013:
    """The model declares the five composites that migration 013 creates:
    on a database built by `db setup`, each column sequence was indexed
    twice, once under Peewee's name and once under the migration's."""

    def test_no_column_set_is_indexed_twice_after_setup(self, fresh_db):
        m = fresh_db["model"]
        migration = _load_migration(MIGRATION_013)

        migration.upgrade()

        indexes = _indexes(m.DB, 'expression')
        assert _indexed_twice(indexes) == {}
        # Skipping must not cost a composite: each sequence is still served.
        assert set(COMPOSITES_OF_013.values()) <= set(indexes.values())

    def test_a_table_without_indexes_gets_its_five_composites(
            self, fresh_db, tmp_path, monkeypatch):
        """Guard, green before and after: the reason migration 013 exists."""
        m = fresh_db["model"]
        db = _expression_db_without_indexes(tmp_path)
        try:
            migration = _load_migration(MIGRATION_013)
            monkeypatch.setattr(m, "DB", db)

            migration.upgrade()
            first = _indexes(db, 'expression')
            migration.upgrade()

            expected = dict(COMPOSITES_OF_013,
                            idx_expression_url=('url',),
                            idx_expression_domain_id=('domain_id',))
            assert first == expected
            assert _indexes(db, 'expression') == first
        finally:
            db.close()

    def test_a_partial_index_is_not_a_duplicate(self, fresh_db, tmp_path,
                                                monkeypatch):
        """Guard: an index restricted by a WHERE clause does not serve the
        queries of the composite, whatever its columns."""
        m = fresh_db["model"]
        db = _expression_db_without_indexes(tmp_path)
        try:
            db.execute_sql("CREATE INDEX deep_pages ON expression"
                           "(land_id, depth) WHERE depth > 0")
            migration = _load_migration(MIGRATION_013)
            monkeypatch.setattr(m, "DB", db)

            migration.upgrade()

            assert 'idx_expression_land_depth' in _indexes(db, 'expression')
        finally:
            db.close()

    def test_an_index_name_with_quotes_is_read(self, fresh_db, tmp_path,
                                               monkeypatch):
        """The names come from the file, which may be anybody's."""
        m = fresh_db["model"]
        db = _expression_db_without_indexes(tmp_path)
        try:
            db.execute_sql('CREATE INDEX "l\'index ""deep""" '
                           'ON expression(land_id, depth)')
            db.execute_sql('CREATE INDEX "l\'adresse" ON expression(url)')
            migration = _load_migration(MIGRATION_013)
            monkeypatch.setattr(m, "DB", db)

            migration.upgrade()

            names = {row[1] for row in db.execute_sql(
                "PRAGMA index_list('expression')").fetchall()}
            assert 'l\'index "deep"' in names
            assert not names & {'idx_expression_land_depth', 'idx_expression_url'}
            assert 'idx_expression_land_status' in names
        finally:
            db.close()

    def test_a_neighbouring_index_is_not_a_duplicate(self, fresh_db,
                                                     tmp_path, monkeypatch):
        """Guard: only the same columns in the same order make a duplicate.
        The table of a database built by an older `db setup` has the single
        `expression_land_id` and no composite; an index on (depth, land_id)
        serves other queries than one on (land_id, depth)."""
        m = fresh_db["model"]
        db = _expression_db_without_indexes(tmp_path)
        try:
            db.execute_sql(
                "CREATE INDEX expression_land_id ON expression(land_id)")
            db.execute_sql(
                "CREATE INDEX depth_then_land ON expression(depth, land_id)")
            migration = _load_migration(MIGRATION_013)
            monkeypatch.setattr(m, "DB", db)

            migration.upgrade()

            indexes = _indexes(db, 'expression')
            assert {name: indexes.get(name)
                    for name in COMPOSITES_OF_013} == COMPOSITES_OF_013
        finally:
            db.close()


class TestMigration001:
    """Migration 001 carried a second `MigrationManager`, runnable as a
    script, that recorded `executed_at` where `migrations/migrate.py`
    records `applied_at`: two managers, two histories that cannot be read
    by each other."""

    def test_carries_no_second_manager(self, test_env):
        name = '001_add_media_analysis.py'
        migration = _load_migration(name)
        source = (ROOT / "migrations" / name).read_text(encoding="utf-8")

        assert callable(migration.upgrade)
        assert callable(migration.downgrade)
        assert not hasattr(migration, 'MigrationManager')
        assert '__main__' not in source


def _numbered_migrations():
    """Versions of the numbered files of `migrations/`, in order."""
    return sorted(path.stem
                  for path in (ROOT / "migrations").glob("[0-9]*.py"))


def _record_every_migration(model):
    """Write a complete history by hand, so that `db migrate` finds no
    migration to run."""
    model.DB.execute_sql(
        "CREATE TABLE IF NOT EXISTS schema_migrations"
        " (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
    for version in _numbered_migrations():
        model.DB.execute_sql(
            "INSERT OR IGNORE INTO schema_migrations (version, applied_at)"
            " VALUES (?, 'by the test')", (version,))


def _fail_on(monkeypatch, db, fragment, exc):
    """Make `db.execute_sql` raise `exc` on a statement that contains
    `fragment`; every other statement runs."""
    real = db.execute_sql

    def execute_sql(sql, *args, **kwargs):
        if fragment in sql:
            raise exc
        return real(sql, *args, **kwargs)

    monkeypatch.setattr(db, "execute_sql", execute_sql)


@pytest.mark.sqlite_only
class TestMigrateColumnNet:
    """After the pending migrations, `db migrate` checks nine columns and
    adds the missing ones. The net stays: it repairs a database whose
    history says more than its columns. But a failure of the net was printed
    as a warning and the command still reported a success."""

    def test_a_failing_column_check_fails_the_command(self, fresh_db,
                                                      monkeypatch, capsys):
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        _record_every_migration(m)
        m.DB.execute_sql("ALTER TABLE expression DROP COLUMN validllm")
        _fail_on(monkeypatch, m.DB, "ADD COLUMN validllm",
                 peewee.OperationalError("disk I/O error"))
        capsys.readouterr()

        ret = controller.DbController.migrate(core.Namespace())

        out = capsys.readouterr().out
        assert ret == 0, out
        assert "[migrate] Error: columns check failed: disk I/O error" in out
        assert 'validllm' not in _columns(m.DB, 'expression')

    @pytest.mark.parametrize('table,column', [
        ('expression', 'validllm'),
        ('land', 'fullhtml'),
        ('expressionlink', 'context'),
    ])
    def test_the_net_restores_a_missing_column(self, fresh_db, capsys,
                                               table, column):
        """Guard, green before and after: one column per table of the net,
        on a history that leaves no migration to add it."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        _record_every_migration(m)
        m.DB.execute_sql("ALTER TABLE %s DROP COLUMN %s" % (table, column))
        assert column not in _columns(m.DB, table)
        capsys.readouterr()

        ret = controller.DbController.migrate(core.Namespace())

        out = capsys.readouterr().out
        assert ret == 1, out
        assert column in _columns(m.DB, table)
        assert "[migrate] Added missing column %s.%s" % (table, column) in out
        assert "Applying migration" not in out

    def test_a_failing_migration_is_not_swallowed(self, fresh_db,
                                                  monkeypatch):
        """Guard, green before and after. Nothing catches the exception
        between the controller and the interpreter: the process ends on a
        traceback and exits 1, and the version is not recorded."""
        m = fresh_db["model"]
        cli = fresh_db["cli"]
        for column in CONTENT_COLUMNS:
            m.DB.execute_sql("ALTER TABLE media DROP COLUMN %s" % column)
        _forget_migration(m, MIGRATION_017)
        _fail_on(monkeypatch, m.DB, "ADD COLUMN content_tags",
                 RuntimeError("boom"))

        with pytest.raises(RuntimeError, match="boom"):
            cli.command_run({'object': 'db', 'verb': 'migrate'})

        assert 'content_tags' not in _columns(m.DB, 'media')
        assert MIGRATION_017 not in _recorded_versions(m)


def _applying_lines(out):
    return [line for line in out.splitlines()
            if line.startswith("Applying migration ")]


class TestSetupRecordsVersions:
    """`db setup` builds the schema of the last migration without running
    any, and left no history: the next `db migrate` replayed every migration
    on tables that already had what they add."""

    def test_setup_records_every_migration(self, fresh_db):
        m = fresh_db["model"]

        assert 'schema_migrations' in m.DB.get_tables()
        assert sorted(_recorded_versions(m)) == _numbered_migrations()
        assert len(_numbered_migrations()) >= 17

    def test_setup_resets_a_stale_history(self, fresh_db):
        """A history left by an earlier life of the file does not survive
        `db setup`: neither a version this code does not know, nor the
        `executed_at` column that the second manager of migration 001
        wrote."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        m.DB.execute_sql("DROP TABLE IF EXISTS schema_migrations")
        m.DB.execute_sql(
            "CREATE TABLE schema_migrations"
            " (version TEXT PRIMARY KEY, executed_at TEXT NOT NULL)")
        m.DB.execute_sql(
            "INSERT INTO schema_migrations (version, executed_at)"
            " VALUES ('999_from_elsewhere', 'by the test')")

        ret = controller.DbController.setup(core.Namespace())

        assert ret == 1
        assert sorted(_recorded_versions(m)) == _numbered_migrations()
        assert set(_columns(m.DB, 'schema_migrations')) == {
            'version', 'applied_at'}

    def test_a_failed_recording_keeps_the_former_history(self, fresh_db,
                                                         monkeypatch):
        """The history is replaced in one transaction: a failure while the
        versions are written does not leave the file without any."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        before = _recorded_versions(m)
        _fail_on(monkeypatch, m.DB, "INSERT INTO schema_migrations",
                 RuntimeError("boom"))

        with pytest.raises(RuntimeError, match="boom"):
            controller.DbController.setup(core.Namespace())

        assert _recorded_versions(m) == before

    def test_a_cancelled_setup_keeps_the_history(self, fresh_db,
                                                 monkeypatch):
        """A refused confirmation changes nothing. Written before it, the
        versions would declare current a database that is behind and was
        not rebuilt."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        pending = _lag_behind(m, '014')
        before = _recorded_versions(m)
        monkeypatch.setattr(controller.core, "confirm", lambda msg: False)

        ret = controller.DbController.setup(core.Namespace())

        assert ret == 0
        assert _recorded_versions(m) == before
        assert not set(pending) & before

    def test_migrate_after_setup_applies_nothing(self, fresh_db, capsys):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        capsys.readouterr()

        ret = controller.DbController.migrate(core.Namespace())

        out = capsys.readouterr().out
        assert ret == 1
        assert _applying_lines(out) == []

    @pytest.mark.sqlite_only
    def test_migrate_replays_everything_on_an_empty_history(self, fresh_db,
                                                            capsys):
        """Guard, green before and after: what the `db migrate` tests of
        `tests/test_01_installation.py` covered without saying so, as long
        as `db setup` left the history empty."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        if 'schema_migrations' in m.DB.get_tables():
            m.DB.execute_sql("DELETE FROM schema_migrations")
        capsys.readouterr()

        ret = controller.DbController.migrate(core.Namespace())

        out = capsys.readouterr().out
        assert ret == 1
        assert _applying_lines(out) == [
            "Applying migration %s..." % version
            for version in _numbered_migrations()]
        assert len(_applying_lines(out)) >= 17
        assert sorted(_recorded_versions(m)) == _numbered_migrations()

    @pytest.mark.sqlite_only
    def test_setup_indexes_what_the_migrations_index(self, fresh_db):
        """`db setup` records every migration as applied, so an index that
        only a migration creates is missing from every new database. Column
        sequences are compared, not names: the model and the migrations
        name some indexes differently."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        tables = sorted(set(m.DB.get_tables()) - {'schema_migrations'})
        after_setup = {table: set(_indexes(m.DB, table).values())
                       for table in tables}
        m.DB.execute_sql("DELETE FROM schema_migrations")

        assert controller.DbController.migrate(core.Namespace()) == 1

        missing = {}
        for table in tables:
            only_migrated = (set(_indexes(m.DB, table).values())
                             - after_setup[table])
            if only_migrated:
                missing[table] = sorted(only_migrated)
        assert missing == {}

    @pytest.mark.sqlite_only
    def test_the_embedding_model_index_keeps_its_migration_name(self,
                                                                fresh_db):
        """Declared by the model under the name migration 003 gives it: a
        database that gets it from both has it once."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        def on_model_name():
            return sorted(
                name for name, columns
                in _indexes(m.DB, 'paragraph_embedding').items()
                if columns == ('model_name',))

        assert on_model_name() == ['idx_pemb_model']
        m.DB.execute_sql("DELETE FROM schema_migrations")
        assert controller.DbController.migrate(core.Namespace()) == 1
        assert on_model_name() == ['idx_pemb_model']
        # The other way round: the table of migration 003, then the model.
        m.DB.execute_sql("DROP TABLE paragraph_embedding")
        _load_migration('003_add_embedding_tables.py').upgrade()
        m.DB.create_tables([m.ParagraphEmbedding])
        assert on_model_name() == ['idx_pemb_model']

    @pytest.mark.parametrize('verb', ['setup', 'migrate'])
    def test_a_missing_manager_fails_the_command(self, fresh_db, monkeypatch,
                                                 capsys, verb):
        """Without `migrations/migrate.py` neither command can record a
        level. `db setup` says so before it drops anything."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="kept", desc="d", lang=["fr"]))
        # raising=False: before the lookup was a function of the module the
        # patch did nothing, and the test failed on the return code.
        monkeypatch.setattr(controller, "_migration_module", lambda: None,
                            raising=False)
        capsys.readouterr()

        ret = getattr(controller.DbController, verb)(core.Namespace())

        out = capsys.readouterr().out
        assert ret == 0, out
        assert ("[%s] Error: unable to locate migration manager module"
                % verb) in out
        assert m.Land.get_or_none(m.Land.name == "kept") is not None


@pytest.fixture()
def rebound(fresh_db):
    """Let a test point `model.DB` at another file, or close it: the
    database of `fresh_db` is bound again afterwards."""
    model = fresh_db["model"]
    path = model.DB.database
    yield fresh_db
    if not model.DB.is_closed():
        model.DB.close()
    model.DB.init(path, pragmas=model.SQLITE_PRAGMAS)


def _lag_behind(model, level):
    """Take every version after the migration numbered `level` out of the
    history; return those versions, in order."""
    model.DB.execute_sql(
        "DELETE FROM schema_migrations WHERE substr(version, 1, 3) > ?",
        (level,))
    return _after(level)


def _after(level):
    """The migration versions numbered after `level`, in order: what a
    history cut at `level` has pending, whatever the last migration is."""
    return [version for version in _numbered_migrations()
            if version[:3] > level]


def _land(env, name):
    env["controller"].LandController.create(
        env["core"].Namespace(name=name, desc="d", lang=["fr"]))


def _list(env, name=None):
    args = {'object': 'land', 'verb': 'list'}
    if name:
        args['name'] = name
    return env["cli"].command_run(args)


class _BrokenConnection:
    """Stand-in for the connection that reads the level: it opens, fails on
    its first statement and remembers whether it was closed."""

    def __init__(self):
        self.closed = False

    def execute(self, sql, *args):
        raise sqlite3.OperationalError("disk I/O error")

    def close(self):
        self.closed = True


class TestLevelCheck:
    """No command read the history. A database behind the code was used as
    it was and failed on the first column it lacked; an empty file ended on
    `no such table: land`."""

    # The levels of the two databases read on 2026-11-26.
    @pytest.mark.parametrize('level', ['014', '016'])
    def test_a_lagging_database_is_refused(self, fresh_db, monkeypatch,
                                           capsys, level):
        m = fresh_db["model"]
        cli = fresh_db["cli"]
        _land(fresh_db, "lagging")
        pending = _lag_behind(m, level)
        optimized = []
        monkeypatch.setattr(cli, "_refresh_planner_statistics",
                            lambda: optimized.append(1))
        capsys.readouterr()

        ret = _list(fresh_db, "lagging")

        out = capsys.readouterr().out
        assert ret == 0, out
        lines = out.splitlines()
        assert len(lines) == 1, out
        assert "%d migration(s) pending" % len(pending) in lines[0]
        assert "first %s" % pending[0] in lines[0]
        assert "db migrate" in lines[0]
        assert m.DB.database in lines[0]
        # A refused database is not handed to PRAGMA optimize.
        assert optimized == []

    def test_a_database_without_history_is_behind(self, fresh_db, capsys):
        """The case of a database built by `db setup` before it recorded
        anything: every migration is pending, `db migrate` is the answer."""
        m = fresh_db["model"]
        _land(fresh_db, "old_setup")
        m.DB.execute_sql("DROP TABLE schema_migrations")
        capsys.readouterr()

        ret = _list(fresh_db, "old_setup")

        out = capsys.readouterr().out
        assert ret == 0, out
        assert ("%d migration(s) pending, first %s"
                % (len(_numbered_migrations()), _numbered_migrations()[0])
                ) in out
        assert "db migrate" in out

    def test_an_empty_file_is_told_to_run_setup(self, rebound, tmp_path,
                                                capsys):
        cli = rebound["cli"]
        empty = tmp_path / "empty.db"
        empty.write_bytes(b"")
        cli._switch_database(str(empty))
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert ret == 0, out
        lines = out.splitlines()
        assert len(lines) == 1, out
        assert "db setup" in lines[0]
        assert "db migrate" not in lines[0]

        # What the line asks for is enough: the next command runs.
        assert cli.command_run({'object': 'db', 'verb': 'setup'}) == 1
        capsys.readouterr()
        _list(rebound)
        assert capsys.readouterr().out.splitlines() == ["No land created"]

    def test_an_unknown_version_warns_and_runs(self, fresh_db, capsys):
        """A database migrated by a later revision is not refused: this
        code cannot tell what the unknown migration changed."""
        m = fresh_db["model"]
        _land(fresh_db, "ahead")
        m.DB.execute_sql(
            "INSERT INTO schema_migrations (version, applied_at)"
            " VALUES ('999_from_later', 'by the test')")
        capsys.readouterr()

        ret = _list(fresh_db, "ahead")

        out = capsys.readouterr().out
        assert ret == 1, out
        warnings = [line for line in out.splitlines() if 'Warning' in line]
        assert len(warnings) == 1, out
        assert "999_from_later" in warnings[0]
        assert "ahead" in out.replace(warnings[0], "")

    def test_an_unknown_version_does_not_hide_a_pending_one(self, fresh_db,
                                                            capsys):
        """Ahead by one version and behind by another: the pending
        migration decides, and the command does not run."""
        m = fresh_db["model"]
        _land(fresh_db, "both")
        pending = _lag_behind(m, '016')
        m.DB.execute_sql(
            "INSERT INTO schema_migrations (version, applied_at)"
            " VALUES ('999_from_later', 'by the test')")
        capsys.readouterr()

        ret = _list(fresh_db, "both")

        out = capsys.readouterr().out
        assert ret == 0, out
        lines = out.splitlines()
        assert len(lines) == 1, out
        assert ("%d migration(s) pending, first %s"
                % (len(pending), pending[0])) in lines[0]
        assert "db migrate" in lines[0]

    def test_a_level_that_cannot_be_read_is_refused(self, fresh_db,
                                                    monkeypatch, capsys):
        """Without `migrations/migrate.py` the level is unknown: the command
        does not run on a schema that nothing vouches for."""
        controller = fresh_db["controller"]
        _land(fresh_db, "unread")
        monkeypatch.setattr(controller, "_migration_module", lambda: None)
        capsys.readouterr()

        ret = _list(fresh_db, "unread")

        out = capsys.readouterr().out
        assert ret == 0, out
        assert out.splitlines() == [
            "[schema] Error: unable to locate migration manager module"]

    @pytest.mark.sqlite_only
    def test_a_read_error_is_one_line_and_a_refusal(self, fresh_db,
                                                    monkeypatch, capsys):
        """An error of the read is neither a traceback nor a reason to run
        the command, and the connection that met it is closed."""
        m = fresh_db["model"]
        controller = fresh_db["controller"]
        _land(fresh_db, "unreadable")
        opened = []

        def connect(*args, **kwargs):
            opened.append(_BrokenConnection())
            return opened[-1]

        monkeypatch.setattr(
            controller._migration_module(), "sqlite3",
            types.SimpleNamespace(connect=connect, Error=sqlite3.Error))
        capsys.readouterr()

        ret = _list(fresh_db, "unreadable")

        out = capsys.readouterr().out
        assert ret == 0, out
        assert out.splitlines() == [
            "[schema] %s: cannot read the schema level (disk I/O error)"
            % m.DB.database]
        assert [connection.closed for connection in opened] == [True]

    def test_a_file_that_is_not_a_database_is_refused_in_one_line(
            self, rebound, tmp_path, capsys):
        """The same refusal, with an error that SQLite raises by itself."""
        cli = rebound["cli"]
        text = tmp_path / "notes.db"
        text.write_text("this is not a database\n" * 20, encoding="utf-8")
        before = text.read_bytes()
        cli._switch_database(str(text))
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert ret == 0, out
        assert out.splitlines() == [
            "[schema] %s: cannot read the schema level"
            " (file is not a database)" % text]
        assert text.read_bytes() == before

    def test_a_current_database_prints_nothing_more(self, fresh_db, capsys):
        """Guard, green before and after: the check is silent on a database
        at its level."""
        _land(fresh_db, "current")
        capsys.readouterr()

        ret = _list(fresh_db, "current")

        out = capsys.readouterr().out
        assert ret == 1, out
        assert "[schema]" not in out

    @pytest.mark.parametrize('verb,marker', [
        ('setup', "Model created, setup complete"),
        pytest.param('migrate', "Applying migration %s..." % MIGRATION_017,
                     marks=pytest.mark.sqlite_only),
    ])
    def test_setup_and_migrate_are_exempt(self, fresh_db, capsys, verb,
                                          marker):
        """Guard, green before and after: the two commands that bring a
        database to its level run on a database that is not there."""
        m = fresh_db["model"]
        cli = fresh_db["cli"]
        _lag_behind(m, '016')
        capsys.readouterr()

        ret = cli.command_run({'object': 'db', 'verb': verb})

        out = capsys.readouterr().out
        assert ret == 1, out
        assert marker in out
        assert "[schema]" not in out
        assert sorted(_recorded_versions(m)) == _numbered_migrations()

    def test_search_check_is_exempt(self, rebound, tmp_path, capsys):
        """Guard, green before and after: `search check` reads the settings
        and never opened the database. On an empty file it answers as it
        did, and the file stays empty."""
        cli = rebound["cli"]
        empty = tmp_path / "empty.db"
        empty.write_bytes(b"")
        cli._switch_database(str(empty))
        capsys.readouterr()

        ret = cli.command_run({'object': 'search', 'verb': 'check'})

        out = capsys.readouterr().out
        assert ret == 1, out
        assert "Provider" in out
        assert "[schema]" not in out
        assert empty.stat().st_size == 0


def _file_state(path):
    """(size, SHA-256, journal mode) of a database file. The mode is byte 18
    of the header: 1 for a rollback journal, 2 for WAL."""
    data = Path(path).read_bytes()
    mode = {1: 'delete', 2: 'wal'}.get(data[18]) if len(data) > 18 else None
    return len(data), hashlib.sha256(data).hexdigest(), mode


@pytest.mark.sqlite_only
class TestRefusalLeavesTheFileAlone:
    """Opening the engine connection is a write: it creates an absent file,
    gives an empty one its first page and turns a rollback-journal database
    into a WAL one, for good. The level is therefore read before that
    connection opens, through a read-only one.

    A read-only connection still leaves a -shm and a -wal file next to a
    WAL database, and fails where it cannot create them. A database whose
    -wal file holds no frame is read as immutable, which creates nothing;
    frames that wait in a -wal file are read, and left where they are."""

    def test_a_cleanly_closed_wal_database_gets_no_side_file(self, rebound,
                                                             capsys):
        m = rebound["model"]
        path = m.DB.database
        m.DB.close()
        other = sqlite3.connect(path)
        try:
            other.execute("DELETE FROM schema_migrations"
                          " WHERE substr(version, 1, 3) > '014'")
            other.commit()
        finally:
            other.close()
        before = _file_state(path)
        folder = sorted(os.listdir(os.path.dirname(path)))
        assert before[2] == 'wal'
        assert not os.path.exists(path + '-wal')
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        # Neither -wal nor -shm next to it.
        assert sorted(os.listdir(os.path.dirname(path))) == folder
        assert _file_state(path) == before
        assert m.DB.is_closed()
        assert ret == 0, out
        assert "%d migration(s) pending" % len(_after('014')) in out

    @pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                        reason="root writes in a folder it may not write")
    @pytest.mark.parametrize("empty_wal", [False, True],
                             ids=["no-wal", "empty-wal"])
    def test_a_wal_database_is_read_where_nothing_may_be_created(
            self, rebound, tmp_path, capsys, empty_wal):
        """In a writable folder a connection that may write, or a plain
        read-only one, deletes the -shm and -wal files it created when it
        closes: the folder looks untouched. Where nothing may be created,
        such as a mount that refuses the shared memory of SQLite, only the
        immutable read gets the level."""
        m = rebound["model"]
        source = m.DB.database
        _lag_behind(m, '016')
        m.DB.close()
        folder = tmp_path / "read-only"
        folder.mkdir()
        copy = folder / "mwi.db"
        shutil.copy2(source, str(copy))
        if empty_wal:
            Path(str(copy) + '-wal').write_bytes(b"")
        before = _file_state(copy)
        assert before[2] == 'wal'
        listing = sorted(os.listdir(str(folder)))
        m.DB.init(str(copy), pragmas=m.SQLITE_PRAGMAS)
        capsys.readouterr()
        folder.chmod(0o500)
        try:
            ret = _list(rebound)
        finally:
            folder.chmod(0o700)

        out = capsys.readouterr().out
        assert ret == 0, out
        assert ("%d migration(s) pending, first %s"
                % (len(_after('016')), MIGRATION_017)) in out
        assert sorted(os.listdir(str(folder))) == listing
        assert _file_state(copy) == before

    def test_a_hot_journal_is_named_and_left_alone(self, rebound, tmp_path,
                                                   capsys):
        """A rollback-journal database copied while its writer was in the
        middle of a transaction, as a crash leaves it. The read-only read
        refuses to roll the journal back, and the refusal says what to do;
        an immutable read would have ignored the journal."""
        m = rebound["model"]
        m.DB.close()
        folder = tmp_path / "crashed"
        folder.mkdir()
        source = str(tmp_path / "writer.db")
        writer = sqlite3.connect(source, isolation_level=None)
        try:
            writer.execute("PRAGMA journal_mode=delete")
            # A small cache makes the transaction write pages to the main
            # file before it commits, which turns its journal hot.
            writer.execute("PRAGMA cache_size=5")
            writer.execute("CREATE TABLE land (id INTEGER PRIMARY KEY, b BLOB)")
            writer.execute("CREATE TABLE schema_migrations (version TEXT)")
            writer.executemany("INSERT INTO land (b) VALUES (randomblob(3000))",
                               [()] * 200)
            writer.execute("BEGIN")
            writer.execute("UPDATE land SET b = randomblob(3000)")
            copy = str(folder / "mwi.db")
            shutil.copy2(source, copy)
            shutil.copy2(source + '-journal', copy + '-journal')
            writer.execute("ROLLBACK")
        finally:
            writer.close()
        before = _file_state(copy)
        journal = Path(copy + '-journal').read_bytes()
        assert before[2] == 'delete' and journal
        m.DB.init(copy, pragmas=m.SQLITE_PRAGMAS)
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert ret == 0, out
        assert "an interrupted transaction left %s-journal" % copy in out
        assert "sqlite3" in out
        assert _file_state(copy) == before
        assert Path(copy + '-journal').read_bytes() == journal
        assert sorted(os.listdir(str(folder))) == ["mwi.db", "mwi.db-journal"]

    def test_frames_waiting_in_the_wal_are_read_and_left_there(
            self, rebound, tmp_path, capsys):
        """The copy of a database taken while its writer is open: the commit
        that puts the history behind lives in the -wal file only. An
        immutable read would miss it; a connection allowed to write would
        move it into the main file when it closes."""
        m = rebound["model"]
        source = m.DB.database
        m.DB.close()
        folder = tmp_path / "copied"
        folder.mkdir()
        copy = str(folder / "mwi.db")
        writer = sqlite3.connect(source)
        try:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("DELETE FROM schema_migrations"
                           " WHERE substr(version, 1, 3) > '014'")
            writer.commit()
            shutil.copy2(source, copy)
            shutil.copy2(source + '-wal', copy + '-wal')
        finally:
            writer.close()
        before = _file_state(copy)
        frames = Path(copy + '-wal').read_bytes()
        assert frames
        m.DB.init(copy, pragmas=m.SQLITE_PRAGMAS)
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert _file_state(copy) == before
        assert Path(copy + '-wal').read_bytes() == frames
        assert m.DB.is_closed()
        assert ret == 0, out
        assert "%d migration(s) pending" % len(_after('014')) in out

    def test_an_empty_file_is_not_opened_whatever_lies_next_to_it(
            self, rebound, tmp_path, capsys):
        """The empty file comes first: read next to a -wal file that holds
        frames, it would have SQLite delete that file."""
        m = rebound["model"]
        source = m.DB.database
        m.DB.close()
        folder = tmp_path / "alone"
        folder.mkdir()
        empty = folder / "empty.db"
        empty.write_bytes(b"")
        writer = sqlite3.connect(source)
        try:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("DELETE FROM schema_migrations")
            writer.commit()
            shutil.copy2(source + '-wal', str(empty) + '-wal')
        finally:
            writer.close()
        frames = Path(str(empty) + '-wal').read_bytes()
        assert frames
        m.DB.init(str(empty), pragmas=m.SQLITE_PRAGMAS)
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert sorted(os.listdir(str(folder))) == ["empty.db", "empty.db-wal"]
        assert empty.stat().st_size == 0
        assert Path(str(empty) + '-wal').read_bytes() == frames
        assert ret == 0, out
        assert "db setup" in out

    def test_a_path_with_a_space_and_a_hash_is_read(self, rebound, tmp_path,
                                                    capsys):
        """The path goes into a URI. Left as it is, `#` would end it, `?`
        would open its options and `%41` would read as `A`: the level of
        another path would be looked for."""
        m = rebound["model"]
        source = m.DB.database
        _lag_behind(m, '016')
        m.DB.close()
        folder = tmp_path / "Mon Drive #1" / "100%41?"
        folder.mkdir(parents=True)
        odd = folder / "mwi.db"
        shutil.copy2(source, str(odd))
        m.DB.init(str(odd), pragmas=m.SQLITE_PRAGMAS)
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert ret == 0, out
        assert ("%d migration(s) pending, first %s"
                % (len(_after('016')), MIGRATION_017)) in out
        assert str(odd) in out
        assert sorted(os.listdir(str(folder))) == ["mwi.db"]

    def test_a_rollback_journal_database_is_not_turned_into_wal(
            self, rebound, capsys):
        m = rebound["model"]
        path = m.DB.database
        m.DB.close()
        other = sqlite3.connect(path)
        try:
            assert other.execute(
                "PRAGMA journal_mode=delete").fetchone()[0] == 'delete'
            other.execute("DELETE FROM schema_migrations"
                          " WHERE substr(version, 1, 3) > '014'")
            other.commit()
        finally:
            other.close()
        before = _file_state(path)
        folder = sorted(os.listdir(os.path.dirname(path)))
        assert before[2] == 'delete'
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert _file_state(path) == before
        # Neither -wal nor -shm nor -journal next to it.
        assert sorted(os.listdir(os.path.dirname(path))) == folder
        assert m.DB.is_closed()
        assert ret == 0, out
        assert "%d migration(s) pending" % len(_after('014')) in out

    def test_an_empty_file_stays_empty(self, rebound, tmp_path):
        m = rebound["model"]
        cli = rebound["cli"]
        folder = tmp_path / "alone"
        folder.mkdir()
        empty = folder / "empty.db"
        empty.write_bytes(b"")
        cli._switch_database(str(empty))

        ret = _list(rebound)

        assert empty.stat().st_size == 0
        assert sorted(os.listdir(str(folder))) == ["empty.db"]
        assert m.DB.is_closed()
        assert ret == 0

    def test_an_absent_path_is_not_created(self, rebound, tmp_path, capsys):
        """The default database of an installation where `db setup` never
        ran. `--db` already refuses an absent path by itself."""
        m = rebound["model"]
        folder = tmp_path / "alone"
        folder.mkdir()
        absent = folder / "mwi.db"
        m.DB.close()
        m.DB.init(str(absent), pragmas=m.SQLITE_PRAGMAS)
        capsys.readouterr()

        ret = _list(rebound)

        out = capsys.readouterr().out
        assert os.listdir(str(folder)) == []
        assert m.DB.is_closed()
        assert ret == 0, out
        assert "db setup" in out


# The keys to `expression` that three deletes count on, as
# `model.missing_cascades` names them.
CASCADES_TO_EXPRESSION = {
    'expressionlink': ['expressionlink.source_id',
                       'expressionlink.target_id'],
    'media': ['media.expression_id'],
    'paragraph': ['paragraph.expression_id'],
    'taggedcontent': ['taggedcontent.expression_id'],
}

# `taggedcontent` with its key to `expression`, but without ON DELETE.
TAGGEDCONTENT_DDL_WITHOUT_CASCADE = """
CREATE TABLE taggedcontent (
    id INTEGER PRIMARY KEY,
    tag_id INTEGER NOT NULL REFERENCES tag(id) ON DELETE CASCADE,
    expression_id INTEGER NOT NULL REFERENCES expression(id),
    text TEXT NOT NULL, from_char INTEGER NOT NULL, to_char INTEGER NOT NULL
)
"""


def _rebuild_without_keys(model, table):
    """Recreate `table` the way CREATE TABLE AS does, as the `downgrade()`
    of migration 001 does for `media`: its columns and its rows, no key."""
    model.DB.execute_sql(
        "CREATE TABLE %s_copy AS SELECT * FROM %s" % (table, table))
    model.DB.execute_sql("DROP TABLE %s%s" % (
        table, " CASCADE" if model.on_postgresql() else ""))
    model.DB.execute_sql(
        "ALTER TABLE %s_copy RENAME TO %s" % (table, table))


def _rows_without_expression(model, table):
    return model.DB.execute_sql(
        "SELECT COUNT(*) FROM %s WHERE expression_id NOT IN"
        " (SELECT id FROM expression)" % table).fetchone()[0]


@pytest.fixture()
def dedup_rules(monkeypatch):
    """force_https + strip_www + strip, the collision configuration of
    tests/test_38_normalize_pipeline.py."""
    from mwi import url_normalizer
    monkeypatch.setattr(url_normalizer.settings, 'url_normalization',
                        {'force_https': True, 'strip_www': True,
                         'trailing_slash': 'strip'}, raising=False)


def _land_with_children(env, *tables):
    """Land `L` with three expressions, each carrying one row of every table
    in `tables` ('media', 'taggedcontent'). `land normalize` merges
    `duplicate` into `canonical` under `dedup_rules`; `--maxrel=1` deletes
    `crawled`; `--prune-orphans` deletes `duplicate`, uncrawled at depth 1
    with no incoming link.

    One kind of child at a time on purpose: a duplicate that carries a
    tagged excerpt may stop being merged at all, and the media case must
    not depend on it."""
    model = env["model"]
    _land(env, "L")
    land = model.Land.get(model.Land.name == "L")
    domain = model.Domain.create(name="a.eu")
    tag = model.Tag.create(land=land, name="t", sorting=0, color="#000000")
    rows = {
        'canonical': model.Expression.create(
            land=land, domain=domain, url="https://a.eu/p", depth=0,
            relevance=1),
        'duplicate': model.Expression.create(
            land=land, domain=domain, url="http://www.a.eu/p", depth=1,
            relevance=1),
        'crawled': model.Expression.create(
            land=land, domain=domain, url="https://a.eu/q", depth=0,
            relevance=0, fetched_at=datetime.now()),
    }
    for expression in rows.values():
        if 'media' in tables:
            model.Media.create(expression=expression,
                               url="https://a.eu/i.png", type="img")
        if 'taggedcontent' in tables:
            model.TaggedContent.create(tag=tag, expression=expression,
                                       text="x", from_char=0, to_char=1)
    return rows


# (verb, arguments, the expression the real run deletes, what the
# simulation prints)
DELETES_THAT_CASCADE = [
    pytest.param('normalize', {}, 'duplicate', "Would renamed: 0, merged: 1",
                 id="normalize"),
    pytest.param('delete', {'maxrel': 1}, 'crawled',
                 "[dry-run] 1 crawled expression(s) with relevance < 1",
                 id="delete_maxrel"),
    pytest.param('delete', {'maxrel': None, 'prune_orphans': True},
                 'duplicate', "[dry-run] 1 uncrawled orphan(s) would be pruned",
                 id="delete_prune_orphans"),
]


class TestCascadeGuard:
    """`land normalize`, `land delete --maxrel` and `--prune-orphans` delete
    expressions and count on ON DELETE CASCADE to take their links, media,
    paragraphs and tagged excerpts with them. The model declares those
    cascades; only the file says whether a table has them."""

    def test_a_model_built_database_misses_no_cascade(self, fresh_db):
        assert fresh_db["model"].missing_cascades() == []

    @pytest.mark.parametrize('table', sorted(CASCADES_TO_EXPRESSION))
    def test_a_table_rebuilt_without_keys_is_named(self, fresh_db, table):
        m = fresh_db["model"]
        _rebuild_without_keys(m, table)

        assert m.missing_cascades() == CASCADES_TO_EXPRESSION[table]

    def test_a_key_that_does_not_cascade_is_named(self, fresh_db):
        m = fresh_db["model"]
        m.DB.execute_sql("DROP TABLE taggedcontent")
        m.DB.execute_sql(TAGGEDCONTENT_DDL_WITHOUT_CASCADE)

        assert m.missing_cascades() == ['taggedcontent.expression_id']

    @pytest.mark.parametrize('table', ['media', 'taggedcontent'])
    @pytest.mark.parametrize('verb,arguments,doomed,simulated',
                             DELETES_THAT_CASCADE)
    def test_a_database_without_cascades_is_refused(
            self, fresh_db, dedup_rules, tmp_path, capsys, table, verb,
            arguments, doomed, simulated):
        m = fresh_db["model"]
        core = fresh_db["core"]
        rows = _land_with_children(fresh_db, table)
        assert m.DB.execute_sql(
            "SELECT COUNT(*) FROM %s" % table).fetchone()[0] == 3
        _rebuild_without_keys(m, table)
        if verb == 'normalize':
            arguments = dict(arguments,
                             mapping_out=str(tmp_path / "mapping.csv"))
        capsys.readouterr()

        ret = getattr(fresh_db["controller"].LandController, verb)(
            core.Namespace(name="L", **arguments))

        out = capsys.readouterr().out
        assert _rows_without_expression(m, table) == 0, out
        assert m.Expression.get_or_none(
            m.Expression.id == rows[doomed].id) is not None
        assert ret == 0, out
        assert len(out.splitlines()) == 1, out
        assert CASCADES_TO_EXPRESSION[table][0] in out
        # Refused before the mapping file is opened.
        assert not (tmp_path / "mapping.csv").exists()

    @pytest.mark.parametrize('verb,arguments,doomed,simulated',
                             DELETES_THAT_CASCADE)
    def test_dry_run_warns_and_simulates(self, fresh_db, dedup_rules, capsys,
                                         verb, arguments, doomed, simulated):
        m = fresh_db["model"]
        core = fresh_db["core"]
        _land_with_children(fresh_db, 'media')
        _rebuild_without_keys(m, 'media')
        capsys.readouterr()

        ret = getattr(fresh_db["controller"].LandController, verb)(
            core.Namespace(name="L", dry_run='TRUE', **arguments))

        out = capsys.readouterr().out
        assert ret == 1, out
        assert 'media.expression_id' in out.splitlines()[0]
        assert simulated in out
        assert m.Expression.select().count() == 3

    @pytest.mark.parametrize('arguments', [
        pytest.param({'maxrel': 1}, id="maxrel"),
        pytest.param({'maxrel': None, 'prune_orphans': True},
                     id="prune_orphans"),
    ])
    def test_delete_refuses_before_it_asks_for_confirmation(
            self, fresh_db, monkeypatch, capsys, arguments):
        """Nobody is asked to confirm a delete that will not run."""
        m = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        _land_with_children(fresh_db, 'media')
        _rebuild_without_keys(m, 'media')

        def confirm(message):
            raise AssertionError("confirmation asked: %s" % message)

        monkeypatch.setattr(controller.core, "confirm", confirm)
        capsys.readouterr()

        ret = controller.LandController.delete(
            core.Namespace(name="L", **arguments))

        out = capsys.readouterr().out
        assert ret == 0, out
        assert 'media.expression_id' in out
        assert m.Expression.select().count() == 3

    @pytest.mark.parametrize('arguments', [
        pytest.param({'maxrel': 1}, id="maxrel"),
        pytest.param({'maxrel': None, 'prune_orphans': True},
                     id="prune_orphans"),
    ])
    def test_force_does_not_skip_the_refusal(self, fresh_db, capsys,
                                             arguments):
        """--force skips the question, not the cascade check."""
        m = fresh_db["model"]
        core = fresh_db["core"]
        _land_with_children(fresh_db, 'media')
        _rebuild_without_keys(m, 'media')
        capsys.readouterr()

        ret = fresh_db["controller"].LandController.delete(
            core.Namespace(name="L", force=True, **arguments))

        out = capsys.readouterr().out
        assert ret == 0, out
        assert 'media.expression_id' in out
        assert m.Expression.select().count() == 3

    def test_deleting_a_whole_land_is_not_guarded(self, fresh_db, capsys):
        """Guard, green before and after: the recursive delete of a land
        removes the dependent rows by queries of its own and does not count
        on the cascades of the file."""
        m = fresh_db["model"]
        core = fresh_db["core"]
        _land_with_children(fresh_db, 'media', 'taggedcontent')
        for table in ('media', 'taggedcontent'):
            _rebuild_without_keys(m, table)
        capsys.readouterr()

        ret = fresh_db["controller"].LandController.delete(
            core.Namespace(name="L", maxrel=None))

        out = capsys.readouterr().out
        assert ret == 1, out
        assert "Land L deleted" in out
        assert m.Expression.select().count() == 0
        for table in ('media', 'taggedcontent'):
            assert _rows_without_expression(m, table) == 0


@pytest.mark.skipif(not ON_POSTGRESQL, reason="about a PostgreSQL corpus")
def test_a_postgresql_corpus_does_not_run_the_migrations_of_sqlite(fresh_db, capsys):
    m = fresh_db["model"]
    _forget_migration(m, MIGRATION_017)
    capsys.readouterr()

    assert fresh_db["controller"].DbController.migrate(fresh_db["core"].Namespace()) == 0

    out = capsys.readouterr().out
    assert "1 migration(s) up to level 018 are not recorded" in out
    assert "Applying migration" not in out
    assert MIGRATION_017 not in _recorded_versions(m)
