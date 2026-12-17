"""Migration 018: phase C schema (states, provenance, history, trash, search).

Additive only: no existing column is dropped, renamed or retyped, and no
existing table is rebuilt. A table without its cascades keeps none, as
SQLite cannot change a foreign key in place.

1. Columns, by the idempotent ALTER of migration 017, in the order the model
   declares them (ALTER puts them last, as the model does): nine on
   `taggedcontent`, one on `tag`, five on `searchquery`. The NOT NULL
   column carries its DEFAULT in the statement, as in the model's DDL.
2. Tables of `model.SCHEMA_018_MODELS`, created from the model.
3. `model.ensure_schema_018`: indexes, `expression_fts`, triggers. The same
   call as `db setup`, so a migrated base and a new one agree.
4. Provenance proven by the search log: one `expressionquery` row, depth 0,
   per (page, query) that `searchresultlog.expression_id` ties together,
   dated by the earliest log row; a row whose page or query is gone is
   skipped and counted. That date is the log's own, local time as
   the engine wrote it; nothing else is inferred, older descendants stay
   "out of query".
5. 'rebuild' of the full text index from `expression`, then ANALYZE, without
   which the list index is not chosen.

Each step can run again with no effect: a run cut halfway leaves no version
recorded and the next one completes the schema. The rebuild reads every
page: about a minute for 100 000 pages (measured in C0b under SQLite 3.47.1).
"""
from mwi import model

COLUMNS = (
    ('taggedcontent', 'created_at DATETIME'),
    ('taggedcontent', 'created_by TEXT'),
    ('taggedcontent', 'created_by_name TEXT'),
    ('taggedcontent', 'updated_at DATETIME'),
    ('taggedcontent', 'updated_by TEXT'),
    ('taggedcontent', 'updated_by_name TEXT'),
    ('taggedcontent', 'revision INTEGER NOT NULL DEFAULT 1'),
    ('taggedcontent', 'text_revision INTEGER'),
    ('taggedcontent', 'anchor TEXT'),
    ('tag', 'definition TEXT'),
    ('searchquery', 'crawl_depth INTEGER'),
    ('searchquery', 'crawled_at DATETIME'),
    ('searchquery', 'date_from DATETIME'),
    ('searchquery', 'date_to DATETIME'),
    ('searchquery', 'providers_requested TEXT'),
)


def _add_column(table: str, definition: str) -> None:
    """Run a defensive ALTER TABLE, ignoring the duplicate column error."""
    with model.DB.atomic():
        try:
            model.DB.execute_sql(f"ALTER TABLE {table} ADD COLUMN {definition}")
        except Exception as exc:
            msg = str(exc).lower()
            if 'duplicate column name' in msg or 'already exists' in msg:
                print(f"Column already exists for {table}: {definition}, skipping")
            else:
                raise


def upgrade():
    print("Starting phase C schema migration (018)...")
    for table, definition in COLUMNS:
        _add_column(table, definition)
    print("  columns of taggedcontent, tag and searchquery ready")

    models = list(model.SCHEMA_018_MODELS)
    # bind_ctx: the tables go to the connection this migration was given,
    # whatever database the model classes were bound to.
    with model.DB.bind_ctx(models):
        model.DB.create_tables(models, safe=True)
    model.ensure_schema_018(model.DB)
    print("  tables, indexes, full text table and triggers ready")

    # A writer without foreign keys may have left log rows whose page or
    # query is gone: OR IGNORE does not cover a foreign key failure, so they
    # are left out here, and counted.
    with model.DB.atomic():
        cursor = model.DB.execute_sql(
            "INSERT OR IGNORE INTO expressionquery"
            " (expression_id, searchquery_id, depth, found_at)"
            " SELECT expression_id, search_query_id, 0, MIN(created_at)"
            " FROM searchresultlog WHERE expression_id IS NOT NULL"
            " AND expression_id IN (SELECT id FROM expression)"
            " AND search_query_id IN (SELECT id FROM searchquery)"
            " GROUP BY expression_id, search_query_id")
        dangling = model.DB.execute_sql(
            "SELECT COUNT(*) FROM searchresultlog WHERE expression_id IS NOT NULL"
            " AND (expression_id NOT IN (SELECT id FROM expression)"
            " OR search_query_id NOT IN (SELECT id FROM searchquery))"
        ).fetchone()[0]
    print(f"  provenance: {cursor.rowcount} proven search result(s) recorded")
    if dangling:
        print(f"  provenance: {dangling} log row(s) skipped, their page or"
              " query no longer exists")

    model.DB.execute_sql(
        "INSERT INTO expression_fts(expression_fts) VALUES ('rebuild')")
    model.DB.execute_sql("ANALYZE")
    print("  full text index rebuilt, statistics gathered")
