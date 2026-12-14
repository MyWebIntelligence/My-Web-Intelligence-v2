"""Migration 017: content columns on media.

`media.content_tags` and `media.nsfw_score` are declared by the model and
written by the media analysis (`core.analyze_media`), but no migration created
them. A database brought to its level by `db migrate` alone, without a
`db setup` made after the model gained them, had neither column.

Plain ALTER TABLE ADD COLUMN, with the idempotent guard of migration 016: no
table rebuild is needed for a nullable column with no constraint. On a
database that already carries both columns the migration changes nothing and
only enters the history.

Both columns are NULL on existing rows: the analysis fills them when it runs.
"""
from mwi import model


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
    print("Starting media content columns migration (017)...")
    _add_column('media', 'content_tags TEXT')
    _add_column('media', 'nsfw_score REAL')
    print("  media.content_tags and media.nsfw_score ready")
