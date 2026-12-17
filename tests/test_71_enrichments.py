"""Paid enrichments steered under an explicit budget (C4f, Q4 to Q13, Q18).

`land llm validate` and `land seorank` call paid services. Each test below
replaces the transport (`requests.post` of the OpenRouter gate, `requests.get`
of the SEO Rank call) and no test reaches a service: the suite guard of
`conftest.py` (`no_external_requests`) would fail it.

- the guard itself (Q18);
- `land crawl --llm`: absent keeps the gate as the settings say, `false`
  turns it off for the run, `true` allows it under the same settings (Q4);
- `--issuecrawl` takes a value: bare or `true` forces the strict prompt,
  `false` the standard one, absent leaves the setting (Q12);
- the SEO Rank key never reaches the output (Q5);
- `land llm validate`: the added summary line, the stop at the run cap,
  the exit code when every page tried failed, `--dry-run` refused (Q6 to Q8,
  Q11);
- `land seorank`: no retry on 401, 402, 403, stop after five consecutive
  failures, the exit code, `--dry-run` refused (Q8, Q9, Q11);
- `openrouter_base_url` read by both gates, printed by `settings show` (Q13).
"""
import asyncio
import json
import os
import re
import sys

import pytest
import requests

from mwi import llm_openrouter, settings_view

# A key the tests give the services: it must never reach the output.
SEORANK_KEY = 'sr-key-Q7w0123456789Z9x'
SEORANK_BASE = 'https://seo-rank.example/api2/sr+fb'
TEXT = "Le climat change vite. " * 10

# The line `land llm validate` adds after its summary (Q6), as the service
# reads it.
LLM_VALIDATE_LINE = re.compile(
    r"^\[llm validate\] calls=(\d+) yes=(\d+) no=(\d+) unreadable=(\d+) "
    r"errors=(\d+) budget_skipped=(\d+) prompt_tokens=(\d+) "
    r"completion_tokens=(\d+)$", re.MULTILINE)
SEORANK_STOPPED = re.compile(
    r"^\[seorank\] stopped after (\d+) consecutive failures$", re.MULTILINE)


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _argv(env, monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["mywi.py", *argv])
    return env["cli"].command_input()


@pytest.fixture()
def eland(fresh_db):
    """A French land `e` whose dictionary holds one term."""
    core, controller, m = (fresh_db["core"], fresh_db["controller"],
                           fresh_db["model"])
    controller.LandController.create(core.Namespace(name="e", desc="d", lang=["fr"]))
    controller.LandController.addterm(core.Namespace(land="e", terms="climat"))
    land = m.Land.get(m.Land.name == "e")
    domain, _ = m.Domain.get_or_create(name="e.example")
    return {**fresh_db, "land": land, "domain": domain}


def _page(env, path, **fields):
    values = dict(depth=0, relevance=1, lang="fr", readable=TEXT,
                  http_status="200")
    values.update(fields)
    return env["model"].Expression.create(
        land=env["land"], domain=env["domain"],
        url="https://e.example/%s" % path, **values)


def _settings_objects(env):
    import settings
    seen = {}
    for obj in (settings, llm_openrouter.settings, env["core"].settings,
                env["controller"].settings):
        seen[id(obj)] = obj
    return list(seen.values())


@pytest.fixture()
def gate_on(eland, monkeypatch):
    """OpenRouter on, a key, a model, no run cap, every text long enough."""
    for obj in _settings_objects(eland):
        monkeypatch.setattr(obj, 'openrouter_enabled', True, raising=False)
        monkeypatch.setattr(obj, 'openrouter_api_key', 'or-key', raising=False)
        monkeypatch.setattr(obj, 'openrouter_model', 'org/model', raising=False)
        monkeypatch.setattr(obj, 'openrouter_max_calls_per_run', 0, raising=False)
        monkeypatch.setattr(obj, 'openrouter_readable_min_chars', 0, raising=False)
        monkeypatch.setattr(obj, 'openrouter_issue_mode', False, raising=False)
    monkeypatch.setattr(llm_openrouter, '_call_count', 0)
    return eland


