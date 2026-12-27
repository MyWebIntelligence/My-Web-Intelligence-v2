import contextlib
import os
import importlib.util
import pathlib
import sqlite3
from datetime import datetime
from mwi import model


def available_versions():
    """Versions of the migration files of this directory, in the order they
    apply. Every .py file is one, except this module and dunder files."""
    migrations_dir = os.path.dirname(__file__)
    return [os.path.splitext(filename)[0]
            for filename in sorted(os.listdir(migrations_dir))
            if filename.endswith('.py') and not filename.startswith('__')
            and filename != 'migrate.py']


def _holds_bytes(path):
    """True when the file exists and is not empty."""
    return os.path.exists(path) and os.path.getsize(path) > 0


def _open_read_only(path):
    """A connection to a file that holds bytes, as `schema_status` describes.

    The connection of a PostgreSQL corpus answers the same questions.
    """
    if path.endswith('.mwipg'):
        from mwi import pgcompat
        return pgcompat.open_descriptor(path, readonly=True)
    if _holds_bytes(path + '-journal') or _holds_bytes(path + '-wal'):
        access = '?mode=ro'
    else:
        access = '?immutable=1'
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + access
    return sqlite3.connect(uri, uri=True)


def _table_names(connection):
    return {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}


# What the `land` table has had in every version of the engine.
LAND_COLUMNS = {'id', 'name', 'description', 'lang', 'created_at'}


def is_foreign(path, connect=_open_read_only):
    """Tell whether a file is the database of another program.

    The name of a table proves nothing: `tag`, `media` or `word` are those of
    many programs. A database is the engine's when its `land` table has the
    columns every version gave it, or when its history records one of
    `available_versions()`: the `db setup` of an earlier version, stopped
    halfway, left no more than that. Whatever else was added to it does not
    count. A file without a table is nobody's.

    `connect` opens the file; by default nothing is written to it, as in
    `schema_status`, and `sqlite3.Error` is raised when it cannot be read.
    """
    if not _holds_bytes(path):
        return False
    connection = connect(path)
    try:
        def columns(table):
            return {row[1].lower() for row in connection.execute(
                'PRAGMA table_info("%s")' % table)}

        if LAND_COLUMNS <= columns('land'):
            return False
        if 'version' in columns('schema_migrations'):
            recorded = {row[0] for row in connection.execute(
                'SELECT version FROM schema_migrations')}
            if not recorded.isdisjoint(available_versions()):
                return False
        return any(not name.lower().startswith('sqlite_')
                   for name in _table_names(connection))
    finally:
        connection.close()


def schema_status():
    """Compare the history of the database file with the migration files.

    Returns `(pending, unknown, tables)`: the versions that have a migration
    file and no line in `schema_migrations`, in the order they apply; the
    recorded versions that have no file; the names of the tables of the file.
    An absent or empty file has no table and no history.

    The file is read through a connection of its own, opened read-only and
    given no pragma, never through `model.DB`. Opening the engine connection
    is a write: it creates an absent file and turns a rollback-journal
    database into a WAL one. A command that is about to be refused must leave
    the file as it found it, so nothing is created here either.

    How the file is read, the first case that applies:

    1. absent or empty: not opened at all;
    2. a -journal file that is not empty: opened with `mode=ro`. An
       immutable read would ignore the journal and could read pages that an
       interrupted transaction left half written; a read-only connection
       refuses a hot journal (SQLITE_READONLY_ROLLBACK) and reads the file
       otherwise;
    3. no -wal file, or an empty one: opened with `immutable=1`. The main
       file is then the whole database. A plain read-only connection would
       leave a -shm and a -wal file next to a WAL database, and fails where
       it cannot create them, such as a folder it may not write;
    4. a -wal file that holds frames: opened with `mode=ro`, the one read
       that sees them. They are left in the -wal file.

    A corpus kept in PostgreSQL is read through a read-only connection of its
    own; nothing is created there either.

    Raises `sqlite3.Error` when the file, or the server, cannot be read; the
    connection is closed first. The path is percent-encoded for the URI by `as_uri()`.
    """
    path = model.DB.database
    tables = set()
    applied = set()
    if _holds_bytes(path):
        connection = _open_read_only(path)
        try:
            tables = _table_names(connection)
            if 'schema_migrations' in tables:
                applied = {row[0] for row in connection.execute(
                    'SELECT version FROM schema_migrations')}
        finally:
            connection.close()
    available = available_versions()
    pending = [version for version in available if version not in applied]
    unknown = sorted(applied - set(available))
    return pending, unknown, tables


class MigrationManager:
    def __init__(self):
        # Use this file's directory (supports hidden folder name '.migrations')
        self.migrations_dir = os.path.dirname(__file__)
        self.migration_table = 'schema_migrations'
        self._ensure_migration_table()

    def _ensure_migration_table(self):
        model.DB.execute_sql(f'''
            CREATE TABLE IF NOT EXISTS {self.migration_table} (
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            );
        ''')

    def get_applied_migrations(self):
        cursor = model.DB.execute_sql(f'SELECT version FROM {self.migration_table}')
        return {row[0] for row in cursor.fetchall()}

    def run_pending_migrations(self):
        applied = self.get_applied_migrations()
        
        for version in available_versions():
            if version not in applied:
                self.apply_migration(version)

    def stamp_all(self):
        """Record every available version as applied, in place of any history.

        For a schema that `db setup` has just built from the model: it is at
        the level of the last migration without having run any. The table is
        recreated, so a history left by an earlier life of the file is gone,
        and the whole write is one transaction.
        """
        applied_at = datetime.now().isoformat()
        with model.DB.atomic():
            if model.on_postgresql():  # Just made by the setup, with its trigger.
                model.DB.execute_sql(f'DELETE FROM {self.migration_table}')
            else:
                model.DB.execute_sql(f'DROP TABLE IF EXISTS {self.migration_table}')
                self._ensure_migration_table()
            for version in available_versions():
                model.DB.execute_sql(
                    f'INSERT INTO {self.migration_table} (version, applied_at) VALUES (?, ?)',
                    (version, applied_at)
                )

    def apply_migration(self, version):
        module_path = os.path.join(self.migrations_dir, f'{version}.py')
        spec = importlib.util.spec_from_file_location(version, module_path)
        # A malformed migration file yields spec=None (or a spec with no
        # loader). Assert it out loud instead of failing later with an opaque
        # AttributeError in the middle of a schema change.
        assert spec is not None and spec.loader is not None, (
            "cannot load migration %s" % module_path)
        migration_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration_module)
        
        print(f"Applying migration {version}...")
        # PostgreSQL holds the migration and its line in one transaction: a
        # failure leaves no half. The older files, for SQLite, open their own.
        with model.DB.atomic() if model.on_postgresql() else contextlib.nullcontext():
            migration_module.upgrade()
            model.DB.execute_sql(
                f'INSERT INTO {self.migration_table} (version, applied_at) VALUES (?, ?)',
                (version, datetime.now().isoformat())
            )
        print(f"Migration {version} applied successfully.")
