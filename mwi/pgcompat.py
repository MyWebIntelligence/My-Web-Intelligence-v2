"""A PostgreSQL connection that answers like ``sqlite3``.

One corpus is one PostgreSQL schema. The file that stands for it among the
corpora is a descriptor, ``<name>.mwipg``::

    {"format": 1, "engine": "postgresql", "server": "<id>", "schema": "<schema>"}

It holds no secret: the address, the account and the password of the server are
in a private file, named by ``MWI_PG_SERVERS_FILE``.

:func:`connect` returns a :class:`Connection` with the part of the ``sqlite3``
interface the code uses, so one SQL text serves both engines. The adapter:

- translates ``?`` and ``:name``, ``IS ?``, ``BEGIN IMMEDIATE``,
  ``sqlite_master``, ``json_each`` and ``MATCH``, and answers the few ``PRAGMA`` that read the
  schema. A PRAGMA it does not know is an error, never a silent success;
- sends and returns the values SQLite does: dates as text, booleans as 0 and 1,
  sums as ``int``, averages as ``float``;
- raises the ``sqlite3`` exceptions. A lock that was not obtained says
  "database is locked" and carries ``sqlite_errorname``; a server that does not
  answer carries ``server_unavailable``.

``BEGIN IMMEDIATE`` takes one advisory lock per schema. It holds between the
writers that go through this file, as the write lock of a SQLite file does. A
statement that writes outside a transaction takes it too, for its own time.

This file exists twice, byte for byte: ``mwi/pgcompat.py`` in the engine and
``app/pgcompat.py`` in the API. A test of the API compares them.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import selectors
import sqlite3
import threading
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, NoReturn

import psycopg
from psycopg import sql as pgsql
from psycopg.adapt import AdaptersMap, Loader
from psycopg.pq import TransactionStatus
from psycopg.types.numeric import Int8Dumper
from psycopg.types.string import StrDumperUnknown

_log = logging.getLogger("mwi.pgcompat")

DESCRIPTOR_SUFFIX = ".mwipg"
SERVERS_FILE_VARIABLE = "MWI_PG_SERVERS_FILE"

#: The collation ``pg_c_utf8`` of the corpus columns exists from version 17 on.
MINIMUM_VERSION = 170000

#: A schema name this program creates or opens: never a system one.
_SCHEMA = re.compile(r"(?!pg_)[a-z_][a-z0-9_]{0,62}")
_RESERVED_SCHEMAS = frozenset({"public", "information_schema"})

#: Keys of a server the driver receives as they are.
_SERVER_KEYS = ("host", "port", "dbname", "user", "password", "sslmode", "sslrootcert")

#: Keys the API keeps beside them for itself. Any other one is a mistake: dropped in
#: silence, a misspelt ``host`` would lead to the server of this machine.
_OWN_KEYS = ("label", "origin", "state", "reason", "created_at")

_MAX_INT = 2**63 - 1

#: Lock not obtained, deadlock, write conflict: try again later.
_BUSY_STATES = frozenset({"55P03", "40P01", "40001"})

#: Connection lost, server stopping or starting, too many connections, account
#: or database refused. A connection that fails to open carries no state.
_LOST = ("08", "57P", "53300", "28", "3D")

#: A statement that writes. Alone, it takes the lock of the writers.
_WRITES = re.compile(
    r"\s*(?:(?:INSERT|UPDATE|DELETE)\b|WITH\b.*\)\s*(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b)",
    re.IGNORECASE | re.DOTALL,
)


class DescriptorError(sqlite3.DatabaseError):
    """The descriptor, or the entry of its server, cannot be used."""


# ── descriptor and server ────────────────────────────────────────────────────


def is_descriptor(path: str | os.PathLike[str]) -> bool:
    """True when ``path`` names a PostgreSQL corpus."""
    return os.fspath(path).endswith(DESCRIPTOR_SUFFIX)


def valid_schema(name: str) -> bool:
    """True when ``name`` can be the schema of a corpus."""
    return bool(_SCHEMA.fullmatch(name)) and name not in _RESERVED_SCHEMAS


def read_descriptor(path: str | os.PathLike[str]) -> tuple[str, str]:
    """``(server id, schema)`` of a descriptor."""
    name = os.path.basename(os.fspath(path))
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise DescriptorError(f"{name}: no such corpus") from exc
    except (OSError, ValueError) as exc:
        raise DescriptorError(f"{name}: unreadable descriptor") from exc
    if (
        not isinstance(data, dict)
        or data.get("format") != 1
        or data.get("engine") != "postgresql"
        or not isinstance(data.get("server"), str)
        or not isinstance(data.get("schema"), str)
        or not valid_schema(data["schema"])
    ):
        raise DescriptorError(f"{name}: not a PostgreSQL corpus descriptor")
    return data["server"], data["schema"]


def read_server(server_id: str, servers_file: str | os.PathLike[str] | None = None) -> dict:
    """The connection parameters of a server, from the private file."""
    source = servers_file or os.environ.get(SERVERS_FILE_VARIABLE)
    if not source:
        raise DescriptorError(f"{SERVERS_FILE_VARIABLE} is not set: no PostgreSQL server is known")
    try:
        known = json.loads(Path(source).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DescriptorError("the file of the PostgreSQL servers is unreadable") from exc
    servers = known.get("servers") if isinstance(known, dict) else None
    if not isinstance(servers, dict):
        raise DescriptorError('the file of the PostgreSQL servers has no "servers" object')
    try:
        entry = servers[server_id]
    except KeyError as exc:  # The cause tells the API that the server was forgotten.
        raise DescriptorError(f"PostgreSQL server unknown here: {server_id}") from exc
    if not isinstance(entry, dict):
        raise DescriptorError(f"PostgreSQL server {server_id}: its entry is not an object")
    unknown = sorted(set(entry) - set(_SERVER_KEYS) - set(_OWN_KEYS))
    if unknown:  # The names only: a value may be the password.
        raise DescriptorError(
            f"PostgreSQL server {server_id}: unknown key: {', '.join(map(repr, unknown))}"
        )
    return {key: entry[key] for key in _SERVER_KEYS if entry.get(key) not in (None, "")}


def open_descriptor(
    path: str | os.PathLike[str],
    *,
    servers_file: str | os.PathLike[str] | None = None,
    **options: Any,
) -> Connection:
    """Connect to the corpus a descriptor names; ``options`` as in :func:`connect`."""
    server_id, schema = read_descriptor(path)
    return connect(read_server(server_id, servers_file), schema, **options)


# ── values ───────────────────────────────────────────────────────────────────


class _IntDumper(Int8Dumper):
    """Every integer travels as BIGINT: the driver would pick a type per value."""

    def dump(self, obj: Any) -> Any:
        if not -_MAX_INT - 1 <= obj <= _MAX_INT:
            # The words of sqlite3, which the callers already recognise.
            raise OverflowError("Python int too large to convert to SQLite INTEGER")
        return b"%d" % int(obj)


class _TextDumper(StrDumperUnknown):
    """PostgreSQL refuses the NUL character in a text: it is replaced, and said.

    By one character, U+FFFD: a removal would shift the positions of the
    extracts coded in the page.
    """

    def dump(self, obj: str) -> Any:
        if "\x00" in obj:
            _log.warning("NUL character replaced in a text of %d characters", len(obj))
            obj = obj.replace("\x00", "\ufffd")
        return super().dump(obj)


class _DateDumper(StrDumperUnknown):
    """A date is stored as the text ``sqlite3`` writes."""

    def dump(self, obj: Any) -> Any:
        text = obj.isoformat(" ") if isinstance(obj, datetime.datetime) else obj.isoformat()
        return text.encode()


class _NumberLoader(Loader):
    """NUMERIC (sum of BIGINT, average) as ``int`` or ``float``, never ``Decimal``."""

    def load(self, data: Any) -> int | float:
        text = bytes(data)
        return int(text) if text.lstrip(b"-").isdigit() else float(text)


class _FlagLoader(Loader):
    """BOOLEAN as 1 or 0."""

    def load(self, data: Any) -> int:
        return int(bytes(data) == b"t")


def _adapt(known: AdaptersMap) -> None:
    """Teach a connection the values of SQLite."""
    known.register_dumper(int, _IntDumper)
    known.register_dumper(bool, _IntDumper)
    known.register_dumper(str, _TextDumper)
    known.register_dumper(datetime.datetime, _DateDumper)
    known.register_dumper(datetime.date, _DateDumper)
    known.register_loader("numeric", _NumberLoader)
    known.register_loader("bool", _FlagLoader)


class Row(Sequence):
    """A row read by position or by column name, like ``sqlite3.Row``."""

    __slots__ = ("_names", "_values")

    def __init__(self, names: tuple[str, ...], values: tuple[Any, ...]) -> None:
        self._names = names
        self._values = values

    def __getitem__(self, key: Any) -> Any:
        if not isinstance(key, str):
            return self._values[key]
        try:
            return self._values[self._names.index(key)]
        except ValueError:
            folded = key.lower()
            for name, value in zip(self._names, self._values, strict=True):
                if name.lower() == folded:
                    return value
            raise IndexError("No item with that key") from None

    def __len__(self) -> int:
        return len(self._values)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Row):
            return self._names == other._names and self._values == other._values
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self._names, self._values))

    def __repr__(self) -> str:
        return f"Row({dict(zip(self._names, self._values, strict=True))!r})"

    def keys(self) -> list[str]:
        return list(self._names)


# ── translation of the SQL ───────────────────────────────────────────────────

_TOKEN = re.compile(
    r"""(?P<text>'(?:[^']|'')*'|"(?:[^"]|"")*"|--[^\n]*|/\*.*?\*/|::)"""
    r"""|(?P<mark>\?)|:(?P<name>[A-Za-z_]\w*)|(?P<percent>%)"""
    r"""|(?P<same>(?i:\bIS(?P<other>\s+NOT)?)\s+(?=\?|:[A-Za-z_]))"""
    r"""|(?P<catalog>\bsqlite_master\b)|(?P<own>\b(?:json_each|lower)(?=\s*\())"""
    r"""|(?P<match>\bexpression_fts\s+WHERE\s+expression_fts\s+MATCH\s+"""
    r"""(?P<query>\?|:[A-Za-z_]\w*))""",
    re.DOTALL,
)

