"""The vectors of the passages: compared by blocks, and searched by the server.

`embedding similarity` finds its candidates with matrix products and gives the pairs
and the scores of the comparison one by one. On PostgreSQL, `paragraph_vector` follows
`paragraph_embedding` for pgvector, and never stops the engine when it cannot.
"""
import contextlib
import hashlib
import json
import math
import random
import sqlite3
import threading
import time
import uuid

import psycopg
import pytest

from mwi import (
    controller, core, embedding_pipeline, fulltext, pgcompat, postgresql, transfer, vectors)


# ── the pairs, on both engines ───────────────────────────────────────────────


class Kept(list):
    """The pairs a comparison offers, in their order."""

    def add(self, source, target, score=None):
        self.append((source, target, score))


def one_by_one(data, thr, top_k):
    """The comparison as it was written first: the reference."""
    kept = Kept()
    for i, (pid, page, digest, vec) in enumerate(data):
        near, same = [], []
        for other, its_page, its_digest, its_vec in data[i + 1:]:
            if page == its_page:
                continue
            if digest == its_digest:
                same.append(other)
                continue
            score = embedding_pipeline._cosine(vec, its_vec)
            if score >= thr:
                near.append((score, other))
        if top_k and len(near) > top_k:
            near.sort(key=lambda found: found[0], reverse=True)
            near = near[:top_k]
        for other in same:
            kept.add(pid, other)
        for score, other in near:
            kept.add(pid, other, score)
    return kept


