"""
Command Line Interface
"""
import argparse
import os
import sqlite3
from typing import Any
from .controller import (
    DbController,
    DomainController,
    LandController,
    HeuristicController,
    TagController,
    EmbeddingController,
    SearchController,
    _migration_module,
)
from .core import UsageError
from .fulltext import reindex as fulltext_reindex
from .transfer import copy as transfer_copy
from . import link_bench, link_study, provider_check, settings_view, trash, upkeep
from .serpapi_router import SearchRouter as SerpApiRouter


def command_run(args: Any):
    """Execute a command from arguments provided as dict or namespace.

    Converts dictionary arguments to argparse.Namespace if needed, then
    dispatches the command to the appropriate controller.

    Args:
        args: Command arguments as either a dictionary or argparse.Namespace
            object. If dict, it will be converted to Namespace.

    Returns:
        int: the controller's return code, 1 (success) or 0 (business
        failure). It used to be dropped, which is how `mywi.py` ended up
        exiting 0 on every failure (A09).

    Notes:
        This is the programmatic entry point for running commands without
        parsing command-line arguments. Useful for testing and embedding
        MyWI in other Python applications.
    """
    if isinstance(args, dict):
        args = argparse.Namespace(**args)
    return dispatch(args)


def command_input():
    """Parse command-line arguments and execute the corresponding command.

    Creates an ArgumentParser with all MyWebIntelligence command-line options,
    parses sys.argv, processes language arguments, and dispatches to the
    appropriate controller.

    Returns:
        int: the controller's return code, 1 (success) or 0 (business
        failure). `mywi.main()` turns it into the process exit code (A09).

    Notes:
        This is the main entry point for command-line usage. It supports
        nested commands (object, verb, optional subverb) and a wide range
        of options including land management, crawling, export, LLM
        validation, and embedding operations.

        Language arguments are automatically converted from comma-separated
        strings to lists for multi-language support.
    """
    parser = argparse.ArgumentParser(description='MyWebIntelligence Command Line Project Manager.')
    parser.add_argument('object',
                        metavar='object',
                        type=str,
                        help='Object to interact with '
                             '[db, domain, land, tag, embedding, heuristic, search, '
                             'settings]')
    parser.add_argument('verb',
                        metavar='verb',
                        type=str,
                        help='Verb depending on target object')
    # Optional sub-verb (e.g., `land llm validate`)
    parser.add_argument('subverb',
                        metavar='subverb',
                        type=str,
                        nargs='?',
                        help='Optional sub-verb for nested commands')
    parser.add_argument('--land',
                        type=str,
                        help='Name of the land to work with')
    parser.add_argument('--name',
                        type=str,
                        help='Name of the object')
    parser.add_argument('--desc',
                        type=str,
                        help='Description of the object')
    parser.add_argument('--type',
                        type=str,
                        help='Export type, see README for reference')
    parser.add_argument('--terms',
                        type=str,
                        help='Terms to add to request dictionnary, comma separated')
    parser.add_argument('--urls',
                        type=str,
                        help='URL to add to request, comma separated',
                        nargs='?')
    parser.add_argument('--path',
                        type=str,
                        help='Path to local file containing URLs (land addurl) or '
                             'numbers, one per line (land export of a selection, tag '
                             'export --type=citations, land remove, land medianalyse)',
                        nargs='?')
    parser.add_argument('--limit',
                        type=int,
                        help='Set limit of URLs to crawl',
                        nargs='?',
                        const=0)
    parser.add_argument('--minrel',
                        type=int,
                        help='Set minimum relevance threshold',
                        nargs='?',
                        const=0)
    parser.add_argument('--maxrel',
                        type=int,
                        help='Set maximum relevance threshold',
                        nargs='?',
                        const=0)
    parser.add_argument('--vacuum',
                        action='store_true',
                        default=False,
                        help='Run VACUUM after deletion to reclaim disk space (slow on large '
                             'databases)')
    parser.add_argument('--prune-orphans',
                        action='store_true',
                        default=False,
                        dest='prune_orphans',
                        help='For land delete: after the --maxrel deletion, also delete '
                             'uncrawled expressions left with no incoming link '
                             '(depth>0, fetched_at IS NULL). Combine with --dry-run to preview.')
    parser.add_argument('--html',
                        action='store_true',
                        default=False,
                        help='For heuristic update: resolve opaque-platform domains '
                             '(youtube, linkedin, mediapart...) from the page HTML '
                             '(canonical / og:url / JSON-LD author) instead of the URL.')
    parser.add_argument('--fetch-missing',
                        action='store_true',
                        default=False,
                        dest='fetch_missing',
                        help='For heuristic update --html: fetch HTML on the fly for '
                             'opaque-host expressions with no stored html. Requires an '
                             'explicit --limit to bound network fetches; not persisted.')
    parser.add_argument('--http',
                        type=str,
                        help='Limit crawling to specific http status (re crawling)',
                        nargs='?')
    parser.add_argument('--retry-status',
                        type=str,
                        dest='retry_status',
                        help='Comma-separated HTTP status codes to retry, ignoring fetched_at. '
                             'Example: "403,429,406". Useful to backfill the cascade '
                             'fallback (sprint-403) on previously crawled URLs.',
                        default=None,
                        nargs='?')
    parser.add_argument('--retry-before',
                        type=str,
                        dest='retry_before',
                        help='With --retry-status: only the pages last fetched before this '
                             'ISO date, so that runs chained under one date never retry a '
                             'page twice. Without an offset, the local time.',
                        default=None)
    parser.add_argument('--depth',
                        type=int,
                        help='Only crawl URLs with the specified depth (for land crawl); '
                             'with --query-id, the depth from the query, 0 to 3',
                        nargs='?')
    parser.add_argument('--query-id',
                        type=int,
                        dest='query_id',
                        help='For land crawl: crawl the pages of this search query of '
                             'the land only (its results, then the pages they link to, '
                             'level by level down to --max-depth, in one run). '
                             'With --depth, that depth alone. '
                             'For search delete: the query to delete; its pages stay.',
                        default=None)
    parser.add_argument('--max-depth',
                        type=int,
                        dest='max_depth',
                        help='For land crawl --query-id: depth aimed at from the query, '
                             '0 (its results only) to 3. Default: the depth of its last '
                             'crawl, else 1. Not with --depth.',
                        default=None)
    parser.add_argument('--fullhtml',
                        type=str,
                        help='Store raw HTML in database (TRUE/FALSE). '
                             'For land create: sets the default. '
                             'For land crawl: overrides land default if specified.',
                        nargs='?',
                        const='TRUE',
                        default=None)
    parser.add_argument('--mapping-out',
                        type=str,
                        dest='mapping_out',
                        help='For land normalize: write the old_id->new_id '
                             'mapping to PATH (CSV). Produced in --dry-run '
                             'too, where it describes the plan.',
                        default=None)
    parser.add_argument('--report',
                        type=str,
                        help='For land resolution|redomain|malformed|unshorten: write every row '
                             'of the report to PATH (CSV). For land linkcode: write '
                             'the codes there. For land linkbench: the outcome of '
                             'each link. For db copy: what the target could not hold '
                             'as it was (default: <target>.rejects.csv).',
                        default=None)
    parser.add_argument('--sheet',
                        type=str,
                        help='For land linkdraw: CSV to write, the frozen sample; '
                             'an existing file is refused. For land linkcode: the '
                             'sample to code. For land linkreference: the sample '
                             'the codes are those of.',
                        default=None)
    parser.add_argument('--manifest',
                        type=str,
                        help='For land linkdraw: JSON to write, the protocol, the '
                             'counts of each stratum and the fingerprints. For land '
                             'linkreference and land linkbench: their results.',
                        default=None)
    parser.add_argument('--codes',
                        type=str,
                        help='For land linkreference: JSON of the settled codes of '
                             'the sheet, with the population of each stratum.',
                        default=None)
    parser.add_argument('--reference',
                        type=str,
                        help='For land linkreference: file to write, the frozen '
                             'reference set; an existing file is refused. For land '
                             'linkbench: the reference set to measure on.',
                        default=None)
    parser.add_argument('--variant',
                        type=str,
                        help='For land linkbench: extraction to replay, '
                             'current (default, that of the crawl), md, html, '
                             'md+html or raw.',
                        default=None)
    parser.add_argument('--profile',
                        type=str,
                        help='For land linkbench: link kinds that count as kept, '
                             'citation (default), citation+reco or all.',
                        default=None)
    parser.add_argument('--partition',
                        type=str,
                        help='For land linkbench: half of the reference set to '
                             'measure on, tuning or decision. Required.',
                        default=None)
    parser.add_argument('--seed',
                        type=int,
                        help='For land linkdraw: seed of the draw (default: 42).',
                        default=None)
    parser.add_argument('--max-calls',
                        type=int,
                        dest='max_calls',
                        help='For land linkcode --method=llm: requests sent to '
                             'OpenRouter at most, retries included. Required.',
                        default=None)
    parser.add_argument('--link-profile',
                        type=str,
                        dest='link_profile',
                        help='For land export: which structural link kinds '
                             'belong to the exported network '
                             '(citation, citation+reco, all). '
                             'Never applies to the *fullhtml.csv files, which '
                             'are the whole-page comparator.',
                        default=None)
    parser.add_argument('--resolve-twins',
                        type=str,
                        dest='resolve_twins',
                        help='For land export nodelinkcsv (TRUE/FALSE): '
                             're-attach body links stored towards an '
                             'uncrawled URL variant of a corpus page '
                             '(trailing slash, www, scheme, case) to that '
                             'page. Default FALSE: historical output.',
                        nargs='?',
                        const='TRUE',
                        default=None)
    parser.add_argument('--lang',
                        type=str,
                        help='Language(s) of the project, comma-separated '
                             '(default: fr for land create; the land\'s '
                             'primary language for land urlist).',
                        default=None,
                        nargs='?')
    parser.add_argument('--merge',
                        type=str,
                        help='Merge strategy for readable, one of smart_merge, mercury_priority, '
                             'preserve_existing',
                        default='smart_merge',
                        nargs='?')
    # Absent (None) is not false for `land crawl`: its gate then follows the
    # settings, as before C4f; `land readable` and `land consolidate` read
    # absent as false.
    parser.add_argument('--llm',
                        type=str,
                        help='OpenRouter gate for this run (true|false): land readable and '
                             'land consolidate call it only with true (absent=false); '
                             'land crawl calls it as the settings say when absent, never '
                             'with false',
                        default=None)
    parser.add_argument('--query',
                        type=str,
                        help='Search query to fetch URLs from SerpAPI',
                        nargs='?')
    engine_choices = sorted(SerpApiRouter.engines())
    parser.add_argument('--engine',
                        type=str,
                        help='Search engine for urlist (' + '|'.join(engine_choices) + ')',
                        default='google',
                        choices=engine_choices,
                        nargs='?')
    parser.add_argument('--gl',
                        type=str,
                        help='Optional country restriction for SerpAPI Google urlist '
                             '(ISO 3166 code, e.g. us, fr). Default: none — searches '
                             'are scoped by language only (hl/lr)',
                        default=None,
                        nargs='?')
    parser.add_argument('--datestart',
                        type=str,
                        help='Start date (YYYY-MM-DD) for SerpAPI urlist filtering',
                        nargs='?')
    parser.add_argument('--dateend',
                        type=str,
                        help='End date (YYYY-MM-DD) for SerpAPI urlist filtering',
                        nargs='?')
    parser.add_argument('--timestep',
                        type=str,
                        help='Date window size when iterating between datestart/dateend '
                             '(day|week|month)',
                        default='week',
                        nargs='?')
    parser.add_argument('--progress',
                        action='store_true',
                        help='Display SerpAPI progress per date window')
    parser.add_argument('--sleep',
                        type=float,
                        help='Base delay (seconds) between SerpAPI calls to avoid rate limits',
                        default=1.0,
                        nargs='?')
    parser.add_argument('--threshold',
                        type=float,
                        help='Similarity threshold for embeddings',
                        nargs='?')
    parser.add_argument('--method',
                        type=str,
                        help='Similarity method (default: cosine). For land '
                             'linkcode: rules (default, free) or llm (paid)',
                        nargs='?')
    parser.add_argument('--backend',
                        type=str,
                        help='Similarity backend for ANN (bruteforce|faiss)',
                        nargs='?')
    parser.add_argument('--topk',
                        type=int,
                        help='Keep at most top-K neighbors per paragraph',
                        nargs='?')
    parser.add_argument('--lshbits',
                        type=int,
                        help='Number of LSH hyperplanes/bits (for cosine_lsh method)',
                        nargs='?')
    parser.add_argument('--maxtexts',
                        type=str,
                        help='For embedding generate: send at most N texts to the '
                             'provider; the other paragraphs wait for the next run',
                        default=None)
    parser.add_argument('--maxpairs',
                        type=int,
                        help='Max number of similarity pairs to insert (cap)',
                        nargs='?')
    parser.add_argument('--force',
                        action='store_true',
                        help='Force: re-validate previous "non" verdicts (land llm validate), '
                             'refresh existing data (land seorank), '
                             'skip confirmation (embedding reset, land delete, '
                             'land normalize, land reanalyze --suppress); land '
                             'delete and land normalize --dry-run still preview, '
                             'the other two read no --dry-run')
    # Same shape as --dry-run: a bare flag must not swallow the next flag.
    parser.add_argument('--issuecrawl',
                        type=str,
                        help='LLM gate: stricter "controversy analysis" prompt — keep only '
                             'editorial/position-taking pages on the project issue; drop '
                             'index/navigation and generic company-presentation pages. '
                             'TRUE (or bare) for this prompt, FALSE for the standard one, '
                             'absent: settings.openrouter_issue_mode '
                             '(land crawl | readable | consolidate | llm validate)',
                        nargs='?',
                        const='true',
                        default=None)
    # Media maintenance verbs (land media_stats / preview_deletion / reanalyze)
    parser.add_argument('--near',
                        type=int,
                        help='For land media_stats: also search near-duplicate '
                             'images within this Hamming distance on the dHash '
                             'fingerprint (0-64, try 5). Opt-in because the '
                             'search is quadratic; bounded by '
                             'settings.media_near_duplicate_max.',
                        nargs='?',
                        const=5)
    parser.add_argument('--minwidth',
                        type=int,
                        help='Minimum media width in pixels (default: settings.media_min_width)',
                        nargs='?')
    parser.add_argument('--minheight',
                        type=int,
                        help='Minimum media height in pixels (default: settings.media_min_height)',
                        nargs='?')
    parser.add_argument('--maxsize',
                        type=float,
                        help='Maximum media file size in MB '
                             '(default: settings.media_max_file_size)',
                        nargs='?')
    parser.add_argument('--suppress',
                        action='store_true',
                        help='For land reanalyze: delete non-conforming media after '
                             'confirmation, asked after the re-analysis '
                             '(--force: no confirmation)')
    # Simulation flag. ONE official spelling since 2026-09 (decision D-15):
    # the glued `--dryrun` was removed, argparse now rejects it with exit
    # code 2. Do not touch nargs/const/type: `--dry-run=FALSE` must stay a
    # real run, and a bare `--dry-run` must not swallow the next flag.
    parser.add_argument('--dry-run',
                        type=str,
                        dest='dry_run',
                        help='Preview without writing; accepted by land delete, '
                             'land normalize, heuristic update and '
                             'db fix_archive_domains, refused by land llm validate '
                             'and land seorank. TRUE (or bare) to '
                             'preview, FALSE/absent to apply.',
                        nargs='?',
                        const='TRUE',
                        default=None)
    parser.add_argument('--reset-status',
                        type=str,
                        dest='reset_status',
                        help='For land normalize: TRUE to clear http_status / fetched_at on '
                             'renamed expressions.',
                        nargs='?',
                        const='TRUE',
                        default=None)
    parser.add_argument('--verbose',
                        type=str,
                        help='For land normalize: TRUE to print one line per change.',
                        nargs='?',
                        const='TRUE',
                        default=None)
    # Trash (land remove|restore|purge)
    parser.add_argument('--ids',
                        type=str,
                        help='Comma-separated numbers: pages for land remove '
                             'and land consolidate (1 to 500, not with '
                             '--minrel), trash entries for land restore and '
                             'land purge.',
                        default=None)
    parser.add_argument('--all',
                        action='store_true',
                        default=False,
                        help='For land purge: every archive of the trash, expired '
                             'or not; --expect gives their number, --vacuum '
                             'compacts the file afterwards.')
    parser.add_argument('--missing',
                        action='store_true',
                        default=False,
                        help='For land medianalyse: only the images never analyzed, or '
                             'whose analysis failed.')
    parser.add_argument('--expect',
                        type=str,
                        help='For land remove: fingerprint of the preview; the '
                             'removal is refused when the pages changed since (with '
                             '--path, how many numbers the file holds). For '
                             'land reanalyze --suppress: the count of land '
                             'preview_deletion; nothing is analyzed again, and the '
                             'deletion is refused when the count changed since. '
                             'For land delete: the count its dry run prints, under '
                             'the same rule. For land redomain and land malformed: '
                             'the fingerprint of the dry run. For land linkcode and '
                             'land linkreference: that of the sheet. For land '
                             'linkbench: that of the reference set. For land '
                             'normalize: the fingerprint of the dry run, under the '
                             'same --limit and --reset-status.',
                        default=None)
    parser.add_argument('--by',
                        type=str,
                        help='For land remove|restore|purge|redomain|malformed, search delete: '
                             'opaque id of the account acting, written to the trash and journal.',
                        default=None)
    parser.add_argument('--by-name',
                        type=str,
                        dest='by_name',
                        help='For land remove|restore|purge|redomain|malformed, search delete: '
                             'name of the account acting (journal, citation).',
                        default=None)
    parser.add_argument('--to',
                        type=str,
                        help='For db copy: the corpus to create, a new .db file (SQLite) or a '
                             '.mwipg descriptor whose schema is empty (PostgreSQL).',
                        default=None)
    parser.add_argument('--db',
                        type=str,
                        help='Override the SQLite database path. Accepts any filename '
                             '(no need to be named mwi.db). Useful to operate on parallel '
                             'databases without setting MYWI_DATA_DIR.',
                        default=None)
    # Multi-API search router (search run|list|usage|check)
    parser.add_argument('--strategy',
                        type=str,
                        choices=['fallback', 'parallel'],
                        help='Orchestration strategy for `search run` '
                             '(fallback preserves quotas, parallel triangulates).',
                        default=None,
                        nargs='?')
    parser.add_argument('--language',
                        type=str,
                        help='Language code for `search run` (e.g. fr, en). '
                             'Default: the land\'s primary language.',
                        default=None,
                        nargs='?')
    parser.add_argument('--providers',
                        type=str,
                        help='Comma-separated whitelist of providers for `search run` '
                             '(e.g. "searxng,brave"), default all configured. For `settings '
                             'check`, the one provider to ask, also openrouter or seorank.',
                        default=None,
                        nargs='?')
    args = parser.parse_args()
    # Always convert lang to a list
    if hasattr(args, "lang") and isinstance(args.lang, str):
        args.lang = [code.strip() for code in args.lang.split(",")
                     if code.strip()]
    # Optional: switch the database before any model operation
    if getattr(args, 'db', None):
        _switch_database(args.db)
    return dispatch(args)


