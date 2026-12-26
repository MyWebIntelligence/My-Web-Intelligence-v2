"""A second connection to the corpus of a test, whichever engine keeps it."""
import contextlib
import os
import sqlite3

#: The suite judges the engine on PostgreSQL (see tests/conftest.py).
ON_POSTGRESQL = os.environ.get("MWI_TEST_ENGINE") == "postgresql"


def connect(path, timeout=5.0):
    """Another writer or reader, in autocommit: another program, or the API."""
    if str(path).endswith('.mwipg'):
        from mwi import pgcompat
        return pgcompat.open_descriptor(path, timeout=timeout)
    return sqlite3.connect(path, isolation_level=None, timeout=timeout)


def write(path, sql, params=(), timeout=5.0):
    """What another writer commits, by one statement that waits its turn: a
    correction made in MyWebAPI, or another command of the engine."""
    other = connect(path, timeout)
    try:
        other.execute(sql, params)
    finally:
        other.close()


@contextlib.contextmanager
def write_lock(path):
    """Hold the base against every writer for the `with` body."""
    other = connect(path)
    try:
        other.execute("BEGIN IMMEDIATE")
        try:
            yield other
        finally:
            other.execute("ROLLBACK")
    finally:
        other.close()
