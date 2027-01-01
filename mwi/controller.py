"""
Application controller
"""
import asyncio
from typing import Any, Dict, List, Optional, Tuple
import csv
import os
import sqlite3
import sys
import unicodedata
from datetime import datetime

from peewee import JOIN, IntegrityError, OperationalError, fn
import aiohttp
import requests

import settings
from . import core
from . import local_network
from . import model
from . import trash
from .export import LinkProfileError, _link_profiles
from .redaction import redact_domain, redact_text, redact_url


# Most pages `land consolidate --ids` takes in one run (C4e, Z3): the
# targeted recomputation of the pages whose relevance is stale.
MAX_CONSOLIDATE_IDS = 500

# Longest name of a new land, the bound MyWebAPI puts on it.
MAX_LAND_NAME = 120


def _get_event_loop():
    """Return the current event loop, creating one if none is set.

    Since Python 3.12, `asyncio.get_event_loop()` raises RuntimeError when
    the policy has no current loop (e.g. after an `asyncio.run()` call
    elsewhere in the process). Controllers are synchronous entry points,
    so transparently provisioning a fresh loop is the correct behaviour.
    """
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError('event loop is closed')
        return loop
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


def _lock_errors_outcome(count: int) -> int:
    """Return the code of a command that counted `count` lock errors.

    A write lost to a lock held by another writer was skipped, not done: the
    command prints one line after its summary and fails (0), so a job that
    left work behind is not announced as a success. Without lock errors the
    command keeps its success code (1) and prints nothing more.
    """
    if count > 0:
        print('Lock errors (database is locked): %d' % count)
        return 0
    return 1


def _window_bound(day: Any) -> Any:
    """A `land urlist` window bound (a date, inclusive) as the midnight
    datetime stored in `searchquery.date_from` / `date_to`; None stays None."""
    if day is None:
        return None
    import datetime
    return datetime.datetime.combine(day, datetime.time.min)


def _nothing_succeeded(done: int, failed: int) -> bool:
    """Tell whether a command tried units of work and none succeeded.

    Such a command did no work and fails (0), after its unchanged summary.
    A partial failure (`done` above 0) keeps the success code, its errors
    counted in the summary; nothing to do (no unit tried) is a success.
    """
    return done == 0 and failed > 0


def _dry_run_asked(args: core.Namespace) -> bool:
    """Tell whether `--dry-run` carries any value but FALSE (C4f, Q11).

    A paid verb refuses every such value rather than run for real:
    `core.get_dryrun` reads only TRUE as a simulation, so `--dry-run=yes`
    would otherwise spend the quota the user meant to preview.
    """
    for name in ('dryrun', 'dry_run'):
        raw = getattr(args, name, None)
        if raw is None or raw is False:
            continue
        if isinstance(raw, str):
            return raw.strip().upper() != 'FALSE'
        return bool(raw)
    return False


def _land_name_refusal(name: str) -> Optional[str]:
    """Why a new land cannot take this name, or None when it can.

    The name goes into the names of the exported files and into messages of
    one line. Asked at creation only: a land already there keeps its name.
    """
    if not name.strip():
        return 'it is empty'
    if len(name) > MAX_LAND_NAME:
        return 'it is longer than %d characters' % MAX_LAND_NAME
    if name.startswith('.'):
        return 'it starts with a dot'
    if '/' in name or '\\' in name:
        return 'it holds a slash or a backslash'
    # Control characters, the two Unicode line breaks, and the bytes of the
    # command line that are not UTF-8.
    if any(unicodedata.category(char) in ('Cc', 'Zl', 'Zp', 'Cs') for char in name):
        return 'it holds a control character'
    return None


def _confirm_normalize(plan: Any) -> bool:
    """Ask at the terminal about the plan of `land normalize`."""
    lost = {key: sum(plan.losses[row[0]][key] for row in plan.to_merge)
            for key in ('media_lost', 'paragraphs_lost', 'embeddings_lost',
                        'similarities_lost')}
    if core.confirm("%d page(s) will be renamed, %d merged into another and deleted, "
                    "with %d media, %d paragraph(s), %d embedding(s) and %d "
                    "similarity(ies), type 'Y' to proceed : "
                    % (len(plan.to_rename), len(plan.to_merge), *lost.values())):
        return True
    print('Aborted')
    return False


def _normalized(row: Any) -> bool:
    """Tell whether a reviewed `land normalize` that was stopped had been saved.

    `row` is one line of its table (old_id, new_id, old_url, canonical_url):
    the run is one transaction, one change answers for all. Ctrl-C during the
    COMMIT is heard once it is made; just before, the transaction is still open.
    """
    if model.DB.connection().in_transaction:
        return False
    old_id, new_id, _old_url, canonical_url = row
    page = model.Expression.get_or_none(model.Expression.id == old_id)
    if old_id != new_id:
        return page is None     # Merged into another.
    return page is not None and page.url == canonical_url


def _cascades_missing() -> bool:
    """Tell, in one printed line, whether a delete of expressions can count
    on the cascades of the database file.

    Returns True when a key to `expression` does not cascade
    (`model.missing_cascades`), after naming the columns. The caller refuses
    a real run and lets a simulation continue: the line then stands as its
    warning.
    """
    missing = model.missing_cascades()
    if missing:
        print('[cascade] No ON DELETE CASCADE to expression on %s: a real '
              'run is refused, deleting an expression would leave orphan '
              'rows.' % ', '.join(missing))
    return bool(missing)


def _migration_module() -> Any:
    """Locate `migrate.py` and return it as a module, or None.

    Tries the packages 'migrations' and 'migration', then the files of
    'migrations', 'migration', '.migrations' and '.migration' at the root of
    the repository. The module is returned rather than its manager class:
    `db migrate` and `db setup` take `MigrationManager` from it, the schema
    level check takes `schema_status`.
    """
    migrate_module: Any = None
    # Try standard package imports first
    try:
        from migrations import migrate as _mm
        migrate_module = _mm
    except Exception:
        try:
            from migration import migrate as _mm2  # type: ignore
            migrate_module = _mm2
        except Exception:
            # Fallback to file-based dynamic import in common locations
            import importlib.util
            repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
            candidate_paths = [
                os.path.join(repo_root, 'migrations', 'migrate.py'),
                os.path.join(repo_root, 'migration', 'migrate.py'),
                os.path.join(repo_root, '.migrations', 'migrate.py'),
                os.path.join(repo_root, '.migration', 'migrate.py'),
            ]
            for module_path in candidate_paths:
                if os.path.exists(module_path):
                    spec = importlib.util.spec_from_file_location(
                        'mywi_migrations_migrate', module_path)
                    # Assert BEFORE module_from_spec, not after: the call
                    # itself is what needs a non-None spec.
                    assert spec is not None and spec.loader is not None
                    candidate = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(candidate)
                    if getattr(candidate, 'MigrationManager', None) is not None:
                        migrate_module = candidate
                        break
    return migrate_module


class DbController:
    """
    Db controller class
    """

    @staticmethod
    def migrate(args: core.Namespace):
        """Execute database migrations to update schema.

        Runs the pending migrations of the manager that `_migration_module`
        locates, then checks nine columns of expression, land and
        expressionlink and adds the missing ones.

        Args:
            args: Namespace object containing command-line arguments.

        Returns:
            int: 1 if migration completed successfully, 0 if migration manager
                could not be located, if the file has no MyWI schema or
                cannot be read, or if the column check failed.

        Notes:
            On a database that `db setup` has just built, every version is
            already recorded and no migration runs. A file without the
            `land` table (an empty file, another schema) is refused before
            the manager opens it, and left as it was: it needs `db setup`.
            So is a database left with a hot journal, on the instruction of
            the schema level check. A failure of the column check fails the
            command; a migration that raises is not caught. Rows of the 018
            tables whose page, land or query is gone are counted in a
            warning; the command still succeeds.
        """
        migrate_module = _migration_module()
        if migrate_module is None:
            print("[migrate] Error: unable to locate migration manager module")
            return 0
        # Read through the connection of `schema_status`, read-only: the
        # manager opens the engine connection and writes its history table.
        path = model.DB.database
        try:
            _, _, tables = migrate_module.schema_status()
        except sqlite3.Error as exc:
            journal = path + '-journal'
            if os.path.exists(journal) and os.path.getsize(journal) > 0:
                # A hot journal, as for the schema level check: the manager
                # used to roll it back unasked.
                print('[migrate] Error: %s: an interrupted transaction left %s'
                      ' behind. Back up both files, then open the database once'
                      ' with the sqlite3 shell (sqlite3 "%s" "PRAGMA quick_check"),'
                      ' which rolls it back.' % (path, journal, path))
            else:
                print('[migrate] Error: %s: cannot read the schema (%s)' % (path, exc))
            return 0
        if 'land' not in tables:
            print('[migrate] Error: %s has no MyWI schema (table "land" is missing):'
                  ' run "db setup" on it first.' % path)
            return 0
        manager = migrate_module.MigrationManager()
        if model.on_postgresql():
            # Such a corpus is born at level 018: no older migration to run, no
            # column to repair, and its keys are always held.
            older = sorted(version for version in migrate_module.available_versions()
                           if version < '019' and version not in manager.get_applied_migrations())
            if older:
                print('[migrate] Error: %s: %d migration(s) up to level 018 are not recorded.'
                      ' They are for SQLite files: this corpus was not made by "db setup",'
                      ' or its history was changed.' % (path, len(older)))
                return 0
            manager.run_pending_migrations()
            return 1
        manager.run_pending_migrations()

        # Filet de sécurité ad hoc: s'assurer que les nouvelles colonnes LLM existent
        try:
            cols = [row[1] for row in model.DB.execute_sql(
                "PRAGMA table_info('expression')").fetchall()]
            if 'validllm' not in cols:
                model.DB.execute_sql("ALTER TABLE expression ADD COLUMN validllm TEXT DEFAULT NULL")
                print("[migrate] Added missing column expression.validllm")
            if 'validmodel' not in cols:
                model.DB.execute_sql(
                    "ALTER TABLE expression ADD COLUMN validmodel TEXT DEFAULT NULL")
                print("[migrate] Added missing column expression.validmodel")
            # HTML storage feature columns
            if 'html' not in cols:
                model.DB.execute_sql("ALTER TABLE expression ADD COLUMN html TEXT DEFAULT NULL")
                print("[migrate] Added missing column expression.html")
            land_cols = [row[1]
                         for row in model.DB.execute_sql("PRAGMA table_info('land')").fetchall()]
            if 'fullhtml' not in land_cols:
                model.DB.execute_sql("ALTER TABLE land ADD COLUMN fullhtml INTEGER DEFAULT 0")
                print("[migrate] Added missing column land.fullhtml")
            # URL provenance (sprint-normalise)
            if 'original_url' not in cols:
                model.DB.execute_sql(
                    "ALTER TABLE expression ADD COLUMN original_url TEXT DEFAULT NULL")
                print("[migrate] Added missing column expression.original_url")
            # Cascade fetch audit (sprint-403)
            if 'fetch_method' not in cols:
                model.DB.execute_sql(
                    "ALTER TABLE expression ADD COLUMN fetch_method TEXT DEFAULT NULL")
                print("[migrate] Added missing column expression.fetch_method")
            # Link-context (sprint link-context, migration 012)
            link_cols = [row[1] for row in model.DB.execute_sql(
                "PRAGMA table_info('expressionlink')").fetchall()]
            for col in ('context', 'dom', 'dom_html'):
                if col not in link_cols:
                    model.DB.execute_sql(
                        f"ALTER TABLE expressionlink ADD COLUMN {col} TEXT DEFAULT NULL")
                    print(f"[migrate] Added missing column expressionlink.{col}")
        except Exception as e:
            # Blocking: a net that could not read or repair a column must not
            # let the command report a schema it did not verify.
            print(f"[migrate] Error: columns check failed: {e}")
            return 0
        # A writer without `foreign_keys` (mwiR, an older tool) leaves the
        # 018 rows of what it deleted. Reported, not repaired: which rows
        # to drop is the user's call.
        orphans = model.orphan_rows()
        if orphans:
            print('[migrate] Warning: rows of migration 018 point at a deleted'
                  ' page, land or query (%s): a tool without foreign keys'
                  ' wrote the file.' % ', '.join(
                      '%s %d' % item for item in sorted(orphans.items())))
        return 1

    @staticmethod
    def setup(args: core.Namespace):
        """Create database schema from model definitions.

        This is a destructive operation that drops all existing tables before
        recreating them. Requires user confirmation before proceeding.

        Args:
            args: Namespace object containing command-line arguments.

        Returns:
            int: 1 if setup completed successfully, 0 if user cancelled, if
                the migration manager could not be located or if the file
                holds the tables of another program.

        Notes:
            This method destroys all existing data, in one transaction: an
            interruption undoes it all. The 21 tables dropped and
            created: Land, Domain, Expression, ExpressionLink, Word,
            LandDictionary, Media, Paragraph, ParagraphEmbedding,
            ParagraphSimilarity, Tag, TaggedContent, SearchQuery,
            SearchResultLog, and the seven of migration 018
            (`model.SCHEMA_018_MODELS`); `expression_fts` is dropped too,
            then `model.ensure_schema_018` creates the indexes, full text
            table and triggers that the migration creates. User must
            type 'Y' to confirm the operation:
            the prompt gives the absolute path of the database and the
            number of lands, expressions and tagged contents it holds, a
            table not created yet counting 0; a refusal prints `Aborted`.
            The schema built from the model is at the level of the last
            migration: every migration version is recorded in
            schema_migrations, in place of any earlier history, so that
            `db migrate` has nothing to replay.
        """
        # Located before anything is dropped: a schema whose level cannot be
        # recorded would be refused by every later command.
        migrate_module = _migration_module()
        if migrate_module is None:
            print("[setup] Error: unable to locate migration manager module")
            return 0

        # Asked before the engine connection opens, which turns the file into
        # a WAL database.
        path = os.path.abspath(model.DB.database)
        try:
            foreign = migrate_module.is_foreign(path)
        except sqlite3.Error as exc:
            if model.on_postgresql():
                print('[setup] Error: %s' % exc)
                return 0
            # Locked, or left with a journal to roll back: asked again as any
            # program would, with the wait and the right to write.
            foreign = migrate_module.is_foreign(path, sqlite3.connect)
        if foreign:
            print('[setup] Error: %s is a database of another program' % path)
            return 0

        # The prompt names the file and what it holds: with --db or another
        # data folder, nothing else on the screen says which corpus goes. A
        # table that is not there yet (a new file) counts 0.
        present = set(model.DB.get_tables())

        def rows(table):
            if table._meta.table_name not in present:
                return 0
            return model.DB.execute_sql(
                'SELECT COUNT(*) FROM "%s"' % table._meta.table_name).fetchone()[0]

        prompt = ("Warning, existing data will be lost: every table of %s is "
                  "dropped, with %d land(s), %d expression(s) and %d tagged "
                  "content(s), type 'Y' to proceed : "
                  % (path, rows(model.Land), rows(model.Expression),
                     rows(model.TaggedContent)))
        if core.confirm(prompt):
            # One transaction: stopped halfway, it leaves the corpus as it was.
            with model.DB.atomic('IMMEDIATE'):
                DbController.build_schema(migrate_module)
            print("Model created, setup complete")
            return 1
        # A09: this was the ONE dispatch target that fell through to None on a
        # refusal, so `db setup` answered "n" exited 0 and the wrapper script
        # went on to announce "Database initialized". Placed AFTER the `if`,
        # not in an `else`, so the success path above is untouched.
        print('Aborted')
        return 0

    @staticmethod
    def build_schema(migrate_module) -> None:
        """Drop, then create every table, index and trigger, at the level of this code.

        For `db setup` and for the target of `db copy`, inside the transaction
        of the caller. `migrate_module` records the level.
        """
        tables = [
            model.Land,
            model.Domain,
            model.Expression,
            model.ExpressionLink,
            model.Word,
            model.LandDictionary,
            model.Media,
            # Embedding feature tables
            getattr(model, 'Paragraph', None),
            getattr(model, 'ParagraphEmbedding', None),
            getattr(model, 'ParagraphSimilarity', None),
            # Client tagging
            model.Tag,
            model.TaggedContent,
            # Multi-API search router (sprint-searchrouter)
            getattr(model, 'SearchQuery', None),
            getattr(model, 'SearchResultLog', None),
            # Phase C (migration 018)
            *model.SCHEMA_018_MODELS,
        ]
        # Filter out None entries (older versions)
        tables_clean = [t for t in tables if t is not None]
        if model.on_postgresql():
            from .postgresql import create_corpus
            create_corpus(model.DB, [t._meta.table_name for t in tables_clean])
        else:
            # The full text table is no model: dropped by name, or the
            # index of the dropped pages would survive. Triggers go with
            # their tables.
            model.DB.execute_sql('DROP TABLE IF EXISTS expression_fts')
            model.DB.drop_tables(tables_clean)
            model.DB.create_tables(tables_clean)
            model.ensure_schema_018(model.DB)
        migrate_module.MigrationManager().stamp_all()

    @staticmethod
    def schema_is_current(copying: bool = False) -> bool:
        """Tell whether the database is at the schema level of this code.

        `cli.call` asks before every command except `db setup`, `db migrate`
        and `search check`. The history is read by `schema_status` of the
        migration module, which does not open the engine connection: a
        command that is refused leaves the file as it found it.

        Args:
            copying: The command is `db copy`. A corpus behind this code can be
                copied from a server: no file can be set aside before `db
                migrate`, and the copy is that backup.

        Returns:
            bool: False, after one printed line, when a migration is pending
                (but for that copy),
                when the migration module cannot be located or when SQLite
                cannot read the file. The line names `db setup` if the land
                table is missing, `db migrate` otherwise. True in every
                other case; a recorded version that this code does not know
                prints a warning and lets the command run.
        """
        migrate_module = _migration_module()
        if migrate_module is None:
            print("[schema] Error: unable to locate migration manager module")
            return False
        path = model.DB.database
        try:
            pending, unknown, tables = migrate_module.schema_status()
        except sqlite3.Error as exc:
            journal = path + '-journal'
            if os.path.exists(journal) and os.path.getsize(journal) > 0:
                # A hot journal: the read-only read refuses to roll it back.
                print('[schema] %s: an interrupted transaction left %s behind.'
                      ' Back up both files, then open the database once with'
                      ' the sqlite3 shell (sqlite3 "%s" "PRAGMA quick_check"),'
                      ' which rolls it back.' % (path, journal, path))
            else:
                print('[schema] %s: cannot read the schema level (%s)'
                      % (path, exc))
            return False
        if pending:
            if 'land' not in tables:
                print('[schema] %s has no MyWI schema (table "land" is '
                      'missing): run "db setup" on it first.' % path)
            else:
                served = model.on_postgresql()
                print('[schema] %s is behind this code: %d migration(s) '
                      'pending, first %s. %s' % (
                          path, len(pending), pending[0],
                          'The copy stays behind too: "db migrate" brings each up to date.'
                          if served and copying else
                          'Back it up with "db copy --to=COPY.db", then run "db migrate" on it.'
                          if served else
                          'Back up the file, then run "db migrate" on it.'))
                if served and copying:
                    return True
            return False
        if unknown:
            print('[schema] Warning: %s records %d version(s) that this code '
                  'does not know (%s): a newer revision migrated it.'
                  % (path, len(unknown), ', '.join(unknown)))
        return True

    @staticmethod
    def fix_archive_domains(args: core.Namespace):
        """Fix expressions that have archive.org domains instead of their original domains.

        This migration identifies expressions with URLs from web.archive.org, ghostarchive.org,
        or archive.org, extracts the original domain from the archived URL, and updates the
        domain_id to point to the correct domain.

        Args:
            args: Namespace object containing command-line arguments. Optional arguments:
                - dry_run (`--dry-run`): If True, only displays what would be changed without
                  modifying database
                - limit: Maximum number of expressions to process (for testing)

        Returns:
            int: 1 if migration completed, nothing to fix included; 0 if
                expressions were examined and every one was an error
                (`Updated: 0`, `Errors: N`).

        Notes:
            - Handles URLs in format: https://web.archive.org/web/{timestamp}/{original_url}
            - Creates new Domain entries if the original domain doesn't exist
            - Resets seorank to NULL so it can be re-fetched with the correct unwrapped URL
            - Reports progress every 100 expressions
            - Can be run multiple times safely (idempotent)
        """
        dryrun = core.get_dryrun(args)
        limit = core.get_arg_option('limit', args, set_type=int, default=0)

        # Find all expressions with archive domains
        archive_domains = model.Domain.select().where(
            (model.Domain.name == 'web.archive.org') |
            (model.Domain.name == 'archive.org') |
            (model.Domain.name == 'ghostarchive.org')
        )

        archive_domain_ids = [d.id for d in archive_domains]

        if not archive_domain_ids:
            print("No archive.org domains found in database")
            return 1

        # Only select the columns we need to avoid UTF-8 decoding errors in 'readable' column
        query = model.Expression.select(
            model.Expression.id,
            model.Expression.url,
            model.Expression.domain_id
        ).where(
            model.Expression.domain_id.in_(archive_domain_ids)
        )

        if limit > 0:
            query = query.limit(limit)

        # Get total count first (without loading the rows)
        total = query.count()

        if total == 0:
            print("No expressions with archive.org domains found")
            return 1

        print(f"Found {total} expressions with archive.org domains")
        if dryrun:
            print("DRY RUN MODE - no changes will be made")

        updated = 0
        errors = 0
        domain_cache: Dict[str, Any] = {}

        # Iterate without loading all into memory to avoid encoding issues
        for i, expr in enumerate(query.iterator(), 1):
            try:
                # Extract the real domain name from the URL
                real_domain_name = core.get_domain_name(expr.url)

                # Skip if it's still an archive domain (shouldn't happen with the fix)
                if real_domain_name in ('web.archive.org', 'archive.org', 'ghostarchive.org'):
                    print(f"Warning: Could not extract original domain from {redact_url(expr.url)}")
                    errors += 1
                    continue

                # Get or create the real domain.
                # A06: under simulation nothing is created. get_or_create used
                # to run BEFORE the dry-run guard below, so a "simulation" left
                # brand-new Domain rows behind and the next `domain crawl` went
                # out to fetch domains no expression ever validated.
                if real_domain_name in domain_cache:
                    real_domain = domain_cache[real_domain_name]
                elif dryrun:
                    real_domain = model.Domain.get_or_none(
                        model.Domain.name == real_domain_name)
                    domain_cache[real_domain_name] = real_domain
                    if real_domain is None:
                        print(f"  Would create new domain: {redact_domain(real_domain_name)}")
                else:
                    real_domain, created = model.Domain.get_or_create(name=real_domain_name)
                    domain_cache[real_domain_name] = real_domain
                    if created:
                        print(f"  Created new domain: {redact_domain(real_domain_name)}")

                # Update the expression using a direct SQL update to avoid loading all columns
                # Also reset seorank to NULL so it can be re-fetched with the unwrapped URL
                if not dryrun:
                    model.Expression.update(
                        domain_id=real_domain.id,
                        seorank=None
                    ).where(
                        model.Expression.id == expr.id
                    ).execute()

                updated += 1

                if i % 100 == 0:
                    print(
                        f"Progress: {i}/{total} expressions processed ({updated} updated, {errors} "
                        f"errors)")

            except Exception as e:
                print(f"Error processing expression {expr.id} "
                      f"({redact_url(expr.url)}): {redact_text(e)}")
                errors += 1

        print("\nMigration completed:")
        print(f"  Total expressions: {total}")
        print(f"  Updated: {updated}")
        print(f"  Errors: {errors}")

        if dryrun:
            print("\nThis was a DRY RUN. Run without --dry-run to apply changes.")

        return 0 if _nothing_succeeded(updated, errors) else 1


