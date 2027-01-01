"""Copy of a corpus to the other engine: `db copy`.

A SQLite corpus that holds a row in every table, with the values that break a
naive copy, goes to PostgreSQL and comes back equal. What the target cannot
hold is written to a file with its original; a copy that is interrupted or
found different leaves nothing. Needs MWI_TEST_PG_DSN.
"""
import csv
import glob
import json
import os
import re
import sqlite3
import signal
import subprocess
import sys
import threading
import time
from contextlib import closing

import psycopg
import pytest

from mwi import controller, core, pgcompat, transfer, trash, vectors

LONG = 'https://x.org/' + 'é' * 3000
KINDS = ('pagecsv', 'fullpagecsv', 'nodecsv', 'mediacsv', 'pagegexf', 'nodegexf',
         'nodelinkcsv', 'nodesjson', 'pagesjson')
TEXT = 'Élan "cité", l\'œuvre\tet\\la \\N ligne\r\nsuite 🙂 100 % ?'


def fill(m):
    """At least one row in each table of the engine."""
    land = m.Land.create(name='l', description=TEXT, lang='fr')
    other = m.Land.create(name='œ', description='')
    dom = m.Domain.create(name='x.org', title=TEXT, http_status='ERR_NO_STATUS')
    a = m.Expression.create(land=land, domain=dom, url=LONG, title=TEXT, readable=TEXT * 50,
                            html='<p>%s</p>' % TEXT, depth=0, relevance=7, validllm='oui',
                            published_at='2020-01-02', description='')
    b = m.Expression.create(land=land, domain=dom, url='https://x.org/b', title='Ete', depth=1,
                            relevance=0, readable='etude', readable_at='2026-12-01 10:00:00')
    m.Expression.create(land=other, domain=dom, url='https://x.org/b')
    m.ExpressionLink.create(source_id=a, target_id=b, context=TEXT, kind='citation')
    m.ExpressionLink.create(source_id=b, target_id=a)
    word = m.Word.create(term='élan', lemma='elan')
    m.LandDictionary.create(land=land, word=word)
    m.Media.create(expression=a, url='https://x.org/i.png', type='img', width=2**40,
                   aspect_ratio=0.1 + 0.2, nsfw_score=1e-300, has_transparency=True)
    one = m.Paragraph.create(expression=a, domain=dom, para_index=0, text=TEXT, text_hash='h1')
    two = m.Paragraph.create(expression=b, domain=dom, para_index=0, text='t', text_hash='h2')
    m.ParagraphEmbedding.create(paragraph=one, embedding='[0.25, -1e-7]', norm=1 / 3,
                                model_name='m')
    m.ParagraphSimilarity.create(source_paragraph=one, target_paragraph=two, score=2 / 3,
                                 method='cosine')
    root = m.Tag.create(land=land, name='Acteurs', sorting=1, color='#FF0000')
    leaf = m.Tag.create(land=land, name='État', parent=root, sorting=2, color='#00FF00')
    m.TaggedContent.create(tag=leaf, expression=a, text='Élan', from_char=0, to_char=4)
    query = m.SearchQuery.create(land=land, query='élan', strategy='parallel')
    m.ExpressionQuery.create(expression=a, searchquery=query, depth=0, found_at='2026-12-01')
    m.SearchResultLog.create(search_query=query, url=LONG, providers='p', expression=a)
    m.SearchResultLog.create(search_query=query, url='https://gone.org/', providers='p')
    m.ExpressionState.create(expression=b, assigned_to='u2', to_review=1)
    m.ExpressionText.create(expression=b, revision=2)
    m.LandState.insert(land=other, state='archived').execute()
    m.Journal.create(at='2026-12-01', actor_name='Ana', origin='engine', action='x', entity='land')
    m.RemovedExpression.create(land=land, url='https://x.org/gone', original_id=99,
                               removed_at='2026-12-01', expires_at='2027-01-01', schema_level='018',
                               payload=bytes(range(256)))
    m.RemovedLink.create(land=land, kind='k', source_url='s', target_url='t', payload=b'\\x00')
    return a, b


@pytest.fixture()
def corpus(test_env, tmp_path):
    """A SQLite corpus open in the engine, whatever engine the suite runs on."""
    path = tmp_path / 'source.db'
    path.touch()
    model = test_env['model']
    model.use_database(str(path))
    with model.DB.atomic('IMMEDIATE'):
        controller.DbController.build_schema(controller._migration_module())
    test_env['pages'] = fill(model)
    test_env['path'] = str(path)
    yield test_env
    model.use_database(os.path.join(str(test_env['data_dir']), 'mwi.db'))