def passages(count, dimension=12, seed=1):
    draw = random.Random(seed)
    centres = [[draw.gauss(0, 1) for _ in range(dimension)] for _ in range(5)]
    data = []
    for number in range(count):
        vec = [value + draw.gauss(0, 0.4) for value in draw.choice(centres)]
        data.append((number + 1, draw.randrange(count // 3 + 1), 'h%d' % number, vec))
    return data


@pytest.mark.parametrize('top_k', [None, 1, 3])
@pytest.mark.parametrize('thr', [-1.0, 0.0, 0.8, 0.95, 1.0])
def test_blocks_give_the_pairs_of_the_comparison_one_by_one(thr, top_k, monkeypatch):
    monkeypatch.setattr(embedding_pipeline, '_CELLS', 700)  # Several blocks.
    data = passages(90)
    # The same text on two pages, a vector of zeros, one nearly equal to another.
    data[40] = (41, 1000, 'h3', data[3][3])
    data[60] = (61, 1003, 'h3', data[3][3])
    data[41] = (42, 1001, 'h41', [0.0] * 12)
    data[42] = (43, 1002, 'h42', [value * 3 + 1e-9 for value in data[5][3]])
    kept = Kept()
    embedding_pipeline._compare(data, thr, top_k, kept)
    assert kept == one_by_one(data, thr, top_k)
    assert (4, 41, None) in kept


def test_vectors_of_unequal_lengths_are_compared_as_before():
    data = passages(12)
    data[4] = (5, 77, 'short', data[4][3][:7])
    kept = Kept()
    embedding_pipeline._compare(data, 0.2, None, kept)
    assert kept == one_by_one(data, 0.2, None)


def test_a_threshold_met_exactly_is_met():
    data = [(1, 1, 'a', [1.0, 0.0]), (2, 2, 'b', [0.6, 0.8])]
    kept = Kept()
    embedding_pipeline._compare(data, 0.6, None, kept)
    assert kept == [(1, 2, 0.6)]
    # Single precision puts some of these scores under the threshold they are.
    data = passages(40, dimension=64)
    for one, other in zip(data, data[7:]):
        thr = embedding_pipeline._cosine(one[3], other[3])
        kept = Kept()
        embedding_pipeline._compare(data, thr, None, kept)
        assert kept == one_by_one(data, thr, None)


# ── a land ───────────────────────────────────────────────────────────────────


@pytest.fixture()
def land(fresh_db, monkeypatch):
    """Two pages of three passages each, and the local provider."""
    import settings
    monkeypatch.setattr(settings, 'embed_provider', 'fake')
    monkeypatch.setattr(settings, 'embed_model_name', 'model-a')
    model = fresh_db['model']
    fresh_db['land'] = model.Land.create(name='l', description='')
    fresh_db['site'] = model.Domain.create(name='x.org')
    for number in range(2):
        add_page(fresh_db, number)
    return fresh_db


def add_page(env, number, text=None):
    return env['model'].Expression.create(
        land=env['land'], domain=env['site'], url='https://x.org/%d' % number,
        readable=text or '\n\n'.join(
            ('Passage %d de la page %d, assez long pour compter. ' % (rank, number)) * 6
            for rank in range(3)))


def generate(**options):
    return controller.EmbeddingController.generate(core.Namespace(name='l', **options))


def kept_vectors(model):
    return {row[0]: (row[1], json.loads(row[2])) for row in model.DB.execute_sql(
        'SELECT paragraph_id, dimension, vec::text FROM paragraph_vector').fetchall()}


def of_length_one(vec):
    length = math.hypot(*vec)
    return [value / length for value in vec]


def reference(model):
    return {row.paragraph_id: json.loads(row.embedding)
            for row in model.ParagraphEmbedding.select()}


def test_a_zero_byte_gives_the_number_of_the_text_as_a_server_keeps_it(land):
    text = 'Un passage avec un zéro \x00 dedans, assez long pour compter. ' * 6
    add_page(land, 9, text)
    assert generate() == 1
    before = land['model'].Paragraph.select().count()
    # What a copy to a server does to the page and to its passage.
    for table, column in (('expression', 'readable'), ('paragraph', 'text')):
        for number, value in land['model'].DB.execute_sql(
                'SELECT id, %s FROM %s' % (column, table)).fetchall():
            land['model'].DB.execute_sql(
                'UPDATE %s SET %s = ? WHERE id = ?' % (table, column),
                (value.replace('\x00', '\ufffd'), number))
    assert generate() == 1
    assert land['model'].Paragraph.select().count() == before


def test_a_passage_numbered_with_its_zero_byte_is_known_again(land):
    text = 'Un passage avec un zéro \x00 dedans, assez long pour compter. ' * 6
    page = add_page(land, 9, text)
    generate()
    model = land['model']
    passage = model.Paragraph.get(model.Paragraph.expression == page)
    number = passage.text_hash
    # As before, also in a corpus copied since to a server, which keeps no zero byte.
    zero = passage.text.replace('\ufffd', '\x00')
    assert '\x00' in zero
    passage.text_hash = hashlib.sha256(zero.encode()).hexdigest()
    passage.save()
    assert passage.text_hash != number
    before = model.Paragraph.select().count(), model.ParagraphEmbedding.select().count()
    assert generate() == 1
    assert before == (
        model.Paragraph.select().count(), model.ParagraphEmbedding.select().count())
    assert model.Paragraph.get_by_id(passage.id).text_hash == number


@pytest.mark.parametrize('value', ['["a"]', '[%s]' % ('9' * 400)])
def test_an_unreadable_vector_is_counted_aloud(land, capsys, value):
    generate()
    model = land['model']
    first = model.ParagraphEmbedding.select().order_by(model.ParagraphEmbedding.id).first()
    first.embedding = value
    first.save()
    capsys.readouterr()
    assert controller.EmbeddingController.similarity(core.Namespace(name='l', threshold=-1)) == 1
    assert '1 vector(s) unreadable, left out' in capsys.readouterr().out


# ── the table of the server ──────────────────────────────────────────────────


@pytest.fixture()
def server_land(pg_corpus, land):
    """The same land in a corpus of PostgreSQL, whatever engine the suite runs on."""
    model = land['model']
    if not model.on_postgresql():
        assert transfer.copy(core.Namespace(to=pg_corpus)) == 1
        former = model.DB.database
        model.use_database(pg_corpus)
        land['land'] = model.Land.get()
        land['site'] = model.Domain.get()
        yield land
        model.use_database(former)
    else:
        yield land


def test_the_table_follows_the_vectors(server_land):
    model = server_land['model']
    assert generate() == 1
    vectors_kept = kept_vectors(model)
    assert len(vectors_kept) == 6
    for number, vec in reference(model).items():
        dimension, kept = vectors_kept[number]
        assert dimension == len(vec) == 64
        assert kept == pytest.approx(of_length_one(vec), abs=1e-6)
    # A change, a removal, a page deleted.
    one, two, *_ = sorted(vectors_kept)
    model.ParagraphEmbedding.update(embedding='[1, 2, 3]').where(
        model.ParagraphEmbedding.paragraph == one).execute()
    model.ParagraphEmbedding.delete().where(
        model.ParagraphEmbedding.paragraph == two).execute()
    after = kept_vectors(model)
    assert after[one] == (3, pytest.approx(of_length_one([1, 2, 3]), abs=1e-6))
    assert two not in after
    model.Expression.delete().execute()
    assert kept_vectors(model) == {}


@pytest.mark.parametrize('value', [
    '', 'null', '[]', '["a"]', '[NaN]', '[1e999]', '{"a": 1}',
    pytest.param(json.dumps([1] * 16001), id='longer than pgvector takes')])
def test_what_is_no_vector_stops_nothing(server_land, value):
    model = server_land['model']
    generate()
    first = min(kept_vectors(model))
    model.ParagraphEmbedding.update(embedding=value).where(
        model.ParagraphEmbedding.paragraph == first).execute()
    assert reference_text(model, first) == value
    assert first not in kept_vectors(model)


def reference_text(model, number):
    return model.ParagraphEmbedding.get(
        model.ParagraphEmbedding.paragraph == number).embedding


def test_reindex_makes_the_table_again(server_land, capsys):
    model = server_land['model']
    generate()
    whole = kept_vectors(model)
    model.DB.execute_sql('DROP TABLE paragraph_vector')
    capsys.readouterr()
    assert fulltext.reindex(core.Namespace()) == 1
    assert kept_vectors(model) == whole
    assert 'Vectors of the passages: 6 ready for the search' in capsys.readouterr().out
    # A row changed behind the back of the trigger.
    model.DB.execute_sql("UPDATE paragraph_vector SET dimension = 7")
    assert fulltext.reindex(core.Namespace()) == 1
    assert kept_vectors(model) == whole


def test_a_copy_arrives_with_its_vectors_and_leaves_without_the_table(
        server_land, tmp_path, capsys, monkeypatch):
    model = server_land['model']
    generate()
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    expected = reference(model)
    back = tmp_path / 'back.db'
    assert transfer.copy(core.Namespace(to=str(back))) == 1
    assert 'paragraph_vector' not in capsys.readouterr().out
    connection = sqlite3.connect(back)
    tables = {row[0] for row in connection.execute('SELECT name FROM sqlite_master')}
    connection.close()
    assert 'paragraph_embedding' in tables and 'paragraph_vector' not in tables
    # Setup empties the corpus, table of the vectors included; the copy fills it again.
    former = model.DB.database
    with model.DB.atomic('IMMEDIATE'):
        controller.DbController.build_schema(controller._migration_module())
    assert not model.DB.execute_sql(
        "SELECT 1 FROM sqlite_master WHERE name = 'paragraph_vector'").fetchall()
    schema = model.DB.connection().schema
    model.DB.connection().executescript(
        'DROP SCHEMA "%s" CASCADE; CREATE SCHEMA "%s"' % (schema, schema))
    model.use_database(str(back))
    assert transfer.copy(core.Namespace(to=former)) == 1
    model.use_database(former)
    assert set(kept_vectors(model)) == set(expected)
    assert valid(model) == [True]
    model.DB.execute_sql('DROP TABLE paragraph_vector')
    assert fulltext.reindex(core.Namespace()) == 1
    assert valid(model) == [True]


def test_a_server_without_the_extension_loses_nothing(server_land, monkeypatch, capsys):
    model = server_land['model']
    monkeypatch.setattr(vectors, 'EXTENSION', 'no_such_extension')
    assert generate() == 1
    said = capsys.readouterr().out
    assert said.count('pgvector is not available on this server') == 1
    assert len(reference(model)) == 6
    assert not model.DB.execute_sql(
        "SELECT 1 FROM sqlite_master WHERE name = 'paragraph_vector'").fetchall()
    assert fulltext.reindex(core.Namespace()) == 1


def test_the_index_comes_with_the_number(server_land, monkeypatch, capsys):
    model = server_land['model']
    monkeypatch.setattr(vectors, 'INDEX_FROM', 7)
    generate()

    def indexes():
        # Not by `pg_indexes`, which reads the indexes of the corpora being dropped beside.
        found = [row[0] for row in model.DB.execute_sql(
            "SELECT pg_get_indexdef(indexrelid) FROM pg_index"
            " WHERE indrelid = to_regclass('paragraph_vector')").fetchall()]
        return [one for one in found if 'hnsw' in one]
    assert indexes() == []
    add_page(server_land, 5)
    generate()
    assert len(indexes()) == 1
    assert 'halfvec(64)' in indexes()[0] and 'dimension = 64' in indexes()[0]
    # The search of the interface goes through it, and finds what an exact one finds.
    number, vec = sorted(reference(model).items())[0]
    schema = vectors.extension_schema(model.DB.connection())
    asked = ("SELECT paragraph_id FROM paragraph_vector WHERE dimension = 64 ORDER BY"
             " vec::%s.halfvec(64) OPERATOR(%s.<=>) ?::%s.halfvec(64) LIMIT 5" % (
                 (schema,) * 3))
    with model.DB.atomic():
        model.DB.execute_sql('SET LOCAL enable_seqscan = off')
        model.DB.execute_sql('SET LOCAL enable_sort = off')
        plan = '\n'.join(row[0] for row in model.DB.execute_sql(
            'EXPLAIN ' + asked, (json.dumps(vec),)).fetchall())
        found = [row[0] for row in model.DB.execute_sql(asked, (json.dumps(vec),)).fetchall()]
    assert 'paragraph_vector_64' in plan
    assert found[0] == number

    def distance(other):
        return 1 - embedding_pipeline._cosine(vec, other)
    exact = sorted(reference(model).items(), key=lambda item: distance(item[1]))[:5]
    assert [distance(reference(model)[one]) for one in found] == pytest.approx(
        [distance(one[1]) for one in exact], abs=1e-3)
    # Made once: the next run says nothing of it.
    capsys.readouterr()
    add_page(server_land, 6)
    generate()
    assert 'index' not in capsys.readouterr().out.lower()


def test_a_value_past_the_half_precision_fits_the_index(server_land, monkeypatch):
    model = server_land['model']
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    generate()
    one = min(reference(model))
    far = [70000.0] + [1.0] * 63
    model.ParagraphEmbedding.update(embedding=json.dumps(far)).where(
        model.ParagraphEmbedding.paragraph == one).execute()
    assert kept_vectors(model)[one][1] == pytest.approx(of_length_one(far), abs=1e-6)


def test_an_extension_removed_then_put_back_finds_its_table_again(server_land):
    model = server_land['model']
    generate()
    whole = kept_vectors(model)
    # What DROP EXTENSION ... CASCADE leaves, without taking those of the corpora beside.
    model.DB.execute_sql('ALTER TABLE paragraph_vector DROP COLUMN vec CASCADE')
    add_page(server_land, 5)
    model.DB.execute_sql('DROP TRIGGER paragraph_vector_follows ON paragraph_embedding')
    assert generate() == 1
    assert len(kept_vectors(model)) == len(whole) + 3


@pytest.mark.parametrize('verb', ['generate', 'reindex'])
def test_an_extension_gone_for_good_no_longer_stops_the_vectors(
        server_land, monkeypatch, verb):
    model = server_land['model']
    generate()
    one = min(reference(model))
    # DROP EXTENSION ... CASCADE takes the column and one function, not the trigger.
    model.DB.execute_sql('DROP FUNCTION mwi_vector(text)')
    model.DB.execute_sql('ALTER TABLE paragraph_vector DROP COLUMN vec CASCADE')
    monkeypatch.setattr(vectors, 'EXTENSION', 'no_such_extension')
    add_page(server_land, 5)
    if verb == 'reindex':
        assert fulltext.reindex(core.Namespace()) == 1
        model.ParagraphEmbedding.update(embedding='[1, 2]').where(
            model.ParagraphEmbedding.paragraph == one).execute()
    assert generate() == 1
    assert len(reference(model)) == 9
    # Back again: nothing old is kept, the changes made meanwhile included.
    monkeypatch.setattr(vectors, 'EXTENSION', 'vector')
    assert fulltext.reindex(core.Namespace()) == 1
    assert {number: size for number, (size, _) in kept_vectors(model).items()} == {
        number: len(vec) for number, vec in reference(model).items()}


def test_a_reindex_that_waits_too_long_says_the_corpus_is_locked(server_land):
    model = server_land['model']
    generate()
    reader = pgcompat.open_descriptor(model.DB.database)
    try:
        reader.execute('BEGIN')
        reader.execute('SELECT COUNT(*) FROM paragraph_vector').fetchone()
        with pytest.raises(sqlite3.OperationalError, match='database is locked'):
            fulltext.reindex(core.Namespace())
    finally:
        reader.close()


def test_the_extension_is_not_held_while_a_corpus_is_filled(
        server_land, tmp_path, monkeypatch):
    """Another corpus of the same database would wait for the end of the copy."""
    model = server_land['model']
    generate()
    order = []
    install, prepare = vectors.install, vectors.prepare

    def installed(connection):
        order.append(('install', connection.in_transaction))
        install(connection)

    def prepared(connection, **options):
        order.append(('prepare', connection.in_transaction))
        return prepare(connection, **options)
    monkeypatch.setattr(vectors, 'install', installed)
    monkeypatch.setattr(vectors, 'prepare', prepared)
    generate()
    fulltext.reindex(core.Namespace())
    former, back = model.DB.database, str(tmp_path / 'back.db')
    assert transfer.copy(core.Namespace(to=back)) == 1
    schema = model.DB.connection().schema
    model.DB.connection().executescript(
        'DROP SCHEMA "%s" CASCADE; CREATE SCHEMA "%s"' % (schema, schema))
    model.use_database(back)
    try:
        assert transfer.copy(core.Namespace(to=former)) == 1
    finally:
        model.use_database(former)
    assert order == [('install', False), ('prepare', True)] * 3


def test_one_command_at_a_time_makes_the_index(server_land, monkeypatch, capsys):
    model = server_land['model']
    generate()
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    other = pgcompat.open_descriptor(model.DB.database)
    try:
        make = vectors._make

        def meanwhile(*asked):
            capsys.readouterr()
            vectors.index(model.DB.connection())  # Another command, at the same moment.
            assert 'another command is making it' in capsys.readouterr().out
            make(*asked)
        monkeypatch.setattr(vectors, '_make', meanwhile)
        vectors.index(other)
        assert valid(model) == [True]
        monkeypatch.setattr(vectors, 'INDEX_FROM', 10**6)
        vectors.index(model.DB.connection())  # The turn was given back.
        assert 'another command' not in capsys.readouterr().out
    finally:
        other.close()


def test_compacting_makes_the_index_again_with_its_memory(server_land, monkeypatch):
    model = server_land['model']
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    generate()
    whole = kept_vectors(model)
    raw = model.DB.connection().raw
    before = raw.execute('SHOW maintenance_work_mem').fetchone()
    seen, room = [], vectors._room

    @contextlib.contextmanager
    def watched(connection):
        with room(connection):
            seen.append(connection.execute('SHOW maintenance_work_mem').fetchone()[0])
            yield
    monkeypatch.setattr(vectors, '_room', watched)
    postgresql.compact(model.DB.connection())
    assert seen == ['1GB']
    assert raw.execute('SHOW maintenance_work_mem').fetchone() == before
    assert valid(model) == [True]
    assert kept_vectors(model) == whole


def test_an_index_that_lacks_shared_memory_is_made_by_one_process(server_land, monkeypatch):
    model = server_land['model']
    generate()
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    connection = model.DB.connection()
    true, asked = connection.raw, []

    class Small:
        """/dev/shm refuses the first making."""

        def __getattr__(self, name):
            return getattr(true, name)

        def execute(self, statement, *rest):
            if str(statement).startswith(('CREATE INDEX', 'VACUUM')):
                asked.append(true.execute(
                    'SHOW max_parallel_maintenance_workers').fetchone()[0])
                if len(asked) % 2:
                    raise psycopg.errors.DiskFull('could not resize shared memory segment')
            return true.execute(statement, *rest)
    monkeypatch.setattr(connection, 'raw', Small())
    vectors.index(connection)
    vectors.compact(connection)
    assert [one != '0' for one in asked] == [True, False, True, False]
    assert valid(model) == [True]


def test_an_index_of_a_dimension_too_high_is_left_out(server_land, monkeypatch, capsys):
    model = server_land['model']
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    generate()
    wide = json.dumps([math.sin(rank) for rank in range(4001)])
    model.ParagraphEmbedding.update(embedding=wide).execute()
    with model.DB.atomic('IMMEDIATE'):
        assert vectors.index(model.DB.connection()) is None
    assert '4001 dimensions' in capsys.readouterr().out


def test_the_extension_goes_out_of_the_schema_of_the_corpus(server_land):
    connection = server_land['model'].DB.connection()
    generate()
    assert vectors.extension_schema(connection) != connection.schema
    assert isinstance(connection, pgcompat.Connection)


def test_a_corpus_goes_on_being_written_while_its_index_is_made(server_land, monkeypatch):
    model = server_land['model']
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    asked = []
    make = vectors._make

    def watched(connection, name, cut, definition):
        asked.append(connection.in_transaction)
        # Another command that has just written, and is not done: a plain making would
        # wait for it, and hold back all those that come after.
        other = pgcompat.open_descriptor(model.DB.database)
        other.execute('BEGIN')
        other.raw.execute('LOCK TABLE paragraph_vector IN ROW EXCLUSIVE MODE')
        third = pgcompat.open_descriptor(model.DB.database)
        third.execute('PRAGMA busy_timeout = 2000')

        def writes_meanwhile():
            time.sleep(0.5)  # The making waits by now.
            try:
                third.execute('UPDATE paragraph_embedding SET embedding = embedding')
                asked.append('written')
            finally:
                other.execute('ROLLBACK')
        beside = threading.Thread(target=writes_meanwhile)
        beside.start()
        try:
            return make(connection, name, cut, definition)
        finally:
            beside.join()
            other.close()
            third.close()
    monkeypatch.setattr(vectors, '_make', watched)
    raw = model.DB.connection().raw
    model.DB.connection().execute('PRAGMA busy_timeout = 200')  # Less than the wait below.
    before = raw.execute('SHOW maintenance_work_mem').fetchone()
    waits = raw.execute('SHOW lock_timeout').fetchone()
    assert generate() == 1
    assert asked == [False, 'written']
    assert raw.execute('SHOW maintenance_work_mem').fetchone() == before
    assert raw.execute('SHOW lock_timeout').fetchone() == waits
    assert valid(model) == [True]


def valid(model):
    return [row[0] for row in model.DB.execute_sql(
        "SELECT i.indisvalid FROM pg_index AS i WHERE i.indexrelid"
        " = to_regclass('paragraph_vector_64')").fetchall()]


@pytest.mark.parametrize('inside', [False, True])
def test_an_index_left_unfinished_is_made_again(server_land, monkeypatch, inside):
    model = server_land['model']
    generate()
    monkeypatch.setattr(vectors, 'INDEX_FROM', 1)
    # What a command stopped on the way leaves: an index refused for a double.
    raw = model.DB.connection().raw
    raw.execute('UPDATE paragraph_vector SET dimension = 64')
    with pytest.raises(psycopg.errors.UniqueViolation):
        raw.execute('CREATE UNIQUE INDEX CONCURRENTLY paragraph_vector_64'
                    ' ON paragraph_vector (dimension)')
    assert valid(model) == [False]
    with model.DB.atomic('IMMEDIATE') if inside else contextlib.nullcontext():
        vectors.index(model.DB.connection())
    assert valid(model) == [True]
    assert 'hnsw' in raw.execute(
        "SELECT pg_get_indexdef(to_regclass('paragraph_vector_64'))").fetchone()[0]


def test_a_pgvector_too_old_is_left_out(server_land, monkeypatch, capsys):
    monkeypatch.setattr(vectors, 'OLDEST', (99, 0))
    assert generate() == 1
    assert 'is too old on this server (99.0 at least)' in capsys.readouterr().out
    assert not server_land['model'].DB.execute_sql(
        "SELECT 1 FROM sqlite_master WHERE name = 'paragraph_vector'").fetchall()


class Refusing:
    """A server that answers `CREATE EXTENSION` by an error."""

    def __init__(self, error):
        self.error, self.raw = error, self

    def transaction(self):
        return contextlib.nullcontext()

    def execute(self, statement, *_):
        if 'CREATE EXTENSION' in statement:
            raise self.error
        return self

    def fetchone(self):
        return None


def test_a_right_that_is_missing_says_who_can_add_it(capsys):
    refused = psycopg.errors.InsufficientPrivilege('permission denied')
    assert vectors._installed(Refusing(refused)) is False
    assert 'by an administrator of the server' in capsys.readouterr().out


@pytest.fixture()
def plain_account(pg_corpus):
    """A database of its own and an account without rights but on the schema of its corpus."""
    server, schema = pgcompat.read_server('test'), 'plain'
    name = 'mwi_own_' + uuid.uuid4().hex[:12]
    with pgcompat.open_server(server) as raw:
        raw.execute('CREATE DATABASE "%s" TEMPLATE template0' % name)
        raw.execute('CREATE ROLE "%s"' % name)
    inside = {**server, 'dbname': name}
    try:
        with pgcompat.open_server(inside) as raw:
            raw.execute('CREATE SCHEMA "%s" AUTHORIZATION "%s"' % (schema, name))
            yield raw, name
    finally:
        with pgcompat.open_server(server) as raw:
            raw.execute('DROP DATABASE "%s" WITH (FORCE)' % name)
            raw.execute('DROP ROLE "%s"' % name)


class Plain:
    """What `vectors` asks of a connection of the corpus."""

    def __init__(self, raw):
        self.raw = raw

    def execute(self, statement, values=()):
        return self.raw.execute(statement.replace('?', '%s'), values)

    def executescript(self, script):
        self.raw.execute(script)


def test_an_extension_closed_to_the_account_is_done_without(plain_account, capsys):
    raw, account = plain_account
    raw.execute('CREATE SCHEMA ext')
    raw.execute('CREATE EXTENSION vector SCHEMA ext')
    raw.execute('SET ROLE "%s"' % account)
    assert vectors.prepare(Plain(raw)) is False
    assert 'GRANT USAGE ON SCHEMA ext' in capsys.readouterr().out


def test_an_extension_closed_afterwards_no_longer_stops_the_vectors(plain_account):
    raw, account = plain_account
    raw.execute('CREATE SCHEMA ext')
    raw.execute('CREATE EXTENSION vector SCHEMA ext')
    raw.execute('GRANT USAGE ON SCHEMA ext TO "%s"' % account)
    raw.execute('SET ROLE "%s"' % account)
    raw.execute('SET search_path TO plain')
    raw.execute('CREATE TABLE paragraph_embedding'
                ' (paragraph_id BIGINT PRIMARY KEY, embedding TEXT)')
    assert vectors.prepare(Plain(raw)) is True
    raw.execute('RESET ROLE')
    raw.execute('REVOKE USAGE ON SCHEMA ext FROM "%s"' % account)
    raw.execute('SET ROLE "%s"' % account)
    assert vectors.prepare(Plain(raw)) is False
    raw.execute("INSERT INTO paragraph_embedding VALUES (1, '[1, 2]')")
    assert raw.execute('SELECT COUNT(*) FROM paragraph_embedding').fetchone()[0] == 1


def test_a_database_without_public_is_done_without(plain_account, capsys):
    raw, _ = plain_account
    raw.execute('DROP SCHEMA public')
    assert vectors.prepare(Plain(raw)) is False
    assert 'is gone' in capsys.readouterr().out


@pytest.mark.parametrize('error', [
    psycopg.errors.UniqueViolation, psycopg.errors.DuplicateObject])
def test_an_extension_added_at_the_same_moment_is_there(server_land, monkeypatch, error):
    connection = server_land['model'].DB.connection()
    generate()
    schema, answers = vectors.extension_schema(connection), [None]
    monkeypatch.setattr(vectors, 'extension_schema',
                        lambda _: answers.pop() if answers else schema)

    class Late(Refusing):
        def execute(self, statement, *rest):
            super().execute(statement)
            return connection.execute(statement, *rest)
    assert vectors._installed(Late(error('already there'))) is True


def test_a_wait_too_long_is_not_taken_for_a_missing_extension(capsys):
    with pytest.raises(sqlite3.OperationalError):
        vectors.prepare(Refusing(psycopg.errors.LockNotAvailable('canceling statement')))
    assert 'one by one' not in capsys.readouterr().out
