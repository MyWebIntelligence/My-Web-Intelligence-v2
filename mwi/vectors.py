"""The vectors of the passages, as PostgreSQL searches them (pgvector).

`paragraph_embedding` keeps each vector as text, on both engines: it is the reference,
what a copy and a backup carry. On a server, `paragraph_vector` is derived from it, as
`expression_fts` is from the pages: its triggers follow the reference, `db reindex` makes
it again, and a server without pgvector goes without it.
"""
import contextlib
import re
from collections.abc import Iterator
from typing import Any

import psycopg
from psycopg.pq import TransactionStatus

from . import pgcompat

EXTENSION = 'vector'

#: The first version whose search goes on until enough rows of one land are met.
OLDEST = (0, 8)

#: Vectors of one dimension from which an index is worth its room and its making.
#: Under it, reading them all takes a few milliseconds and misses none.
INDEX_FROM = 10_000

#: What an index of pgvector takes, in half precision.
WIDEST = 4000

_TABLE = '''
CREATE TABLE IF NOT EXISTS "paragraph_vector" (
    "paragraph_id" BIGINT PRIMARY KEY REFERENCES "paragraph_embedding" ("paragraph_id")
        ON UPDATE CASCADE ON DELETE CASCADE,
    "dimension" INTEGER NOT NULL,
    "vec" {type} NOT NULL
);

-- A text that is no vector gives none: the row of reference is kept as it is.
-- Of length 1, a vector keeps its angles, and any fits the half precision of an index.
CREATE OR REPLACE FUNCTION mwi_vector(content TEXT) RETURNS {type}
    LANGUAGE plpgsql IMMUTABLE AS $$
BEGIN
    RETURN {schema}.l2_normalize(content::{type});
EXCEPTION WHEN data_exception OR program_limit_exceeded THEN
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION mwi_keep_vector() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    found {type} := mwi_vector(NEW.embedding);
BEGIN
    IF found IS NULL THEN
        DELETE FROM paragraph_vector WHERE paragraph_id = NEW.paragraph_id;
    ELSE
        INSERT INTO paragraph_vector (paragraph_id, dimension, vec)
            VALUES (NEW.paragraph_id, {schema}.vector_dims(found), found)
        ON CONFLICT (paragraph_id) DO UPDATE
            SET dimension = excluded.dimension, vec = excluded.vec;
    END IF;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER "paragraph_vector_follows"
    AFTER INSERT OR UPDATE OF embedding ON "paragraph_embedding"
    FOR EACH ROW EXECUTE FUNCTION mwi_keep_vector();

INSERT INTO paragraph_vector (paragraph_id, dimension, vec)
    SELECT paragraph_id, {schema}.vector_dims(found), found
    FROM (SELECT paragraph_id, mwi_vector(embedding) AS found FROM paragraph_embedding AS e
          WHERE NOT EXISTS (SELECT 1 FROM paragraph_vector AS v
                            WHERE v.paragraph_id = e.paragraph_id) OFFSET 0) AS missing
    WHERE found IS NOT NULL;
'''


def extension_schema(connection: Any) -> str | None:
    """The schema of pgvector in this database, quoted; None when it is not there."""
    row = connection.execute(
        'SELECT quote_ident(n.nspname) FROM pg_extension AS e'
        ' JOIN pg_namespace AS n ON n.oid = e.extnamespace WHERE e.extname = ?',
        (EXTENSION,)).fetchone()
    return row[0] if row else None


def _held_by(connection: Any) -> str | None:
    """The schema of the type of the vectors kept; None without a table that has them.

    An extension removed with all that depends on it takes the column, not the table.
    """
    row = connection.execute(
        'SELECT quote_ident(n.nspname) FROM pg_attribute AS a'
        ' JOIN pg_type AS t ON t.oid = a.atttypid'
        ' JOIN pg_namespace AS n ON n.oid = t.typnamespace'
        " WHERE a.attrelid = to_regclass('paragraph_vector') AND a.attname = 'vec'"
        ' AND NOT a.attisdropped').fetchone()
    return row[0] if row else None


