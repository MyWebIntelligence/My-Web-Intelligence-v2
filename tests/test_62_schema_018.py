"""Schema 018: one function builds it, a new base and a migrated one agree.

Migration 018 adds the phase C schema: nine columns on `taggedcontent`, one
on `tag`, five on `searchquery`, seven tables (`expressionstate`,
`landstate`, `expressiontext`, `expressionquery`, `journal`,
`removedexpression`, `removedlink`), the list and cover indexes, the full
text table `expression_fts` and its triggers. `db setup` builds the same
schema from the model, then calls the same `ensure_schema_018` as the
migration.

The old base is `tests/fixtures/schema_017.sql`, the DDL that `db setup`
gave before 018, frozen. Both bases are compared by what SQLite reports
(`PRAGMA table_info`, `index_list`, `index_xinfo`, `foreign_key_list`, the
SQL of triggers and virtual tables), never by the text of `CREATE TABLE`,
which `ALTER TABLE` rewrites. `sqlite_stat*` tables, written by `ANALYZE`,
are left out.
"""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from tests.second_connection import ON_POSTGRESQL, write

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_017 = ROOT / "tests" / "fixtures" / "schema_017.sql"
MIGRATION_018 = "018_phase_c_schema"

NEW_TABLES = ('expressionstate', 'landstate', 'expressiontext',
              'expressionquery', 'journal', 'removedexpression',
              'removedlink')


def _load_migration(name):
    path = ROOT / "migrations" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _schema(path):
    """What SQLite reports about every object of the file, by name."""
    con = sqlite3.connect(str(path))
    try:
        objects = con.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master"
            " WHERE name NOT LIKE 'sqlite_stat%' ORDER BY type, name"
        ).fetchall()
        tables = {}
        for kind, name, _tbl, sql in objects:
            if kind != 'table':
                continue
            indexes = {}
            for row in con.execute("PRAGMA index_list('%s')" % name):
                # (seq, name, unique, origin, partial): seq is creation
                # order, which the two paths need not share.
                indexes[row[1]] = (
                    row[2], row[3], row[4],
                    [tuple(c) for c in con.execute(
                        "PRAGMA index_xinfo('%s')" % row[1])])
            tables[name] = {
                'columns': [tuple(r) for r in con.execute(
                    "PRAGMA table_info('%s')" % name)],
                'foreign_keys': sorted(tuple(r) for r in con.execute(
                    "PRAGMA foreign_key_list('%s')" % name)),
                'indexes': indexes,
                # The text of a virtual table is its whole definition.
                'virtual': sql if sql and sql.startswith('CREATE VIRTUAL')
                else None,
            }
        triggers = {name: sql for kind, name, _t, sql in objects
                    if kind == 'trigger'}
        names = sorted((kind, name, tbl) for kind, name, tbl, _s in objects)
        return {'objects': names, 'tables': tables, 'triggers': triggers}
    finally:
        con.close()


def _versions(path):
    con = sqlite3.connect(str(path))
    try:
        return sorted(row[0] for row in con.execute(
            "SELECT version FROM schema_migrations"))
    finally:
        con.close()