def copy_to(path, **options):
    return transfer.copy(core.Namespace(to=str(path), **options))


def opened(path):
    if str(path).endswith('.mwipg'):
        return pgcompat.open_descriptor(str(path))
    connection = sqlite3.connect(str(path))
    connection.text_factory = lambda text: text.decode('utf-8', 'surrogateescape')
    return connection


def content(path):
    """Every row of every table, with the types of its values."""
    connection = opened(path)
    try:
        found = {}
        for table in transfer._tables(connection):
            columns = sorted(row[1] for row in connection.execute(
                'PRAGMA table_info("%s")' % table).fetchall())
            rows = connection.execute('SELECT %s FROM "%s"' % (
                ', '.join('"%s"' % column for column in columns), table)).fetchall()
            found[table] = sorted(repr(tuple(row)) for row in rows)
        return found
    finally:
        connection.close()


def report(capsys):
    return json.loads(capsys.readouterr().out.rsplit('Report: ', 1)[1])


def test_round_trip_gives_the_same_corpus(corpus, pg_corpus, tmp_path, capsys):
    before = content(corpus['path'])
    assert all(before.values()), [name for name, rows in before.items() if not rows]
    assert copy_to(pg_corpus) == 1
    told = report(capsys)
    assert (told['changed'], told['left_out'], told['rejects']) == (0, 0, None)
    assert told['rows'] == {table: len(rows) for table, rows in before.items()}
    assert content(pg_corpus) == before
    assert content(corpus['path']) == before
    corpus['model'].use_database(pg_corpus)
    back = tmp_path / 'back.db'
    assert copy_to(back) == 1
    assert content(back) == before
    assert sorted(os.listdir(tmp_path)) == [
        'back.db', 'data', 'mwi.mwipg', 'postgres_servers.json', 'source.db']


def test_the_progress_goes_to_the_last_row(corpus, pg_corpus, capsys, monkeypatch):
    from mwi import transfer
    monkeypatch.setattr(transfer, 'PROGRESS', 0)
    assert copy_to(pg_corpus) == 1
    said = capsys.readouterr().out
    total = 2 * sum(json.loads(said.rsplit('Report: ', 1)[1])['rows'].values())
    steps = re.findall(r'^\[copy\] Copy progress: (\d+)/(\d+) rows$', said, re.MULTILINE)
    assert steps == [(str(n), str(total)) for n in range(1, total + 1)]


def _schema(path):
    connection = opened(path)
    try:
        return sorted(tuple(row) for row in connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall())
    finally:
        connection.close()


def test_the_copy_has_the_schema_of_a_new_corpus(corpus, pg_corpus, tmp_path):
    """Indexes, keys and triggers set aside for the load are all back."""
    model = corpus['model']
    model.use_database(pg_corpus)
    raw = model.DB.connection().raw

    def keys():
        return raw.execute(
            "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid), convalidated"
            " FROM pg_constraint WHERE connamespace = current_schema()::regnamespace"
            " AND contype <> 'n' ORDER BY 1, 2").fetchall()

    def enabled():
        return raw.execute(
            "SELECT tgname, tgenabled FROM pg_trigger JOIN pg_class c ON c.oid = tgrelid"
            " WHERE c.relnamespace = current_schema()::regnamespace AND NOT tgisinternal"
            " ORDER BY 1").fetchall()

    with model.DB.atomic('IMMEDIATE'):
        controller.DbController.build_schema(controller._migration_module())
        # What the passages of the source bring with them, on a server that has pgvector.
        vectors.prepare(model.DB.connection())
    new = _schema(pg_corpus), keys(), enabled()
    raw.execute('DROP SCHEMA "%s" CASCADE' % model.DB.connection().schema)
    model.use_database(corpus['path'])
    assert copy_to(pg_corpus) == 1
    model.use_database(pg_corpus)
    raw = model.DB.connection().raw
    assert (_schema(pg_corpus), keys(), enabled()) == new
    assert copy_to(tmp_path / 'back.db') == 1
    assert _schema(tmp_path / 'back.db') == _schema(corpus['path'])


