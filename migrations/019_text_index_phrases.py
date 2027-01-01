"""Migration 019: on PostgreSQL, the phrases of a long page are found again.

A document of the text index keeps 255 places of a word and counts none past
16 383, so a phrase could go unfound in a long page. The index gains, per page,
the words that reached one of these bounds, computed from the documents it holds
(no page is read again), and the search that reads the text of those pages.

A SQLite corpus has nothing to change.
"""
from mwi import model


def upgrade():
    if not model.on_postgresql():
        return
    from mwi.postgresql import restore_text_index
    print("Starting the migration of the text index (019)...")
    restore_text_index(model.DB.connection())
    print("  phrases of the long pages are searched")
