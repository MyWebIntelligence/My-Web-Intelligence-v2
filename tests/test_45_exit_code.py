"""A09 - the process exit code reflects the outcome (decisions D-13/D-17).

Every controller already returned 1 (success) / 0 (business failure), but
`cli.command_run` and `cli.command_input` dropped that value and `mywi.py` had
no `sys.exit`. So `mywi.py land list --name=does-not-exist` printed
"No land created" and exited 0, and a refused destructive confirmation exited 0
too. Anything chaining commands with `&&` kept going as if the step had worked.

D-13: a refused confirmation exits 1, like a business failure — the chain stops
there, on a corpus left intact. No third code (YAGNI).

D-17: no prior inventory of the n8n scenarios, cron jobs and shell wrappers
that drive mywi.py. The consequence is accepted and written at the top of the
changelog: a chain that used to ignore failures will now stop.

Mapping pinned here: 0 success, 1 business failure / cancelled confirmation /
closed stdin / unhandled exception / `--db` not found, 2 usage error, from
argparse or from the engine (`core.UsageError`).
"""

import os
import re
import shutil
import sqlite3
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAS_SETTINGS = os.path.exists(os.path.join(REPO_ROOT, 'settings.py'))


def _run_mywi(argv, db_path, stdin=None):
    """Run mywi.py in a subprocess against an isolated database (~1.5 s)."""
    return subprocess.run(
        [sys.executable, 'mywi.py'] + argv + ['--db', str(db_path)],
        cwd=REPO_ROOT, input=stdin, capture_output=True, text=True)


class TestControllerReturnValueReachesTheCaller:

    @pytest.mark.parametrize('name,expected', [
        pytest.param('a09_ok', 1, id="success"),
        pytest.param(None, 0, id="business_failure"),
    ])
    def test_command_run_returns_the_controller_code(self, fresh_db, name,
                                                     expected):
        cli = fresh_db["cli"]
        if name:
            fresh_db["controller"].LandController.create(
                fresh_db["core"].Namespace(name=name, desc="d", lang=["fr"]))
            args = {'object': 'land', 'verb': 'list', 'name': name}
        else:
            args = {'object': 'land', 'verb': 'list', 'name': 'nope_a09'}

        assert cli.command_run(args) == expected

    def test_command_input_returns_the_controller_code(self, fresh_db,
                                                       monkeypatch):
        cli = fresh_db["cli"]
        monkeypatch.setattr(sys, "argv",
                            ["mywi.py", "land", "list", "--name=nope_a09"])

        assert cli.command_input() == 0

    @pytest.mark.parametrize('result,exit_code', [
        pytest.param(1, 0, id="success_exits_zero"),
        pytest.param(0, 1, id="failure_exits_one"),
        pytest.param(None, 1, id="none_is_treated_as_failure"),
    ])
    def test_main_maps_the_code_fail_safe(self, monkeypatch, result,
                                          exit_code):
        """Anything that is not an explicit 1 is a failure (fail-safe)."""
        import mywi
        from mwi import cli
        monkeypatch.setattr(cli, "command_input", lambda: result)

        assert mywi.main() == exit_code