def test_the_copy_is_searched_and_written_as_a_corpus(corpus, pg_corpus, tmp_path):
    model = corpus['model']
    a, b = corpus['pages']
    model.Journal.delete().execute()  # The number 1 was given: it is not given again.
    assert copy_to(pg_corpus) == 1
    for path in (pg_corpus, tmp_path / 'back.db'):
        model.use_database(pg_corpus)
        if path != pg_corpus:
            assert copy_to(path) == 1
            model.use_database(str(path))
        found = model.DB.execute_sql(
            'SELECT rowid FROM expression_fts WHERE expression_fts MATCH ?', ('"etude"',))
        assert [row[0] for row in found.fetchall()] == [b.id]
        if path != pg_corpus:
            assert model.Journal.create(at='x', actor_name='x', origin='x', action='x',
                                        entity='x').id == 2
            page = model.Expression.create(land=1, domain=1, url='https://x.org/new',
                                           title='nouveauté')
            assert page.id > b.id + 1
            found = model.DB.execute_sql(
                'SELECT rowid FROM expression_fts WHERE expression_fts MATCH ?', ('"nouveaute"',))
            assert [row[0] for row in found.fetchall()] == [page.id]
            assert model.DB.execute_sql('PRAGMA journal_mode').fetchone()[0] == 'wal'


def test_what_postgresql_refuses_is_written_down(corpus, pg_corpus, capsys):
    connection = sqlite3.connect(corpus['path'])
    a, b = corpus['pages']
    connection.execute("UPDATE expression SET title = 'a' || char(0) || 'b' WHERE id = ?", (b.id,))
    connection.execute("UPDATE expression SET readable = CAST(x'41e942' AS TEXT) WHERE id = ?",
                       (a.id,))
    connection.execute("UPDATE media SET width = 'large'")
    connection.execute("INSERT INTO media (expression_id, url, type) VALUES (555, 'u', 'img')")
    connection.execute("INSERT INTO expression (id, land_id, domain_id, url, created_at)"
                       " VALUES (700, 77, 1, 'https://lost.org/', '2026')")
    connection.execute("INSERT INTO expressionlink (source_id, target_id) VALUES (700, ?)", (a.id,))
    connection.execute("UPDATE searchresultlog SET expression_id = 556 WHERE expression_id IS NULL")
    connection.commit()
    connection.close()
    before = content(corpus['path'])
    assert copy_to(pg_corpus) == 1
    told = report(capsys)
    assert (told['changed'], told['left_out']) == (4, 3)
    assert told['rejects'] == pg_corpus + '.rejects.csv'
    with open(told['rejects'], newline='', encoding='utf-8') as handle:
        rows = {(row['table'], row['column'], row['reason']): json.loads(row['original'])
                for row in csv.DictReader(handle)}
    assert rows[('expression', 'title', 'NUL character replaced')] == 'a\x00b'
    assert rows[('expression', 'readable', 'text is not valid UTF-8')] == {'base64': 'QelC'}
    assert rows[('media', 'width', 'not a number')] == 'large'
    assert rows[('searchresultlog', 'expression_id', 'no expression id')] == 556
    assert rows[('media', '', 'no expression id = 555')]['url'] == 'u'
    assert rows[('expression', '', 'no land id = 77')]['url'] == 'https://lost.org/'
    assert rows[('expressionlink', '', 'no expression id = 700')]['target_id'] == a.id
    copied = opened(pg_corpus)
    assert copied.execute('SELECT title FROM expression WHERE id = ?', (b.id,)).fetchone() == (
        'a\ufffdb',)
    assert copied.execute('SELECT readable FROM expression WHERE id = ?', (a.id,)).fetchone() == (
        'A\ufffdB',)
    copied.close()
    assert content(corpus['path']) == before


def test_a_copy_found_different_leaves_nothing(corpus, pg_corpus, tmp_path, monkeypatch, capsys):
    model = corpus['model']
    fitted = transfer._fitted

    def one_less(table, source, notes=None):
        for number, row in enumerate(fitted(table, source, notes)):
            if number or notes is None or table.name != 'word':
                yield row

    def another(table, source, notes=None):
        for row in fitted(table, source, notes):
            if notes is not None and table.name == 'land':
                row[table.columns.index('description')] += ' '
            yield row

    for wrong, said in ((one_less, 'word 1: the copy differs from the source (row missing)'),
                        (another, 'land 1: the copy differs from the source (description)')):
        monkeypatch.setattr(transfer, '_fitted', wrong)
        assert copy_to(pg_corpus) == 0
        assert said in capsys.readouterr().out
        connection = opened(pg_corpus)
        assert connection.execute('SELECT COUNT(*) FROM sqlite_master').fetchone() == (0,)
        connection.close()
        assert model.DB.database == corpus['path']
    monkeypatch.setattr(transfer, '_fitted', fitted)
    assert copy_to(pg_corpus) == 1
    model.use_database(pg_corpus)
    before = sorted(os.listdir(tmp_path))
    monkeypatch.setattr(transfer, '_fitted', another)
    assert copy_to(tmp_path / 'back.db') == 0
    assert sorted(os.listdir(tmp_path)) == before