class LandController:
    """
    Land controller class
    """

    @staticmethod
    def medianalyse(args: core.Namespace):
        """Analyze the images of the expressions of a land.

        Sounds and videos are left out: nothing in them is measured.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional arguments 'depth'
                (max expression depth) and 'minrel' (minimum relevance) filter
                the expressions whose images get analyzed (sprint-multilang,
                B2); 'missing' keeps the images never analyzed or failed,
                'path' those of a file of numbers, 'limit' so many at most.

        Returns:
            int: 1 if analysis completed successfully, 0 if land not found, if
                the file of numbers is refused, or if an error occurred.

        Notes:
            On Windows, this method sets up a ProactorEventLoop for async
            operations. The actual analysis is delegated to the core module's
            medianalyse_land function.
        """
        core.check_args(args, 'name')
        land = model.Land.get_or_none(model.Land.name == args.name)
        if not land:
            print('Land "%s" not found' % args.name)
            return 0

        depth = core.get_arg_option('depth', args, set_type=int, default=None)
        minrel = core.get_arg_option('minrel', args, set_type=int, default=None)
        limit = core.get_arg_option('limit', args, set_type=int, default=0)
        missing = bool(getattr(args, 'missing', False))
        numbers = None
        if getattr(args, 'path', None) is not None:
            numbers = core.read_ids_file(args.path)
            if numbers is None:
                return 0
        active_filters = []
        if depth is not None:
            active_filters.append(f'depth<={depth}')
        if minrel is not None:
            active_filters.append(f'relevance>={minrel}')
        if missing:
            active_filters.append('missing')
        if numbers is not None:
            active_filters.append(f'{len(numbers)} numbers')
        if limit > 0:
            active_filters.append(f'limit={limit}')
        suffix = f" [{', '.join(active_filters)}]" if active_filters else ''
        print(f'Début analyse média pour {args.name}{suffix}')
        loop = _get_event_loop()
        if sys.platform == 'win32':
            asyncio.set_event_loop(asyncio.ProactorEventLoop())

        try:
            result = loop.run_until_complete(
                core.medianalyse_land(land, depth=depth, minrel=minrel, missing=missing,
                                      numbers=numbers, limit=limit))
            print(f"Analyse terminée : {result['processed']} médias traités")
            print(f"[medianalyse] {result['failed']} failed")
            return 1
        except Exception as e:
            print(f"Erreur lors de l'analyse : {redact_text(e)}")
            return 0

    @staticmethod
    def _media_base_query(land):
        """The images of a land (joined on Expression): no sound, no video."""
        return core.image_medias(land)

    @staticmethod
    def _media_filter_criteria(args):
        """Resolve --minwidth/--minheight/--maxsize, falling back to settings.

        Returns:
            tuple: (min_width, min_height, max_file_size_bytes). A value of 0
                disables the corresponding constraint (same convention as
                Media.is_conforming).
        """
        min_width = core.get_arg_option('minwidth', args, set_type=int,
                                        default=getattr(settings, 'media_min_width', 0) or 0)
        min_height = core.get_arg_option('minheight', args, set_type=int,
                                         default=getattr(settings, 'media_min_height', 0) or 0)
        maxsize_mb = core.get_arg_option('maxsize', args, set_type=float, default=None)
        if maxsize_mb is not None:
            max_file_size = int(maxsize_mb * 1024 * 1024)
        else:
            max_file_size = getattr(settings, 'media_max_file_size', 0) or 0
        return min_width, min_height, max_file_size

    @staticmethod
    def media_stats(args: core.Namespace):
        """Display aggregate media statistics for a land (sprint-multilang, C/P7).

        Prints totals (analyzed / errors), the distribution by format, by
        dimension buckets and by file-size buckets, and the number of
        duplicate groups: exact ones via image_hash (SHA-256 of the
        bytes) and near ones via perceptual_hash (dHash).

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name).

        Returns:
            int: 1 on success, 0 if land not found.
        """
        core.check_args(args, 'name')
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0
        from peewee import fn

        base = LandController._media_base_query(land)
        total = base.count()
        analyzed = base.where(model.Media.analyzed_at.is_null(False)).count()
        errors = base.where(model.Media.analysis_error.is_null(False)).count()
        print(f'Media stats for land "{land.name}":')
        print(f'  Total: {total} — analyzed: {analyzed} — errors: {errors}')

        fmt_rows = (model.Media
                    .select(model.Media.format, fn.COUNT(model.Media.id).alias('n'))
                    .join(model.Expression)
                    .where(model.Expression.land == land)
                    .group_by(model.Media.format)
                    .order_by(fn.COUNT(model.Media.id).desc()))
        print('  By format:')
        for row in fmt_rows:
            print(f'    {row.format or "unknown"}: {row.n}')

        # Buckets are mutually exclusive: 'unknown' captures any NULL
        # dimension, the others only apply to fully-measured media.
        dims_known = (model.Media.width.is_null(False)
                      & model.Media.height.is_null(False))
        dim_buckets = [
            ('unknown', model.Media.width.is_null(True) | model.Media.height.is_null(True)),
            ('small (<200px)', dims_known
             & ((model.Media.width < 200) | (model.Media.height < 200))),
            ('medium', dims_known
             & (model.Media.width >= 200) & (model.Media.height >= 200)
             & ((model.Media.width < 1000) | (model.Media.height < 1000))),
            ('large (>=1000px)', dims_known
             & (model.Media.width >= 1000) & (model.Media.height >= 1000)),
        ]
        print('  By dimensions:')
        for label, cond in dim_buckets:
            print(f'    {label}: {base.where(cond).count()}')

        size_buckets = [
            ('unknown', model.Media.file_size.is_null(True)),
            ('<100KB', model.Media.file_size < 100 * 1024),
            ('100KB-1MB', (model.Media.file_size >= 100 * 1024)
             & (model.Media.file_size < 1024 * 1024)),
            ('>=1MB', model.Media.file_size >= 1024 * 1024),
        ]
        print('  By file size:')
        for label, cond in size_buckets:
            print(f'    {label}: {base.where(cond).count()}')

        # Two questions, two fingerprints (R02 lot B).
        # image_hash (SHA-256 of the bytes): "the same FILE?"
        duplicates = (model.Media
                      .select(model.Media.image_hash, fn.COUNT(model.Media.id).alias('n'))
                      .join(model.Expression)
                      .where((model.Expression.land == land)
                             & (model.Media.image_hash.is_null(False)))
                      .group_by(model.Media.image_hash)
                      .having(fn.COUNT(model.Media.id) > 1))
        dup_groups = duplicates.count()
        dup_medias = sum(row.n for row in duplicates)
        print(f'  Exact duplicates (SHA-256): {dup_groups} group(s), {dup_medias} media')

        # perceptual_hash (dHash): "the same IMAGE?". Grouping on EQUALITY by
        # default — one GROUP BY, no cost — because a recompression usually
        # lands on the very same fingerprint. NULL fingerprints are excluded:
        # every database is in that state until `land reanalyze` has run.
        near = (model.Media
                .select(model.Media.perceptual_hash, fn.COUNT(model.Media.id).alias('n'))
                .join(model.Expression)
                .where((model.Expression.land == land)
                       & (model.Media.perceptual_hash.is_null(False)))
                .group_by(model.Media.perceptual_hash)
                .having(fn.COUNT(model.Media.id) > 1))
        near_groups = near.count()
        near_medias = sum(row.n for row in near)
        print(f'  Near-duplicates (dHash): {near_groups} group(s), {near_medias} media')

        # Distance search is OPT-IN (--near=N) because it is quadratic: it
        # compares every analysed media with every other one. Print how many
        # are being compared, and refuse beyond a ceiling rather than run for
        # hours on a land nobody meant to scan whole.
        threshold = core.get_arg_option('near', args, set_type=int, default=None)
        if threshold is not None and threshold >= 0:
            from .media_analyzer import hamming_distance

            rows = list(model.Media
                        .select(model.Media.id, model.Media.perceptual_hash)
                        .join(model.Expression)
                        .where((model.Expression.land == land)
                               & (model.Media.perceptual_hash.is_null(False)))
                        .order_by(model.Media.id))
            ceiling = int(getattr(settings, 'media_near_duplicate_max', 20000))
            if len(rows) > ceiling:
                print(f'  Near search skipped: too many media ({len(rows)} > '
                      f'{ceiling}). Narrow the scope with --minrel / --depth, '
                      f'or raise settings.media_near_duplicate_max.')
            else:
                pairs = 0
                for i in range(len(rows)):
                    for j in range(i + 1, len(rows)):
                        if hamming_distance(rows[i].perceptual_hash,
                                            rows[j].perceptual_hash) <= threshold:
                            pairs += 1
                print(f'  Near search (distance <= {threshold}): {pairs} pair(s), '
                      f'{len(rows)} media compared')
        return 1

    @staticmethod
    def preview_deletion(args: core.Namespace):
        """Preview which media would be deleted by the given criteria (dry-run).

        Pure dry-run (sprint-multilang, C/P7): counts the analyzed media that
        do NOT conform to --minwidth/--minheight/--maxsize (defaults come from
        settings.media_min_width/media_min_height/media_max_file_size) and
        prints up to 20 example URLs. Never deletes anything. Media not yet
        analyzed are excluded and reported separately. A NULL width, height
        or file size is unknown and is not judged, as in
        Media.is_conforming. Videos and audio files are not counted at all.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional: 'minwidth',
                'minheight' (pixels), 'maxsize' (MB).

        Returns:
            int: 1 on success, 0 if land not found.
        """
        core.check_args(args, 'name')
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0
        min_width, min_height, max_file_size = LandController._media_filter_criteria(args)

        base = LandController._media_base_query(land)
        unanalyzed = base.where(model.Media.analyzed_at.is_null(True)).count()
        analyzed_query = base.where(model.Media.analyzed_at.is_null(False))

        # A NULL dimension is unknown and is not judged (Media.is_conforming):
        # in SQL, NULL < n is not true, so such a media is not counted.
        conditions = None
        if min_width > 0:
            cond = model.Media.width < min_width
            conditions = cond if conditions is None else (conditions | cond)
        if min_height > 0:
            cond = model.Media.height < min_height
            conditions = cond if conditions is None else (conditions | cond)
        if max_file_size > 0:
            cond = model.Media.file_size > max_file_size
            conditions = cond if conditions is None else (conditions | cond)

        if conditions is None:
            print('[preview_deletion] No criteria given (flags or settings) — nothing would be '
                  'deleted')
            return 1

        non_conforming = analyzed_query.where(conditions)
        count = non_conforming.count()
        criteria = (f'min_width={min_width}px, min_height={min_height}px, '
                    f'max_size={max_file_size} bytes')
        print(f'[preview_deletion] DRY RUN for land "{land.name}" ({criteria})')
        print(f'[preview_deletion] {count} media would be deleted '
              f'({unanalyzed} not yet analyzed, excluded — run land medianalyse first)')
        for media in non_conforming.limit(20):
            print(f'  - #{media.id} {redact_url(media.url)} '
                  f'({media.width}x{media.height}, {media.file_size} bytes)')
        print('[preview_deletion] Nothing was deleted (dry run).')
        return 1

    @staticmethod
    def reanalyze(args: core.Namespace):
        """Re-run media analysis for a land, optionally deleting non-conforming media.

        Re-analyzes the land's images, prioritizing those never analyzed
        (analyzed_at NULL) or in error (analysis_error not NULL). With
        --suppress, media that fail Media.is_conforming() against
        --minwidth/--minheight/--maxsize (defaults from settings) are deleted
        AFTER an explicit confirmation (sprint-multilang, C/P7), asked once
        the re-analysis has counted them; --force deletes them without the
        question. An image whose dimensions stay unknown is kept, and so is
        every video and audio file.

        With --expect=N, --suppress deletes what `land preview_deletion`
        counted: nothing is analyzed again, and nothing is deleted when the
        non-conforming media are no longer N.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional: 'minwidth',
                'minheight', 'maxsize', 'suppress', 'force' (skip the
                confirmation of --suppress), 'limit' (max number of media
                re-analyzed in this run), 'expect' (count of the preview, with
                'suppress' only).

        Returns:
            int: 1 on success, 0 if land not found, deletion not confirmed, or
                another count than the one expected.
        """
        core.check_args(args, 'name')
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0
        min_width, min_height, max_file_size = LandController._media_filter_criteria(args)
        suppress = bool(getattr(args, 'suppress', False))
        limit = core.get_arg_option('limit', args, set_type=int, default=0)
        # Read here, not by get_arg_option: a value that is no number must refuse,
        # never pass for an absent option and delete without a count.
        expect = getattr(args, 'expect', None)
        if expect is not None:
            if not suppress:
                print('--expect goes with --suppress')
                return 0
            if not str(expect).isdecimal():
                print('--expect takes the count of land preview_deletion')
                return 0
            expect = int(expect)

        from .media_analyzer import MediaAnalyzer

        medias = (LandController._media_base_query(land)
                  .order_by(
                      # never-analyzed and errored media first
                      model.Media.analyzed_at.is_null(False).asc(),
                      model.Media.analysis_error.is_null(True).asc(),
                      model.Media.id.asc()))
        if limit and limit > 0:
            medias = medias.limit(limit)

        async def process():
            count = failed = 0
            async with aiohttp.ClientSession(connector=local_network.connector()) as session:
                analyzer = MediaAnalyzer(session, {
                    'user_agent': settings.user_agent,
                    'min_width': settings.media_min_width,
                    'min_height': settings.media_min_height,
                    'max_file_size': settings.media_max_file_size,
                    'download_timeout': settings.media_download_timeout,
                    'max_retries': settings.media_max_retries,
                    'analyze_content': settings.media_analyze_content,
                    'extract_colors': settings.media_extract_colors,
                    'extract_exif': settings.media_extract_exif,
                    'n_dominant_colors': settings.media_n_dominant_colors
                })
                for media in medias:
                    print(f'Reanalyzing media #{media.id}: {redact_url(media.url)}')
                    result = await analyzer.analyze_image(str(media.url))
                    failed += core.store_media_analysis(media, result)
                    count += 1
            return count, failed

        if expect is None:
            # asyncio.run creates a fresh loop (Proactor is the Windows default
            # since Python 3.8), avoiding 'Event loop is closed' on reuse.
            processed, failed = asyncio.run(process())
            print(f'[reanalyze] {processed} media re-analyzed')
            print(f'[reanalyze] {failed} failed')

        if not suppress:
            return 1

        to_delete = [media.id for media in
                     LandController._media_base_query(land)
                     .where(model.Media.analyzed_at.is_null(False))
                     if not media.is_conforming(min_width, min_height, max_file_size)]
        if expect is not None and len(to_delete) != expect:
            print(f'[reanalyze] {len(to_delete)} non-conforming media, {expect} expected: '
                  'nothing deleted')
            return 0
        if not to_delete:
            print('[reanalyze] No non-conforming media to delete')
            return 1
        # The question comes after the re-analysis, which gives its count;
        # --force skips it, as for `embedding reset`.
        force = bool(getattr(args, 'force', False))
        if not force and not core.confirm(
                f"This will DELETE {len(to_delete)} non-conforming media "
                f"from land '{land.name}'. Type 'Y' to proceed: "):
            print('Aborted')
            return 0
        # Delete in chunks: a single IN(...) clause binds one SQL variable
        # per id and would hit SQLITE_MAX_VARIABLE_NUMBER on large lands.
        deleted = 0
        for start in range(0, len(to_delete), 500):
            chunk = to_delete[start:start + 500]
            deleted += model.Media.delete().where(model.Media.id.in_(chunk)).execute()
        print(f'[reanalyze] {deleted} non-conforming media deleted')
        return 1

    @staticmethod
    def seorank(args: core.Namespace):
        """Enrich land expressions with SEO Rank data.

        Fetches SEO metrics from the SEO Rank API for expressions in the
        specified land and updates the database with the retrieved data.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional arguments include
                'limit' (max expressions to process), 'depth' (max expression
                depth), 'http' (HTTP status filter), 'minrel' (minimum relevance),
                and 'force' (force refresh of existing data).

        Returns:
            int: 1 if operation completed successfully, nothing selected
                included; 0 if --dry-run is given (refused before any
                request), API key missing, land not found, or if no page
                processed got data.

        Notes:
            Requires settings.seorank_api_key or MWI_SEORANK_API_KEY environment
            variable. The method delegates to core.update_seorank_for_land for
            the actual API calls and database updates.
        """
        core.check_args(args, 'name')
        if _dry_run_asked(args):
            # Nothing to simulate yet: refused rather than run for real.
            print('--dry-run is not supported by this verb')
            return 0

        api_key = getattr(settings, 'seorank_api_key', '')
        if not api_key:
            print('[seorank] API key missing — set settings.seorank_api_key or MWI_SEORANK_API_KEY')
            return 0

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            # Show available lands to help the user
            available_lands = model.Land.select()
            if available_lands.count() > 0:
                print('[seorank] Available lands:')
                for available_land in available_lands:
                    expr_count = model.Expression.select().where(
                        model.Expression.land == available_land
                    ).count()
                    print(f'  - {available_land.name} ({expr_count} expressions)')
            else:
                print('[seorank] No lands found in database. Create one with: python mywi.py land '
                      'create')
            return 0

        limit = core.get_arg_option('limit', args, set_type=int, default=0)
        depth = core.get_arg_option('depth', args, set_type=int, default=None)
        http_status = core.get_arg_option('http', args, set_type=str, default='200')
        min_relevance = core.get_arg_option('minrel', args, set_type=int, default=1)
        force_refresh = bool(getattr(args, 'force', False))

        processed, updated = core.update_seorank_for_land(
            land=land,
            api_key=api_key,
            limit=limit,
            depth=depth,
            http_status=http_status,
            min_relevance=min_relevance,
            force_refresh=force_refresh,
        )

        if processed == 0:
            print(f"[seorank] No expressions selected for land "
                  f"{args.name} (check depth/force options)")

        limit_display = limit if limit > 0 else 'all'
        depth_display = 'all' if depth is None else depth
        http_display = http_status if http_status not in (None, '', 'all', 'ALL') else 'all'
        print(
            f"[seorank] Completed for land {args.name}: processed={processed}, "
            f"updated={updated}, limit={limit_display}, depth={depth_display}, "
            f"http={http_display}, minrel={min_relevance}, force={force_refresh}"
        )
        return 0 if _nothing_succeeded(updated, processed - updated) else 1

    @staticmethod
    def consolidate(args: core.Namespace):
        """Consolidate a land by recalculating metadata and relationships.

        Performs comprehensive consolidation including recalculating relevance
        scores, rebuilding expression links, updating media references, and
        ensuring data consistency across the land.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional arguments include
                'limit' (max expressions to process), 'depth' (max expression
                depth), 'minrel' (minimum relevance score) and 'ids' (the
                pages to consolidate, 1 to `MAX_CONSOLIDATE_IDS` numbers
                separated by commas, read as `trash.parse_ids` reads them;
                refused with 'minrel', which filters on a relevance that may
                be stale, and when a number is not a page of the land).

        Returns:
            int: 1 if consolidation completed successfully, 0 if land not
            found, if 'ids' is refused (before any write), if every
            expression attempted was an error, or if an expression was
            skipped because the database was locked by another writer.

        Notes:
            This is an async operation that uses the event loop. On Windows,
            a ProactorEventLoop is configured. The consolidation process may
            take significant time for large lands. Reports number of expressions
            consolidated and errors encountered, then the lock errors among
            them when there are any.
        """
        core.check_args(args, 'name')
        # C4e (Z3): the pages named, refused before any write.
        ids = None
        if getattr(args, 'ids', None) is not None:
            from .trash import parse_ids
            if getattr(args, 'minrel', None) is not None:
                print('--ids cannot be combined with --minrel: the relevance '
                      'it filters on may be stale')
                return 0
            ids = parse_ids(args.ids)
            if not 0 < len(ids) <= MAX_CONSOLIDATE_IDS:
                print('--ids: give 1 to %d page numbers, separated by commas'
                      % MAX_CONSOLIDATE_IDS)
                return 0
        fetch_limit = core.get_arg_option('limit', args, set_type=int, default=0)
        depth = core.get_arg_option('depth', args, set_type=int, default=None)
        min_relevance = core.get_arg_option('minrel', args, set_type=int, default=0)
        # --llm=true: re-run the OpenRouter gate during consolidation (idiom
        # identical to `land readable --llm`). Without it, consolidate still
        # respects stored verdicts (validllm='non' => relevance 0).
        llm_option = core.get_arg_option('llm', args, set_type=str, default='false')
        llm_revalidate = str(llm_option).strip().lower() in ('true', '1', 'yes', 'on')
        # --issuecrawl: True/False force the prompt of the gate for this run.
        # None => the gate falls back to settings.openrouter_issue_mode.
        issue_mode = core.get_issue_mode(args)
        if llm_revalidate and not (
            getattr(settings, 'openrouter_enabled', False)
            and settings.openrouter_api_key and settings.openrouter_model
        ):
            print('--llm=true ignored: OpenRouter not configured '
                  '(openrouter_enabled / api_key / model) — consolidating without LLM')
            llm_revalidate = False
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
        else:
            if ids is not None:
                found = {row[0] for row in model.Expression.select(
                    model.Expression.id).where(
                        (model.Expression.land == land)
                        & model.Expression.id.in_(ids)).tuples()}
                absent = sorted(set(ids) - found)
                if absent:
                    print('Page(s) %s not found in land "%s"'
                          % (', '.join(map(str, absent)), args.name))
                    return 0
            if sys.platform == 'win32':
                asyncio.set_event_loop(asyncio.ProactorEventLoop())
            loop = _get_event_loop()
            lock_errors: List[Any] = []
            results = loop.run_until_complete(
                core.consolidate_land(land, fetch_limit, depth, min_relevance,
                                      llm_revalidate=llm_revalidate, issue_mode=issue_mode,
                                      lock_sink=lock_errors.append, ids=ids)
            )
            consolidated, errors = results
            print(
                "%d expressions consolidated (%d errors, minrel=%d)"
                % (consolidated, errors, min_relevance)
            )
            outcome = _lock_errors_outcome(len(lock_errors))
            return 0 if _nothing_succeeded(consolidated, errors) else outcome
        return 0

    @staticmethod
    def normalize(args: core.Namespace):
        """Apply URL normalization retroactively to an existing Land.

        Uses the same `mwi.url_normalizer` rules as the live ingestion
        pipeline. Renames URLs in place where possible; merges duplicates
        (with link remapping) where the canonical form already exists. A
        duplicate that carries tagged excerpts is left unmerged and counted
        on its own line; it does not change the return value. Neither does a
        rename towards an address of the trash, refused and counted on the
        line `[normalize] <n> rename(s) refused (address in the trash)`
        (C4e, Z7). The mapping holds the operations done: its header is
        written before the first, and each row is written and flushed as
        soon as its operation succeeded, so a run stopped by an error or a
        signal keeps the rows of what it did; a simulation maps its plan
        (Z6). A simulation prints the fingerprint of its plan. A real run is
        bound to it by `expect`, or asked for at a terminal: it is then done
        whole or not at all, and so is its mapping, written beside
        (`.partial`) and named at the end. With `force`, each change is
        kept as soon as it is made. A program that gives neither, without a
        terminal, is refused: nobody saw what the merges delete.

        Args:
            args: Namespace with `name` (required), optional `dry_run`,
                `limit`, `reset_status`, `verbose`, `expect` (fingerprint of
                the dry run), `force` (no confirmation).

        Returns:
            int: 1 if normalization completed (even with 0 changes), 0 if
            land not found, if the plan was not reviewed, is not the one
            expected or was declined, if nothing was renamed or merged while some
            changes were skipped on an error, if a write was lost to a lock
            held by another writer, or if a real run is refused because the
            database file lacks a cascade to expression (a dry run prints
            the same line and goes on).
        """
        from mwi import normalize_pipeline
        core.check_args(args, 'name')
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print(f'Land "{args.name}" not found')
            return 0

        dry_run = core.get_dryrun(args)
        reset_raw = core.get_arg_option('reset_status', args, set_type=str, default=None)
        reset_status = bool(reset_raw and str(reset_raw).upper() == 'TRUE')
        verbose_raw = core.get_arg_option('verbose', args, set_type=str, default=None)
        verbose = bool(verbose_raw and str(verbose_raw).upper() == 'TRUE')
        limit = core.get_arg_option('limit', args, set_type=int, default=0)

        # A merge deletes the duplicate and counts on the cascades. Checked
        # before the mapping file is opened: a refusal leaves no empty file.
        if _cascades_missing() and not dry_run:
            return 0

        mapping_out = core.get_arg_option('mapping_out', args,
                                          set_type=str, default=None)
        mapping: Any = None
        expect = None if dry_run else getattr(args, 'expect', None)
        previewed: List[Any] = []
        review: Any = previewed.append if dry_run else None
        if not dry_run and expect is None and not getattr(args, 'force', False):
            if sys.stdin is not None and sys.stdin.isatty():
                review = _confirm_normalize
            else:
                print('Refused: the plan was not reviewed, give the --expect '
                      'of its dry run, or --force')
                return 0
        whole = expect is not None or review is not None
        draft = mapping_out
        if mapping_out and whole:
            draft = '.partial'.join(os.path.splitext(mapping_out))
        if mapping_out:
            # Opened, and its header written, before the first operation:
            # fails on a mistyped path in a second, not after forty minutes
            # of merges. The merges are not reversible. A draft already there
            # is what a killed run left: never written over.
            try:
                mapping = open(draft, 'x' if whole else 'w', encoding='utf-8',
                               newline='')
                writer = csv.writer(mapping, quoting=csv.QUOTE_ALL,
                                    lineterminator='\n')
                writer.writerow(('old_id', 'new_id', 'old_url',
                                 'canonical_url'))
                mapping.flush()
            except OSError as exc:
                if mapping is not None:
                    mapping.close()
                print(f'Cannot write mapping to {draft}: {exc}')
                return 0
        mapped: Dict[str, Any] = {'rows': 0, 'error': None, 'last': None}

        def write_row(row):
            """Write one operation as soon as it is done, and flush it (Z6):
            a run stopped on an error or a signal keeps the rows of the
            merges it made. A write error stops the file, not the run."""
            if mapped['error'] is not None:
                return
            try:
                writer.writerow(row)
                mapping.flush()
                mapped['rows'] += 1
                mapped['last'] = row
            except OSError as exc:
                mapped['error'] = exc

        totals = None
        try:
            totals = normalize_pipeline.normalize_land(
                land, dry_run=dry_run, limit=limit,
                reset_status=reset_status, verbose=verbose,
                mapping_sink=write_row if mapping is not None else None,
                expect=expect, review=review)
        except OperationalError as exc:
            # The lock a reviewed run takes first: nothing was done.
            if not model.is_lock_error(exc):
                raise
            return _lock_errors_outcome(1)
        finally:
            if mapping is not None:
                try:
                    mapping.close()
                    if totals is None and (not mapped['rows'] or whole
                                           and not _normalized(mapped['last'])):
                        # Nothing was done: a file would say otherwise, and
                        # keep the next run from naming it.
                        os.remove(draft)
                    elif whole:
                        os.replace(draft, mapping_out)
                except OSError as exc:
                    mapped['error'] = mapped['error'] or exc

        if totals is None:
            return 0

        if mapping_out:
            if mapped['error'] is None:
                print(f'Mapping written: {mapping_out} '
                      f'({mapped["rows"]} rows)')
                if dry_run:
                    print('DRY-RUN: mapping describes the plan, '
                          'not applied state.')
            else:
                # The database work is done; reporting a failure here would
                # invite a rerun of a non-idempotent-looking operation.
                print(f'Mapping could not be written: {mapped["error"]}')

        verb = 'Would' if dry_run else 'Done.'
        print(f'\n{verb} renamed: {totals["renamed"]}, merged: {totals["merged"]}')
        if totals.get('collision_groups'):
            print(f'  Collision groups (several variants -> same URL): '
                  f'{totals["collision_groups"]}')
        if totals.get('promoted'):
            print(f'  Promoted variants (no canonical row existed): '
                  f'{totals["promoted"]}')
        if totals.get('backfilled'):
            print(f'  Backfilled fields (merge -> empty canonical): '
                  f'{totals["backfilled"]}')
        if dry_run:
            # The pipeline remaps and backfills on a real run only: four
            # link lines at 0 would read as "no link to remap".
            print('  Link remapping and backfill: not simulated, '
                  'a real run counts them')
            print(f'  Links of the merged pages: {totals["links_touched"]}, moved '
                  f'to the page kept or dropped when it has them')
        else:
            print(f'  Links remapped (incoming): {totals["remapped_in"]}')
            print(f'  Links dropped  (incoming): {totals["dropped_in"]}')
            print(f'  Links remapped (outgoing): {totals["remapped_out"]}')
            print(f'  Links dropped  (outgoing): {totals["dropped_out"]}')
        print(f'  Cascade-deleted Media: {totals["media_lost"]}')
        print(f'  Cascade-deleted Paragraph: {totals["paragraphs_lost"]}')
        print(f'  Cascade-deleted ParagraphEmbedding: '
              f'{totals.get("embeddings_lost", 0)}')
        print(f'  Cascade-deleted ParagraphSimilarity: '
              f'{totals.get("similarities_lost", 0)}')
        print(f'  Cascade-deleted TaggedContent: {totals["tagged_lost"]}')
        if totals['annotated_kept']:
            print(f'  Merges skipped (annotated duplicate): '
                  f'{totals["annotated_kept"]}')
        if totals['skipped']:
            print(f'  Skipped (errors / disappeared): {totals["skipped"]}')
        if totals.get('refused_removed'):
            # C4e (Z7): a canonical address of the trash is taken by no page.
            print(f'[normalize] {totals["refused_removed"]} rename(s) refused '
                  f'(address in the trash)')
        if dry_run:
            print('Run again without --dry-run to apply.')
            for plan in previewed:
                print('[dry-run] --expect=%s binds the run to this plan' % plan.fingerprint)
        outcome = _lock_errors_outcome(totals['lock_errors'])
        done = totals['renamed'] + totals['merged']
        return 0 if _nothing_succeeded(done, totals['skipped']) else outcome

    @staticmethod
    def list(args: core.Namespace):
        """Display information about existing lands.

        Shows detailed statistics for all lands or a specific land, including
        dictionary terms, expression counts, HTTP status distributions, and
        embedding pipeline statistics.

        Args:
            args: Namespace object containing command-line arguments. Optional
                argument 'name' filters to a specific land.

        Returns:
            int: 1 if lands were found and displayed, or if the database
            holds no land and no 'name' was given (nothing to list is not a
            failure); 0 if 'name' matches no land. Both cases print
            "No land created".

        Notes:
            For each land, displays: name, creation date, description, dictionary
            terms, total expressions, remaining expressions to crawl, HTTP status
            code distribution, and embedding statistics (paragraphs, embeddings,
            pseudolinks). Embedding statistics are shown only if the corresponding
            tables exist in the database.
        """
        lands = model.Land.select(
            model.Land.id,
            model.Land.name,
            model.Land.created_at,
            model.Land.description,
            model.Land.fullhtml,
            fn.COUNT(model.Expression.id.distinct()).alias('num_all')
        ) \
            .join(model.Expression, JOIN.LEFT_OUTER) \
            .group_by(model.Land.id) \
            .order_by(model.Land.name)

        name = core.get_arg_option('name', args, set_type=str, default=None)
        if name is not None:
            lands = lands.where(model.Land.name == name)

        if lands.count() > 0:
            for land in lands:
                # Each term once, in the order the dictionary received them.
                words = list(dict.fromkeys(
                    word.term for word in model.Word
                    .select(model.Word.term)
                    .join(model.LandDictionary)
                    .where(model.LandDictionary.land == land)
                    .order_by(model.Word.id)))

                select = model.Expression \
                    .select(fn.COUNT(model.Expression.id).alias('num')) \
                    .join(model.Land) \
                    .where((model.Expression.land == land)
                           & (model.Expression.fetched_at.is_null()))
                remaining_to_crawl = [s.num for s in select]

                select = model.Expression \
                    .select(
                        model.Expression.http_status,
                        fn.COUNT(model.Expression.http_status).alias('num')) \
                    .where((model.Expression.land == land)
                           & (model.Expression.fetched_at.is_null(False))) \
                    .group_by(model.Expression.http_status) \
                    .order_by(model.Expression.http_status.asc(nulls='first'))
                http_statuses = ["%s: %s" % (s.http_status, s.num) for s in select]

                # Cascade fetch method distribution (sprint-403 Sprint 4)
                fetch_methods = []
                try:
                    fm_select = (model.Expression
                                 .select(
                                     model.Expression.fetch_method,
                                     fn.COUNT(model.Expression.id).alias('num'))
                                 .where((model.Expression.land == land)
                                        & (model.Expression.fetched_at.is_null(False)))
                                 .group_by(model.Expression.fetch_method)
                                 .order_by(fn.COUNT(model.Expression.id).desc()))
                    fetch_methods = [
                        "%s: %s" % (s.fetch_method or 'unknown', s.num)
                        for s in fm_select
                    ]
                except Exception:
                    # Pre-migration database: column not yet present
                    fetch_methods = []

                print("%s - (%s)\n\t%s" % (
                    land.name,
                    land.created_at.strftime("%B %d %Y %H:%M"),
                    land.description))
                print("\t%s terms in land dictionary %s" % (
                    len(words),
                    words))
                print("\t%s expressions in land (%s remaining to crawl)" % (
                    land.num_all,
                    remaining_to_crawl[0]))
                print("\tStatus codes: %s" % (
                    " - ".join(http_statuses)))
                if fetch_methods:
                    print("\tFetch methods: %s" % (
                        " - ".join(fetch_methods)))
                # Full HTML storage stats (sprint-html C — D4)
                # Show when land has the policy on, OR when at least one
                # expression already has HTML stored (legacy data).
                try:
                    n_html, total_bytes = model.DB.execute_sql(
                        "SELECT COUNT(*), COALESCE(SUM(LENGTH(html)), 0) "
                        "FROM expression "
                        "WHERE land_id=? AND html IS NOT NULL",
                        (land.id,)
                    ).fetchone()
                    if land.fullhtml or n_html > 0:
                        size_mb = total_bytes / (1024 * 1024)
                        policy = "ON" if land.fullhtml else "OFF"
                        print("\tFull HTML: policy=%s — %d expressions stored (%.1f MB)" % (
                            policy, n_html, size_mb))
                except Exception:
                    # Pre-migration database: html column not yet present
                    pass
                # Embedding pipeline summary (land-wide)
                try:
                    # Paragraphs count
                    para_sql = (
                        "SELECT COUNT(*) FROM paragraph p "
                        "JOIN expression e ON e.id = p.expression_id "
                        "WHERE e.land_id = ?"
                    )
                    para_cnt = model.DB.execute_sql(para_sql, (land.id,)).fetchone()[0]

                    # Embeddings count
                    emb_sql = (
                        "SELECT COUNT(*) FROM paragraph_embedding pe "
                        "JOIN paragraph p ON p.id = pe.paragraph_id "
                        "JOIN expression e ON e.id = p.expression_id "
                        "WHERE e.land_id = ?"
                    )
                    emb_cnt = model.DB.execute_sql(emb_sql, (land.id,)).fetchone()[0]

                    # Pseudolinks (only pairs where both paragraphs belong to the land)
                    psl_sql = (
                        "SELECT COUNT(*) FROM paragraph_similarity s "
                        "JOIN paragraph p1 ON p1.id = s.source_paragraph_id "
                        "JOIN expression e1 ON e1.id = p1.expression_id "
                        "JOIN paragraph p2 ON p2.id = s.target_paragraph_id "
                        "JOIN expression e2 ON e2.id = p2.expression_id "
                        "WHERE e1.land_id = ? AND e2.land_id = e1.land_id "
                        "AND s.method IN ('nli','cosine','cosine_lsh','verbatim')"
                    )
                    psl_cnt = model.DB.execute_sql(psl_sql, (land.id,)).fetchone()[0]

                    print(
                        f"\tEmbedding: paragraph: {para_cnt} - embed: {emb_cnt} - pseudolink: "
                        f"{psl_cnt}")
                except Exception as e:
                    print(f"\tEmbedding: N/A ({redact_text(e)})")
                print("\n")
            return 1
        print("No land created")
        return 1 if name is None else 0

    @staticmethod
    def create(args: core.Namespace):
        """Create a new research land.

        Creates a new land with the specified name, description, and language(s).
        Also creates the corresponding directory structure for storing land data.

        Args:
            args: Namespace object containing command-line arguments. Required
                arguments are 'name' (land name) and 'desc' (description).
                Optional argument 'lang' specifies language(s) for the land.

        Returns:
            int: 1 if the land was created, 0 if a land of that name already
            exists (one line, `Land "<name>" already exists`, and nothing is
            written) or if the name is refused (`_land_name_refusal`, one
            line, `Land name refused: <reason>`).

        Notes:
            The language parameter can be a list or a single string. Multiple
            languages are stored as comma-separated values. Creates a directory
            at data_location/lands/{land_id} for storing land-specific files.
        """
        core.check_args(args, ('name', 'desc'))
        refusal = _land_name_refusal(args.name)
        if refusal:
            print('Land name refused: %s' % refusal)
            return 0
        # Store lang as comma-separated string
        raw_lang = getattr(args, 'lang', None)
        if isinstance(raw_lang, list):
            lang_str = ",".join(raw_lang) or 'fr'
        elif raw_lang:
            lang_str = str(raw_lang)
        else:
            lang_str = 'fr'
        # Parse --fullhtml option (default FALSE for new lands)
        fullhtml_raw = core.get_arg_option('fullhtml', args, set_type=str, default=None)
        store_html = fullhtml_raw.upper() == 'TRUE' if fullhtml_raw else False
        try:
            land = model.Land.create(
                name=args.name,
                description=args.desc,
                lang=lang_str,
                fullhtml=store_html)
        except IntegrityError:
            # The unique name is the expected cause; any other constraint
            # keeps its traceback.
            if model.Land.get_or_none(model.Land.name == args.name) is None:
                raise
            print('Land "%s" already exists' % args.name)
            return 0
        os.makedirs(os.path.join(settings.data_location, 'lands/%s') % land.id, exist_ok=True)
        html_status = "enabled" if store_html else "disabled"
        print(f'Land "{args.name}" created (fullhtml={html_status})')
        return 1

    @staticmethod
    def addterm(args: core.Namespace):
        """Add terms to a land's dictionary.

        Adds one or more terms to the specified land's dictionary with automatic
        lemmatization. After adding terms, recalculates relevance scores for all
        expressions in the land.

        Args:
            args: Namespace object containing command-line arguments. Required
                arguments are 'land' (land name) and 'terms' (comma-separated
                list of terms to add).

        Returns:
            int: 1 if terms were added successfully, or if no term is given
                (nothing to do: no relevance recomputation), 0 if land not
                found.

        Notes:
            Each term is stemmed to create a lemma using the core.stem_word
            function, once per language of the land (sprint-multilang): a
            land with lang='fr,en' creates one Word per language for each
            term, so the dictionary holds the union of fr+en lemmas. After
            adding terms, land_relevance is called to update expression
            scores based on the new dictionary. A term the dictionary of the
            land already holds for each of its languages is announced as
            `already in land`, not as created.
        """
        core.check_args(args, ('land', 'terms'))
        land = model.Land.get_or_none(model.Land.name == args.land)
        if land is None:
            print('Land "%s" not found' % args.land)
        else:
            terms = core.split_arg(args.terms)
            if not terms:
                print('No term given — nothing to do')
                return 1
            land_langs = [code.strip().lower() for code in
                          str(land.lang or 'fr').split(',')
                          if code.strip()] or ['fr']
            for term in terms:
                linked = False
                with model.DB.atomic():
                    for lang in land_langs:
                        lemma = ' '.join([core.stem_word(w, lang) for w in term.split(' ')])
                        word, _ = model.Word.get_or_create(
                            term=term, lang=lang, defaults={'lemma': lemma})
                        _, created = model.LandDictionary.get_or_create(
                            land=land.id, word=word.id)
                        linked = linked or created
                    if linked:
                        print('Term "%s" created in land %s' % (term, args.land))
                    else:
                        print('Term "%s" already in land %s' % (term, args.land))
            core.land_relevance(land)
            return 1
        return 0

    @staticmethod
    def relemm(args: core.Namespace):
        """Re-lemmatize a land's dictionary using the land's language(s).

        Retro-fit verb (sprint-multilang, D5) for lands created before
        multilingual stemming: their terms were lemmatized with the French
        stemmer regardless of the land language. This verb rebuilds one
        Word per (term, lang) for every language of the land, relinks the
        LandDictionary, purges Words no longer linked to any land, then
        recomputes relevance for the whole land.

        Args:
            args: Namespace object containing command-line arguments.
                Required argument is 'name' (land name).

        Returns:
            int: 1 if re-lemmatization completed, 0 if land not found.

        Notes:
            Idempotent: running it twice yields the same dictionary and
            the same relevance scores.
        """
        core.check_args(args, 'name')
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0
        land_langs = [code.strip().lower() for code in
                      str(land.lang or 'fr').split(',')
                      if code.strip()] or ['fr']
        terms = sorted({str(w.term) for w in core.get_land_dictionary(land)})
        if not terms:
            print(f'No terms in land "{args.name}" dictionary — nothing to do')
            return 1
        print(f'Re-lemmatizing {len(terms)} term(s) for language(s): {", ".join(land_langs)}')
        with model.DB.atomic():
            model.LandDictionary.delete().where(model.LandDictionary.land == land).execute()
            for term in terms:
                for lang in land_langs:
                    lemma = ' '.join(core.stem_word(w, lang) for w in term.split(' '))
                    word, created = model.Word.get_or_create(
                        term=term, lang=lang, defaults={'lemma': lemma})
                    if not created and str(word.lemma) != lemma:
                        word.lemma = lemma
                        word.save()
                    model.LandDictionary.get_or_create(land=land.id, word=word.id)
            orphans = (model.Word.delete()
                       .where(model.Word.id.not_in(
                           model.LandDictionary.select(model.LandDictionary.word)))
                       .execute())
            if orphans:
                print(f'Purged {orphans} orphan word(s) no longer linked to any land')
        print('Dictionary re-lemmatized, recomputing relevance '
              '(may take a while on large lands)...')
        core.land_relevance(land)
        return 1

    @staticmethod
    def addurl(args: core.Namespace):
        """Add URLs to a land.

        Adds one or more URLs to the specified land as expressions. URLs can
        be provided directly as a comma-separated string or loaded from a file.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'land' (land name). At least one of 'urls'
                (comma-separated URLs) or 'path' (file path containing URLs)
                must be provided.

        Returns:
            int: 1 if URLs were processed successfully, none given included
                and URLs already in the land included (a replay is not a
                failure), 0 if land not found, if the file cannot be read
                (one line on stderr, nothing added) or if URLs were given and
                every one was refused (not crawlable, or removed from this
                land).

        Notes:
            URLs from the file are read line by line with UTF-8 encoding, so
            a URL holding a comma stays whole there (`--urls` splits on the
            comma). Each URL is added via core.add_expression which handles
            URL normalization and domain extraction. Each non-blank URL given
            gets one line: `Added URL: <url> to land <L>` for a creation,
            `Already in land: <url>` for an address the land already holds
            (before the call, or given twice in it), `Refused URL: <url>
            (removed from this land|not crawlable)` for a refusal. Then
            `<N> URLs created in land <L>` (creations only) and
            `<M> URLs already in land <L>, <K> refused`.
        """
        from .url_normalizer import normalize_url
        core.check_args(args, 'land')
        land = model.Land.get_or_none(model.Land.name == args.land)
        if land is None:
            print('Land "%s" not found' % args.land)
        else:
            created = present = refused = 0
            # Each URL given, with its line when it comes from the file.
            urls: List[Tuple[str, Optional[int]]] = []
            if args.urls:
                urls += [(url, None) for url in core.split_arg(args.urls)]
            if args.path:
                try:
                    with open(args.path, 'r', encoding='utf-8') as file:
                        urls += [(text, number) for number, text
                                 in enumerate(file.read().splitlines(), 1)]
                except (OSError, UnicodeDecodeError) as exc:
                    print('--path: cannot read the file (%s)' % exc.__class__.__name__,
                          file=sys.stderr)
                    return 0
            for url, line in urls:
                # A blank line of the file is not a URL given.
                if not url.strip():
                    continue
                # The same normalization as add_expression, read before it
                # runs: it returns the row it finds as well as the one it
                # creates.
                stored = normalize_url(url)
                known = model.Expression.select().where(
                    (model.Expression.url == stored)
                    & (model.Expression.land == land)).exists()
                if not core.add_expression(land, url):
                    refused += 1
                    if line is not None and not url.startswith(('http://', 'https://')):
                        # The file may be another than the one meant: what it
                        # holds is not printed.
                        print(f"Refused line {line}: not an http(s) address")
                        continue
                    removed = core._removed_from_land(land, stored)
                    reason = 'removed from this land' if removed else 'not crawlable'
                    print(f"Refused URL: {redact_url(url)} ({reason})")
                elif known:
                    present += 1
                    print(f"Already in land: {redact_url(url)}")
                else:
                    created += 1
                    print(f"Added URL: {redact_url(url)} to land {args.land}")
            print('%s URLs created in land %s' % (created, args.land))
            print('%s URLs already in land %s, %s refused'
                  % (present, args.land, refused))
            return 0 if _nothing_succeeded(created + present, refused) else 1
        return 0

    @staticmethod
    def urlist(args: core.Namespace):
        """Retrieve URLs from SerpAPI and add them to land expressions.

        Fetches search results from SerpAPI (Google, Bing, or DuckDuckGo) for
        the specified query and adds the resulting URLs to the land. Supports
        date range filtering and pagination.

        Args:
            args: Namespace object containing command-line arguments. Required
                arguments are 'name' (land name) and 'query' (search query).
                Optional arguments include 'engine' (search engine), 'lang'
                (language), 'gl' (country restriction, Google only — absent
                by default so searches are language-scoped), 'datestart' and
                'dateend' (date range), 'timestep' (time window for date
                ranges), 'sleep' (delay between requests), and 'progress'
                (enable progress output).

        Returns:
            int: 1 if URLs were retrieved successfully, 0 if API key missing,
                land not found, or invalid engine specified.

        Notes:
            Requires settings.serpapi_api_key or MWI_SERPAPI_API_KEY environment
            variable. Date filtering is only supported for Google and DuckDuckGo
            engines. For existing URLs, updates title and published_at if not
            already set. Uses the earlier date when multiple dates are available.

            The command is traced as one `searchquery` (strategy `urlist`,
            providers `serpapi:<engine>`, dates of the whole period), however
            many date windows it is cut into. The row is written with the
            first window and brought up to date by each next one (results,
            SerpAPI usage, windows done and failed), so that an interruption
            only costs the window under way; `completed_at` is set when every
            window ended without error. Each stored URL has one
            `searchresultlog` (its best rank) and one `expressionquery` row.
            Prints `[urlist] query id=<n>` once. An URL already in the land
            under its normalized form counts as skipped.
        """
        import datetime
        import json
        from .url_normalizer import normalize_url
        core.check_args(args, ('name', 'query'))

        # The SerpAPI adapter's own lookup (C4c, X15), so that `search check`
        # says what this verb finds: UPPER first (env, then settings), then
        # the legacy snake_case settings key and MWI_* env var.
        from .search.providers.serpapi import SerpApiProvider, _resolve_api_key
        api_key = _resolve_api_key(settings)
        if not api_key:
            print('[urlist] SerpAPI key missing — set SERPAPI_API_KEY '
                  '(settings or env) or the legacy settings.serpapi_api_key / '
                  'MWI_SERPAPI_API_KEY')
            return 0

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0

        # CLI stores languages as a list; keep the first entry for the request.
        # When --lang is not provided, inherit the land's primary language
        # (sprint-multilang, A7).
        lang_list = getattr(args, 'lang', None)
        if isinstance(lang_list, str):
            lang_list = [code.strip() for code in lang_list.split(',')
                         if code.strip()]
        if isinstance(lang_list, list) and lang_list:
            lang = lang_list[0]
        else:
            lang = str(land.lang or 'fr').split(',')[0].strip() or 'fr'
        engine = (getattr(args, 'engine', 'google') or 'google').lower()
        # Engine validity and date-filter capability come from the SerpApiRouter,
        # which is the single source of truth for supported SerpAPI engines.
        from .serpapi_router import SearchRouter as SerpApiRouter, _build_windows
        if engine not in SerpApiRouter.engines():
            supported = ', '.join(sorted(SerpApiRouter.engines()))
            print(f'[urlist] Unsupported engine "{engine}" — choose {supported}')
            return 0
        provider = SerpApiRouter.get(engine)

        # Optional country restriction (Google `gl`). Absent by default:
        # searches are scoped by language only (hl + lr).
        gl = (getattr(args, 'gl', None) or '').strip() or None

        datestart = getattr(args, 'datestart', None)
        dateend = getattr(args, 'dateend', None)
        timestep = getattr(args, 'timestep', 'week') or 'week'
        sleep_seconds = core.get_arg_option('sleep', args, set_type=float, default=1.0)

        progress_requested = bool(getattr(args, 'progress', False))
        has_date_range = bool(datestart and dateend)
        if has_date_range and not provider.supports_date_filter:
            date_engines = sorted(
                e for e in SerpApiRouter.engines()
                if SerpApiRouter.get(e).supports_date_filter
            )
            print(
                '[urlist] datestart/dateend filters are only supported with '
                + ' or '.join(f'--engine={e}' for e in date_engines)
            )
            return 0
        want_progress = progress_requested or has_date_range

        added = 0
        skipped = 0
        # The one `searchquery` of the command, created with the first window,
        # and what SerpAPI did for it, added up window after window.
        sq: Any = None
        usage: Dict[str, Any] = {}
        # Provider label of the dated route, in `providers_requested` and in
        # each `searchresultlog.providers`.
        route = f'serpapi:{engine}'

        def persist_window(window_start, window_end, results, outcome):
            """Insert one window's SERP results, then add it to the trace of
            the query in one transaction: the `searchquery` (created by the
            first window), a `searchresultlog` and an `expressionquery` row
            (depth 0) per stored URL. `outcome` is None for a patched fetch
            that returned a plain list: its usage is unknown. Returns
            (added, skipped) for the window."""
            nonlocal added, skipped, sq
            batch_added = 0
            batch_skipped = 0
            # Stored URL → [best rank, title, expression], in arrival order.
            pending: Dict[str, list] = {}
            for arrival, item in enumerate(results, start=1):
                url = item.get('link')
                if not url:
                    batch_skipped += 1
                    continue

                raw_date = item.get('date') if provider.parses_result_dates else None
                published_at = core.parse_serp_result_date(raw_date) if raw_date else None

                # Existence is read on the stored form, as add_expression
                # and `land addurl` do (D5): the raw link missed a page
                # known under its normalized URL and counted it new.
                known = model.Expression.select().where(
                    (model.Expression.land == land)
                    & (model.Expression.url == normalize_url(url))).exists()
                expression = core.add_expression(land, url)
                if not expression:
                    batch_skipped += 1
                    continue
                # A known row keeps its title; the earlier date wins. Only
                # the columns set here are written: the row was loaded
                # whole, and another writer may have changed the rest.
                title = item.get('title')
                written = []
                if title and not expression.title:
                    expression.title = title
                    written.append(model.Expression.title)
                if published_at:
                    earliest = core.prefer_earlier_datetime(
                        expression.published_at, published_at)
                    if earliest != expression.published_at:
                        expression.published_at = earliest
                        written.append(model.Expression.published_at)
                if written:
                    expression.save(only=written)
                if known:
                    batch_skipped += 1
                else:
                    batch_added += 1

                # Rank returned by SerpAPI, else the arrival order.
                position = item.get('position')
                rank = position if isinstance(position, int) else arrival
                key = str(expression.url)
                if key in pending:
                    pending[key][0] = min(pending[key][0], rank)
                else:
                    pending[key] = [rank, title, expression]

            # The trace of the window is written at once; the pages above
            # were saved one by one, as before, so that a concurrent writer
            # is never held for the whole window.
            with model.DB.atomic():
                # found_at is a column of 018: naive UTC (X14), unlike the
                # local times of the older columns.
                found_at = datetime.datetime.now(
                    datetime.timezone.utc).replace(tzinfo=None)
                first = sq is None
                if first:
                    # The dates were checked by the search that got here.
                    period = (_build_windows(datestart, dateend, timestep)
                              if has_date_range else [])
                    sq = model.SearchQuery.create(
                        land=land,
                        query=args.query,
                        strategy='urlist',
                        language=lang,
                        num_requested=0,
                        created_at=outcome.started_at if outcome else launched_at,
                        date_from=_window_bound(period[0][0] if period else None),
                        date_to=_window_bound(period[-1][1] if period else None),
                        providers_requested=route,
                    )
                    if outcome is not None:
                        usage.update(name='serpapi', calls=0, errors=0, status='ok',
                                     monthly_quota=SerpApiProvider.monthly_quota)
                        if period:
                            usage['windows'] = {'step': timestep, 'asked': len(period),
                                                'done': 0, 'failed': 0}
                if outcome is not None:
                    usage['calls'] += outcome.calls
                    usage['errors'] += outcome.errors
                    if outcome.errors:
                        usage['status'] = outcome.status
                    if 'windows' in usage:
                        usage['windows']['done' if outcome.completed else 'failed'] += 1
                    sq.usage_report = json.dumps({'serpapi': usage})
                for url, (rank, title, expression) in pending.items():
                    log, created = model.SearchResultLog.get_or_create(
                        search_query=sq, url=url,
                        defaults={'title': title, 'providers': route,
                                  'rank_min': rank, 'expression': expression})
                    if not created and rank < log.rank_min:
                        log.rank_min = rank
                        log.save(only=[model.SearchResultLog.rank_min])
                    model.ExpressionQuery.get_or_create(
                        expression=expression, searchquery=sq,
                        defaults={'depth': 0, 'found_at': found_at})
                    sq.num_collected += created
                sq.save(only=[model.SearchQuery.num_collected,
                              model.SearchQuery.usage_report])
            if first:
                print(f'[urlist] query id={sq.id}', flush=True)
            added += batch_added
            skipped += batch_skipped
            return batch_added, batch_skipped

        def window_callback(window_start, window_end, results, outcome):
            # Persist each window as soon as it completes: an interruption
            # (Ctrl-C, crash, quota exhausted) only costs the in-flight window.
            batch_added, batch_skipped = persist_window(
                window_start, window_end, results, outcome)
            if want_progress:
                if window_start and window_end:
                    label = f'{window_start.isoformat()} → {window_end.isoformat()}'
                else:
                    label = 'no date filter'
                print(
                    f'[urlist] {label} — fetched {len(results)} results, '
                    f'+{batch_added} new, {batch_skipped} skipped',
                    flush=True,
                )

        scope = f'gl={gl}' if gl else 'no country restriction'
        if has_date_range:
            print(
                f'[urlist] {engine} — lang={lang}, {scope} — '
                f'windows {datestart} → {dateend} (step={timestep}), '
                'one progress line per window…',
                flush=True,
            )
        else:
            print(f'[urlist] {engine} — lang={lang}, {scope} — querying…', flush=True)

        launched_at = datetime.datetime.now()
        try:
            # Centralised helper handles pagination, date windows and error reporting.
            serp_results = core.fetch_serpapi_url_list(
                api_key=api_key,
                query=args.query,
                engine=engine,
                lang=lang,
                gl=gl,
                datestart=datestart,
                dateend=dateend,
                timestep=timestep,
                sleep_seconds=sleep_seconds,
                window_report_hook=window_callback
            )
        except core.SerpApiError as error:
            print(f'[urlist] {redact_text(error)}')
            if added or skipped:
                # Windows persisted before the failure stay in the land.
                print(
                    f'[urlist] kept before failure: {added} new URLs, '
                    f'{skipped} skipped — already saved in land {args.name}'
                )
            return 0

        # Real runs return [] — every window was persisted by the hook. A
        # patched fetch_serpapi_url_list returning a plain list (legacy
        # tests, external callers) is persisted here instead, as one query.
        if sq is None:
            persist_window(None, None, serp_results, None)
        if not usage.get('errors'):
            sq.completed_at = datetime.datetime.now()
            sq.save(only=[model.SearchQuery.completed_at])

        print(
            f'[urlist] Added {added} new URLs, skipped {skipped} (existing or invalid) for land '
            f'{args.name}')
        return 1

    @staticmethod
    def delete(args: core.Namespace):
        """Delete a land or expressions within it.

        Deletes either an entire land with all associated data, or selectively
        deletes expressions based on relevance threshold. Requires user
        confirmation before proceeding, unless 'force' is set.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional argument 'maxrel'
                (maximum relevance) filters expressions to delete; 'force'
                deletes without the confirmation; 'expect' is the count of
                the dry run.

        Returns:
            int: 1 if deletion completed successfully, 0 if land not found,
                user cancelled, the count is not the one expected, or a real
                `maxrel` or `prune_orphans` run is refused because the
                database file lacks a cascade to expression.

        Notes:
            If maxrel is provided and greater than 0, only deletes fetched
            expressions with relevance below the threshold. Otherwise, deletes
            the entire land and all related data (expressions, links, media,
            etc.) via recursive deletion. User must type 'Y' to confirm;
            a refusal prints `Aborted`. With force, no question is asked and
            stdin is not read: the announcement is printed with
            `(--force)` in place of the question; a dry run and the cascade
            refusal below hold all the same. With maxrel, protected pages
            (`model.protected`: coded, corrected, to review or assigned)
            are kept, and the announcement, in the dry run, in the prompt and
            under force, counts them. Deleting the whole land spares nothing;
            its announcement counts the protected pages, tagged contents,
            assigned pages and pages in the trash when there are any.
            --prune-orphans spares protected orphans.
            With --expect=N, nothing is deleted when the expressions to
            delete, orphans included, are no longer N; the dry run prints
            that count.
            The `maxrel` and `prune_orphans` deletes count on ON DELETE
            CASCADE: they are refused on a file where a key to expression
            does not cascade, and a dry run prints the warning.
        """
        core.check_args(args, 'name')
        # default=None, not 0: the command must tell "absent" (delete the whole
        # land, deliberate) from "0" (a filter that matches nothing, since
        # relevance is NULL or an integer >= 0). cli.py declares --maxrel with
        # nargs='?' const=0, so a bare `--maxrel` also arrives as 0.
        maxrel = core.get_arg_option('maxrel', args, set_type=int, default=None)
        prune = getattr(args, 'prune_orphans', False)
        dry = core.get_dryrun(args)
        do_vacuum = getattr(args, 'vacuum', False)
        # Read here, not by get_arg_option: a value that is no number must
        # refuse, never pass for an absent option and delete without a count.
        expect = getattr(args, 'expect', None)
        if expect is not None:
            if not str(expect).isdecimal():
                print('--expect takes the count of the dry run')
                return 0
            expect = int(expect)

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0

        if maxrel is not None and maxrel < 1:
            print("--maxrel must be >= 1 (strict filter relevance < maxrel); "
                  "use --maxrel=1 to drop relevance-0 pages, omit it to "
                  "delete the whole land")
            return 0

        # --maxrel and --prune-orphans delete expressions by a bare DELETE
        # and count on the cascades. Checked before the dry-run exit, so that
        # a simulation prints the warning too. Deleting the whole land is
        # recursive and does not need them.
        if (maxrel is not None or prune) and _cascades_missing() and not dry:
            return 0

        orphans = 0
        orphan_sample = []
        if prune:
            # Projected BEFORE the maxrel DELETE, and before the dry-run exit.
            orphans, orphan_sample = core.prune_orphan_expressions(
                land, dry_run=True, maxrel=maxrel or 0)

        # Announce the exact scope once, and reuse it for both the dry run and
        # the confirmation prompt: the two used to print the same sentence
        # whatever was about to happen.
        # Pages under the threshold; the protected ones are kept
        # (`model.protected`), and the announcement says how many.
        below = ((model.Expression.land == land)
                 & (model.Expression.relevance < (maxrel or 0))
                 & (model.Expression.fetched_at.is_null(False)))
        protected = model.protected()
        if maxrel is not None:
            n = model.Expression.select().where(below & ~protected).count()
            going = n + orphans
            kept = model.Expression.select().where(below & protected).count()
            scope = ('%d crawled expression(s) with relevance < %d in land "%s",'
                     ' %d protected page(s) kept' % (n, maxrel, args.name, kept))
            if prune:
                scope += " + %d uncrawled orphan(s)" % orphans
        elif prune:
            # --prune-orphans alone keeps the land: only its orphans go.
            scope = '%d uncrawled orphan(s) in land "%s"' % (orphans, args.name)
            going = orphans
        else:
            going = total = model.Expression.select().where(
                model.Expression.land == land).count()
            # No page is spared here: what researchers made of the land is
            # counted, when there is any.
            in_land = model.Expression.land == land
            made = (
                model.Expression.select().where(in_land & protected).count(),
                model.TaggedContent.select().join(model.Expression)
                .where(in_land).count(),
                model.ExpressionState.select().join(model.Expression)
                .where(in_land
                       & model.ExpressionState.assigned_to.is_null(False))
                .count(),
                model.RemovedExpression.select().where(
                    (model.RemovedExpression.land == land)
                    & model.RemovedExpression.payload.is_null(False)).count(),
            )
            if any(made):
                scope = ('the ENTIRE land "%s" and all its data (%d expression(s),'
                         ' of which %d protected, %d tagged content(s), %d assigned'
                         ' page(s), %d page(s) in the trash)'
                         % ((args.name, total) + made))
            else:
                scope = ('the ENTIRE land "%s" and all its data (%d expression(s))'
                         % (args.name, total))

        if dry:
            if maxrel is not None or not prune:
                print("[dry-run] %s would be deleted" % scope)
            if prune:
                print("[dry-run] %d uncrawled orphan(s) would be pruned" % orphans)
                for url, depth in orphan_sample:
                    print("    - [d%s] %s" % (depth, redact_url(url)))
            print("[dry-run] --expect=%d binds the deletion to this count" % going)
            return 1

        if expect is not None and going != expect:
            print('%d expression(s) to delete, %d expected: nothing deleted'
                  % (going, expect))
            return 0

        # --force skips the question, as for `embedding reset`, and prints
        # the announcement in its place; the dry run and the cascade check
        # above hold all the same.
        force = bool(getattr(args, 'force', False))
        if force:
            print("%s will be deleted (--force)" % scope)
        elif not core.confirm(
                "%s will be deleted, type 'Y' to proceed : " % scope):
            print('Aborted')
            return 0
        if maxrel is not None:
            query = model.Expression.delete().where(below & ~protected)
            deleted = query.execute()
            print("%d expression(s) deleted" % deleted)
        elif not prune:
            land.delete_instance(recursive=True)
            print("Land %s deleted" % args.name)
        if prune:
            count, _ = core.prune_orphan_expressions(land, dry_run=False)
            print("%d uncrawled orphan(s) pruned" % count)
        if do_vacuum:
            print("Running VACUUM (this may take a while on large databases)...")
            model.vacuum()
            print("VACUUM done")
        return 1

    @staticmethod
    def crawl(args: core.Namespace):
        """Crawl expressions in a land to fetch content.

        Fetches HTML content for unfetched expressions in the specified land,
        extracts metadata, discovers links, and identifies media. Uses async
        HTTP requests with configurable concurrency.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional arguments include
                'limit' (max URLs to fetch), 'http' (HTTP status filter), and
                'depth' (expression depth filter). 'query_id' crawls the pages
                of one search query of the land, down to 'max_depth' (0 to
                core.MAX_QUERY_DEPTH; default the `crawl_depth` stored for the
                query, else 1), or at one 'depth' from the query alone;
                'depth' and 'max_depth' are refused together, 'max_depth'
                without 'query_id'. 'llm' sets the OpenRouter gate of the run:
                absent, it is called as the settings say; 'false', never;
                'true', as the settings say (C4f, Q4).

        Returns:
            int: 1 if crawl completed successfully, nothing left to fetch
            included; 0 if land not found, if the scope of a query crawl is
            refused (before any write), if every expression attempted was
            an error, or if a write was lost to a lock held by another
            writer.

        Notes:
            Uses asyncio event loop for concurrent requests. Respects
            settings.parallel_connections for rate limiting. Extracts page
            title, content, outbound links, and media references. Updates
            expression metadata including HTTP status, fetch timestamp, and
            relevance scores. After the summary, the count of the links
            refused towards a removed or excluded address, when there is one,
            then, with `--llm=true` or as soon as the gate was asked, one line
            on its calls: `[crawl] llm calls=… yes=… no=… unreadable=… errors=…
            budget_skipped=… prompt_tokens=… completion_tokens=…`. A page
            costs one call at most, so 'limit' bounds them.
        """
        core.check_args(args, 'name')
        # C4d (Y2): the scope of a query crawl, refused before any write.
        query_id = core.get_arg_option('query_id', args, set_type=int, default=None)
        max_depth = core.get_arg_option('max_depth', args, set_type=int, default=None)
        depth = core.get_arg_option('depth', args, set_type=int, default=None)
        if query_id is not None and depth is not None:
            if max_depth is not None:
                print('--depth cannot be combined with --max-depth: one depth '
                      'from the query alone, or every depth down to one')
                return 0
            if not 0 <= depth <= core.MAX_QUERY_DEPTH:
                print('--depth must be between 0 and %d with --query-id'
                      % core.MAX_QUERY_DEPTH)
                return 0
        if max_depth is not None and query_id is None:
            print('--max-depth requires --query-id')
            return 0
        if max_depth is not None and not 0 <= max_depth <= core.MAX_QUERY_DEPTH:
            print('--max-depth must be between 0 and %d' % core.MAX_QUERY_DEPTH)
            return 0
        fetch_limit = core.get_arg_option('limit', args, set_type=int, default=0)
        if fetch_limit > 0:
            print('Fetch limit set to %s URLs' % fetch_limit)
        http_status = core.get_arg_option('http', args, set_type=str, default=None)
        if http_status is not None:
            print('Limited to %s HTTP status code' % http_status)
        if depth is not None:
            print('Only crawling URLs with depth = %s' % depth)

        # --retry-status: comma-separated codes for cascade backfill (sprint-403 Sprint 5)
        retry_raw = core.get_arg_option('retry_status', args, set_type=str, default=None)
        retry_status = None
        if retry_raw:
            retry_status = [s.strip() for s in retry_raw.split(',') if s.strip()]
            if retry_status:
                print('Retrying expressions with HTTP status in %s' % retry_status)
            else:
                retry_status = None

        # --retry-before: runs chained under one date never retry a page twice.
        before_raw = core.get_arg_option('retry_before', args, set_type=str, default=None)
        retry_before = None
        if before_raw is not None:
            if retry_status is None:
                print('--retry-before requires --retry-status')
                return 0
            try:
                retry_before = datetime.fromisoformat(before_raw)
            except ValueError:
                print('--retry-before is not an ISO date: %s' % before_raw)
                return 0
            if retry_before.tzinfo is not None:
                # `fetched_at` is written naive, on the local clock.
                retry_before = retry_before.astimezone().replace(tzinfo=None)

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0
        query = None
        if query_id is not None:
            query = model.SearchQuery.get_or_none(
                (model.SearchQuery.id == query_id) & (model.SearchQuery.land == land))
            if query is None:
                print('Search query %d not found in land "%s"' % (query_id, args.name))
                return 0
            if max_depth is None:
                max_depth = query.crawl_depth if query.crawl_depth is not None else 1

        # Resolve --fullhtml: CLI override > land default
        fullhtml_raw = core.get_arg_option('fullhtml', args, set_type=str, default=None)
        if fullhtml_raw is not None:
            store_html = fullhtml_raw.upper() == 'TRUE'
            source = "CLI"
        else:
            store_html = bool(land.fullhtml)
            source = "land default"
        # Sprint-html C — symmetric feedback so the user always sees which
        # policy will apply, including --fullhtml=FALSE override scenarios.
        print(f'Full HTML storage: {"ON" if store_html else "OFF"} (source: {source})')

        # --issuecrawl: True/False force the prompt of the LLM gate for this
        # run (None => settings.openrouter_issue_mode).
        issue_mode = core.get_issue_mode(args)
        # --llm (C4f, Q4): absent keeps the gate as the settings say; false
        # turns it off for this run, true allows it under the same settings.
        llm_option = core.get_arg_option('llm', args, set_type=str, default=None)
        llm_gate = None if llm_option is None else (
            llm_option.strip().lower() in ('true', '1', 'yes', 'on'))
        if llm_gate is False:
            print('OpenRouter gate: off for this run (--llm=false)')

        from . import llm_openrouter
        gate_before = llm_openrouter.run_counts()

        loop = _get_event_loop()
        lock_errors: List[Any] = []
        report: Dict[str, int] = {}
        results = loop.run_until_complete(core.crawl_land(
            land, fetch_limit, http_status, depth,
            store_html=store_html, retry_status=retry_status, retry_before=retry_before,
            issue_mode=issue_mode,
            lock_sink=lock_errors.append, query=query, max_depth=max_depth,
            report=report, llm=llm_gate))
        print("%d expressions processed (%d errors)" % results)
        if report.get('links_to_removed'):
            print('[crawl] %d link(s) to removed addresses' % report['links_to_removed'])
        gate = {key: count - gate_before[key]
                for key, count in llm_openrouter.run_counts().items()}
        if llm_gate or any(gate.values()):
            print('[crawl] llm ' + ' '.join(f'{key}={n}' for key, n in gate.items()))
        outcome = _lock_errors_outcome(len(lock_errors))
        return 0 if _nothing_succeeded(*results) else outcome

    @staticmethod
    def readable(args: core.Namespace):
        """Extract readable content using Mercury Parser pipeline.

        Uses Mercury Parser to extract clean, readable content from fetched
        expressions. Supports different merge strategies for combining Mercury
        results with existing data, and optional LLM validation.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional arguments include
                'limit' (max expressions to process), 'depth' (max expression
                depth), 'merge' (merge strategy), and 'llm' (enable LLM
                validation).

        Returns:
            int: 1 if processing completed successfully, nothing left to
            process included; 0 if land not found, if the merge strategy is
            not one of the three (before any work), if every expression
            attempted was an error, or if a write was lost to a lock held by
            another writer.

        Notes:
            Merge strategies: 'smart_merge' (default, intelligent fusion),
            'mercury_priority' (Mercury always overwrites), 'preserve_existing'
            (only fill empty fields); any other name is refused (C4e, Z4).
            LLM validation uses OpenRouter when enabled.
            On Windows, configures ProactorEventLoop for async operations.
            Delegates to readable_pipeline.run_readable_pipeline. After the
            summary, `[readable] <n> extraction failure(s)` counts the pages
            marked read without a text obtained, when there are any (Z5).
        """
        core.check_args(args, 'name')
        from .readable_pipeline import MergeStrategy

        # Récupération des paramètres
        fetch_limit = core.get_arg_option('limit', args, set_type=int, default=0)
        depth_limit = core.get_arg_option('depth', args, set_type=int, default=None)
        merge_strategy = core.get_arg_option('merge', args, set_type=str, default='smart_merge')
        strategies = [strategy.value for strategy in MergeStrategy]
        if merge_strategy not in strategies:
            print('--merge must be one of %s' % ', '.join(strategies))
            return 0
        llm_option = core.get_arg_option('llm', args, set_type=str, default='false')
        llm_enabled = str(llm_option).strip().lower() in ('true', '1', 'yes', 'on')

        if fetch_limit > 0:
            print(f'Fetch limit set to {fetch_limit} URLs')
        if depth_limit is not None:
            print(f'Depth limit set to {depth_limit}')
        print(f'Merge strategy: {merge_strategy}')
        print(f'OpenRouter validation: {"enabled" if llm_enabled else "disabled"}')

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0

        # Import du nouveau pipeline
        from .readable_pipeline import run_readable_pipeline

        # Configuration de l'event loop selon la plateforme
        if sys.platform == 'win32':
            asyncio.set_event_loop(asyncio.ProactorEventLoop())

        # --issuecrawl: True/False force the prompt of the LLM gate for this
        # run (None => settings.openrouter_issue_mode).
        issue_mode = core.get_issue_mode(args)

        loop = _get_event_loop()
        lock_errors: List[Any] = []
        failures: List[str] = []
        results = loop.run_until_complete(
            run_readable_pipeline(land, fetch_limit, depth_limit, merge_strategy,
                                  llm_enabled, issue_mode=issue_mode,
                                  lock_sink=lock_errors.append,
                                  failure_sink=failures.append)
        )

        print("%d expressions processed (%d errors)" % results)
        if failures:
            # Counted in `processed`, marked read: they never come back (D4).
            print('[readable] %d extraction failure(s)' % len(failures))
        outcome = _lock_errors_outcome(len(lock_errors))
        return 0 if _nothing_succeeded(*results) else outcome

    @staticmethod
    def export(args: core.Namespace):
        """Export land data in various formats.

        Exports expressions, links, nodes, media, or corpus data from the
        specified land in formats suitable for analysis, visualization, or
        processing.

        Args:
            args: Namespace object containing command-line arguments. Required
                arguments are 'name' (land name) and 'type' (export format).
                Optional argument 'minrel' (minimum relevance) filters
                expressions.

        Returns:
            int: 1 if at least one record was exported, 0 if land not found,
                invalid export type specified, or no record passed the
                filters ("No records to export"; the file is still written).

        Notes:
            Valid export types: 'pagecsv' (page metadata CSV), 'fullpagecsv'
            (full page content CSV), 'nodecsv' (nodes CSV), 'pagegexf' (page
            network GEXF), 'nodegexf' (node network GEXF), 'mediacsv' (media
            links CSV), 'corpus' (raw text corpus), 'pseudolinks' (embedding
            similarity links), 'pseudolinkspage' (page-level pseudolinks),
            'pseudolinksdomain' (domain-level pseudolinks), 'nodelinkcsv'
            (4 CSV files: pagesnodes, pageslinks, domainnodes, domainlinks),
            'nodesjson' (domain force-graph {nodes, links} JSON, with a
            per-domain corpus of {title, urlarticle, description,
            published_at} objects), 'pagesjson' (page force-graph {nodes,
            links} JSON, tags array + nested seorank), 'htmldump' (zip of
            raw stored HTML).

            --fullhtml=TRUE (nodelinkcsv only): write the raw-HTML closed
            link network instead of the MyWI one — 4 *fullhtml.csv files, in
            place of the 4 MyWI files, built from every <a href>
            of expression.html (requires a land crawled with --fullhtml).
            pageslinksfullhtml carries weight (anchor multiplicity) and in_mywi
            (1 if the edge also exists in ExpressionLink), enabling a direct
            comparison with the MyWI citation-link network.

            --resolve-twins=TRUE (nodelinkcsv only): re-attach body links
            stored towards an out-of-network twin of a corpus page (trailing
            slash, www, scheme or case variant, never crawled) to that page,
            in both networks. Absent or FALSE: historical output.

            'selectioncsv' and 'fullselectioncsv' (C4j): the columns of
            'pagecsv' and 'fullpagecsv' for the pages whose numbers the
            --path file gives, one per line, whatever their relevance. The
            file is required there, and refused by the other types.
        """
        minimum_relevance = 1
        core.check_args(args, ('name', 'type'))
        valid_types = ['pagecsv', 'fullpagecsv', 'nodecsv', 'pagegexf',
                       'nodegexf', 'mediacsv', 'corpus', 'pseudolinks',
                       'pseudolinkspage', 'pseudolinksdomain', 'nodelinkcsv',
                       'nodesjson', 'pagesjson', 'htmldump',
                       *core.Export.SELECTION_TYPES]

        if isinstance(args.minrel, int) and (args.minrel >= 0):
            minimum_relevance = args.minrel
            print("Minimum relevance set to %s" % minimum_relevance)

        # --fullhtml (modifier, not a type): when TRUE, nodelinkcsv emits the
        # raw-HTML link network files instead of the MyWI ones. CLI value is 'TRUE'/'FALSE'/None
        # (None = absent); 'FALSE' is not falsy-by-default, so parse explicitly.
        fullhtml_raw = core.get_arg_option('fullhtml', args, set_type=str, default=None)
        store_html = (fullhtml_raw is not None and fullhtml_raw.upper() == 'TRUE')

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
        else:
            if args.type in valid_types:
                ids = None
                id_file = core.get_arg_option('path', args, set_type=str, default=None)
                if args.type in core.Export.SELECTION_TYPES:
                    ids = core.read_ids_file(id_file)
                    if ids is None:
                        return 0
                elif id_file is not None:
                    print('--path goes with %s' % ', '.join(core.Export.SELECTION_TYPES))
                    return 0
                link_profile = core.get_arg_option('link_profile', args,
                                                   set_type=str, default=None)
                if link_profile and link_profile not in _link_profiles():
                    print('Unknown link profile "%s" [%s]'
                          % (link_profile, ', '.join(_link_profiles())))
                    return 0
                method = core.get_arg_option('method', args, set_type=str,
                                             default=None)
                twins_raw = core.get_arg_option('resolve_twins', args,
                                                set_type=str, default=None)
                resolve_twins = (twins_raw is not None
                                 and twins_raw.upper() == 'TRUE')
                try:
                    count = core.export_land(land, args.type, minimum_relevance,
                                             fullhtml=store_html, link_profile=link_profile,
                                             method=method, resolve_twins=resolve_twins,
                                             ids=ids)
                except LinkProfileError as exc:
                    print(exc)
                    return 0
                return 1 if count > 0 else 0
            print('Invalid export type "%s" [%s]' % (args.type, ', '.join(valid_types)))
        return 0

    @staticmethod
    def llm_validate(args: core.Namespace):
        """Perform bulk LLM validation for land expressions via OpenRouter.

        Validates expressions using an LLM to determine relevance based on
        readable content and land dictionary terms. Updates expressions with
        validation verdict and sets relevance to 0 for non-relevant content.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional arguments include
                'limit' (max expressions to validate) and 'force' (re-validate
                expressions previously marked as non-relevant).

        Returns:
            int: 1 if validation completed successfully, nothing to validate
                included; 0 if --dry-run is given (refused before any call),
                OpenRouter not enabled, configuration missing, land not
                found, or if every page sent got no verdict.

        Notes:
            Requires settings.openrouter_enabled=True, settings.openrouter_api_key,
            and settings.openrouter_model. Only processes expressions with
            readable content longer than settings.openrouter_readable_min_chars.
            Verdicts: 'oui' (relevant), 'non' (not relevant). With --force,
            re-validates previously rejected expressions. A page that the
            language gate rejects (`core.rejected_by_language`) is not sent,
            as in the crawl and `land readable --llm=true`; the summary counts
            it apart (`hors langue`), and `limit` does not count it.
            The run stops at the first page the run cap
            (`openrouter_max_calls_per_run`) refuses. After the summary, one
            line splits the pages sent and their tokens (C4f, Q6):
            `[llm validate] calls=… yes=… no=… unreadable=… errors=…
            budget_skipped=… prompt_tokens=… completion_tokens=…`, where
            `budget_skipped` counts the pages left by the cap (within
            `limit`, the language gate not applied to them).
        """
        core.check_args(args, 'name')
        if _dry_run_asked(args):
            # Nothing to simulate yet: refused rather than run for real.
            print('--dry-run is not supported by this verb')
            return 0

        # Configuration OpenRouter
        if not getattr(settings, 'openrouter_enabled', False):
            print('OpenRouter non activé (settings.openrouter_enabled=False) — abandon')
            return 0
        if not settings.openrouter_api_key or not settings.openrouter_model:
            print('OpenRouter: clé API ou modèle manquant — renseignez settings.openrouter_api_key '
                  'et openrouter_model')
            return 0

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
            return 0

        limit = core.get_arg_option('limit', args, set_type=int, default=0)
        force = bool(getattr(args, 'force', False))
        # --issuecrawl: True/False force the prompt of the gate for this run.
        # None => the gate falls back to settings.openrouter_issue_mode.
        issue_mode = core.get_issue_mode(args)

        # Expressions à valider: sans verdict ('oui'/'non') ET avec
        # readable non NULL et suffisamment long
        # Base condition on previous verdicts
        verdict_cond = (
            model.Expression.validllm.is_null(True)
            | model.Expression.validllm.not_in(['oui', 'non'])
        )
        # If --force, also include those previously marked as 'non'
        if force:
            verdict_cond = verdict_cond | (model.Expression.validllm == 'non')

        q = (model.Expression
             .select()
             .where(
                 (model.Expression.land == land)
                 & verdict_cond
                 & (
                     model.Expression.readable.is_null(False)
                     & (fn.LENGTH(model.Expression.readable)
                        >= getattr(settings, 'openrouter_readable_min_chars', 0))
                 )
             )
             .order_by(model.Expression.id))

        from . import llm_openrouter as llm

        total = 0
        updated = 0
        foreign = 0
        counts = {'yes': 0, 'no': 0, 'unreadable': 0, 'errors': 0, 'budget_skipped': 0}
        tokens_before = dict(llm.usage_totals)
        pages = list(q)
        for position, expr in enumerate(pages):
            # --limit counts the pages sent, not the pages selected: a page
            # the gate skips keeps no verdict and would hold its place at the
            # head of every later run.
            if limit and limit > 0 and total >= limit:
                break
            # The language gate first: a page outside the land's languages
            # scores 0 whatever the answer, so no call is paid for it.
            if core.rejected_by_language(expr):
                foreign += 1
                continue
            if llm.budget_reached():
                # Every later page would be refused too: stop, one line.
                left = len(pages) - position
                if limit and limit > 0:
                    left = min(left, limit - total)
                counts['budget_skipped'] = left
                print(f'OpenRouter budget reached for this run '
                      f'(openrouter_max_calls_per_run='
                      f'{settings.openrouter_max_calls_per_run}): '
                      f'{left} page(s) left without a call')
                break
            total += 1
            llm.last_no_verdict = None
            verdict = llm.is_relevant_via_openrouter(land, expr, issue_mode=issue_mode)
            if verdict is True:
                counts['yes'] += 1
                expr.validllm = 'oui'
                expr.validmodel = settings.openrouter_model
                expr.save(only=[model.Expression.validllm, model.Expression.validmodel])
                updated += 1
            elif verdict is False:
                counts['no'] += 1
                expr.validllm = 'non'
                expr.validmodel = settings.openrouter_model
                # Fixer la pertinence à 0 en cas de NON
                expr.relevance = 0
                expr.save(
                    only=[
                        model.Expression.validllm,
                        model.Expression.validmodel,
                        model.Expression.relevance])
                updated += 1
            elif llm.last_no_verdict == 'unreadable':
                counts['unreadable'] += 1
            else:
                # No verdict and no known cause (a failed call, or a gate
                # that skipped the page): an error, nothing written.
                counts['errors'] += 1

        print(f'Validation LLM terminée: examinées={total}, mises à jour={updated}, '
              f'hors langue={foreign}, modèle={settings.openrouter_model}, force={force}, '
              f'issuecrawl={issue_mode is True}')
        prompt_tokens = llm.usage_totals['prompt_tokens'] - tokens_before['prompt_tokens']
        completion_tokens = (llm.usage_totals['completion_tokens']
                             - tokens_before['completion_tokens'])
        print(f"[llm validate] calls={total} yes={counts['yes']} no={counts['no']} "
              f"unreadable={counts['unreadable']} errors={counts['errors']} "
              f"budget_skipped={counts['budget_skipped']} prompt_tokens={prompt_tokens} "
              f"completion_tokens={completion_tokens}")
        return 0 if _nothing_succeeded(updated, total - updated) else 1