class TestOutcomeDecidesTheCode:
    """The code says whether the work was done, not whether the controller
    reached its end: nothing to do is a success, an export without a record
    and a run where every attempted unit failed are failures."""

    def test_land_list_on_an_empty_base_is_a_success(self, fresh_db, capsys):
        controller, core = fresh_db["controller"], fresh_db["core"]

        ret = controller.LandController.list(core.Namespace(name=None))

        assert ret == 1
        assert 'No land created' in capsys.readouterr().out

    def test_land_export_without_record_is_a_failure(self, populated_land,
                                                     capsys):
        controller, core = populated_land["controller"], populated_land["core"]

        ret = controller.LandController.export(core.Namespace(
            name=populated_land["name"], type="pagecsv", minrel=100))

        assert ret == 0
        assert 'No records to export' in capsys.readouterr().out

    def test_tag_export_without_row_is_a_failure(self, fresh_db, capsys):
        controller, core = fresh_db["controller"], fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="a09_untagged", desc="d", lang=["fr"]))

        ret = controller.TagController.export(core.Namespace(
            name="a09_untagged", type="content", minrel=None))

        out = capsys.readouterr().out
        assert ret == 0
        assert 'No records to export' in out
        assert 'Tagged content: 0 exported, 0 left out by --minrel=1' in out

    @staticmethod
    def _crawl_returning(fresh_db, monkeypatch, counts):
        controller, core = fresh_db["controller"], fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="a09_crawl", desc="d", lang=["fr"]))

        async def crawl_land(land, limit, http, depth, **kwargs):
            return counts

        monkeypatch.setattr(core, "crawl_land", crawl_land)
        return controller.LandController.crawl(
            core.Namespace(name="a09_crawl", limit=0, http=None, depth=None))

    def test_crawl_with_only_errors_is_a_failure(self, fresh_db, monkeypatch,
                                                 capsys):
        ret = self._crawl_returning(fresh_db, monkeypatch, (0, 3))

        assert ret == 0
        assert '0 expressions processed (3 errors)' in capsys.readouterr().out

    def test_readable_with_only_errors_is_a_failure(self, fresh_db,
                                                    monkeypatch):
        controller, core = fresh_db["controller"], fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="a09_readable", desc="d", lang=["fr"]))

        async def run_readable_pipeline(land, limit, depth, merge, llm,
                                        **kwargs):
            return 0, 3

        from mwi import readable_pipeline
        monkeypatch.setattr(readable_pipeline, "run_readable_pipeline",
                            run_readable_pipeline)

        ret = controller.LandController.readable(core.Namespace(
            name="a09_readable", limit=None, depth=None, merge="smart_merge",
            llm="false"))

        assert ret == 0

    def test_consolidate_with_only_errors_is_a_failure(self, fresh_db,
                                                       monkeypatch):
        controller, core = fresh_db["controller"], fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="a09_consolidate", desc="d", lang=["fr"]))

        async def consolidate_land(land, *args, **kwargs):
            return 0, 3

        monkeypatch.setattr(core, "consolidate_land", consolidate_land)

        ret = controller.LandController.consolidate(core.Namespace(
            name="a09_consolidate", limit=0, depth=None, minrel=0))

        assert ret == 0

    def test_fix_archive_domains_with_only_errors_is_a_failure(self, fresh_db,
                                                               capsys):
        """Three archived pages with no original URL to extract: three
        errors, nothing updated."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_archive", desc="d", lang=["fr"]))
        land = m.Land.get(m.Land.name == "a09_archive")
        domain = m.Domain.create(name="web.archive.org")
        for i in range(3):
            m.Expression.create(land=land, domain=domain,
                                url="https://web.archive.org/web/%d/" % i)

        ret = controller.DbController.fix_archive_domains(
            core.Namespace(dryrun=False, limit=None))

        out = capsys.readouterr().out
        assert ret == 0
        assert 'Updated: 0' in out and 'Errors: 3' in out

    def test_normalize_with_only_errors_is_a_failure(self, fresh_db,
                                                     monkeypatch):
        controller, core = fresh_db["controller"], fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="a09_normalize", desc="d", lang=["fr"]))
        from mwi import normalize_pipeline
        totals = dict.fromkeys(
            ('renamed', 'promoted', 'merged', 'collision_groups',
             'remapped_in', 'dropped_in', 'remapped_out', 'dropped_out',
             'media_lost', 'paragraphs_lost', 'tagged_lost', 'backfilled',
             'skipped', 'lock_errors', 'annotated_kept'), 0)
        totals['skipped'] = 3
        monkeypatch.setattr(normalize_pipeline, "normalize_land",
                            lambda land, **kwargs: totals)

        ret = controller.LandController.normalize(
            core.Namespace(name="a09_normalize"))

        assert ret == 0

    def test_addurl_with_no_url_added_is_a_failure(self, fresh_db, capsys):
        """A PDF is not crawlable: the one URL given is not added."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_addurl", desc="d", lang=["fr"]))

        ret = controller.LandController.addurl(core.Namespace(
            land="a09_addurl", urls="https://a.example/report.pdf", path=None))

        assert ret == 0
        assert '0 URLs created in land a09_addurl' in capsys.readouterr().out
        assert m.Expression.select().count() == 0

    def test_addurl_file_of_blank_lines_is_nothing_to_do(self, fresh_db,
                                                         tmp_path, capsys):
        """A blank line of the file is not a URL given: no URL, no failure."""
        controller, core = fresh_db["controller"], fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="a09_blank", desc="d", lang=["fr"]))
        path = tmp_path / "urls.txt"
        path.write_text("\n  \n", encoding="utf-8")

        ret = controller.LandController.addurl(core.Namespace(
            land="a09_blank", urls=None, path=str(path)))

        assert ret == 1
        assert '0 URLs created in land a09_blank' in capsys.readouterr().out

    def test_partial_failure_stays_a_success(self, fresh_db, monkeypatch,
                                             capsys):
        ret = self._crawl_returning(fresh_db, monkeypatch, (2, 1))

        assert ret == 1
        assert '2 expressions processed (1 errors)' in capsys.readouterr().out

    def test_nothing_to_do_stays_a_success(self, fresh_db, monkeypatch):
        """No unit attempted, no error: nothing to do is not a failure."""
        assert self._crawl_returning(fresh_db, monkeypatch, (0, 0)) == 1