def test_a_target_already_there_is_not_touched(corpus, pg_corpus, tmp_path, capsys):
    model = corpus['model']
    assert copy_to(tmp_path / 'other.db') == 0
    assert 'both corpora are SQLite files' in capsys.readouterr().out
    for wrong in (None, tmp_path / 'x.sqlite'):
        with pytest.raises(core.UsageError):
            transfer.copy(core.Namespace(to=wrong and str(wrong)))
    assert copy_to(pg_corpus) == 1
    before = content(pg_corpus)
    assert copy_to(pg_corpus) == 0
    assert 'already holds tables' in capsys.readouterr().out
    assert content(pg_corpus) == before
    model.use_database(pg_corpus)
    (tmp_path / 'kept.db').write_bytes(b'mine')
    assert copy_to(tmp_path / 'kept.db') == 0
    assert (tmp_path / 'kept.db').read_bytes() == b'mine'
    assert copy_to(tmp_path / 'absent' / 'x.db') == 0
    monkey = tmp_path / 'late.db'
    publish = transfer._SqliteTarget.publish

    def taken(self):
        monkey.write_bytes(b'theirs')
        publish(self)

    transfer._SqliteTarget.publish = taken
    try:
        assert copy_to(monkey) == 0
    finally:
        transfer._SqliteTarget.publish = publish
    assert monkey.read_bytes() == b'theirs'
    assert not glob.glob(str(tmp_path / '.*'))


def test_a_copy_ended_meanwhile_is_not_replaced(corpus, pg_corpus, tmp_path, monkeypatch, capsys):
    """Asked again under the lock: two copies that start together leave the first whole."""
    first = transfer._PostgresqlTarget.open
    held = []

    def late(self):
        connection = first(self)
        if not held:
            held.append(True)
            assert run('--db', corpus['path'], '--to', pg_corpus).returncode == 0
            held.append(content(pg_corpus))
        return connection

    monkeypatch.setattr(transfer._PostgresqlTarget, 'open', late)
    corpus['model'].Land.update(name='another').where(corpus['model'].Land.id == 1).execute()
    before = content(corpus['path'])
    assert copy_to(pg_corpus) == 0
    assert 'already holds tables' in capsys.readouterr().out
    assert content(pg_corpus) == held[1] == before


def run_db(*args, **options):
    return subprocess.run([sys.executable, 'mywi.py', 'db', *map(str, args)],
                          capture_output=True, text=True, timeout=60, **options)


def run(*args, **options):
    return run_db('copy', *args, **options)


STOPPED = """
import os, signal, sys
sys.path.insert(0, '.')
import mywi
from mwi import transfer
compare = transfer._compare
def stopped(table, *rest):
    if table.name == 'tag':
        os.kill(os.getpid(), signal.%s)
    return compare(table, *rest)
transfer._compare = stopped
sys.argv = ['mywi.py', 'db', 'copy', *sys.argv[1:]]
sys.exit(mywi.main())
"""


def test_a_corpus_behind_is_copied_at_its_own_level(corpus, pg_corpus, tmp_path):
    """The copy is the backup asked for before `db migrate`: the level of a corpus
    on a server cannot refuse it, and the copy is migrated as the corpus is."""
    assert copy_to(pg_corpus) == 1
    with closing(opened(pg_corpus)) as connection:
        last, = connection.execute('SELECT MAX(version) FROM schema_migrations').fetchone()
        connection.execute('DELETE FROM schema_migrations WHERE version = ?', (last,))
    back = tmp_path / 'back.db'
    done = run('--db', pg_corpus, '--to', back)
    assert done.returncode == 0, done.stdout + done.stderr
    assert '1 migration(s) pending, first %s' % last in done.stdout
    for path in (pg_corpus, back):
        with closing(opened(path)) as connection:
            assert connection.execute('SELECT 1 FROM schema_migrations WHERE version = ?',
                                      (last,)).fetchone() is None
        assert run_db('migrate', '--db', path).returncode == 0
    assert content(back) == content(pg_corpus) == content(corpus['path'])

    with closing(opened(back)) as connection, connection:
        connection.execute('DELETE FROM schema_migrations WHERE version = ?', (last,))
    refused = run('--db', back, '--to', pg_corpus)
    assert refused.returncode == 1
    assert 'Back up the file, then run "db migrate"' in refused.stdout


