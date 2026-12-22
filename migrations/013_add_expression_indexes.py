"""Add composite/secondary indexes on `expression` for the client read paths.

Sprint-indexing (2026-06). `expression` is the hot table for MyWebClient /
MyWebAPI: listing a land filtered by relevance / http_status / depth and
sorted by relevance, plus the per-land aggregations (status / fetch_method /
relevance distributions, domain rollups). On databases imported from the
legacy My Web Intelligence system, the `expression` table was created
WITHOUT the Peewee foreign-key / url indexes, so those queries fell back to
full table scans + temp b-tree sorts — catastrophic past ~100k rows.

Idempotent and defensive:
- every index uses `CREATE INDEX IF NOT EXISTS` (re-run = no-op);
- an index is skipped if one of its columns does not exist (legacy bases
  missing e.g. `fetch_method` are not broken — migration 009 adds it first
  in the normal in-order run);
- a composite is skipped when an index of another name already carries the
  same column sequence: a base built by `db setup` has the five of them from
  the model, as `expression_land_id_*`, and would index each sequence twice;
- the single-column heal indexes (url, domain_id) are created only when no
  existing index already leads with that column, so a fresh `db setup`
  (which already has Peewee's `expression_url` / `expression_domain_id`) is
  not duplicated.

`(land_id, relevance, id)` also covers any bare `WHERE land_id = ?` via its
leftmost prefix, so no standalone land_id index is created here.
"""

from mwi import model


# Composite indexes. The names are new; the column sequences are not always:
# the model declares the same five, so a base built by `db setup` already
# carries them under Peewee's names. `upgrade()` compares columns, not names.
_COMPOSITE_INDEXES = (
    ("idx_expression_land_relevance", ["land_id", "relevance", "id"]),
    ("idx_expression_land_status",    ["land_id", "http_status"]),
    ("idx_expression_land_depth",     ["land_id", "depth"]),
    ("idx_expression_land_domain",    ["land_id", "domain_id"]),
    ("idx_expression_land_fetchm",    ["land_id", "fetch_method"]),
)

# Single-column heal indexes for legacy-imported bases.
_HEAL_INDEXES = (
    ("idx_expression_url",       "url"),
    ("idx_expression_domain_id", "domain_id"),
)


def _table_columns(table: str) -> set:
    """Return the set of column names of `table`."""
    return {row[1] for row in
            model.DB.execute_sql(f"PRAGMA table_info('{table}')").fetchall()}


def _leading_columns(table: str) -> set:
    """Return the set of columns that already lead an index on `table`."""
    cols = set()
    rows = model.DB.execute_sql(f"PRAGMA index_list('{table}')").fetchall()
    for row in rows:
        index_name = row[1]
        info = model.DB.execute_sql(
            "SELECT * FROM pragma_index_info(?)", (index_name,)).fetchall()
        if info:
            cols.add(info[0][2])  # column name at the first index position
    return cols


def _index_columns(table: str) -> dict:
    """Return {index name: [columns in order]} for the indexes of `table`.

    A partial index (created with a WHERE clause) is left out: it does not
    serve the queries of a full index on the same columns. The sort order of
    a column is not read: an index on the same columns with one of them DESC
    carries the same sequence here.
    """
    indexes = {}
    rows = model.DB.execute_sql(f"PRAGMA index_list('{table}')").fetchall()
    for row in rows:
        if row[4]:  # partial
            continue
        info = model.DB.execute_sql(
            "SELECT * FROM pragma_index_info(?)", (row[1],)).fetchall()
        indexes[row[1]] = [col[2] for col in info]
    return indexes


def upgrade() -> None:
    """Create the expression read-path indexes (idempotent)."""
    columns = _table_columns('expression')
    with model.DB.atomic():
        existing = _index_columns('expression')
        for name, index_cols in _COMPOSITE_INDEXES:
            missing = [c for c in index_cols if c not in columns]
            if missing:
                print(f"Skipping {name}: missing column(s) {missing}")
                continue
            cols_sql = ', '.join(index_cols)
            same = sorted(other for other, other_cols in existing.items()
                          if other != name and other_cols == index_cols)
            if same:
                print(f"Columns ({cols_sql}) already indexed by {same[0]}, "
                      f"skipping {name}")
                continue
            model.DB.execute_sql(
                f"CREATE INDEX IF NOT EXISTS {name} ON expression({cols_sql})")
            print(f"Ensured index {name} ON expression({cols_sql})")

        leading = _leading_columns('expression')
        for name, column in _HEAL_INDEXES:
            if column not in columns:
                print(f"Skipping {name}: column {column} absent")
                continue
            if column in leading:
                print(f"Column {column} already indexed — skipping {name}")
                continue
            model.DB.execute_sql(
                f"CREATE INDEX IF NOT EXISTS {name} ON expression({column})")
            print(f"Ensured heal index {name} ON expression({column})")

    # Refresh the query-planner statistics so the new indexes are picked up.
    model.DB.execute_sql("ANALYZE")
    print("ANALYZE done")