def _switch_database(db_path: str) -> None:
    """Re-bind the global Peewee database to the given file.

    Called from command_input when the user passes --db PATH: a SQLite file,
    or the descriptor of a PostgreSQL corpus (`model.use_database`).

    One that holds the tables of another program is refused, for every
    command: `db setup` would build the engine's own among them.
    """
    from . import model
    abs_path = os.path.abspath(db_path)
    if not os.path.exists(abs_path):
        raise SystemExit(f'--db: file not found: {abs_path}')
    if _is_foreign_database(abs_path):
        raise SystemExit(f'--db: not a MyWebIntelligence database: {abs_path}')
    model.use_database(abs_path)
    print(f'Using database: {abs_path}')


def _is_foreign_database(path: str) -> bool:
    """`is_foreign` of the migration module, on a file read without a write.

    False when it cannot be read: the command then says why, and `db setup`
    asks again.
    """
    migrate_module = _migration_module()
    if migrate_module is None:
        return False  # Every command that opens a database refuses to run.
    try:
        return migrate_module.is_foreign(path)
    except sqlite3.Error:
        return False


def _refresh_planner_statistics() -> None:
    """Give SQLite a chance to refresh its query-planner statistics.

    Nothing in MWI ever produced them: `ANALYZE` runs only inside migration
    013, and `db setup` builds the schema without going through migrations.
    A database that has never been analysed leaves the planner on its
    defaults, and the graph exports pay for it — measured on a 4 000-page
    land (2026-09-19): the edge query costs 7.02 s without statistics and
    0.27 s with them, and grows quadratically with the page count instead of
    linearly.

    `PRAGMA optimize` is the maintenance-free form: it re-analyses only the
    tables this connection actually queried, and only when their statistics
    are missing or stale (21-46 ms measured, a no-op otherwise). An ANALYZE
    in `db setup` would achieve nothing — SQLite writes no statistics for
    empty tables, which is exactly what a fresh schema has.

    Deliberately swallows its own failure. The statistics are an
    optimisation; a crawl that did its work must not be reported as failed
    because a PRAGMA could not take the write lock. The reason is printed,
    never hidden.

    It does not wait for another writer: the busy timeout is 0 for this one
    statement and restored after it. Under a held lock the command has
    already waited the full delay on its own writes, and a second delay
    bought nothing but a later "PRAGMA optimize skipped (database is
    locked)"; the next command refreshes the statistics.
    """
    from . import model
    if model.DB.is_closed() or model.on_postgresql():
        return  # PostgreSQL keeps its statistics itself (autovacuum).
    try:
        delay = model.DB.execute_sql('PRAGMA busy_timeout').fetchone()[0]
        model.DB.execute_sql('PRAGMA busy_timeout = 0')
        try:
            model.DB.execute_sql('PRAGMA optimize')
        finally:
            model.DB.execute_sql('PRAGMA busy_timeout = %d' % delay)
    except Exception as exc:
        print(f'PRAGMA optimize skipped ({exc})')