@pytest.mark.parametrize('sent', ['SIGINT', 'SIGTERM', 'SIGHUP'])
def test_a_copy_asked_to_end_leaves_nothing(corpus, pg_corpus, tmp_path, sent):
    model = corpus['model']
    model.Expression.update(title='a\x00b').where(model.Expression.id == 1).execute()
    model.DB.close()

    def files():  # A reader of a file in WAL mode leaves these two beside it.
        return sorted(name for name in os.listdir(tmp_path)
                      if not name.endswith(('-wal', '-shm')))

    before = files()

    # A suite run as a detached job ignores SIGINT and SIGHUP, and the copy
    # would inherit that: it starts with the usual reactions instead.
    heard = ('import signal; signal.signal(signal.SIGINT, signal.default_int_handler); '
             'signal.signal(signal.SIGHUP, signal.SIG_DFL)')

    def ended(source, target):
        found = subprocess.run([sys.executable, '-c', heard + STOPPED % sent, '--db', source,
                                '--to', target], capture_output=True, text=True, timeout=60)
        assert found.returncode == 1, found.stderr
        assert 'stopped by %s' % sent in found.stdout

    ended(corpus['path'], pg_corpus)
    connection = opened(pg_corpus)
    assert connection.execute('SELECT COUNT(*) FROM sqlite_master').fetchone() == (0,)
    connection.close()
    assert files() == before
    assert run('--db', corpus['path'], '--to', pg_corpus).returncode == 0
    os.unlink(pg_corpus + '.rejects.csv')
    ended(pg_corpus, str(tmp_path / 'back.db'))
    assert files() == before


def test_a_signal_the_caller_ignores_stays_ignored(corpus, pg_corpus):
    """`nohup`: the copy goes on once the terminal is gone."""
    corpus['model'].DB.close()
    ignored = 'import signal; signal.signal(signal.SIGHUP, signal.SIG_IGN)' + STOPPED % 'SIGHUP'
    found = subprocess.run([sys.executable, '-c', ignored, '--db', corpus['path'], '--to',
                            pg_corpus], capture_output=True, text=True, timeout=60)
    assert found.returncode == 0, found.stdout + found.stderr


@pytest.mark.parametrize('end', ['there', 'undone', 'unknown', 'files', 'closed', 'threads', 'taken'])
def test_the_answer_of_the_last_step_is_lost(corpus, pg_corpus, monkeypatch, capsys, end):
    """The server may have kept the copy, or not: it is asked, never guessed."""
    model = corpus['model']
    model.Expression.update(title='a\x00b').where(model.Expression.id == 1).execute()
    execute = pgcompat.Cursor.execute
    no_error_of_the_corpus = {
        'files': OSError(24, 'Too many open files'),
        'closed': psycopg.OperationalError('the connection is closed'),
        'threads': RuntimeError("can't start new thread")}

    def cut(self, statement, parameters=None):
        if statement != 'COMMIT':
            return execute(self, statement, parameters)
        if end not in ('undone', 'taken'):
            execute(self, statement)
        self.connection.raw.close()
        if end == 'taken':  # Another copy waited for the lock: it fills the schema first.
            patched.setattr(pgcompat.Cursor, 'execute', execute)
            other = opened(pg_corpus)
            other.execute('CREATE TABLE "of_another" (id BIGINT)')
            other.close()
        if end == 'unknown':
            def silent(*_args, **_options):
                raise sqlite3.OperationalError('no answer')
            patched.setattr(pgcompat, 'open_descriptor', silent)
            patched.setattr(transfer.time, 'sleep', lambda seconds: None)
        if end in no_error_of_the_corpus:
            def failed(*_args, **_options):
                raise no_error_of_the_corpus[end]
            patched.setattr(transfer, '_cut_after', failed)
            patched.setattr(transfer, 'VERDICT', 0.1)
        raise pgcompat.translated(psycopg.OperationalError('the connection is closed'))

    with monkeypatch.context() as patched:
        patched.setattr(pgcompat.Cursor, 'execute', cut)
        done = copy_to(pg_corpus)
    said = capsys.readouterr().out
    connection = opened(pg_corpus)
    kept = connection.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()[0]
    connection.close()
    untold = end == 'unknown' or end in no_error_of_the_corpus
    assert (done, bool(kept)) == (int(end == 'there'), end != 'undone')
    assert os.path.exists(pg_corpus + '.rejects.csv') == (end == 'there' or untold)
    assert ('nobody can tell' in said) == untold
    assert ('Report: ' in said) == (end == 'there')
    assert model.DB.database == corpus['path']