#: Tables, indexes and triggers of the corpus, under the names SQLite gives them.
_CATALOG = """(
    SELECT CASE c.relkind WHEN 'i' THEN 'index' ELSE 'table' END AS type,
           c.relname::text AS name, coalesce(t.relname, c.relname)::text AS tbl_name,
           CASE c.relkind WHEN 'i' THEN pg_get_indexdef(c.oid) END AS sql
    FROM pg_class c
    LEFT JOIN pg_index x ON x.indexrelid = c.oid LEFT JOIN pg_class t ON t.oid = x.indrelid
    WHERE c.relnamespace = current_schema()::regnamespace AND c.relkind IN ('r', 'i')
    UNION ALL
    SELECT 'trigger', g.tgname::text, r.relname::text, pg_get_triggerdef(g.oid)
    FROM pg_trigger g JOIN pg_class r ON r.oid = g.tgrelid
    WHERE r.relnamespace = current_schema()::regnamespace AND NOT g.tgisinternal
)"""


@lru_cache(maxsize=2048)
def translate(statement: str, bound: bool) -> str:
    """The statement as psycopg takes it. ``bound``: values come with it."""

    def one(match: re.Match[str]) -> str:
        if match["text"]:
            return match["text"].replace("%", "%%") if bound else match["text"]
        if match["match"]:
            mark = "%s" if match["query"] == "?" else f"%({match['query'][1:]})s"
            return f"mwi_fts_search({mark}) AS expression_fts WHERE TRUE"
        if match["mark"]:
            return "%s"
        if match["name"]:
            return f"%({match['name']})s"
        if match["same"]:
            return "IS DISTINCT FROM " if match["other"] else "IS NOT DISTINCT FROM "
        if match["percent"]:
            return "%%" if bound else "%"
        if match["catalog"]:
            return _CATALOG
        return f"mwi_{match['own']}"  # A function of the schema, with the rules of SQLite.

    return _TOKEN.sub(one, statement)


