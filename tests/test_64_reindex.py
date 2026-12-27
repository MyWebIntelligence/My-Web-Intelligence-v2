"""`db reindex`: the full text index of the pages, rebuilt from `expression`.

The index of 018 follows the pages by its triggers. When it is absent (a copy
that lost it, a hand-made drop) or out of step (a writer that went round the
triggers), the API answers 503 `search_unavailable` and names this verb. The
verb recreates what is missing, rebuilds the index from the pages, checks it
against them and prints the count.
"""
import peewee
import pytest

from tests.second_connection import ON_POSTGRESQL


def _ids(m, match):
    return [row[0] for row in m.DB.execute_sql(
        "SELECT rowid FROM expression_fts WHERE expression_fts MATCH ?"
        " ORDER BY rowid", (match,)).fetchall()]


def _reindex():
    cli = __import__("mwi.cli", fromlist=["cli"])
    return cli.command_run({"object": "db", "verb": "reindex"})


@pytest.fixture()
def corpus(fresh_db):
    m = fresh_db["model"]
    land = m.Land.create(name='gj', description='d')
    domain = m.Domain.create(name='example.org')
    first = m.Expression.create(
        land=land, domain=domain, url='https://example.org/a',
        title='Élection municipale', readable='Les électeurs votent.')
    second = m.Expression.create(
        land=land, domain=domain, url='https://example.org/b',
        title='Marché', description='La colère des campagnes')
    return m, land, domain, first, second


def test_an_index_out_of_step_is_rebuilt_from_the_pages(corpus, capsys):
    m, _land, _domain, first, second = corpus
    m.DB.execute_sql(
        "DELETE FROM expression_fts" if ON_POSTGRESQL else
        "INSERT INTO expression_fts(expression_fts) VALUES ('delete-all')")
    assert _ids(m, '"colere"') == []

    assert _reindex() == 1

    assert _ids(m, '"colere"') == [second.id]
    assert _ids(m, '"electeurs"') == [first.id]
    assert "2 pages" in capsys.readouterr().out


def test_an_absent_index_is_recreated_with_its_triggers(corpus):
    m, land, domain, first, _second = corpus
    for trigger in ('expression_fts_ai', 'expression_fts_ad', 'expression_fts_au'):
        m.DB.execute_sql(f'DROP TRIGGER "{trigger}"'
                         + (' ON expression' if ON_POSTGRESQL else ''))
    m.DB.execute_sql("DROP TABLE expression_fts")

    assert _reindex() == 1

    assert _ids(m, '"election"') == [first.id]
    # The triggers are back: a new page is found without another rebuild.
    third = m.Expression.create(
        land=land, domain=domain, url='https://example.org/c', title='Récolte')
    assert _ids(m, '"recolte"') == [third.id]


def test_reindex_replays_without_effect(corpus):
    m, *_rest, second = corpus
    assert _reindex() == 1
    assert _reindex() == 1
    assert _ids(m, '"colere"') == [second.id]


@pytest.mark.sqlite_only
def test_an_index_that_fails_its_check_is_a_failure(corpus, monkeypatch, capsys):
    """The check after the rebuild is what makes the count worth printing."""
    m = corpus[0]
    real = m.DB.execute_sql

    def broken(sql, *a, **k):
        if "integrity-check" in str(sql):
            raise peewee.DatabaseError("database disk image is malformed")
        return real(sql, *a, **k)

    monkeypatch.setattr(m.DB, "execute_sql", broken)

    assert _reindex() == 0
    assert "malformed" in capsys.readouterr().out


@pytest.mark.skipif(not ON_POSTGRESQL, reason="the check of a PostgreSQL corpus")
def test_a_page_left_out_of_the_index_is_a_failure(corpus, monkeypatch, capsys):
    m = corpus[0]
    real = m.DB.execute_sql

    def one_page_short(sql, *a, **k):
        return real(sql + " LIMIT 1" if "INSERT INTO expression_fts" in sql else sql, *a, **k)

    monkeypatch.setattr(m.DB, "execute_sql", one_page_short)

    assert _reindex() == 0
    assert "check failed: 1 of 2 pages" in capsys.readouterr().out
