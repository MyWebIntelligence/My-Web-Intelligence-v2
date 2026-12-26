"""Maintenance scripts outside the dispatch: what they delete, where they write.

The scripts of `scripts/` that write a database are run by hand, on a copy,
with no other writer. These tests pin what they announce before deleting,
which file they open, and how they back a database up.
"""
import importlib.util
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = REPO_ROOT / 'scripts'

CORRUPT_URL = 'https://example.com/a)(b'


def _load_script(name):
    """Load a script of `scripts/` by its path, under its own module name."""
    spec = importlib.util.spec_from_file_location(name[:-3], SCRIPTS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _orphan_with_tagged_content(model, land_name='prune'):
    """A land with a clean page and a malformed orphan carrying one excerpt."""
    land = model.Land.create(name=land_name, description='d')
    domain = model.Domain.create(name='example.com')
    model.Expression.create(land=land, domain=domain, url='https://example.com/ok', depth=0)
    orphan = model.Expression.create(land=land, domain=domain, url=CORRUPT_URL, depth=1)
    tag = model.Tag.create(land=land, name='t', sorting=0, color='#000000')
    model.TaggedContent.create(tag=tag, expression=orphan, text='x', from_char=0, to_char=1)
    return orphan


def _bind(model, db_path):
    """Point the global database of the model at another file."""
    if not model.DB.is_closed():
        model.DB.close()
    model.DB.init(str(db_path), pragmas=model.SQLITE_PRAGMAS)


class TestPruneMalformedLinks:
    """`scripts/prune_malformed_links.py` says what the cascade takes.

    Deleting a node deletes its tagged content by `ON DELETE CASCADE`: the
    annotations of a reader went with it, and the script counted only the
    nodes. It also opened the database of `settings.data_location`, with no
    way to name another file.
    """

    TAGGED = re.compile(r'\b1 tagged content\(s\)')

    @pytest.fixture()
    def script(self):
        return _load_script('prune_malformed_links.py')

    def test_dry_run_counts_the_tagged_content_at_stake(self, fresh_db, script,
                                                        monkeypatch, capsys):
        model = fresh_db['model']
        orphan = _orphan_with_tagged_content(model)
        monkeypatch.setattr(sys, 'argv', ['prune_malformed_links.py', '--land=prune'])

        assert script.main() == 0

        out = capsys.readouterr().out
        assert self.TAGGED.search(out), out
        assert model.Expression.get_or_none(model.Expression.id == orphan.id) is not None
        assert model.TaggedContent.select().count() == 1

    def test_apply_announces_the_count_before_deleting(self, fresh_db, script,
                                                       monkeypatch, capsys):
        model = fresh_db['model']
        _orphan_with_tagged_content(model)
        monkeypatch.setattr(sys, 'argv',
                            ['prune_malformed_links.py', '--land=prune', '--apply'])

        assert script.main() == 0

        out = capsys.readouterr().out
        announced = self.TAGGED.search(out)
        assert announced, out
        assert announced.start() < out.index('Deleted 1 malformed orphan node(s)'), out
        assert model.Expression.select().where(
            model.Expression.url == CORRUPT_URL).count() == 0
        assert model.TaggedContent.select().count() == 0

    def test_count_spans_every_chunk(self, fresh_db, script, monkeypatch, capsys):
        """The count reads the ids by chunks of `CHUNK`: every chunk counts,
        each once (one excerpt on the first orphan, two on the second)."""
        model = fresh_db['model']
        orphan = _orphan_with_tagged_content(model)
        second = model.Expression.create(land=orphan.land, domain=orphan.domain,
                                         url=CORRUPT_URL + '2', depth=1)
        tag = model.Tag.get(model.Tag.land == orphan.land)
        for text in ('y', 'z'):
            model.TaggedContent.create(tag=tag, expression=second, text=text,
                                       from_char=0, to_char=1)
        monkeypatch.setattr(script, 'CHUNK', 1)
        monkeypatch.setattr(sys, 'argv', ['prune_malformed_links.py', '--land=prune'])

        assert script.main() == 0

        out = capsys.readouterr().out
        assert '2 malformed orphan node(s) matched' in out, out
        assert re.search(r'\b3 tagged content\(s\)', out), out

    @pytest.mark.sqlite_only
    def test_db_option_targets_the_given_file(self, fresh_db, script, tmp_path, monkeypatch):
        """Same land name in both files: only the one named by --db is pruned."""
        model, controller, core = fresh_db['model'], fresh_db['controller'], fresh_db['core']
        default = model.DB.database
        _orphan_with_tagged_content(model)
        other = tmp_path / 'other.db'
        try:
            _bind(model, other)
            assert controller.DbController.setup(core.Namespace()) == 1
            _orphan_with_tagged_content(model)
            _bind(model, default)
            monkeypatch.setattr(sys, 'argv', ['prune_malformed_links.py', '--db', str(other),
                                              '--land=prune', '--apply'])

            assert script.main() == 0

            _bind(model, other)
            assert model.Expression.select().where(
                model.Expression.url == CORRUPT_URL).count() == 0
            _bind(model, default)
            assert model.Expression.select().where(
                model.Expression.url == CORRUPT_URL).count() == 1
        finally:
            _bind(model, default)

    def test_db_option_refuses_a_missing_file(self, fresh_db, script, tmp_path, monkeypatch):
        missing = tmp_path / 'missing.db'
        monkeypatch.setattr(sys, 'argv', ['prune_malformed_links.py', '--db', str(missing),
                                          '--land=prune'])
        default = fresh_db['model'].DB.database
        try:
            with pytest.raises(SystemExit) as exc:
                script.main()
        finally:
            _bind(fresh_db['model'], default)

        assert exc.value.code not in (0, None)
        assert 'file not found' in str(exc.value.code), exc.value.code
        assert not missing.exists()


@pytest.mark.skipif(shutil.which('bash') is None, reason='the shell scripts need bash')
class TestDockerComposeSetup:
    """`scripts/docker-compose-setup.sh` reads `.env` as data.

    It ran the file: a value between `$(` and `)` was a command, and a path
    with a space ended the script.
    """

    @staticmethod
    def _setup(folder, env_text, home=None, shell='./shell'):
        """Run the script in `folder`, `.env` kept, with a `docker` that
        records its arguments and the data folder it is given."""
        fakebin, log = folder / 'fakebin', folder / 'docker.log'
        fakebin.mkdir()
        for name, body in (('docker', 'echo "$HOST_DATA_DIR|$*" >> "%s"' % log), ('sleep', ':')):
            (fakebin / name).write_text('#!/bin/sh\n%s\n' % body, encoding='utf-8')
            (fakebin / name).chmod(0o755)
        (folder / '.env').write_bytes(env_text.encode('utf-8'))
        env = dict(os.environ, PATH=str(fakebin) + os.pathsep + os.environ['PATH'],
                   HOST_DATA_DIR=shell, HOME=str(home or folder))
        result = subprocess.run(['bash', str(SCRIPTS / 'docker-compose-setup.sh')], cwd=folder,
                                capture_output=True, text=True, env=env, timeout=120, input='n\n')
        calls = [line.split('|', 1) for line in log.read_text(encoding='utf-8').splitlines()]
        return result, calls

    @pytest.mark.parametrize('line, expected', [
        ('HOST_DATA_DIR=./corpus', './corpus'),
        ('HOST_DATA_DIR=./my corpus', './my corpus'),
        ('HOST_DATA_DIR="./my corpus"  # on the disk', './my corpus'),
        ("export HOST_DATA_DIR='./corpus # 2'", './corpus # 2'),
        ('HOST_DATA_DIR = ./corpus   # on the disk\r', './corpus'),
        ('HOST_DATA_DIR=./first\nHOST_DATA_DIR=./corpus#2', './corpus#2'),
        ('HOST_DATA_DIR=./`touch run`', './`touch run`'),
        ('HOST_DATA_DIR=', './data'),
        ('#HOST_DATA_DIR=./other\nMY_HOST_DATA_DIR=./other', './shell'),
        ('HOST_DATA_DIR: ./corpus', './corpus'),
        ('HOST_DATA_DIR: "./my corpus"  # on the disk', './my corpus'),
        ('HOST_DATA_DIR=./first\nHOST_DATA_DIR : ./corpus', './corpus'),
        ("HOST_DATA_DIR='./prix$5'", './prix$5'),
        ('HOST_DATA_DIR="./corpus"  # not $HOME', './corpus'),
        ('NOTE="two lines\nHOST_DATA_DIR=./other\n"', './shell'),
        ("NOTE: 'two lines\nHOST_DATA_DIR: ./other\n'\nHOST_DATA_DIR: ./corpus", './corpus'),
        ('NOTE=it\'s\nNOTE="a \\" b"\nHOST_DATA_DIR=./corpus', './corpus'),
        ('NOTE="ends with \\\\"\nHOST_DATA_DIR=./corpus', './corpus'),
    ])
    def test_the_data_folder_is_the_one_compose_mounts(self, tmp_path, line, expected):
        result, calls = self._setup(tmp_path, 'TZ=UTC\n%s' % line)

        assert result.returncode == 0, result.stdout + result.stderr
        assert (tmp_path / expected).is_dir()
        started = [folder for folder, command in calls if command == 'compose up -d --build']
        assert started == [expected]
        assert not (tmp_path / 'run').exists()

    @pytest.mark.parametrize('locale', ['C', 'en_US.UTF-8'])
    @pytest.mark.parametrize('line', ['HOST_DATA_DIR=./corpus', 'HOST_DATA_DIR: ./corpus\r'])
    def test_a_file_saved_with_a_byte_order_mark(self, tmp_path, monkeypatch, line, locale):
        monkeypatch.setenv('LC_ALL', locale)

        result, calls = self._setup(tmp_path, '\ufeff%s\n' % line)

        assert result.returncode == 0, result.stdout + result.stderr
        assert ['./corpus', 'compose up -d --build'] in calls

    def test_the_default_folder(self, tmp_path):
        result, calls = self._setup(tmp_path, 'TZ=UTC\n', shell='')

        assert result.returncode == 0, result.stdout + result.stderr
        assert (tmp_path / 'data').is_dir()
        assert ['./data', 'compose up -d --build'] in calls

    def test_a_folder_of_the_home_directory(self, tmp_path):
        home = tmp_path / 'home'
        home.mkdir()

        result, _ = self._setup(tmp_path, 'HOST_DATA_DIR=~/corpus\n', home)

        assert result.returncode == 0, result.stdout + result.stderr
        assert (home / 'corpus').is_dir()

    def test_no_line_of_the_file_is_run(self, tmp_path):
        result, calls = self._setup(
            tmp_path, 'MWI_OPENROUTER_API_KEY=$(touch run1)\nTZ=`touch run2`\n'
                      'MWI_EMBED_MODEL=a; touch run3\ntouch run4\nHOST_DATA_DIR=./corpus\n')

        assert result.returncode == 0, result.stdout + result.stderr
        assert (tmp_path / 'corpus').is_dir()
        assert not list(tmp_path.glob('run*'))

    @pytest.mark.parametrize('value', [
        '$(touch run)', '"$(touch run)"', '${HOME}/corpus', '$X',
        '"./a\\"b"', '"C:\\temp"', '"./two\nlines"', "'./not closed"])
    def test_a_folder_that_is_not_plainly_written_is_refused(self, tmp_path, value):
        """The script would look for the database in another folder than the
        one Compose mounts, and create one over it."""
        result, calls = self._setup(tmp_path, 'HOST_DATA_DIR=%s\n' % value)

        assert result.returncode != 0
        assert 'HOST_DATA_DIR' in result.stdout, result.stdout
        assert not [command for _, command in calls if command.startswith('compose up')]
        assert not (tmp_path / 'run').exists()

    def test_a_database_already_there_is_migrated(self, tmp_path):
        folder = tmp_path / 'my corpus'
        folder.mkdir()
        con = sqlite3.connect(str(folder / 'mwi.db'))
        con.execute('CREATE TABLE land (id INTEGER PRIMARY KEY)')
        con.commit()
        con.close()

        result, calls = self._setup(tmp_path, 'HOST_DATA_DIR=%s\n' % folder)

        assert result.returncode == 0, result.stdout + result.stderr
        commands = [command for _, command in calls]
        assert 'compose exec mwi python mywi.py db migrate' in commands
        assert 'compose exec mwi python mywi.py db setup' not in commands


class TestReconstructDomains:
    """`scripts/reconstruct_domains.py` opens the database of the engine or none.

    A mistyped `--db` created an empty file under that name, and a file of
    another application ended in a traceback.
    """

    @pytest.fixture()
    def run(self, fresh_db, monkeypatch):
        """Run the script on a file, then give its database back to the tests."""
        default = fresh_db['model'].DB.database
        script = _load_script('reconstruct_domains.py')

        def _run(db_path, *options):
            monkeypatch.setattr(sys, 'argv', ['reconstruct_domains.py', '--name', 'domains',
                                              '--db', str(db_path), *options])
            with pytest.raises(SystemExit) as exc:
                script.main()
            return exc.value.code

        yield _run
        _bind(fresh_db['model'], default)

    def test_a_missing_file_is_refused_and_not_created(self, run, tmp_path):
        missing = tmp_path / 'typo.db'

        code = run(missing)

        assert 'file not found' in str(code)
        assert not missing.exists()

    @pytest.mark.parametrize('content', ['tables of another application', 'no table', 'text'])
    def test_a_file_that_is_not_a_database_of_the_engine_is_left_as_it_is(
            self, run, tmp_path, capsys, content):
        other = tmp_path / 'admin.db'
        if content == 'text':
            other.write_bytes(b'a file that is not a database\n' * 40)
        else:
            con = sqlite3.connect(str(other))
            con.execute('PRAGMA user_version = 3')
            if content != 'no table':
                con.execute('CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)')
            con.commit()
            con.close()
        before = other.read_bytes()

        code = run(other, '--apply')

        assert code == 1
        assert '[schema] %s' % other in capsys.readouterr().out
        assert other.read_bytes() == before
        assert [p.name for p in tmp_path.glob('admin.db*')] == ['admin.db']

    def test_a_database_of_the_engine_is_read_then_corrected(self, fresh_db, run):
        model = fresh_db['model']
        land = model.Land.create(name='domains', description='d')
        wrong = model.Domain.create(name='wrong.test')
        page = model.Expression.create(land=land, domain=wrong, depth=0,
                                       url='https://right.test/a')
        path = model.DB.database

        assert run(path) == 0
        assert model.Expression.get_by_id(page.id).domain.name == 'wrong.test'
        assert run(path, '--apply') == 0
        assert model.Expression.get_by_id(page.id).domain.name == 'right.test'


needs_sqlite3 = pytest.mark.skipif(shutil.which('sqlite3') is None,
                                   reason='the recovery script needs the sqlite3 shell')


@pytest.mark.skipif(shutil.which('bash') is None, reason='the shell scripts need bash')
class TestShellScripts:
    """`sqlite_recover.sh` backs up through SQLite; `crawl_robuste.sh` names its land.

    The recovery script copied the database and its `-wal` and `-shm` files
    one by one, which does not make a consistent copy of a live WAL
    database. The crawl loop had a land and a number of rounds written in.
    """

    @staticmethod
    def _bash(tmp_path, script, args, fakes=()):
        """Run a script of `scripts/` by bash, with logging fakes first on the PATH."""
        fakebin = tmp_path / 'bin'
        fakebin.mkdir(exist_ok=True)
        log = tmp_path / 'calls.log'
        for name in fakes:
            body = '#!/bin/sh\necho "$*" >> "%s"\nexit 0\n' % log if name != 'sleep' \
                else '#!/bin/sh\nexit 0\n'
            (fakebin / name).write_text(body, encoding='utf-8')
            (fakebin / name).chmod(0o755)
        env = dict(os.environ, PATH=str(fakebin) + os.pathsep + os.environ.get('PATH', ''))
        result = subprocess.run(['bash', str(SCRIPTS / script), *args], cwd=tmp_path,
                                capture_output=True, text=True, env=env, timeout=120,
                                stdin=subprocess.DEVNULL)
        calls = log.read_text(encoding='utf-8').splitlines() if log.exists() else []
        return result, calls

    @staticmethod
    def _backups(tmp_path):
        return sorted((tmp_path / 'out').glob('sqlite_repair_*/backup/*'))

    @needs_sqlite3
    def test_recover_backs_up_through_sqlite(self, tmp_path):
        """A WAL database still open elsewhere: one consistent file, WAL rows in."""
        source = tmp_path / 'mwi.db'
        con = sqlite3.connect(str(source))
        con.execute('PRAGMA journal_mode=wal')
        con.execute('PRAGMA wal_autocheckpoint=0')
        con.execute('CREATE TABLE land (id INTEGER PRIMARY KEY, name TEXT)')
        con.executemany('INSERT INTO land (name) VALUES (?)', [('l%d' % i,) for i in range(50)])
        con.commit()
        try:
            assert (tmp_path / 'mwi.db-wal').exists(), 'the rows must still sit in the WAL'
            result, _ = self._bash(tmp_path, 'sqlite_recover.sh',
                                   [str(source), str(tmp_path / 'out' / 'repaired.db')])
        finally:
            con.close()

        assert result.returncode == 0, result.stdout + result.stderr
        backups = self._backups(tmp_path)
        assert [p.name for p in backups] == ['mwi.db'], backups
        check = sqlite3.connect(str(backups[0]))
        try:
            assert check.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert check.execute('SELECT count(*) FROM land').fetchone()[0] == 50
        finally:
            check.close()

    @needs_sqlite3
    def test_recover_falls_back_on_an_unreadable_file(self, tmp_path):
        """`.backup` cannot read it: the bytes are copied as they are, and it is said."""
        source = tmp_path / 'mwi.db'
        junk = b'a file that is not a database\n' * 8
        source.write_bytes(junk)

        result, _ = self._bash(tmp_path, 'sqlite_recover.sh',
                               [str(source), str(tmp_path / 'out' / 'repaired.db')])

        backups = self._backups(tmp_path)
        assert [p.name for p in backups] == ['mwi.db'], backups
        assert backups[0].read_bytes() == junk
        assert '.backup failed' in result.stdout, result.stdout

    @needs_sqlite3
    def test_recover_refuses_a_missing_file(self, tmp_path):
        """Guard, green before and after: `sqlite3` would create the file it backs up."""
        missing = tmp_path / 'typo.db'

        result, _ = self._bash(tmp_path, 'sqlite_recover.sh',
                               [str(missing), str(tmp_path / 'out' / 'repaired.db')])

        assert result.returncode != 0
        assert not missing.exists()

    @pytest.mark.parametrize('args', [[], ['climat', 'many']],
                             ids=['no land name', 'rounds not a number'])
    def test_crawl_loop_requires_a_land_name(self, tmp_path, args):
        result, calls = self._bash(tmp_path, 'crawl_robuste.sh', args,
                                   fakes=('python', 'sleep'))

        assert result.returncode != 0
        assert 'Usage' in result.stderr, result.stderr
        assert calls == [], 'python was called: %s' % calls[:3]

    def test_crawl_loop_runs_the_given_land(self, tmp_path):
        result, calls = self._bash(tmp_path, 'crawl_robuste.sh', ['climat', '2'],
                                   fakes=('python', 'sleep'))

        assert result.returncode == 0, result.stderr
        assert calls == ['mywi.py land crawl --name=climat --depth=0 --limit=100'] * 2

    def test_no_script_recommends_a_plain_copy(self):
        """A plain `cp` of a WAL database can miss committed rows: none is advised."""
        plain_copy = re.compile(r'\bcp\s+(?:-\S+\s+)*["\']?(?:\./)?data/mwi\.db\b')
        advising = sorted(
            '%s:%d' % (path.relative_to(REPO_ROOT), n)
            for path in SCRIPTS.rglob('*') if path.is_file() and path.suffix in ('.py', '.sh')
            for n, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
            if plain_copy.search(line))
        assert not advising, 'a plain copy is advised at %s' % advising
