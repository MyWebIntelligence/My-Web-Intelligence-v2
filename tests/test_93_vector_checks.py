"""Only vectors that can be compared are kept, and compared.

A vector kept with another length, of zeros, empty or unreadable gives no pair, and
is counted aloud. An answer of the provider that holds what no engine keeps, or
another length than its model gave before, is refused whole.
"""

import json
from datetime import datetime

import pytest
import requests

from mwi import embedding_pipeline, semantic_pipeline


@pytest.fixture()
def bench(fresh_db, monkeypatch):
    import settings
    monkeypatch.setattr(settings, 'embed_provider', 'fake')
    monkeypatch.setattr(settings, 'embed_model_name', 'model-a')
    monkeypatch.setattr(semantic_pipeline, '_nli_backend', 'test')
    monkeypatch.setattr(semantic_pipeline, '_get_nli_predictor',
                        lambda: lambda pairs: [(1, 0.9) for _ in pairs])
    return fresh_db


def kept_land(env, *stored):
    """A land with one passage a page, each with the given text as its vector."""
    m = env['model']
    land = m.Land.create(name='l', description='')
    domain = m.Domain.create(name='x.org')
    for number, content in enumerate(stored):
        page = m.Expression.create(land=land, domain=domain, url='https://x.org/%d' % number,
                                   fetched_at=datetime.now())
        passage = m.Paragraph.create(expression=page, domain=domain, para_index=0,
                                     text='p%d' % number, text_hash='h%d' % number)
        m.ParagraphEmbedding.create(paragraph=passage, embedding=content, model_name='model-a')
    return land


def compare(land, method):
    if method == 'nli':
        semantic_pipeline.run_semantic_similarity(land, backend='bruteforce', top_k=10)
    else:
        embedding_pipeline.compute_paragraph_similarities(
            land, threshold=-1, method=method, lsh_bits=1)


def pairs(env):
    return sorted((p.source_paragraph_id, p.target_paragraph_id)
                  for p in env['model'].ParagraphSimilarity.select())


METHODS = ['cosine', 'cosine_lsh', 'nli']


def test_a_place_the_index_could_not_fill_is_no_passage(bench, monkeypatch):
    """FAISS gives -1 for the neighbours it lacks."""
    land = kept_land(bench, '[1, 0]', '[0, 1]', '[1, 1]')

    class Lacking:
        def query(self, vector, top_k):
            return [-1], [-3.4e38]

    monkeypatch.setattr(semantic_pipeline, '_get_index', lambda *args: Lacking())
    compare(land, 'nli')
    assert pairs(bench) == []


@pytest.mark.parametrize('method', METHODS)
def test_a_vector_of_another_length_is_left_out_and_counted(bench, capsys, method):
    # The odd one comes first: the length of most decides, not that of the first.
    land = kept_land(bench, '[1, 0, 0]', '[1, 0]', '[1, 0]')
    compare(land, method)
    assert pairs(bench) == [(2, 3)]
    assert '1 vector(s) of another length than 2, left out' in capsys.readouterr().out


@pytest.mark.parametrize('method', METHODS)
def test_vectors_of_zeros_empty_or_unreadable_are_left_out_and_counted(bench, capsys, method):
    # The last but one is not of zeros, but its squares are: no length to divide by.
    nested = '[' * 100_000 + ']' * 100_000
    land = kept_land(bench, '[1, 0]', '[0, 0]', 'no JSON', nested, '[]', '[NaN, 1]',
                     '[1e-200, 0]', '[1, 0]')
    compare(land, method)
    assert pairs(bench) == [(1, 8)]
    said = capsys.readouterr().out
    assert '3 vector(s) unreadable, left out' in said
    assert '3 vector(s) empty or of zeros, left out' in said


def test_an_empty_vector_does_not_slow_the_others(bench, monkeypatch):
    """One length in all keeps the comparison by blocks."""
    land = kept_land(bench, '[1, 0]', '[]', '[0, 1]')
    lengths, real = [], embedding_pipeline._candidates

    def noted(data, thr):
        lengths.append({len(item[3]) for item in data})
        return real(data, thr)

    monkeypatch.setattr(embedding_pipeline, '_candidates', noted)
    compare(land, 'cosine')
    assert lengths == [{2}]


@pytest.mark.parametrize('vector, reason', [
    (3, 'is not a list'),
    ([True, 1.0], 'holds a boolean'),
    ([None, 1.0], 'holds what is not a number (None)'),
    (['1', 1.0], "holds what is not a number ('1')"),
    ([float('nan'), 1.0], 'holds nan'),
    ([float('inf'), 1.0], 'holds inf'),
    ([1e39, 1.0], 'too large for PostgreSQL (1e+39)'),
    ([1.0, -1e300], 'too large for PostgreSQL (-1e+300)'),
    ([10 ** 400, 1.0], 'too large for PostgreSQL (10000'),
    ([1.0] * 16001, 'has 16001 numbers, 16000 at most'),
])
def test_an_answer_no_engine_keeps_is_refused_with_its_reason(monkeypatch, vector, reason):
    monkeypatch.setattr(embedding_pipeline, '_ask', lambda texts: [vector])
    with pytest.raises(requests.RequestException) as told:
        embedding_pipeline._embed_texts(['a'])
    assert reason in str(told.value)
    assert len(str(told.value)) < 200


