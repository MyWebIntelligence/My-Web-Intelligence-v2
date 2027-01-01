"""Copy of a corpus to another engine: `db copy --to=PATH`.

From a SQLite file to a PostgreSQL schema, back, or between two schemas. The
source is read in one transaction and never written. The target is a new corpus:
it is loaded, indexed, then read back and compared with the source, value by
value, before it can be seen. On PostgreSQL all of it is one transaction; a
SQLite file is built under a temporary name and takes its own at the end.

What the target cannot hold as it is goes to a CSV file next to it, with the
original value: a text that is not valid UTF-8 or holds a NUL character, a text
in a column of numbers, a row whose page or land is gone. A table or a column
that is not of this program has one line there, with its number of rows: its
values stay in the source. The views, indexes and triggers someone added are not
copied.
"""
import base64
import contextlib
import csv
import json
import os
import pathlib
import secrets
import shutil
import signal
import socket
import sqlite3
import threading
import time
from collections import Counter
from contextlib import ExitStack, closing, contextmanager, nullcontext
from typing import Any, Callable, ContextManager, Generator, Iterator

import peewee

from . import core, model

PROGRESS = 5.0  # seconds between two progress lines

#: Seconds left to the server for its COMMIT, which writes the whole copy on a slow
#: disk; then to say what became of it.
LAST_STEP = 600.0
VERDICT = 30.0

#: Rebuilt on the target, not copied.
_DERIVED = {'schema_migrations', 'expression_fts', 'expression_fts_config',
            'expression_fts_data', 'expression_fts_docsize', 'expression_fts_idx',
            'paragraph_vector'}


@contextmanager
def _cut_after(connection: Any, seconds: float) -> Iterator[Callable[[], None]]:
    """Close the line to a server that does not answer in time; gives how to do it now.

    The driver would wait for ever, Ctrl-C included: it asks the server to cancel,
    and waits for the answer.
    """
    line = socket.socket(fileno=socket.dup(connection.raw.fileno()))

    def cut() -> None:
        with contextlib.suppress(OSError):  # Closed already.
            line.shutdown(socket.SHUT_RDWR)

    timer = threading.Timer(seconds, cut)
    timer.daemon = True
    timer.start()
    try:
        yield cut
    finally:
        timer.cancel()
        line.close()


class Refused(ValueError):
    """The reason why nothing was copied."""


class _Stopped(KeyboardInterrupt):
    """The process was asked to end. As Ctrl-C, it cancels what the server runs."""


@contextmanager
def _undone_if_stopped() -> Iterator[Callable[[Callable[[], None]], None]]:
    """An end asked by the system, or by the API, undoes the copy as Ctrl-C does.

    Gives what to call once the copy is whole, with what a signal does from there:
    it no longer undoes anything, the file of the changes goes with the copy.
    """
    if threading.current_thread() is not threading.main_thread():
        yield lambda hurry: None
        return
    # One that is ignored already stays so: `nohup` asks to go on without the terminal.
    watched = [number for name in ('SIGINT', 'SIGTERM', 'SIGHUP')
               if (number := getattr(signal, name, None)) is not None
               and signal.getsignal(number) != signal.SIG_IGN]

    def stop(number: int, _frame: Any) -> None:
        for other in watched:
            signal.signal(other, signal.SIG_IGN)  # Once: the rest is the undoing.
        raise _Stopped(signal.Signals(number).name)

    def settled(hurry: Callable[[], None]) -> None:
        for number in watched:
            signal.signal(number, lambda _number, _frame: hurry())

    former = [signal.signal(number, stop) for number in watched]
    try:
        yield settled
    finally:
        for number, handler in zip(watched, former, strict=True):
            signal.signal(number, handler)


class _NotUtf8(str):
    """A text of SQLite that is not valid UTF-8, with the bytes of the file."""

    original: bytes


def _text(value: bytes) -> str:
    try:
        return value.decode('utf-8')
    except UnicodeDecodeError:
        broken = _NotUtf8(value.decode('utf-8', 'replace'))
        broken.original = value
        return broken