class _Response:
    def __init__(self, status_code=200, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("no JSON")
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("%d Client Error" % self.status_code)


@pytest.fixture()
def openrouter(gate_on, monkeypatch):
    """The OpenRouter transport replaced: the answer depends on the page.

    A page whose address ends in `yes`, `no` or `unsure` gets that answer
    (`unsure` is unreadable); one ending in `err` gets a 429. Each answered
    call bills 10 prompt tokens and 1 completion token.
    """
    posts = []

    def post(url, headers=None, data=None, timeout=None):
        prompt = json.loads(data)["messages"][0]["content"]
        page = re.search(r"URL = (\S+)", prompt).group(1)
        posts.append((url, page))
        if page.endswith("err"):
            return _Response(429)
        answer = {"yes": "Yes.", "no": "No", "unsure": "peut-être"}[
            page.rsplit("/", 1)[1].rstrip("0123456789")]
        return _Response(200, {
            "choices": [{"message": {"content": answer}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1}})

    monkeypatch.setattr(llm_openrouter.requests, "post", post)
    return {**gate_on, "posts": posts}


# ---------------------------------------------------------------------------
# Q18: the guard of the suite
# ---------------------------------------------------------------------------

class TestNetworkGuard:

    def test_a_call_outside_the_loopback_is_refused_and_recorded(self, request):
        from conftest import ExternalNetworkBlocked

        with pytest.raises(ExternalNetworkBlocked, match="example.org"):
            requests.get("https://example.org/page", timeout=1)
        with pytest.raises(ExternalNetworkBlocked):
            requests.Session().post("http://10.0.0.1/x", timeout=1)

        assert request.node.blocked_requests == ["GET example.org", "POST 10.0.0.1"]
        # Cleared here, or the guard fails this test at teardown.
        request.node.blocked_requests.clear()

    @pytest.mark.parametrize('host', ['localhost', '127.0.0.1', '127.8.9.10', '[::1]'])
    def test_the_loopback_is_let_through(self, request, monkeypatch, host):
        # Port 9 (discard) is closed: the call reaches the transport and fails
        # there, which proves the guard let it through. A proxy of the
        # environment would answer in its place: requests reads it per call.
        for name in list(os.environ):
            if name.lower().endswith('_proxy') and name.lower() != 'no_proxy':
                monkeypatch.delenv(name)
        with pytest.raises(requests.ConnectionError):
            requests.get("http://%s:9/" % host, timeout=1)

        assert request.node.blocked_requests == []


# ---------------------------------------------------------------------------
# Q4: `land crawl --llm`
# ---------------------------------------------------------------------------

class _Fetched:
    status_code = '200'
    html = ("<html lang='fr'><body><p>%s</p></body></html>"
            % ("Le climat change vite. " * 40))
    method_used = 'aiohttp'
    error = None


@pytest.fixture()
def crawl_ready(gate_on, monkeypatch):
    """A page to fetch, the fetch replaced, the model's answers counted."""
    core = gate_on["core"]

    async def fetch(url, session=None, **kwargs):
        return _Fetched()

    monkeypatch.setattr(core, "fetch_html", fetch)
    calls = []
    monkeypatch.setattr(llm_openrouter, "ask_openrouter_yesno",
                        lambda prompt: calls.append(prompt) or "oui")
    page = _page(gate_on, "to-crawl", readable=None, relevance=None,
                 http_status=None, lang=None)
    return {**gate_on, "calls": calls, "page": page}


class TestCrawlLlmFlag:

    def test_the_option_is_absent_by_default(self, fresh_db, monkeypatch):
        seen = []
        monkeypatch.setattr(fresh_db["cli"], "dispatch",
                            lambda args: seen.append(args) or 1)

        _argv(fresh_db, monkeypatch, "land", "crawl", "--name=e")

        assert seen[0].llm is None
        assert seen[0].issuecrawl is None

    @pytest.mark.parametrize('extra,calls', [
        ((), 1), (('--llm=true',), 1), (('--llm=false',), 0), (('--llm', 'FALSE'), 0),
    ], ids=['absent', 'true', 'false', 'false-upper'])
    def test_false_turns_the_gate_off_for_the_run(self, crawl_ready, monkeypatch,
                                                  extra, calls):
        m = crawl_ready["model"]

        code = _argv(crawl_ready, monkeypatch, "land", "crawl", "--name=e", *extra)

        assert code == 1
        assert len(crawl_ready["calls"]) == calls
        stored = m.Expression.get_by_id(crawl_ready["page"].id)
        assert stored.fetched_at is not None
        assert stored.validllm == ('oui' if calls else None)

    def test_false_reaches_a_query_crawl(self, crawl_ready, monkeypatch):
        m = crawl_ready["model"]
        sq = m.SearchQuery.create(land=crawl_ready["land"], query='q',
                                  strategy='fallback')
        m.ExpressionQuery.create(expression=crawl_ready["page"], searchquery=sq,
                                 depth=0, found_at=m.datetime.datetime.now())

        code = _argv(crawl_ready, monkeypatch, "land", "crawl", "--name=e",
                     "--query-id=%d" % sq.id, "--max-depth=0", "--llm=false")

        assert code == 1
        assert crawl_ready["calls"] == []
        assert m.Expression.get_by_id(crawl_ready["page"].id).fetched_at is not None

    @pytest.mark.parametrize('value', [None, 'false'])
    def test_readable_reads_absent_as_false(self, eland, monkeypatch, value):
        from mwi import readable_pipeline
        seen = []

        async def pipeline(land, limit, depth, merge, llm, **kwargs):
            seen.append(llm)
            return 0, 0

        monkeypatch.setattr(readable_pipeline, "run_readable_pipeline", pipeline)

        eland["controller"].LandController.readable(eland["core"].Namespace(
            name="e", limit=None, depth=None, merge="smart_merge", llm=value))

        assert seen == [False]


# ---------------------------------------------------------------------------
# Q12: `--issuecrawl` takes a value
# ---------------------------------------------------------------------------

class TestIssueCrawlValue:

    @pytest.mark.parametrize('value,expected', [
        (None, None), (True, True), ('true', True), ('TRUE', True),
        ('false', False), ('False', False),
        # A bool False is the absent `store_true` flag of the callers written
        # before C4f (tests call the controllers with a Namespace): the setting.
        (False, None),
    ])
    def test_get_issue_mode(self, value, expected):
        from mwi import core

        assert core.get_issue_mode(core.Namespace(issuecrawl=value)) is expected

    def test_an_absent_attribute_is_none(self):
        from mwi import core

        assert core.get_issue_mode(core.Namespace()) is None

    def test_another_value_is_a_usage_error(self):
        from mwi import core

        with pytest.raises(core.UsageError, match="--issuecrawl"):
            core.get_issue_mode(core.Namespace(issuecrawl='maybe'))

    @pytest.mark.parametrize('extra,expected', [
        ((), None), (('--issuecrawl',), 'true'), (('--issuecrawl=false',), 'false'),
    ], ids=['absent', 'bare', 'false'])
    def test_the_parser_keeps_the_value(self, fresh_db, monkeypatch, extra, expected):
        seen = []
        monkeypatch.setattr(fresh_db["cli"], "dispatch",
                            lambda args: seen.append(args) or 1)

        _argv(fresh_db, monkeypatch, "land", "llm", "validate", "--name=e", *extra)

        assert seen[0].issuecrawl == expected

    def test_a_bare_flag_does_not_swallow_the_next_flag(self, fresh_db, monkeypatch):
        seen = []
        monkeypatch.setattr(fresh_db["cli"], "dispatch",
                            lambda args: seen.append(args) or 1)

        _argv(fresh_db, monkeypatch, "land", "crawl", "--issuecrawl", "--name=e")

        assert (seen[0].issuecrawl, seen[0].name) == ('true', 'e')

    @pytest.mark.parametrize('setting,extra,expected', [
        (True, (), True), (False, (), False),
        (False, ('--issuecrawl',), True), (False, ('--issuecrawl=true',), True),
        (True, ('--issuecrawl=false',), False),
    ], ids=['setting-on', 'setting-off', 'bare', 'true', 'false-over-setting'])
    def test_llm_validate_prompt(self, openrouter, monkeypatch, setting, extra, expected):
        for obj in _settings_objects(openrouter):
            monkeypatch.setattr(obj, 'openrouter_issue_mode', setting, raising=False)
        modes = []
        real_build = llm_openrouter.build_relevance_prompt

        def spy(land, expr, readable_text, issue_mode=False):
            modes.append(issue_mode)
            return real_build(land, expr, readable_text, issue_mode=issue_mode)

        monkeypatch.setattr(llm_openrouter, "build_relevance_prompt", spy)
        _page(openrouter, "yes")

        code = _argv(openrouter, monkeypatch, "land", "llm", "validate", "--name=e",
                     "--limit=5", *extra)

        assert code == 1
        assert modes == [expected]

    def test_crawl_prompt_false_over_the_setting(self, crawl_ready, monkeypatch):
        for obj in _settings_objects(crawl_ready):
            monkeypatch.setattr(obj, 'openrouter_issue_mode', True, raising=False)
        modes = []
        real_build = llm_openrouter.build_relevance_prompt

        def spy(land, expr, readable_text, issue_mode=False):
            modes.append(issue_mode)
            return real_build(land, expr, readable_text, issue_mode=issue_mode)

        monkeypatch.setattr(llm_openrouter, "build_relevance_prompt", spy)

        _argv(crawl_ready, monkeypatch, "land", "crawl", "--name=e", "--issuecrawl=false")

        assert modes == [False]

    @pytest.mark.parametrize('value,expected', [
        ('false', False), ('true', True), (None, None)])
    def test_readable_and_consolidate_forward_the_value(self, eland, monkeypatch,
                                                        value, expected):
        from mwi import readable_pipeline
        core, controller = eland["core"], eland["controller"]
        seen = []

        async def pipeline(land, limit, depth, merge, llm, issue_mode=None, **kwargs):
            seen.append(('readable', issue_mode))
            return 0, 0

        async def consolidate_land(land, *args, issue_mode=None, **kwargs):
            seen.append(('consolidate', issue_mode))
            return 0, 0

        monkeypatch.setattr(readable_pipeline, "run_readable_pipeline", pipeline)
        monkeypatch.setattr(core, "consolidate_land", consolidate_land)

        controller.LandController.readable(core.Namespace(
            name="e", limit=None, depth=None, merge="smart_merge", issuecrawl=value))
        controller.LandController.consolidate(core.Namespace(
            name="e", limit=0, depth=None, minrel=None, issuecrawl=value))

        assert seen == [('readable', expected), ('consolidate', expected)]


# ---------------------------------------------------------------------------
# Q5: the SEO Rank key never reaches the output
# ---------------------------------------------------------------------------

@pytest.fixture()
def seorank_ready(eland, monkeypatch):
    """A key, a base address, no delay nor backoff wait; `answers` maps a
    page address to the list of what the service does on each request (a
    status code, or an exception to raise)."""
    core = eland["core"]
    for obj in _settings_objects(eland):
        monkeypatch.setattr(obj, 'seorank_api_key', SEORANK_KEY, raising=False)
        monkeypatch.setattr(obj, 'seorank_api_base_url', SEORANK_BASE, raising=False)
        monkeypatch.setattr(obj, 'seorank_request_delay', 0, raising=False)
        monkeypatch.setattr(obj, 'seorank_max_retries', 3, raising=False)
        monkeypatch.setattr(obj, 'seorank_retry_backoff', 2.0, raising=False)
    monkeypatch.setattr(core.time, "sleep", lambda seconds: None)
    answers = {}
    requested = []

    def get(url, timeout=None):
        page = url.split("/%s/" % SEORANK_KEY, 1)[1]
        requested.append(page)
        plan = answers.get(page, [200])
        step = plan.pop(0) if len(plan) > 1 else plan[0]
        if isinstance(step, Exception):
            raise step
        if step == 200:
            return _Response(200, {"sr_rank": 7})
        return _Response(step, text="error")

    monkeypatch.setattr(core.requests, "get", get)
    return {**eland, "answers": answers, "requested": requested}


def _transport_error(cls):
    return cls(
        "HTTPSConnectionPool(host='seo-rank.example', port=443): Max retries "
        "exceeded with url: /api2/sr+fb/%s/https://e.example/p (Caused by "
        "NewConnectionError('Failed to establish a new connection'))" % SEORANK_KEY)


class TestSeorankKey:

    @pytest.mark.parametrize('cls', [requests.ConnectionError, requests.Timeout])
    def test_a_transport_error_prints_its_type_and_the_page(self, seorank_ready,
                                                            capsys, cls):
        core = seorank_ready["core"]
        seorank_ready["answers"]["https://e.example/p"] = [_transport_error(cls)]

        assert core.fetch_seorank_for_url("https://e.example/p", SEORANK_KEY) is None

        out = capsys.readouterr().out
        assert SEORANK_KEY not in out
        assert "Q7w0123456789" not in out
        assert cls.__name__ in out
        assert "https://e.example/p" in out

    def test_an_undecodable_body_holding_the_key_is_masked(self, seorank_ready,
                                                           monkeypatch, capsys):
        core = seorank_ready["core"]
        monkeypatch.setattr(core.requests, "get", lambda url, timeout=None: _Response(
            200, None, text="echo of %s" % url))

        assert core.fetch_seorank_for_url("https://e.example/p", SEORANK_KEY) is None

        out = capsys.readouterr().out
        assert SEORANK_KEY not in out
        assert "***" in out

    def test_the_verb_never_prints_the_key(self, seorank_ready, monkeypatch, capsys):
        for i in range(2):
            _page(seorank_ready, "p%d" % i)
            seorank_ready["answers"]["https://e.example/p%d" % i] = [
                _transport_error(requests.ConnectionError)]

        _argv(seorank_ready, monkeypatch, "land", "seorank", "--name=e")

        out = capsys.readouterr().out
        assert "HTTP error" in out
        assert SEORANK_KEY not in out


# ---------------------------------------------------------------------------
# Q8, Q9, Q11: `land seorank`
# ---------------------------------------------------------------------------

def _seorank(env, monkeypatch, *extra):
    return _argv(env, monkeypatch, "land", "seorank", "--name=e", *extra)


class TestSeorank:

    def test_a_success_stores_the_payload(self, seorank_ready, monkeypatch):
        m = seorank_ready["model"]
        page = _page(seorank_ready, "ok")

        assert _seorank(seorank_ready, monkeypatch) == 1
        assert json.loads(m.Expression.get_by_id(page.id).seorank) == {"sr_rank": 7}
        assert seorank_ready["requested"] == ["https://e.example/ok"]

    def test_a_503_is_retried_up_to_the_setting(self, seorank_ready, monkeypatch, capsys):
        _page(seorank_ready, "busy")
        _page(seorank_ready, "ok")
        seorank_ready["answers"]["https://e.example/busy"] = [503]

        assert _seorank(seorank_ready, monkeypatch) == 1
        assert seorank_ready["requested"] == ["https://e.example/busy"] * 3 + [
            "https://e.example/ok"]
        assert "[seorank] Failed: 1" in capsys.readouterr().out

    @pytest.mark.parametrize('status', [401, 402, 403])
    def test_a_refusal_is_not_retried(self, seorank_ready, monkeypatch, capsys, status):
        _page(seorank_ready, "denied")
        seorank_ready["answers"]["https://e.example/denied"] = [status]

        code = _seorank(seorank_ready, monkeypatch)

        assert seorank_ready["requested"] == ["https://e.example/denied"]
        assert code == 0
        out = capsys.readouterr().out
        assert "status %d" % status in out
        assert SEORANK_STOPPED.search(out) is None

    def test_five_consecutive_failures_stop_the_run(self, seorank_ready, monkeypatch,
                                                    capsys):
        m = seorank_ready["model"]
        pages = [_page(seorank_ready, "d%d" % i) for i in range(7)]
        for page in pages:
            seorank_ready["answers"][page.url] = [401]

        code = _seorank(seorank_ready, monkeypatch)

        out = capsys.readouterr().out
        assert code == 0
        assert SEORANK_STOPPED.findall(out) == ["5"]
        assert seorank_ready["requested"] == [p.url for p in pages[:5]]
        assert "[seorank] Total processed: 5" in out
        assert "[seorank] Failed: 5" in out
        assert out.index("stopped after") < out.index("Total processed")
        assert all(m.Expression.get_by_id(p.id).seorank is None for p in pages)

    def test_a_success_resets_the_count(self, seorank_ready, monkeypatch, capsys):
        urls = []
        for i in range(9):
            urls.append(_page(seorank_ready, "s%d" % i).url)
        for url in urls[:4] + urls[5:]:
            seorank_ready["answers"][url] = [401]

        code = _seorank(seorank_ready, monkeypatch)

        out = capsys.readouterr().out
        assert code == 1
        assert SEORANK_STOPPED.search(out) is None
        assert "[seorank] Successful: 1" in out
        assert len(seorank_ready["requested"]) == 9

    def test_nothing_selected_is_a_success(self, seorank_ready, monkeypatch, capsys):
        assert _seorank(seorank_ready, monkeypatch) == 1
        assert seorank_ready["requested"] == []

    # Any value but FALSE is refused: `get_dryrun` reads only TRUE as a
    # simulation, so `yes` would otherwise run the paid verb for real.
    @pytest.mark.parametrize('flag', [('--dry-run',), ('--dry-run=TRUE',),
                                      ('--dry-run=yes',), ('--dry-run=1',),
                                      ('--dry-run=on',)])
    def test_dry_run_is_refused(self, seorank_ready, monkeypatch, capsys, flag):
        m = seorank_ready["model"]
        page = _page(seorank_ready, "ok")

        assert _seorank(seorank_ready, monkeypatch, *flag) == 0

        assert "--dry-run is not supported by this verb" in capsys.readouterr().out
        assert seorank_ready["requested"] == []
        assert m.Expression.get_by_id(page.id).seorank is None

    def test_dry_run_false_is_a_real_run(self, seorank_ready, monkeypatch):
        _page(seorank_ready, "ok")

        assert _seorank(seorank_ready, monkeypatch, "--dry-run=FALSE") == 1
        assert seorank_ready["requested"] == ["https://e.example/ok"]


# ---------------------------------------------------------------------------
# Q6, Q7, Q8, Q11: `land llm validate`
# ---------------------------------------------------------------------------

def _validate(env, monkeypatch, *extra):
    return _argv(env, monkeypatch, "land", "llm", "validate", "--name=e", *extra)


def _summary(out):
    found = LLM_VALIDATE_LINE.findall(out)
    assert len(found) == 1, out
    keys = ('calls', 'yes', 'no', 'unreadable', 'errors', 'budget_skipped',
            'prompt_tokens', 'completion_tokens')
    return dict(zip(keys, map(int, found[0])))


class TestLlmValidate:

    def test_verdicts_errors_and_tokens(self, openrouter, monkeypatch, capsys):
        m = openrouter["model"]
        pages = [_page(openrouter, name, relevance=4)
                 for name in ("yes", "no", "unsure", "err")]

        code = _validate(openrouter, monkeypatch, "--limit=10")

        out = capsys.readouterr().out
        assert code == 1
        assert _summary(out) == dict(calls=4, yes=1, no=1, unreadable=1, errors=1,
                                     budget_skipped=0, prompt_tokens=30,
                                     completion_tokens=3)
        # The existing line, unchanged, comes first.
        assert "Validation LLM terminée: examinées=4, mises à jour=2, hors langue=0" in out
        assert out.index("Validation LLM terminée") < out.index("[llm validate]")
        stored = [m.Expression.get_by_id(p.id) for p in pages]
        assert [(s.validllm, s.relevance) for s in stored] == [
            ('oui', 4), ('non', 0), (None, 4), (None, 4)]

    def test_the_run_cap_stops_the_loop(self, openrouter, monkeypatch, capsys):
        for obj in _settings_objects(openrouter):
            monkeypatch.setattr(obj, 'openrouter_max_calls_per_run', 2, raising=False)
        for i in range(5):
            _page(openrouter, "yes%d" % i)

        code = _validate(openrouter, monkeypatch, "--limit=100")

        out = capsys.readouterr().out
        assert code == 1
        assert len(openrouter["posts"]) == 2
        summary = _summary(out)
        assert (summary['calls'], summary['yes'], summary['budget_skipped']) == (2, 2, 3)
        # No line per page left.
        assert "skipping gate" not in out
        assert out.count("budget reached") == 1

    def test_the_cap_counts_within_the_limit(self, openrouter, monkeypatch, capsys):
        for obj in _settings_objects(openrouter):
            monkeypatch.setattr(obj, 'openrouter_max_calls_per_run', 2, raising=False)
        for i in range(6):
            _page(openrouter, "yes%d" % i)
        _page(openrouter, "yes9", lang="en")

        _validate(openrouter, monkeypatch, "--limit=4")

        summary = _summary(capsys.readouterr().out)
        assert (summary['calls'], summary['budget_skipped']) == (2, 2)

    def test_the_limit_bounds_the_calls(self, openrouter, monkeypatch, capsys):
        for i in range(5):
            _page(openrouter, "yes%d" % i)

        _validate(openrouter, monkeypatch, "--limit=3")

        assert len(openrouter["posts"]) == 3
        assert _summary(capsys.readouterr().out)['budget_skipped'] == 0

    def test_every_page_failing_exits_in_failure(self, openrouter, monkeypatch, capsys):
        _page(openrouter, "err")
        _page(openrouter, "unsure")

        code = _validate(openrouter, monkeypatch, "--limit=10")

        summary = _summary(capsys.readouterr().out)
        assert code == 0
        assert (summary['errors'], summary['unreadable']) == (1, 1)

    def test_nothing_selected_is_a_success(self, openrouter, monkeypatch, capsys):
        _page(openrouter, "short", readable=None)

        code = _validate(openrouter, monkeypatch, "--limit=10")

        assert code == 1
        assert _summary(capsys.readouterr().out)['calls'] == 0
        assert openrouter["posts"] == []

    # Any value but FALSE is refused: `get_dryrun` reads only TRUE as a
    # simulation, so `yes` would otherwise run the paid verb for real.
    @pytest.mark.parametrize('flag', [('--dry-run',), ('--dry-run=TRUE',),
                                      ('--dry-run=yes',), ('--dry-run=1',),
                                      ('--dry-run=on',)])
    def test_dry_run_is_refused_before_any_call(self, openrouter, monkeypatch, capsys,
                                                flag):
        m = openrouter["model"]
        page = _page(openrouter, "yes")

        code = _validate(openrouter, monkeypatch, "--limit=10", *flag)

        assert code == 0
        out = capsys.readouterr().out
        assert "--dry-run is not supported by this verb" in out
        assert LLM_VALIDATE_LINE.search(out) is None
        assert openrouter["posts"] == []
        assert m.Expression.get_by_id(page.id).validllm is None

    def test_a_mocked_gate_without_a_cause_counts_an_error(self, gate_on, monkeypatch,
                                                           capsys):
        monkeypatch.setattr(llm_openrouter, "is_relevant_via_openrouter",
                            lambda land, expr, issue_mode=None: None)
        _page(gate_on, "yes")

        code = _validate(gate_on, monkeypatch, "--limit=10")

        assert code == 0
        assert _summary(capsys.readouterr().out)['errors'] == 1


# ---------------------------------------------------------------------------
# Q13: the address of OpenRouter
# ---------------------------------------------------------------------------

class TestOpenRouterBaseUrl:

    @pytest.mark.parametrize('base,expected', [
        ('http://127.0.0.1:9/api/v1', 'http://127.0.0.1:9/api/v1/chat/completions'),
        ('http://127.0.0.1:9/api/v1/', 'http://127.0.0.1:9/api/v1/chat/completions'),
        ('', 'https://openrouter.ai/api/v1/chat/completions'),
        (None, 'https://openrouter.ai/api/v1/chat/completions'),
    ], ids=['set', 'trailing-slash', 'empty', 'absent'])
    def test_both_gates_call_the_address_set(self, openrouter, monkeypatch, base,
                                             expected):
        for obj in _settings_objects(openrouter):
            if base is None:
                monkeypatch.delattr(obj, 'openrouter_base_url', raising=False)
            else:
                monkeypatch.setattr(obj, 'openrouter_base_url', base, raising=False)
        page = _page(openrouter, "yes")

        assert llm_openrouter.is_relevant_via_openrouter(openrouter["land"], page) is True
        assert run(llm_openrouter.is_relevant_via_openrouter_async(
            openrouter["land"], page)) is True

        assert [url for url, _ in openrouter["posts"]] == [expected, expected]

    def test_settings_show_prints_the_address(self, capsys, monkeypatch):
        from mwi import core
        monkeypatch.setattr(settings_view.settings, 'openrouter_base_url',
                            'http://127.0.0.1:9/api/v1', raising=False)
        capsys.readouterr()

        settings_view.show(core.Namespace())

        data = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert data['values']['MWI_OPENROUTER_BASE_URL'] == 'http://127.0.0.1:9/api/v1'
        assert 'MWI_OPENROUTER_BASE_URL' not in settings_view.SECRET_NAMES

    @pytest.mark.parametrize('value,expected', [
        ('http://127.0.0.1:9/api/v1', 'http://127.0.0.1:9/api/v1'),
        ('', 'https://openrouter.ai/api/v1'),
    ])
    def test_the_shipped_settings_read_the_environment(self, monkeypatch, value,
                                                       expected):
        import importlib.util
        from pathlib import Path
        monkeypatch.setenv('MWI_OPENROUTER_BASE_URL', value)
        path = Path(__file__).resolve().parents[1] / "settings-example.py"
        spec = importlib.util.spec_from_file_location("settings_template_c4f", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        assert module.openrouter_base_url == expected
