import asyncio
import json
import re
import threading
from typing import Dict, List, Optional

import requests

from . import model
import settings
from .redaction import redact_text, redact_url


_call_count = 0

# Address of OpenRouter when `settings.openrouter_base_url` is absent or empty.
DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"

# Why the last call of the gate gave no verdict: 'unreadable' (an answer that
# is neither yes nor no), 'error' (the call failed) or 'skipped' (the gate is
# off or the run cap is reached); None after a verdict. `land llm validate`
# reads it to split its summary (C4f, Q6); like `_call_count`, set on the
# event loop only.
last_no_verdict: Optional[str] = None

# What became of the pages handed to the gate, per process: `land crawl` reads
# the difference over its run. Set on the event loop only, like `_call_count`.
outcomes = {"yes": 0, "no": 0, "unreadable": 0, "errors": 0, "budget_skipped": 0}

# Words of a page sent to the model when `settings.openrouter_readable_max_words`
# is absent.
DEFAULT_MAX_WORDS = 1000

# Tokens billed per process, read from each OpenRouter response: the measured
# basis for costing a mass run. Locked because link_coding calls from threads.
usage_totals = {"prompt_tokens": 0, "completion_tokens": 0}
_usage_lock = threading.Lock()


# Human-readable language names for the prompt (project working language).
# Covers at least the 15 Snowball stemming languages; falls back to the code.
_LANG_NAMES = {
    'ar': 'Arabic', 'da': 'Danish', 'de': 'German', 'en': 'English',
    'es': 'Spanish', 'fi': 'Finnish', 'fr': 'French', 'hu': 'Hungarian',
    'it': 'Italian', 'nl': 'Dutch', 'no': 'Norwegian', 'pt': 'Portuguese',
    'ro': 'Romanian', 'ru': 'Russian', 'sv': 'Swedish',
}


def _get_land_terms(land: model.Land) -> List[str]:
    """Retrieve all dictionary terms associated with a land.

    Args:
        land: Land object to retrieve terms for.

    Returns:
        List of term strings from the land's dictionary.
    """
    rows = (
        model.Word.select(model.Word.term)
        .join(model.LandDictionary)
        .where(model.LandDictionary.land == land)
        .order_by(model.Word.id)
    )
    return [r.term for r in rows]


def build_relevance_prompt(land: model.Land, expression: model.Expression,
                           readable_text: str, issue_mode: bool = False) -> str:
    """Build the LLM prompt for relevance evaluation.

    Args:
        land: Land object containing project context.
        expression: Expression object to evaluate.
        readable_text: Extracted readable content from the expression.
        issue_mode: When True, use the stricter "controversy analysis" prompt
            that keeps only editorial/position-taking pages on the project's
            issue and drops index/navigation and generic presentation pages.

    Returns:
        Formatted prompt string requesting a yes/no judgment.

    Note:
        The prompt wrapper is always English (lingua franca of LLMs) but it
        states the project's working language and asks the model to reason in
        that language, within the project's cultural and linguistic context.
        This supersedes the French/English template split of sprint-multilang
        (D7). The response parser still accepts both oui/non and yes/no
        (see _normalize_yesno).
    """
    terms = ", ".join(_get_land_terms(land))
    title = str(getattr(expression, "title", "") or "")
    desc = str(getattr(expression, "description", "") or "")
    url = str(getattr(expression, "url", "") or "")
    land_desc = str(getattr(land, "description", "") or "")
    primary_lang = str(getattr(land, "lang", "") or "fr").split(',')[
                       0].split('-')[0].strip().lower()
    lang_name = _LANG_NAMES.get(primary_lang, primary_lang)

    # Shared block: English wrapper, but the model is told the project's working
    # language and asked to reason within its cultural/linguistic sphere.
    project_block = (
        f"The project's working language is {lang_name} ({primary_lang}). "
        f"Think and reason in {lang_name}, within the cultural and linguistic "
        "context of the project.\n"
        "Project:\n"
        f"- Name: {land.name}\n"
        f"- Description: {land_desc}\n"
        f"- Keywords: {terms}\n"
        "Page under review:\n"
        f"- URL = {url}\n"
        f"- Title: {title}\n"
        f"- Description: {desc}\n"
        f"- Readable (excerpt): {readable_text}\n"
    )

    if issue_mode:
        prompt = (
            "We are building a corpus of web pages for a CONTROVERSY ANALYSIS, and "
            "we need to decide whether the page is an EDITORIAL STATEMENT that takes "
            "a position, informs, or argues about the project's issue.\n"
            + project_block +
            "Answer \"yes\" ONLY if the page expresses a stance, an argument, an "
            "opinion, an analysis, or substantive information that ENGAGES with the "
            "project's issue.\n"
            "Answer \"no\" if the page is a table of contents, an index, a "
            "navigation or link-list page; an institutional or company-presentation "
            "page that does not debate the issue; a contact, legal-notice, or login "
            "page; or has no substantive content on the issue.\n"
            "You MUST answer with \"yes\" or \"no\" only, without any commentary."
        )
    else:
        prompt = (
            "We are building a corpus of web pages for content analysis, and we "
            "need to decide whether the crawled page is relevant to the project or "
            "not.\n"
            + project_block +
            "You MUST answer with \"yes\" or \"no\" only, without any commentary."
        )
    return prompt