def _refusal(connection: Any) -> str | None:
    """Add the extension to the database when it is missing; why it cannot be, else None."""
    if extension_schema(connection) is not None:
        return None
    try:
        with connection.raw.transaction():  # A refusal undoes this step alone.
            connection.raw.execute('CREATE EXTENSION "%s" SCHEMA public' % EXTENSION)
    except psycopg.errors.InsufficientPrivilege:
        return ('pgvector has to be added to this database by an administrator of the server'
                ' (CREATE EXTENSION %s SCHEMA public)' % EXTENSION)
    except (psycopg.errors.FeatureNotSupported, psycopg.errors.UndefinedFile) as exc:
        return 'pgvector is not available on this server (%s)' % str(exc).splitlines()[0]
    except psycopg.errors.InvalidSchemaName:
        return ('pgvector has no place in this database, whose schema "public" is'
                ' gone (CREATE EXTENSION %s SCHEMA another_one)' % EXTENSION)
    except (psycopg.errors.UniqueViolation, psycopg.errors.DuplicateObject):
        pass  # Another command has just added it.
    except psycopg.Error as exc:
        raise pgcompat.translated(exc) from None
    return None


def install(connection: Any) -> None:
    """Add the extension in a transaction of its own, before a long one that needs it.

    Until that one ends, any other corpus of the database would wait to add it too.
    A refusal is for `prepare` to say.
    """
    _refusal(connection)


def _installed(connection: Any) -> bool:
    """Have the extension in the database, or say why the corpus goes without it."""
    reason = _refusal(connection)
    if reason is None:
        version, reached, place = connection.execute(
            "SELECT extversion, has_schema_privilege(extnamespace, 'USAGE'),"
            ' extnamespace::regnamespace::text FROM pg_extension WHERE extname = ?',
            (EXTENSION,)).fetchone()
        if not reached:
            reason = ('pgvector is in a schema closed to this account (GRANT USAGE ON'
                      ' SCHEMA %s)' % place)
        elif tuple(int(part) for part in re.findall(r'\d+', version)[:2]) < OLDEST:
            reason = ('pgvector %s is too old on this server (%d.%d at least)'
                      % (version, *OLDEST))
    if reason:
        print('%s: the vectors are kept as text, and the search of near passages reads them'
              ' one by one' % reason, flush=True)
    return reason is None


def _forget(connection: Any) -> None:
    """Remove what an extension now out of reach left here.

    Its trigger would refuse every vector. The table goes too: the changes made
    without the trigger would be missing from it once the extension is back.
    """
    if connection.execute(
            "SELECT to_regclass('paragraph_vector') IS NOT NULL OR EXISTS (SELECT 1"
            " FROM pg_trigger WHERE tgrelid = to_regclass('paragraph_embedding')"
            " AND tgname = 'paragraph_vector_follows')").fetchone()[0]:
        connection.executescript(
            'DROP TRIGGER IF EXISTS paragraph_vector_follows ON paragraph_embedding;'
            ' DROP TABLE IF EXISTS paragraph_vector')


def prepare(connection: Any, anew: bool = False) -> bool:
    """Create what is missing: the extension, the table, its triggers, its rows.

    Inside the transaction of the caller, which holds the lock of the writers.
    `anew` drops the table first. False, said aloud, when the server has no pgvector.
    """
    if not _installed(connection):
        _forget(connection)
        return False
    schema = extension_schema(connection)
    if anew or _held_by(connection) != schema:
        connection.executescript('DROP TABLE IF EXISTS paragraph_vector')
    connection.executescript(_TABLE.format(schema=schema, type='%s.vector' % schema))
    return True


#: The graph has to hold in memory: past it, the making takes hours.
_ROOM = ("SELECT set_config('maintenance_work_mem', greatest(1024 * 1024,"
         " pg_size_bytes(current_setting('maintenance_work_mem')) / 1024)::text, false)")