def _number(value: Any, whole: bool) -> int | float:
    """What a column of numbers holds for `value`, `ValueError` when it is none."""
    number: int | float
    if not whole:
        return float(value)
    try:
        number = int(value) if isinstance(value, (str, bytes)) else value
    except ValueError:
        number = float(value)
    if number != int(number) or not -2**63 <= number < 2**63:
        raise ValueError(value)
    return int(number)


def fit(value: Any, kind: str, required: bool = False) -> tuple[Any, str]:
    """The value a column of type `kind` holds, and why it is another one.

    SQLite accepts any value in any column; PostgreSQL does not. An empty
    reason means that both engines give the same value back.
    """
    reason = ''
    if kind == 'TEXT':
        if isinstance(value, bytes):
            value, reason = value.decode('utf-8', 'replace'), 'binary value in a text column'
        elif isinstance(value, (int, float)):
            value = repr(value)  # A year alone in a date column: SQLite made it a number.
        elif isinstance(value, _NotUtf8):
            value, reason = str(value), 'text is not valid UTF-8'
        if value is not None and '\x00' in value:
            # One character for one: the extracts coded in the page keep their place.
            value = value.replace('\x00', '\ufffd')
            reason = reason or 'NUL character replaced'
    elif kind == 'BYTEA':
        if isinstance(value, str):
            value, reason = value.encode(), 'text in a binary column'
        elif isinstance(value, (int, float)):
            value, reason = repr(value).encode(), 'number in a binary column'
    elif value is not None and not isinstance(value, int if kind == 'BIGINT' else float):
        try:
            number = _number(value, kind == 'BIGINT')
        except (TypeError, ValueError, OverflowError):
            value, reason = None, 'not a number'
        else:
            if (repr(number) if isinstance(value, (str, bytes)) else number) != value:
                reason = 'written another way as a number'
            value = number
    if isinstance(value, float) and value != value:
        value, reason = None, 'not a number'
    if value is None and required:
        value = {'TEXT': '', 'BYTEA': b''}.get(kind, 0)
        reason = reason or 'required value missing'
    return value, reason


def _json(value: Any) -> str:
    def encoded(item: bytes) -> dict:
        return {'base64': base64.b64encode(item).decode()}
    if isinstance(value, _NotUtf8):
        value = value.original
    return json.dumps(value, ensure_ascii=False, default=encoded)