def _normalize_yesno(text: str) -> str:
    """Normalize LLM response to standard yes/no format.

    Args:
        text: Raw response text from LLM.

    Returns:
        Normalized response: "oui", "non", or "?" for unclear responses.

    Note:
        Handles both French (oui/non) and English (yes/no) responses.
    """
    t = (text or "").strip().lower()
    # startswith (not equality): models often answer "Yes." / "No, ..." —
    # critical since English prompts became the default for non-fr lands
    # (sprint-multilang, D7).
    if t.startswith("non") or t.startswith("no"):
        return "non"
    if t.startswith("oui") or t.startswith("yes"):
        return "oui"
    return "?"


def ask_openrouter_chat(prompt: str, model: Optional[str] = None,
                        timeout: Optional[int] = None,
                        max_tokens: Optional[int] = None) -> str:
    """Send a single-turn prompt to OpenRouter and return the raw content.

    Generalisation, rétro-compatible, de :func:`ask_openrouter_yesno` (sprint
    recode-links, 2026-07-07) : ``ask_openrouter_yesno`` figeait le modèle à
    ``settings.openrouter_model`` ; le codage à **quatre juges** exige un modèle
    par appel. Cette fonction accepte un ``model`` par appel (slug OpenRouter) et
    un ``timeout`` optionnel.

    Args:
        prompt: Formatted prompt string for the LLM.
        model: OpenRouter model slug. Defaults to ``settings.openrouter_model``.
        timeout: Per-call timeout (s). Defaults to ``settings.openrouter_timeout``.

    Returns:
        Raw response content from the LLM (``choices[0].message.content``).

    Raises:
        requests.HTTPError: If the API request fails (non-2xx).

    Note:
        temperature=0 (déterministe). Le comptage d'appels / le plafond de
        budget ne sont PAS gérés ici (transport pur) : l'appelant (gate de
        pertinence, moteur de recodage) applique sa propre politique.
    """
    headers = {
        "Authorization": f"Bearer {settings.openrouter_api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": model or settings.openrouter_model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
    }
    # Plafond de sortie : borne le coût des modèles à raisonnement, qui sinon
    # génèrent des milliers de tokens de "thinking" facturés (jusqu'à 11k observés
    # sur le run recode-links). None = pas de plafond (comportement historique).
    if max_tokens:
        body["max_tokens"] = int(max_tokens)
    base_url = getattr(settings, "openrouter_base_url", "") or DEFAULT_BASE_URL
    resp = requests.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers=headers,
        data=json.dumps(body),
        timeout=timeout or settings.openrouter_timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    usage = data.get("usage") or {}
    with _usage_lock:
        for key in usage_totals:
            usage_totals[key] += int(usage.get(key) or 0)
    return data["choices"][0]["message"]["content"]


def ask_openrouter_yesno(prompt: str) -> str:
    """Send a yes/no question to OpenRouter API (thin wrapper on chat).

    Args:
        prompt: Formatted prompt string for the LLM.

    Returns:
        Raw response content from the LLM.

    Raises:
        requests.HTTPError: If the API request fails.

    Note:
        Uses temperature=0 for deterministic responses. Model = settings default.
    """
    return ask_openrouter_chat(prompt)


def is_relevant_via_openrouter(land: model.Land, expression: model.Expression,
                               issue_mode: Optional[bool] = None) -> Optional[bool]:
    """Evaluate expression relevance using OpenRouter LLM.

    Args:
        land: Land object providing research context.
        expression: Expression object to evaluate for relevance.
        issue_mode: When True, force the stricter "controversy analysis"
            prompt; when False, force the standard prompt; when None (default),
            fall back to settings.openrouter_issue_mode. This lets the .env
            switch reach every caller (crawl, readable, consolidate, validate)
            with no extra plumbing, while a CLI flag can override per run.

    Returns:
        True if relevant, False if not relevant, None if inconclusive or
        disabled/error.

    Note:
        Respects settings for enabled status, API credentials, and call
        budget. Increments global call counter. Prints verdict to stdout.
    """
    prompt = _gate_prompt(land, expression, issue_mode)
    if prompt is None:
        return None
    try:
        content = ask_openrouter_yesno(prompt)
    except Exception as e:
        print(f"OpenRouter gate error for {redact_url(expression.url)}: {redact_text(e)}")
        _no_verdict('error')
        outcomes['errors'] += 1
        return None
    return _gate_verdict(content, expression)


