"""
Core functions
"""
import os
import asyncio
import contextvars
import json
import math
import re
import signal
import sys
import time
import shutil
import zipfile
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import date, datetime, timedelta, timezone
from os import path
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple, Union
from urllib.parse import urlparse, urljoin, quote, unquote

import aiohttp
import nltk
import requests
from bs4 import BeautifulSoup
from nltk.tokenize import word_tokenize
from peewee import IntegrityError, JOIN, ModelSelect
import trafilatura

import settings
from . import body_links, link_context, local_network, shorteners
from . import model
from .export import DEFAULT_LINK_PROFILE, Export, longest_ending
from .platform_heuristics import PLATFORM_HEURISTICS as _PLATFORM_HEURISTICS
from .redaction import redact_domain, redact_text, redact_url


# Circuit breaker and fetch pipeline live in mwi.fetcher; re-exported here
# for backwards-compat (tests reach into core._ArchiveOrgBreaker).
from mwi.fetcher import (  # noqa: E402,F401
    _ArchiveOrgBreaker, archive_lookup_url, download_page, fetch_html, FetchResult, PAGE_HOOKS)

# SerpAPI routing lives in mwi.serpapi_router; re-exported here for backwards-compat
# (controller and tests still reach core.SerpApiError / core.fetch_serpapi_url_list).
# Note: the new multi-API search router lives under mwi/search/ (a separate package).
from mwi.serpapi_router import (  # noqa: E402
    SearchError, SearchRequest, WindowOutcome, run_search as _run_search)

# Legacy alias preserved so `except core.SerpApiError` keeps working.
SerpApiError = SearchError

# A lock sink receives the exceptions `model.is_lock_error` recognises.
_LockSink = Optional[Callable[[BaseException], None]]

# The sink of the crawl in progress. `crawl_land` binds its `lock_sink`
# argument here for the length of the call, so that a helper which catches
# every exception several frames below (the media rows of the content
# extraction) can still report a lock. A context variable
# rather than one more keyword on the worker: `crawl_land` calls it with a
# fixed set of keywords that its doubles mirror, and the tasks spawned by
# `gather` inherit the binding. Outside a crawl the value is None.
_CRAWL_LOCK_SINK: contextvars.ContextVar[_LockSink] = contextvars.ContextVar(
    'mwi_crawl_lock_sink', default=None)


# The sink of the links a crawl refused because their address was removed
# from the land or excluded (O13). Bound by `crawl_land` for the length of
# the call, like `_CRAWL_LOCK_SINK`: `link_expression` runs several frames
# below the batch, inside the save of a page. Outside a crawl, None.
_REMOVED_LINK_SINK: contextvars.ContextVar[
    Optional[Callable[[str], None]]] = contextvars.ContextVar(
    'mwi_crawl_removed_link_sink', default=None)


def _note_lock_error(exc: BaseException, lock_sink: _LockSink) -> None:
    """Hand ``exc`` to ``lock_sink`` when it is a lock failure.

    Called wherever a crawl or a consolidation counts or swallows an
    exception. Anything that is not a lock failure is left alone: it stays
    the page or extraction error it already was.
    """
    if lock_sink is not None and model.is_lock_error(exc):
        lock_sink(exc)


def _maybe_truncate_html(raw_html: str) -> str:
    """Truncate raw HTML to settings.fullhtml_max_size_kb if needed.

    Sprint-html E, hardened by sprint-multilang D-3: the cap is enforced
    in UTF-8 **bytes**, not characters — a multi-byte page can exceed the
    byte cap while staying under it in characters. Returns the original
    string when the cap is 0, missing or the body fits within the limit.
    Logs a one-line warning so operators can audit which URLs hit the cap.
    """
    cap_kb = getattr(settings, 'fullhtml_max_size_kb', 0) or 0
    if cap_kb <= 0 or not raw_html:
        return raw_html
    cap_bytes = cap_kb * 1024
    # UTF-8 encodes a character in at most 4 bytes: below cap/4 characters
    # the page necessarily fits — skip the encode cost for most pages.
    if len(raw_html) * 4 <= cap_bytes:
        return raw_html
    encoded = raw_html.encode('utf-8')
    if len(encoded) <= cap_bytes:
        return raw_html
    print(f"[fullhtml] Truncating HTML "
          f"({len(encoded) / 1024:.1f} KB > {cap_kb} KB cap)")
    return encoded[:cap_bytes].decode('utf-8', errors='ignore')


def _cleanup_nltk_resource(resource: str) -> bool:
    """Remove corrupted NLTK resource artifacts so they can be re-downloaded."""
    removed = False
    # Look for both directory and zip variants in every configured nltk data path
    candidates = []
    for base in list(nltk.data.path):
        tokenizers_dir = path.join(base, 'tokenizers')
        candidates.extend([
            path.join(tokenizers_dir, resource),
            path.join(tokenizers_dir, f"{resource}.zip"),
            path.join(tokenizers_dir, f"{resource}.pickle"),
        ])
    for candidate in candidates:
        if path.exists(candidate):
            try:
                if path.isdir(candidate):
                    shutil.rmtree(candidate)
                else:
                    os.remove(candidate)
                removed = True
            except Exception:
                pass
    return removed


def _ensure_nltk_tokenizers() -> bool:
    """Ensure required NLTK tokenizers are available with resilient SSL and local cache.

    This function attempts to download and configure NLTK tokenizers ('punkt' and
    'punkt_tab') needed for text processing. It configures SSL certificates for
    platforms with certificate store issues and caches data in the project folder.

    Returns:
        bool: True if tokenizers are found or successfully downloaded, False otherwise.

    Notes:
        - Caches NLTK data in the project's data_location/nltk_data directory.
        - Configures SSL using certifi to handle certificate issues on Windows/macOS.
        - Silently handles errors to allow fallback tokenizers to be used.
    """
    # Prefer caching into the project data folder
    try:
        nltk_dir = path.join(getattr(settings, 'data_location', 'data'), 'nltk_data')
        os.makedirs(nltk_dir, exist_ok=True)
        if nltk_dir not in nltk.data.path:
            nltk.data.path.append(nltk_dir)
    except Exception:
        pass

    # Harden SSL on platforms with broken cert stores (notably some Windows/macOS setups)
    try:
        import ssl
        import certifi
        os.environ.setdefault('SSL_CERT_FILE', certifi.where())
        # Ensure urllib uses certifi's CA bundle
        # Monkeypatching a private stdlib slot whose declared type is the
        # original function, not a zero-argument callable. Correct at
        # runtime (urllib calls it with no argument); the two ignores
        # carry their codes rather than rewrite a working workaround.

        def _certifi_default_context(*args, **kwargs):
            return ssl.create_default_context(cafile=certifi.where())

        ssl._create_default_https_context = _certifi_default_context
    except Exception:
        # If certifi/ssl tweak fails, we still attempt standard downloads
        pass

    ok = True
    for resource in ('punkt', 'punkt_tab'):
        try:
            nltk.data.find(f'tokenizers/{resource}')
            continue
        except Exception as exc:
            # If the resource exists but is corrupted, purge artifacts before re-downloading
            if isinstance(exc, zipfile.BadZipFile):
                _cleanup_nltk_resource(resource)
            try:
                nltk.download(resource, quiet=True)
                nltk.data.find(f'tokenizers/{resource}')
            except Exception:
                ok = False
    return ok


_NLTK_OK = _ensure_nltk_tokenizers()
if not _NLTK_OK:
    print("Warning: NLTK 'punkt'/'punkt_tab' not available; using a simple tokenizer fallback.")


def _simple_word_tokenize(text: str) -> List[str]:
    """Provide a simple unicode-aware fallback tokenizer.

    This lightweight tokenizer extracts letter sequences from the input text
    in any script (Latin, Cyrillic, Arabic, Greek, CJK, ...) and returns them
    as lowercase tokens.

    Args:
        text: The text to tokenize. Non-string inputs are converted to strings.

    Returns:
        list: A list of lowercase word tokens containing only letter sequences.

    Notes:
        - Used when NLTK's punkt tokenizer is unavailable, or for languages
          without a punkt model (see `_PUNKT_LANGS`).
        - `[^\\W\\d_]` matches unicode letters only (no digits, punctuation
          or underscore).
    """
    if not isinstance(text, str):
        text = str(text)
    # Keep only letter sequences, all unicode scripts included
    return re.findall(r"[^\W\d_]+", text.lower(), re.UNICODE)


def resolve_url(base_url: str, relative_url: str) -> str:
    """Resolve a relative URL to an absolute URL using the base URL.

    This function converts relative URLs to absolute URLs using urllib's urljoin.
    The case is kept: the path of a URL is case-sensitive, and many sites answer
    404 to the address of an image put in lowercase.

    Args:
        base_url: The base URL (typically the page URL containing the link).
        relative_url: The relative or absolute URL to resolve.

    Returns:
        str: The resolved absolute URL.

    Notes:
        - Already absolute URLs (starting with http:// or https://) are returned as-is.
        - Errors during resolution are logged and the relative URL is returned.
    """
    try:
        if relative_url.startswith(('http://', 'https://')):
            return relative_url
        return urljoin(base_url, relative_url)
    except Exception as e:
        print(f"Error resolving URL '{redact_url(relative_url)}' with base "
              f"'{redact_url(base_url)}': {redact_text(e)}")
        return relative_url


class UsageError(ValueError):
    """A command line the engine cannot run: an unknown object or verb, a
    missing sub-verb, a required argument absent.

    `mywi.main` turns it into exit code 2, the code of argparse, with the
    message on stderr and no traceback. A subclass of ValueError, so that
    callers which catch ValueError keep doing so; a ValueError raised
    anywhere else is not a usage error and keeps its traceback.
    """


def confirm(message: str) -> bool:
    """Confirm an action by requesting user input.

    This function displays a message to the user and expects 'Y' as confirmation.

    Args:
        message: The confirmation message to display to the user.

    Returns:
        bool: True if the user enters 'Y', False otherwise.

    Notes:
        - Only the exact character 'Y' (uppercase) confirms the action.
        - Any other input (including 'y', 'yes', etc.) returns False.
        - A closed stdin (no line to read, as when a pilot does not
          confirm) is a refusal too: `Aborted (no input)` is printed on a
          line of its own, after the prompt, instead of an EOFError.
    """
    try:
        return input(message) == 'Y'
    except EOFError:
        print('\nAborted (no input)')
        return False


def check_args(args: Namespace, mandatory) -> bool:
    """Validate that all required arguments are present in parsed input arguments.

    This function checks whether mandatory arguments are present and non-None in
    the provided Namespace object from argparse.

    Args:
        args: The argparse Namespace object containing parsed arguments.
        mandatory: A string or list of strings representing required argument names.

    Returns:
        bool: True if all mandatory arguments are present and non-None.

    Raises:
        UsageError: If any mandatory argument is missing or None (a
            ValueError, exit code 2 through `mywi.main`).

    Notes:
        - Accepts either a single string or list of strings for mandatory args.
        - Converts args Namespace to dictionary for validation.
    """
    args_dict = vars(args)
    if isinstance(mandatory, str):
        mandatory = [mandatory]
    for arg in mandatory:
        if arg not in args_dict or args_dict[arg] is None:
            raise UsageError('Argument "%s" is required' % arg)
    return True


def split_arg(arg: str) -> list:
    """Split an argument string using comma separator and return a filtered list.

    This function splits a comma-separated string into individual arguments,
    stripping whitespace and filtering out empty strings.

    Args:
        arg: A comma-separated string of arguments.

    Returns:
        list: A list of non-empty strings with leading/trailing whitespace removed.

    Notes:
        - Each element is stripped of leading and trailing whitespace
          first, then the empty ones are filtered out: `"climat, "` gives
          `["climat"]`, `"a, ,b"` gives `["a", "b"]`. A blank piece kept
          as a term had an empty lemma that matched every word boundary.
        - Inner whitespace is kept: a term of several words stays whole.
    """
    pieces = (a.strip() for a in arg.split(","))
    return [a for a in pieces if a]


def get_dryrun(args: Namespace) -> bool:
    """Read the dry-run flag whichever ATTRIBUTE carries it.

    The command line has exactly one spelling since 2026-09 (decision
    D-15): `--dry-run` (str 'TRUE', dest `dry_run`). The glued `--dryrun`
    was removed from the parser and argparse now rejects it.

    This helper nevertheless still accepts a `dryrun` attribute, and that
    is deliberate: controllers are called DIRECTLY with a Namespace all
    over the test suite (test_27, test_02, test_33, test_38, legacy), so
    dropping the tolerance would break those callers without buying the
    user anything. Do not "clean it up".

    Also note `--dry-run=FALSE` must stay a real run: a plain
    `bool(args.dry_run)` is wrong, bool("FALSE") is True.

    Returns:
        bool: True when a dry run was requested.
    """
    raw = getattr(args, 'dryrun', None)
    if raw is None or raw is False:
        raw = getattr(args, 'dry_run', None)
    if isinstance(raw, str):
        return raw.strip().upper() == 'TRUE'
    return bool(raw)


def get_issue_mode(args: Namespace) -> Optional[bool]:
    """Read `--issuecrawl`: the prompt of the OpenRouter gate for this run.

    True for the "controversy analysis" prompt (bare flag or TRUE), False
    for the standard one (FALSE), None to let the gate read
    `settings.openrouter_issue_mode` (flag absent). A bool False is read as
    absent: it is the `store_true` default that callers written before C4f
    pass in a Namespace.

    Raises:
        UsageError: For any other value, before any work.
    """
    raw = getattr(args, 'issuecrawl', None)
    if raw is None or raw is False:
        return None
    if raw is True:
        return True
    value = str(raw).strip().upper()
    if value in ('TRUE', 'FALSE'):
        return value == 'TRUE'
    raise UsageError('--issuecrawl takes TRUE or FALSE, not %r' % raw)


def get_arg_option(name: str, args: Namespace, set_type, default):
    """Retrieve and type-cast an optional argument value with a default fallback.

    This function extracts an optional argument from the parsed args, applies a
    type conversion function, and returns a default value if the argument is missing.

    Args:
        name: The name of the argument to retrieve.
        args: The argparse Namespace object containing parsed arguments.
        set_type: A callable to convert the argument value to the desired type.
        default: The default value to return if the argument is missing or None.

    Returns:
        The argument value converted using set_type, or the default value.

    Notes:
        - Returns default if argument is not present or is None.
        - set_type can be any callable (int, str, bool, custom function, etc.).
    """
    args_dict = vars(args)
    if (name in args_dict) and (args_dict[name] is not None):
        return set_type(args_dict[name])
    return default


def fetch_serpapi_url_list(
    api_key: str,
    query: str,
    engine: str = 'google',
    lang: str = 'fr',
    gl: Optional[str] = None,
    datestart: Optional[str] = None,
    dateend: Optional[str] = None,
    timestep: str = 'week',
    sleep_seconds: float = 1.0,
    progress_hook: Optional[Callable[[Optional[date], Optional[date], int], None]] = None,
    window_results_hook: Optional[Callable[[Optional[date], Optional[date], list], None]] = None,
    window_report_hook: Optional[
        Callable[[Optional[date], Optional[date], list, WindowOutcome], None]] = None
) -> List[Dict[str, Optional[Union[str, int]]]]:
    """Backwards-compatible wrapper around `mwi.serpapi_router.run_search`.

    Engine-specific behaviour, pagination, date windowing and HTTP plumbing now
    live in `mwi.serpapi_router`. This wrapper preserves the original signature
    so the controller and the legacy CLI tests (which patch
    `controller.core.fetch_serpapi_url_list`) keep working unchanged.

    Raises:
        SerpApiError: alias of `mwi.serpapi_router.SearchError`.
    """
    return _run_search(SearchRequest(
        api_key=api_key,
        query=query,
        engine=engine,
        lang=lang,
        gl=gl,
        datestart=datestart,
        dateend=dateend,
        timestep=timestep,
        sleep_seconds=sleep_seconds,
        progress_hook=progress_hook,
        window_results_hook=window_results_hook,
        window_report_hook=window_report_hook,
    ))


def parse_serp_result_date(value: Optional[str]) -> Optional[datetime]:
    """Parse the ``date`` field returned by SerpAPI organic results.

    The payload is inconsistent (absolute dates like ``Apr 2, 2024`` or
    relative strings such as ``2 days ago``). We normalise the string and try a
    series of lightweight parsing strategies. When parsing fails we return
    ``None`` so callers can skip the update gracefully.
    """

    if not value:
        return None

    normalized = value.strip()
    if not normalized:
        return None

    # Remove common prefixes and punctuation quirks.
    normalized = re.sub(r'(?i)^(updated|publié[e]?)[:\s-]+', '', normalized)
    normalized = normalized.replace('·', ' ')
    normalized = normalized.replace('\u2013', ' ').replace('\u2014', ' ')
    normalized = re.sub(r'\s+', ' ', normalized).strip(' .-')
    normalized = re.sub(r'(?i)\b([A-Za-z]{3,9})\.', r'\1', normalized)
    normalized = re.sub(r'(?<=\d)(st|nd|rd|th)', '', normalized, flags=re.IGNORECASE)

    # Try ISO formats first (SerpAPI sometimes emits them directly).
    iso_candidate = normalized.replace('Z', '+00:00')
    try:
        return datetime.fromisoformat(iso_candidate)
    except ValueError:
        pass

    for fmt in (
        '%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d',
        '%m/%d/%Y', '%d/%m/%Y', '%d.%m.%Y', '%m.%d.%Y',
        '%b %d, %Y', '%B %d, %Y', '%d %b %Y', '%d %B %Y'
    ):
        try:
            return datetime.strptime(normalized, fmt)
        except ValueError:
            continue

    lowered = normalized.lower()
    if lowered in {'today'}:
        return datetime.now()
    if lowered in {'yesterday'}:
        return datetime.now() - timedelta(days=1)

    relative_match = re.match(
        r'(?i)^(?:about\s+)?(\d+)\s+(minute|hour|day|week|month|year)s?\s+ago$',
        normalized)
    if relative_match:
        amount = int(relative_match.group(1))
        unit = relative_match.group(2).lower()

        delta_kwargs = {
            'minute': {'minutes': amount},
            'hour': {'hours': amount},
            'day': {'days': amount},
            'week': {'weeks': amount},
            'month': {'days': amount * 30},
            'year': {'days': amount * 365},
        }.get(unit)

        if delta_kwargs:
            return datetime.now() - timedelta(**delta_kwargs)

    return None


def prefer_earlier_datetime(
    current_value: Optional[datetime],
    candidate: Optional[datetime]
) -> Optional[datetime]:
    """Return the earliest non-null datetime between current and candidate values.

    This utility function compares two optional datetime values and returns the
    earlier one, handling None values gracefully.

    Args:
        current_value: The current datetime value, or None.
        candidate: The candidate datetime value to compare, or None.

    Returns:
        Optional[datetime]: The earlier of the two datetimes, or the non-None value
            if only one is provided, or None if both are None.

    Notes:
        - If both values are None, returns None.
        - If one value is None, returns the other value.
        - If both values are non-None, returns the earlier datetime.
    """

    if candidate is None:
        return current_value
    if current_value is None:
        return candidate
    return candidate if candidate < current_value else current_value


def publication_date(html: Optional[str], url: str) -> Optional[datetime]:
    """The day a page says it was published, or None.

    Trafilatura reads the metadata, the structured data, the address and the
    dated markup of the page. Its two guesses are off. The extensive search
    takes a year met anywhere for a date, and dated every video page of a
    network 1 January 2000. The search of a time in the code of the page
    finds the version of the site, the same day for all its pages: the
    scripts are dropped, but the structured data. An unknown date stays empty.
    """
    if not html:
        return None
    try:
        tree = trafilatura.load_html(html)
        if tree is None:
            return None
        for script in tree.xpath('//script[not(contains(@type, "+json"))]'):
            script.drop_tree()
        meta = trafilatura.extract_metadata(tree, default_url=url, extensive=False)
        return datetime.strptime(meta.date, '%Y-%m-%d') if meta and meta.date else None
    except Exception as e:
        print(f"Publication date not read for {redact_url(url)}: {redact_text(e)}")
        return None


def _date_expression(expression: model.Expression, html: Optional[str]) -> list:
    """Date a crawled page from its HTML; the earlier date wins, as with the
    results of a search. Returns the columns to add to the save of the row."""
    stored = expression.published_at
    if stored is not None and not isinstance(stored, datetime):
        return []
    earliest = prefer_earlier_datetime(stored, publication_date(html, str(expression.url)))
    if earliest == stored:
        return []
    expression.published_at = earliest
    return [model.Expression.published_at]


# Statuses of SEO Rank that refuse the key or the account (401, 402, 403):
# another try costs a request and changes nothing, so none is made.
SEORANK_NO_RETRY_STATUSES = (401, 402, 403)
# A run of `land seorank` stops after this many pages in a row without data:
# the service is down or refuses the key, and each page would cost up to
# `seorank_max_retries` requests and timeouts.
SEORANK_MAX_CONSECUTIVE_FAILURES = 5


def _mask_key(text: str, api_key: str) -> str:
    """`text` with every occurrence of `api_key` replaced by `***`."""
    return text.replace(api_key, '***') if api_key else text


def seorank_request_url(url: str, api_key: str) -> str:
    """The address asked of SEO Rank for the page `url`: it holds the key."""
    base_url = getattr(settings, 'seorank_api_base_url', '').strip()
    if not base_url:
        base_url = 'https://seo-rank.my-addr.com/api2/moz+sr+fb'

    # Unwrap archive.org URLs to get the original URL that Google indexes
    original_url = unwrap_archive_url(url)

    # API expects the raw URL path; keep common URL separators unescaped
    safe_url = quote(original_url, safe=':/?&=%')
    return f"{base_url.rstrip('/')}/{api_key}/{safe_url}"