# ── errors ───────────────────────────────────────────────────────────────────


def translated(exc: psycopg.Error) -> sqlite3.Error:
    """The ``sqlite3`` exception a caller expects for ``exc``."""
    state = exc.sqlstate or ""
    text = str(exc).strip()
    if state in _BUSY_STATES:
        busy = sqlite3.OperationalError(f"database is locked ({text})")
        setattr(busy, "sqlite_errorname", "SQLITE_BUSY")  # noqa: B010 (absent before Python 3.11)
        return busy
    if state.startswith(_LOST) or (not state and isinstance(exc, psycopg.OperationalError)):
        lost = sqlite3.OperationalError(f"PostgreSQL server unavailable ({text})")
        lost.server_unavailable = True  # type: ignore[attr-defined]
        return lost
    if state == "53100":
        return sqlite3.OperationalError(f"database or disk is full ({text})")
    if isinstance(exc, psycopg.IntegrityError | psycopg.DataError):
        kind = sqlite3.DataError if isinstance(exc, psycopg.DataError) else sqlite3.IntegrityError
        return kind(exc.diag.message_primary or text)  # The rest of the text quotes the row.
    if isinstance(exc, psycopg.ProgrammingError):
        return sqlite3.OperationalError(text)
    if isinstance(exc, psycopg.OperationalError):
        return sqlite3.OperationalError(text)
    return sqlite3.DatabaseError(text)


