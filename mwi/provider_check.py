"""`settings check`: one real request to one provider, asked for by name.

`search check` and `settings show` say what is configured; this verb says
whether the provider answers (C4r). It replaces `scripts/test-apis.py` for
MyWebAPI: one provider per run, one request, no retry, no base opened. The
request goes through the address, key and model of the treatments, and may be
billed like one of theirs.

The last line printed is `Report: {json}`. It holds a closed status, never a
key, an address, the text of an exception or the body of an answer.
"""
import asyncio
import json
import logging
import time
from typing import Any, Callable, Optional

import aiohttp
import requests

import settings

from . import controller, core, llm_openrouter
from .search.models import ProviderStatus
from .search.providers.base import BaseProvider

# Bound of the connection and of each read, in seconds.
TIMEOUT_S = 10

# What is asked: a search and a page any provider knows, a prompt of one word.
QUERY = 'wikipedia'
PAGE = 'https://www.wikipedia.org/'
PROMPT = 'Answer with the single word: yes'
# Output bound of the model. Some models refuse a bound below 16.
MAX_TOKENS = 16

# (status, HTTP status or None)
Outcome = tuple[str, Optional[int]]


def status_of_http(http_status: int) -> str:
    """The closed status for an HTTP status other than 200."""
    if http_status in (401, 403):
        return 'key_refused'
    if http_status in (402, 429):
        return 'limit_reached'
    return 'unexpected_answer'


def _by_requests(call: Callable[[], Any]) -> Outcome:
    """Run `call`, which raises as `requests` does, and name what happened."""
    try:
        call()
    except requests.HTTPError as exc:
        if exc.response is None:
            return 'unexpected_answer', None
        return status_of_http(exc.response.status_code), exc.response.status_code
    except requests.Timeout:
        return 'timeout', None
    except requests.JSONDecodeError:
        return 'unexpected_answer', 200
    except requests.RequestException:
        return 'unreachable', None
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        # 200, but not the answer of this service.
        return 'unexpected_answer', 200
    return 'ok', 200


def _check_openrouter() -> Outcome:
    if not (getattr(settings, 'openrouter_enabled', False)
            and getattr(settings, 'openrouter_api_key', '')
            and getattr(settings, 'openrouter_model', '')):
        return 'not_configured', None
    return _by_requests(lambda: llm_openrouter.ask_openrouter_chat(
        PROMPT, timeout=TIMEOUT_S, max_tokens=MAX_TOKENS))


def _check_seorank() -> Outcome:
    api_key = getattr(settings, 'seorank_api_key', '')
    if not api_key:
        return 'not_configured', None

    def call() -> None:
        response = requests.get(core.seorank_request_url(PAGE, api_key), timeout=TIMEOUT_S)
        response.raise_for_status()
        answer = response.json()
        if response.status_code != 200 or not isinstance(answer, dict) or 'error' in answer:
            raise ValueError('not a rank')

    return _by_requests(call)


async def _search_once(provider: BaseProvider) -> Outcome:
    """One search through the adapter of the treatments, its retry refused."""
    seen: list[int] = []
    failures: list[BaseException] = []
    started = 0

    async def on_start(*_: Any) -> None:
        nonlocal started
        started += 1
        if started > 1:
            # SearXNG tries a second time after a 429: a check asks once.
            raise aiohttp.ClientError('one request per check')

    async def on_end(_session: Any, _context: Any, params: Any) -> None:
        seen.append(params.response.status)

    async def on_exception(_session: Any, _context: Any, params: Any) -> None:
        failures.append(params.exception)

    trace = aiohttp.TraceConfig()
    trace.on_request_start.append(on_start)
    trace.on_request_end.append(on_end)
    trace.on_request_exception.append(on_exception)
    provider.timeout = TIMEOUT_S
    began = time.monotonic()
    async with aiohttp.ClientSession(trace_configs=[trace]) as session:
        try:
            found = await provider.search(session, QUERY, num=1, language='en')
        except (ValueError, KeyError, TypeError, AttributeError):
            return 'unexpected_answer', seen[0] if seen else None
    http_status = seen[0] if seen else None
    if provider.last_status == ProviderStatus.OK and http_status == 200:
        # No page at all for this word: the engines behind the provider are
        # out, or the answer is not a search.
        return ('ok' if found else 'unexpected_answer'), 200
    if http_status is not None and http_status != 200:
        return status_of_http(http_status), http_status
    if (any(isinstance(failure, asyncio.TimeoutError) for failure in failures)
            or time.monotonic() - began >= TIMEOUT_S):
        return 'timeout', None
    if http_status is None:
        return 'unreachable', None
    if provider.last_status == ProviderStatus.QUOTA_EXCEEDED:
        return 'limit_reached', http_status
    return 'unexpected_answer', http_status


def _check_search(make: Callable[[], BaseProvider]) -> Outcome:
    provider = make()
    if not provider.is_configured():
        return 'not_configured', None
    # The warnings of the adapters quote the text of the exceptions.
    log = logging.getLogger('mwi.search')
    was_disabled, log.disabled = log.disabled, True
    try:
        return asyncio.run(_search_once(provider))
    finally:
        log.disabled = was_disabled


def providers() -> tuple[str, ...]:
    """The names `--providers` accepts here, in the order of the documentation."""
    searches = [name for name, _ in controller.SearchController._all_providers()]
    return ('openrouter', 'seorank', *searches)


def check(args: core.Namespace) -> int:
    """Ask one provider one question and print what came of it.

    `--providers` names exactly one provider. Returns 1 once the report is
    printed, whatever it says: a refused key is a result of the check, not a
    failure of the command. Returns 0 without any request when the name is
    missing, unknown, or not alone.
    """
    asked = [name.strip() for name in (args.providers or '').split(',') if name.strip()]
    if len(asked) != 1 or asked[0] not in providers():
        print(f"--providers takes exactly one of: {', '.join(providers())}")
        return 0
    name = asked[0]
    tokens_before = sum(llm_openrouter.usage_totals.values())
    began = time.monotonic()
    if name == 'openrouter':
        status, http_status = _check_openrouter()
    elif name == 'seorank':
        status, http_status = _check_seorank()
    else:
        status, http_status = _check_search(
            dict(controller.SearchController._all_providers())[name])
    print('Report: ' + json.dumps({
        'provider': name,
        'status': status,
        'http_status': http_status,
        'seconds': round(time.monotonic() - began, 2),
        'tokens': (sum(llm_openrouter.usage_totals.values()) - tokens_before
                   if name == 'openrouter' else None),
    }))
    return 1
