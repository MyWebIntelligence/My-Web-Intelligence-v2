"""The models on a corpus kept in PostgreSQL.

`PostgresqlCorpus` is the Peewee database of a descriptor (`<name>.mwipg`): its
connection is the one of `mwi.pgcompat`, so the queries of Peewee and the raw
SQL of the engine go through the same adapter. `create_corpus` builds the
tables, from the SQL file of the level this code starts from: the models alone
cannot, their types are those of SQLite.

Imported only when a descriptor is opened: a SQLite corpus never loads psycopg.
"""
import pathlib
import sqlite3
import time

import psycopg
from peewee import PostgresqlDatabase, __exception_wrapper__

from . import pgcompat, vectors

#: The schema a new corpus receives. The migrations that follow this level run
#: on both engines; those up to it only exist for older SQLite files.
SCHEMA_FILE = (pathlib.Path(__file__).resolve().parent.parent
               / 'migrations' / 'postgresql' / '018_phase_c_schema.sql')

#: Seconds a compaction waits for the transactions that began before it.
OLDER_WORK = 60


class PostgresqlCorpus(PostgresqlDatabase):
    """Peewee on the corpus a descriptor names.

    `database` stays the path of the descriptor: it is what the messages, the
    prompt of `db setup` and the locks of the API name.
    """

    param = '?'

    def __init__(self, descriptor, timeout=5.0):
        super().__init__(descriptor, prefer_psycopg3=True)
        self.timeout = timeout

    def _connect(self):
        return pgcompat.open_descriptor(self.database, timeout=self.timeout)

    def _set_server_version(self, conn):
        self.server_version = conn.raw.info.server_version

    def is_connection_usable(self):
        return not self._state.closed and not self._state.conn.in_error

    def get_binary_type(self):
        return bytes

    def begin(self, lock_type=None):
        """Every transaction takes the lock of the writers of the corpus.

        The transactions of the engine read, decide and write: a merge checks
        that no one coded the page it deletes. SQLite lets one writer in at a
        time, whatever `lock_type` says; the same promise is kept here.
        """
        self.execute_sql('BEGIN IMMEDIATE')

    def stream(self, sql, params=()):
        """The rows of a query, kept by the server and read by packets."""
        with __exception_wrapper__:
            yield from self.connection().stream(sql, params)

    def get_tables(self, schema=None):
        """The tables of the corpus, not those of `public`."""
        return [row[0] for row in self.execute_sql(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]


def restore_text_index(connection):
    """Create the table, the functions and the triggers of the index again."""
    text = SCHEMA_FILE.read_text(encoding='utf-8')
    connection.executescript(
        text[text.index('-- Full text.'):text.index('-- Revisions of the text')])


def reserve_number(connection, table, number):
    """Keep a number written by hand out of those the server will give.

    SQLite numbers after the highest row present. A sequence of PostgreSQL
    does not look at the rows: it would give the number of a restored page
    again, and that insertion would fail.
    """
    connection.execute(
        "SELECT setval(s.seq, ?) FROM (SELECT"
        " pg_get_serial_sequence(?, 'id')::regclass AS seq) AS s"
        " WHERE coalesce(pg_sequence_last_value(s.seq), 0) < ?",
        (number, '"%s"' % table, number))


def load(connection, table, columns, rows):
    """Fill a table created in this transaction, by COPY.

    FREEZE: the rows are written as every reader already sees them, and the
    server never has to come back to them.
    """
    statement = 'COPY "%s" (%s) FROM STDIN (FREEZE)' % (
        table, ', '.join('"%s"' % column for column in columns))
    try:
        with connection.raw.cursor() as cursor, cursor.copy(statement) as sent:
            for row in rows:
                sent.write_row(row)
    except psycopg.Error as exc:
        raise pgcompat.translated(exc) from None


def _older_work_done(connection):
    """Wait for the transactions already open in the database; False if one lasts.

    The server keeps a deleted row as long as one of them could read it, even at
    work in another corpus: rewriting the tables would give nothing back.
    """
    now = connection.execute('SELECT clock_timestamp()::text').fetchone()[0]
    end = time.monotonic() + OLDER_WORK
    while connection.execute(
            'SELECT 1 FROM pg_stat_activity WHERE datname = current_database()'
            ' AND pid <> pg_backend_pid() AND xact_start < ?::timestamptz'
            ' AND (backend_xmin IS NOT NULL OR backend_xid IS NOT NULL) LIMIT 1',
            (now,)).fetchone():
        if time.monotonic() >= end:
            return False
        time.sleep(0.5)
    return True


def compact(connection):
    """Rewrite each table without its empty room; the size before and after.

    One table after the other, the smallest first: the server needs, for the
    time of a table, the room of its new copy, and each one gives some back.
    """
    if not _older_work_done(connection):
        print('Warning: another command has been at work in this database for over %d s.'
              ' The room of the rows deleted since it began stays taken: compact again'
              ' once it has ended' % OLDER_WORK, flush=True)

    def size():
        return connection.execute(
            "SELECT coalesce(sum(pg_total_relation_size(oid)), 0) FROM pg_class"
            " WHERE relnamespace = current_schema()::regnamespace"
            " AND relkind = 'r'").fetchone()[0]
    before = size()
    busy = []
    for (table,) in connection.execute(
            "SELECT relname::text FROM pg_class"
            " WHERE relnamespace = current_schema()::regnamespace"
            " AND relkind = 'r' ORDER BY pg_total_relation_size(oid), relname").fetchall():
        try:
            if table == 'paragraph_vector':
                vectors.compact(connection)
            else:
                connection.execute('VACUUM (FULL, ANALYZE) "%s"' % table)
        except sqlite3.OperationalError as exc:
            if 'locked' not in str(exc):
                raise
            busy.append(table)
    if busy:
        print('Warning: not compacted, in use by another command: %s' % ', '.join(busy),
              flush=True)
    return before, size()


def create_corpus(db, tables):
    """Create the tables, functions and triggers, after dropping `tables`.

    One transaction: a failure leaves the former corpus whole. Neither the
    schema nor what it holds besides is dropped; the functions of the corpus
    are replaced.
    """
    connection = db.connection()
    raw = connection.raw
    with raw.transaction():
        try:
            # Asked first: "IF NOT EXISTS" wants the right to create even when it is there.
            if not raw.execute(
                    'SELECT to_regnamespace(%s)', ('"%s"' % connection.schema,)).fetchone()[0]:
                raw.execute('CREATE SCHEMA "%s"' % connection.schema)
            # Without them the server says that no schema was selected.
            for right in ('USAGE', 'CREATE'):
                if not raw.execute('SELECT has_schema_privilege(%s, %s)', (
                        connection.schema, right)).fetchone()[0]:
                    raise sqlite3.OperationalError(
                        'permission denied: the account has no right %s on the schema "%s"' % (
                            right, connection.schema))
            for table in (*tables, 'expression_fts', 'paragraph_vector',
                          'schema_migrations'):
                raw.execute('DROP TABLE IF EXISTS "%s" CASCADE' % table)
        except psycopg.Error as exc:
            raise pgcompat.translated(exc) from None
        connection.executescript(SCHEMA_FILE.read_text(encoding='utf-8'))