class TestDbSetupRefusal:

    def test_db_setup_returns_zero_when_confirmation_refused(self, fresh_db,
                                                             monkeypatch,
                                                             capsys):
        """DbController.setup was the one target falling through to None."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_keep", desc="d", lang=["fr"]))
        monkeypatch.setattr(controller.core, "confirm", lambda msg: False,
                            raising=True)

        ret = controller.DbController.setup(core.Namespace())

        assert ret == 0
        assert 'Aborted' in capsys.readouterr().out
        assert m.Land.get_or_none(m.Land.name == "a09_keep") is not None

    def test_prompt_names_the_database_and_the_losses(self, fresh_db,
                                                      monkeypatch):
        """The prompt said "existing data will be lost" without naming the
        file: with `--db` or a data folder set elsewhere, nothing on the
        screen told which database, and how much of a corpus, would go."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="setup_keep", desc="d", lang=["fr"]))
        land = m.Land.get(m.Land.name == "setup_keep")
        domain = m.Domain.create(name="setup.example")
        pages = [m.Expression.create(land=land, domain=domain, depth=0,
                                     url="https://setup.example/%d" % i)
                 for i in range(2)]
        tag = m.Tag.create(land=land, name="Topic", parent=None, sorting=1,
                           color="#000000")
        # Three excerpts on two pages under one tag: no other count is 3.
        for page in (pages[0], pages[0], pages[1]):
            m.TaggedContent.create(tag=tag, expression=page, text="snippet",
                                   from_char=0, to_char=7)
        prompts = []
        monkeypatch.setattr(controller.core, "confirm",
                            lambda msg: prompts.append(msg) or False,
                            raising=True)

        ret = controller.DbController.setup(core.Namespace())

        assert ret == 0
        assert len(prompts) == 1
        assert os.path.abspath(m.DB.database) in prompts[0]
        assert ("1 land(s), 2 expression(s) and 3 tagged content(s)"
                in prompts[0])
        assert m.Land.select().count() == 1

    def test_prompt_resolves_a_relative_database_path(self, fresh_db,
                                                      monkeypatch):
        """The default database path is relative (`data/mwi.db`): the
        prompt gives it resolved, so that it names the file wherever the
        command runs."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        path = m.DB.database
        monkeypatch.chdir(os.path.dirname(path))
        m.DB.close()
        m.DB.init(os.path.basename(path), pragmas=m.SQLITE_PRAGMAS)
        prompts = []
        monkeypatch.setattr(controller.core, "confirm",
                            lambda msg: prompts.append(msg) or False,
                            raising=True)
        try:
            ret = controller.DbController.setup(core.Namespace())
        finally:
            m.DB.close()
            m.DB.init(path, pragmas=m.SQLITE_PRAGMAS)

        assert ret == 0
        assert len(prompts) == 1
        assert ("every table of %s is dropped"
                % os.path.join(os.getcwd(), os.path.basename(path))
                in prompts[0]), prompts[0]


@pytest.mark.skipif(not HAS_SETTINGS,
                    reason="settings.py is not versioned; subprocess run needs it")
class TestRealProcessExitCodes:
    """End to end, in a real subprocess: this is what a shell actually sees."""

    def test_success_exits_zero(self, fresh_db):
        controller, core = fresh_db["controller"], fresh_db["core"]
        controller.LandController.create(
            core.Namespace(name="a09_success_land", desc="d", lang=["fr"]))
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'list', '--name=a09_success_land'], db_path)

        assert proc.returncode == 0, proc.stderr
        assert 'a09_success_land' in proc.stdout
        assert 'Traceback' not in proc.stderr

    def test_business_failure_exits_one(self, fresh_db):
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'list', '--name=a09_absent'], db_path)

        assert proc.returncode == 1
        assert 'No land created' in proc.stdout
        assert 'Traceback' not in proc.stderr

    def test_duplicate_land_exits_one_without_a_traceback(self, fresh_db):
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_twice", desc="d", lang=["fr"]))
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'create', '--name=a09_twice', '--desc=e'],
                         db_path)

        assert proc.returncode == 1
        assert 'Land "a09_twice" already exists' in proc.stdout
        assert 'Traceback' not in proc.stderr
        assert m.Land.select().where(m.Land.name == "a09_twice").count() == 1

    def test_cancelled_confirmation_exits_one_and_keeps_the_land(self,
                                                                 fresh_db):
        """D-13: answering 'n' must stop an `&&` chain, corpus untouched."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_cancel", desc="d", lang=["fr"]))
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'delete', '--name=a09_cancel'], db_path,
                         stdin='n\n')

        assert proc.returncode == 1
        assert 'Traceback' not in proc.stderr
        assert m.Land.get_or_none(m.Land.name == "a09_cancel") is not None

    def test_closed_stdin_aborts_without_a_traceback(self, fresh_db):
        """The pilot closes stdin when it does not confirm: no answer is a
        refusal, said in one line, not an EOFError traceback."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_no_input", desc="d", lang=["fr"]))
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'delete', '--name=a09_no_input'], db_path,
                         stdin='')

        assert proc.returncode == 1
        assert 'Aborted (no input)' in proc.stdout.splitlines()
        assert 'Traceback' not in proc.stderr
        assert m.Land.get_or_none(m.Land.name == "a09_no_input") is not None

    def test_forced_delete_reads_no_stdin(self, fresh_db):
        """--force: the pilot no longer writes on stdin to delete a land."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_forced", desc="d", lang=["fr"]))
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'delete', '--name=a09_forced', '--force'],
                         db_path, stdin='')

        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert 'Land a09_forced deleted' in proc.stdout.splitlines()
        assert 'Aborted' not in proc.stdout
        assert 'Traceback' not in proc.stderr
        assert m.Land.get_or_none(m.Land.name == "a09_forced") is None

    def test_lagging_database_exits_one(self, fresh_db):
        """A database behind the code is refused before the command runs:
        one line that names `db migrate`, no traceback."""
        m, controller, core = (fresh_db["model"], fresh_db["controller"],
                               fresh_db["core"])
        controller.LandController.create(
            core.Namespace(name="a09_lagging", desc="d", lang=["fr"]))
        m.DB.execute_sql(
            "DELETE FROM schema_migrations WHERE version ="
            " (SELECT MAX(version) FROM schema_migrations)")
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'list', '--name=a09_lagging'], db_path)

        assert proc.returncode == 1, proc.stdout
        assert '1 migration(s) pending' in proc.stdout
        assert 'db migrate' in proc.stdout
        assert 'a09_lagging' not in proc.stdout
        assert 'Traceback' not in proc.stderr

    @pytest.mark.parametrize('kind,said', [
        pytest.param('empty file', 'db setup', id="empty file"),
        pytest.param('other schema', 'not a MyWebIntelligence database',
                     id="other schema"),
        pytest.param('not sqlite', 'cannot read', id="not sqlite"),
    ])
    def test_migrate_without_a_schema_exits_one(self, fresh_db, kind, said):
        """`db migrate` brings a MyWI database to its level: on a file
        without the schema it ended on a peewee traceback (`no such table:
        media`, migration 001). One line that names `db setup` (or says that
        SQLite cannot read the file, or that `--db` names the database of
        another program), code 1, no traceback, and the file left as it was."""
        db_path = os.path.join(str(fresh_db["data_dir"]), "blank.db")
        if kind == 'empty file':
            open(db_path, 'wb').close()
        elif kind == 'not sqlite':
            with open(db_path, 'wb') as handle:
                handle.write(b'not a database\n' * 8)
        else:
            con = sqlite3.connect(db_path)
            con.execute("CREATE TABLE other (id INTEGER PRIMARY KEY)")
            con.commit()
            con.close()
        with open(db_path, 'rb') as handle:
            before = handle.read()

        proc = _run_mywi(['db', 'migrate'], db_path)

        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert 'Traceback' not in proc.stderr, proc.stderr
        assert said in proc.stdout + proc.stderr, proc.stdout
        with open(db_path, 'rb') as handle:
            assert handle.read() == before

    def test_migrate_on_a_hot_journal_says_what_to_do(self, fresh_db):
        """A rollback-journal database left with its journal by an
        interrupted transaction, as a crash leaves it: the read-only read
        refuses to roll the journal back. `db migrate` says what to do, as
        the schema level check of the other commands does, exits 1 and
        leaves both files as they were."""
        folder = str(fresh_db["data_dir"])
        source = os.path.join(folder, "writer.db")
        db_path = os.path.join(folder, "crashed.db")
        writer = sqlite3.connect(source, isolation_level=None)
        try:
            writer.execute("PRAGMA journal_mode=delete")
            # A small cache makes the transaction write pages to the main
            # file before it commits, which turns its journal hot.
            writer.execute("PRAGMA cache_size=5")
            writer.execute("CREATE TABLE land (id INTEGER PRIMARY KEY, b BLOB)")
            writer.executemany("INSERT INTO land (b) VALUES (randomblob(3000))",
                               [()] * 200)
            writer.execute("BEGIN")
            writer.execute("UPDATE land SET b = randomblob(3000)")
            shutil.copy2(source, db_path)
            shutil.copy2(source + '-journal', db_path + '-journal')
            writer.execute("ROLLBACK")
        finally:
            writer.close()

        def files():
            with open(db_path, 'rb') as main, open(db_path + '-journal', 'rb') as journal:
                return main.read(), journal.read()

        before = files()
        assert before[1]

        proc = _run_mywi(['db', 'migrate'], db_path)

        assert proc.returncode == 1, proc.stdout + proc.stderr
        assert 'Traceback' not in proc.stderr, proc.stderr
        assert ('an interrupted transaction left %s-journal' % db_path
                in proc.stdout), proc.stdout
        assert 'PRAGMA quick_check' in proc.stdout, proc.stdout
        assert files() == before

    def test_argparse_usage_error_still_exits_two(self, fresh_db):
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(['land', 'list', '--not-an-option'], db_path)

        assert proc.returncode == 2

    @pytest.mark.parametrize('argv,message', [
        pytest.param(['nope', 'list'], 'Invalid object nope',
                     id="usage_object"),
        pytest.param(['land', 'nope'],
                     'Invalid action call nope on object land',
                     id="usage_verb"),
        pytest.param(['land', 'llm'],
                     "Missing sub-verb for nested command"
                     " (e.g. 'land llm validate')",
                     id="usage_subverb"),
        pytest.param(['land', 'create', '--desc=d'],
                     'Argument "name" is required', id="usage_argument"),
    ])
    def test_engine_usage_error_exits_two(self, fresh_db, argv, message):
        """The engine's own usage errors join argparse's code: one line on
        stderr, the engine's message, and no traceback."""
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        proc = _run_mywi(argv, db_path)

        assert proc.returncode == 2
        assert proc.stderr.splitlines() == [message]

    def test_near_miss_of_version_is_a_usage_error(self, fresh_db):
        """Only the exact token `--version` is answered ahead of argparse."""
        db_path = os.path.join(str(fresh_db["data_dir"]), "mwi.db")

        # Behind a complete command, so that the usage error is about the
        # token and not about a missing object and verb.
        for token in ('--versions', '--version=1', '-V'):
            proc = _run_mywi(['land', 'list', token], db_path)

            assert proc.returncode == 2, token
            assert 'unrecognized arguments: %s' % token in proc.stderr, token
            assert not [line for line in proc.stdout.splitlines()
                        if line.startswith('mywebintelligence')], token

    def test_help_names_the_seven_dispatch_objects(self):
        """The help of `object` lists the keys of the dispatch, and no other.

        It said `[db, land, request]`: `request` is no object, and five of
        the seven were missing. `settings` made them eight (`settings show`).
        """
        proc = subprocess.run([sys.executable, 'mywi.py', '--help'], cwd=REPO_ROOT,
                              capture_output=True, text=True)

        assert proc.returncode == 0, proc.stderr
        listed = re.search(r'Object to interact with \[([^\]]*)\]', ' '.join(proc.stdout.split()))
        assert listed, proc.stdout
        assert [name.strip() for name in listed.group(1).split(',')] == [
            'db', 'domain', 'land', 'tag', 'embedding', 'heuristic', 'search',
            'settings']