def run_counts() -> Dict[str, int]:
    """The calls, their outcomes and their tokens since the process started."""
    return {"calls": _call_count, **outcomes, **usage_totals}


def _no_verdict(reason: Optional[str]) -> None:
    """Record why the last call of the gate gave no verdict."""
    global last_no_verdict
    last_no_verdict = reason


def first_words(text: str, count: int) -> str:
    """The beginning of `text` up to its `count`-th word, layout kept.

    A word is a run of characters without a blank. 0 (or any non-positive
    value) means "no limit".
    """
    if count > 0:
        for rank, word in enumerate(re.finditer(r'\S+', text), start=1):
            if rank == count:
                return text[:word.end()]
    return text


def budget_reached() -> bool:
    """Whether the run cap (`openrouter_max_calls_per_run`) is spent.

    0 (or any non-positive value) means "no limit", matching the codebase
    convention for budget knobs (e.g. --limit, fullhtml_max_size_kb).
    """
    max_calls = settings.openrouter_max_calls_per_run
    return max_calls > 0 and _call_count >= max_calls


def _gate_prompt(land: model.Land, expression: model.Expression,
                 issue_mode: Optional[bool]) -> Optional[str]:
    """Preconditions, budget and prompt building. Returns None to skip.

    Everything here stays ON the event loop: it reads mutable `settings` and
    touches Peewee (`_get_land_terms`), neither of which is safe to hand to a
    worker thread. The budget is spent BEFORE the network call, exactly as the
    original did, so a failing call still counts against the cap.
    """
    global _call_count

    _no_verdict('skipped')
    # Preconditions
    if not getattr(settings, "openrouter_enabled", False):
        return None
    if not settings.openrouter_api_key or not settings.openrouter_model:
        print("OpenRouter disabled: missing API key or model")
        return None
    # Per-run safety cap on LLM calls; a positive value bounds the run.
    if budget_reached():
        print("OpenRouter budget reached for this run; skipping gate")
        outcomes['budget_skipped'] += 1
        return None
    if _call_count == 0 and settings.openrouter_max_calls_per_run <= 0:
        print("Warning: OpenRouter gate with no limit on the calls of this run "
              f"(openrouter_max_calls_per_run={settings.openrouter_max_calls_per_run})")

    if issue_mode is None:
        issue_mode = getattr(settings, "openrouter_issue_mode", False)

    # Two bounds on the text sent: its first words, then the characters.
    readable_text = first_words(
        str(getattr(expression, "readable", "") or ""),
        getattr(settings, "openrouter_readable_max_words", DEFAULT_MAX_WORDS),
    )[: settings.openrouter_readable_max_chars]

    prompt = build_relevance_prompt(land, expression, readable_text,
                                    issue_mode=issue_mode)
    _call_count += 1
    _no_verdict(None)
    return prompt


def _gate_verdict(content: str,
                  expression: model.Expression) -> Optional[bool]:
    """Turn the model's answer into True / False / None, and count it. No I/O."""
    verdict = _normalize_yesno(content)
    if verdict == "non":
        print(f"OpenRouter gate verdict=NON for {redact_url(expression.url)}")
        outcomes['no'] += 1
        return False
    if verdict == "oui":
        print(f"OpenRouter gate verdict=OUI for {redact_url(expression.url)}")
        outcomes['yes'] += 1
        return True
    print(f"OpenRouter gate verdict=INCONNU for {redact_url(expression.url)}: '{content[:50]}...'")
    _no_verdict('unreadable')
    outcomes['unreadable'] += 1
    return None


async def is_relevant_via_openrouter_async(
        land: model.Land, expression: model.Expression,
        issue_mode: Optional[bool] = None) -> Optional[bool]:
    """Async variant: the HTTP call runs in a worker thread (O01).

    `ask_openrouter_yesno` is a synchronous `requests.post` with a 15 s
    timeout. Called straight from a coroutine it froze the WHOLE batch of
    `parallel_connections` siblings — measured: four 0.4 s gates in a `gather`
    took 1.64 s and the event loop got a single tick.

    Use this from crawl and readable. `consolidate_land` and `llm validate`
    keep the synchronous façade: their loops are sequential, so there is no
    sibling coroutine to starve, and their tests patch the sync name.

    The global name is looked up at call time, so
    `monkeypatch.setattr(llm_openrouter, 'ask_openrouter_yesno', ...)` still
    intercepts it.
    """
    prompt = _gate_prompt(land, expression, issue_mode)
    if prompt is None:
        return None
    try:
        content = await asyncio.to_thread(ask_openrouter_yesno, prompt)
    except Exception as e:
        print(f"OpenRouter gate error for {redact_url(expression.url)}: {redact_text(e)}")
        _no_verdict('error')
        outcomes['errors'] += 1
        return None
    return _gate_verdict(content, expression)
