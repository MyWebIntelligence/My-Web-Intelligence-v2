"""Rebuild of what is derived for the search: `db reindex`.

The index `expression_fts` of migration 018 follows `expression` by its
triggers. A copy that lost it, or a writer that went round the triggers,
leaves it absent or out of step; MyWebAPI then answers 503
`search_unavailable` and names this verb.
"""
import sqlite3

import peewee

from . import core, model


def reindex(args: core.Namespace) -> int:
    """Recreate what is missing, rebuild the index from the pages, check it.

    `ensure_schema_018` recreates the table, its triggers and the indexes
    of 018 when they are missing (every statement is idempotent); the FTS5
    'rebuild' then reads title, description and readable back from
    `expression`, and 'integrity-check' with rank 1 compares the index with
    the pages it was built from.

    Args:
        args: Namespace, no argument read.

    Returns:
        int: 1 when the rebuilt index passes its check (the count of pages
        is printed), 0 when the check fails (the reason is printed).
    """
    if model.on_postgresql():
        return _reindex_postgresql()
    model.ensure_schema_018()
    with model.DB.atomic():
        model.DB.execute_sql(
            "INSERT INTO expression_fts(expression_fts) VALUES ('rebuild')")
    try:
        model.DB.execute_sql(
            "INSERT INTO expression_fts(expression_fts, rank)"
            " VALUES ('integrity-check', 1)")
    except (peewee.DatabaseError, sqlite3.DatabaseError) as exc:
        print(f"Full text index check failed: {exc}")
        return 0
    pages = model.DB.execute_sql(
        "SELECT COUNT(*) FROM expression_fts_docsize").fetchone()[0]
    print(f"Full text index rebuilt and checked: {pages} pages")
    return 1


def _reindex_postgresql() -> int:
    """The same rebuild, for the words the triggers keep in `expression_fts`."""
    from . import vectors
    from .postgresql import restore_text_index
    with model.DB.atomic('IMMEDIATE'):
        restore_text_index(model.DB.connection())
        model.DB.execute_sql("DELETE FROM expression_fts")
        model.DB.execute_sql(
            "INSERT INTO expression_fts (rowid, document)"
            " SELECT id, mwi_document(title, description, readable) FROM expression")
        model.DB.execute_sql("SELECT mwi_keep_folded()")
    pages, indexed = model.DB.execute_sql(
        "SELECT (SELECT COUNT(*) FROM expression),"
        " (SELECT COUNT(*) FROM expression_fts)").fetchone()
    if pages != indexed:
        print(f"Full text index check failed: {indexed} of {pages} pages")
        return 0
    print(f"Full text index rebuilt and checked: {pages} pages")
    vectors.install(model.DB.connection())
    with model.DB.atomic('IMMEDIATE'):
        connection = model.DB.connection()
        if vectors.prepare(connection, anew=True):
            vectors.index(connection)
            ready = connection.execute('SELECT COUNT(*) FROM paragraph_vector').fetchone()[0]
            print(f"Vectors of the passages: {ready} ready for the search")
    return 1