# `mywi.main` run on a substitute `mwi.cli` whose command prints one line and
# leaves by `os._exit`, which flushes nothing: the line reaches the pipe only
# if every line is written out as soon as it is printed.
HARD_EXIT_SCRIPT = """
import os
import sys
import types

import mwi

cli = types.ModuleType('mwi.cli')


def command_input():
    print('line before a hard exit')
    os._exit(3)


cli.command_input = command_input
sys.modules['mwi.cli'] = cli
mwi.cli = cli

import mywi

sys.argv = ['mywi.py']
mywi.main()
"""


@pytest.mark.skipif(not HAS_SETTINGS,
                    reason="settings.py is not versioned; subprocess run needs it")
class TestStdoutIsLineBuffered:
    """Into a pipe, stdout is block buffered: what a command printed before a
    hard end (a killed job, `os._exit`) stayed in the buffer and never
    reached the pilot, which reads the pipe line by line."""

    def test_a_printed_line_survives_a_hard_exit(self):
        env = dict(os.environ)
        env.pop('PYTHONUNBUFFERED', None)

        proc = subprocess.run([sys.executable, '-c', HARD_EXIT_SCRIPT],
                              cwd=REPO_ROOT, env=env, capture_output=True,
                              text=True)

        assert proc.returncode == 3, proc.stderr
        assert 'line before a hard exit' in proc.stdout.splitlines()