def test_a_connection_that_closes_badly_takes_nothing_back(
        corpus, pg_corpus, monkeypatch, capsys):
    """The copy is there from the COMMIT on: it is told so, with the list of what changed."""
    model = corpus['model']
    model.Expression.update(title='a\x00b').where(model.Expression.id == 1).execute()
    publish, close = transfer._PostgresqlTarget.publish, pgcompat.Connection.close

    def closes_badly(self):
        close(self)
        raise pgcompat.translated(psycopg.OperationalError('the connection is closed'))

    def published(self):
        with monkeypatch.context() as patched:
            patched.setattr(pgcompat.Connection, 'close', closes_badly)
            publish(self)

    monkeypatch.setattr(transfer._PostgresqlTarget, 'publish', published)
    assert copy_to(pg_corpus) == 1
    told = report(capsys)
    assert (told['changed'], told['rejects']) == (1, pg_corpus + '.rejects.csv')
    assert os.path.exists(told['rejects'])
    assert model.DB.database == corpus['path']


def test_a_file_that_cannot_take_its_name_leaves_no_list(
        corpus, pg_corpus, tmp_path, monkeypatch, capsys):
    """The other way, the copy is there only once it has its name."""
    assert copy_to(pg_corpus) == 1
    connection = opened(pg_corpus)
    connection.execute('CREATE TABLE "of_another" (id BIGINT)')
    connection.close()
    corpus['model'].use_database(pg_corpus)

    def full(*_args):
        raise OSError('no space left')

    with monkeypatch.context() as patched:
        patched.setattr(transfer.os, 'link', full)
        patched.setattr(transfer.os, 'rename', full)
        assert copy_to(tmp_path / 'back.db') == 0
    said = capsys.readouterr().out
    assert 'not of this program' in said and 'no space left' in said
    assert not [name for name in os.listdir(tmp_path) if name.startswith('back.db')]


@pytest.mark.parametrize('hurried', [False, True])
@pytest.mark.parametrize('answered', [False, True])
def test_a_server_silent_at_the_last_step_does_not_hold_the_copy(
        corpus, pg_corpus, monkeypatch, capsys, hurried, answered):
    """The wait has an end, and a signal is the end of it. The copy is then asked about."""
    execute = pgcompat.Cursor.execute

    def silent(self, statement, parameters=None):
        if statement != 'COMMIT':
            return execute(self, statement, parameters)
        if hurried:
            threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGTERM)).start()
        return execute(self, 'SELECT pg_sleep(4)')

    before = time.monotonic()
    with monkeypatch.context() as patched:
        patched.setattr(pgcompat.Cursor, 'execute', silent)
        patched.setattr(transfer, 'LAST_STEP', 60 if hurried else 0.5)
        patched.setattr(transfer, 'VERDICT', 30 if answered else 1)
        assert copy_to(pg_corpus) == 0
    assert time.monotonic() - before < 20
    assert ('nobody can tell' in capsys.readouterr().out) != answered
    connection = opened(pg_corpus)
    connection.execute('PRAGMA busy_timeout = 10000')
    connection.execute('BEGIN IMMEDIATE')  # Once the server is done with the first one.
    connection.execute('ROLLBACK')
    connection.close()
    assert copy_to(pg_corpus) == 1


def test_a_full_disk_is_said_as_it_is(corpus, pg_corpus, tmp_path, monkeypatch, capsys):
    """SQLite undoes the transaction by itself: the error of the ROLLBACK hid the cause."""
    assert copy_to(pg_corpus) == 1
    corpus['model'].use_database(pg_corpus)
    opening = transfer._SqliteTarget.open

    def small(self):
        connection = opening(self)
        connection.execute('PRAGMA max_page_count = 60')
        return connection

    monkeypatch.setattr(transfer._SqliteTarget, 'open', small)
    before = sorted(os.listdir(tmp_path))
    capsys.readouterr()
    assert copy_to(str(tmp_path / 'full.db')) == 0
    assert 'full' in capsys.readouterr().out.split('Error: ')[1]
    assert sorted(os.listdir(tmp_path)) == before


def test_a_column_the_file_computes_is_noted(corpus, pg_corpus):
    model = corpus['model']
    model.DB.execute_sql("ALTER TABLE tag ADD COLUMN shout TEXT AS (upper(name)) VIRTUAL")
    assert copy_to(pg_corpus) == 1
    with open(pg_corpus + '.rejects.csv', encoding='utf-8') as handle:
        assert [row[0:3] for row in csv.reader(handle)][1:] == [['tag', '', 'shout']]