def _fail(exc: psycopg.Error) -> NoReturn:
    raise translated(exc) from None  # Chained, a trace in a log would quote the row.


def is_unavailable(exc: BaseException | None) -> bool:
    """True when ``exc``, or an exception it comes from, is a server that does not answer."""
    while exc is not None:
        if getattr(exc, "server_unavailable", False):
            return True
        exc = exc.__cause__ or getattr(exc, "orig", None)
    return False


# ── cursor ───────────────────────────────────────────────────────────────────


class Cursor:
    """The ``sqlite3.Cursor`` of an adapted connection."""

    arraysize = 1

    def __init__(self, connection: Connection) -> None:
        self.connection = connection
        connection._check_open()
        try:
            self._raw = connection.raw.cursor()
        except psycopg.Error as exc:  # The server closed the connection.
            _fail(exc)
        self._names: tuple[str, ...] = ()
        #: Rows computed here (PRAGMA) instead of read from the server.
        self._given: list[tuple[Any, ...]] | None = None
        self._closed = False

    def _check_open(self) -> None:
        """A closed cursor is not read: the driver and the rows computed here would answer."""
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed cursor.")

    # -- execution

    def execute(self, statement: str, parameters: Any = None) -> Cursor:
        self._check_open()
        self.connection._check_open()
        self._given = None
        word = statement.lstrip()[:12].upper()
        if word.startswith("PRAGMA"):
            self._names, self._given = self.connection._pragma(statement)
            return self
        if word.startswith("BEGIN IMMED") or word.startswith("BEGIN EXCLU"):
            self.connection._begin_immediate()
            self._names, self._given = (), []
            return self
        if word.startswith(("COMMIT", "END")) and self.connection.in_error:
            # The server would answer ROLLBACK without an error: the loss is said here.
            self.connection._roll_back()
            raise sqlite3.OperationalError(
                "the transaction had failed: nothing was written, it is rolled back"
            )
        if not isinstance(parameters, Mapping):
            parameters = tuple(parameters) if parameters else None
        with self.connection._writing(statement):
            self._raw.execute(translate(statement, parameters is not None), parameters)
        self._names = tuple(column.name for column in self._raw.description or ())
        return self

    def executemany(self, statement: str, parameters: Iterable[Any]) -> Cursor:
        self._check_open()
        self.connection._check_open()
        self._given = None
        self._names = ()
        with self.connection._writing(statement):
            self._raw.executemany(translate(statement, True), parameters)
        return self

    # -- results

    def _shape(self, values: tuple[Any, ...]) -> Any:
        return Row(self._names, values) if self.connection.row_factory else values

    def fetchone(self) -> Any:
        self._check_open()
        if self._given is not None:
            return self._shape(self._given.pop(0)) if self._given else None
        if self._raw.description is None:
            return None
        values = self._raw.fetchone()
        return None if values is None else self._shape(values)

    def fetchmany(self, size: int | None = None) -> list[Any]:
        rows = []
        for _ in range(size or self.arraysize):
            row = self.fetchone()
            if row is None:
                break
            rows.append(row)
        return rows

    def fetchall(self) -> list[Any]:
        self._check_open()
        if self._given is not None:
            values, self._given = self._given, []
        elif self._raw.description is None:
            return []
        else:
            values = self._raw.fetchall()
        return [self._shape(row) for row in values] if self.connection.row_factory else values

    def __iter__(self) -> Iterator[Any]:
        while (row := self.fetchone()) is not None:
            yield row

    def __next__(self) -> Any:
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row

    @property
    def description(self) -> list[tuple[Any, ...]] | None:
        return [(name, None, None, None, None, None, None) for name in self._names] or None

    @property
    def rowcount(self) -> int:
        return -1 if self._given is not None else self._raw.rowcount

    @property
    def lastrowid(self) -> NoReturn:
        raise sqlite3.NotSupportedError("write INSERT ... RETURNING id, which both engines accept")

    def close(self) -> None:
        self._closed = True
        self._raw.close()


