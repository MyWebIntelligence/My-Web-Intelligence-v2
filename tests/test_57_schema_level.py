"""Schema level: table names the engine declares, migrations that agree.

Fourteen models make the schema. Six declared their table name; the other
eight took it from Peewee's naming convention, among them `taggedcontent`,
`searchquery` and `searchresultlog`, which `mwi/export.py` and the API read in
raw SQL. A name that a library option decides is not a contract.

The model files are read by `ast` and the dependency files by regular
expressions: a test that imported the answer could not see what is written.

The migrations are loaded by path, as the manager loads them, and run on a
database built for the test: an older table written out in DDL, or the
schema of `fresh_db`.
"""
import ast
import importlib.util
import re
from pathlib import Path

import peewee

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

            migration.upgrade()
            capsys.readouterr()
            migration.upgrade()
            second_run = capsys.readouterr().out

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