def test_an_account_without_the_right_to_create_is_told(corpus, pg_corpus, tmp_path, capsys):
    """And one whose schema is made for it needs no such right."""
    schema = pgcompat.read_descriptor(pg_corpus)[1]
    guest = 'mwi_guest_' + schema[-16:]
    servers = tmp_path / 'postgres_servers.json'
    entry = json.loads(servers.read_text())['servers']['test']
    entry.update(user=guest, password='guest')
    servers.write_text(json.dumps({'format': 1, 'servers': {'test': entry}}))
    with psycopg.connect(os.environ['MWI_TEST_PG_DSN'], autocommit=True) as admin:
        admin.execute('DROP SCHEMA "%s"' % schema)
        admin.execute("CREATE ROLE %s LOGIN PASSWORD 'guest'" % guest)
        try:
            assert copy_to(pg_corpus) == 0
            assert 'permission denied' in capsys.readouterr().out
            admin.execute('CREATE SCHEMA "%s"' % schema)
            for right in ('USAGE', 'CREATE'):
                assert copy_to(pg_corpus) == 0
                assert 'no right %s on the schema "%s"' % (
                    right, schema) in capsys.readouterr().out
                admin.execute('GRANT %s ON SCHEMA "%s" TO %s' % (right, schema, guest))
            admin.execute('DROP SCHEMA "%s"' % schema)
            admin.execute('CREATE SCHEMA "%s" AUTHORIZATION %s' % (schema, guest))
            assert copy_to(pg_corpus) == 1
        finally:
            pgcompat.close_idle()
            corpus['model'].DB.close()
            admin.execute('DROP OWNED BY %s CASCADE' % guest)
            admin.execute('DROP ROLE %s' % guest)


def test_a_list_of_changes_that_cannot_be_written_stops_the_copy(
        corpus, pg_corpus, tmp_path, monkeypatch, capsys):
    model = corpus['model']
    model.Expression.update(title='a\x00b').execute()

    def full(self):
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(transfer._Notes, 'seal', full)
    before = sorted(os.listdir(tmp_path))
    assert copy_to(pg_corpus) == 0
    assert 'No space left' in capsys.readouterr().out
    assert model.DB.database == corpus['path']
    connection = opened(pg_corpus)
    assert connection.execute('SELECT COUNT(*) FROM sqlite_master').fetchone() == (0,)
    connection.close()
    assert sorted(os.listdir(tmp_path)) == before


@pytest.mark.parametrize(('value', 'kind', 'expected'), [
    ('12', 'BIGINT', (12, '')),
    (7, 'BYTEA', (b'7', 'number in a binary column')),
    ('012', 'BIGINT', (12, 'written another way as a number')),
    ('1_000', 'BIGINT', (1000, 'written another way as a number')),
    (b'12', 'BIGINT', (12, 'written another way as a number')),
    ('9007199254740993', 'BIGINT', (9007199254740993, '')),
    (3.0, 'BIGINT', (3, '')),
    (1e20, 'BIGINT', (None, 'not a number')),
    (float('inf'), 'BIGINT', (None, 'not a number')),
    ('2.5', 'BIGINT', (None, 'not a number')),
    ('0.5', 'DOUBLE PRECISION', (0.5, '')),
    ('0.50', 'DOUBLE PRECISION', (0.5, 'written another way as a number')),
    (2**53 + 1, 'DOUBLE PRECISION', (float(2**53), 'written another way as a number')),
    (None, 'BIGINT', (None, '')),
])
def test_a_number_that_is_not_given_back_as_written_is_said(value, kind, expected):
    assert transfer.fit(value, kind) == expected


def test_a_date_sqlite_makes_a_number_of_is_written_down(corpus, pg_corpus, tmp_path, capsys):
    assert copy_to(pg_corpus) == 1
    model = corpus['model']
    model.use_database(pg_corpus)
    for number, date in ((1, '2020.10'), (2, '2020'), (3, '007')):
        model.DB.execute_sql(
            'UPDATE expression SET published_at = ? WHERE id = ?', (date, number))
    capsys.readouterr()
    assert copy_to(tmp_path / 'back.db') == 1
    assert report(capsys)['changed'] == 2
    with open(tmp_path / 'back.db.rejects.csv', newline='', encoding='utf-8') as handle:
        assert [(row['key'], row['column'], json.loads(row['original']))
                for row in csv.DictReader(handle)] == [
            ('1', 'published_at', '2020.10'), ('3', 'published_at', '007')]


def test_what_is_not_of_this_program_is_written_down(corpus, pg_corpus, capsys):
    connection = sqlite3.connect(corpus['path'])
    connection.execute('ALTER TABLE expression ADD COLUMN mynote TEXT')
    connection.execute("UPDATE expression SET mynote = 'x' WHERE id = 1")
    connection.execute('CREATE TABLE expression_fts_mine (a)')
    connection.commit()
    connection.close()
    assert copy_to(pg_corpus) == 1
    told = report(capsys)
    assert sorted(told['unknown']) == ['expression.mynote', 'expression_fts_mine']
    assert (told['changed'], told['left_out']) == (0, 0)
    with open(told['rejects'], newline='', encoding='utf-8') as handle:
        assert sorted((row['table'], row['column'], row['original'])
                      for row in csv.DictReader(handle)) == [
            ('expression', 'mynote', '1 row(s)'), ('expression_fts_mine', '', '0 row(s)')]