class _Notes:
    """The CSV of what was changed or left out, created at its first line."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.counts: Counter = Counter()
        #: Rows left out and references emptied, for the comparison.
        self.left_out: dict[str, set] = {}
        self.emptied: dict[str, dict[tuple, list]] = {}
        #: Tables and columns that are not of this program.
        self.unknown: list[str] = []
        #: On the disk: the copy it tells about may be seen from now on.
        self.sealed = False
        self._first: dict[str, list[str]] = {}
        self._handle: Any = None

    def _write(self, *line: str) -> None:
        if self._handle is None:
            self._handle = open(self.path, 'x', newline='', encoding='utf-8')
            self._writer = csv.writer(self._handle)
            self._writer.writerow(('table', 'key', 'column', 'reason', 'original'))
        self._writer.writerow(line)

    def add(self, table: str, key: tuple, column: str, reason: str, original: Any) -> None:
        at = ' '.join(map(str, key))
        self._write(table, at, column, reason, _json(original))
        self.counts['changed' if column else 'left_out'] += 1
        first = self._first.setdefault(table, [])
        if len(first) < 10:
            first.append('%s (%s)' % (at, column or 'row'))

    def ignore(self, table: str, column: str, rows: int) -> None:
        self._write(table, '', column, 'not of this program, not copied', '%d row(s)' % rows)
        self.unknown.append('%s.%s' % (table, column) if column else table)
        print('[copy] Warning: %s: not of this program, not copied' % self.unknown[-1])

    def first(self, table: str) -> str:
        return ', '.join(self._first.get(table, ())) or 'none'

    def seal(self) -> None:
        """Whole on the disk, before the copy can be seen."""
        if self._handle is not None:
            self._handle.flush()
            os.fsync(self._handle.fileno())
            self._handle.close()
        self.sealed = True

    def drop(self) -> None:
        """Without the copy, the file says nothing."""
        if self._handle is not None:
            os.unlink(self.path)
            with contextlib.suppress(OSError):  # What was not written yet.
                self._handle.close()


class _Table:
    """A table of the engine: its columns, their types, its key."""

    def __init__(self, name: str, source: Any, target: Any, typed: Any) -> None:
        def described(connection: Any) -> list:
            # A file also tells the columns it computes; a server has none.
            pragma = 'table_info' if hasattr(connection, 'stream') else 'table_xinfo'
            return connection.execute('PRAGMA %s("%s")' % (pragma, name)).fetchall()
        self.name = name
        held = {row[1] for row in described(source)}
        if not held:
            raise Refused('the source has no table %s' % name)
        wanted = described(target)
        self.columns = [row[1] for row in wanted if row[1] in held]
        self.unknown = sorted(held - set(self.columns))
        self.missing = [row[1] for row in wanted
                        if row[1] not in held and (row[5] or row[3] and row[4] is None)]
        if self.missing:
            raise Refused('%s: the source has no column %s' % (name, ', '.join(self.missing)))
        kinds = {row[1]: row[2] for row in described(typed)}
        required = {row[1] for row in wanted if row[3]}
        self.kinds = [(kinds[column], column in required) for column in self.columns]
        self.key = [row[1] for row in sorted(wanted, key=lambda row: row[5]) if row[5]]
        self.places = [self.columns.index(column) for column in self.key]

    def key_of(self, row: Any) -> tuple:
        return tuple(row[place] for place in self.places)

    def select(self) -> str:
        return 'SELECT %s FROM "%s" ORDER BY %s' % (
            ', '.join('"%s"' % column for column in self.columns), self.name,
            ', '.join('"%s"' % column for column in self.key))


def _read(connection: Any, sql: str) -> Any:
    """Rows by packets: the driver of PostgreSQL would load them all."""
    return closing(connection.stream(sql) if hasattr(connection, 'stream')
                   else connection.execute(sql))


def _fitted(table: _Table, source: Any, notes: Any = None) -> Generator[list, None, None]:
    """The rows of the source as the target holds them; `notes` hears of each change."""
    with _read(source, table.select()) as rows:
        for row in rows:
            fitted = []
            for column, value, (kind, required) in zip(
                    table.columns, row, table.kinds, strict=True):
                other, reason = fit(value, kind, required)
                if reason and notes is not None:
                    notes.add(table.name, table.key_of(row), column, reason, value)
                fitted.append(other)
            yield fitted


class _Progress:
    """A line from time to time: every row counts twice, loaded then compared."""

    def __init__(self, total: int) -> None:
        self.total, self.done = 2 * total, 0
        self._next = time.monotonic() + PROGRESS

    def step(self) -> None:
        self.done += 1
        if time.monotonic() >= self._next:
            self._next = time.monotonic() + PROGRESS
            print('[copy] Copy progress: %d/%d rows' % (self.done, self.total), flush=True)

    def of(self, rows: Iterator[list]) -> Iterator[list]:
        for row in rows:
            yield row
            self.step()


def _same(expected: Any, found: Any) -> bool:
    return expected == found or _renumbered(expected, found)


def _renumbered(expected: Any, found: Any) -> bool:
    """A date column of SQLite makes a number of a text that reads as one."""
    return (isinstance(expected, str) and isinstance(found, (int, float))
            and fit(expected, 'DOUBLE PRECISION')[0] == float(found))


def _compare(table: _Table, source: Any, target: Any, notes: _Notes,
             progress: _Progress) -> int:
    """Read the target back; the number of rows, or `Refused` at the first difference."""
    left_out = notes.left_out.get(table.name, set())
    emptied = notes.emptied.get(table.name, {})
    count = 0
    with _read(target, table.select()) as copied, closing(_fitted(table, source)) as rows:
        found = iter(copied)
        for expected in progress.of(rows):
            key = table.key_of(expected)
            if key in left_out:
                continue
            for column in emptied.get(key, ()):
                expected[table.columns.index(column)] = None
            row = next(found, None)
            if row is None or not all(map(_same, expected, row)):
                columns = [] if row is None else [
                    column for column, one, other in zip(
                        table.columns, expected, row, strict=True) if not _same(one, other)]
                raise Refused('%s %s: the copy differs from the source (%s)' % (
                    table.name, ' '.join(map(str, key)), ', '.join(columns) or 'row missing'))
            for column, one, other in zip(table.columns, expected, row, strict=True):
                # '2020' comes back the same from 2020; '2020.10' is lost in 2020.1.
                if one != other and repr(other) != one:
                    notes.add(table.name, key, column, 'SQLite makes a number of it', one)
            count += 1
        if next(found, None) is not None:
            raise Refused('%s: the copy holds rows the source does not have' % table.name)
    return count


# ── the two targets ──────────────────────────────────────────────────────────


class _SqliteTarget:
    """A file built under a temporary name, in the folder of the final one."""

    def __init__(self, path: str, room: int) -> None:
        self.path = path
        folder = os.path.dirname(path)
        if os.path.lexists(path):
            raise Refused('%s already exists, name a new file' % path)
        if not os.path.isdir(folder):
            raise Refused('no such folder: %s' % folder)
        free = shutil.disk_usage(folder).free
        if free < room * 1.2:
            raise Refused('%s needs %.1f MB free, the size of the source and a fifth more:'
                          ' it has %.1f' % (folder, room * 1.2 / 1e6, free / 1e6))
        # Made by `open` only: by then, whatever happens removes it.
        self.work = os.path.join(
            folder, '.%s.%s.partial' % (os.path.basename(path), secrets.token_hex(8)))

    def check(self) -> None:
        """Nothing: nobody else knows the temporary name."""

    def last_step(self) -> ContextManager[Callable[[], None]]:
        return nullcontext(lambda: None)  # Local, and short: nothing to hurry.

    def open(self) -> Any:
        os.close(os.open(self.work, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
        model.use_database(self.work)
        # Lost as a whole if interrupted: no need to protect each write.
        for pragma in ('journal_mode = MEMORY', 'synchronous = OFF', 'foreign_keys = OFF'):
            model.DB.execute_sql('PRAGMA ' + pragma)
        self.connection = model.DB.connection()
        return self.connection

    def expect_vectors(self) -> None:
        """Nothing: a file searches them one by one."""

    def suspend(self) -> None:
        """Set aside what slows the load down; `resume` puts it back."""
        self._later = self.connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL"
            " AND type IN ('index', 'trigger') ORDER BY type, name").fetchall()
        for kind, name, _ in self._later:
            self.connection.execute('DROP %s "%s"' % (kind, name))

    def load(self, table: _Table, rows: Iterator[list]) -> None:
        self.connection.executemany('INSERT INTO "%s" (%s) VALUES (%s)' % (
            table.name, ', '.join('"%s"' % column for column in table.columns),
            ', '.join('?' * len(table.columns))), rows)

    def keep_numbers(self, table: str, last: int) -> None:
        """A table that never gives a number twice keeps the memory of the last."""
        never_twice = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = ? AND sql LIKE '%AUTOINCREMENT%'",
            (table,)).fetchone()
        if never_twice:
            self.connection.execute('DELETE FROM sqlite_sequence WHERE name = ?', (table,))
            self.connection.execute(
                'INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)', (table, last))

    def resume(self, tables: dict[str, _Table], notes: _Notes) -> None:
        for _, _, statement in self._later:
            self.connection.execute(statement)
        lost = self.connection.execute('PRAGMA foreign_key_check').fetchall()
        if lost:
            raise Refused('%d row(s) of the source point at a missing row' % len(lost))
        self.connection.execute(
            "INSERT INTO expression_fts(expression_fts) VALUES ('rebuild')")
        self.connection.execute(
            "INSERT INTO expression_fts(expression_fts, rank) VALUES ('integrity-check', 1)")

    def publish(self) -> None:
        model.DB.execute_sql('ANALYZE')
        model.DB.execute_sql('PRAGMA journal_mode = WAL')
        model.DB.close()
        with open(self.work, 'rb+') as handle:
            os.fsync(handle.fileno())
        os.chmod(self.work, 0o666 & ~_umask())
        try:
            os.link(self.work, self.path)  # Fails when the name was taken meanwhile.
        except FileExistsError:
            raise Refused('%s already exists, name a new file' % self.path) from None
        except OSError:  # A volume without hard links.
            if os.path.lexists(self.path):
                raise Refused('%s already exists, name a new file' % self.path) from None
            os.rename(self.work, self.path)

    def clean(self) -> None:
        model.DB.close()
        for suffix in ('', '-wal', '-shm', '-journal'):
            pathlib.Path(self.work + suffix).unlink(missing_ok=True)


def _umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


class _PostgresqlTarget:
    """A schema that holds nothing yet, filled in one transaction."""

    def __init__(self, path: str) -> None:
        self.path = path

    def open(self) -> Any:
        model.use_database(self.path)
        self.connection = model.DB.connection()
        self.check()
        return self.connection

    def check(self) -> None:
        """Asked again under the lock: another copy may have ended meanwhile."""
        if self.connection.execute('SELECT 1 FROM sqlite_master').fetchone():
            raise Refused('the schema of %s already holds tables' % self.path)

    def _rows(self, sql: str) -> list:
        return self.connection.execute(sql).fetchall()

    def expect_vectors(self) -> None:
        from . import vectors
        vectors.install(self.connection)

    def suspend(self) -> None:
        self._keys = self._rows(
            "SELECT conrelid::regclass::text, quote_ident(conname), pg_get_constraintdef(oid)"
            " FROM pg_constraint WHERE contype = 'f'"
            " AND connamespace = current_schema()::regnamespace ORDER BY oid")
        self._indexes = self._rows(
            "SELECT i.indexrelid::regclass::text, pg_get_indexdef(i.indexrelid), c.relname::text"
            " FROM pg_index i JOIN pg_class c ON c.oid = i.indrelid"
            " WHERE c.relnamespace = current_schema()::regnamespace AND NOT i.indisprimary"
            " ORDER BY i.indexrelid")
        self._triggered = self._rows(
            "SELECT DISTINCT tgrelid::regclass::text FROM pg_trigger"
            " JOIN pg_class c ON c.oid = tgrelid WHERE NOT tgisinternal"
            " AND c.relnamespace = current_schema()::regnamespace")
        self._references = {
            table: self._rows('PRAGMA foreign_key_list("%s")' % table)
            for table, in self._rows("SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table, name, _ in self._keys:
            self.connection.execute('ALTER TABLE %s DROP CONSTRAINT %s' % (table, name))
        for name, _, _ in self._indexes:
            self.connection.execute('DROP INDEX %s' % name)
        for table, in self._triggered:
            self.connection.execute('ALTER TABLE %s DISABLE TRIGGER USER' % table)

    def load(self, table: _Table, rows: Iterator[list]) -> None:
        from .postgresql import load
        load(self.connection, table.name, table.columns, rows)

    def keep_numbers(self, table: str, last: int) -> None:
        from .postgresql import reserve_number
        reserve_number(self.connection, table, last)

    def _leave_orphans_out(self, tables: dict[str, _Table], notes: _Notes) -> bool:
        """Rows whose parent is gone: a tool without foreign keys left them."""
        found = False
        for name, table in tables.items():
            for _, _, parent, column, key, _, action, _ in self._references[name]:
                lost = ('FROM "%s" AS c WHERE c."%s" IS NOT NULL AND NOT EXISTS'
                        ' (SELECT 1 FROM "%s" AS p WHERE p."%s" = c."%s")'
                        % (name, column, parent, key, column))
                rows = self._rows('SELECT %s %s' % (
                    ', '.join('c."%s"' % item for item in table.columns), lost))
                if not rows:
                    continue
                found = True
                reason = 'no %s %s' % (parent, key)
                for row in rows:
                    at = table.key_of(row)
                    if action == 'SET NULL':
                        notes.add(name, at, column, reason, row[table.columns.index(column)])
                        notes.emptied.setdefault(name, {}).setdefault(at, []).append(column)
                    else:
                        notes.add(name, at, '', '%s = %s' % (reason, row[
                            table.columns.index(column)]),
                            dict(zip(table.columns, row, strict=True)))
                        notes.left_out.setdefault(name, set()).add(at)
                if action == 'SET NULL':
                    self.connection.execute(
                        'UPDATE "%s" AS c SET "%s" = NULL WHERE %s' % (
                            name, column, lost.split(' WHERE ', 1)[1]))
                else:
                    self.connection.execute('DELETE %s' % lost)
        return found

    def resume(self, tables: dict[str, _Table], notes: _Notes) -> None:
        while self._leave_orphans_out(tables, notes):
            pass  # A page left out leaves its own links and images behind.
        self.connection.execute(
            'INSERT INTO expression_fts (rowid, document)'
            ' SELECT id, mwi_document(title, description, readable) FROM expression')
        self.connection.execute('SELECT mwi_keep_folded()')
        for _, statement, table in self._indexes:
            try:
                self.connection.execute(statement)
            except sqlite3.IntegrityError as exc:
                raise Refused('%s. Two rows are alike once changed; first changes in %s: %s' % (
                    exc, table, notes.first(table))) from exc
        for table, name, statement in self._keys:
            self.connection.execute(
                'ALTER TABLE %s ADD CONSTRAINT %s %s' % (table, name, statement))
        for table, in self._triggered:
            self.connection.execute('ALTER TABLE %s ENABLE TRIGGER USER' % table)
        known = [*tables, 'expression_fts']
        if self.connection.execute('SELECT 1 FROM paragraph_embedding LIMIT 1').fetchone():
            from . import vectors
            if vectors.prepare(self.connection):
                vectors.index(self.connection)
                known.append('paragraph_vector')
        # By name: alone, ANALYZE reads every corpus of the server and waits for each.
        self.connection.execute('ANALYZE %s' % ', '.join('"%s"' % name for name in known))

    def publish(self) -> None:
        """Nothing but an end: the COMMIT published the copy, a connection that
        closes badly takes nothing back."""
        with contextlib.suppress(sqlite3.Error, peewee.DatabaseError):
            model.DB.close()

    def last_step(self) -> ContextManager[Callable[[], None]]:
        """Before the COMMIT: the number that tells later what became of it."""
        self.transaction = self.connection.execute(
            'SELECT pg_current_xact_id()::text').fetchone()[0]
        return _cut_after(self.connection, LAST_STEP)

    def landed(self) -> bool | None:
        """Is the copy there, after a COMMIT without an answer? None: nobody can tell.

        The server is asked about this very transaction. Tables in the schema
        prove nothing: another copy may have filled it since. No error leaves
        here: it would pass for that of the copy, and take away the list of what
        changed.
        """
        from . import pgcompat
        end = time.monotonic() + VERDICT
        while time.monotonic() < end:
            with contextlib.suppress(Exception), closing(
                    pgcompat.open_descriptor(self.path)) as connection, _cut_after(
                    connection, 5):
                status = connection.execute(
                    'SELECT pg_xact_status(?::xid8)', (self.transaction,)).fetchone()[0]
                if status != 'in progress':
                    return None if status is None else bool(status == 'committed')
            time.sleep(1)
        return None

    def clean(self) -> None:
        """Nothing: the transaction was undone."""


# ── the verb ─────────────────────────────────────────────────────────────────


def _open_source(path: str) -> tuple[Any, int]:
    """A connection whose transaction shows one state of the source, and its size."""
    if path.endswith('.mwipg'):
        from . import pgcompat
        connection: Any = pgcompat.open_descriptor(path, readonly=True)
        connection.execute('BEGIN ISOLATION LEVEL REPEATABLE READ')
        size = connection.execute(
            "SELECT coalesce(sum(pg_table_size(oid)), 0) FROM pg_class"
            " WHERE relnamespace = current_schema()::regnamespace"
            " AND relkind = 'r'").fetchone()[0]
        return connection, size
    connection = sqlite3.connect(
        pathlib.Path(path).as_uri() + '?mode=ro', uri=True, isolation_level=None)
    connection.text_factory = _text
    connection.execute('BEGIN')
    connection.execute('SELECT COUNT(*) FROM land').fetchone()  # The snapshot starts here.
    return connection, os.path.getsize(path)


def _tables(connection: Any) -> list[str]:
    return [name for name, in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").fetchall()
        if name not in _DERIVED and not name.startswith('sqlite_')]


def _last_number(source: Any, table: _Table) -> int:
    """The highest number given in a table, deleted rows included when it is known."""
    if table.key != ['id']:
        return 0
    last = source.execute('SELECT MAX(id) FROM "%s"' % table.name).fetchone()[0] or 0
    if hasattr(source, 'stream'):
        row = source.execute(
            "SELECT pg_sequence_last_value(pg_get_serial_sequence(?, 'id')::regclass)",
            ('"%s"' % table.name,)).fetchone()
    else:
        row = source.execute(
            'SELECT seq FROM sqlite_sequence WHERE name = ?', (table.name,)).fetchone()
    return max(last, (row and row[0]) or 0)


def _keep_level(source: Any, target: Any) -> None:
    """A migration the source has not had is still to run on its copy."""
    def applied(connection: Any) -> set[str]:
        return {version for version, in connection.execute(
            'SELECT version FROM schema_migrations').fetchall()}
    for version in sorted(applied(target) - applied(source)):
        target.execute('DELETE FROM schema_migrations WHERE version = ?', (version,))


def _transfer(source: Any, target: Any, build: Any, notes: _Notes,
              settled: Callable[[Callable[[], None]], None], rows: dict[str, int]) -> None:
    connection = target.open()
    if ('paragraph_embedding' in _tables(source) and source.execute(
            'SELECT 1 FROM paragraph_embedding LIMIT 1').fetchone()):
        target.expect_vectors()
    typed = connection if hasattr(connection, 'stream') else source
    with ExitStack() as after_commit, model.DB.atomic('IMMEDIATE'):
        target.check()
        build()
        _keep_level(source, connection)
        tables = {name: _Table(name, source, connection, typed) for name in _tables(connection)}
        for name in _tables(source):
            for column in tables[name].unknown if name in tables else ['']:
                quoted = ['"%s"' % item.replace('"', '""') for item in (column, name)]
                try:
                    count = source.execute('SELECT COUNT(%s) FROM %s' % (
                        quoted[0] if column else '*', quoted[1])).fetchone()[0]
                except sqlite3.Error as exc:  # A column computed by a failing expression.
                    raise Refused('%s, not of this program, cannot be read: %s' % (
                        '%s.%s' % (name, column) if column else name, exc)) from exc
                notes.ignore(name, column, count)
        progress = _Progress(sum(
            source.execute('SELECT COUNT(*) FROM "%s"' % name).fetchone()[0] for name in tables))
        target.suspend()
        for table in tables.values():
            with closing(_fitted(table, source, notes)) as fitted:
                target.load(table, progress.of(fitted))
            last = _last_number(source, table)
            if last:
                target.keep_numbers(table.name, last)
        print('[copy] rows loaded, building the indexes', flush=True)
        target.resume(tables, notes)
        print('[copy] comparing with the source', flush=True)
        for table in tables.values():
            rows[table.name] = _compare(table, source, connection, notes, progress)
        hurry = after_commit.enter_context(target.last_step())
        notes.seal()
        settled(hurry)


def _cause(exc: BaseException) -> BaseException:
    """The error that stopped the copy: a full disk makes SQLite undo the
    transaction by itself, and the ROLLBACK that follows fails over it."""
    while 'no transaction is active' in str(exc) and exc.__context__ is not None:
        exc = exc.__context__
    return exc


def copy(args: core.Namespace) -> int:
    """`db copy --to=PATH`: the corpus of `--db` copied to another engine.

    PATH ends with `.db`, a file that does not exist yet, or with `.mwipg`, a
    descriptor whose schema is absent or empty.

    Returns:
        int: 1 when the copy is complete and equal to the source, 0 when it
        was refused or failed; the target is then as it was before, unless the
        message says that nobody can tell.
    """
    from .controller import DbController, _migration_module
    origin = os.path.abspath(model.DB.database)
    asked = getattr(args, 'to', None)
    if not asked:
        raise core.UsageError('db copy needs --to=PATH, a new .db file or a .mwipg descriptor')
    path = os.path.abspath(asked)
    on_server = path.endswith('.mwipg')
    if not on_server and not path.endswith('.db'):
        raise core.UsageError('--to: the name ends with .db (SQLite) or .mwipg (PostgreSQL)')
    if not on_server and not model.on_postgresql():
        print('[copy] Error: both corpora are SQLite files: copy the file'
              ' (sqlite3 "%s" ".backup \'%s\'")' % (origin, path))
        return 0
    started = time.monotonic()
    notes = _Notes(getattr(args, 'report', None) or path + '.rejects.csv')
    rows: dict[str, int] = {}
    model.DB.close()
    try:
        # Each step of the end runs, whatever becomes of the others.
        with _undone_if_stopped() as settled, ExitStack() as ending, ExitStack() as undoing:
            ending.callback(model.use_database, origin)
            if os.path.lexists(notes.path):
                raise Refused('%s already exists, move it away' % notes.path)
            undoing.callback(notes.drop)
            source, size = _open_source(origin)
            ending.callback(source.close)
            target = _PostgresqlTarget(path) if on_server else _SqliteTarget(path, size)
            ending.callback(target.clean)
            try:
                _transfer(source, target, lambda: DbController.build_schema(
                    _migration_module()), notes, settled, rows)
            except (sqlite3.Error, peewee.DatabaseError) as exc:
                landed = (target.landed() if notes.sealed
                          and isinstance(target, _PostgresqlTarget) else False)
                if landed is None:
                    undoing.pop_all()  # The list is the only trace of what changed.
                    raise Refused(
                        'the server stopped answering at the last step (%s): nobody can tell'
                        ' whether the copy is there. Look at it with `land list --db=%s` once'
                        ' the server is back%s' % (exc, path, '; what changed is in %s'
                                                   % notes.path
                                                   if notes.counts or notes.unknown else '')
                    ) from exc
                if not landed:
                    raise
            if on_server:
                undoing.pop_all()  # The copy is there: the list stays with it.
            target.publish()
            undoing.pop_all()
    except (Refused, OSError, sqlite3.Error, peewee.DatabaseError, _Stopped) as exc:
        print('[copy] Error: %s' % (
            'stopped by %s' % exc if isinstance(exc, _Stopped) else _cause(exc)))
        return 0
    for name, count in rows.items():
        print('[copy] %s: %d rows, equal' % (name, count))
    told = bool(notes.counts or notes.unknown)
    if told:
        print('[copy] %d value(s) changed, %d row(s) left out: %s' % (
            notes.counts['changed'], notes.counts['left_out'], notes.path))
    print('Report: ' + json.dumps({
        'from': origin, 'to': path, 'rows': rows, 'changed': notes.counts['changed'],
        'left_out': notes.counts['left_out'], 'unknown': notes.unknown,
        'rejects': notes.path if told else None,
        'seconds': round(time.monotonic() - started, 1)}, ensure_ascii=False))
    return 1
