"""The phrases of a search on PostgreSQL, against FTS5 (migration 019).

A document of PostgreSQL keeps 255 places of a word and counts none past
16 383: the phrases of a long page are not all in its places. The pages found
must be those of SQLite.

Needs a server the tests may write on, named by MWI_TEST_PG_DSN.
"""
import sqlite3
from pathlib import Path

import pytest

from mwi import core, fulltext, pgcompat
from tests.test_88_pgcompat import corpus, land, page  # noqa: F401 (fixtures)

OLD_INDEX = Path(__file__).parent / 'fixtures' / 'text_index_018.sql'

OFTEN = 'de ' * 300
#: 'plan' lands on the place 16 382, 'autre' and 'relance' on 16 383: the
#: places say that 'relance' follows 'plan', the text does not.
PAST_THE_COUNT = 'mot ' * 16378 + 'plan autre relance'

PAGES = [
    ('a', None, OFTEN + 'le plan de relance est voté'),
    ('b', None, PAST_THE_COUNT),
    ('c', None, 'mot ' * 17000 + 'enfin le plan de relance'),
    # A phrase never runs from a field into the next one.
    (OFTEN + 'plan de', 'relance', OFTEN + 'rien'),
    ('e', None, 'rond ' * 300 + 'le rond-point et l’Économie'),
    ('f', None, 'l ' * 300 + 'à l’économie des Gilets jaunes, plan de relance'),
    ('g', 'le plan de relance', 'court'),
    ('h', None, 'court, le plan de la relance'),
    ('i', None, OFTEN + 'le plan la relance'),
    # The phrase stands in the description alone.
    ('j', OFTEN + 'plan de relance, rien', None),
]
SEARCHES = [
    '"plan de relance"', '"plan la relance"', '"plan relance"', '"de plan"', '"le plan"',
    '"plan de relan"*', '"plan-relance"', '"rond-point"', '"rond-poi"*', '"rond rond"',
    '"l\'économie"', '"à l économie"', '"de de"', '"de relance"', '"mot mot"', '"mot plan"',
    '"autre relance"', '"plan de relance" "gilets"', '"relance" "de plan"', '"enfin le plan"',
    '"plan"', '"de"', '"rel"*', '"gilets jaunes" "plan de relance"', '"!!" "plan de"',
    # A star after a word the places lost; two phrases a page must both hold.
    '"plan d"*', '"de plan" "de relance"',
]
STATEMENT = 'SELECT rowid FROM expression_fts WHERE expression_fts MATCH ? ORDER BY rowid'


def of_sqlite():
    """The pages of each search, by FTS5."""
    reference = sqlite3.connect(':memory:')
    reference.execute('CREATE VIRTUAL TABLE expression_fts USING fts5(title, description,'
                      " readable, tokenize='unicode61 remove_diacritics 2')")
    for number, texts in enumerate(PAGES, 1):
        reference.execute('INSERT INTO expression_fts(rowid, title, description, readable)'
                          ' VALUES (?, ?, ?, ?)', (number, *texts))
    return {asked: [row[0] for row in reference.execute(STATEMENT, (asked,))]
            for asked in SEARCHES}


def found(connection, asked):
    return [row[0] for row in connection.execute(STATEMENT, (asked,))]


def test_the_phrases_of_long_pages_are_those_of_sqlite(land):  # noqa: F811
    for number, texts in enumerate(PAGES, 1):
        page(land, number, *texts)
    expected = of_sqlite()
    assert expected['"plan de relance"'] == [1, 3, 6, 7, 10]  # The corpus says something.
    assert {asked: found(land, asked) for asked in SEARCHES} == expected