def test_a_computed_column_that_fails_is_named(corpus, pg_corpus, capsys):
    corpus['model'].DB.execute_sql(
        "ALTER TABLE expression ADD COLUMN bad TEXT AS (json_extract(title, '$.a')) VIRTUAL")
    assert copy_to(pg_corpus) == 0
    assert 'expression.bad, not of this program, cannot be read' in capsys.readouterr().out


def test_a_table_of_someone_else_is_left_alone(corpus, pg_corpus):
    """A new setup neither fails over it nor puts a trigger on it."""
    assert copy_to(pg_corpus) == 1
    model = corpus['model']
    model.use_database(pg_corpus)
    model.DB.execute_sql('CREATE TABLE mine (id BIGINT)')
    for _ in range(2):
        with model.DB.atomic('IMMEDIATE'):
            controller.DbController.build_schema(controller._migration_module())
    watched = {table for table, in model.DB.execute_sql(
        "SELECT tgrelid::regclass::text FROM pg_trigger JOIN pg_class c ON c.oid = tgrelid"
        " WHERE tgname = 'written' AND relnamespace = current_schema()::regnamespace").fetchall()}
    tables = {name for name, in model.DB.execute_sql(
        "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    assert tables - watched == {'mine', 'expression_fts'}


def test_a_source_that_cannot_be_copied_is_refused_with_its_reason(corpus, pg_corpus, capsys):
    connection = sqlite3.connect(corpus['path'])
    for name in ('61e9', '61e8'):
        connection.execute("INSERT INTO domain (name, created_at)"
                           " VALUES (CAST(x'%s' AS TEXT), 'x')" % name)
    connection.commit()
    assert copy_to(pg_corpus) == 0
    assert 'first changes in domain: 2 (name), 3 (name)' in capsys.readouterr().out
    connection.execute("DELETE FROM domain WHERE id > 1")
    connection.execute('DROP TABLE removedlink')
    connection.commit()
    connection.close()
    assert copy_to(pg_corpus) == 0
    assert 'the source has no table removedlink' in capsys.readouterr().out


def exports(env):
    """The files `land export` writes for a corpus, by their bytes."""
    found = {}
    for kind in KINDS:
        known = set(glob.glob(str(env['data_dir'] / '**' / '*'), recursive=True))
        controller.LandController.export(core.Namespace(name='l', type=kind, minrel=0))
        for path in sorted(set(glob.glob(str(env['data_dir'] / '**' / '*'), recursive=True))
                           - known):
            if os.path.isfile(path):
                with open(path, 'rb') as handle:
                    found.setdefault(kind, []).append(handle.read())
                os.unlink(path)
    return found


def test_both_engines_export_the_same_bytes(corpus, pg_corpus):
    here = exports(corpus)
    assert sorted(here) == sorted(KINDS)
    assert copy_to(pg_corpus) == 1
    corpus['model'].use_database(pg_corpus)
    assert exports(corpus) == here


@pytest.mark.parametrize('back', [False, True])
def test_a_page_removed_on_one_engine_comes_back_on_the_other(corpus, pg_corpus, tmp_path, back):
    model = corpus['model']
    a, b = corpus['pages']
    if back:
        assert copy_to(pg_corpus) == 1
        model.use_database(pg_corpus)
    before = content(model.DB.database)

    def args(**kw):
        return core.Namespace(**{'name': 'l', 'ids': None, 'expect': None, 'path': None,
                                 'by': None, 'by_name': None, **kw})

    land = model.Land.get(model.Land.name == 'l')
    expect = trash.fingerprint(trash.impact(model.DB.connection(), land.id, [a.id]))
    assert trash.remove(args(ids=str(a.id), expect=expect)) == 1
    assert content(model.DB.database) != before
    target = str(tmp_path / 'back.db') if back else pg_corpus
    assert copy_to(target) == 1
    model.use_database(target)
    entry = model.RemovedExpression.get(model.RemovedExpression.original_id == a.id)
    assert trash.restore(args(ids=str(entry.id))) == 1
    after = content(target)
    for table in ('removedexpression', 'removedlink', 'journal'):
        del before[table], after[table]
    assert after == before