@pytest.mark.parametrize('vector', [[3.4e38, -3.4e38], [1.0] * 16000, [0, 1], []])
def test_the_widest_vectors_kept_are_accepted(monkeypatch, vector):
    monkeypatch.setattr(embedding_pipeline, '_ask', lambda texts: [vector])
    assert embedding_pipeline._embed_texts(['a']) == [vector]


def test_an_integer_too_long_to_be_read_is_a_refused_answer(monkeypatch):
    """Python refuses to read it, before anything can look at the vector."""
    import settings
    monkeypatch.setattr(settings, 'embed_provider', 'http')
    monkeypatch.setattr(settings, 'embed_api_url', 'http://host/', raising=False)
    monkeypatch.setattr(settings, 'embed_http_headers', {}, raising=False)
    answer = requests.Response()
    answer.status_code = 200
    answer._content = ('{"data": [{"embedding": [%s]}]}' % ('9' * 5000)).encode()
    monkeypatch.setattr(requests, 'post', lambda *args, **kwargs: answer)
    with pytest.raises(requests.RequestException, match='cannot be read'):
        embedding_pipeline._embed_texts(['a'])


def generate(env, monkeypatch, *vectors, kept=()):
    """Generate the vectors of a land of new texts, beside those already kept."""
    land = kept_land(env, *kept)
    m = env['model']
    for number in range(len(vectors)):
        m.Expression.create(land=land, domain=m.Domain.get_or_create(name='y.org')[0],
                            url='https://y.org/%d' % number, fetched_at=datetime.now(),
                            readable='Nouveau passage numero %d, assez long. ' % number * 5)
    monkeypatch.setattr(embedding_pipeline, '_ask', lambda texts: list(vectors))
    return embedding_pipeline.generate_embeddings_for_paragraphs(land)


@pytest.mark.parametrize('kept, vectors', [
    (['[1, 0]'], [[1, 0, 0]]),
    # Neither an empty vector nor one that cannot be read tells the length.
    (['[1, 0]', '[]', 'no JSON', '3'], [[1, 0, 0]]),
    ([], [[1, 0], [1, 0, 0]]),
])
def test_another_length_than_the_model_gave_is_refused(bench, monkeypatch, kept, vectors):
    with pytest.raises(requests.RequestException, match='3 numbers.*model-a.*2'):
        generate(bench, monkeypatch, *vectors, kept=kept)
    assert bench['model'].ParagraphEmbedding.select().count() == len(kept)


def test_an_odd_vector_kept_long_ago_blocks_nothing(bench, monkeypatch):
    """The latest one kept tells what the model gives now."""
    assert generate(bench, monkeypatch, [0, 1], kept=['[9]', '[1, 0]']) == (1, 1)


def test_the_length_of_another_model_says_nothing(bench, monkeypatch):
    import settings
    monkeypatch.setattr(settings, 'embed_model_name', 'model-b')
    assert generate(bench, monkeypatch, [1, 0, 0], kept=[json.dumps([1, 0])]) == (1, 1)


def test_a_copy_of_an_odd_vector_blocks_nothing(bench, monkeypatch):
    """A text met again is not given the odd vector kept for it: it is asked again."""
    import settings
    monkeypatch.setattr(settings, 'embed_batch_size', 1)
    m = bench['model']
    kept_land(bench, '[9]', '[1, 0]')
    land = m.Land.create(name='n', description='')
    domain = m.Domain.create(name='y.org')
    pages = [m.Expression.create(
        land=land, domain=domain, url='https://y.org/%d' % number, fetched_at=datetime.now(),
        readable='Nouveau passage numero %d, assez long. ' % number * 5) for number in range(3)]
    again = embedding_pipeline.split_into_paragraphs(pages[0])[0]
    m.Paragraph.update(text_hash=embedding_pipeline._number(again)).where(
        m.Paragraph.id == 1).execute()
    monkeypatch.setattr(embedding_pipeline, '_ask', lambda texts: [[0, 1] for _ in texts])

    assert embedding_pipeline.generate_embeddings_for_paragraphs(land) == (3, 3)


def test_the_kept_length_is_read_one_vector_at_a_time(bench, monkeypatch):
    """The driver of PostgreSQL loads all that a query gives, at each batch sent."""
    kept_land(bench, '[1]', '[1, 0]', 'no JSON', '3')
    database = bench['model'].DB
    asked, real = [], database.execute_sql

    def noted(sql, *args, **kwargs):
        asked.append(sql)
        return real(sql, *args, **kwargs)

    monkeypatch.setattr(database, 'execute_sql', noted)
    assert embedding_pipeline._kept_length() == 2
    assert asked and all('LIMIT' in sql for sql in asked)
