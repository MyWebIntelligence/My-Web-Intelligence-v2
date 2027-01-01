"""A generation that receives no vector at all is a failure, and says how many wait."""

import logging
from argparse import Namespace
from datetime import datetime

import pytest


def _land_of_two(fresh_db, monkeypatch):
    import settings
    from mwi import embedding_pipeline
    m = fresh_db['model']
    monkeypatch.setattr(settings, 'embed_provider', 'fake')
    land = m.Land.create(name='l', description='')
    domain = m.Domain.create(name='x.org')
    for n in range(2):
        m.Expression.create(land=land, domain=domain, url='https://x.org/%d' % n,
                            readable='Passage %d assez long pour compter. ' % n * 5,
                            fetched_at=datetime.now())
    return embedding_pipeline


def _counts_of_vectors(caplog):
    """The statements that count passages by looking at the vectors kept."""
    statements = [record.msg[0] for record in caplog.records if record.name == 'peewee']
    return [sql for sql in statements if 'COUNT(' in sql and 'paragraph_embedding' in sql]


def test_no_vector_at_all_is_a_failure(fresh_db, monkeypatch, capsys):
    embedding_pipeline = _land_of_two(fresh_db, monkeypatch)
    monkeypatch.setattr(embedding_pipeline, '_ask', lambda texts: [[] for _ in texts])
    generate = fresh_db['controller'].EmbeddingController.generate
    assert generate(Namespace(name='l', limit=None, maxtexts=None)) == 0
    assert '2 passage(s) without one' in capsys.readouterr().out


@pytest.mark.parametrize('answer, counted', [([1.0, 2.0], 1), ([], 2)])
def test_the_vectors_are_looked_up_passage_by_passage(fresh_db, monkeypatch, caplog,
                                                      answer, counted):
    # A list of every vector kept is read again for each passage on PostgreSQL
    # once it no longer fits in memory: the command would never end. One count
    # ends the generation; a second one only serves a failure.
    embedding_pipeline = _land_of_two(fresh_db, monkeypatch)
    monkeypatch.setattr(embedding_pipeline, '_ask', lambda texts: [answer for _ in texts])
    caplog.set_level(logging.DEBUG, logger='peewee')
    fresh_db['controller'].EmbeddingController.generate(
        Namespace(name='l', limit=None, maxtexts=None))
    counts = _counts_of_vectors(caplog)
    assert len(counts) == counted
    assert all('EXISTS' in sql and ' IN ' not in sql for sql in counts)