# ── connection ───────────────────────────────────────────────────────────────

_PRAGMA = re.compile(
    r"\s*PRAGMA\s+(?P<name>\w+)\s*(?:\(\s*(?P<argument>[^)]*?)\s*\)|=\s*(?P<value>\S+?))?\s*;?\s*",
    re.IGNORECASE,
)

_FOREIGN_KEYS = """
    SELECT c.oid::bigint, k.ord - 1, p.relname::text, a.attname::text, r.attname::text,
           c.confupdtype::text, c.confdeltype::text
    FROM pg_constraint c
    JOIN pg_class p ON p.oid = c.confrelid
    CROSS JOIN LATERAL unnest(c.conkey, c.confkey) WITH ORDINALITY AS k(own, other, ord)
    JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.own
    JOIN pg_attribute r ON r.attrelid = c.confrelid AND r.attnum = k.other
    WHERE c.contype = 'f' AND c.conrelid = to_regclass(%s) ORDER BY c.oid, k.ord"""

_COLUMNS = """
    SELECT a.attnum - 1, a.attname::text, upper(format_type(a.atttypid, a.atttypmod)),
           a.attnotnull::int, pg_get_expr(d.adbin, d.adrelid),
           coalesce(array_position(i.indkey::int2[], a.attnum) + 1, 0)
    FROM pg_attribute a
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    LEFT JOIN pg_index i ON i.indrelid = a.attrelid AND i.indisprimary
    WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY a.attnum"""

_ACTIONS = {
    "a": "NO ACTION",
    "r": "RESTRICT",
    "c": "CASCADE",
    "n": "SET NULL",
    "d": "SET DEFAULT",
}


