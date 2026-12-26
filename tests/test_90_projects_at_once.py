"""Several projects at work in one corpus kept in PostgreSQL, each in its own process.

A SQLite file has one writer: whoever drives the engine runs its commands one
after the other. On a server, colleagues treat different lands of the same
database at the same time. What the lands share (the domains, the words of the
dictionaries) must come out as if the commands had followed one another.
"""

import itertools
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from mwi import pgcompat

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANDS = ['rhone', 'saone', 'isere', 'ain']


#: Each process waits at the door for the others: loaded, they start their work together.
TOGETHER = """
import os, sys, time
import mwi.cli, mwi.core
door, expected = sys.argv[1], int(sys.argv[2])
del sys.argv[1:3]
open(os.path.join(door, str(os.getpid())), 'w').close()
end = time.monotonic() + 120
while len(os.listdir(door)) < expected:
    assert time.monotonic() < end, 'the other commands never came'
    time.sleep(0.01)
"""
ENGINE = """
import runpy, sys
sys.argv[0] = 'mywi.py'
runpy.run_path('mywi.py', run_name='__main__')
"""


@pytest.fixture()
def engine(pg_corpus, tmp_path):
    """Run commands of the engine on the corpus, all of them at once."""
    environment = {**os.environ, 'MYWI_DATA_DIR': str(tmp_path)}
    batches = itertools.count()

    def run(*commands, program=ENGINE):
        door = tmp_path / f'door{next(batches)}'
        door.mkdir()
        started = [subprocess.Popen(
            [sys.executable, '-c', TOGETHER + program, str(door), str(len(commands)),
             *command, '--db', pg_corpus],
            cwd=REPO_ROOT, env=environment, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for command in commands]
        # Read together: a full pipe would make the commands wait in turn.
        with ThreadPoolExecutor(len(started)) as readers:
            said = [text for text, _ in readers.map(
                lambda process: process.communicate('Y\n', timeout=300), started)]
        assert [p.returncode for p in started] == [0] * len(started), '\n'.join(said)
        return said

    run(['db', 'setup'])
    run(*[['land', 'create', f'--name={name}', '--desc=x', '--lang=fr'] for name in LANDS])
    return run


PER_LAND = 'SELECT l.name, count(*) FROM %s x JOIN land l ON l.id = x.land_id GROUP BY l.name'


@pytest.fixture()
def read(pg_corpus):
    connection = pgcompat.open_descriptor(pg_corpus, readonly=True)
    yield lambda statement: connection.execute(statement).fetchall()
    connection.close()


def test_the_domains_they_share_are_created_once(engine, read, tmp_path):
    addresses = tmp_path / 'addresses.txt'
    addresses.write_text(''.join(f'https://site{n}.example/page\n' for n in range(300)))
    said = engine(*[['land', 'addurl', f'--land={name}', f'--path={addresses}']
                    for name in LANDS])
    assert all('300 URLs created' in text for text in said)
    assert read('SELECT count(*), count(DISTINCT name) FROM domain')[0] == (300, 300)
    assert dict(read(PER_LAND % 'expression')) == dict.fromkeys(LANDS, 300)


def test_a_dictionary_redone_takes_no_word_from_the_others(engine, read):
    terms = ','.join(f'riviere{n}' for n in range(40))
    engine(*[['land', 'addterm', f'--land={name}', f'--terms={terms}'] for name in LANDS])
    engine(*[['land', 'relemm', f'--name={name}'] for name in LANDS[:2]],
           *[['land', 'addterm', f'--land={name}', '--terms=barrage,ecluse']
             for name in LANDS[2:]])
    assert dict(read(PER_LAND % 'landdictionary')) == {
        'rhone': 40, 'saone': 40, 'isere': 42, 'ain': 42}
    assert read('SELECT count(*), count(DISTINCT term) FROM word')[0] == (42, 42)


#: The program of the engine, with a web of its own: every page cites the same outside sites.
OFFLINE = """
import re, runpy, sys
from tests import conftest  # The response aiohttp needs.
from aioresponses import CallbackResult, aioresponses

def page(url, **kwargs):
    links = ''.join(
        f'<p>Un paragraphe sur la riviere et le barrage, <a href="https://outside{n}.example'
        f'{url.path}">source {n}</a> que cite cette page du corpus.</p>' for n in range(12))
    return CallbackResult(status=200, content_type='text/html', body=(
        f'<html><head><title>{url.path}</title></head><body><article>{links}'
        '</article></body></html>'))

with aioresponses() as web:
    web.get(re.compile('.*'), callback=page, repeat=True)
    sys.argv[0] = 'mywi.py'
    runpy.run_path('mywi.py', run_name='__main__')
"""


def test_they_are_collected_together(engine, read, tmp_path):
    addresses = tmp_path / 'addresses.txt'
    addresses.write_text(''.join(f'https://inside{n}.example/page\n' for n in range(25)))
    engine(*[['land', 'addterm', f'--land={name}', '--terms=riviere,barrage'] for name in LANDS])
    engine(*[['land', 'addurl', f'--land={name}', f'--path={addresses}'] for name in LANDS])
    said = engine(*[['land', 'crawl', f'--name={name}', '--depth=0'] for name in LANDS],
                  program=OFFLINE)
    fetched = "(SELECT * FROM expression WHERE http_status = '200')"
    assert dict(read(PER_LAND % fetched)) == dict.fromkeys(LANDS, 25), '\n'.join(said)
    # 25 pages citing 12 sites, in each land; every site is one domain for all of them.
    assert read('SELECT count(*) FROM expressionlink')[0] == (4 * 25 * 12,)
    assert read("SELECT count(*) FROM domain WHERE name LIKE 'outside%'")[0] == (12,)
