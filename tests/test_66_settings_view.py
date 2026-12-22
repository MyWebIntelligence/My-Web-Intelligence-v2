"""`settings show`: the effective settings, as the engine read them.

MyWebAPI runs the verb with the environment a job would receive and compares
what it asked for with what the engine read. A non-secret setting prints its
value, an address without its credentials; a secret prints only whether it is
set. The verb reads a fixed list of names, opens no database and makes no
network call.
"""
import json

import pytest

from mwi import core, settings_view

# A key the tests pose in the environment: neither it, nor its first nor its
# last characters, may reach the output.
KEY = 'sk-prefixQ7w-0123456789-suffixZ9x'


def _show(capsys):
    capsys.readouterr()
    ret = settings_view.show(core.Namespace())
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert len(lines) == 1, out
    return ret, json.loads(lines[0]), out


def _attribute(name):
    """The attribute of `settings` a name reads, and its key in a dict."""
    target = settings_view.NAMES[name]
    return target if isinstance(target, tuple) else (target, None)


def test_one_json_line_with_every_name(capsys):
    ret, data, _ = _show(capsys)

    assert ret == 1
    assert set(data) == {'values', 'secrets', 'absent'}
    secrets = set(settings_view.SECRET_NAMES)
    assert set(data['values']) == set(settings_view.NAMES) - secrets
    assert set(data['secrets']) == secrets
    assert all(v is None or isinstance(v, str) for v in data['values'].values())
    assert all(isinstance(v, bool) for v in data['secrets'].values())


def test_the_archive_org_fallback_is_told(capsys, monkeypatch):
    """MyWebAPI asks archive.org for a lost page only if the crawl may."""
    s = settings_view.settings
    monkeypatch.setattr(s, 'crawl_fallback_archive_org', False, raising=False)

    assert _show(capsys)[1]['values']['crawl_fallback_archive_org'] == 'false'


def test_secret_names_are_listed_names():
    assert set(settings_view.SECRET_NAMES) <= set(settings_view.NAMES)


def test_a_key_set_by_the_environment_is_never_printed(capsys, monkeypatch):
    for name in settings_view.SECRET_NAMES:
        attribute, _ = _attribute(name)
        monkeypatch.setenv(name, KEY)
        monkeypatch.setattr(settings_view.settings, attribute, KEY, raising=False)

    _, data, out = _show(capsys)

    assert data['secrets'] == {name: True for name in settings_view.SECRET_NAMES}
    for part in (KEY, 'sk-prefix', 'Q7w', 'suffixZ9x', 'Z9x'):
        assert part not in out


@pytest.mark.parametrize('value', ['', None, 0])
def test_an_empty_secret_is_not_present(capsys, monkeypatch, value):
    monkeypatch.setattr(settings_view.settings, 'openrouter_api_key', value,
                        raising=False)

    _, data, _ = _show(capsys)

    assert data['secrets']['MWI_OPENROUTER_API_KEY'] is False


def test_booleans_and_numbers_are_rendered_as_strings(capsys, monkeypatch):
    s = settings_view.settings
    monkeypatch.setattr(s, 'openrouter_enabled', True, raising=False)
    monkeypatch.setattr(s, 'openrouter_issue_mode', False, raising=False)
    monkeypatch.setattr(s, 'mercury_timeout', 75, raising=False)
    monkeypatch.setattr(s, 'trash_retention_days', 12, raising=False)
    monkeypatch.setattr(s, 'openrouter_model', 'vendor/model-1', raising=False)
    monkeypatch.setattr(s, 'url_normalization',
                        {'force_https': True, 'strip_www': False,
                         'trailing_slash': 'strip'}, raising=False)

    _, data, _ = _show(capsys)

    values = data['values']
    assert values['MWI_OPENROUTER_ENABLED'] == 'true'
    assert values['MWI_OPENROUTER_ISSUE_MODE'] == 'false'
    assert values['MWI_MERCURY_TIMEOUT'] == '75'
    assert values['MWI_TRASH_RETENTION_DAYS'] == '12'
    assert values['MWI_OPENROUTER_MODEL'] == 'vendor/model-1'
    assert values['MWI_URL_FORCE_HTTPS'] == 'true'
    assert values['MWI_URL_STRIP_WWW'] == 'false'
    assert values['MWI_URL_TRAILING_SLASH'] == 'strip'