class Connection:
    """The ``sqlite3.Connection`` of a corpus kept in PostgreSQL (autocommit)."""

    def __init__(
        self, raw: psycopg.Connection, schema: str, key: tuple[Any, ...] | None = None
    ) -> None:
        self.raw = raw
        self.schema = schema
        #: Any true value gives :class:`Row`, as ``sqlite3.Row`` does.
        self.row_factory: Any = None
        #: Accepted for compatibility: a text of PostgreSQL is always valid UTF-8.
        self.text_factory: Any = str
        #: What the connection is kept for once closed (None: it is not kept).
        self._key = key
        self._closed = False

    # -- execution

    def cursor(self) -> Cursor:
        return Cursor(self)

    def execute(self, statement: str, parameters: Any = None) -> Cursor:
        return Cursor(self).execute(statement, parameters)

    def executemany(self, statement: str, parameters: Iterable[Any]) -> Cursor:
        return Cursor(self).executemany(statement, parameters)

    def executescript(self, script: str) -> None:
        """Run a script written for PostgreSQL, untranslated."""
        self._check_open()
        try:
            self.raw.execute(script.encode())
        except psycopg.Error as exc:
            _fail(exc)

    def stream(self, statement: str, parameters: Any = None, *, size: int = 200) -> Iterator[Any]:
        """The rows of a large result, read by packets of ``size``.

        An ordinary cursor of the driver loads the whole result in memory. The
        server keeps this one, and other statements may run between two rows.
        """
        self._check_open()
        name = f"mwi_{time.monotonic_ns()}"
        if not isinstance(parameters, Mapping):
            parameters = tuple(parameters) if parameters else None
        try:
            cursor = self.raw.cursor(name=name, withhold=True)
            try:
                cursor.itersize = size
                cursor.execute(translate(statement, parameters is not None), parameters)
                names = tuple(column.name for column in cursor.description or ())
                for values in cursor:
                    yield Row(names, values) if self.row_factory else values
                    self._check_open()
            finally:
                # A reading left halfway may end after its connection was given back, which
                # closed the cursor: a word more would land in the work of the next caller.
                if not self._closed:
                    cursor.close()
        except psycopg.Error as exc:
            _fail(exc)

    # -- transaction

    @property
    def in_transaction(self) -> bool:
        return self.raw.info.transaction_status not in (
            TransactionStatus.IDLE,
            TransactionStatus.UNKNOWN,
        )

    @property
    def in_error(self) -> bool:
        return self.raw.info.transaction_status == TransactionStatus.INERROR

    def _begin_immediate(self) -> None:
        """``BEGIN``, then the lock of the writers of this schema.

        Each statement of the transaction sees what was committed before it
        (READ COMMITTED), so what is read after the lock is up to date.
        """
        try:
            # One exchange with the server. `schema` is a checked name: nothing to escape.
            self.raw.execute(
                "BEGIN; SELECT pg_advisory_xact_lock("
                f"hashtextextended('mwi:{self.schema}', 0))".encode()
            )
        except psycopg.Error as exc:
            if self.in_transaction:
                self._roll_back()
            _fail(exc)

    def _roll_back(self) -> None:
        """``ROLLBACK`` after a failure: the server may be gone by then."""
        try:
            self.raw.execute("ROLLBACK")
        except psycopg.Error as exc:
            _fail(exc)

    @contextmanager
    def _writing(self, statement: str) -> Iterator[None]:
        """Run one statement; when it writes alone, under the lock of the writers.

        A page read then rewritten under the lock would otherwise lose what a
        lone UPDATE wrote in between.
        """
        alone = not self.in_transaction and _WRITES.match(statement) is not None
        if alone:
            self._begin_immediate()
        try:
            yield
            if alone:
                self.raw.execute("COMMIT")
        except BaseException as exc:
            if alone and self.in_transaction:
                self._roll_back()
            if isinstance(exc, psycopg.Error):
                _fail(exc)
            raise

    def commit(self) -> None:
        if self.in_transaction:
            self.execute("COMMIT")

    def rollback(self) -> None:
        if self.in_transaction:
            self.execute("ROLLBACK")

    # -- schema

    def _pragma(self, statement: str) -> tuple[tuple[str, ...], list[tuple[Any, ...]]]:
        match = _PRAGMA.fullmatch(statement)
        name = match["name"].lower() if match else ""
        argument = ((match["argument"] if match else None) or "").strip("'\"")
        names: tuple[str, ...]
        try:
            if name == "table_info":
                names = ("cid", "name", "type", "notnull", "dflt_value", "pk")
                return names, self.raw.execute(_COLUMNS, (_quoted(argument),)).fetchall()
            if name == "foreign_key_list":
                names = ("id", "seq", "table", "from", "to", "on_update", "on_delete", "match")
                rows = self.raw.execute(_FOREIGN_KEYS, (_quoted(argument),)).fetchall()
                return names, [
                    (*row[:5], _ACTIONS[row[5]], _ACTIONS[row[6]], "NONE") for row in rows
                ]
            if name == "foreign_keys" and match and (match["value"] or "1") in ("1", "ON"):
                return ("foreign_keys",), [(1,)]
            if name == "foreign_key_check":
                # The server holds every key at all times: there is no row to report.
                return ("table", "rowid", "parent", "fkid"), []
            if name == "busy_timeout" and match and match["value"]:
                self.raw.execute(
                    "SELECT set_config('lock_timeout', %s, false)", (str(int(match["value"])),)
                )
                return ("timeout",), [(int(match["value"]),)]
        except psycopg.Error as exc:
            _fail(exc)
        raise sqlite3.NotSupportedError(f"no equivalent on PostgreSQL: {statement.strip()}")

    # -- end

    def _check_open(self) -> None:
        """A connection given back may already serve another caller."""
        if self._closed:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")

    def close(self) -> None:
        if self._closed:  # Given back already: it may serve another caller.
            return
        self._closed = True
        if self._key is not None:
            _give_back(self._key, self.raw)
        else:
            self.raw.close()


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ── opening, with connections kept open ──────────────────────────────────────