class EmbeddingController:
    """Embedding feature controller"""

    @staticmethod
    def generate(args: core.Namespace):
        """Generate paragraphs and embeddings for a land.

        Extracts paragraphs from expression readable content and generates
        vector embeddings for each paragraph using the configured embedding
        provider.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional argument 'limit'
                restricts the number of expressions split into paragraphs, and
                bounds no cost; 'maxtexts' bounds the texts sent to the
                provider, the other paragraphs wait for the next run.

        Returns:
            int: 1 if generation completed successfully, 0 if land not found,
                if 'maxtexts' is no count, if a setting of the provider cannot
                be used, if its answer does not come or cannot be used, or if
                passages wait for a vector and none was received.

        Notes:
            Uses the embedding provider specified in settings (fake, http,
            openai, mistral, gemini, huggingface, or ollama). Paragraphs are
            created by splitting readable content. Embeddings are stored in
            the ParagraphEmbedding table. Displays counts of paragraphs and
            embeddings created.
        """
        core.check_args(args, 'name')
        limit = core.get_arg_option('limit', args, set_type=int, default=0)
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print(f'Land "{args.name}" not found')
            return 0
        # Read here, not by get_arg_option: a value that is no count must refuse,
        # never pass for an absent option and send every text.
        max_texts = getattr(args, 'maxtexts', None)
        if max_texts is not None:
            if not str(max_texts).isdecimal() or int(max_texts) == 0:
                print('--maxtexts takes a number of texts, 1 at least')
                return 0
            max_texts = int(max_texts)
        from .embedding_pipeline import Misconfigured, generate_embeddings_for_paragraphs
        try:
            created_p, created_e = generate_embeddings_for_paragraphs(
                land, limit_expressions=limit or None, max_texts=max_texts)
        except Misconfigured as e:
            print(f'[embedding generate] stopped by a setting: {redact_text(e)}')
            return 0
        except requests.RequestException as e:
            print(f'[embedding generate] stopped at the provider "{settings.embed_provider}": '
                  f'{redact_text(e)}')
            print('The vectors already computed are kept: run the command again to go on.')
            return 0
        print(f"Paragraphs created: {created_p}, embeddings created: {created_e}")
        # Nothing new while passages wait: the provider gave no vector at all.
        # Asked only then, and passage by passage: a list of all that have one
        # is read again for each passage once it no longer fits in memory.
        if not created_e:
            kept = model.ParagraphEmbedding.select(model.ParagraphEmbedding.paragraph).where(
                (model.ParagraphEmbedding.paragraph == model.Paragraph.id)
                & (model.ParagraphEmbedding.embedding != '[]'))
            missing = (model.Paragraph.select().join(model.Expression)
                       .where((model.Expression.land == land) & ~fn.EXISTS(kept)).count())
            if missing:
                print(f'[embedding generate] no vector received, {missing} passage(s) '
                      'without one')
                return 0
        return 1

    @staticmethod
    def similarity(args: core.Namespace):
        """Compute paragraph similarities within a land.

        Calculates similarity between paragraphs using cosine similarity,
        LSH (locality-sensitive hashing), or NLI (natural language inference)
        methods. Stores results as pseudolinks for network analysis.

        Args:
            args: Namespace object containing command-line arguments. Required
                argument is 'name' (land name). Optional arguments include
                'threshold' (similarity threshold), 'method' (similarity method),
                'topk' (top K similar paragraphs), 'lshbits' (LSH bits),
                'maxpairs' (maximum pairs to store), 'minrel' (minimum relevance),
                and 'backend' (NLI backend).

        Returns:
            int: 1 if similarity computation completed successfully, 0 if land
                not found, if its vectors come from several models, or if the
                NLI method has no model. Nothing is then deleted nor stored.

        Notes:
            Methods: 'cosine' (vector similarity), 'cosine_lsh' (LSH-based),
            'nli'/'ann+nli'/'semantic' (semantic similarity using cross-encoders).
            For NLI methods, delegates to semantic_pipeline. For cosine methods,
            delegates to embedding_pipeline. Results stored in ParagraphSimilarity.
        """
        core.check_args(args, 'name')
        threshold = core.get_arg_option('threshold', args, set_type=float, default=None)
        method = core.get_arg_option('method', args, set_type=str, default=None)
        top_k = core.get_arg_option('topk', args, set_type=int, default=None)
        lsh_bits = core.get_arg_option('lshbits', args, set_type=int, default=None)
        max_pairs = core.get_arg_option('maxpairs', args, set_type=int, default=None)
        minrel = core.get_arg_option('minrel', args, set_type=int, default=None)
        backend = core.get_arg_option('backend', args, set_type=str, default=None)
        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print(f'Land "{args.name}" not found')
            return 0
        from .embedding_pipeline import land_vector_models
        models = land_vector_models(land)
        if len(models) > 1:
            print(f"[embedding similarity] vectors of several models ({', '.join(models)}): "
                  "nothing computed. Run embedding reset, then embedding generate.")
            return 0
        if method and method.lower() in ('nli', 'ann+nli', 'semantic'):
            from .semantic_pipeline import NoNliModel, run_semantic_similarity
            try:
                count = run_semantic_similarity(
                    land,
                    backend=backend,
                    top_k=top_k,
                    minrel=minrel,
                    max_pairs=max_pairs,
                )
            except NoNliModel as e:
                print(f"[embedding similarity] {e}. The former relations are kept.")
                return 0
            print(f"NLI relations stored: {count}")
        else:
            from .embedding_pipeline import compute_paragraph_similarities
            count = compute_paragraph_similarities(
                land,
                threshold=threshold,
                method=method,
                top_k=top_k,
                lsh_bits=lsh_bits,
                minrel=minrel,
                max_pairs=max_pairs,
            )
            print(f"Similarities stored: {count}")
        return 1

    @staticmethod
    def check(args: core.Namespace):
        """Verify embedding and NLI environment and settings.

        Performs diagnostic checks on the embedding and NLI configuration,
        including provider settings, API keys, optional library availability,
        and database table presence. Provides suggestions for missing components.

        Args:
            args: Namespace object containing command-line arguments (unused
                but required for controller interface).

        Returns:
            int: 1 if all checks passed, 0 if critical issues detected.

        Notes:
            Checks embedding provider configuration (fake, http, openai, mistral,
            gemini, huggingface, ollama) and validates API keys. Verifies optional
            libraries (FAISS, sentence-transformers, transformers, torch) and
            database tables (Paragraph, ParagraphEmbedding, ParagraphSimilarity).
            Provides actionable suggestions for missing dependencies.
        """
        import importlib

        from .embedding_pipeline import PROVIDERS
        ok = True
        suggestions = []
        # Provider
        prov = getattr(settings, 'embed_provider', 'fake')
        model_name = getattr(settings, 'embed_model_name', '')
        print(f"Embedding provider: {prov}")
        print(f"Embedding model: {model_name}")
        if prov == 'http':
            url = getattr(settings, 'embed_api_url', '')
            print(f"HTTP API URL: {'set' if url else 'MISSING'}")
            if not url:
                ok = False
                suggestions.append("Set settings.embed_api_url for provider 'http'.")
        elif prov == 'openai':
            key = getattr(settings, 'embed_openai_api_key', '')
            print(
                f"OpenAI key: {'set' if key else 'MISSING'}; "
                f"base={redact_url(getattr(settings, 'embed_openai_base_url', ''))}")
            if not key:
                ok = False
                suggestions.append(
                    "Set settings.embed_openai_api_key or switch to 'fake' for offline tests.")
        elif prov == 'mistral':
            key = getattr(settings, 'embed_mistral_api_key', '')
            print(
                f"Mistral key: {'set' if key else 'MISSING'}; "
                f"base={redact_url(getattr(settings, 'embed_mistral_base_url', ''))}")
            if not key:
                ok = False
                suggestions.append("Set settings.embed_mistral_api_key or switch provider.")
        elif prov == 'gemini':
            key = getattr(settings, 'embed_gemini_api_key', '')
            print(
                f"Gemini key: {'set' if key else 'MISSING'}; "
                f"base={redact_url(getattr(settings, 'embed_gemini_base_url', ''))}")
            if not key:
                ok = False
                suggestions.append("Set settings.embed_gemini_api_key or switch provider.")
        elif prov == 'huggingface':
            key = getattr(settings, 'embed_hf_api_key', '')
            print(
                f"HF key: {'set' if key else 'MISSING'}; "
                f"base={redact_url(getattr(settings, 'embed_hf_base_url', ''))}")
            if not key:
                ok = False
                suggestions.append(
                    "Set settings.embed_hf_api_key (create a token at "
                    "huggingface.co/settings/tokens).")
        elif prov == 'ollama':
            print(f"Ollama base: {redact_url(getattr(settings, 'embed_ollama_base_url', ''))}")
            suggestions.append(
                "Ensure Ollama is running locally and the embedding model is pulled (e.g., 'ollama "
                "pull nomic-embed-text').")
        elif (prov or 'fake').lower() not in PROVIDERS:
            ok = False
            print("Unknown provider")
            suggestions.append(f"Set settings.embed_provider to one of {', '.join(PROVIDERS)}.")

        # ANN libs (FAISS only)
        try:
            importlib.import_module('faiss')
            print("FAISS: available")
        except Exception:
            print("FAISS: not installed (optional)")
            suggestions.append("pip install faiss-cpu   # optional ANN backend")

        # NLI libs
        try:
            importlib.import_module('sentence_transformers')
            print("sentence-transformers: available")
        except Exception:
            print("sentence-transformers: not installed (optional)")
            suggestions.append("pip install -U sentence-transformers   # enables Cross-Encoder NLI")
        try:
            importlib.import_module('transformers')
            print("transformers: available")
        except Exception:
            print("transformers: not installed (optional)")
            suggestions.append("pip install -U transformers            # core HF runtime")
        # Torch hint for CPU installs when using sentence-transformers
        try:
            importlib.import_module('torch')
        except Exception:
            # Only suggest if sentence-transformers is desired
            suggestions.append(
                "pip install -U torch torchvision torchaudio  # required by sentence-transformers")

        # DB tables presence
        try:
            _ = model.Paragraph.select().limit(1).count()
            _ = model.ParagraphEmbedding.select().limit(1).count()
            _ = model.ParagraphSimilarity.select().limit(1).count()
            print("DB tables: paragraph/embedding/similarity present")
        except Exception as e:
            print(f"DB tables: error {e}")
            ok = False
        if suggestions:
            print("\nNext steps (pip / config suggestions):")
            for s in suggestions:
                print(f"- {s}")
        return 1 if ok else 0

    @staticmethod
    def reset(args: core.Namespace):
        """Wipe embedding-related tables for a land or globally.

        Deletes paragraphs, embeddings, and similarities for a specific land
        or all lands. Cascades deletion through related tables. Requires
        confirmation for global reset.

        Args:
            args: Namespace object containing command-line arguments. Optional
                argument 'name' (land name) limits deletion to that land.

        Returns:
            int: 1 if reset completed successfully or no data to delete, 0 if
                land not found or user cancelled.

        Notes:
            When 'name' is provided, deletes only data for that land. Without
            'name', deletes ALL embedding data after user confirmation (type 'Y').
            Deletion is atomic and cascades: first similarities, then embeddings,
            finally paragraphs. Reports counts of deleted records.
        """
        land_name = getattr(args, 'name', None)
        if land_name == '':
            # An empty shell variable, not a request for every land.
            print('Empty --name: give the name of a land, or no --name for all of them')
            return 0
        if land_name:
            land = model.Land.get_or_none(model.Land.name == land_name)
            if land is None:
                print(f'Land "{land_name}" not found')
                return 0
            # Subquery of paragraphs for this land
            pids = (model.Paragraph
                    .select(model.Paragraph.id)
                    .join(model.Expression)
                    .where(model.Expression.land == land))
            pcount = pids.count()
            if pcount == 0:
                print(f'No paragraphs to delete for land {land_name}')
                return 1
            # Confirmation required (sprint-multilang, D-1); --force bypasses it
            force = bool(getattr(args, 'force', False))
            if not force and not core.confirm(
                    f"This will delete embeddings data for land '{land_name}' "
                    f"(paragraphs={pcount}). Type 'Y' to proceed: "):
                print('Aborted')
                return 0
            # Explicitly delete similarities, embeddings, then paragraphs
            with model.DB.atomic():
                sim_deleted = (model.ParagraphSimilarity
                               .delete()
                               .where((model.ParagraphSimilarity.source_paragraph.in_(pids)) |
                                      (model.ParagraphSimilarity.target_paragraph.in_(pids)))
                               .execute())
                emb_deleted = (model.ParagraphEmbedding
                               .delete()
                               .where(model.ParagraphEmbedding.paragraph.in_(pids))
                               .execute())
                par_deleted = (model.Paragraph
                               .delete()
                               .where(model.Paragraph.id.in_(pids))
                               .execute())
            print(
                f'Deleted land={land_name}: paragraphs={par_deleted}, embeddings={emb_deleted}, '
                f'similarities={sim_deleted}')
            return 1
        else:
            # Wipe all (requires confirmation)
            pc = model.Paragraph.select().count()
            ec = model.ParagraphEmbedding.select().count()
            sc = model.ParagraphSimilarity.select().count()
            total = pc + ec + sc
            if total == 0:
                print('No embedding-related rows to delete (database already clean)')
                return 1
            force = bool(getattr(args, 'force', False))
            if not force and not core.confirm(
                    f"This will delete ALL embeddings data (paragraphs={pc}, embeddings={ec}, "
                    f"similarities={sc}). Type 'Y' to proceed: "):
                print('Aborted')
                return 0
            with model.DB.atomic():
                sim_deleted = model.ParagraphSimilarity.delete().execute()
                emb_deleted = model.ParagraphEmbedding.delete().execute()
                par_deleted = model.Paragraph.delete().execute()
            print(
                f'Deleted ALL: paragraphs={par_deleted}, embeddings={emb_deleted}, '
                f'similarities={sim_deleted}')
            return 1