# The options that name a file to write. One already there is refused before any
# work: it may be a corpus, and a run may have been paid for.
_OUTPUT_OPTIONS = ('mapping_out', 'report', 'manifest')


def dispatch(args):
    """Dispatch parsed arguments to the appropriate application controller.

    Maps object-verb combinations to controller methods and handles nested
    commands (e.g., 'land llm validate'). Validates that the requested
    object and action exist before calling.

    Args:
        args: argparse.Namespace containing parsed command-line arguments.
            Must include 'object' and 'verb' attributes at minimum.

    Returns:
        int: the controller's return code, 1 (success) or 0 (business
        failure). Controllers never raise on invalid input, they return 0.
        Also 0, with no controller called, when `call` refuses a database
        that is not at the schema level of this code.

    Raises:
        UsageError: If the specified object is not recognized or if a nested
            command is missing its required subverb (a ValueError, exit
            code 2 through `mywi.main`).

    Notes:
        The controller mapping supports both flat commands (e.g., 'land list')
        and nested commands (e.g., 'land llm validate'). Nested commands
        require a subverb argument to identify the specific action.
    """
    for option in _OUTPUT_OPTIONS:
        target = getattr(args, option, None)
        if target and os.path.lexists(target):
            print(f"--{option.replace('_', '-')}: {target} already exists, name a new file")
            return 0
    controllers = {
        'db': {
            'setup': DbController.setup,
            'migrate': DbController.migrate,
            'fix_archive_domains': DbController.fix_archive_domains,
            'reindex': fulltext_reindex,
            'copy': transfer_copy,
        },
        'domain': {
            'crawl': DomainController.crawl
        },
        'land': {
            'list':     LandController.list,
            'create':   LandController.create,
            'delete':   LandController.delete,
            'crawl':    LandController.crawl,
            'readable': LandController.readable,
            'export':   LandController.export,
            'addterm':  LandController.addterm,
            'relemm':   LandController.relemm,
            'addurl':   LandController.addurl,
            'urlist':   LandController.urlist,
            'consolidate': LandController.consolidate,
            'normalize': LandController.normalize,
            'medianalyse': LandController.medianalyse,
            'media_stats': LandController.media_stats,
            'preview_deletion': LandController.preview_deletion,
            'reanalyze': LandController.reanalyze,
            'seorank':  LandController.seorank,
            # Trash of migration 018: archive, put back, empty.
            'remove':   trash.remove,
            'restore':  trash.restore,
            'purge':    trash.purge,
            # Upkeep of a land: measure, then repair what was previewed.
            'resolution': upkeep.resolution,
            'redomain': upkeep.redomain,
            'malformed': upkeep.malformed,
            'unshorten': upkeep.unshorten,
            # Study of link coding: a frozen sample, then its codes.
            'linkdraw': link_study.linkdraw,
            'linkcode': link_study.linkcode,
            # Its settled codes as a reference set, and the bench on it.
            'linkreference': link_bench.linkreference,
            'linkbench': link_bench.linkbench,
            # Nested commands for LLM features
            'llm': {
                'validate': LandController.llm_validate,
            },
        },
        'tag': {
            'export': TagController.export,
        },
        'embedding': {
            'generate': EmbeddingController.generate,
            'similarity': EmbeddingController.similarity,
            'check': EmbeddingController.check,
            'reset': EmbeddingController.reset,
        },
        'heuristic': {
            'update': HeuristicController.update
        },
        'search': {
            'run':   SearchController.run,
            'list':  SearchController.list,
            'delete': SearchController.delete,
            'usage': SearchController.usage,
            'check': SearchController.check,
        },
        'settings': {
            'show': settings_view.show,
            'check': provider_check.check,
        },
    }
    controller = controllers.get(args.object)
    if isinstance(controller, dict):
        action = controller.get(args.verb)
        # Support nested verbs: e.g. controllers['land']['llm']['validate']
        if isinstance(action, dict):
            subverb = getattr(args, 'subverb', None)
            if not subverb:
                raise UsageError("Missing sub-verb for nested command (e.g. 'land llm validate')")
            return call(action.get(subverb), args)
        return call(action, args)
    raise UsageError("Invalid object {}".format(args.object))