#: The wait for a server that keeps the connection open and says nothing, in seconds.
PROBE_SECONDS = 5.0


def _answers(raw: psycopg.Connection) -> bool:
    """Make a connection as new; False when its server is gone, or frozen.

    The system of a frozen server still acknowledges what it is sent: only the time tells.
    """
    end = time.monotonic() + PROBE_SECONDS
    link = raw.pgconn
    try:
        link.send_query(b"CLOSE ALL; RESET ALL")
        with selectors.DefaultSelector() as wait:
            wait.register(link.socket, selectors.EVENT_READ)
            while True:
                while link.is_busy():
                    if not wait.select(max(0.0, end - time.monotonic())):
                        return False
                    link.consume_input()
                result = link.get_result()
                if result is None:
                    return True
                if result.status != psycopg.pq.ExecStatus.COMMAND_OK:
                    return False
    except (psycopg.Error, OSError):
        return False


#: Idle connections one process keeps, whatever the number of corpora. Those in use are not
#: counted, nor those of the other processes: a server accepts 100 in all by default.
KEPT = 24
#: An idle connection older than this is not reused. It is closed when another one comes
#: back: a process that opens nothing more keeps its last ones until it ends.
IDLE_SECONDS = 300.0

#: (when it was given back, its server, schema and mode, the connection), oldest first.
_idle: list[tuple[float, tuple[Any, ...], psycopg.Connection]] = []
_idle_guard = threading.Lock()


def _take(key: tuple[Any, ...]) -> psycopg.Connection | None:
    """The last idle connection of ``key`` that still answers, or None."""
    while True:
        with _idle_guard:
            at = next((i for i in range(len(_idle) - 1, -1, -1) if _idle[i][1] == key), None)
            if at is None:
                return None
            since, _, raw = _idle.pop(at)
        if time.monotonic() - since < IDLE_SECONDS and not raw.closed and _answers(raw):
            return raw
        raw.close()


def _give_back(key: tuple[Any, ...], raw: psycopg.Connection) -> None:
    """Keep ``raw``, and close those that are too old or too many."""
    if raw.info.transaction_status != TransactionStatus.IDLE:
        raw.close()
        return
    now = time.monotonic()
    with _idle_guard:
        _idle.append((now, key, raw))
        extra = max(0, len(_idle) - KEPT)
        while extra < len(_idle) and now - _idle[extra][0] >= IDLE_SECONDS:
            extra += 1
        dropped = _idle[:extra]
        del _idle[:extra]
    for _, _, old in dropped:
        old.close()


def close_idle() -> None:
    """Close every idle connection (end of the program, server changed)."""
    with _idle_guard:
        dropped = _idle[:]
        _idle.clear()
    for _, _, raw in dropped:
        raw.close()