def test_the_text_is_read_only_where_the_places_do_not_tell(land):  # noqa: F811
    page(land, 1, 'court', None, 'le plan de relance')
    page(land, 2, 'long', None, 'le plan de relance ' + OFTEN)
    # The text of no page may be read from here on.
    land.execute('CREATE OR REPLACE FUNCTION mwi_in_text(page BIGINT, asked TEXT) RETURNS BOOLEAN'
                 " LANGUAGE plpgsql STABLE AS $$ BEGIN RAISE EXCEPTION 'text of %', page; END $$")
    # Words alone, a phrase the places of a long page hold, words it has in no place.
    for asked, pages in (('"plan" "de"', [1, 2]), ('"de"*', [1, 2]),
                         ('"plan de relance"', [1, 2]), ('"plan de" "absent"', [])):
        assert found(land, asked) == pages, asked
    # A phrase the places of the long page do not hold: its text alone can tell.
    with pytest.raises(sqlite3.Error, match='text of 2'):
        found(land, '"relance plan de"')


def kept(connection):
    """The pages whose folded text the index keeps."""
    return [row[0] for row in connection.execute(
        'SELECT rowid FROM expression_fts WHERE folded IS NOT NULL ORDER BY rowid')]


def test_the_folded_text_of_long_pages_alone_is_kept(land):  # noqa: F811
    page(land, 1, 'court', None, 'le plan de relance')
    page(land, 2, 'Élan', 'rond', OFTEN + 'point')
    assert kept(land) == [2]
    folded = land.execute('SELECT folded FROM expression_fts WHERE rowid = 2').fetchone()[0]
    assert folded == ' elan | rond | ' + OFTEN + 'point '
    # Without it the page itself is read: slower, never another answer.
    land.execute('UPDATE expression_fts SET folded = NULL')
    assert found(land, '"de point"') == [2]
    # It follows the text, and leaves with its length.
    land.execute('UPDATE expression SET readable = ? WHERE id = 2', (OFTEN + 'virage',))
    assert kept(land) == [2]
    assert (found(land, '"de point"'), found(land, '"de virage"')) == ([], [2])
    land.execute("UPDATE expression SET readable = 'court' WHERE id = 2")
    assert kept(land) == []


@pytest.fixture()
def old_corpus(test_env, pg_corpus):
    """A corpus of PostgreSQL as it was made before migration 019."""
    model, controller = test_env['model'], test_env['controller']
    model.use_database(pg_corpus)
    with model.DB.atomic('IMMEDIATE'):
        controller.DbController.build_schema(controller._migration_module())
    connection = model.DB.connection()
    connection.executescript(
        'BEGIN; DROP TABLE expression_fts;'
        ' DROP FUNCTION IF EXISTS mwi_fts_search, mwi_in_text, mwi_phrases, mwi_lost CASCADE;'
        + OLD_INDEX.read_text('utf-8') +
        " DELETE FROM schema_migrations WHERE version >= '019'; COMMIT;")
    yield test_env
    model.use_database(str(test_env['data_dir'] / 'mwi.db'))


def test_a_corpus_made_before_receives_the_phrases_by_its_migration(old_corpus):
    model, controller = old_corpus['model'], old_corpus['controller']
    land_row = model.Land.create(name='l', description='')
    domain = model.Domain.create(name='a.fr')
    for number, (title, description, readable) in enumerate(PAGES, 1):
        model.Expression.create(
            id=number, land=land_row, domain=domain, url='https://a.fr/%d' % number,
            title=title, description=description, readable=readable)
    # A word only the index holds: a page read again would lose it.
    model.DB.execute_sql(
        "UPDATE expression_fts SET document = document || 'temoin'::tsvector WHERE rowid = 1")
    assert not controller.DbController.schema_is_current()

    assert controller.DbController.migrate(core.Namespace()) == 1

    assert controller.DbController.schema_is_current()
    connection = pgcompat.open_descriptor(model.DB.database)
    try:
        assert {asked: found(connection, asked) for asked in SEARCHES} == of_sqlite()
        assert found(connection, '"temoin"') == [1]
        long_pages = [1, 2, 3, 4, 5, 6, 9, 10]
        assert kept(connection) == long_pages
        # The pages written afterwards follow, and a rebuild keeps the rule.
        connection.execute('UPDATE expression SET readable = ? WHERE id = 8',
                           (OFTEN + 'le plan de relance',))
        assert 8 in found(connection, '"plan de relance"')
        connection.commit()
        assert fulltext.reindex(core.Namespace()) == 1
        assert kept(connection) == sorted([*long_pages, 8])
    finally:
        connection.close()