# (object, verb) of the commands that run without the schema level check: the
# two that bring a database to its level, and `search check`, `settings show`
# and `settings check`, which read the settings and never open the database.
_NO_LEVEL_CHECK = {('db', 'setup'), ('db', 'migrate'), ('search', 'check'),
                   ('settings', 'show'), ('settings', 'check')}


def call(func, args):
    """Execute a controller function with the provided arguments.

    Validates that the function is callable before execution and provides
    informative error messages if the action is invalid.

    Args:
        func: The controller method to execute. Must be a callable object.
        args: argparse.Namespace containing command arguments to pass to
            the controller method.

    Returns:
        The return value from the executed controller method, or 0 without
        executing it when the database is not at the schema level of this
        code (`DbController.schema_is_current` prints the reason).

    Raises:
        UsageError: If func is not callable, includes the attempted verb
            and object in the error message (a ValueError, exit code 2
            through `mywi.main`).

    Notes:
        This function serves as a safety wrapper around controller method
        calls, ensuring that only valid callable objects are invoked and
        providing clear error messages for debugging.

        The schema level is checked here, once per command and whatever the
        entry point. `db setup`, `db migrate`, `search check` and `settings
        show` are exempt (`_NO_LEVEL_CHECK`).
    """
    if callable(func):
        # After the validity test above, which needs no database, and before
        # the `try`: a refused database is not opened, so it receives neither
        # the command nor `PRAGMA optimize`.
        if ((args.object, args.verb) not in _NO_LEVEL_CHECK
                and not DbController.schema_is_current(
                    copying=(args.object, args.verb) == ('db', 'copy'))):
            return 0
        # The single point every executed command passes through, CLI and
        # programmatic alike — so the planner statistics are refreshed once
        # per command, whatever the entry point and even on failure.
        try:
            return func(args)
        finally:
            _refresh_planner_statistics()
    raise UsageError("Invalid action call {} on object {}".format(args.verb, args.object))
