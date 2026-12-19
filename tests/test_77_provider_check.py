"""`settings check`: one request to one provider, asked for by name (C4r).

Every provider is a double on the loopback address: no test calls a real one.
"""
import http.server
import json
import socket
import threading
import time

import pytest

from mwi import core, llm_openrouter, provider_check, settings_view
from mwi.search.providers import brave, serpapi, serper, tavily

KEY = 'sk-prefixQ7w-0123456789-suffixZ9x'
SEARCHES = {'brave': (brave, 'BRAVE_API_KEY'), 'serper': (serper, 'SERPER_API_KEY'),
            'serpapi': (serpapi, 'SERPAPI_API_KEY'), 'tavily': (tavily, 'TAVILY_API_KEY')}
PAGE = {'url': 'https://example.org/', 'link': 'https://example.org/', 'title': 'A page'}
# An answer every double can give: OpenRouter, SEO Rank and the searches read
# their own part of it.
ANSWER = {'choices': [{'message': {'content': 'yes'}}],
          'usage': {'prompt_tokens': 14, 'completion_tokens': 1},
          'sr_rank': '12', 'results': [PAGE], 'organic': [PAGE],
          'organic_results': [PAGE], 'web': {'results': [PAGE]}}
# The ids are prefixed: conftest skips a test whose keywords hold the bare
# name of a paid service, and an id is a keyword.
EACH = pytest.mark.parametrize('name', provider_check.providers(), ids='by-{}'.format)


class Double:
    """A provider: answers `status` and `body` after `delay` seconds."""

    def __init__(self):
        self.status, self.body, self.delay = 200, json.dumps(ANSWER), 0.0
        self.seen = []
        double = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                length = int(self.headers.get('Content-Length') or 0)
                double.seen.append((self.command, self.path, self.rfile.read(length)))
                time.sleep(double.delay)
                body = double.body.encode()
                try:
                    self.send_response(double.status)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # the caller gave up, as the timeout test wants

            do_GET = do_POST = _answer

            def log_message(self, *args):
                return

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.server.server_address[1]}'
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _point_at(monkeypatch, url):
    s = provider_check.settings
    for name in settings_view.SECRET_NAMES:
        target = settings_view.NAMES[name]
        monkeypatch.setattr(s, target, KEY, raising=False)
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(s, 'openrouter_enabled', True, raising=False)
    monkeypatch.setattr(s, 'openrouter_model', 'vendor/model-1', raising=False)
    monkeypatch.setattr(s, 'openrouter_base_url', f'{url}/or', raising=False)
    monkeypatch.setattr(s, 'seorank_api_base_url', f'{url}/rank', raising=False)
    monkeypatch.setenv('SEARXNG_BASE_URL', url)
    for module, name in SEARCHES.values():
        monkeypatch.setattr(module, '_ENDPOINT', f'{url}/search')
        monkeypatch.setenv(name, KEY)


@pytest.fixture
def double(monkeypatch):
    d = Double()
    _point_at(monkeypatch, d.url)
    yield d
    d.close()


def _check(capsys, name):
    capsys.readouterr()
    ret = provider_check.check(core.Namespace(providers=name))
    captured = capsys.readouterr()
    for part in (KEY, 'sk-prefix', 'suffixZ9x', '127.0.0.1'):
        assert part not in captured.out + captured.err
    last = captured.out.splitlines()[-1]
    return ret, json.loads(last.removeprefix('Report: ')) if last.startswith('Report: ') else last


def test_the_names_are_those_of_the_treatments():
    assert provider_check.providers() == (
        'openrouter', 'seorank', 'searxng', 'brave', 'serper', 'serpapi', 'tavily')


@EACH
def test_an_answer_is_ok_after_one_request(capsys, double, name):
    ret, report = _check(capsys, name)

    assert (ret, report['provider'], report['status'], report['http_status']) == (
        1, name, 'ok', 200)
    assert report['tokens'] == (15 if name == 'openrouter' else None)
    assert len(double.seen) == 1


@EACH
@pytest.mark.parametrize('http_status, status', [
    (401, 'key_refused'), (403, 'key_refused'), (402, 'limit_reached'),
    (429, 'limit_reached'), (500, 'unexpected_answer')])
def test_a_refusal_is_named_and_never_retried(capsys, double, name, http_status, status):
    double.status, double.body = http_status, json.dumps({'error': f'bad key {KEY}'})

    ret, report = _check(capsys, name)

    assert (ret, report['status'], report['http_status']) == (1, status, http_status)
    assert len(double.seen) == 1