class DomainController:
    """
    Domain controller class
    """

    @staticmethod
    def crawl(args: core.Namespace):
        """Crawl domain-level metadata and information.

        Fetches and updates metadata for domains in the database. Processes
        domain homepage content and extracts relevant information.

        Args:
            args: Namespace object containing command-line arguments. Optional
                arguments include 'limit' (max domains to process) and 'http'
                (HTTP status filter).

        Returns:
            int: 1 indicating successful completion.

        Notes:
            Delegates to core.crawl_domains for the actual crawling logic.
            Displays the count of domains processed. Useful for updating domain
            metadata independently of expression crawling.
        """
        fetch_limit = core.get_arg_option('limit', args, set_type=int, default=0)
        http_status = core.get_arg_option('http', args, set_type=str, default=None)
        print("%d domains processed" % core.crawl_domains(fetch_limit, http_status))
        return 1


class TagController:
    """
    Tag controller class
    """

    @staticmethod
    def export(args: core.Namespace):
        """Export tag-related data for a land.

        Exports tags and tagged content from the specified land in various
        formats suitable for analysis or visualization.

        Args:
            args: Namespace object containing command-line arguments. Required
                arguments are 'name' (land name) and 'type' (export format).
                Optional argument 'minrel' (minimum relevance) filters tagged
                content.

        Returns:
            int: 1 if at least one row was exported, 0 if land not found,
                invalid export type specified, or no row passed the
                threshold ("No records to export"; the file still holds its
                header).

        Notes:
            Valid export types: 'matrix' (tag co-occurrence matrix), 'content'
            (tagged content snippets), 'citations' (snippets with their page,
            media, dates, place and coder). With 'citations' alone, --path
            gives the numbers of the excerpts to export, one per line: these
            and no other, whatever the relevance of their page. Delegates to
            core.export_tags for the actual export logic. Minimum relevance
            filter applies to the expressions containing the tagged content: an integer, 1 by
            default; an excerpt whose expression is below it, or has no
            relevance, is left out and counted on the `Tagged content` line.
        """
        minimum_relevance = 1
        core.check_args(args, ('name', 'type'))
        valid_types = ['matrix', 'content', 'citations']

        if isinstance(args.minrel, int) and (args.minrel >= 0):
            minimum_relevance = args.minrel
            print("Minimum relevance set to %s" % minimum_relevance)

        land = model.Land.get_or_none(model.Land.name == args.name)
        if land is None:
            print('Land "%s" not found' % args.name)
        else:
            if args.type in valid_types:
                ids = None
                id_file = core.get_arg_option('path', args, set_type=str, default=None)
                if id_file is not None:
                    if args.type != 'citations':
                        print('--path goes with citations')
                        return 0
                    ids = core.read_ids_file(id_file)
                    if ids is None:
                        return 0
                count = core.export_tags(land, args.type, minimum_relevance, ids=ids)
                return 1 if count > 0 else 0
            print('Invalid export type "%s" [%s]' % (args.type, ', '.join(valid_types)))
        return 0


