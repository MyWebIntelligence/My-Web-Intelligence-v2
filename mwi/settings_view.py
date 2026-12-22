"""`settings show`: the effective settings, as the engine read them.

MyWebAPI runs this verb with the environment a job would receive and
compares what it asked for with what the engine read (`GET /capabilities`).
The list of names is fixed: nothing outside it is read. A non-secret setting
prints its value, an address without its credentials and with `***` for the
value of a parameter such as `key` or `token`; a secret prints only whether it
is set, never its value nor any part of it. The verb opens no database and
makes no network call.
"""
import json
import os
from typing import Any, Optional, Union
from urllib.parse import urlsplit, urlunsplit

import settings

from . import core
from .redaction import redact_url

# Environment variable -> attribute of `settings` that reads it, or
# (attribute, key) for a key of a dict attribute. Names and attributes as
# `settings-example.py` reads them.
NAMES: dict[str, Union[str, tuple[str, str]]] = {
    'MWI_TRASH_RETENTION_DAYS': 'trash_retention_days',
    # Read in `settings.py` only: no environment variable sets it.
    'crawl_fallback_archive_org': 'crawl_fallback_archive_org',
    'MWI_MERCURY_TIMEOUT': 'mercury_timeout',
    'MWI_URL_UNWRAP_LINKEDIN': ('url_normalization', 'unwrap_linkedin_redirect'),
    'MWI_URL_FORCE_HTTPS': ('url_normalization', 'force_https'),
    'MWI_URL_STRIP_WWW': ('url_normalization', 'strip_www'),
    'MWI_URL_STRIP_MOBILE': ('url_normalization', 'strip_mobile_subdomain'),
    'MWI_URL_TRAILING_SLASH': ('url_normalization', 'trailing_slash'),
    'MWI_URL_PATH_CASEFOLD': ('url_normalization', 'path_casefold'),
    'SEARXNG_BASE_URL': 'SEARXNG_BASE_URL',
    'SEARCH_DEFAULT_STRATEGY': 'SEARCH_DEFAULT_STRATEGY',
    'SEARCH_PROVIDER_TIMEOUT': 'SEARCH_PROVIDER_TIMEOUT',
    'MWI_OPENROUTER_ENABLED': 'openrouter_enabled',
    'MWI_OPENROUTER_MODEL': 'openrouter_model',
    'MWI_OPENROUTER_ISSUE_MODE': 'openrouter_issue_mode',
    'MWI_OPENROUTER_TIMEOUT': 'openrouter_timeout',
    'MWI_OPENROUTER_MIN_CHARS': 'openrouter_readable_min_chars',
    'MWI_OPENROUTER_MAX_CHARS': 'openrouter_readable_max_chars',
    'MWI_OPENROUTER_MAX_WORDS': 'openrouter_readable_max_words',
    'MWI_OPENROUTER_MAX_CALLS': 'openrouter_max_calls_per_run',
    'MWI_OPENROUTER_BASE_URL': 'openrouter_base_url',
    'MWI_SEORANK_API_BASE_URL': 'seorank_api_base_url',
    'MWI_EMBED_PROVIDER': 'embed_provider',
    'MWI_EMBED_MODEL': 'embed_model_name',
    'MWI_EMBED_API_URL': 'embed_api_url',
    'MWI_OLLAMA_BASE_URL': 'embed_ollama_base_url',
    'MWI_NLI_MODEL_NAME': 'nli_model_name',
    'MWI_NLI_FALLBACK_MODEL_NAME': 'nli_fallback_model_name',
    'MWI_NLI_BACKEND': 'nli_backend_preference',
    'MWI_NLI_TORCH_THREADS': 'nli_torch_num_threads',
    'MWI_SIMILARITY_BACKEND': 'similarity_backend',
    'MWI_SIMILARITY_TOP_K': 'similarity_top_k',
    # Secrets: only their presence is printed.
    'MWI_OPENROUTER_API_KEY': 'openrouter_api_key',
    'MWI_SEORANK_API_KEY': 'seorank_api_key',
    'MWI_SERPAPI_API_KEY': 'serpapi_api_key',
    'BRAVE_API_KEY': 'BRAVE_API_KEY',
    'SERPER_API_KEY': 'SERPER_API_KEY',
    'SERPAPI_API_KEY': 'SERPAPI_API_KEY',
    'TAVILY_API_KEY': 'TAVILY_API_KEY',
    'MWI_OPENAI_API_KEY': 'embed_openai_api_key',
    'MWI_MISTRAL_API_KEY': 'embed_mistral_api_key',
    'MWI_GEMINI_API_KEY': 'embed_gemini_api_key',
    'MWI_HF_API_KEY': 'embed_hf_api_key',
}