@EACH
@pytest.mark.parametrize('body', ['<html>maintenance</html>', f'"{KEY}"', '[]'])
def test_an_answer_of_something_else_is_not_ok(capsys, double, name, body):
    double.body = body

    ret, report = _check(capsys, name)

    assert (ret, report['status'], report['http_status']) == (1, 'unexpected_answer', 200)


@pytest.mark.parametrize('name', ['searxng', *SEARCHES], ids='by-{}'.format)
def test_a_search_without_any_page_is_not_ok(capsys, double, name):
    double.body = '{}'

    assert _check(capsys, name)[1]['status'] == 'unexpected_answer'


def test_a_limit_serpapi_says_in_its_answer_is_a_limit(capsys, double):
    double.body = json.dumps({'error': 'Your account has reached its monthly limit'})

    assert _check(capsys, 'serpapi')[1]['status'] == 'limit_reached'


@EACH
def test_a_silent_provider_is_a_timeout(capsys, monkeypatch, double, name):
    monkeypatch.setattr(provider_check, 'TIMEOUT_S', 0.2)
    double.delay = 0.6

    ret, report = _check(capsys, name)

    assert (ret, report['status'], report['http_status']) == (1, 'timeout', None)
    assert report['seconds'] < 0.6
    assert len(double.seen) == 1


@EACH
def test_a_closed_port_is_unreachable(capsys, monkeypatch, name):
    with socket.socket() as closed:
        closed.bind(('127.0.0.1', 0))
        port = closed.getsockname()[1]
    _point_at(monkeypatch, f'http://127.0.0.1:{port}')

    assert _check(capsys, name)[1]['status'] == 'unreachable'


@pytest.mark.parametrize('name', [n for n in provider_check.providers() if n != 'searxng'],
                         ids='by-{}'.format)
def test_without_a_key_nothing_is_asked(capsys, monkeypatch, double, name):
    for secret in settings_view.SECRET_NAMES:
        monkeypatch.setattr(provider_check.settings, settings_view.NAMES[secret], '',
                            raising=False)
        monkeypatch.delenv(secret, raising=False)

    ret, report = _check(capsys, name)

    assert (ret, report['status'], double.seen) == (1, 'not_configured', [])


def test_openrouter_turned_off_is_not_asked(capsys, monkeypatch, double):
    monkeypatch.setattr(provider_check.settings, 'openrouter_enabled', False)

    assert _check(capsys, 'openrouter')[1]['status'] == 'not_configured'
    assert double.seen == []


def test_the_answer_of_the_model_is_bounded(capsys, double):
    _check(capsys, 'openrouter')

    sent = json.loads(double.seen[0][2])
    assert sent['max_tokens'] == provider_check.MAX_TOKENS
    assert sent['model'] == 'vendor/model-1'


@pytest.mark.parametrize('names', [None, '', 'unknown', 'openrouter,seorank', 'all'])
def test_one_known_name_is_required(capsys, double, names):
    ret, line = _check(capsys, names)

    assert ret == 0
    assert line.startswith('--providers takes exactly one of: openrouter,')
    assert double.seen == []


def test_the_configuration_verbs_ask_no_provider(capsys, double):
    """Counter-proof of C4r: reading the settings calls nobody."""
    from mwi import cli

    assert cli.command_run({'object': 'search', 'verb': 'check'}) == 1
    assert cli.command_run({'object': 'settings', 'verb': 'show'}) == 1
    assert double.seen == []
    assert KEY not in capsys.readouterr().out


def test_the_verb_opens_no_database(fresh_db, tmp_path, capsys, monkeypatch, double):
    cli, model = fresh_db['cli'], fresh_db['model']
    path = model.DB.database
    empty = tmp_path / 'empty.db'
    empty.write_bytes(b'')
    try:
        cli._switch_database(str(empty))

        ret = cli.command_run({'object': 'settings', 'verb': 'check', 'providers': 'searxng'})

        out = capsys.readouterr().out
        assert ret == 1, out
        assert '[schema]' not in out
        assert empty.stat().st_size == 0
        assert model.DB.is_closed()
    finally:
        if not model.DB.is_closed():
            model.DB.close()
        model.DB.init(path, pragmas=model.SQLITE_PRAGMAS)


def test_the_token_count_is_that_of_the_check(capsys, monkeypatch, double):
    monkeypatch.setitem(llm_openrouter.usage_totals, 'prompt_tokens', 1000)

    assert _check(capsys, 'openrouter')[1]['tokens'] == 15