def fetch_seorank_for_url(url: str, api_key: str) -> Optional[dict]:
    """Call the SEO Rank API for a single URL with retry logic and return the JSON payload.

    This function makes an HTTP request to the SEO Rank API to fetch metrics
    (Moz, SimilarWeb, Facebook) for a given URL. Implements exponential backoff
    retry logic for transient failures.

    Args:
        url: The URL to fetch SEO metrics for.
        api_key: The API key for authenticating with the SEO Rank service.

    Returns:
        Optional[dict]: A dictionary containing the JSON response from the API,
            or None if all retry attempts fail.

    Notes:
        - Automatically unwraps archive.org URLs to get the original URL for ranking.
        - Uses URL-safe encoding for the URL parameter.
        - Base URL: settings.seorank_api_base_url (`settings-example.py`
          ships 'https://seo-rank.my-addr.com/api2/sr+fb'); when the setting
          is absent or empty, 'https://seo-rank.my-addr.com/api2/moz+sr+fb'.
        - Timeout: settings.seorank_timeout (15 s in `settings-example.py`,
          30 s when the setting is absent).
        - Implements retry with exponential backoff (configurable via settings).
        - Max retries: settings.seorank_max_retries (default 3).
        - Backoff multiplier: settings.seorank_retry_backoff (default 2.0).
        - A status of SEORANK_NO_RETRY_STATUSES (401, 402, 403) is not retried.
        - The key is in the path of the address called: no message prints
          that address nor the text of an exception that may hold it, only
          the type of the exception and the page, the key masked (`***`)
          wherever it could appear (C4f, Q5).
    """
    timeout = getattr(settings, 'seorank_timeout', 30)
    max_retries = getattr(settings, 'seorank_max_retries', 3)
    backoff_multiplier = getattr(settings, 'seorank_retry_backoff', 2.0)

    request_url = seorank_request_url(url, api_key)
    page = redact_url(_mask_key(url, api_key))

    for attempt in range(1, max_retries + 1):
        try:
            response = requests.get(request_url, timeout=timeout)

            if response.status_code in SEORANK_NO_RETRY_STATUSES:
                print(f"[seorank] Refused with status {response.status_code} for {page} "
                      f"(not retried)")
                return None
            if response.status_code != 200:
                if attempt < max_retries:
                    print(f"[seorank] Status {response.status_code} for {page} "
                          f"(attempt {attempt}/{max_retries})")
                else:
                    print(
                        f"[seorank] Failed with status {response.status_code} for {page} after "
                        f"{max_retries} attempts")
                    return None
            else:
                # Success - parse JSON
                try:
                    return response.json()
                except ValueError as exc:
                    snippet = response.text[:120].replace('\n', ' ')
                    print(_mask_key(
                        f"[seorank] JSON decoding failed for {page}: {exc} "
                        f"(body preview: {redact_text(snippet)})", api_key))
                    return None

        except requests.Timeout as exc:
            if attempt < max_retries:
                wait_time = backoff_multiplier ** (attempt - 1)
                print(
                    f"[seorank] Timeout for {page} (attempt {attempt}/{max_retries}), retrying in "
                    f"{wait_time:.1f}s...")
                time.sleep(wait_time)
            else:
                print(f"[seorank] Timeout for {page} after {max_retries} attempts: "
                      f"{type(exc).__name__}")
                return None

        except requests.RequestException as exc:
            if attempt < max_retries:
                wait_time = backoff_multiplier ** (attempt - 1)
                print(
                    f"[seorank] HTTP error for {page} (attempt {attempt}/{max_retries}): "
                    f"{type(exc).__name__}, retrying in {wait_time:.1f}s...")
                time.sleep(wait_time)
            else:
                print(f"[seorank] HTTP error for {page} after {max_retries} attempts: "
                      f"{type(exc).__name__}")
                return None

    return None


def update_seorank_for_land(
    land: model.Land,
    api_key: str,
    limit: int = 0,
    depth: Optional[int] = None,
    http_status: Optional[str] = '200',
    min_relevance: int = 1,
    force_refresh: bool = False,
) -> tuple[int, int]:
    """Fetch SEO Rank data for land expressions and store the raw JSON payload.

    This function processes expressions in a land, fetches SEO metrics from the
    SEO Rank API, and stores the results in the database. Provides detailed
    progress tracking and statistics.

    Args:
        land: The Land object containing expressions to process.
        api_key: The API key for the SEO Rank service.
        limit: Maximum number of expressions to process (0 for unlimited).
        depth: Optional crawl depth filter (None for all depths).
        http_status: Filter by HTTP status code ('200', 'all', or specific code).
        min_relevance: Minimum relevance score filter (default 1).
        force_refresh: Whether to refresh existing seorank data (default False).

    Returns:
        tuple[int, int]: A tuple of (processed_count, updated_count) indicating
            how many expressions were processed and how many were successfully updated.

    Notes:
        - By default, only processes expressions without existing seorank data.
        - Use force_refresh=True to re-fetch data for all expressions.
        - Adds configurable delay between requests (settings.seorank_request_delay).
        - Filters by HTTP status (defaults to '200' if not specified).
        - Skips expressions with None relevance if min_relevance > 0.
        - Prints progress updates every 100 URLs with time estimates.
        - Stops after SEORANK_MAX_CONSECUTIVE_FAILURES pages in a row
          without data, with `[seorank] stopped after <k> consecutive
          failures` before the statistics (C4f, Q9).
        - Displays detailed statistics upon completion.
    """
    expressions = model.Expression.select().where(model.Expression.land == land)

    if depth is not None:
        expressions = expressions.where(model.Expression.depth == depth)

    # HTTP filter: default to 200 unless user explicitly requests otherwise.
    if http_status:
        http_status_normalized = http_status.strip().lower()
        if http_status_normalized not in ('all', 'any', 'none', ''):
            expressions = expressions.where(model.Expression.http_status == http_status.strip())

    if min_relevance is not None and min_relevance > 0:
        expressions = expressions.where(model.Expression.relevance >= min_relevance)

    if not force_refresh:
        expressions = expressions.where(model.Expression.seorank.is_null(True))

    expressions = expressions.order_by(model.Expression.id)
    if limit and limit > 0:
        expressions = expressions.limit(limit)

    # Get total count for progress tracking
    total_count = expressions.count()
    print(f"[seorank] Starting SEO Rank enrichment for land '{land.name}'")
    print(f"[seorank] Total URLs to process: {total_count}")

    if total_count == 0:
        print("[seorank] No expressions to process.")
        return 0, 0

    processed = 0
    updated = 0
    failed = 0
    consecutive_failures = 0
    sleep_seconds = max(0.0, float(getattr(settings, 'seorank_request_delay', 0)))

    start_time = time.time()

    for expression in expressions:
        processed += 1
        payload = fetch_seorank_for_url(str(expression.url), api_key)
        if payload is not None:
            expression.seorank = json.dumps(payload)
            expression.save(only=[model.Expression.seorank])
            updated += 1
            consecutive_failures = 0
        else:
            failed += 1
            consecutive_failures += 1

        # Progress update every 100 URLs
        if processed % 100 == 0 or processed == total_count:
            elapsed = time.time() - start_time
            avg_time_per_url = elapsed / processed
            remaining_urls = total_count - processed
            eta_seconds = remaining_urls * avg_time_per_url

            # Format ETA
            if eta_seconds < 60:
                eta_str = f"{eta_seconds:.0f}s"
            elif eta_seconds < 3600:
                eta_str = f"{eta_seconds/60:.0f}m"
            else:
                eta_str = f"{eta_seconds/3600:.1f}h"

            success_rate = (updated / processed * 100) if processed > 0 else 0
            print(f"[seorank] Progress: {processed}/{total_count} "
                  f"({processed/total_count*100:.1f}%) | "
                  f"Success: {updated} | Failed: {failed} | Success rate: {success_rate:.1f}% | "
                  f"ETA: {eta_str}")

        if consecutive_failures >= SEORANK_MAX_CONSECUTIVE_FAILURES:
            print(f"[seorank] stopped after {consecutive_failures} consecutive failures")
            break

        if sleep_seconds:
            time.sleep(sleep_seconds)

    # Final statistics
    total_time = time.time() - start_time
    success_rate = (updated / processed * 100) if processed > 0 else 0

    print("\n[seorank] ===== SEO Rank Enrichment Complete =====")
    print(f"[seorank] Land: {land.name}")
    print(f"[seorank] Total processed: {processed}")
    print(f"[seorank] Successful: {updated} ({success_rate:.1f}%)")
    print(f"[seorank] Failed: {failed} ({100-success_rate:.1f}%)")
    print(f"[seorank] Total time: {total_time/60:.1f} minutes ({total_time/3600:.2f} hours)")
    print(f"[seorank] Average time per URL: {total_time/processed:.2f}s")
    print("[seorank] ==========================================\n")

    return processed, updated


# ISO 639-1 -> NLTK Snowball stemmer names (sprint-multilang, D1)
_SNOWBALL_LANGS = {
    'ar': 'arabic',  'da': 'danish',   'de': 'german',    'en': 'english',
    'es': 'spanish', 'fi': 'finnish',  'fr': 'french',    'hu': 'hungarian',
    'it': 'italian', 'nl': 'dutch',    'no': 'norwegian', 'pt': 'portuguese',
    'ro': 'romanian', 'ru': 'russian', 'sv': 'swedish',
}
_stemmers: dict = {}

# ISO 639-1 -> punkt model names shipped in nltk_data/tokenizers/punkt_tab
# (sprint-multilang, D2). Languages without a punkt model (ar, hu, ro, ...)
# fall back to _simple_word_tokenize, which is unicode-aware.
_PUNKT_LANGS = {
    'cs': 'czech', 'da': 'danish', 'de': 'german', 'el': 'greek',
    'en': 'english', 'es': 'spanish', 'et': 'estonian', 'fi': 'finnish',
    'fr': 'french', 'it': 'italian', 'ml': 'malayalam', 'nl': 'dutch',
    'no': 'norwegian', 'pl': 'polish', 'pt': 'portuguese', 'ru': 'russian',
    'sl': 'slovene', 'sv': 'swedish', 'tr': 'turkish',
}


def stem_word(word: str, lang: str = 'fr') -> str:
    """Stem a word with the NLTK Snowball stemmer for the given language.

    Args:
        word: The word to stem.
        lang: ISO 639-1 language code (e.g. 'fr', 'en', 'de'). Regional
            variants ('en-US') are reduced to their base code. Defaults
            to 'fr' to preserve the historical French-only behaviour.

    Returns:
        str: The stemmed word in lowercase. For languages without a
            Snowball stemmer, returns the lowercased word unchanged
            (better no stemming than wrong-language stemming).

    Notes:
        - Stemmer instances are cached per language in `_stemmers`.
        - SnowballStemmer is imported lazily to preserve the `_NLTK_OK`
          fallback path when NLTK data is unavailable.
    """
    name = _SNOWBALL_LANGS.get((lang or 'fr').split('-')[0].strip().lower())
    if name is None:
        return word.lower()
    if name not in _stemmers:
        from nltk.stem.snowball import SnowballStemmer
        _stemmers[name] = SnowballStemmer(name)
    return str(_stemmers[name].stem(word.lower()))


def is_language_compatible(expression_lang: str, land_langs: str) -> bool:
    """Check if an expression's language is compatible with the land's accepted languages.

    This function parses comma-separated language lists and performs flexible language
    code matching. It handles language variants (e.g., 'fr' matches 'fr-FR') and
    returns True if at least one language from the expression is compatible with the
    land's accepted languages.

    Args:
        expression_lang: The language code from the expression (e.g., 'fr', 'en-US').
            May be empty or None.
        land_langs: Comma-separated list of accepted language codes for the land
            (e.g., 'fr,en,de'). May be empty or None.

    Returns:
        bool: True if the expression language is compatible with at least one land
            language, or if expression_lang is empty/None (to avoid blocking pages
            without lang attribute). False if there's a language mismatch.

    Examples:
        >>> is_language_compatible('fr', 'fr,en')
        True
        >>> is_language_compatible('fr-FR', 'fr')
        True
        >>> is_language_compatible('de', 'fr,en')
        False
        >>> is_language_compatible('', 'fr')
        True  # Empty lang doesn't block
        >>> is_language_compatible('en-US', 'en,fr')
        True

    Notes:
        - Language codes are compared case-insensitively.
        - Supports both exact matches ('fr' == 'fr') and variant matches ('fr-FR' matches 'fr').
        - If expression_lang is empty or None, returns True to avoid blocking pages
          that don't have a lang attribute in their HTML.
        - Whitespace in language codes is automatically stripped.
    """
    # If expression has no language info, don't block it
    # (some pages may not have lang attribute in HTML)
    if not expression_lang or not expression_lang.strip():
        return True

    # If land has no language restriction, accept all
    if not land_langs or not land_langs.strip():
        return True

    # Parse language lists (comma-separated)
    expr_langs = [lang.strip().lower() for lang in expression_lang.split(',') if lang.strip()]
    land_lang_list = [lang.strip().lower() for lang in land_langs.split(',') if lang.strip()]

    # Check if any expression language is compatible with any land language
    for expr_lang in expr_langs:
        for land_lang in land_lang_list:
            # Exact match
            if expr_lang == land_lang:
                return True
            # Variant match: 'fr-FR' matches 'fr', 'en-US' matches 'en'
            expr_base = expr_lang.split('-')[0]
            land_base = land_lang.split('-')[0]
            if expr_base == land_base:
                return True

    return False


def detect_content_language(text: str, html_lang: str = '') -> str:
    """Detect language from extracted text content, with HTML lang as fallback.

    Uses langdetect on the actual text content rather than relying on the
    <html lang> attribute, which can be wrong (e.g., Twitter/X always
    returns lang='en' regardless of tweet language).

    Args:
        text: The extracted readable text content.
        html_lang: The lang attribute from the HTML tag (fallback).

    Returns:
        str: Detected language code (e.g., 'fr', 'en'), or html_lang if
            detection fails, or empty string if nothing is available.
    """
    if not text or len(text.strip()) < 20:
        return html_lang

    try:
        from langdetect import detect, DetectorFactory
        DetectorFactory.seed = 0  # reproducible results
        detected = detect(text)
        return detected
    except Exception:
        return html_lang


class TimeoutException(Exception):
    """Custom exception for timeout handling."""
    pass


def _timeout_handler(signum, frame):
    """Signal handler for SIGALRM timeout."""
    raise TimeoutException("Operation timed out")


def _fetch_url_with_retry_and_timeout(url: str, timeout: int = 10, max_retries: int = 3,
                                      backoff_delays: Optional[List[int]] = None) -> Optional[str]:
    """Fetch URL with timeout and retry logic using exponential backoff.

    Uses signal.alarm() on Unix/macOS for proper timeout enforcement, and
    ThreadPoolExecutor as fallback on Windows.

    Args:
        url: The URL to fetch
        timeout: Timeout in seconds for each fetch attempt
        max_retries: Maximum number of retry attempts (default: 3)
        backoff_delays: List of delays between retries in seconds (default: [1, 2, 5])

    Returns:
        Optional[str]: The downloaded HTML content, or None if all attempts failed
    """
    if backoff_delays is None:
        backoff_delays = [1, 2, 5]

    # Check if signal.alarm is available (Unix/macOS)
    use_signal = hasattr(signal, 'alarm') and sys.platform != 'win32'

    for attempt in range(max_retries):
        try:
            if use_signal:
                # Unix/macOS: Use signal.alarm for reliable timeout
                old_handler = signal.signal(signal.SIGALRM, _timeout_handler)
                signal.alarm(timeout)
                try:
                    result = download_page(url)
                    signal.alarm(0)  # Cancel the alarm
                    if result:
                        return result
                finally:
                    signal.alarm(0)  # Ensure alarm is cancelled
                    signal.signal(signal.SIGALRM, old_handler)  # Restore previous handler
            else:
                # Windows: Use ThreadPoolExecutor as fallback
                with ThreadPoolExecutor(max_workers=1) as executor:
                    future = executor.submit(download_page, url)
                    result = future.result(timeout=timeout)
                    if result:
                        return result

        except TimeoutException:
            print(
                f"  Attempt {attempt + 1}/{max_retries} timed out after {timeout}s "
                f"for {redact_url(url)}",
                flush=True)
        except FuturesTimeoutError:
            print(
                f"  Attempt {attempt + 1}/{max_retries} timed out after {timeout}s "
                f"for {redact_url(url)}",
                flush=True)
        except Exception as e:
            print(f"  Attempt {attempt + 1}/{max_retries} failed for {redact_url(url)}: "
                  f"{redact_text(e)}", flush=True)

        # Apply backoff delay before next retry (but not after the last attempt)
        if attempt < max_retries - 1:
            delay = backoff_delays[min(attempt, len(backoff_delays) - 1)]
            print(f"  Waiting {delay}s before retry...", flush=True)
            time.sleep(delay)

    return None


def _restore_hand_edits(domain: model.Domain) -> None:
    """Put back the texts of a domain corrected by hand, before it is saved.

    MyWebAPI writes one `journal` row per correction of a domain, whose
    detail is keyed by the fields corrected. Those fields take their value
    in the base, read now: a correction made during the fetch counts too.
    The other fields keep what the crawl found. A base older than
    migration 018 has no journal, hence no correction.
    """
    if not model.Journal.table_exists():
        return
    edits = model.Journal.select(model.Journal.detail).where(
        (model.Journal.entity == 'domain') &
        (model.Journal.entity_id == domain.id) &
        (model.Journal.action == 'update'))
    edited = {field for edit in edits for field in json.loads(edit.detail or '{}')}
    if not edited:
        return
    stored = model.Domain.get_by_id(domain.id)
    for field in ('title', 'description', 'keywords'):
        if field in edited:
            setattr(domain, field, getattr(stored, field))


def crawl_domains(limit: int = 0, http: Optional[str] = None):
    """Crawl domains to retrieve metadata using a multi-strategy pipeline.

    This function processes domains through a three-stage pipeline: Trafilatura,
    Archive.org, and direct HTTP requests. It extracts title, description, and
    keywords from each domain's homepage.

    Args:
        limit: Maximum number of domains to process (0 for unlimited).
        http: Optional HTTP status code filter for recrawling specific domains.

    Returns:
        int: The number of successfully processed domains.

    Notes:
        - Pipeline order: (1) Trafilatura, (2) Archive.org, (3) Direct requests.
        - Trafilatura tries HTTPS then HTTP automatically.
        - Archive.org provides historical snapshots if live site is unavailable.
        - Direct requests attempt both HTTPS and HTTP protocols.
        - Extracts metadata using BeautifulSoup and Trafilatura.
        - Updates domain.fetched_at, domain.http_status, and metadata fields.
        - Sets custom error codes (ERR_TRAFI, ERR_ARCHIVE, etc.) for failures.
        - Keeps a title, description or keywords corrected by hand.
        - Takes the domains read longest ago first, so a next run goes on.
    """
    # Oldest reading first: a domain read again often keeps its status, so
    # without an order every bounded run took the same ones.
    domains_query = model.Domain.select().order_by(
        model.Domain.fetched_at.asc(nulls='first'), model.Domain.id)
    if limit > 0:
        domains_query = domains_query.limit(limit)
    if http is not None:  # If http is specified, we are likely recrawling specific statuses
        if str(http).strip().upper() == 'ERR':
            # Match every failure status (sprint-multilang, D-2): the real
            # values are prefixed codes (ERR_TRAFI, ERR_ARCHIVE, ERR_UNKNOWN,
            # ERR_ALL_FAILED, ...) plus ARC_NO_HTML / REQ_NO_HTML / 000.
            domains_query = domains_query.where(
                (model.Domain.http_status.startswith('ERR')) |
                (model.Domain.http_status.in_(['000', 'ARC_NO_HTML', 'REQ_NO_HTML'])))
        else:
            domains_query = domains_query.where(model.Domain.http_status == http)
    else:  # Default: crawl domains not yet fetched
        domains_query = domains_query.where(model.Domain.fetched_at.is_null())

    processed_count = 0
    # Read whole before the first fetch: a cursor left open keeps a read
    # snapshot, and one write by another connection then fails every save.
    for domain in list(domains_query):
        domain_url_https = f"https://{domain.name}"
        domain_url_http = f"http://{domain.name}"
        shown = redact_domain(domain.name)
        html_content = None
        effective_url = None
        source_method = None
        final_status_code = None

        # Reset fields that might be populated by previous attempts
        domain.title = None
        domain.description = None
        domain.keywords = None

        if local_network.refused(domain_url_https):
            print(f"Domain {shown} not read: {local_network.REFUSED}")
            domain.fetched_at = model.datetime.datetime.now()
            domain.http_status = "000"
            _save_domain(domain)
            continue

        # Attempt 1: Trafilatura (tries HTTPS then HTTP internally if not specified)
        print(f"Attempting Trafilatura for {shown} ({redact_url(domain_url_https)})")
        try:
            # Use retry and timeout wrapper to prevent infinite blocking
            downloaded = _fetch_url_with_retry_and_timeout(
                domain_url_https, timeout=settings.default_timeout)
            if not downloaded:  # Try HTTP if HTTPS failed
                downloaded = _fetch_url_with_retry_and_timeout(
                    domain_url_http, timeout=settings.default_timeout)

            if downloaded:
                html_content = downloaded
                # fetch_url doesn't directly give status or final url,
                # assume 200 if content received
                # For effective_url, we can try to get it from metadata later or use the input.
                # For now, let's assume the input URL that worked.
                # We need to determine if HTTPS or HTTP was successful for effective_url
                try:
                    # A bit of a hack: check if https version gives content
                    # This is imperfect as trafilatura might have its own redirect logic
                    local_network.get(
                        domain_url_https,
                        timeout=2,
                        allow_redirects=False,
                        stream=True).raise_for_status()
                    effective_url = domain_url_https
                except requests.RequestException:
                    # Narrow, not bare (D01a-3): this is only a probe to pick
                    # between the https and http form. A bare except also
                    # caught KeyboardInterrupt, so Ctrl-C on a long
                    # `domain crawl` did nothing visible.
                    effective_url = domain_url_http

                final_status_code = "200"  # Assume success if trafilatura returned content
                source_method = "TRAFILATURA"
                print(f"Trafilatura success for {shown} (URL: {redact_url(effective_url)})")
            else:
                print(f"Trafilatura failed to fetch content for {shown}")
        except Exception as e_trafi:
            print(f"Trafilatura exception for {shown}: {redact_text(e_trafi)}")
            final_status_code = "ERR_TRAFI"

        # Attempt 2: Archive.org (if Trafilatura failed)
        if not html_content:
            print(f"Attempting Archive.org for {shown}")
            try:
                # Prefer HTTPS for archive.org lookup, but it handles redirects
                archive_data_url = archive_lookup_url(domain_url_https)
                archive_response = requests.get(archive_data_url, timeout=settings.default_timeout)
                archive_response.raise_for_status()
                archive_data = archive_response.json()

                archived_snapshot = archive_data.get('archived_snapshots', {}).get('closest', {})
                if archived_snapshot and archived_snapshot.get(
                        'available') and archived_snapshot.get('url'):
                    effective_url = archived_snapshot['url']
                    print(f"Found archived URL: {redact_url(effective_url)}")
                    archived_content_response = local_network.get(
                        effective_url,
                        headers={"User-Agent": settings.user_agent},
                        timeout=settings.default_timeout,
                        hooks=PAGE_HOOKS
                    )
                    # We don't use raise_for_status() here as archive.org might
                    # return non-200 for the page itself
                    # but still provide content. The status code of the *archived page* is
                    # what matters.
                    final_status_code = str(
                        archived_snapshot.get(
                            'status', '200'))  # Use archived status

                    if 'text/html' in archived_content_response.headers.get(
                            'Content-Type', '').lower():
                        html_content = archived_content_response.text
                        source_method = "ARCHIVE_ORG"
                        print(
                            f"Archive.org success for {shown} (Status: {final_status_code})")
                    else:
                        print(
                            f"Archive.org content for {shown} not HTML: "
                            f"{archived_content_response.headers.get('Content-Type')}")
                        # If status was ok but not html
                        if not final_status_code or final_status_code == '200':
                            final_status_code = "ARC_NO_HTML"
                else:
                    print(f"No suitable archive found for {shown}")
                    final_status_code = "ERR_ARCHIVE_NF"  # Not Found
            except requests.exceptions.Timeout:
                print(f"Archive.org timeout for {shown}")
                final_status_code = "ERR_ARCHIVE_TO"
            except requests.exceptions.RequestException as e_arc_req:
                print(f"Archive.org request exception for {shown}: {redact_text(e_arc_req)}")
                final_status_code = "ERR_ARCHIVE_REQ"
            except Exception as e_archive:
                print(f"Archive.org general exception for {shown}: {redact_text(e_archive)}")
                final_status_code = "ERR_ARCHIVE"

        # Attempt 3: Direct Requests (if Trafilatura and Archive.org failed)
        if not html_content:
            print(f"Attempting direct requests for {shown}")
            urls_to_try = [domain_url_https, domain_url_http]
            for current_url_to_try in urls_to_try:
                try:
                    response = local_network.get(
                        current_url_to_try,
                        headers={"User-Agent": settings.user_agent},
                        timeout=settings.default_timeout,
                        allow_redirects=True,  # Allow redirects to find the final page
                        hooks=PAGE_HOOKS
                    )
                    final_status_code = str(response.status_code)
                    effective_url = response.url  # URL after redirects

                    if response.ok and 'text/html' in response.headers.get(
                            'Content-Type', '').lower():
                        html_content = response.text
                        source_method = "REQUESTS"
                        print(
                            f"Direct request success for {shown} "
                            f"(URL: {redact_url(effective_url)}, "
                            f"Status: {final_status_code})")
                        break  # Success, no need to try other URL
                    else:
                        print(
                            f"Direct request for {redact_url(current_url_to_try)} failed or "
                            f"not HTML. Status: {final_status_code}, Content-Type: "
                            f"{response.headers.get('Content-Type')}")
                        if response.ok and not (
                                'text/html' in response.headers.get('Content-Type', '').lower()):
                            final_status_code = "REQ_NO_HTML"  # Mark as non-HTML success
                except requests.exceptions.Timeout:
                    print(f"Direct request timeout for {redact_url(current_url_to_try)}")
                    final_status_code = "000"
                except requests.exceptions.RequestException as e_req:
                    print(f"Direct request exception for {redact_url(current_url_to_try)}: "
                          f"{redact_text(e_req)}")
                    final_status_code = "000"
                except Exception as e_direct:  # Catch any other unexpected errors
                    print(f"Direct request general exception for {redact_url(current_url_to_try)}: "
                          f"{redact_text(e_direct)}")
                    final_status_code = "ERR_UNKNOWN"
                # If all attempts failed without setting a status
                if not html_content and not final_status_code:
                    final_status_code = "ERR_ALL_FAILED"

        domain.fetched_at = model.datetime.datetime.now()
        domain.http_status = str(final_status_code) if final_status_code else "ERR_NO_STATUS"

        if html_content and source_method:
            try:
                process_domain_content(
                    domain,
                    html_content,
                    effective_url or domain_url_https,
                    source_method)
                print(f"Domain {shown} processed successfully via {source_method}.")
                processed_count += 1
            except Exception as e_proc:
                print(f"Error processing content for domain {shown}: {redact_text(e_proc)}")
                domain.http_status = "ERR_PROCESS"  # Mark as processing error
        else:
            print(
                f"Failed to fetch HTML for domain {shown} after all attempts. Final status: "
                f"{domain.http_status}")
            # Ensure some basic info if all fails
            domain.title = None  # Set to None as per the initial request

        _save_domain(domain)

    return processed_count