SECRET_NAMES = (
    'MWI_OPENROUTER_API_KEY', 'MWI_SEORANK_API_KEY', 'MWI_SERPAPI_API_KEY',
    'BRAVE_API_KEY', 'SERPER_API_KEY', 'SERPAPI_API_KEY', 'TAVILY_API_KEY',
    'MWI_OPENAI_API_KEY', 'MWI_MISTRAL_API_KEY', 'MWI_GEMINI_API_KEY',
    'MWI_HF_API_KEY',
)

# Names the engine reads in `os.environ` before `settings`: the search
# providers (`mwi/search/providers/*.py`) and `land urlist`
# (`controller.py`). `land urlist` reads MWI_SERPAPI_API_KEY from the
# environment as its last fallback; only its presence is printed, so the
# order changes nothing for it.
ENV_FIRST = frozenset({
    'SEARXNG_BASE_URL', 'BRAVE_API_KEY', 'SERPER_API_KEY', 'SERPAPI_API_KEY',
    'TAVILY_API_KEY', 'MWI_SERPAPI_API_KEY',
})

_MISSING = object()


def _read(name: str) -> Any:
    """Value of the setting `name` as the engine reads it, or `_MISSING`.

    For a name of `ENV_FIRST`, a non-empty value of the environment wins, as
    in the engine; otherwise the loaded `settings`.
    """
    if name in ENV_FIRST and os.environ.get(name):
        return os.environ[name]
    target = NAMES[name]
    attribute, key = target if isinstance(target, tuple) else (target, None)
    value = getattr(settings, attribute, _MISSING)
    if key is None or value is _MISSING:
        return value
    return value.get(key, _MISSING) if isinstance(value, dict) else _MISSING


def _without_credentials(value: str) -> Optional[str]:
    """`value` with the `user:password@` of an address removed, and the value
    of its sensitive parameters masked."""
    try:
        parts = urlsplit(value)
    except ValueError:
        # Not an address that can be parsed: withheld when it might carry
        # credentials, rather than printed whole.
        return None if '@' in value else value
    if parts.scheme and '@' in parts.netloc:
        netloc = parts.netloc.rsplit('@', 1)[1]
        value = urlunsplit(parts._replace(netloc=netloc))
    # An "@" left over means credentials urlsplit could not place in the host
    # (no scheme, or a password holding "/", "?" or "#"): withhold the value.
    return None if '@' in value else redact_url(value)


def _render(value: Any) -> Optional[str]:
    """A non-secret value as a string: `true`/`false`, `str()` of a number."""
    if value is None:
        return None
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, str):
        return _without_credentials(value)
    return _without_credentials(str(value))


def show(args: core.Namespace) -> int:
    """Print one JSON line: non-secret values, presence of secrets, absent names.

    `values` maps each non-secret name to its value as a string, or null;
    `secrets` maps each secret name to whether it is a non-empty string;
    `absent` lists, in the order of `NAMES`, the names whose attribute the
    loaded `settings` does not define, unless the environment sets a name of
    `ENV_FIRST`, which the engine reads there first. Always returns 1.
    """
    values: dict[str, Optional[str]] = {}
    secrets: dict[str, bool] = {}
    absent: list[str] = []
    for name in NAMES:
        value = _read(name)
        if value is _MISSING:
            absent.append(name)
            value = None
        if name in SECRET_NAMES:
            secrets[name] = isinstance(value, str) and value != ''
        else:
            values[name] = _render(value)
    print(json.dumps({'values': values, 'secrets': secrets, 'absent': absent}))
    return 1