def test_an_address_loses_its_credentials(capsys, monkeypatch):
    s = settings_view.settings
    monkeypatch.setattr(s, 'SEARXNG_BASE_URL',
                        'http://ana:hunter2@searx.local:8888/path?q=1',
                        raising=False)
    monkeypatch.setattr(s, 'embed_api_url', 'https://tok3n@embed.local/v1',
                        raising=False)
    monkeypatch.setattr(s, 'embed_ollama_base_url', 'http://localhost:11434',
                        raising=False)

    _, data, out = _show(capsys)

    values = data['values']
    assert values['SEARXNG_BASE_URL'] == 'http://searx.local:8888/path?q=1'
    assert values['MWI_EMBED_API_URL'] == 'https://embed.local/v1'
    assert values['MWI_OLLAMA_BASE_URL'] == 'http://localhost:11434'
    for part in ('ana', 'hunter2', 'tok3n'):
        assert part not in out


def test_an_address_loses_the_key_among_its_parameters(capsys, monkeypatch):
    s = settings_view.settings
    monkeypatch.delenv('SEARXNG_BASE_URL', raising=False)
    monkeypatch.setattr(s, 'SEARXNG_BASE_URL', 'http://searx.local:8888/?lang=fr',
                        raising=False)
    monkeypatch.setattr(s, 'embed_api_url',
                        'https://ana@embed.local/v1?api_key=hunter2&version=3', raising=False)

    _, data, out = _show(capsys)

    assert data['values']['MWI_EMBED_API_URL'] == 'https://embed.local/v1?api_key=***&version=3'
    assert data['values']['SEARXNG_BASE_URL'] == 'http://searx.local:8888/?lang=fr'
    assert 'hunter2' not in out


def test_a_missing_attribute_is_listed_absent(capsys, monkeypatch):
    s = settings_view.settings
    monkeypatch.delattr(s, 'trash_retention_days', raising=False)
    monkeypatch.delattr(s, 'TAVILY_API_KEY', raising=False)
    monkeypatch.delenv('TAVILY_API_KEY', raising=False)
    monkeypatch.setattr(s, 'url_normalization', {'force_https': False},
                        raising=False)
    monkeypatch.setattr(s, 'mercury_timeout', 60, raising=False)

    _, data, _ = _show(capsys)

    assert 'MWI_TRASH_RETENTION_DAYS' in data['absent']
    assert data['values']['MWI_TRASH_RETENTION_DAYS'] is None
    assert 'TAVILY_API_KEY' in data['absent']
    assert data['secrets']['TAVILY_API_KEY'] is False
    assert 'MWI_URL_PATH_CASEFOLD' in data['absent']
    assert 'MWI_URL_FORCE_HTTPS' not in data['absent']
    assert 'MWI_MERCURY_TIMEOUT' not in data['absent']
    order = list(settings_view.NAMES)
    assert data['absent'] == sorted(data['absent'], key=order.index)


@pytest.mark.parametrize('name', sorted(settings_view.ENV_FIRST))
def test_a_name_read_from_the_environment_first_is_not_absent(
        capsys, monkeypatch, name):
    """The search providers (and `land urlist` for SerpAPI) read these names
    in `os.environ` before `settings`: set there, they are in effect even
    when the settings file defines no attribute for them."""
    attribute, _ = _attribute(name)
    monkeypatch.delattr(settings_view.settings, attribute, raising=False)
    monkeypatch.setenv(name, 'http://searx.env:8888' if name == 'SEARXNG_BASE_URL'
                       else KEY)

    _, data, out = _show(capsys)

    assert name not in data['absent']
    if name in settings_view.SECRET_NAMES:
        assert data['secrets'][name] is True
        assert KEY not in out
    else:
        assert data['values'][name] == 'http://searx.env:8888'