class HeuristicController:
    """
    Heuristic controller class
    """

    @staticmethod
    def update(args: core.Namespace):
        """Recompute expression domains from settings.heuristics.

        Default (no flags): recompute every expression's domain from the URL
        heuristic alone (legacy global behaviour). Optional flags:

        - ``--land NAME``: restrict to one land (0 if the land is not found).
        - ``--limit N``: cap the expressions processed.
        - ``--html``: for opaque-platform hosts (settings.opaque_platforms),
          resolve the editorial entity from the page HTML (Expression.html)
          instead of the URL alone.
        - ``--fetch-missing``: when ``--html`` is set, fetch HTML on the fly for
          opaque-host expressions lacking stored html. Requires an explicit
          ``--limit`` to bound network I/O; the fetched HTML is used, not stored.

        Args:
            args: Namespace with optional ``land``, ``limit``, ``html``,
                ``fetch_missing``.

        Returns:
            int: 1 on success, 0 on a validation error (unknown land, or
            ``--fetch-missing`` without ``--html`` / without ``--limit``).
        """
        # A14/D-11: this verb takes --land, never --name. Refuse instead of
        # aliasing: with --name alone the land filter was silently dropped and
        # the command fell into its "every land" mode, rewriting
        # Expression.domain across the WHOLE database. Checked before any read.
        if getattr(args, 'name', None) and not getattr(args, 'land', None):
            print('heuristic update expects --land=LAND '
                  '(the --name option is not recognised here)')
            return 0

        use_html = bool(getattr(args, 'html', False))
        fetch_missing = bool(getattr(args, 'fetch_missing', False))
        # core.get_dryrun, not a hand-rolled read: bool("FALSE") is True, so
        # `--dry-run=FALSE` used to be taken for a simulation here (A06).
        dry_run = core.get_dryrun(args)
        limit = core.get_arg_option('limit', args, set_type=int, default=None)
        minrel = core.get_arg_option('minrel', args, set_type=int, default=None)
        land_name = getattr(args, 'land', None)

        land = None
        if land_name:
            land = model.Land.get_or_none(model.Land.name == land_name)
            if land is None:
                print('Land "%s" not found' % land_name)
                return 0

        if fetch_missing and not use_html:
            print('--fetch-missing requires --html')
            return 0
        if fetch_missing and not limit:
            print('--fetch-missing requires an explicit --limit to bound '
                  'network fetches')
            return 0

        html_map = {}
        author_map = {}
        if fetch_missing and not dry_run:  # dry-run stays offline
            loop = _get_event_loop()
            # oEmbed platforms (YouTube) first: --limit bounds each kind.
            author_map = loop.run_until_complete(
                core.fetch_missing_channels(land, limit, minrel))
            html_map = loop.run_until_complete(
                core.fetch_missing_opaque_html(land, limit, minrel))
            print(f'Volatile fetch: {len(html_map)} page(s) retrieved')

        core.update_heuristic(
            land, use_html=use_html, fetch_missing=fetch_missing,
            limit=(None if fetch_missing else limit), html_map=html_map,
            author_map=author_map, minrel=minrel, dry_run=dry_run)
        return 1