def _build_017(path, seed=None):
    """A file at level 017: the frozen DDL, versions 001 to 017, and the
    rows `seed` writes through a plain sqlite3 connection."""
    con = sqlite3.connect(str(path))
    try:
        con.executescript(SCHEMA_017.read_text(encoding="utf-8"))
        con.execute("CREATE TABLE schema_migrations ("
                    " version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        migrations = sorted(p.stem for p in (ROOT / "migrations").glob("0*.py"))
        for version in migrations:
            if version < "018":
                con.execute("INSERT INTO schema_migrations VALUES (?, ?)",
                            (version, "by the test"))
        if seed is not None:
            seed(con)
        con.commit()
    finally:
        con.close()


def _bind(m, path):
    """Point the engine connection, and so every model, at `path`."""
    m.DB.close()
    m.DB.init(str(path), pragmas=m.SQLITE_PRAGMAS)
    m.DB.connect(reuse_if_open=True)


def _migrate(m, path):
    """Run the pending migrations of the manager on `path`."""
    _bind(m, path)
    migrate = _load_migration("migrate")
    migrate.MigrationManager().run_pending_migrations()


def _seed_corpus(con):
    """A land with three pages, a tag, an excerpt and a search query whose
    log proves one result and records one URL that made no page."""
    con.execute("INSERT INTO land (id, name, description, lang, fullhtml,"
                " created_at) VALUES (1, 'gj', 'd', 'fr', 0,"
                " '2026-01-01 10:00:00')")
    con.execute("INSERT INTO domain (id, name, created_at)"
                " VALUES (1, 'example.org', '2026-01-01 10:00:00')")
    pages = [
        (1, 'https://example.org/a', 'Élection municipale', 'chapeau',
         'Les électeurs votent.'),
        (2, 'https://example.org/b', 'Autre', None, 'Rien à voir.'),
        (3, 'https://example.org/c', None, None, None),
    ]
    for pid, url, title, description, readable in pages:
        con.execute(
            "INSERT INTO expression (id, land_id, url, domain_id, title,"
            " description, readable, created_at, relevance, depth)"
            " VALUES (?, 1, ?, 1, ?, ?, ?, '2026-01-01 10:00:00', 1, 0)",
            (pid, url, title, description, readable))
    con.execute("INSERT INTO tag (id, land_id, name, sorting, color)"
                " VALUES (1, 1, 'colère', 0, '#ff0000')")
    con.execute("INSERT INTO taggedcontent (id, tag_id, expression_id, text,"
                " from_char, to_char) VALUES (1, 1, 1, 'électeurs', 4, 13)")
    con.execute(
        "INSERT INTO searchquery (id, land_id, query, strategy, language,"
        " num_requested, num_collected, created_at)"
        " VALUES (1, 1, 'gilets jaunes', 'fallback', 'fr', 20, 2,"
        " '2026-01-02 09:00:00')")
    con.execute(
        "INSERT INTO searchresultlog (search_query_id, url, providers,"
        " expression_id, created_at) VALUES"
        " (1, 'https://example.org/a', 'brave', 1, '2026-01-02 09:00:05'),"
        " (1, 'https://example.org/z', 'brave', NULL, '2026-01-02 09:00:06')")


@pytest.fixture()
def migrated(fresh_db, tmp_path):
    """(fresh path, migrated path, model): the schema `db setup` built in
    `fresh_db`, and a 017 file with a corpus brought up by the manager."""
    m = fresh_db["model"]
    fresh_path = Path(m.DB.database)
    old_path = tmp_path / "old.db"
    _build_017(old_path, _seed_corpus)
    _migrate(m, old_path)
    yield fresh_path, old_path, m
    m.DB.close()


class TestParity:

    @pytest.mark.sqlite_only
    def test_a_migrated_017_base_has_the_schema_of_a_new_one(self, migrated):
        fresh_path, old_path, _m = migrated

        new, old = _schema(fresh_path), _schema(old_path)

        assert old['objects'] == new['objects']
        for table in new['tables']:
            assert old['tables'][table] == new['tables'][table], table
        assert old['triggers'] == new['triggers']
        assert _versions(old_path) == _versions(fresh_path)
        assert MIGRATION_018 in _versions(old_path)

    @pytest.mark.sqlite_only
    def test_the_new_schema_holds_every_object_of_018(self, fresh_db):
        m = fresh_db["model"]
        schema = _schema(m.DB.database)

        tables = schema['tables']
        for table in NEW_TABLES + ('expression_fts',):
            assert table in tables, table
        expression_indexes = tables['expression']['indexes']
        assert 'expression_list' in expression_indexes
        assert 'expression_cover' in expression_indexes
        assert set(schema['triggers']) == {
            'expression_fts_ai', 'expression_fts_ad', 'expression_fts_au',
            'expression_text_revision', 'tag_revision_ai', 'tag_revision_au',
            'tag_revision_ad'}
        columns = {c[1]: c for c in tables['taggedcontent']['columns']}
        # (cid, name, type, notnull, default, pk)
        assert columns['revision'][2:5] == ('INTEGER', 1, '1')
        assert columns['created_by'][2:4] == ('TEXT', 0)

    @pytest.mark.sqlite_only
    def test_the_migration_replays_without_effect(self, migrated, capsys):
        _fresh, old_path, m = migrated
        before = _schema(old_path)
        count = m.DB.execute_sql(
            "SELECT COUNT(*) FROM expressionquery").fetchone()[0]

        _load_migration(MIGRATION_018).upgrade()

        assert _schema(old_path) == before
        assert m.DB.execute_sql(
            "SELECT COUNT(*) FROM expressionquery").fetchone()[0] == count

    @pytest.mark.sqlite_only
    def test_an_interrupted_migration_resumes(self, fresh_db, tmp_path):
        """A run cut after some columns and one table leaves no version
        recorded; the next run completes the schema."""
        m = fresh_db["model"]
        fresh_path = Path(m.DB.database)
        old_path = tmp_path / "cut.db"
        _build_017(old_path)
        _bind(m, old_path)
        m.DB.execute_sql(
            "ALTER TABLE taggedcontent ADD COLUMN created_at DATETIME")
        m.DB.execute_sql("ALTER TABLE tag ADD COLUMN definition TEXT")
        m.ExpressionState.create_table()

        _migrate(m, old_path)

        try:
            new, old = _schema(fresh_path), _schema(old_path)
            assert old['tables'] == new['tables']
            assert old['triggers'] == new['triggers']
        finally:
            m.DB.close()

    def test_db_setup_rebuilds_the_full_text_table(self, fresh_db):
        """`db setup` drops `expression_fts` with the model tables: an
        index of the pages of the dropped base would otherwise survive."""
        m = fresh_db["model"]
        controller, core = fresh_db["controller"], fresh_db["core"]
        land = m.Land.create(name='l', description='d')
        domain = m.Domain.create(name='example.org')
        m.Expression.create(land=land, domain=domain,
                            url='https://example.org/x', title='titre')
        assert m.DB.execute_sql(
            "SELECT COUNT(*) FROM expression_fts").fetchone()[0] == 1

        assert controller.DbController.setup(core.Namespace()) == 1

        assert m.DB.execute_sql(
            "SELECT COUNT(*) FROM expression_fts").fetchone()[0] == 0
        assert {name for (name,) in m.DB.execute_sql(
            "SELECT name FROM sqlite_master WHERE type = 'trigger'")} >= {
            'expression_fts_ai', 'tag_revision_ad'}


def _ids(m, match):
    return [row[0] for row in m.DB.execute_sql(
        "SELECT rowid FROM expression_fts WHERE expression_fts MATCH ?"
        " ORDER BY rowid", (match,)).fetchall()]


@pytest.mark.sqlite_only
class TestMigratedData:

    def test_provenance_holds_the_proven_results_only(self, migrated):
        _f, _o, m = migrated

        rows = m.DB.execute_sql(
            "SELECT expression_id, searchquery_id, depth, found_at"
            " FROM expressionquery").fetchall()

        assert rows == [(1, 1, 0, '2026-01-02 09:00:05')]

    def test_a_log_row_of_a_deleted_page_does_not_stop_the_migration(
            self, fresh_db, tmp_path, capsys):
        # A writer without foreign keys left log rows whose page or query
        # is gone: the migration records the others and says what it skipped.
        m = fresh_db["model"]
        path = tmp_path / "dangling.db"

        def seed(con):
            _seed_corpus(con)
            con.execute(
                "INSERT INTO searchresultlog (search_query_id, url, providers,"
                " expression_id, created_at) VALUES"
                " (1, 'https://example.org/gone', 'brave', 99,"
                " '2026-01-02 09:00:07'),"
                " (7, 'https://example.org/a', 'brave', 1,"
                " '2026-01-02 09:00:08')")

        _build_017(path, seed)
        _migrate(m, path)

        assert _versions(path)[-1].startswith('019')
        rows = m.DB.execute_sql(
            "SELECT expression_id, searchquery_id FROM expressionquery"
        ).fetchall()
        assert rows == [(1, 1)]
        assert "2 log row(s) skipped" in capsys.readouterr().out
        m.DB.close()

    def test_existing_pages_are_in_the_full_text_index(self, migrated):
        _f, _o, m = migrated

        assert _ids(m, '"election"') == [1]
        assert _ids(m, '"chapeau"') == [1]
        assert _ids(m, '"voir"') == [2]
        if not ON_POSTGRESQL:
            assert m.DB.execute_sql(
                "INSERT INTO expression_fts(expression_fts)"
                " VALUES ('integrity-check')").fetchall() == []

    def test_old_rows_are_neither_dated_nor_attributed(self, migrated):
        _f, _o, m = migrated

        row = m.DB.execute_sql(
            "SELECT created_at, created_by, created_by_name, updated_at,"
            " revision, text_revision, anchor FROM taggedcontent"
        ).fetchone()

        assert row == (None, None, None, None, 1, None, None)
        assert m.DB.execute_sql(
            "SELECT definition FROM tag").fetchone() == (None,)
        assert m.DB.execute_sql(
            "SELECT crawl_depth, crawled_at, date_from, date_to,"
            " providers_requested FROM searchquery").fetchone() == (
                None, None, None, None, None)
        for table in ('expressionstate', 'expressiontext', 'landstate',
                      'journal', 'removedexpression', 'removedlink'):
            assert m.DB.execute_sql(
                "SELECT COUNT(*) FROM %s" % table).fetchone()[0] == 0, table

    def test_statistics_are_gathered(self, migrated):
        _f, _o, m = migrated

        assert m.DB.execute_sql(
            "SELECT COUNT(*) FROM sqlite_master"
            " WHERE name = 'sqlite_stat1'").fetchone()[0] == 1


@pytest.fixture()
def corpus(fresh_db):
    m = fresh_db["model"]
    land = m.Land.create(name='gj', description='d')
    domain = m.Domain.create(name='example.org')
    page = m.Expression.create(
        land=land, domain=domain, url='https://example.org/a',
        title='Élection municipale', readable='Les électeurs votent.')
    return m, land, domain, page


def _text_revision(m, page_id):
    row = m.DB.execute_sql(
        "SELECT revision FROM expressiontext WHERE expression_id = ?",
        (page_id,)).fetchone()
    return None if row is None else row[0]


def _tags_revision(m, land_id):
    row = m.DB.execute_sql(
        "SELECT tags_revision FROM landstate WHERE land_id = ?",
        (land_id,)).fetchone()
    return None if row is None else row[0]


class TestTriggers:

    def test_a_new_page_has_no_text_revision(self, corpus):
        m, _land, _domain, page = corpus

        assert _text_revision(m, page.id) is None

    def test_each_change_of_the_text_counts_once(self, corpus):
        m, _land, _domain, page = corpus

        page.readable = 'Texte corrigé.'
        page.save()
        assert _text_revision(m, page.id) == 1
        page.readable = 'Texte corrigé deux fois.'
        page.save()
        assert _text_revision(m, page.id) == 2

    def test_a_save_that_changes_nothing_does_not_count(self, corpus):
        """Peewee `save()` rewrites every column, `readable` included."""
        m, _land, _domain, page = corpus

        page.relevance = 3
        page.save()
        page.save()

        assert _text_revision(m, page.id) is None

    def test_any_writer_moves_the_revision(self, corpus):
        """A writer that is not the engine: a bare connection, no pragma."""
        m, _land, _domain, page = corpus
        write(m.DB.database, "UPDATE expression SET readable = 'autre'"
                             " WHERE id = ?", (page.id,))

        assert _text_revision(m, page.id) == 1

    def test_full_text_follows_insert_update_and_delete(self, corpus):
        m, land, domain, page = corpus
        assert _ids(m, '"election"') == [page.id]

        page.title = 'Manifestation'
        page.save()
        assert _ids(m, '"election"') == []
        assert _ids(m, '"manifestation"') == [page.id]

        page.delete_instance()
        assert _ids(m, '"manifestation"') == []
        if not ON_POSTGRESQL:
            assert m.DB.execute_sql(
                "INSERT INTO expression_fts(expression_fts)"
                " VALUES ('integrity-check')").fetchall() == []

    def test_words_are_whole_and_accents_ignored(self, corpus):
        m, _land, _domain, page = corpus

        assert _ids(m, '"electeurs"') == [page.id]
        assert _ids(m, '"electeur"') == []
        assert _ids(m, '"electeur"*') == [page.id]

    def test_each_change_of_the_tag_grid_counts(self, corpus):
        m, land, _domain, _page = corpus
        assert _tags_revision(m, land.id) is None

        tag = m.Tag.create(land=land, name='colère', sorting=0,
                           color='#ff0000')
        assert _tags_revision(m, land.id) == 1
        tag.name = 'joie'
        tag.save()
        assert _tags_revision(m, land.id) == 2
        tag.delete_instance()
        assert _tags_revision(m, land.id) == 3

    def test_a_land_with_tags_can_be_deleted(self, corpus):
        """The cascade on `tag` fires `tag_revision_ad` once the land is
        gone: the trigger must not write a row for it."""
        m, land, _domain, _page = corpus
        m.Tag.create(land=land, name='colère', sorting=0, color='#ff0000')

        land.delete_instance(recursive=False)

        assert m.DB.execute_sql(
            "SELECT COUNT(*) FROM landstate").fetchone()[0] == 0
        assert m.DB.execute_sql(
            "SELECT COUNT(*) FROM tag").fetchone()[0] == 0


class TestCascades:

    def test_a_deleted_page_takes_its_018_rows(self, corpus):
        m, land, _domain, page = corpus
        query = m.SearchQuery.create(land=land, query='q', strategy='fallback')
        m.ExpressionState.create(expression=page, to_review=1)
        m.ExpressionQuery.create(expression=page, searchquery=query, depth=0,
                                 found_at='2026-12-16 10:00:00')
        page.readable = 'changé'
        page.save()

        page.delete_instance()

        for table in ('expressionstate', 'expressiontext', 'expressionquery'):
            assert m.DB.execute_sql(
                "SELECT COUNT(*) FROM %s" % table).fetchone()[0] == 0, table

    def test_a_deleted_land_takes_its_018_rows(self, corpus):
        m, land, _domain, page = corpus
        m.Tag.create(land=land, name='t', sorting=0, color='#000000')
        m.RemovedExpression.create(
            land=land, url='https://example.org/gone', original_id=9,
            removed_at='2026-12-16 10:00:00', expires_at='2027-01-15 10:00:00',
            schema_level=MIGRATION_018)
        m.RemovedLink.create(land=land, kind='expressionlink',
                             source_url='https://example.org/gone',
                             target_url=page.url, payload=b'{}')
        # The tag above made the landstate row, by trigger.
        assert _tags_revision(m, land.id) == 1

        land.delete_instance(recursive=False)

        for table in ('landstate', 'removedexpression', 'removedlink'):
            assert m.DB.execute_sql(
                "SELECT COUNT(*) FROM %s" % table).fetchone()[0] == 0, table

    def test_missing_cascades_reads_the_018_tables(self, fresh_db):
        m = fresh_db["model"]
        assert m.missing_cascades() == []

        m.DB.execute_sql("DROP TABLE expressionstate")
        m.DB.execute_sql("CREATE TABLE expressionstate ("
                         " expression_id INTEGER PRIMARY KEY"
                         " REFERENCES expression (id))")

        assert m.missing_cascades() == ['expressionstate.expression_id']

    @pytest.mark.sqlite_only
    def test_a_writer_without_foreign_keys_leaves_orphans_reported(
            self, corpus):
        """mwiR and older tools open the file without `foreign_keys`: the
        delete keeps the 018 rows, the triggers still fire, and
        `orphan_rows` names what is left."""
        m, _land, _domain, page = corpus
        m.ExpressionState.create(expression=page, to_review=1)
        con = sqlite3.connect(m.DB.database)
        try:
            con.execute("DELETE FROM expression WHERE id = ?", (page.id,))
            con.commit()
        finally:
            con.close()

        assert _ids(m, '"election"') == []
        assert m.orphan_rows() == {'expressionstate': 1}


class TestExclusion:

    def test_a_removed_address_is_not_added_again(self, corpus):
        m, land, _domain, _page = corpus
        core = pytest.importorskip("mwi.core")
        m.RemovedExpression.create(
            land=land, url='https://example.org/gone', original_id=9,
            removed_at='2026-12-16 10:00:00', expires_at='2027-01-15 10:00:00',
            schema_level=MIGRATION_018)

        # The anchor goes in normalization: the check sees the stored form.
        assert core.add_expression(land, 'https://example.org/gone#x') is False
        assert m.Expression.select().where(
            m.Expression.url == 'https://example.org/gone').count() == 0

    def test_the_exclusion_holds_for_its_land_only(self, corpus):
        m, land, _domain, _page = corpus
        core = pytest.importorskip("mwi.core")
        other = m.Land.create(name='autre', description='d')
        m.RemovedExpression.create(
            land=land, url='https://example.org/gone', original_id=9,
            removed_at='2026-12-16 10:00:00', expires_at='2027-01-15 10:00:00',
            schema_level=MIGRATION_018)

        added = core.add_expression(other, 'https://example.org/gone')

        assert added is not False
        assert added.land_id == other.id


@pytest.mark.sqlite_only
class TestBackup:

    def test_a_backup_copy_keeps_the_schema_and_the_index(self, migrated,
                                                          tmp_path):
        _f, old_path, m = migrated
        copy_path = tmp_path / "copy.db"
        source = sqlite3.connect(str(old_path))
        target = sqlite3.connect(str(copy_path))
        try:
            source.backup(target)
        finally:
            source.close()
            target.close()

        assert _schema(copy_path) == _schema(old_path)
        _bind(m, copy_path)
        assert _ids(m, '"election"') == [1]
        assert m.DB.execute_sql(
            "INSERT INTO expression_fts(expression_fts)"
            " VALUES ('integrity-check')").fetchall() == []