def connect(
    server: Mapping[str, Any],
    schema: str,
    *,
    readonly: bool = False,
    timeout: float = 5.0,
    keep: bool = False,
) -> Connection:
    """Open a corpus: ``schema`` on ``server`` (see :func:`read_server`).

    ``timeout`` is the wait for a lock, in seconds, as in ``sqlite3.connect``.
    ``keep`` takes an idle connection when there is one and gives it back at
    ``close()``: for a program that opens a corpus many times a second.
    """
    if not valid_schema(schema):
        raise DescriptorError(f"not a schema name for a corpus: {schema!r}")
    key = (tuple(sorted(server.items())), schema, readonly, timeout) if keep else None
    raw = None if key is None else _take(key)
    if raw is None:
        raw = open_server(server, schema, readonly=readonly, timeout=timeout)
    return Connection(raw, schema, key)


#: A machine that vanishes closes nothing: the connection gives up after about 30 seconds.
_PATIENCE = {
    "connect_timeout": 5,
    "keepalives_idle": 10,
    "keepalives_interval": 5,
    "keepalives_count": 4,
    "tcp_user_timeout": 30000,
}


def guarded(server: Mapping[str, Any]) -> dict[str, Any]:
    """The entry of a server, with what its password may meet.

    A server that proves nothing of itself never gets it in clear, nor its MD5 digest,
    soon broken, encrypted link or not: any machine that answers at the address could ask
    for it. SCRAM, the way of PostgreSQL since version 14, gives nothing of it away.
    """
    if server.get("sslmode") in ("verify-ca", "verify-full"):
        return dict(server)
    return {**server, "require_auth": "!password,!md5"}


def open_server(
    server: Mapping[str, Any],
    schema: str | None = None,
    *,
    readonly: bool = False,
    timeout: float = 5.0,
) -> psycopg.Connection:
    """A driver connection to ``server``, in autocommit, ``schema`` as its only path."""
    settings = {
        "search_path": schema or "pg_catalog",
        "lock_timeout": str(int(timeout * 1000)),
        "default_transaction_read_only": "on" if readonly else "off",
        # What is read after the lock of the writers has to be up to date.
        "default_transaction_isolation": r"read\ committed",
        # A plan kept for all the values misjudges a land of ten pages and one of a million.
        "plan_cache_mode": "force_custom_plan",
        "jit": "off",
    }
    try:
        raw = psycopg.connect(
            **{**_PATIENCE, "application_name": "mwi", **guarded(server)},
            options=" ".join(f"-c {name}={value}" for name, value in settings.items()),
            client_encoding="UTF8",
            autocommit=True,
            prepare_threshold=None,
        )
    except psycopg.Error as exc:
        # Not chained: the frames of the driver hold the password.
        raise translated(exc) from None
    except UnicodeError:
        raise DescriptorError("the entry of the PostgreSQL server is unreadable") from None
    if not _answers(raw):  # A pooler lets in, whatever the state of the server behind it.
        raw.close()
        raise translated(psycopg.OperationalError("it accepts the connection and says nothing"))
    encoding = raw.info.parameter_status("server_encoding")
    if raw.info.server_version < MINIMUM_VERSION or encoding != "UTF8":
        said = f"PostgreSQL {raw.info.server_version // 10000}, {encoding}"
        raw.close()
        raise DescriptorError(
            f"a corpus needs PostgreSQL {MINIMUM_VERSION // 10000} or later, in UTF8: {said}"
        )
    _adapt(raw.adapters)
    raw.add_notice_handler(_said)
    return raw


def _said(notice: psycopg.errors.Diagnostic) -> None:
    """A WARNING of the server goes to the log; its lesser notes do not."""
    if notice.severity_nonlocalized == "WARNING":
        _log.warning("%s", notice.message_primary)


def create_schema(server: Mapping[str, Any], schema: str) -> None:
    """Create the empty schema of a new corpus; an existing one is an error."""
    if not valid_schema(schema):
        raise DescriptorError(f"not a schema name for a corpus: {schema!r}")
    with open_server(server) as raw:
        try:
            raw.execute(pgsql.SQL("CREATE SCHEMA {}").format(pgsql.Identifier(schema)))
        except psycopg.Error as exc:
            _fail(exc)