class SearchController:
    """Multi-API search router commands (`mywi.py search …`).

    All four verbs (`run`, `list`, `usage`, `check`) follow the existing
    controller convention: ``@staticmethod``, accept ``args: core.Namespace``,
    return ``int`` (1 = success, 0 = failure). Heavy imports (router,
    providers) are lazy so that unrelated commands do not pull aiohttp at
    process start.
    """

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _build_router():
        """Instantiate the router with every provider that is configured."""
        from .search import SearchRouter
        from .search.providers.searxng import SearxngProvider
        from .search.providers.brave import BraveProvider
        from .search.providers.serper import SerperProvider
        from .search.providers.serpapi import SerpApiProvider
        from .search.providers.tavily import TavilyProvider

        router = SearchRouter(
            timeout=getattr(settings, 'SEARCH_PROVIDER_TIMEOUT',
                            SearchRouter.DEFAULT_TIMEOUT))
        for cls in (SearxngProvider, BraveProvider, SerperProvider,
                    SerpApiProvider, TavilyProvider):
            try:
                router.register(cls())
            except Exception as exc:  # pragma: no cover — defensive
                print(f"[search] could not init {cls.__name__}: {redact_text(exc)}")
        return router

    @staticmethod
    def _all_providers():
        """Return the canonical (provider_name, class) list — used by `check`."""
        from .search.providers.searxng import SearxngProvider
        from .search.providers.brave import BraveProvider
        from .search.providers.serper import SerperProvider
        from .search.providers.serpapi import SerpApiProvider
        from .search.providers.tavily import TavilyProvider
        return [
            ("searxng", SearxngProvider),
            ("brave",   BraveProvider),
            ("serper",  SerperProvider),
            ("serpapi", SerpApiProvider),
            ("tavily",  TavilyProvider),
        ]

    @staticmethod
    def _resolve_strategy(args) -> str:
        """Resolve the strategy with sensible fallbacks.

        Order: CLI ``--strategy`` → ``settings.SEARCH_DEFAULT_STRATEGY``
        → ``"fallback"``.
        """
        strategy = getattr(args, 'strategy', None)
        if strategy:
            return strategy
        return getattr(settings, 'SEARCH_DEFAULT_STRATEGY', 'fallback')

    @staticmethod
    def _resolve_providers(args):
        """Parse the optional --providers CSV into a list (or None)."""
        raw = getattr(args, 'providers', None)
        if not raw:
            return None
        return [p.strip() for p in raw.split(',') if p.strip()]

    # ------------------------------------------------------------------
    # search check
    # ------------------------------------------------------------------

    @staticmethod
    def check(args: 'core.Namespace') -> int:
        """Display a per-provider configured/unconfigured status table, and warn
        of a SearXNG that receives the queries in clear on the internet."""
        from .search.providers.searxng import SearxngProvider

        print("Provider          Configured")
        print("-" * 32)
        for name, cls in SearchController._all_providers():
            try:
                ok = cls().is_configured()
            except Exception as exc:  # pragma: no cover — defensive
                ok = False
                print(f"{name:<17} ERROR ({redact_text(exc)})")
                continue
            mark = "yes" if ok else "no "
            print(f"{name:<17} {mark}")
        address = SearxngProvider().base_url
        if address.lower().startswith('http://') and local_network.reaches_public(address):
            print("Warning: SearXNG is asked over http at a public address: the queries "
                  "travel in clear. Use https, or an instance of your own network.")
        return 1

    # ------------------------------------------------------------------
    # search run
    # ------------------------------------------------------------------

    @staticmethod
    def run(args: 'core.Namespace') -> int:
        """Execute a multi-API search and persist its results into the Land.

        Required CLI args:
            --land   Land name.
            --query  Search query.

        Optional CLI args:
            --limit       Max URLs per provider (default 20).
            --strategy    'fallback' (default) or 'parallel'.
            --language    ISO 639-1 language code (default: the land's
                          primary language; 'fr' as last resort).
            --providers   Comma-separated whitelist.
        """
        land_name = getattr(args, 'land', None) or getattr(args, 'name', None)
        if not land_name:
            print('[search run] --land is required')
            return 0
        query = getattr(args, 'query', None)
        if not query:
            print('[search run] --query is required')
            return 0

        land = model.Land.get_or_none(model.Land.name == land_name)
        if land is None:
            print(f'Land "{land_name}" not found')
            return 0

        limit = core.get_arg_option('limit', args, set_type=int, default=20) or 20
        strategy = SearchController._resolve_strategy(args)
        # Default to the land's primary language (sprint-multilang, A7).
        language = (getattr(args, 'language', None)
                    or str(land.lang or 'fr').split(',')[0].strip().lower() or 'fr')
        provider_filter = SearchController._resolve_providers(args)

        router = SearchController._build_router()
        if not router.providers:
            print('[search run] no provider configured. Run `python mywi.py search check` to '
                  'diagnose.')
            return 0

        active = list(router.provider_names)
        if provider_filter:
            active = [n for n in active if n in provider_filter]
        print(f'[search run] strategy={strategy} providers=[{", ".join(active)}] '
              f'language={language} limit={limit}')
        # Providers asked for, as asked (lower case, first occurrence kept);
        # every registered provider when --providers is omitted.
        requested = provider_filter or list(router.provider_names)
        providers_requested = '+'.join(
            dict.fromkeys(name.lower() for name in requested))

        # The query starts now, before the providers answer (D7).
        import datetime
        launched_at = datetime.datetime.now()
        # Execute the asynchronous search synchronously from the controller.
        results = asyncio.run(router.search(
            query,
            strategy=strategy,
            num=limit,
            language=language,
            providers=provider_filter,
        ))

        usage_report = router.usage_report()
        sq = SearchController._persist_results(
            land=land,
            query=query,
            strategy=strategy,
            language=language,
            num_requested=limit,
            results=results,
            usage_report=usage_report,
            created_at=launched_at,
            providers_requested=providers_requested,
        )
        print(f'[search run] query id={sq.id}')

        new_urls, dup_urls = sq.metadata['new'], sq.metadata['duplicates']
        print(f'[search run] {len(results)} URLs from providers — '
              f'{new_urls} new in Land, {dup_urls} already present.')
        print(f'[search run] {sq.metadata["refused"]} refused '
              '(removed from this land or not crawlable).')
        print('[search run] usage report:')
        for name, snap in usage_report.items():
            print(f'  - {name:<10} calls={snap["calls"]} errors={snap["errors"]} '
                  f'status={snap["status"]} quota={snap["monthly_quota"]}')
        return 1

    @staticmethod
    def _persist_results(*, land, query, strategy, language,
                         num_requested, results, usage_report,
                         created_at=None, providers_requested=None):
        """Insert SearchQuery + per-result SearchResultLog, Expression and
        ExpressionQuery rows.

        ``created_at`` is the launch of the query (now when omitted);
        ``providers_requested`` the plus-joined providers asked for. Each
        stored result is tied to the query by one ``expressionquery`` row
        (depth 0), the provenance migration 018 reads.

        Returns the SearchQuery instance with an ad-hoc ``metadata`` dict
        (Python attribute, not persisted) tracking the new, duplicate and
        refused URL counts for the console summary.
        """
        import datetime
        import json
        from .search.utils import merge_into
        from .url_normalizer import normalize_url

        with model.DB.atomic():
            sq = model.SearchQuery.create(
                land=land,
                query=query,
                strategy=strategy,
                language=language,
                num_requested=num_requested,
                num_collected=0,
                usage_report=json.dumps(usage_report),
                created_at=created_at or datetime.datetime.now(),
                providers_requested=providers_requested,
            )

            new_urls = 0
            duplicates = 0
            refused = 0
            # A08: the router deduped on canonicalize_url, which keeps the
            # query string; add_expression then applies normalize_url, which
            # strips trackers, sorts parameters and unwraps Wayback. Two
            # results can therefore collapse onto ONE Expression, and
            # SearchResultLog is UNIQUE on (search_query, url) — the
            # IntegrityError used to roll back this whole transaction after
            # the provider quotas had been spent, storing nothing at all.
            # So: fold on the STORED url, then write the logs once.
            pending: dict = {}
            for r in results:
                if not r.url:
                    continue
                normalized = normalize_url(r.url) or r.url

                # Pre-check existence so we can report new vs. duplicate.
                pre_exists = model.Expression.get_or_none(
                    model.Expression.url == normalized,
                    model.Expression.land == land,
                ) is not None

                expression = core.add_expression(land, r.url)
                if not isinstance(expression, model.Expression):
                    # URL not crawlable (PDF, image, scheme filter, …) or
                    # removed from this land.
                    refused += 1
                    continue

                key = str(expression.url)
                if key in pending:
                    # The SearchResult objects are private copies made by
                    # merge_results, so folding mutates nothing shared.
                    merge_into(pending[key][0], r)
                    continue

                if pre_exists:
                    duplicates += 1
                else:
                    new_urls += 1
                pending[key] = (r, expression)

            # found_at is a column of 018: naive UTC (X14).
            found_at = datetime.datetime.now(
                datetime.timezone.utc).replace(tzinfo=None)
            for url, (r, expression) in pending.items():
                model.SearchResultLog.create(
                    search_query=sq,
                    url=url,
                    title=r.title,
                    snippet=r.snippet,
                    providers=r.providers or "",
                    rank_min=r.rank,
                    expression=expression,
                )
                model.ExpressionQuery.get_or_create(
                    expression=expression, searchquery=sq,
                    defaults={'depth': 0, 'found_at': found_at})

            sq.num_collected = len(pending)
            sq.completed_at = datetime.datetime.now()
            sq.save()

        sq.metadata = {'new': new_urls, 'duplicates': duplicates,
                       'refused': refused}
        return sq

    # ------------------------------------------------------------------
    # search list
    # ------------------------------------------------------------------

    @staticmethod
    def list(args: 'core.Namespace') -> int:
        """List previous search queries for a Land."""
        land_name = getattr(args, 'land', None) or getattr(args, 'name', None)
        if not land_name:
            print('[search list] --land is required')
            return 0
        land = model.Land.get_or_none(model.Land.name == land_name)
        if land is None:
            print(f'Land "{land_name}" not found')
            return 0

        rows = (model.SearchQuery
                .select()
                .where(model.SearchQuery.land == land)
                .order_by(model.SearchQuery.created_at.desc()))

        count = rows.count()
        if count == 0:
            print(f'[search list] no search query for Land "{land.name}"')
            return 1

        print(f'{"id":>4}  {"date":<19}  {"strategy":<10}  '
              f'{"lang":<4}  {"req":>4}  {"got":>4}  query')
        for sq in rows:
            date = sq.created_at.strftime("%Y-%m-%d %H:%M:%S") if sq.created_at else "-"
            print(f'{sq.id:>4}  {date:<19}  {sq.strategy:<10}  '
                  f'{sq.language:<4}  {sq.num_requested:>4}  '
                  f'{sq.num_collected:>4}  {sq.query}')
        return 1

    # ------------------------------------------------------------------
    # search delete
    # ------------------------------------------------------------------

    @staticmethod
    def delete(args: 'core.Namespace') -> int:
        """Delete a search query of a land and keep its pages.

        Required CLI args: --land, --query-id. The act, and the query each
        page came from, go to the journal (`trash.delete_query`).
        """
        land_name = getattr(args, 'land', None) or getattr(args, 'name', None)
        query_id = core.get_arg_option('query_id', args, set_type=int, default=None)
        if not land_name or query_id is None:
            print('[search delete] --land and --query-id are required')
            return 0
        return trash.delete_query(args, land_name, query_id)

    # ------------------------------------------------------------------
    # search usage
    # ------------------------------------------------------------------

    @staticmethod
    def usage(args: 'core.Namespace') -> int:
        """Aggregate the JSON ``usage_report`` columns of past queries."""
        import json
        land_name = getattr(args, 'land', None) or getattr(args, 'name', None)
        if not land_name:
            print('[search usage] --land is required')
            return 0
        land = model.Land.get_or_none(model.Land.name == land_name)
        if land is None:
            print(f'Land "{land_name}" not found')
            return 0

        agg: dict = {}
        for sq in model.SearchQuery.select().where(model.SearchQuery.land == land):
            if not sq.usage_report:
                continue
            try:
                report = json.loads(sq.usage_report)
            except (TypeError, ValueError):
                continue
            for name, snap in report.items():
                bucket = agg.setdefault(name, {
                    'calls': 0, 'errors': 0,
                    'last_status': snap.get('status'),
                    'monthly_quota': snap.get('monthly_quota'),
                })
                bucket['calls'] += int(snap.get('calls') or 0)
                bucket['errors'] += int(snap.get('errors') or 0)
                bucket['last_status'] = snap.get('status') or bucket['last_status']

        if not agg:
            print(f'[search usage] no usage report for Land "{land.name}"')
            return 1

        print(f'{"provider":<12} {"calls":>6} {"errors":>7} {"last_status":<16} {"quota":>6}')
        for name, snap in sorted(agg.items()):
            quota = snap['monthly_quota']
            quota_str = '-' if quota is None else str(quota)
            print(f'{name:<12} {snap["calls"]:>6} {snap["errors"]:>7} '
                  f'{snap["last_status"]:<16} {quota_str:>6}')
        return 1