def test_the_environment_wins_over_the_attribute_for_those_names(
        capsys, monkeypatch):
    s = settings_view.settings
    monkeypatch.setattr(s, 'SEARXNG_BASE_URL', 'http://searx.file:8888',
                        raising=False)
    monkeypatch.setattr(s, 'TAVILY_API_KEY', '', raising=False)
    monkeypatch.setenv('SEARXNG_BASE_URL', 'http://ana:pw@searx.env:8888')
    monkeypatch.setenv('TAVILY_API_KEY', KEY)

    _, data, out = _show(capsys)

    assert data['values']['SEARXNG_BASE_URL'] == 'http://searx.env:8888'
    assert data['secrets']['TAVILY_API_KEY'] is True
    for part in (KEY, 'ana', ':pw'):
        assert part not in out


def test_an_empty_environment_value_falls_back_to_the_attribute(
        capsys, monkeypatch):
    monkeypatch.delattr(settings_view.settings, 'BRAVE_API_KEY', raising=False)
    monkeypatch.setenv('BRAVE_API_KEY', '')

    _, data, _ = _show(capsys)

    assert 'BRAVE_API_KEY' in data['absent']
    assert data['secrets']['BRAVE_API_KEY'] is False


def test_a_name_read_from_settings_only_ignores_the_environment(
        capsys, monkeypatch):
    monkeypatch.delattr(settings_view.settings, 'trash_retention_days',
                        raising=False)
    monkeypatch.setenv('MWI_TRASH_RETENTION_DAYS', '9')

    _, data, _ = _show(capsys)

    assert 'MWI_TRASH_RETENTION_DAYS' in data['absent']
    assert data['values']['MWI_TRASH_RETENTION_DAYS'] is None


def test_a_set_attribute_holding_none_is_not_absent(capsys, monkeypatch):
    monkeypatch.setattr(settings_view.settings, 'embed_api_url', None,
                        raising=False)

    _, data, _ = _show(capsys)

    assert data['values']['MWI_EMBED_API_URL'] is None
    assert 'MWI_EMBED_API_URL' not in data['absent']


class TestDispatch:

    def test_the_verb_is_dispatched(self, capsys):
        from mwi import cli
        capsys.readouterr()

        ret = cli.command_run({'object': 'settings', 'verb': 'show'})

        out = capsys.readouterr().out
        assert ret == 1, out
        assert set(json.loads(out.splitlines()[-1])) == {
            'values', 'secrets', 'absent'}

    def test_settings_show_is_exempt(self, fresh_db, tmp_path, capsys):
        """Like `search check`: no schema level check, and the database is
        never opened. On an empty file it answers, and the file stays empty."""
        cli = fresh_db['cli']
        model = fresh_db['model']
        path = model.DB.database
        empty = tmp_path / 'empty.db'
        empty.write_bytes(b'')
        try:
            cli._switch_database(str(empty))
            capsys.readouterr()

            ret = cli.command_run({'object': 'settings', 'verb': 'show'})

            out = capsys.readouterr().out
            assert ret == 1, out
            assert '[schema]' not in out
            assert empty.stat().st_size == 0
            assert model.DB.is_closed()
        finally:
            if not model.DB.is_closed():
                model.DB.close()
            model.DB.init(path, pragmas=model.SQLITE_PRAGMAS)


@pytest.mark.parametrize('value', [
    '//ana:hunter2@searx.local:8888',
    'ana:hunter2@searx.local:8888',
    'https://ana:se/cret@searx.local',
    'https://ana:se#cret@searx.local',
    'https://ana:se?cret@searx.local',
])
def test_an_address_whose_credentials_cannot_be_cut_is_withheld(value):
    # A missing scheme, or a password holding "/", "?" or "#", leaves the "@"
    # outside what urlsplit takes for the host: never print such a value.
    assert settings_view._without_credentials(value) is None