def _save_domain(domain: model.Domain) -> None:
    """Save what `domain crawl` read, the fields corrected by hand kept."""
    try:
        _restore_hand_edits(domain)
        domain.save()
    except Exception as e_save:
        print(f"CRITICAL: Failed to save domain {redact_domain(domain.name)}: "
              f"{redact_text(e_save)}")
        # Potentially log this more severely or handle retry


def process_domain_content(domain: model.Domain, html_content: str,
                           effective_url: str, source_method: str):
    """Process and extract metadata from domain HTML content.

    This function extracts title, description, and keywords from HTML content
    using both BeautifulSoup and Trafilatura, combining results with priority.

    Args:
        domain: The Domain database object to update with extracted metadata.
        html_content: The HTML content of the domain's homepage.
        effective_url: The URL from which content was fetched (live or archived).
        source_method: Source indicator ('TRAFILATURA', 'ARCHIVE_ORG', 'REQUESTS').

    Notes:
        - Combines metadata from BeautifulSoup and Trafilatura extraction.
        - Trafilatura results take priority over BeautifulSoup results.
        - Extracts Open Graph, Twitter Card, and schema.org metadata.
        - Falls back to generic title if no metadata is found.
        - Updates domain.title, domain.description, and domain.keywords fields.
        - Prints extraction results for debugging.
    """
    shown = redact_domain(domain.name)

    # 1. Use BeautifulSoup based helpers (og: twitter: schema: etc.)
    soup = BeautifulSoup(html_content, 'html.parser')
    bs_title = get_title(soup)
    bs_description = get_description(soup)
    bs_keywords = get_keywords(soup)

    # 2. Use Trafilatura's metadata extraction
    trafi_title = None
    trafi_description = None
    trafi_keywords_list = None

    try:
        # Ensure html_content is not None or empty before passing to trafilatura
        if html_content:
            meta_object = trafilatura.extract_metadata(html_content)
            if meta_object:
                trafi_title = meta_object.title
                trafi_description = meta_object.description
                if meta_object.tags:  # Trafilatura uses 'tags'
                    trafi_keywords_list = meta_object.tags
        else:
            print(
                f"HTML content is empty for {shown} ({redact_url(effective_url)}), "
                f"skipping trafilatura metadata.")

    except Exception as e_t_meta:
        print(
            f"Error during trafilatura.extract_metadata for {shown} "
            f"({redact_url(effective_url)}): {redact_text(e_t_meta)}")

    # 3. Combine results
    # Prioritize Trafilatura if available, then BS, then existing (if any,
    # though usually None at this stage for domain)
    final_title = trafi_title or bs_title
    final_description = trafi_description or bs_description

    final_keywords_str = None
    if trafi_keywords_list:
        final_keywords_str = ", ".join(trafi_keywords_list)
    elif bs_keywords:  # Only use bs_keywords if trafilatura didn't provide any
        final_keywords_str = bs_keywords

    print(f"Metadata from '{source_method}' for {shown} (URL: {redact_url(effective_url)}):\n"
          f"  BS: title={bool(bs_title)}, desc={bool(bs_description)}, keyw={bool(bs_keywords)}\n"
          f"  Trafi: title={bool(trafi_title)}, desc={bool(trafi_description)}, "
          f"tags={bool(trafi_keywords_list)}")

    domain.title = str(final_title).strip() if final_title else None
    domain.description = str(final_description).strip() if final_description else None
    domain.keywords = str(final_keywords_str).strip() if final_keywords_str else None

    # Fallback title if still nothing
    domain.title = domain.title or f"Website: {domain.name}"

    # Masked before it is cut: half an address no longer shows where its password ends.
    title, description, keywords = (
        redact_text((field or '').replace(domain.name, shown))[:50]
        for field in (domain.title, domain.description, domain.keywords))
    print(f"Final domain metadata for {shown}: title='{title}...', "
          f"description='{description}...', keywords='{keywords}...'")


def get_meta_content(soup: BeautifulSoup, name: str) -> str:
    """Extract content from a named meta tag.

    This function searches for a meta tag with the specified name attribute
    and returns its content value.

    Args:
        soup: A BeautifulSoup object containing parsed HTML.
        name: The value of the 'name' attribute to search for.

    Returns:
        str: The content of the meta tag, or empty string if not found.

    Notes:
        - Only returns string content values.
        - Strips leading and trailing whitespace from content.
        - Logs found content to console for debugging (first 30 chars).
    """
    tag = soup.find('meta', attrs={'name': name})
    if tag and tag.has_attr('content'):
        content = tag['content']
        if isinstance(content, str):
            print(f"Found meta content for {name}: {content[:30]}...")
            return content.strip()
    return ""


def extract_metadata(url: str) -> dict:
    """Extract metadata from a webpage using multiple fallback sources.

    This function fetches a webpage and extracts title, description, and keywords
    using helper functions that check multiple meta tag sources.

    Args:
        url: The URL of the webpage to extract metadata from.

    Returns:
        dict: A dictionary with keys 'title', 'description', and 'keywords'.
            Values are strings or None if extraction fails.

    Notes:
        - Automatically adds 'https://' protocol if missing from URL.
        - Uses get_title(), get_description(), and get_keywords() helpers.
        - Returns None values for all fields if request fails.
        - Timeout is set to 5 seconds.
        - Logs extraction progress and errors to console.
    """
    try:
        # Ensure URL has a protocol
        if not url.startswith(('http://', 'https://')):
            url = 'https://' + url

        print(f"Extracting metadata from {redact_url(url)}")
        if local_network.refused(url):
            raise requests.exceptions.InvalidURL(local_network.REFUSED)
        response = local_network.get(url, headers={"User-Agent": settings.user_agent}, timeout=5,
                                     hooks=PAGE_HOOKS)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, 'html.parser')

        title = get_title(soup)
        description = get_description(soup)
        keywords = get_keywords(soup)

        print(
            f"Extracted metadata: title={bool(title)}, description={bool(description)}, "
            f"keywords={bool(keywords)}")

        return {
            'title': title,
            'description': description,
            'keywords': keywords
        }
    except Exception as e:
        print(f"Error extracting metadata from {redact_url(url)}: {redact_text(e)}")
        return {'title': None, 'description': None, 'keywords': None}


def get_title(soup: BeautifulSoup) -> str:
    """Extract page title using a fallback chain of meta tag sources.

    This function searches for the page title in multiple locations with priority
    given to Open Graph, then Twitter Card, then schema.org, and finally standard HTML title.

    Args:
        soup: A BeautifulSoup object containing parsed HTML.

    Returns:
        str: The page title, or empty string if no title is found.

    Notes:
        - Priority order: og:title > twitter:title > schema.org title > <title> tag.
        - Returns the first non-empty title found in the priority order.
        - Strips leading and trailing whitespace from the title.
        - Empty string is returned if no title source is found.
    """
    # Open Graph title (highest priority)
    og_title = soup.find('meta', attrs={'property': 'og:title'})
    if og_title and og_title.has_attr('content'):
        content = og_title['content']
        if isinstance(content, str):
            return content.strip()

    # Twitter title
    twitter_title = soup.find('meta', attrs={'name': 'twitter:title'})
    if twitter_title and twitter_title.has_attr('content'):
        content = twitter_title['content']
        if isinstance(content, str):
            return content.strip()

    # Schema.org title
    schema_title = soup.find('meta', attrs={'itemprop': 'title'})
    if schema_title and schema_title.has_attr('content'):
        content = schema_title['content']
        if isinstance(content, str):
            return content.strip()

    # Standard HTML title (lowest priority)
    if soup.title and soup.title.string:
        return soup.title.string.strip()

    return ""


def get_description(soup: BeautifulSoup) -> str:
    """Extract page description using a fallback chain of meta tag sources.

    This function searches for the page description in multiple meta tag locations
    with priority to standard meta description, then Open Graph, Twitter Card,
    and schema.org.

    Args:
        soup: A BeautifulSoup object containing parsed HTML.

    Returns:
        str: The page description, or empty string if no description is found.

    Notes:
        - Priority order: meta[name="description"] > og:description >
          twitter:description > schema.org description.
        - Returns the first non-empty description found in the priority order.
        - Strips leading and trailing whitespace from the description.
        - Empty string is returned if no description source is found.
    """
    # Standard meta description
    meta_desc = soup.find('meta', attrs={'name': 'description'})
    if meta_desc and meta_desc.has_attr('content'):
        content = meta_desc['content']
        if isinstance(content, str):
            return content.strip()

    # Open Graph description
    og_desc = soup.find('meta', attrs={'property': 'og:description'})
    if og_desc and og_desc.has_attr('content'):
        content = og_desc['content']
        if isinstance(content, str):
            return content.strip()

    # Twitter description
    twitter_desc = soup.find('meta', attrs={'name': 'twitter:description'})
    if twitter_desc and twitter_desc.has_attr('content'):
        content = twitter_desc['content']
        if isinstance(content, str):
            return content.strip()

    # Schema.org description
    schema_desc = soup.find('meta', attrs={'itemprop': 'description'})
    if schema_desc and schema_desc.has_attr('content'):
        content = schema_desc['content']
        if isinstance(content, str):
            return content.strip()

    return ""


def get_keywords(soup: BeautifulSoup) -> str:
    """Extract page keywords using a fallback chain of meta tag sources.

    This function searches for page keywords in multiple meta tag locations with
    priority to standard meta keywords, then Open Graph and Twitter Card variations.

    Args:
        soup: A BeautifulSoup object containing parsed HTML.

    Returns:
        str: A comma-separated string of keywords, or empty string if not found.

    Notes:
        - Priority order: meta[name="keywords"] > og:keywords > twitter:keywords.
        - Returns the first non-empty keywords found in the priority order.
        - Strips leading and trailing whitespace from the keywords string.
        - Empty string is returned if no keywords source is found.
        - Note: og:keywords and twitter:keywords are rare in practice.
    """
    # Standard meta keywords
    meta_keywords = soup.find('meta', attrs={'name': 'keywords'})
    if meta_keywords and meta_keywords.has_attr('content'):
        content = meta_keywords['content']
        if isinstance(content, str):
            return content.strip()

    # Open Graph keywords (rare but check)
    og_keywords = soup.find('meta', attrs={'property': 'og:keywords'})
    if og_keywords and og_keywords.has_attr('content'):
        content = og_keywords['content']
        if isinstance(content, str):
            return content.strip()

    # Twitter keywords (rare but check)
    twitter_keywords = soup.find('meta', attrs={'name': 'twitter:keywords'})
    if twitter_keywords and twitter_keywords.has_attr('content'):
        content = twitter_keywords['content']
        if isinstance(content, str):
            return content.strip()

    return ""


# Deepest level a crawl of one search query may aim at (C4d, Y2): the
# ceiling the corpus crawl applies to the links it follows (`depth < 3`).
MAX_QUERY_DEPTH = 3