def index(connection: Any) -> None:
    """Give an index to each dimension that has enough vectors and none yet.

    Outside a transaction, the others go on writing while it is made; inside one, that
    of a copy or of `db reindex`, it comes with the rest. One command at a time: two
    would wait for each other.
    """
    raw = connection.raw
    turn = ("hashtextextended(%s, 0)", ('mwi:index:%s' % connection.schema,))
    if not raw.execute('SELECT pg_try_advisory_lock(%s)' % turn[0], turn[1]).fetchone()[0]:
        print('Index of the vectors: another command is making it', flush=True)
        return
    try:
        _missing_indexes(connection)
    finally:
        if not raw.closed and raw.info.transaction_status != TransactionStatus.INERROR:
            raw.execute('SELECT pg_advisory_unlock(%s)' % turn[0], turn[1])


def _missing_indexes(connection: Any) -> None:
    schema = extension_schema(connection)
    for dimension, count in connection.execute(
            'SELECT dimension, COUNT(*) FROM paragraph_vector'
            ' GROUP BY dimension HAVING COUNT(*) >= ? ORDER BY dimension',
            (INDEX_FROM,)).fetchall():
        name = 'paragraph_vector_%d' % dimension
        made = connection.execute(
            'SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(?)',
            (name,)).fetchone()
        if made and made[0]:
            continue
        if dimension > WIDEST:
            print('No index for the vectors of %d dimensions (%d at most): the search of near'
                  ' passages reads them all' % (dimension, WIDEST), flush=True)
            continue
        print('Index of %d vectors of %d dimensions: being made, once the commands'
              ' at work on this server have ended' % (count, dimension), flush=True)
        _make(connection, name, bool(made), (
            '"%s" ON paragraph_vector USING hnsw'
            ' ((vec::%s.halfvec(%d)) %s.halfvec_cosine_ops) WHERE dimension = %d'
            % (name, schema, dimension, schema, dimension)))


@contextlib.contextmanager
def _room(raw: Any) -> Iterator[None]:
    """The memory an index needs, for the time of its making."""
    asked = ('maintenance_work_mem', 'max_parallel_maintenance_workers', 'lock_timeout')
    before = [(one, raw.execute('SELECT current_setting(%s)', (one,)).fetchone()[0])
              for one in asked]
    try:
        raw.execute(_ROOM)
        yield
    except psycopg.Error as exc:
        raise pgcompat.translated(exc) from None
    finally:
        if not raw.closed and raw.info.transaction_status != TransactionStatus.INERROR:
            for one, value in before:
                raw.execute('SELECT set_config(%s, %s, false)', (one, value))


def _alone(raw: Any) -> None:
    """Several workers share the memory of /dev/shm, 64 MB in a container by default."""
    raw.execute("SELECT set_config('max_parallel_maintenance_workers', '0', false)")


def _make(connection: Any, name: str, cut: bool, definition: str) -> None:
    raw = connection.raw
    inside = connection.in_transaction
    how = '' if inside else 'CONCURRENTLY '
    with _room(raw):
        if not inside:  # It waits for the transactions already open, however long.
            raw.execute("SELECT set_config('lock_timeout', '0', false)")
        if cut:  # Left unfinished by a command that was stopped.
            raw.execute('DROP INDEX %s"%s"' % (how, name))
        try:
            with raw.transaction() if inside else contextlib.nullcontext():
                raw.execute('CREATE INDEX %s%s' % (how, definition))
        except (psycopg.errors.DiskFull, psycopg.errors.OutOfMemory):
            _alone(raw)
            if not inside:
                raw.execute('DROP INDEX IF EXISTS "%s"' % name)
            raw.execute('CREATE INDEX %s%s' % (how, definition))


def compact(connection: Any) -> None:
    """Rewrite the table without its empty room: its indexes are made again."""
    raw = connection.raw
    asked = 'VACUUM (FULL, ANALYZE) paragraph_vector'
    with _room(raw):
        try:
            raw.execute(asked)
        except (psycopg.errors.DiskFull, psycopg.errors.OutOfMemory):
            _alone(raw)
            raw.execute(asked)