def _utc_now() -> datetime:
    """Now in UTC, naive, as the columns of migration 018 store it (O2)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _protected_text():
    """The pages the crawl leaves out: protected (`model.protected`) and
    holding a text. A page coded, marked or assigned before its first fetch
    has no text to keep: it is fetched, its marks untouched (C4d, Y8).
    `land readable` applies the same rule to its selection and its write
    guard (C4e, Z8). The trash, the annotations and `land normalize` keep
    `model.protected` as it is."""
    return model.protected() & model.Expression.readable.is_null(False)


def _keeps_its_text(expression_id: int) -> bool:
    """Tell whether the page `expression_id` is left as it is by the crawl
    and by `land readable` (`_protected_text`), read in the database at the
    time of the call."""
    return model.Expression.select(model.Expression.id).where(
        (model.Expression.id == expression_id) & _protected_text()).exists()


def propagate_query_provenance(query: model.SearchQuery, max_depth: int) -> int:
    """Tie to `query` the pages its seeds reach over the stored links.

    The provenance of a search query is the closure of its seeds
    (`expressionquery.depth = 0`) along `expressionlink`, between pages of
    the land of the query, bounded by `max_depth`. Computed level by level,
    from 0 to `max_depth - 1` in ascending order: each link leaving a page
    of the query at depth `d` gives its target the depth `d + 1`, the
    smallest depth and the earliest date kept on a row that exists (the
    upsert of `normalize_pipeline`). A cycle inserts nothing again, the
    composite key forbids a second row, no row is ever deleted, and a seed
    is touched by `min` only. The links built by `consolidate` and
    `readable` count as the others.

    Args:
        query: The search query, of any land.
        max_depth: The deepest level to reach (0 writes nothing).

    Returns:
        int: The number of rows added or lowered; 0 when the closure was
        already complete.
    """
    found_at = _utc_now()
    changed = 0
    for level in range(max_depth):
        cursor = model.DB.execute_sql(
            "INSERT INTO expressionquery (expression_id, searchquery_id,"
            " depth, found_at)"
            " SELECT DISTINCT l.target_id, q.searchquery_id, ?, ?"
            " FROM expressionquery q"
            " JOIN expressionlink l ON l.source_id = q.expression_id"
            " JOIN expression t ON t.id = l.target_id"
            " WHERE q.searchquery_id = ? AND q.depth = ? AND t.land_id = ?"
            " ON CONFLICT (expression_id, searchquery_id) DO UPDATE SET"
            " depth = CASE WHEN excluded.depth < expressionquery.depth"
            " THEN excluded.depth ELSE expressionquery.depth END,"
            " found_at = CASE WHEN excluded.found_at < expressionquery.found_at"
            " THEN excluded.found_at ELSE expressionquery.found_at END"
            " WHERE excluded.depth < expressionquery.depth"
            " OR excluded.found_at < expressionquery.found_at",
            (level + 1, found_at, query.id, level, query.land_id))
        changed += max(cursor.rowcount, 0)
    return changed


async def crawl_land(land: model.Land, limit: int = 0,
                     http: Optional[str] = None,
                     depth: Optional[int] = None,
                     store_html: bool = False,
                     retry_status: Optional[list] = None,
                     retry_before: Optional[datetime] = None,
                     issue_mode: Optional[bool] = None,
                     lock_sink: _LockSink = None,
                     query: Optional[model.SearchQuery] = None,
                     max_depth: Optional[int] = None,
                     report: Optional[dict] = None,
                     llm: Optional[bool] = None) -> tuple:
    """Asynchronously crawl all expressions in a land.

    This function orchestrates the crawling process for a land, processing
    expressions depth by depth with concurrent HTTP requests and media analysis.

    Args:
        land: The Land object to crawl.
        limit: Maximum number of expressions to crawl (0 for unlimited).
        http: Optional HTTP status filter for recrawling specific expressions.
        depth: Optional depth filter to crawl only expressions at this depth level.
        store_html: When True, persist raw HTML in expression.html.
        retry_status: Optional list of HTTP status codes to retry. When provided,
            selects expressions whose http_status matches any code in the list,
            ignoring fetched_at. Takes precedence over http. Useful to backfill
            the cascade fallback (sprint-403 Sprint 5) on previously crawled URLs.
        retry_before: With retry_status, leaves out the pages fetched since this
            naive local date (the clock of `fetched_at`): runs chained under
            one date move on instead of retrying the same first pages.
        lock_sink: Optional callable handed every lock failure of the crawl
            (``model.is_lock_error``): the ones already counted as errors and
            the ones a helper swallowed while writing media rows. A sink, like
            ``mapping_sink`` of ``normalize_land``: the returned counts do
            not change, a lock error stays in ``total_errors`` when it was
            there.
        query: Optional search query of the land: crawl its pages only
            (C4d), level by level from its seeds to `max_depth`, the depth
            from the query (`expressionquery.depth`), in one run; with
            `depth`, the pages at that depth from the query alone, which is
            then the depth aimed at. `crawl_depth` is written at launch with
            `crawled_at` NULL; `crawled_at` is set at the end when no page of
            the query is left to fetch down to the depth aimed at.
        max_depth: The depth aimed at with `query`, 0 to MAX_QUERY_DEPTH;
            1 when None. Not read when `depth` is given.
        report: Optional dict filled at the end of a run that was not
            interrupted: `links_to_removed` (links refused towards a removed
            or excluded address) and, with `query`, `queue_left`.
        llm: The OpenRouter gate of the run (`land crawl --llm`): None
            calls it as the settings say, False never calls it, True as
            None (the settings still decide).

    Returns:
        tuple: A tuple of (total_processed, total_errors) counts.

    Notes:
        - Processes expressions depth by depth in ascending order.
        - Uses asynchronous HTTP requests for efficient crawling.
        - Includes media analysis if enabled in settings.
        - Respects parallel connection limits from settings.
        - Updates expression metadata, content, relevance, and links.
        - Handles different event loop policies for Windows vs Unix.
        - A query crawl follows the links of a page when its depth from the
          query is below `max_depth`, recomputes the closure of the query
          (`propagate_query_provenance`) at launch and after each level,
          and prints one line per level and the queue left. A corpus crawl
          refreshes, at its end, the closure of every query of the land
          already crawled, bounded by its `crawl_depth`.
    """
    print(f"Crawling land {land.id}")
    dictionary = get_land_dictionary(land)

    total_processed = 0
    total_errors = 0
    # Track how many expressions we attempted to crawl to enforce --limit
    total_attempted = 0

    def _selection():
        """The WHERE filter of the request, before protection.

        Priority: retry_status > http > fetched_at IS NULL.
        """
        if retry_status:
            retried = (model.Expression.land == land,
                       model.Expression.http_status.in_(retry_status))
            if retry_before is None:
                return retried
            return retried + (
                model.Expression.fetched_at.is_null(True)
                | (model.Expression.fetched_at < retry_before),)
        if http is None:
            return (model.Expression.land == land,
                    model.Expression.fetched_at.is_null(True))
        return (model.Expression.land == land,
                model.Expression.http_status == http)

    def _base_filter():
        """The selection, protected pages with a text left out: a crawl
        rewrites `readable`, and a coded, corrected, reviewed or assigned
        page keeps the text it has (`_protected_text`)."""
        return _selection() + (
            ~_protected_text(),)

    def _of_query(select, *where):
        """`select` restricted to the pages of `query`, with `where` on
        their provenance rows."""
        return (select
                .join(model.ExpressionQuery,
                      on=(model.ExpressionQuery.expression == model.Expression.id))
                .where(model.ExpressionQuery.searchquery == query_id, *where))

    query_id = query.id if query is not None else None
    query_depth = 1 if max_depth is None else max_depth
    if depth is not None:
        query_depth = depth

    def _query_levels(alone: bool):
        """The depths from the query a crawl reads: down to the depth aimed
        at, or `depth` alone."""
        if alone:
            return model.ExpressionQuery.depth == query_depth
        return model.ExpressionQuery.depth <= query_depth

    if query is not None:
        # Written before the first page: a crawl stopped on the way reads
        # as crawl_depth set and crawled_at NULL.
        model.SearchQuery.update(crawl_depth=query_depth, crawled_at=None).where(
            model.SearchQuery.id == query.id).execute()
        propagate_query_provenance(query, query_depth)

    skipped = model.Expression.select().where(
        *_selection(), _protected_text())
    if query is not None:
        skipped = _of_query(skipped, _query_levels(depth is not None))
    elif depth is not None:
        skipped = skipped.where(model.Expression.depth == depth)
    skipped_count = skipped.count()
    if skipped_count:
        print(f"{skipped_count} protected page(s) skipped "
              "(coded, corrected, to review or assigned)")

    # `llm` reaches the worker only when given, like `follow_links`: a run
    # without --llm calls it exactly as before C4f.
    gate_options: Dict[str, bool] = {} if llm is None else {'llm': llm}

    async def _crawl_batches(session, expressions, marker_depth,
                             worker_options) -> bool:
        """Crawl `expressions` batch by batch; False once --limit is reached."""
        nonlocal total_processed, total_errors, total_attempted
        batch_size = settings.parallel_connections
        # Keyset pagination by id, never OFFSET: the workers rewrite
        # the very columns _base_filter() selects on (fetched_at,
        # http_status), so each processed row leaves the result set
        # and an OFFSET would skip exactly as many rows as were just
        # handled (A02: 30 rows in batches of 10 => 20 processed).
        # `last_id` restarts at 0 for each depth, because a depth-1
        # row can carry a lower id than the last depth-0 row (typical
        # after `land addurl` on an already crawled land).
        last_id = 0
        batch_number = 0

        while True:
            # Enforce the global --limit on attempts (not successes)
            if limit > 0:
                remaining = max(0, limit - total_attempted)
                if remaining == 0:
                    return False
                effective_batch_limit = min(batch_size, remaining)
            else:
                effective_batch_limit = batch_size

            current_batch_expressions = list(
                expressions
                .where(model.Expression.id > last_id)
                .order_by(model.Expression.id)
                .limit(effective_batch_limit))
            attempted_in_batch = len(current_batch_expressions)

            if attempted_in_batch == 0:
                return True

            batch_number += 1
            print(f"Batch {batch_number} for depth {marker_depth}")

            tasks = [
                crawl_expression_with_media_analysis(
                    expr, dictionary, session, store_html=store_html, issue_mode=issue_mode,
                    **gate_options, **worker_options)
                for expr in current_batch_expressions
            ]
            # return_exceptions=True: a single expression raising
            # (e.g. a malformed link reaching urlparse) must never
            # sink the whole batch. Exceptions fall into the error
            # bucket (errors = attempted - processed).
            results = await asyncio.gather(*tasks, return_exceptions=True)
            processed_in_batch = 0
            for expr, res in zip(current_batch_expressions, results):
                if isinstance(res, Exception):
                    print(f"Error crawling #{expr.id} ({redact_url(expr.url)}): {redact_text(res)}")
                    _note_lock_error(res, lock_sink)
                elif res:
                    processed_in_batch += 1
            total_processed += processed_in_batch
            total_errors += (attempted_in_batch - processed_in_batch)
            total_attempted += attempted_in_batch

            last_id = current_batch_expressions[-1].id

    async def _crawl_corpus(session) -> None:
        for current_depth in depths_to_process:
            print(f"Processing depth {current_depth}")

            expressions = model.Expression.select().where(
                *_base_filter(),
                model.Expression.depth == current_depth,
            )
            if not await _crawl_batches(session, expressions, current_depth, {}):
                return

    async def _relink(target: model.SearchQuery, level: int) -> None:
        # Y17: a page read at the last level of a crawl, of this query or of
        # another, or beyond the ceiling of the corpus crawl, stored no link.
        # Reached here above the depth aimed at, its links are rebuilt from
        # its stored text by `land consolidate`, without a fetch, before the
        # closure of the next level. A page of relevance 0 is left as it is:
        # the crawl follows no link of it either.
        bare = _of_query(
            model.Expression.select(model.Expression.id).where(
                model.Expression.land == land,
                model.Expression.fetched_at.is_null(False),
                model.Expression.readable.is_null(False),
                model.Expression.relevance > 0,
                model.Expression.id.not_in(
                    model.ExpressionLink.select(model.ExpressionLink.source))),
            model.ExpressionQuery.depth == level)
        count = bare.count()
        if count:
            print(f"[crawl] query id={target.id} depth {level}/{query_depth}: "
                  f"{count} page(s) relinked from their stored text")
            await consolidate_land(land, lock_sink=lock_sink, only=bare)

    async def _crawl_query(session, target: model.SearchQuery) -> None:
        # The levels of the query in order, each queue read after the
        # closure of the level before: the depth aimed at in one run.
        for level in range(query_depth + 1):
            if level:
                propagate_query_provenance(target, query_depth)
            if level < query_depth:
                await _relink(target, level)
                if depth is not None:
                    # One depth alone: the levels above only lead to it.
                    continue
            expressions = _of_query(
                model.Expression.select().where(*_base_filter()),
                model.ExpressionQuery.depth == level)
            print(f"[crawl] query id={target.id} depth {level}/{query_depth}: "
                  f"{expressions.count()} page(s) to fetch")
            # The links of a page are followed while a deeper level is aimed
            # at, whatever its processing depth (`expression.depth`).
            if not await _crawl_batches(session, expressions, level,
                                        {'follow_links': level < query_depth}):
                return

    removed_links: List[str] = []
    lock_token = _CRAWL_LOCK_SINK.set(lock_sink)
    removed_token = _REMOVED_LINK_SINK.set(removed_links.append)
    try:
        # If depth is specified, only process that depth
        if query is not None:
            depths_to_process = []
        elif depth is not None:
            depths_to_process = [depth]
        else:
            depths_query = (model.Expression
                            .select(model.Expression.depth)
                            .where(*_base_filter())
                            .distinct()
                            .order_by(model.Expression.depth.asc(nulls='first')))
            depths_to_process = [d.depth for d in depths_query]

        # O04: ONE session (and one connector) per crawl_land call, not one
        # per batch. The connector bounds concurrency to parallel_connections
        # exactly as before; what is gained is keep-alive (15 s) and the DNS
        # cache (TTL 10 s) surviving between consecutive batches and depths.
        # No timeout= here: AiohttpStrategy sets it per request. Closing stays
        # guaranteed by `async with` on every exit path of this coroutine
        # (normal return, --limit early return, per-expression exception,
        # hard exception in the body).
        connector = local_network.connector(limit=settings.parallel_connections, ssl=False)
        async with aiohttp.ClientSession(connector=connector, max_field_size=16384) as session:
            if query is None:
                await _crawl_corpus(session)
            else:
                await _crawl_query(session, query)

        if query is None:
            # A corpus crawl does not erase the future provenance of the
            # queries already crawled: what it found joins their closure.
            for crawled in (model.SearchQuery.select()
                            .where(model.SearchQuery.land == land,
                                   model.SearchQuery.crawl_depth.is_null(False))
                            .order_by(model.SearchQuery.id)):
                propagate_query_provenance(crawled, crawled.crawl_depth)
        else:
            propagate_query_provenance(query, query_depth)
            # Left to fetch: the pages of the query at the depths read that
            # were never fetched, whatever the filter of this run. The crawl
            # of the query is complete when none is left above them either.
            unread = model.Expression.select().where(
                model.Expression.land == land,
                model.Expression.fetched_at.is_null(True),
                ~_protected_text())
            queue_left = _of_query(unread, _query_levels(depth is not None)).count()
            print(f"[crawl] query id={query.id} queue: {queue_left} page(s) left")
            if not _of_query(unread, _query_levels(False)).exists():
                model.SearchQuery.update(crawled_at=_utc_now()).where(
                    model.SearchQuery.id == query.id).execute()
            if report is not None:
                report['queue_left'] = queue_left
        if report is not None:
            report['links_to_removed'] = len(removed_links)
        return total_processed, total_errors
    finally:
        _REMOVED_LINK_SINK.reset(removed_token)
        _CRAWL_LOCK_SINK.reset(lock_token)
        # Shutdown the shared BrowserPool if it was started during this crawl
        # (sprint-403 Sprint 3b). Idempotent — does nothing when the pool
        # was never instantiated.
        try:
            from mwi.browser_pool import BrowserPool, PLAYWRIGHT_AVAILABLE
            if PLAYWRIGHT_AVAILABLE and BrowserPool._instance is not None:
                await BrowserPool.get().shutdown()
                BrowserPool.reset()
        except Exception as e:
            print(f"BrowserPool shutdown warning: {e}")


def _extract_content_and_links(raw_html, expression, source_method: str = "aiohttp",
                               media_writes: Optional[list] = None):
    """Run Trafilatura then BeautifulSoup on ``raw_html`` and persist medias.

    Returns ``(content, links)`` where ``content`` is the markdown body
    (or ``None`` if extraction yielded nothing useful) and ``links`` is a
    list of outgoing URLs found in the body.

    Side-effects: writes to ``expression.readable`` and inserts ``Media``
    rows for embedded images. ``source_method`` is only used to phrase
    the success log line ("aiohttp" vs "archive_org"). The text is
    assigned and the links extracted before the media rows are written:
    a failure there (a lock on ``Media.create``) leaves the text and the
    links, and costs those rows alone. With ``media_writes`` (a list), the
    media rows are not written here: one callable is appended, that the
    crawl runs in the transaction of the save of the page, after its
    protection check (C4d, K6).
    """
    if not raw_html:
        return None, []

    content = None
    links: list = []

    # 2a. Trafilatura
    try:
        page_url = str(expression.url)
        # markdown leg: NEVER favor_recall -- it feeds expression.readable,
        # hence relevance, the LLM gate, embeddings and the corpus export.
        extracted_content = trafilatura.extract(
            raw_html, include_links=True, include_comments=False,
            include_images=True, output_format='markdown', url=page_url,
        )
        # html leg: already computed for medias, now also read for links
        # (sprint body-links T2). favor_recall widens the body frontier here
        # only: +33 recovered citations on the gold set, -0.002 precision.
        readable_html = trafilatura.extract(
            raw_html, include_links=True, include_comments=False,
            include_images=True, output_format='html', url=page_url,
            favor_recall=getattr(settings, 'link_favor_recall', True),
        )
        if extracted_content and len(extracted_content) > 100:
            media_lines = []
            # One parse of readable_html, shared by the media pass and the
            # link pass: the duplicate parse that used to sit below is what
            # funds the HTML leg, so the budget stays at two parses per page.
            soup_readable = (BeautifulSoup(readable_html, 'html.parser')
                             if readable_html else None)
            if soup_readable is not None:
                for tag, label in [('img', 'IMAGE'), ('video', 'VIDEO'), ('audio', 'AUDIO')]:
                    for element in soup_readable.find_all(tag):
                        src = element.get('src')
                        if src:
                            if tag == 'img':
                                media_lines.append(f"![{label}]({src})")
                            else:
                                media_lines.append(f"[{label}: {src}]")
            content = extracted_content
            if media_lines:
                content += "\n\n" + "\n".join(media_lines)
            # The text is the page's as soon as it is retained, and the
            # links are extracted before the media pass: a failure while
            # the media rows are written (a lock on Media.create) costs the
            # page those rows alone, not its text and its links.
            expression.readable = content
            # extracted_content, not content: the media_lines appended
            # above are images and bracketed markers, never hyperlinks.
            links = body_links.extract_body_links(
                extracted_content, readable_html, page_url, soup=soup_readable)

            def write_media(soup_readable=soup_readable, content=content) -> None:
                if soup_readable is not None:
                    extract_medias(soup_readable, expression)
                stored = _stored_medias(expression)
                for img_url in link_context.iter_markdown_image_tokens(content):
                    _store_media(expression, stored,
                                 resolve_url(str(expression.url), img_url), 'img')

            if media_writes is None:
                write_media()
            else:
                media_writes.append(lambda: _write_media_apart(expression, write_media))
            if source_method == "archive_org":
                print(f"Archive.org + Trafilatura succeeded for {redact_url(expression.url)}")
            else:
                print(f"Trafilatura succeeded on fetched HTML for {redact_url(expression.url)}")
    except Exception as e:
        # The media rows written above can meet a lock: that is not an
        # extraction failure, and it is reported before the fallback runs.
        _note_lock_error(e, _CRAWL_LOCK_SINK.get())
        if content:
            print(f"Media or link extraction failed for {redact_url(expression.url)}, "
                  f"readable text kept: {redact_text(e)}")
        else:
            print(f"Trafilatura failed on raw HTML for {redact_url(expression.url)}: "
                  f"{redact_text(e)}")

    # 2b. BeautifulSoup fallback on the same HTML
    if not content:
        try:
            soup = BeautifulSoup(raw_html, 'html.parser')
            clean_html(soup)
            text_content = get_readable(soup)
            if text_content and len(text_content) > 100:
                content = text_content
                # Resolve relative hrefs before is_crawlable (which requires
                # http(s)://): otherwise every relative link is dropped.
                hrefs = [a.get('href') for a in soup.find_all('a')]
                urls = [urljoin(str(expression.url), h)
                        for h in hrefs if isinstance(h, str) and h]
                links = body_links.from_urls(
                    [u for u in urls if is_crawlable(u)])
                expression.readable = content
                print(f"BeautifulSoup fallback succeeded for {redact_url(expression.url)}")
        except Exception as e:
            print(f"BeautifulSoup fallback failed for {redact_url(expression.url)}: "
                  f"{redact_text(e)}")

    return content, links


# Scoped saves of a crawl. A crawl loads its expression, then spends seconds
# on the network and in the extractors: a full-row save() wrote every column
# back as it was loaded, over whatever another writer had stored meanwhile.
# The fetch columns are written by every crawl, the content columns when the
# extraction yielded a text, and `html` when the crawl stored the page.
# A column a crawl comes to assign must be added here, or it is not saved.
_CRAWL_FETCH_COLUMNS = [model.Expression.fetched_at,
                        model.Expression.http_status,
                        model.Expression.fetch_method]
_CRAWL_CONTENT_COLUMNS = [model.Expression.readable, model.Expression.title,
                          model.Expression.description,
                          model.Expression.keywords, model.Expression.lang,
                          model.Expression.relevance,
                          model.Expression.readable_at,
                          model.Expression.approved_at]
_VERDICT_COLUMNS = [model.Expression.validllm, model.Expression.validmodel]


def _save_crawled(expression: model.Expression, written: list,
                  writes: Optional[list] = None) -> None:
    """Save a crawled page with its text, unless it became protected.

    The crawl selects its pages before the fetch, the LLM gate and the
    archive fallback: a page coded, corrected, marked or assigned through
    the API meanwhile keeps its text (`_protected_text`), checked again in
    the transaction of the save. Its fetch columns are still written.
    `writes`, the media rows and the links of the new text, run in the same
    transaction after the check, media first: a page that keeps its text
    keeps its links and its media (C4d, K6). A page protected with no text
    yet gets its first one. IMMEDIATE: the base is held from the check on, so
    that a correction sent meanwhile waits instead of failing this save.
    """
    with model.DB.atomic('IMMEDIATE'):
        if _keeps_its_text(expression.id):
            print(f"Page #{expression.id} protected since the selection,"
                  " its text is kept")
            expression.save(only=written)
        else:
            for write in writes or ():
                write()
            expression.save(only=written + _CRAWL_CONTENT_COLUMNS)


def _write_media_apart(expression: model.Expression,
                       write_media: Callable[[], None]) -> None:
    """Write the media rows of a crawled page in a savepoint of its save.

    A failure there (a lock on ``Media.create``) costs the page those rows
    alone, not its text and its links; a lock is reported to the sink of
    the crawl. ``land consolidate`` writes the missing rows back.
    """
    try:
        with model.DB.atomic():
            write_media()
    except Exception as e:
        _note_lock_error(e, _CRAWL_LOCK_SINK.get())
        print(f"Media or link extraction failed for {redact_url(expression.url)}, "
              f"readable text kept: {redact_text(e)}")


def _write_links(expression: model.Expression, links: list) -> None:
    """Replace the outgoing links of a crawled page by `links`, a list of
    (url, keywords of `link_expression`); the pages they lead to are added."""
    model.ExpressionLink.delete().where(model.ExpressionLink.source == expression.id).execute()
    for url, fields in links:
        link_expression(expression.land, expression, url, **fields)


def record_verdict(expression: model.Expression, verdict: Optional[bool]) -> list:
    """Store the answer of the LLM gate on the row, as `land llm validate` does.

    True or False sets `validllm` to 'oui' or 'non' and `validmodel` to the
    model of the settings. None, an unreadable answer or a gate that did not
    run, leaves the stored verdict as it is. Returns the columns to add to
    the save of the row.
    """
    if verdict is None:
        return []
    expression.validllm = 'oui' if verdict else 'non'
    expression.validmodel = settings.openrouter_model
    return list(_VERDICT_COLUMNS)


async def crawl_expression_with_media_analysis(
        expression: model.Expression, dictionary,
        session: aiohttp.ClientSession, store_html: bool = False,
        issue_mode: Optional[bool] = None,
        follow_links: Optional[bool] = None,
        llm: Optional[bool] = None):
    """Crawl and process an expression with integrated media analysis.

    This function fetches an expression's URL, extracts content using Trafilatura,
    analyzes media elements, and updates the expression in the database.

    Args:
        expression: The Expression database object to process.
        dictionary: The land's word dictionary for relevance scoring.
        session: An aiohttp ClientSession for making HTTP requests.
        follow_links: Whether the links of a relevant page are followed.
            None keeps the rule of the corpus crawl (`expression.depth < 3`);
            a query crawl decides from the depth of the page in the query.
        llm: False never calls the OpenRouter gate (`land crawl
            --llm=false`); None or True call it as the settings say.

    Returns:
        int: 1 if content was successfully processed, 0 on failure.

    Notes:
        - Fetches URL content via direct HTTP request.
        - Extracts main content using Trafilatura with markdown and HTML formats.
        - Analyzes embedded media (images, videos, audio) in readable content.
        - Falls back to raw HTML content processing if Trafilatura fails.
        - Updates expression.http_status, expression.content, and expression.relevance.
        - Automatically calls analyze_media() for media extraction and analysis.
        - Sets fetched_at timestamp on the expression.
        - The relevance is `gated_relevance`: 0 for a language outside the
          land's or a stored `validllm == 'non'`, the lexical score
          otherwise. The LLM gate, when enabled and the language passes,
          stores its 'oui' or 'non' (`record_verdict`).
        - Saves the columns it assigns and no other (_CRAWL_FETCH_COLUMNS,
          _CRAWL_CONTENT_COLUMNS, `html` under store_html, and the verdict
          pair when the gate answered).
        - The media rows, the removal of the old outgoing links and the new
          links are written in the transaction of the save, after its
          protection check (`_save_crawled`). With `follow_links` False (a
          query crawl at its last level), the stored outgoing links stay.
    """
    print(f"Crawling expression #{expression.id} with media analysis: {redact_url(expression.url)}")
    if shorteners.is_short(str(expression.url)):
        decision, destination_page = await follow_short_address(expression, session)
        if decision == 'merged':
            print(f"Expression #{expression.id} merged into #{destination_page.id}, "
                  "the page it leads to")
            return 1
        expression = destination_page
    written = list(_CRAWL_FETCH_COLUMNS)
    expression.fetched_at = model.datetime.datetime.now()

    # Step 1+3 (fetch + URL-based fallbacks): delegated to mwi.fetcher
    fetch_result = await fetch_html(str(expression.url), session=session)
    expression.http_status = fetch_result.status_code
    expression.fetch_method = fetch_result.method_used
    raw_html = fetch_result.html

    # Persist raw HTML *before* extraction — invariant set by sprint-html
    # Sprint A: storage must not depend on the success of Trafilatura/BS4.
    # If the cascade returned any HTML, archive it, even when extraction
    # later yields no readable content (CF interstitial, JS-only sites).
    # Sprint E: truncate at settings.fullhtml_max_size_kb (default 5 MB)
    # to protect the SQLite WAL cache from pathological oversized pages.
    if store_html and raw_html:
        expression.html = _maybe_truncate_html(raw_html)
        written.append(model.Expression.html)
    written += _date_expression(expression, raw_html)
    written += _domain_from_page(expression, raw_html)

    # Step 2: extract content from whichever raw_html we got (live or archived)
    writes: list = []
    content, links = _extract_content_and_links(
        raw_html, expression, source_method=fetch_result.method_used,
        media_writes=writes,
    )
    walled = bool(content) and is_walled(str(expression.url), content)
    footer = False
    if walled:
        print(f"Expression #{expression.id}: X served a notice, not the page")
        content = None
    elif content and is_footer(str(expression.url), content):
        print(f"Expression #{expression.id}: only the footer of YouTube was read")
        walled, footer, content = True, True, None

    if not content and fetch_result.html is None:
        print(
            f"All extraction methods failed for {redact_url(expression.url)}. Final status: "
            f"{expression.http_status}")

    # Step 4: post-processing (language, relevance, links, media) when content available
    if content:
        soup = BeautifulSoup(raw_html if raw_html else content, 'html.parser')
        _read_head(expression, soup)
        html_lang = str(soup.html.get('lang', '')) if soup.html else ''
        expression.lang = detect_content_language(content, html_lang)
        # Check language compatibility BEFORE any relevance calculation: a
        # page outside the land's languages is not sent to the LLM gate.
        if expression.lang and not is_language_compatible(expression.lang, expression.land.lang):
            print(
                f"Language mismatch for expression #{expression.id}: lang='{expression.lang}' not "
                f"in land langs='{expression.land.lang}'")
        else:
            # OpenRouter gate when enabled. A gate error falls back on the
            # lexical score.
            verdict = None
            try:
                # O01: the async variant — the gate is a synchronous
                # requests.post and this is a coroutine running next to
                # `parallel_connections` siblings.
                from .llm_openrouter import is_relevant_via_openrouter_async
                if (llm is not False
                        and getattr(settings, 'openrouter_enabled', False)
                        and settings.openrouter_api_key and settings.openrouter_model):
                    verdict = await is_relevant_via_openrouter_async(
                        expression.land, expression, issue_mode=issue_mode)
            except Exception as e:
                print(f"OpenRouter gate error for {redact_url(expression.url)}: {redact_text(e)}")
            written += record_verdict(expression, verdict)
        # The durable gates (language, stored verdict), then the lexical
        # score; a scoring error is raised to the batch, which counts the
        # page as an error.
        expression.relevance = gated_relevance(dictionary, expression)
        expression.readable_at = model.datetime.datetime.now()
        if expression.relevance is not None and expression.relevance > 0:
            expression.approved_at = model.datetime.datetime.now()

        # A query crawl at its last level (follow_links False) keeps the
        # outgoing links a former read stored: the closures of the other
        # queries pass through them. The corpus crawl replaces them.
        replace_links = follow_links is not False
        if follow_links is None:
            follow_links = expression.depth is not None and expression.depth < 3
        followed: list = []
        if (
                expression.relevance is not None and expression.relevance > 0
                and follow_links
                and links):
            print(f"Linking {len(links)} expressions to #{expression.id}")
            # sprint link-context: locate each link in the raw DOM (soup reused, no re-parse)
            # rank=dom_rank: when a URL appears both in the menu and in the
            # body, keep the body occurrence (sprint body-links T3).
            dom_map = link_context.extract_link_dom_map(
                raw_html, str(expression.url), soup=soup,
                rank=body_links.dom_rank) if raw_html else {}
            body_links.resolve(links, dom_map)
            for link in links:
                info = link_context.lookup_link_info(dom_map, link.url)
                ctx = link_context.extract_md_paragraph(
                    content, link.raw or link.url)
                if ctx is None and info is not None:
                    ctx = info.block_text
                followed.append((link.url, dict(
                    context=ctx,
                    dom=info.dom if info else None,
                    dom_html=info.dom_html if info else None,
                    kind=link.kind, kind_rule=link.kind_rule,
                    origin=link.origin)))
        if replace_links:
            writes.append(lambda: _write_links(expression, followed))
        _save_crawled(expression, written, writes)
        return 1
    else:
        if fetch_result.html is not None and not walled:
            # We had HTML but extraction yielded nothing usable
            print(
                f"All extraction methods failed for {redact_url(expression.url)}. Final status: "
                f"{expression.http_status}")
        if walled and not _keeps_its_text(expression.id):
            written += empty_text(expression)
            if footer:
                # The head of a video page is the video's own: it is kept and
                # scored. Dated as read, the page is left alone by `land
                # readable`, which would bring the footer back, or the notice
                # YouTube shows an old browser.
                written += _read_head(
                    expression, BeautifulSoup(raw_html or '', 'html.parser'))
                expression.lang = None
                written.append(model.Expression.lang)
                expression.relevance = gated_relevance(dictionary, expression)
                expression.readable_at = model.datetime.datetime.now()
                if expression.relevance > 0:
                    expression.approved_at = expression.readable_at
        expression.save(only=written)
        return 0


async def consolidate_land(
    land: model.Land,
    limit: int = 0,
    depth: Optional[int] = None,
    min_relevance: int = 0,
    llm_revalidate: bool = False,
    issue_mode: Optional[bool] = None,
    lock_sink: _LockSink = None,
    only: Optional[ModelSelect] = None,
    ids: Optional[List[int]] = None,
) -> tuple:
    """Consolidate a land by reprocessing expressions and rebuilding relationships.

    This function recalculates relevance scores, extracts links and media from
    existing content, and repairs the expression graph after external modifications.

    Args:
        land: The Land object to consolidate.
        limit: Maximum number of expressions to process (0 for unlimited).
        depth: Optional depth filter to process only expressions at this depth.
        min_relevance: Minimum relevance threshold for expressions to process.
        lock_sink: Optional callable handed every lock failure
            (``model.is_lock_error``) among the errors counted below. The
            returned counts do not change.
        only: Optional subquery of expression ids: the expressions outside
            it are left as they are. A query crawl (C4d, Y17) rebuilds so
            the links of the pages it reached that hold none; the land and
            batch lines are not printed then (the progress marker of the
            crawl job stays its own).
        ids: Optional list of expression ids (`land consolidate --ids`,
            C4e, Z3): the selection is limited to them, under the same
            filters, with the same treatment and the same lines. The caller
            checks that they belong to the land.

    Returns:
        tuple: A tuple of (total_processed, total_errors) counts.

    Notes:
        - Only processes expressions that have been approved or have readable content.
        - Recalculates relevance scores based on current land dictionary.
          A scoring error is the error of its expression, counted before
          any write: the stored score, links and media stay.
        - Respects existing LLM verdicts: an expression with validllm='non'
          keeps relevance=0 (it is never resurrected by the lexical recompute).
          The language gate holds too: a page whose language is outside the
          land's keeps relevance=0 and is not scored (`rejected_by_language`,
          then `rejected_by_gate`, the rule of `gated_relevance`).
          Without a verdict of this run, the verdict is read again when the
          expression is written, under the write lock: one that another
          process stored since the row was loaded decides the score.
        - With llm_revalidate=True, re-runs the OpenRouter gate (issue_mode
          honoured, None => settings.openrouter_issue_mode) and refreshes
          validllm/validmodel before applying the verdict. A page that the
          language gate rejects is not sent to it.
        - Atomic per expression (A03): each expression is first prepared
          (LLM gate, relevance, extraction, link rows) with NO relational
          mutation, then mutated inside a single short transaction. A lock,
          a disk eviction or a Ctrl-C therefore leaves that expression
          exactly as it was instead of stripping its links and medias.
          Two consequences worth knowing: an LLM verdict obtained for an
          expression whose mutation then fails is NOT persisted (replay the
          call), and `is_relevant_via_openrouter` must stay write-free --
          never add a save() to it, it runs outside the transaction.
          Target expressions created while resolving links (add_expression)
          stay in phase 1, in autocommit: creating them inside the
          transaction would leave phantom ids in url_index on rollback.
        - Scoped save: the expression row is written on `relevance` alone,
          plus `validllm` and `validmodel` when the gate returned a verdict.
          Its other columns are left as another writer may have set them
          since the row was loaded.
        - Deletes and recreates all expression links from content.
        - Resolves URL variants (http/https, www, trailing slash) onto the
          EXISTING corpus expression via the 3-key ladder (sprint
          dedup-selfloops) instead of creating duplicate rows; a link to a
          variant of the page itself never creates a self-loop.
        - Extracts and analyzes media from existing content.
        - Useful for repairing data after manual content edits or dictionary updates.
        - Does not re-fetch URLs; works with existing content in the database.
    """
    if only is None:
        print(f"Consolidating land {land.id}")
    # Columns the save() of phase 2 writes. A full-row save would write back
    # every column as it was loaded, over what another writer stored during
    # phase 1. The verdict pair is written only when the gate produced one.
    written_relevance = [model.Expression.relevance]
    written_verdict = written_relevance + [model.Expression.validllm,
                                           model.Expression.validmodel]
    dictionary = get_land_dictionary(land)

    # Select expressions to process
    query = model.Expression.select().where(
        model.Expression.land == land,
        (
            model.Expression.approved_at.is_null(False) |
            model.Expression.readable_at.is_null(False)
        )
    )
    if depth is not None:
        query = query.where(model.Expression.depth == depth)
    if min_relevance > 0:
        query = query.where(model.Expression.relevance >= min_relevance)
    if only is not None:
        query = query.where(model.Expression.id.in_(only))
    if ids is not None:
        query = query.where(model.Expression.id.in_(ids))

    total_processed = 0
    total_errors = 0

    # 3-key URL index of the whole land: readable links are resolved onto
    # existing expressions (variant-proof) before any creation. Expressions
    # created during the run are appended to the index.
    url_index = link_context.build_url_index(
        model.Expression.select(model.Expression.id, model.Expression.url)
        .where(model.Expression.land == land).tuples())

    batch_size = settings.parallel_connections
    # Keyset pagination by id, never OFFSET: the loop rewrites `relevance`,
    # which the min_relevance filter selects on, so each recomputed row can
    # leave the result set and an OFFSET would skip its neighbours (A02).
    # --limit keeps its meaning: a cap on attempts, not on successes.
    last_id = 0
    attempted = 0
    batch_number = 0

    while True:
        eff = batch_size if limit <= 0 else min(batch_size, limit - attempted)
        if eff <= 0:
            break
        current_expressions = list(
            query
            .where(model.Expression.id > last_id)
            .order_by(model.Expression.id)
            .limit(eff))
        if not current_expressions:
            break

        batch_number += 1
        if only is None:
            print(f"Consolidation batch {batch_number}")

        for expr in current_expressions:
            try:
                # ---- PHASE 1 : réseau + CPU, AUCUNE mutation de relation ----
                # A03 : rien n'est supprimé ni écrit avant que tout le
                # travail faillible soit fait. Le DELETE ouvrait la boucle et
                # un verrou SQLite, une éviction disque ou un Ctrl-C laissait
                # l'expression sans liens ni médias, readable intact.

                # 1. Re-validation LLM optionnelle (--llm=true), puis recalcul
                #    lexical, puis respect du verdict LLM existant.
                #    En mémoire seulement : le save() a lieu en phase 2.
                written = written_relevance
                # Une page que le garde de langue rejette vaut 0 quelle que
                # soit la réponse : elle n'est pas envoyée au juge.
                if (llm_revalidate and expr.readable and
                        not rejected_by_language(expr) and
                        len(str(expr.readable)) >= getattr(
                            settings, 'openrouter_readable_min_chars', 0)):
                    # O01 exclusion: consolidate_land IS a coroutine, but
                    # its loop is sequential — no sibling to starve — and
                    # test_32 patches this synchronous façade.
                    from .llm_openrouter import is_relevant_via_openrouter
                    verdict = is_relevant_via_openrouter(land, expr, issue_mode=issue_mode)
                    if verdict is True:
                        expr.validllm = 'oui'
                        expr.validmodel = settings.openrouter_model
                        written = written_verdict
                    elif verdict is False:
                        expr.validllm = 'non'
                        expr.validmodel = settings.openrouter_model
                        written = written_verdict
                    # verdict None (désactivé/budget/erreur) : ne pas toucher validllm
                # Une erreur de calcul du score rejoint le compteur de la
                # boucle, avant toute écriture : le score stocké reste.
                # Le garde de langue passe avant le score, comme dans
                # gated_relevance : une page qu'il rejette n'est pas notée.
                # Le verdict LLM, relu, s'applique en phase 2.
                lexical_rel = (0 if rejected_by_language(expr)
                               else expression_relevance(dictionary, expr))

                # 2. Extraire les liens sortants du contenu lisible
                # sprint body-links T2: quand le HTML brut est stocké
                # (--fullhtml), on rejoue Trafilatura en sortie HTML pour
                # récupérer les citations que la sérialisation markdown perd.
                stored_html = getattr(expr, 'html', None)
                readable_html = None
                if stored_html:
                    try:
                        readable_html = trafilatura.extract(
                            stored_html, include_links=True,
                            include_comments=False, include_images=True,
                            output_format='html', url=str(expr.url),
                            favor_recall=getattr(settings,
                                                 'link_favor_recall', True))
                    except Exception as e:
                        print(f"Trafilatura (html) a échoué sur #{expr.id}: {redact_text(e)}")
                links = body_links.extract_body_links(
                    expr.readable, readable_html, str(expr.url))
                if readable_html is None and expr.readable:
                    # Repli hérité: certains readables portent encore des
                    # ancres HTML brutes. Conservé tel quel (is_crawlable
                    # compris) pour ne rien perdre sur un land sans --fullhtml.
                    soup = BeautifulSoup(expr.readable, 'html.parser')
                    hrefs = [a.get('href') for a in soup.find_all('a')]
                    urls = [urljoin(str(expr.url), h)
                            for h in hrefs if isinstance(h, str) and h]
                    known = {link.key for link in links}
                    for extra in body_links.from_urls(
                            [u for u in urls if is_crawlable(u)]):
                        if extra.key not in known:
                            extra.order = len(links)
                            links.append(extra)
                            known.add(extra.key)
                nb_links = len(links)

                # 3. Préparer les arêtes — sans en créer aucune.
                # sprint link-context: backfill context/dom/dom_html depuis le
                # HTML stocké (--fullhtml) quand il est disponible
                dom_map = link_context.extract_link_dom_map(
                    stored_html, str(expr.url),
                    rank=body_links.dom_rank) if stored_html else {}
                body_links.resolve(links, dom_map)
                rows: List[dict] = []
                for link in links:
                    url = link.url
                    # variant-proof: resolve onto an existing corpus fiche
                    # (http/https, www, trailing slash absorbed) before
                    # falling back to creation.
                    target_id = link_context.resolve_url_in_index(url_index, url)
                    if target_id is None:
                        if not is_crawlable(url):
                            continue
                        # add_expression / add_to_url_index restent en phase 1,
                        # en autocommit : créer ces fiches dans la transaction
                        # laisserait des ids fantômes dans url_index au
                        # rollback (foreign_keys=1).
                        target_expr = add_expression(
                            land, url, expr.depth + 1 if expr.depth is not None else 1)
                        if not target_expr:
                            continue
                        target_id = target_expr.id
                        link_context.add_to_url_index(
                            url_index, target_id, str(target_expr.url))
                    if target_id == expr.id:
                        continue  # self-citation (permalink/variant) -> no self-loop
                    info = link_context.lookup_link_info(dom_map, url)
                    ctx = link_context.extract_md_paragraph(
                        expr.readable, link.raw or url)
                    if ctx is None and info is not None:
                        ctx = info.block_text
                    rows.append(dict(
                        source_id=expr.id,
                        target_id=target_id,
                        context=ctx,
                        dom=info.dom if info else None,
                        dom_html=info.dom_html if info else None,
                        kind=link.kind,
                        kind_rule=link.kind_rule,
                        origin=link.origin))

                # ---- PHASE 2 : mutations, transaction courte par expression ----
                with model.DB.atomic():
                    model.ExpressionLink.delete().where(
                        model.ExpressionLink.source == expr.id).execute()
                    # Respecter le verdict LLM : ne pas ressusciter une page
                    # rejetée ('non' => 0). Traçabilité scientifique. Sans
                    # verdict de ce passage, le verdict est relu ici : un
                    # autre processus a pu le poser depuis le chargement, la
                    # sauvegarde ciblée le garde, le score doit le suivre. Le
                    # DELETE ci-dessus tient déjà le verrou d'écriture : la
                    # valeur lue ne change plus avant le commit.
                    # Les deux gardes durables (langue, verdict) via
                    # rejected_by_gate, la règle de gated_relevance : le
                    # score lexical, calculé en phase 1, ne s'écrit que
                    # pour une page qu'aucun garde ne rejette.
                    if written is written_relevance:
                        expr.validllm = (model.Expression
                                         .select(model.Expression.validllm)
                                         .where(model.Expression.id == expr.id)
                                         .scalar())
                    expr.relevance = 0 if rejected_by_gate(expr) else lexical_rel
                    expr.save(only=written)
                    model.relevance_computed(expr.id, expr.readable)
                    for row in rows:
                        try:
                            # A savepoint: on PostgreSQL a refused row
                            # would undo the whole transaction, unsaid.
                            with model.DB.atomic():
                                model.ExpressionLink.create(**row)
                        except IntegrityError:
                            pass

                    # A04: reconcile medias by URL instead of purge-and-recreate.
                    # The old DELETE threw away the twelve enrichment columns
                    # (dimensions, EXIF, hashes, colours) on every run and
                    # changed the row id, which breaks external joins on
                    # mediacsv.id. `extract_medias` receives the readable
                    # STRING, not a soup: str(soup) escapes '&' into '&amp;'
                    # and corrupted every query-string media URL.
                    seen_media = (extract_medias(expr.readable, expr)
                                  if expr.readable else set())
                    stale = [m.id for m in
                             model.Media.select(model.Media.id, model.Media.url)
                             .where(model.Media.expression == expr.id)
                             if str(m.url).lower() not in seen_media]
                    for start in range(0, len(stale), 500):
                        model.Media.delete().where(
                            model.Media.id.in_(stale[start:start + 500])).execute()
                    nb_media = model.Media.select().where(model.Media.expression == expr.id).count()

                print(
                    f"Expression #{expr.id}: {nb_links} liens extraits, "
                    f"{nb_media} médias extraits.")

                total_processed += 1
            except Exception as e:
                print(f"Error consolidating expression {expr.id}: {redact_text(e)}")
                total_errors += 1
                _note_lock_error(e, lock_sink)

        attempted += len(current_expressions)
        last_id = current_expressions[-1].id

    return total_processed, total_errors


async def crawl_expression(expression: model.Expression, dictionary, session: aiohttp.ClientSession,
                           store_html: bool = False, issue_mode: Optional[bool] = None):
    """Crawl and process an expression using a multi-stage fallback pipeline.

    This function fetches and processes web content through a sophisticated pipeline
    with multiple extraction methods and fallback strategies.

    Args:
        expression: The Expression database object to process.
        dictionary: The land's word dictionary for relevance scoring.
        session: An aiohttp ClientSession for making HTTP requests.

    Returns:
        int: 1 if content was successfully processed, 0 on failure.

    Notes:
        - Pipeline stages: Direct fetch -> Trafilatura -> BeautifulSoup -> Mercury -> Archive.org
        - Preserves original HTTP status code throughout the pipeline.
        - Extracts links from content for building the expression graph.
        - Calculates relevance score using the land's dictionary, under the
          durable gates (`gated_relevance`); the LLM gate stores its answer
          (`record_verdict`).
        - Updates expression.http_status, expression.content, and expression.relevance.
        - Sets fetched_at timestamp on the expression.
        - Saves the columns it assigns and no other (_CRAWL_FETCH_COLUMNS,
          _CRAWL_CONTENT_COLUMNS, `html` under store_html, and the verdict
          pair when the gate answered).
        - Deprecated in favor of crawl_expression_with_media_analysis.
    """
    print(f"Crawling expression #{expression.id}: {redact_url(expression.url)}")
    written = list(_CRAWL_FETCH_COLUMNS)
    expression.fetched_at = model.datetime.datetime.now()

    fetch_result = await fetch_html(str(expression.url), session=session)
    expression.http_status = fetch_result.status_code
    expression.fetch_method = fetch_result.method_used
    raw_html = fetch_result.html

    # Persist raw HTML *before* extraction (sprint-html Sprint A + E)
    if store_html and raw_html:
        expression.html = _maybe_truncate_html(raw_html)
        written.append(model.Expression.html)
    written += _date_expression(expression, raw_html)

    content, links = _extract_content_and_links(
        raw_html, expression, source_method=fetch_result.method_used,
    )

    if content:
        soup = BeautifulSoup(raw_html if raw_html else content, 'html.parser')
        expression.title = str(get_title(soup) or expression.url)
        expression.description = str(get_description(soup)) if get_description(soup) else None
        expression.keywords = str(get_keywords(soup)) if get_keywords(soup) else None
        html_lang = str(soup.html.get('lang', '')) if soup.html else ''
        expression.lang = detect_content_language(content, html_lang)
        if expression.lang and not is_language_compatible(expression.lang, expression.land.lang):
            print(
                f"Language mismatch for expression #{expression.id}: lang='{expression.lang}' not "
                f"in land langs='{expression.land.lang}'")
        else:
            # A gate error falls back on the lexical score.
            verdict = None
            try:
                from .llm_openrouter import is_relevant_via_openrouter_async
                if getattr(settings, 'openrouter_enabled',
                           False) and settings.openrouter_api_key and settings.openrouter_model:
                    verdict = await is_relevant_via_openrouter_async(
                        expression.land, expression, issue_mode=issue_mode)
            except Exception as e:
                print(f"OpenRouter gate error for {redact_url(expression.url)}: {redact_text(e)}")
            written += record_verdict(expression, verdict)
        # The durable gates, then the lexical score; a scoring error is
        # raised to the caller.
        expression.relevance = gated_relevance(dictionary, expression)
        expression.readable_at = model.datetime.datetime.now()
        if expression.relevance is not None and expression.relevance > 0:
            expression.approved_at = model.datetime.datetime.now()
        model.ExpressionLink.delete().where(model.ExpressionLink.source == expression.id).execute()

        if (
                expression.relevance is not None and expression.relevance > 0
                and expression.depth is not None and expression.depth < 3
                and links):
            print(f"Linking {len(links)} expressions to #{expression.id}")
            # sprint link-context: locate each link in the raw DOM (soup reused, no re-parse)
            # rank=dom_rank: when a URL appears both in the menu and in the
            # body, keep the body occurrence (sprint body-links T3).
            dom_map = link_context.extract_link_dom_map(
                raw_html, str(expression.url), soup=soup,
                rank=body_links.dom_rank) if raw_html else {}
            body_links.resolve(links, dom_map)
            for link in links:
                info = link_context.lookup_link_info(dom_map, link.url)
                ctx = link_context.extract_md_paragraph(
                    content, link.raw or link.url)
                if ctx is None and info is not None:
                    ctx = info.block_text
                link_expression(expression.land, expression, link.url,
                                context=ctx,
                                dom=info.dom if info else None,
                                dom_html=info.dom_html if info else None,
                                kind=link.kind, kind_rule=link.kind_rule,
                                origin=link.origin)
        _save_crawled(expression, written)
        return 1
    else:
        print(
            f"All extraction methods failed for {redact_url(expression.url)}. Final status: "
            f"{expression.http_status}")
        expression.save(only=written)
        return 0


async def analyze_media(expression: model.Expression, session: aiohttp.ClientSession) -> list:
    """Analyze and extract detailed metadata for media associated with an expression.

    This function processes all media items linked to an expression, fetching and
    analyzing their properties using the MediaAnalyzer.

    Args:
        expression: The Expression database object whose media should be analyzed.
        session: An aiohttp ClientSession for downloading media files.

    Returns:
        list: A list of successfully analyzed media items.

    Notes:
        - Uses MediaAnalyzer for comprehensive media analysis.
        - Extracts metadata like dimensions, colors, format, EXIF data, etc.
        - Computes both fingerprints: image_hash (SHA-256, exact file)
          and perceptual_hash (dHash, same image recompressed).
        - Updates Media database records with analysis results.
        - Requires settings.media_analysis to be enabled.
        - Returns empty list if no media is found or analysis fails.
    """
    from .media_analyzer import MediaAnalyzer
    media_settings = {
        'user_agent': settings.user_agent,
        'min_width': getattr(settings, 'media_min_width', 100),
        'min_height': getattr(settings, 'media_min_height', 100),
        'max_file_size': getattr(settings, 'media_max_file_size', 10 * 1024 * 1024),
        'download_timeout': getattr(settings, 'media_download_timeout', 30),
        'max_retries': getattr(settings, 'media_max_retries', 2),
        'analyze_content': getattr(settings, 'media_analyze_content', False),
        'extract_colors': getattr(settings, 'media_extract_colors', True),
        'extract_exif': getattr(settings, 'media_extract_exif', True),
        'n_dominant_colors': getattr(settings, 'media_n_dominant_colors', 5)
    }
    analyzer = MediaAnalyzer(session, media_settings)
    analyzed_medias = []

    # Get all media URLs associated with this expression
    media_items = model.Media.select().where(model.Media.expression == expression)

    for media in media_items:
        try:
            analysis_result = await analyzer.analyze_image(media.url)
            if analysis_result:
                # Update media record with analysis results
                media.width = analysis_result.get('width')
                media.height = analysis_result.get('height')
                media.file_size = analysis_result.get('file_size')
                media.format = analysis_result.get('format')
                media.color_mode = analysis_result.get('color_mode')
                media.dominant_colors = json.dumps(analysis_result.get('dominant_colors', []))
                media.has_transparency = analysis_result.get('has_transparency')
                media.aspect_ratio = analysis_result.get('aspect_ratio')
                media.exif_data = json.dumps(analysis_result.get('exif_data', {}))
                media.image_hash = analysis_result.get('image_hash')
                media.perceptual_hash = analysis_result.get('perceptual_hash')
                media.content_tags = json.dumps(analysis_result.get('content_tags', []))
                media.nsfw_score = analysis_result.get('nsfw_score')
                media.analyzed_at = model.datetime.datetime.now()
                media.analysis_error = None
                media.save()

                analyzed_medias.append(media.url)
                print(f"Analyzed media: {redact_url(media.url)}")
            else:
                print(f"No analysis result for media: {redact_url(media.url)}")
        except Exception as e:
            print(f"Error analyzing media {redact_url(media.url)}: {redact_text(e)}")
            # Update media record with error
            media.analysis_error = str(e)
            media.analyzed_at = model.datetime.datetime.now()
            media.save()

    return analyzed_medias


def extract_md_links(md_content: str, base_url: Optional[str] = None):
    """Extract hyperlink targets from Markdown content.

    Thin backward-compatible wrapper over the unified parser
    ``link_context.extract_markdown_links`` (sprint EXTRACTLINKS-2026-06).
    The single parser fixes the legacy greedy regex on every axis: balanced
    parentheses (no overflow/truncation), ``<url>`` autolinks, image
    exclusion, and — via the new optional `base_url` — resolution of
    *relative* markdown links through ``urljoin``.

    Args:
        md_content: A string containing Markdown-formatted content.
        base_url: Source page URL; when given, relative targets are resolved
            to absolute (otherwise only absolute targets are kept).

    Returns:
        list: A list of URL strings (duplicates preserved; caller dedups).
    """
    return link_context.extract_markdown_links(md_content or "", base_url)


# What X serves to a client without JavaScript instead of a post, in the
# languages it was seen in. A page whose whole text is this notice has none.
_X_HOSTS = ('x.com', 'twitter.com', 't.co')
_X_NOTICES = ('JavaScript is disabled in this browser',
              'JavaScript est désactivé dans ce navigateur')
_X_NOTICE_LENGTH = 1000
# What is extracted from a YouTube video page instead of its content: the links
# of the footer of the site, in the languages they were seen in. Only a text
# made of these lines and of no other is the footer.
_YOUTUBE_HOSTS = ('youtube.com', 'youtu.be')
_YOUTUBE_FOOTER = frozenset((
    'Cancel Memberships', 'How YouTube works', 'Terms', 'Privacy', 'More',
    'About', 'Press', 'Copyright', 'Contact us', 'Creators', 'Advertise',
    'Developers', 'Policy & Safety', 'Test new features',
    'Résilier vos abonnements', 'Premiers pas sur YouTube',
    "Conditions d'utilisation", 'Confidentialité', 'Plus', 'Présentation',
    'Presse', "Droits d'auteur", 'Nous contacter', 'Créateurs', 'Publicité',
    'Développeurs', 'Règles et sécurité', 'Tester de nouvelles fonctionnalités'))
_TEXT_COLUMNS = [model.Expression.readable, model.Expression.readable_at,
                 model.Expression.approved_at, model.Expression.relevance]


def is_walled(url: str, text: str) -> bool:
    """True when `text`, read at `url`, is the notice of X and nothing more."""
    host = _host_key(url)
    if not any(host == h or host.endswith('.' + h) for h in _X_HOSTS):
        return False
    return len(text) < _X_NOTICE_LENGTH and any(n in text for n in _X_NOTICES)


def is_footer(url: str, text: str) -> bool:
    """True when `text`, read at `url`, is the footer of YouTube and nothing more."""
    host = _host_key(url)
    if not any(host == h or host.endswith('.' + h) for h in _YOUTUBE_HOSTS):
        return False
    lines = set(text.split('\n')) - {''}
    return bool(lines) and lines <= _YOUTUBE_FOOTER


def empty_text(expression: model.Expression) -> list:
    """Take the text of a page away, and what was computed from it; returns
    the columns to save. The caller checks that the page is not protected."""
    for column in _TEXT_COLUMNS:
        setattr(expression, column.name, None)
    return list(_TEXT_COLUMNS)


def _read_head(expression: model.Expression, soup: BeautifulSoup) -> list:
    """Take the title, description and keywords of a page from its head;
    returns the columns to save."""
    expression.title = str(get_title(soup) or expression.url)
    expression.description = str(get_description(soup)) if get_description(soup) else None
    expression.keywords = str(get_keywords(soup)) if get_keywords(soup) else None
    return [model.Expression.title, model.Expression.description,
            model.Expression.keywords]


def _domain_from_page(expression: model.Expression, raw_html: Optional[str]) -> list:
    """Give a page of a listed platform whose address names no author (a
    YouTube video) the domain its page names; returns the columns to save."""
    url = str(expression.url)
    if not raw_html or not _needs_html(url):
        return []
    found = domain_from_html(url, raw_html)
    if not found or found == expression.domain.name:
        return []
    expression.domain = model.Domain.get_or_create(name=found)[0]
    return [model.Expression.domain]


def found_in_page(url: str, domain: Optional[str]) -> bool:
    """True when `domain` is an author of the platform of `url` that only the
    page could give: the address names none, and the rule of the platform
    reads `domain` as an author (`youtube.com/@rtl`, not the `twitter.com/
    intent` of an older rule). A recompute from the address alone keeps it."""
    if not domain or '/' not in domain or not _needs_html(url):
        return False
    rule = _platform_rule(_host_key(domain.split('/', 1)[0]))
    # Percent-encoded, as in an address: the rules read `%C3%89`, not `É`.
    return (rule is not None and rule is _platform_rule(_host_key(url))
            and domain_from_url('https://' + quote(domain, safe='/@')) == domain)


async def follow_short_address(expression: model.Expression,
                               session: aiohttp.ClientSession, *,
                               reset_status: bool = False
                               ) -> Tuple[str, model.Expression]:
    """Give a page at a shortened address (t.co...) the address it leads to.

    The page is renamed to its destination, the short address kept in
    `original_url`; when the land already holds the destination, the page
    is merged into it, links and provenance carried. `reset_status` asks the
    next crawl to read the page again at its new address.

    Returns:
        The decision and the page to go on with: `renamed` (the page),
        `merged` (the page it was merged into), or the page left as it is
        with `unresolved` (no destination), `protected` (coded, corrected,
        marked or assigned), `removed` (the destination is in the trash of
        the land) or `not_crawlable` (only its domain is the destination's).
    """
    from mwi import normalize_pipeline
    from mwi.url_normalizer import normalize_url
    url = str(expression.url)
    destination = shorteners.rewrite(url)
    if destination is None:
        destination = await shorteners.resolve(url, session)
    if destination is None or normalize_url(destination) == url:
        return 'unresolved', expression
    destination = normalize_url(destination)
    if model.is_protected(expression.id):
        return 'protected', expression
    if not is_crawlable(destination):
        expression.domain = model.Domain.get_or_create(
            name=get_domain_name(destination))[0]
        expression.save(only=[model.Expression.domain])
        return 'not_crawlable', expression
    land = expression.land
    with model.DB.atomic('IMMEDIATE'):
        if _removed_from_land(land, destination):
            return 'removed', expression
        existing = model.Expression.get_or_none(
            model.Expression.url == destination, model.Expression.land == land)
        if existing is not None and existing.id != expression.id:
            if normalize_pipeline._merge_one(expression, existing) is None:
                return 'protected', expression
            return 'merged', existing
        normalize_pipeline._rename_one(expression, destination, reset_status)
    return 'renamed', expression


def add_expression(land: model.Land, url: str,
                   depth=0) -> Union[model.Expression, Literal[False]]:
    """Add a new expression (URL) to a land or retrieve existing one.

    This function creates a new expression in the database if it doesn't exist,
    or retrieves the existing expression for the same URL in the land.

    Args:
        land: The Land object to add the expression to.
        url: The URL of the expression.
        depth: The crawl depth level (default 0 for seed URLs).

    Returns:
        Union[model.Expression, bool]: The Expression object if successfully added
            or retrieved, False if the URL is not crawlable.

    Notes:
        - Applies the full URL normalization pipeline (mwi.url_normalizer)
          before insertion. This includes anchor removal, recursive archive
          unwrapping, host lowercasing, tracker stripping and (if enabled)
          scheme / www / mobile-subdomain canonicalization.
        - When normalization changes the URL, the original form is recorded
          in `Expression.original_url` for provenance.
        - Checks if URL is crawlable using is_crawlable().
        - Creates or retrieves the associated Domain object.
        - Returns existing expression if URL already exists in the land.
        - Returns False for non-crawlable URLs (PDFs, images, etc.).
        - Returns False for an address of `removedexpression` in this land
          (removed, or purged and kept as an exclusion) and for its
          variants, both compared after normalization. Only a restoration
          lifts it. A page the land already holds is returned, even when a
          variant of it was removed.
    """
    from mwi.url_normalizer import normalize_url
    raw_url = url
    url = normalize_url(url)
    if is_crawlable(url):
        expression = model.Expression.get_or_none(
            model.Expression.url == url,
            model.Expression.land == land)
        if expression is None:
            # An address removed from this land stays out of it, whichever
            # route brings it back (search, import, link, normalization).
            if _removed_from_land(land, url):
                return False
            domain_name = get_domain_name(url)
            domain = model.Domain.get_or_create(name=domain_name)[0]
            expression = model.Expression.create(
                land=land,
                domain=domain,
                url=url,
                original_url=(raw_url if raw_url != url else None),
                depth=depth)
        return expression
    return False


class _RemovedForms:
    """The normalized addresses of `removedexpression`, as read through one
    connection under one set of rules: row ids by (land id, address)."""

    def __init__(self, connection: Any, rules: str) -> None:
        self.connection = connection
        self.rules = rules
        self.last = 0
        self.rows: Dict[Tuple[int, str], List[int]] = {}


_removed_forms: Optional[_RemovedForms] = None


def _removed_from_land(land: model.Land, url: str) -> bool:
    """Tell whether the normalized `url` is an address removed from `land`
    or excluded from it (`removedexpression`).

    The trash keeps the address the page had, normalized under the rules of
    its day or not at all: it is compared on its form under the current
    rules. Each row is normalized once. Ids only grow (AUTOINCREMENT), so a
    call reads the rows added since the last one, by any process; a match is
    read again in the base, since a restoration deletes its row.
    """
    global _removed_forms
    from mwi.url_normalizer import _get_rules, normalize_url
    trash = model.RemovedExpression
    connection, rules = model.DB.connection(), repr(_get_rules())
    forms = _removed_forms
    if (forms is None or forms.connection is not connection
            or forms.rules != rules):
        forms = _removed_forms = _RemovedForms(connection, rules)
    for row_id, land_id, stored in (
            trash.select(trash.id, trash.land, trash.url)
            .where(trash.id > forms.last).order_by(trash.id).tuples()):
        forms.rows.setdefault(
            (land_id, normalize_url(stored)), []).append(row_id)
        forms.last = row_id
    ids = forms.rows.get((land.id, url))
    return bool(ids) and trash.select().where(
        (trash.land == land) & trash.id.in_(ids)).exists()


def _note_removed_link(land: model.Land, url: str) -> None:
    """Hand `url` to the sink of the crawl when a link towards it was
    refused because its address was removed from the land or excluded
    (O13); a link to a non crawlable address is not counted."""
    sink = _REMOVED_LINK_SINK.get()
    if sink is None:
        return
    from mwi.url_normalizer import normalize_url
    if _removed_from_land(land, normalize_url(url)):
        sink(url)


def unwrap_archive_url(url: str) -> str:
    """Extract the original URL from an archive.org or ghostarchive.org URL.

    Backwards-compatible wrapper around mwi.url_normalizer._unwrap_archive
    (recursive). Kept for callers outside the canonical pipeline.
    """
    from mwi.url_normalizer import _unwrap_archive
    return _unwrap_archive(url)


def domain_from_url(url: str) -> str:
    """Extract the logical domain from a URL via the platform heuristics table.

    Unwraps archive URLs, then looks the host up in the platform heuristics
    table (``mwi.platform_heuristics.PLATFORM_HEURISTICS``, overridable via
    ``settings.platform_heuristics``). If the host matches a listed platform
    that has a ``url`` regex, the captured editorial entity is returned (e.g.
    ``youtube.com/@channel``, ``twitter.com/handle``); otherwise the bare
    netloc is returned. Hosts absent from the table always resolve to their
    netloc — only listed platforms are ever refined. Pure: no I/O.
    """
    unwrapped_url = unwrap_archive_url(url)
    netloc = urlparse(unwrapped_url).netloc
    rule = _platform_rule(_host_key(netloc))
    if rule and rule.get('url'):
        matches = re.findall(rule['url'], unwrapped_url)
        if matches:
            return _normalize_entity(matches[0], rule)
    return netloc


def _normalize_entity(entity: str, rule: dict) -> str:
    """Apply optional per-platform normalizations to a captured entity.

    - ``lower``: lowercase the entity — for platforms whose handle is
      case-insensitive (twitter/x, instagram...), so ``JLMelenchon`` and
      ``jlmelenchon`` collapse to one node.
    - ``alias``: replace the platform host with a canonical alias and drop any
      subdomain, unifying e.g. ``twitter.com`` / ``www.twitter.com`` / ``x.com``
      under a single ``x.com/<handle>`` node.
    - ``prefix``: prepend a fixed ``host/`` to a capture that is only the entity
      segment (used when a single regex must extract the author from two URL
      forms, e.g. ``blogs.mediapart.fr/<author>/blog`` and the legacy
      ``blogs.mediapart.fr/blog/<author>``).

    The captured entity is URL-decoded first (``unquote``) so a percent-encoded
    accented slug — e.g. ``s%C3%A9bastien-melenchon`` — becomes
    ``sébastien-melenchon`` instead of being truncated at the ``%``.
    """
    entity = unquote(entity)
    prefix = rule.get('prefix')
    if prefix:
        entity = prefix + entity
    if rule.get('lower'):
        entity = entity.lower()
    alias = rule.get('alias')
    if alias and '/' in entity:
        entity = alias + '/' + entity.split('/', 1)[1]
    return entity


# Backwards-compatible alias: get_domain_name is the historical name that
# link_expression, update_heuristic, normalize_pipeline and the controller
# still call. domain_from_url is the canonical name (sprint-heuristique).
get_domain_name = domain_from_url


# --- Platform heuristics table (sprint-heuristique) --------------------------
#
# One unified table, host suffix -> {"url": regex|None, "html": signal}. The URL
# rule extracts the editorial entity from the path (channel / handle / subreddit
# / author...) where it is present; the HTML signal recovers it from the page
# for opaque hosts (heuristic update --html), then re-resolves through the URL
# rule. Only hosts in the table are ever re-grouped by heuristic update; every
# other host keeps its bare netloc. The 163-entry default lives in
# mwi/platform_heuristics.py; override via settings.platform_heuristics.


def _platform_heuristics() -> dict:
    """Return the active platform heuristics table (settings override wins)."""
    override = getattr(settings, 'platform_heuristics', None)
    return override if override else _PLATFORM_HEURISTICS


def _host_key(netloc_or_url: str) -> str:
    """Lowercased host without a leading 'www.' (accepts a netloc or a URL)."""
    host = netloc_or_url
    if '/' in host:
        host = urlparse(host).netloc
    host = host.lower()
    return host[4:] if host.startswith('www.') else host


def _platform_rule(host: str):
    """Return the platform rule for a host (label-suffix match), or None."""
    if not host:
        return None
    for suffix, rule in _platform_heuristics().items():
        if host == suffix or host.endswith('.' + suffix):
            return rule
    return None


def _is_opaque(url: str) -> bool:
    """True when the URL host is a listed platform (in the heuristics table)."""
    return _platform_rule(_host_key(url)) is not None


def _opaque_platforms() -> frozenset:
    """Compat: the set of listed platform suffixes (tooling/tests)."""
    return frozenset(_platform_heuristics().keys())


# --- HTML signal extractors (sprint-heuristique) -----------------------------
# Each maps a declarative signal name (the "html" field of a platform rule) to a
# function that recovers the editorial URL that signal points to, resolved
# against base_url, or None. domain_from_html applies the ONE signal declared
# for the page's platform — no fixed cascade.

def _meta_url(soup: BeautifulSoup, key: str) -> str:
    """Return a meta tag's content by property= (og:) or name= (twitter:)."""
    tag = soup.find('meta', attrs={'property': key}) \
        or soup.find('meta', attrs={'name': key})
    if tag and tag.has_attr('content'):
        content = tag['content']
        if isinstance(content, str):
            return content.strip()
    return ""


def _ldjson_url(soup: BeautifulSoup, base_url: str, keys) -> Optional[str]:
    """First url/@id under any of ``keys`` (e.g. author, publisher) in JSON-LD.

    Walks every ``application/ld+json`` script, flattening ``@graph``. Resolves
    the result against ``base_url``. Never raises: malformed blocks are skipped.
    """
    def _url_of(node) -> Optional[str]:
        if isinstance(node, dict):
            for k in ('url', '@id'):
                v = node.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
        elif isinstance(node, list):
            for item in node:
                found = _url_of(item)
                if found:
                    return found
        return None

    for script in soup.find_all('script', attrs={'type': 'application/ld+json'}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        nodes = data.get('@graph', [data]) if isinstance(data, dict) else data
        if isinstance(nodes, dict):
            nodes = [nodes]
        if not isinstance(nodes, list):
            continue
        for key in keys:
            for node in nodes:
                if isinstance(node, dict):
                    found = _url_of(node.get(key))
                    if found:
                        return urljoin(base_url, found)
    return None


def _sig_canonical(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    link = soup.find('link', attrs={'rel': 'canonical'})
    if link and link.has_attr('href'):
        href = link['href']
        if isinstance(href, str) and href.strip():
            return urljoin(base_url, href.strip())
    return None


def _sig_og_url(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    for key in ('og:url', 'twitter:url'):
        content = _meta_url(soup, key)
        if content:
            return urljoin(base_url, content)
    return None


def _sig_rel_author(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    a = soup.find('a', attrs={'rel': 'author'})
    if a and a.has_attr('href'):
        href = a['href']
        if isinstance(href, str) and href.strip():
            return urljoin(base_url, href.strip())
    return None


def _sig_ldjson_author(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    return _ldjson_url(soup, base_url, ('author',))


def _sig_ldjson_publisher(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    return _ldjson_url(soup, base_url, ('publisher',))


def _sig_itemprop_author(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    """Author URL from schema.org microdata (``itemprop``).

    YouTube ``/watch`` pages carry no JSON-LD; the channel lives in a
    ``<span itemprop="author"><link itemprop="url" href=".../@Channel"></span>``
    Person block. Reads the nested ``itemprop="url"`` href, falling back to the
    author element's own ``href`` (``<a itemprop="author" href=…>`` sites).
    """
    # attrs= as a positional-ish kwarg confuses the overloads; the call is
    # the documented one.
    author = soup.find(attrs={'itemprop': 'author'})  # type: ignore[call-overload]
    if author is None:
        return None
    link = author.find(attrs={'itemprop': 'url'})
    for node in (link, author):
        if node is not None and node.has_attr('href'):
            href = node['href']
            if isinstance(href, str) and href.strip():
                return urljoin(base_url, href.strip())
    return None


def _sig_dailymotion_channel(soup: BeautifulSoup, base_url: str) -> Optional[str]:
    """Dailymotion channel from the embedded SSR state JSON.

    Video pages return a 200 JS shell with no JSON-LD/canonical/microdata, but
    the uploader lives in a ``"channel":{…,"name":"<screenname>"}`` blob inside
    a ``<script>``. ``name`` is the URL slug (``dailymotion.com/<name>``), so
    the recovered URL re-resolves through the platform rule to the channel.
    """
    for script in soup.find_all('script'):
        text = script.string or ''
        if '"channel"' not in text:
            continue
        match = re.search(r'"channel":\{[^{}]*?"name":"([^"]+)"', text)
        if match:
            return urljoin(base_url, '/' + match.group(1))
    return None


# dc_creator / citation_author are name-only meta tags (an author NAME, not a
# URL). Without a URL to re-resolve they cannot refine the domain, so they fall
# back to canonical (the record URL) — which resolves to the host, i.e. no harm.
_SIGNAL_EXTRACTORS = {
    'canonical': _sig_canonical,
    'og_url': _sig_og_url,
    'rel_author': _sig_rel_author,
    'ldjson_author': _sig_ldjson_author,
    'ldjson_publisher': _sig_ldjson_publisher,
    'itemprop_author': _sig_itemprop_author,
    'dailymotion_channel': _sig_dailymotion_channel,
    'dc_creator': _sig_canonical,
    'citation_author': _sig_canonical,
}


def editorial_url_from_html(html: str, base_url: str,
                            signal: str = 'canonical') -> Optional[str]:
    """Recover the editorial URL a platform's declarative ``signal`` points to.

    Applies exactly ONE signal (the platform's ``html`` field) — not a fixed
    cascade — so each platform resolves via the signal the annex assigned it
    (a video's channel via ``ldjson_author``, a custom-domain blog via
    ``canonical``, etc.). Returns ``None`` when the signal yields nothing; the
    caller then falls back to the URL heuristic.
    """
    if not html:
        return None
    soup = BeautifulSoup(html, 'html.parser')
    extractor = _SIGNAL_EXTRACTORS.get(signal, _sig_canonical)
    return extractor(soup, base_url)


# The consent screens a platform shows a client in Europe instead of the page:
# what their HTML names is the screen, never the author of the page.
_CONSENT_HOSTS = ('consent.google.com', 'consent.youtube.com',
                  'consent.yahoo.com', 'guce.yahoo.com')


def domain_from_html(url: str, html: str) -> Optional[str]:
    """Resolve the logical domain from the page HTML.

    Looks up the page host's platform rule, applies its declared HTML signal via
    :func:`editorial_url_from_html` to recover a better editorial URL, then
    re-resolves it through :func:`domain_from_url`. Returns ``None`` when the
    host is unlisted, the signal yields nothing or names a consent screen, so
    the caller can fall back to the URL heuristic.
    """
    rule = _platform_rule(_host_key(url))
    if not rule:
        return None
    editorial_url = editorial_url_from_html(html, url, rule.get('html', 'canonical'))
    if not editorial_url:
        return None
    host = _host_key(editorial_url)
    if any(host == h or host.endswith('.' + h) for h in _CONSENT_HOSTS):
        return None
    return domain_from_url(editorial_url)


def _needs_html(url: str) -> bool:
    """True when HTML resolution could actually help for this URL.

    Two conditions: (1) the platform declares an HTML signal (not a subdomain
    host and not unlisted), and (2) the URL alone did NOT extract the entity —
    ``domain_from_url`` still returns the bare netloc. When a url rule already
    captured the entity (e.g. ``blogs.mediapart.fr/jacqueslancier``), the URL is
    authoritative and no fetch is needed.
    """
    rule = _platform_rule(_host_key(url))
    if not rule or not rule.get('html'):
        return False
    netloc = urlparse(unwrap_archive_url(url)).netloc
    return domain_from_url(url) == netloc


def resolve_domain(expression: model.Expression, *,
                   html: Optional[str] = None) -> str:
    """Resolve an expression's logical domain, HTML-aware for opaque hosts.

    Pure orchestrator — no network, no database. For a non-opaque host the URL
    heuristic is authoritative and no HTML is consulted. For an opaque host,
    when HTML is available (stored under ``--fullhtml`` on the expression, or
    fetched by the batch driver and passed as ``html``) the HTML signal takes
    precedence, falling back to the URL heuristic when it yields nothing. The
    caller owns fetching.
    """
    url = str(expression.url)
    url_domain = domain_from_url(url)
    if not _needs_html(url):
        # Entity already extracted from the URL (path/subdomain), no HTML signal,
        # or unlisted host: the URL resolution is authoritative.
        return url_domain
    effective_html = html if html is not None else getattr(expression, 'html', None)
    if not effective_html:
        return url_domain
    return domain_from_html(url, effective_html) or url_domain


def remove_anchor(url: str) -> str:
    """Remove the anchor (fragment) from a URL.

    This function strips the hash fragment identifier from a URL, returning
    only the base URL without the anchor portion.

    Args:
        url: The URL to process.

    Returns:
        str: The URL without the anchor portion, or the original URL if no anchor exists.

    Notes:
        - Removes everything after and including the '#' character.
        - Returns the original URL if no '#' is found.
        - Useful for deduplicating URLs that differ only by anchor.
    """
    anchor_pos = url.find('#')
    return url[:anchor_pos] if anchor_pos > 0 else url


def link_expression(land: model.Land, source_expression: model.Expression, url: str, *,
                    context: Optional[str] = None, dom: Optional[str] = None,
                    dom_html: Optional[str] = None, kind: Optional[str] = None,
                    kind_rule: Optional[str] = None,
                    origin: Optional[str] = None) -> bool:
    """Create a link from a source expression to a target expression.

    This function adds a new expression for the target URL and creates a directed
    link in the expression graph from source to target.

    Args:
        land: The Land object containing both expressions.
        source_expression: The Expression object that contains the link.
        url: The URL of the target expression to link to.
        context: Markdown paragraph of the source readable containing the link
            (sprint link-context). Optional, keyword-only.
        dom: CSS-like path from the document root to the parent of the <a> tag.
            Optional, keyword-only.
        dom_html: outerHTML of the closest block ancestor of the <a> tag,
            truncated. Optional, keyword-only.
        kind: structural zone of the link (body/nav/toc/reco/ref), kind_rule
            the rule that decided, origin the extraction leg that saw it
            (sprint body-links). All optional, keyword-only; NULL means body.

    Returns:
        bool: True if the link was successfully created, False otherwise.

    Notes:
        - Automatically creates target expression with depth = source.depth + 1.
        - Creates ExpressionLink record in the database.
        - Handles IntegrityError silently (link already exists).
        - Returns False if target URL is not crawlable.
        - A link refused because its address was removed from the land or
          excluded is counted by the crawl in progress (O13).
        - Builds the directed graph structure for land crawling.
    """
    target_expression = add_expression(land, url, source_expression.depth + 1)
    if target_expression is False:
        _note_removed_link(land, url)
        return False
    if target_expression:
        if target_expression.id == source_expression.id:
            return False  # self-citation (permalink/variant) -> no self-loop
        try:
            # A savepoint: the page is being saved in a transaction, which a
            # refused link would undo entirely on PostgreSQL.
            with model.DB.atomic():
                model.ExpressionLink.create(
                    source_id=source_expression.id,
                    target_id=target_expression.id,
                    context=context,
                    dom=dom,
                    dom_html=dom_html,
                    kind=kind,
                    kind_rule=kind_rule,
                    origin=origin)
            return True
        except IntegrityError:
            pass
    return False


# An IPv6 literal host, with an optional zone id and port: the only form
# in which square brackets are legal in a netloc (RFC 3986 §3.2.2).
_IPV6_HOST = re.compile(r"^\[[0-9A-Fa-f:.]+(?:%25[^\]]+)?\](?::\d+)?$")


def is_crawlable(url: str):
    """Check whether a URL is valid and suitable for crawling.

    This function validates URLs to ensure they are HTTP/HTTPS and do not point
    to binary files or documents that should not be crawled.

    Args:
        url: The URL to validate.

    Returns:
        bool: True if the URL is crawlable, False otherwise.

    Notes:
        - Requires URL to start with 'http://' or 'https://'.
        - Excludes addresses of the local network (`mwi.local_network`).
        - Excludes URLs ending with image extensions (.jpg, .png, etc.).
        - Excludes URLs ending with document extensions (.pdf, .doc, etc.).
        - Excludes URLs ending with data files (.csv, .xlsx, etc.).
        - Returns False for any URL that raises an exception during parsing.
    """
    try:
        if not url or not url.startswith(('http://', 'https://')):
            return False
        parsed = urlparse(url)
        # A bracketed host is only legal as an IPv6 literal. Python >= 3.11
        # raises ValueError while parsing "https://[domain]/x"; 3.9 returns
        # hostname='domain' without complaining. Reject it explicitly so the
        # verdict is the same on every supported interpreter instead of being
        # borrowed from whichever stdlib happens to be installed.
        host = parsed.netloc.rsplit('@', 1)[-1]
        if ('[' in host or ']' in host) and not _IPV6_HOST.match(host):
            return False
        # The names are looked up when the page is read, not for each link.
        if local_network.names_local(url):
            return False
        # Test the extension on the PATH only (not the whole URL): a query
        # string or fragment must not smuggle a binary past the filter
        # (…/doc.pdf?dl=1) nor make an editorial URL look binary (…/article#x).
        path = parsed.path.lower()
        exclude_ext = ('.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.svg',
                       '.ico', '.pdf', '.txt', '.csv', '.xls', '.xlsx', '.doc',
                       '.docx', '.ppt', '.pptx', '.zip', '.mp4', '.webm',
                       '.mp3', '.wav')
        return not path.endswith(exclude_ext)
    except Exception:
        return False


def _stored_medias(expression: model.Expression) -> Dict[str, model.Media]:
    """The media rows of a page, by address in lowercase."""
    return {str(media.url).lower(): media for media in
            model.Media.select().where(model.Media.expression == expression)}


def _store_media(expression: model.Expression, stored: Dict[str, model.Media],
                 url: str, media_type: str) -> None:
    """Add a media to a page, once whatever the case of its address.

    A row stored in lowercase, as the crawl did, takes the address the page
    gives; it keeps its number and its measures.
    """
    key = url.lower()
    media = stored.get(key)
    if media is None:
        stored[key] = model.Media.create(expression=expression, url=url,
                                         type=media_type)
    elif media.url == key != url:
        media.url = url
        media.save(only=[model.Media.url])


def extract_medias(content, expression: model.Expression) -> set:
    """Extract media references from HTML or Markdown content and save to database.

    This function identifies and extracts image, video, and audio URLs from content,
    resolves them to absolute URLs, and creates Media database records.

    Args:
        content: Either a BeautifulSoup object or string containing HTML/Markdown.
        expression: The Expression database object to associate media with.

    Returns:
        set: every media URL referenced by ``content``, resolved and
        lowercased -- INCLUDING the ones the extension gate refused to
        create a row for. Callers use it to reconcile: a Media row whose URL
        is absent from this set is the only one that has really vanished.
        Lowercase on both sides because the crawl once stored its addresses
        so, and `/wp-content/IMG.jpg` must not be recreated forever.

    Notes:
        - Supports HTML <img>, <video>, and <audio> tags.
        - Supports Markdown image syntax ![alt](url).
        - Supports custom markers like [IMAGE: url], [VIDEO: url], [AUDIO: url].
        - Handles srcset attribute for responsive images.
        - Handles <source> elements within video/audio tags.
        - Resolves relative URLs to absolute URLs using expression.url.
        - Validates file extensions before creating media records.
        - Prevents duplicate media entries for the same expression and URL.
    """
    print(f"Extracting media from #{expression.id}")

    IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg")

    def has_allowed_extension(url: str, extensions: tuple) -> bool:
        if not url:
            return False
        if url.lower().startswith('data:'):
            return True
        path_only = urlparse(url).path.lower()
        return any(path_only.endswith(ext) for ext in extensions)

    raw_representation = str(content)
    soup = content if hasattr(
        content, 'find_all') else BeautifulSoup(
        raw_representation, 'html.parser')

    stored = _stored_medias(expression)
    seen: set = set()

    def register_media(raw_url: str, media_type: str):
        if not raw_url:
            return
        clean_url = raw_url.strip()

        resolved_url = resolve_url(str(expression.url), clean_url)
        # Recorded BEFORE the extension gate: an existing row for an
        # extension-less media (…/img.php) is still referenced by the page,
        # so reconciliation must not treat it as vanished.
        seen.add(resolved_url.lower())

        if media_type == 'img' and not has_allowed_extension(clean_url, IMAGE_EXTENSIONS):
            return

        _store_media(expression, stored, resolved_url, media_type)

    for tag in ['img', 'video', 'audio']:
        for element in soup.find_all(tag):
            # BeautifulSoup 4.13 types attribute access as
            # `str | AttributeValueList | None` (a multi-valued attribute such
            # as class comes back as a list). str() is the honest narrowing
            # here: these attributes are single-valued in HTML, and a stray
            # list would have been stringified by the old code anyway.
            primary_src = element.get('src')
            if primary_src:
                register_media(str(primary_src), tag)

            if tag == 'img':
                srcset = element.get('srcset')
                if srcset:
                    for candidate in str(srcset).split(','):
                        candidate_url = candidate.strip().split(' ')[0]
                        register_media(candidate_url, 'img')
            if tag in ('video', 'audio'):
                for source in element.find_all('source'):
                    src = source.get('src')
                    if src:
                        register_media(str(src), tag)

    markdown_text = raw_representation if raw_representation else soup.get_text(separator='\n')

    # One shared reader (A04): balanced parentheses, CommonMark title dropped,
    # <url> unwrapped. The previous regex truncated `Paris_(1).jpg` and kept
    # the chevrons of `<...>` destinations.
    for token in link_context.iter_markdown_image_tokens(markdown_text):
        register_media(token, 'img')

    for label, url in re.findall(r'\[(IMAGE|VIDEO|AUDIO):\s*([^\]]+)\]',
                                 markdown_text, flags=re.IGNORECASE):
        media_type = label.lower()
        if media_type == 'image':
            media_type = 'img'
        register_media(url, media_type)

    return seen


def get_readable(content):
    """Extract readable text from HTML content while preserving media references.

    This function extracts clean text from HTML while converting media elements
    into text markers that can be later extracted.

    Args:
        content: A BeautifulSoup object containing HTML content.

    Returns:
        str: Clean text with media elements replaced by markers like [IMAGE: url].

    Notes:
        - Replaces <img> tags with [IMAGE: url] markers.
        - Replaces <video> tags with [VIDEO: url] markers.
        - Replaces <audio> tags with [AUDIO: url] markers.
        - Removes extra whitespace and empty lines.
        - Preserves URLs for media extraction via extract_medias().
        - Returns text with one non-empty line per line.
    """
    # Insérer des marqueurs pour les médias avant d'extraire le texte
    for tag, label in [('img', 'IMAGE'), ('video', 'VIDEO'), ('audio', 'AUDIO')]:
        for element in content.find_all(tag):
            src = element.get('src')
            if src:
                marker = f"[{label}: {src}]"
                # Remplacer la balise entière par le marqueur
                element.replace_with(marker)
    text = content.get_text(separator=' ')
    lines = text.split("\n")
    text_lines = [line.strip() for line in lines if len(line.strip()) > 0]
    return "\n".join(text_lines)


def clean_html(soup):
    """Remove non-valuable DOM elements from HTML for content extraction.

    This function removes elements that typically don't contain useful content
    like scripts, navigation, footers, etc.

    Args:
        soup: A BeautifulSoup object containing HTML to clean.

    Returns:
        BeautifulSoup: The same soup object with unwanted elements removed.

    Notes:
        - Removes script, style, iframe, and form tags.
        - Removes footer, nav, menu, social, and modal elements.
        - Modifies the soup object in place.
        - Useful for extracting main content before text analysis.
    """
    remove_selectors = ('script', 'style', 'iframe', 'form', 'footer', '.footer',
                        'nav', '.nav', '.menu', '.social', '.modal')
    for selector in remove_selectors:
        for tag in soup.select(selector):
            tag.decompose()


def get_land_dictionary(land: model.Land):
    """Retrieve the word dictionary associated with a land.

    This function fetches all Word objects that are part of a land's dictionary,
    used for relevance scoring and text analysis.

    Args:
        land: The Land object whose dictionary to retrieve.

    Returns:
        A Peewee query object containing Word records associated with the land.

    Notes:
        - Returns a query that can be further filtered or iterated.
        - Words are linked to lands via the LandDictionary join table.
        - Dictionary words are stemmed forms used for matching content.
    """
    return model.Word.select() \
        .join(model.LandDictionary, JOIN.LEFT_OUTER) \
        .where(model.LandDictionary.land == land)


# Expressions read at once by `land_relevance`, one page of ids at a time.
RELEVANCE_PAGE = 500


def land_relevance(land: model.Land):
    """Calculate and update relevance scores for all expressions in a land.

    This function recalculates relevance scores for all the expressions of a land
    that were read, based on the current land dictionary.

    Args:
        land: The Land object whose expressions should be scored.

    Notes:
        - Only processes expressions with a text, or dated as read: a video
          whose page gave no text is scored on its title.
        - Uses gated_relevance() to calculate individual scores: a page
          whose language is outside the land's, or whose stored verdict is
          validllm='non', stays at 0; the others get expression_relevance().
        - Updates expression.relevance field in the database.
        - Relevance is based on dictionary word frequency in title and content.
        - Higher scores indicate better match with land's topic/theme.
        - Writes `relevance` alone: the other columns of a row may have been
          changed by another writer since the row was loaded.
        - A scoring error is printed and counted; that row keeps its stored
          score and the loop goes on. The closing line counts both:
          `Relevance: <n> expressions updated, <e> kept on a scoring error`.
        - Reads by pages of increasing ids (RELEVANCE_PAGE rows), no cursor
          left open while it writes. The announced count is read before the
          loop: a row given a text meanwhile is scored if its id is above
          the page being written, not otherwise.
    """
    written = [model.Expression.relevance]
    words = get_land_dictionary(land)
    select = model.Expression.select() \
        .where(model.Expression.land == land,
               model.Expression.readable.is_null(False)
               | model.Expression.readable_at.is_null(False))
    row_count = select.count()
    if row_count > 0:
        print(f"Updating relevances for {row_count} expressions, it may take some time.")
        updated = errors = 0
        # Pages of ids, each read in full by list() before its first write,
        # as in consolidate_land: a write made while a SELECT was still being
        # stepped failed at once with "database is locked" as soon as another
        # connection had committed meanwhile (T14, MO1b, PL2a). Never OFFSET:
        # the loop rewrites the rows it selects.
        last_id = 0
        while True:
            page = list(select
                        .where(model.Expression.id > last_id)
                        .order_by(model.Expression.id)
                        .limit(RELEVANCE_PAGE))
            if not page:
                break
            last_id = page[-1].id
            for expression in page:
                try:
                    score = gated_relevance(words, expression)
                except Exception as e:
                    print(f"Error computing relevance for #{expression.id} "
                          f"({redact_url(expression.url)}): {redact_text(e)}")
                    errors += 1
                    continue
                expression.relevance = score
                expression.save(only=written)
                model.relevance_computed(expression.id, expression.readable)
                updated += 1
        print(f"Relevance: {updated} expressions updated, {errors} kept on a scoring error")


def _resolve_text_lang(expression: model.Expression) -> str:
    """Resolve the language to use for tokenizing/stemming an expression.

    Sprint-multilang (D4). Returns the expression's detected language when it
    belongs to the land's accepted languages, otherwise the land's primary
    language. Always returns a base ISO 639-1 code (e.g. 'en', never 'en-US').
    """
    land_langs = [code.strip().lower() for code in
                  str(expression.land.lang or 'fr').split(',')
                  if code.strip()]
    expr_lang = str(expression.lang or '').split('-')[0].strip().lower()
    if expr_lang:
        for land_lang in land_langs:
            if land_lang.split('-')[0] == expr_lang:
                return expr_lang
    return land_langs[0].split('-')[0] if land_langs else 'fr'


def expression_relevance(dictionary, expression: model.Expression) -> int:
    """Calculate expression relevance score based on land dictionary word matches.

    This function computes a weighted relevance score by counting dictionary word
    occurrences in the expression's title and readable content.

    Args:
        dictionary: A Peewee query result containing Word objects from the land dictionary.
        expression: The Expression object to score.

    Returns:
        int: The relevance score (title matches × 10 + content matches × 1).

    Raises:
        Exception: whatever tokenization or stemming raises. A scoring error
            is not a score of 0: each caller counts it as the error of its
            unit and writes no score for it.

    Notes:
        - Title matches are weighted 10x more than content matches.
        - Tokenization and stemming use the language resolved by
          `_resolve_text_lang` (expression language if accepted by the land,
          otherwise the land's primary language). Sprint-multilang.
        - The text is matched against ALL dictionary lemmas (multilingual
          union, see Word.lang). Each distinct lemma counts once: a term
          stored once per land language, or two cases of one term, share
          a lemma and must not double its hits (decision W14, 2026-12-17).
        - Matches whole words only (word boundaries).
        - Returns 0 if title or readable content is missing.
        - Falls back to the unicode tokenizer if NLTK or the language's punkt
          model is unavailable.
    """
    lemmas = sorted({str(w.lemma) for w in dictionary})
    text_lang = _resolve_text_lang(expression)
    punkt_lang = _PUNKT_LANGS.get(text_lang)

    def get_relevance(text, weight) -> list:
        if not isinstance(text, str):  # Ensure text is a string
            text = str(text or '')  # a missing text is not the word "None"
        if _NLTK_OK and punkt_lang:
            tokens = word_tokenize(text, language=punkt_lang)
        else:
            tokens = _simple_word_tokenize(text)
        stems = [stem_word(w, text_lang) for w in tokens]
        stemmed_text = " ".join(stems)
        return [sum(weight for _ in re.finditer(r'\b%s\b' % re.escape(lemma), stemmed_text))
                for lemma in lemmas]

    title_relevance = get_relevance(expression.title, 10)
    content_relevance = get_relevance(expression.readable, 1)
    return sum(title_relevance) + sum(content_relevance)


def rejected_by_language(expression: model.Expression) -> bool:
    """Whether the language gate rejects the page: a detected language
    outside the land's languages (`is_language_compatible`; an unknown
    language is no rejection). A page it rejects is not scored."""
    if expression.lang:
        return not is_language_compatible(expression.lang, expression.land.lang)
    return False


def rejected_by_gate(expression: model.Expression) -> bool:
    """Whether one of the two durable gates rejects the page.

    The language gate (`rejected_by_language`). The stored verdict:
    `validllm == 'non'`, whichever run of the LLM gate wrote it. Both are
    read from the row, so a page rejected once stays rejected through every
    recalculation until its language or its verdict changes.
    """
    return rejected_by_language(expression) or expression.validllm == 'non'


def gated_relevance(dictionary, expression: model.Expression) -> int:
    """Relevance of an expression under the durable gates.

    The rule of the four relevance computations (crawl, readable,
    consolidate, `land_relevance`): 0 when `rejected_by_gate`, the lexical
    score of `expression_relevance` otherwise. A scoring error is raised to
    the caller, which counts it as the error of its unit. Readable and
    consolidate apply it in two steps, around the LLM gate or the verdict
    read again: the lexical score unless `rejected_by_language`, then 0 when
    `rejected_by_gate`.
    """
    if rejected_by_gate(expression):
        return 0
    return expression_relevance(dictionary, expression)


def _export_path(kind: str, land: model.Land, export_type: str, ending: str) -> str:
    """The path of an export, less its extension: a file of the data folder,
    whatever the name of the land. A slash, a backslash or a control character
    of the name becomes `_`. The name is cut only when a file of the export,
    whose longest end is `ending`, would pass the 255 bytes a disk allows."""
    name = re.sub(r'[/\\\x00-\x1f\x7f-\x9f]', '_', str(land.name))
    date_tag = model.datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    room = 255 - len(f'export_{kind}__{export_type}_{date_tag}{ending}')
    name = name.encode()[:room].decode(errors='ignore')
    return path.join(settings.data_location, f'export_{kind}_{name}_{export_type}_{date_tag}')


def export_land(land: model.Land, export_type: str, minimum_relevance: int,
                fullhtml: bool = False, link_profile: Optional[str] = None,
                method: Optional[str] = None, resolve_twins: bool = False,
                ids: Optional[List[int]] = None):
    """Export land data to a file in the specified format.

    This function creates an export file containing land data filtered by
    minimum relevance threshold.

    Args:
        land: The Land object to export.
        export_type: The export format (e.g., 'pagecsv', 'pagegexf', 'corpus').
        minimum_relevance: Minimum relevance score filter for expressions.
        fullhtml: When True and export_type == 'nodelinkcsv', emit the
            raw-HTML link network files (*fullhtml.csv) instead of the MyWI
            ones. Ignored otherwise.
        method: For pseudolinks, restrict the export to one similarity method
            ('cosine', 'verbatim', 'nli', 'cosine_lsh'). None exports all.
        resolve_twins: nodelinkcsv only. Re-attach body links stored towards
            an out-of-network twin (URL variant) of a corpus page to that page.
        ids: the pages to export, for `Export.SELECTION_TYPES`; the
            threshold does not apply to them.

    Returns:
        int: the number of records written, as counted by the writer of the
        type. 0 when no record passed the filters; the file is written all
        the same.

    Notes:
        - Output filename includes land name, export type, and timestamp,
          then the extension of `Export.extension`.
        - Files are saved to settings.data_location directory.
        - Supports formats: pagecsv, fullpagecsv, nodecsv, pagegexf, nodegexf,
          mediacsv, corpus, pseudolinks, pseudolinkspage, pseudolinksdomain,
          nodelinkcsv, nodesjson (domain force-graph JSON), pagesjson (page
          force-graph JSON), htmldump.
        - Prints `Successfully exported <n> records to <path>`, the path
          written (`Export.written_path`: for nodelinkcsv and corpus, the
          base followed by the pattern of their files), or the line of an
          export without a record.
        - See Export class for format-specific details.
    """
    filename = _export_path('land', land, export_type, longest_ending(export_type, fullhtml))
    export = Export(export_type, land, minimum_relevance, fullhtml=fullhtml,
                    link_profile=link_profile or DEFAULT_LINK_PROFILE,
                    method=method, resolve_twins=resolve_twins, ids=ids)
    count = export.write(export_type, filename)
    if count > 0:
        print("Successfully exported %s records to %s"
              % (count, Export.written_path(export_type, filename)))
    else:
        print("No records to export, check crawling state or lower minimum relevance threshold")
    if ids is not None:
        _print_selection(ids, count)
    return count


def _print_selection(ids: List[int], exported: int) -> None:
    """Say how many of the numbers of a file were exported, and how many are
    not, or no longer, in the land."""
    print("Selection: %d asked, %d exported, %d not in the land"
          % (len(ids), exported, len(ids) - exported))


def read_ids_file(file_path: Optional[str]) -> Optional[List[int]]:
    """The numbers of a `--path` file, one per line, without repeats.

    None, with the reason printed, when there is no file, when it cannot be
    read, when a line is not a positive number or when it names nothing: the
    caller then exports nothing, never the whole land.
    """
    if not file_path:
        print('--path is required: a file of numbers, one per line')
        return None
    try:
        with open(file_path, 'r', encoding='utf-8') as file:
            lines = [line.strip() for line in file if line.strip()]
    except (OSError, UnicodeDecodeError) as exc:
        print('--path: cannot read the file (%s)' % exc.__class__.__name__)
        return None
    # Under 19 digits: a longer number is no row of SQLite, and may not be read.
    if not all(line.isascii() and line.isdigit() and len(line) < 19 and int(line) > 0
               for line in lines):
        print('--path: every line must be a positive number')
        return None
    if not lines:
        print('--path: the file names nothing')
        return None
    return list(dict.fromkeys(int(line) for line in lines))


def export_tags(land: model.Land, export_type: str, minimum_relevance: int,
                ids: Optional[List[int]] = None):
    """Export tag data to a CSV file.

    This function exports tag-related data from a land, such as tag co-occurrence
    matrix or tagged content.

    Args:
        land: The Land object to export tags from.
        export_type: The export format ('matrix', 'content' or 'citations').
        minimum_relevance: Minimum relevance score filter for expressions.
        ids: the excerpts to export, for 'citations' only; the threshold
            does not apply to them.

    Returns:
        int: the number of data rows written; 0 when no row passed the
        threshold (the file holds its header alone).

    Notes:
        - Output filename includes land name, export type, and timestamp.
        - Always exports to CSV format.
        - Files are saved to settings.data_location directory.
        - Prints the line of `land export`, `Successfully exported <n>
          records to <path>` or `No records to export`, then
          `Tagged content: <k> exported, <l> left out by --minrel=<m>`: the
          excerpts of the land that the threshold kept and left out. With
          `ids`, the `Selection` line takes the place of the latter.
        - See Export class for tag export details.
    """
    filename = _export_path('tags', land, export_type, '.csv') + '.csv'
    export = Export(export_type, land, minimum_relevance, ids=ids)
    count = export.export_tags(filename)
    if count > 0:
        print("Successfully exported %s records to %s" % (count, filename))
    else:
        print("No records to export, check tagging state or lower minimum relevance threshold")
    if ids is not None:
        _print_selection(ids, count)
        return count
    kept, left_out = export.tagged_content_counts()
    print("Tagged content: %d exported, %d left out by --minrel=%d"
          % (kept, left_out, minimum_relevance))
    return count


def update_heuristic(land: Optional[model.Land] = None, *,
                     use_html: bool = False, fetch_missing: bool = False,
                     limit: Optional[int] = None,
                     html_map: Optional[Dict[str, str]] = None,
                     author_map: Optional[Dict[str, str]] = None,
                     only_listed: bool = True, dry_run: bool = False,
                     minrel: Optional[int] = None, chunk: int = 500) -> int:
    """Re-group expressions of LISTED platforms from the heuristics table.

    Scope / behaviour:

    - ``only_listed`` (default ``True``): only expressions whose host is a
      **listed platform** (in the platform heuristics table) are ever
      reassigned; every other host keeps its bare netloc, untouched. This is the
      safe default — it never re-baselines the whole corpus. Set ``False`` for a
      full recompute (used by the standalone reconstruction script).
    - ``land``: restrict to one land (``None`` = all expressions).
    - ``limit``: cap the number of expressions processed.
    - ``use_html``: for listed hosts, resolve via the page HTML
      (``Expression.html`` or a pre-fetched ``html_map``) instead of the URL.
    - ``html_map``: ``{url: html}`` of volatile HTML fetched by the caller (see
      :func:`fetch_missing_opaque_html`).
    - ``author_map``: ``{url: author_url}`` named by a platform's oEmbed
      answer (see :func:`fetch_missing_channels`); with ``use_html``, a
      channel it names wins over the page.
    - ``fetch_missing``: accepted for call symmetry; the network fetch is done by
      the caller and passed via ``html_map`` and ``author_map``.
    - ``dry_run``: report what WOULD change (count + sample) and write nothing.

    Writes are batched in chunked transactions (WAL single-writer friendly)
    and touch ``domain`` alone: every row is loaded before the first write,
    so its other columns may have been changed by another writer meanwhile.
    Returns the number of expressions reassigned (or that would be, in dry-run).
    """
    written = [model.Expression.domain]
    html_map = html_map or {}
    author_map = author_map or {}
    query = model.Expression.select().order_by(model.Expression.id)
    if land is not None:
        query = query.where(model.Expression.land == land)
    if minrel is not None:
        query = query.where(model.Expression.relevance >= minrel)
    if limit:
        query = query.limit(limit)

    domains = {x['id']: x for x in model.Domain.select().dicts()}

    pending = []  # (expression, new_domain_name) for rows whose domain changed
    for expression in query:
        url = str(expression.url)
        listed = _is_opaque(url)
        if only_listed and not listed:
            continue  # heuristic touches only listed platforms — never global
        channel = (channel_from_author(url, author_map[url])
                   if use_html and listed and url in author_map else None)
        if channel:
            new_domain = channel
        elif use_html and listed:
            new_domain = resolve_domain(
                expression, html=(expression.html or html_map.get(url)))
        else:
            new_domain = domain_from_url(url)
        current = (domains.get(expression.domain_id) or {}).get('name')
        if '/' not in new_domain and found_in_page(url, current):
            continue  # nothing better than the author the page named
        if new_domain != current:
            pending.append((expression, new_domain))

    # --- change report (bilan): old -> new transitions + samples ------------
    def _old_name(expr) -> Optional[str]:
        return (domains.get(expr.domain_id) or {}).get('name')

    def _shown(name: Optional[str]) -> Optional[str]:
        return None if name is None else redact_domain(name)

    verb = "would change (dry-run — nothing written)" if dry_run else "updated"
    print(f"{len(pending)} domain(s) {verb}")
    if pending:
        counts: Dict[tuple, int] = {}
        for expr, new_domain in pending:
            key = (_old_name(expr), new_domain)
            counts[key] = counts.get(key, 0) + 1
        top = sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))[:25]
        print("  transitions (old -> new : count):")
        for (old, new), n in top:
            print(f"    {n:>5}  {_shown(old)!r} -> {_shown(new)!r}")
        print(f"  samples ({min(20, len(pending))}):")
        for expr, new_domain in pending[:20]:
            print(f"    {_shown(_old_name(expr))!r} -> {_shown(new_domain)!r}   "
                  f"{redact_url(expr.url)}")

    if dry_run:
        return len(pending)

    updated = 0
    dom_cache: Dict[str, model.Domain] = {}
    for start in range(0, len(pending), chunk):
        batch = pending[start:start + chunk]
        with model.DB.atomic():
            for expression, new_domain in batch:
                to_domain = dom_cache.get(new_domain)
                if to_domain is None:
                    to_domain, _ = model.Domain.get_or_create(name=new_domain)
                    dom_cache[new_domain] = to_domain
                expression.domain = to_domain
                expression.save(only=written)
                updated += 1
    return updated


def _missing_targets(land: Optional[model.Land], limit: Optional[int],
                     minrel: Optional[int], *, oembed: bool) -> List[str]:
    """Addresses of opaque-host pages whose author is still unknown.

    ``html IS NULL``, an HTML signal still needed (:func:`_needs_html`), a
    domain that is not yet an author found in the page (:func:`found_in_page`),
    and a platform with (``oembed=True``) or without an oEmbed endpoint. In id
    order, capped at ``limit``.
    """
    query = (model.Expression
             .select()
             .where(model.Expression.html.is_null(True))
             .order_by(model.Expression.id))  # deterministic selection (JOSS)
    if land is not None:
        query = query.where(model.Expression.land == land)
    if minrel is not None:
        query = query.where(model.Expression.relevance >= minrel)
    targets: List[str] = []
    domains = {d.id: d.name for d in model.Domain.select(model.Domain.id, model.Domain.name)}
    for expression in query:
        url = str(expression.url)
        # Only where the URL didn't resolve the entity, and the page did not
        # either: a run bounded by `limit` moves on to the pages left.
        if not _needs_html(url) or found_in_page(url, domains.get(expression.domain_id)):
            continue
        rule = _platform_rule(_host_key(url)) or {}
        if bool(rule.get('oembed')) != oembed:
            continue
        targets.append(url)
        if limit and len(targets) >= limit:
            break  # stop scanning early: no full-table walk on big lands
    return targets


def channel_from_author(url: str, author_url: Optional[str]) -> Optional[str]:
    """The channel an oEmbed ``author_url`` names for the page at ``url``.

    The author must be on the page's own platform and name an entity
    (``youtube.com/@name``, not the bare host). A relative author
    (``/@name``) is read from the oEmbed endpoint, not from the page, whose
    host may be ``m.youtube.com``. The address is percent-encoded first: the
    rules read ``%C3%89``, not ``É``, and an accented name would otherwise be
    cut at its first accent.
    """
    if not author_url or not author_url.strip():
        return None
    rule = _platform_rule(_host_key(url))
    base = (rule or {}).get('oembed') or url
    encoded = quote(urljoin(base, author_url.strip()), safe=':/@?=&%#')
    if rule is None or _platform_rule(_host_key(encoded)) is not rule:
        return None
    channel = domain_from_url(encoded)
    return channel if '/' in channel else None


async def _oembed_author(session: aiohttp.ClientSession, endpoint: str,
                         url: str) -> Tuple[Optional[str], str]:
    """``(author_url, outcome)`` of one oEmbed request.

    Outcome: ``read``, ``refused`` (429), ``none`` (another status, or no
    author in the answer: a removed or private video) or ``error``.
    """
    try:
        async with session.get(
                endpoint, params={'url': url, 'format': 'json'},
                headers={'User-Agent': getattr(settings, 'user_agent', '')},
                timeout=aiohttp.ClientTimeout(total=10)) as response:
            if response.status == 429:
                return None, 'refused'
            if response.status != 200:
                return None, 'none'
            data = await response.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        print(f"[heuristic] oEmbed failed for {redact_url(url)}: {redact_text(exc)}")
        return None, 'error'
    author = data.get('author_url') if isinstance(data, dict) else None
    if isinstance(author, str) and author.strip():
        return author.strip(), 'read'
    return None, 'none'


async def fetch_missing_channels(land: Optional[model.Land] = None,
                                 limit: Optional[int] = None,
                                 minrel: Optional[int] = None) -> Dict[str, str]:
    """Ask a platform's oEmbed endpoint who published each page left.

    Same selection as :func:`fetch_missing_opaque_html`, restricted to the
    platforms that declare an ``oembed`` endpoint (YouTube): its answer is a
    few bytes of JSON whose ``author_url`` is the channel. Returns
    ``{url: author_url}`` for the answers that name one and prints the count
    of each outcome. Network only, no DB writes.
    """
    targets = _missing_targets(land, limit, minrel, oembed=True)
    if not targets:
        return {}
    authors: Dict[str, str] = {}
    outcomes = {'read': 0, 'refused': 0, 'none': 0, 'error': 0}
    concurrency = max(1, int(settings.parallel_connections))
    semaphore = asyncio.Semaphore(concurrency)
    connector = aiohttp.TCPConnector(limit=concurrency)
    async with aiohttp.ClientSession(connector=connector) as session:
        async def _one(u: str):
            rule = _platform_rule(_host_key(u)) or {}
            async with semaphore:
                author, outcome = await _oembed_author(session, rule['oembed'], u)
            outcomes[outcome] += 1
            if author:
                authors[u] = author
        await asyncio.gather(*[_one(u) for u in targets])
    print(f"oEmbed: {outcomes['read']} channel(s) read, {outcomes['refused']} "
          f"refused (429), {outcomes['none']} without author, "
          f"{outcomes['error']} error(s)")
    return authors


async def fetch_missing_opaque_html(land: Optional[model.Land] = None,
                                    limit: Optional[int] = None,
                                    minrel: Optional[int] = None) -> Dict[str, str]:
    """Fetch HTML for opaque-host expressions that have no stored html.

    Selects expressions with ``html IS NULL`` on an opaque platform whose
    domain is not yet an author found in its page (:func:`found_in_page`),
    optionally land-scoped and capped at ``limit`` fetches, and retrieves each
    through the
    full fetch cascade (aiohttp → curl_cffi → archive.org; Playwright only when
    opted in) over a single shared aiohttp session, bounded by
    ``settings.parallel_connections``. Returns ``{url: html}`` for successful
    fetches only. Network only — no DB writes — so it is safe to run before the
    write transaction of :func:`update_heuristic`. A per-URL failure is logged
    and skipped (never raises for a single URL). A platform that declares an
    ``oembed`` endpoint is left to :func:`fetch_missing_channels`: reading
    its pages drew refusals (YouTube, 429, 2026-12-21).
    """
    targets = _missing_targets(land, limit, minrel, oembed=False)
    if not targets:
        return {}

    html_map: Dict[str, str] = {}
    concurrency = max(1, int(settings.parallel_connections))
    semaphore = asyncio.Semaphore(concurrency)
    connector = local_network.connector(limit=concurrency)
    async with aiohttp.ClientSession(connector=connector) as session:
        async def _one(u: str):
            async with semaphore:
                try:
                    result = await fetch_html(u, session=session)
                except Exception as exc:  # network resilience: log & continue
                    print(f"[heuristic] volatile fetch failed for {redact_url(u)}: "
                          f"{redact_text(exc)}")
                    return
                if result.html:
                    html_map[u] = result.html
        await asyncio.gather(*[_one(u) for u in targets])
    return html_map


def prune_orphan_expressions(land: model.Land, *, dry_run: bool = False,
                             maxrel: int = 0, chunk: int = 500):
    """Delete (or, in dry-run, count) uncrawled orphan expressions of a land.

    An orphan is an expression that is uncrawled (``fetched_at IS NULL``), not a
    seed (``depth > 0``, which also excludes ``depth IS NULL``), and has no
    incoming ``ExpressionLink``. Such an expression is an unreachable leaf in the
    crawl frontier: nothing points to it anymore, so keeping it in the queue is
    pointless. Because an uncrawled expression never has outgoing links (links are
    only created at crawl/readable time), deleting it creates no new orphan — a
    single pass is exact, no transitive closure is needed.

    In dry-run the orphan set is *projected* as it would be AFTER a pending
    ``--maxrel`` deletion (sources falling under ``maxrel`` are treated as already
    gone), so the preview equals the real run. The real run is meant to be called
    AFTER the ``--maxrel`` DELETE, when the cascade has already removed the deleted
    parents' links, so the plain "no incoming link" query is exact.

    Args:
        land: The land whose orphan expressions are considered.
        dry_run: When True, nothing is deleted; the projected set is only counted.
        maxrel: The ``--maxrel`` threshold used to project survivors in dry-run.
        chunk: Batch size for the chunked DELETE (SQLITE_MAX_VARIABLE_NUMBER).

    Returns:
        Tuple[int, list]: count of orphans (deleted, or projected in dry-run) and
        a sample of up to 20 ``(url, depth)`` tuples (empty list on the real run).
    """
    if dry_run:
        if maxrel > 0:
            doomed = ((model.Expression.relevance < maxrel)
                      & model.Expression.fetched_at.is_null(False))
            survivors = (model.Expression
                         .select(model.Expression.id)
                         .where((model.Expression.land == land) & ~doomed))
        else:
            survivors = (model.Expression
                         .select(model.Expression.id)
                         .where(model.Expression.land == land))
        inbound_ok = (model.ExpressionLink
                      .select(model.ExpressionLink.target_id)
                      .where(model.ExpressionLink.source_id.in_(survivors)))
        rows = list(model.Expression
                    .select()
                    .where((model.Expression.land == land)
                           & model.Expression.fetched_at.is_null(True)
                           & (model.Expression.depth > 0)
                           & model.Expression.id.not_in(inbound_ok)
                           & ~model.protected()))
        return len(rows), [(str(r.url), r.depth) for r in rows[:20]]

    inbound = model.ExpressionLink.select(model.ExpressionLink.target_id)
    ids = [e.id for e in (model.Expression
                          .select(model.Expression.id)
                          .where((model.Expression.land == land)
                                 & model.Expression.fetched_at.is_null(True)
                                 & (model.Expression.depth > 0)
                                 & model.Expression.id.not_in(inbound)
                                 & ~model.protected()))]
    deleted = 0
    with model.DB.atomic():
        for start in range(0, len(ids), chunk):
            batch = ids[start:start + chunk]
            deleted += (model.Expression
                        .delete()
                        .where(model.Expression.id.in_(batch))
                        .execute())
    return deleted, []


def store_media_analysis(media: model.Media, result: dict) -> bool:
    """Write the result of `MediaAnalyzer.analyze_image` on its media.

    A failure goes to `analysis_error`, a success clears the former one. When
    no byte came (`file_size` absent or None), the measures already taken
    stay: a network cut is not a measure.

    Args:
        media: The Media row, saved here.
        result: The fields measured, and 'error' (None when it went well).

    Returns:
        bool: True when the analysis failed.
    """
    error = result.get('error')
    if error is None or result.get('file_size') is not None:
        for field, value in result.items():
            if field != 'error' and hasattr(media, field):
                setattr(media, field, value)
    media.analyzed_at = model.datetime.datetime.now()
    media.analysis_error = error
    media.save()
    return error is not None


def image_medias(land: model.Land):
    """The images of a land, as a query joined on their expression.

    Sounds and videos are left out: nothing in them is measured, each would
    count as a failure.
    """
    return (model.Media.select()
            .join(model.Expression)
            .where((model.Expression.land == land)
                   & model.Media.type.not_in(('video', 'audio'))))


def image_selection(land: model.Land, depth: Optional[int] = None,
                    minrel: Optional[int] = None, missing: bool = False,
                    numbers: Optional[List[int]] = None, limit: int = 0) -> List[int]:
    """The numbers of the images an analysis takes; every filter narrows the others.

    Never analyzed first, then the failed, the one tried longest ago first:
    batches of a given size go through the whole land, and a dead address
    does not come back before the others had their turn.

    Args:
        land: The land of the images.
        depth: The pages at this depth at most.
        minrel: The pages of this relevance at least.
        missing: Only the images never analyzed or whose analysis failed.
        numbers: Only the images of this list.
        limit: At most so many; 0 takes them all.
    """
    images = image_medias(land).select(model.Media.id)
    if depth is not None:
        images = images.where(model.Expression.depth <= depth)
    if minrel is not None:
        images = images.where(model.Expression.relevance >= minrel)
    if missing:
        images = images.where(model.Media.analyzed_at.is_null(True)
                              | model.Media.analysis_error.is_null(False))
    images = images.order_by(model.Media.analyzed_at.is_null(False).asc(),
                             model.Media.analysis_error.is_null(True).asc(),
                             model.Media.analyzed_at.asc(),
                             model.Media.id.asc())
    ids = [row[0] for row in images.tuples()]
    if numbers is not None:
        wanted = set(numbers)
        ids = [i for i in ids if i in wanted]
        if len(ids) < len(wanted):
            print('[medianalyse] %d of the %d numbers are no image of this selection'
                  % (len(wanted) - len(ids), len(wanted)))
    return ids[:limit] if limit > 0 else ids


async def medianalyse_land(land: model.Land,
                           depth: Optional[int] = None,
                           minrel: Optional[int] = None,
                           missing: bool = False,
                           numbers: Optional[List[int]] = None,
                           limit: int = 0) -> dict:
    """Analyze the images of a land: dimensions, weight, colors, fingerprints.

    The images are those of `image_selection`, chosen once at the start and
    then read one by one: no reading stays open during the downloads, and an
    image removed meanwhile is passed.

    Args:
        land: The Land object whose images should be analyzed.
        depth: When set, only the images of expressions with
            Expression.depth <= depth (sprint-multilang, B1).
        minrel: When set, only the images of expressions with
            Expression.relevance >= minrel (sprint-multilang, B1).
        missing: Only the images never analyzed or whose analysis failed.
        numbers: Only the images of this list.
        limit: At most so many images; 0 takes them all.

    Returns:
        dict: The counts 'processed' and, among them, 'failed'.

    Notes:
        - Extracts dimensions, colors, format, EXIF data, and both
          fingerprints (image_hash SHA-256, perceptual_hash dHash).
        - Respects media filtering settings (min dimensions, max file size).
    """
    from .media_analyzer import MediaAnalyzer

    processed_count = 0
    failed_count = 0
    ids = image_selection(land, depth, minrel, missing, numbers, limit)
    print(f'Image progress: 0/{len(ids)} images')
    # At most a thousand lines, however long the analysis.
    step = math.ceil(len(ids) / 1000)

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

        for rank, media_id in enumerate(ids, 1):
            media = model.Media.get_or_none(model.Media.id == media_id)
            if media is not None:
                print(f'Analyse de {redact_url(media.url)}')
                result = await analyzer.analyze_image(media.url)
                failed_count += store_media_analysis(media, result)
                processed_count += 1
            if rank % step == 0 or rank == len(ids):
                print(f'Image progress: {rank}/{len(ids)} images')

    return {'processed': processed_count, 'failed': failed_count}
