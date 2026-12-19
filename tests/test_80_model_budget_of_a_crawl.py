"""What the relevance gate sends of a page, and what a crawl says of its calls (D6b)."""
import re

import pytest

from mwi import llm_openrouter

# The harness of C4f: a land `e`, OpenRouter on, its transport replaced.
from tests.test_71_enrichments import (  # noqa: F401
    _argv, _Fetched, _page, _settings_objects, eland, gate_on)

CRAWL_LINE = re.compile(
    r"^\[crawl\] llm calls=(\d+) yes=(\d+) no=(\d+) unreadable=(\d+) errors=(\d+) "
    r"budget_skipped=(\d+) prompt_tokens=(\d+) completion_tokens=(\d+)$", re.MULTILINE)


def _set(env, monkeypatch, **values):
    for obj in _settings_objects(env):
        for name, value in values.items():
            monkeypatch.setattr(obj, name, value, raising=False)


def _sent(env, monkeypatch, text):
    """The excerpt of the page the gate puts in its prompt."""
    prompts = []
    monkeypatch.setattr(llm_openrouter, "ask_openrouter_yesno",
                        lambda prompt: prompts.append(prompt) or "oui")
    page = _page(env, "long", readable=text)
    assert llm_openrouter.is_relevant_via_openrouter(env["land"], page) is True
    return re.search(r"- Readable \(excerpt\): (.*)\nYou MUST", prompts[0], re.DOTALL).group(1)


class TestFirstWords:

    def test_a_thousand_words_by_default(self, gate_on, monkeypatch):  # noqa: F811
        for obj in _settings_objects(gate_on):
            monkeypatch.delattr(obj, 'openrouter_readable_max_words', raising=False)
        _set(gate_on, monkeypatch, openrouter_readable_max_chars=100_000)

        sent = _sent(gate_on, monkeypatch, " ".join("mot%d" % i for i in range(1500)))

        assert sent.split() == ["mot%d" % i for i in range(1000)]

    def test_the_number_is_a_setting_and_the_layout_is_kept(
            self, gate_on, monkeypatch):  # noqa: F811
        _set(gate_on, monkeypatch, openrouter_readable_max_words=3)

        assert _sent(gate_on, monkeypatch, "# Un\n\ndeux  trois quatre") == "# Un\n\ndeux"

    def test_the_characters_stay_a_second_bound(self, gate_on, monkeypatch):  # noqa: F811
        _set(gate_on, monkeypatch, openrouter_readable_max_words=3,
             openrouter_readable_max_chars=5)

        assert _sent(gate_on, monkeypatch, "abcdefgh ij kl mn") == "abcde"

    @pytest.mark.parametrize('text', ["", "un", "un deux trois"])
    def test_a_short_text_is_sent_whole(self, gate_on, monkeypatch, text):  # noqa: F811
        _set(gate_on, monkeypatch, openrouter_readable_max_words=3)

        assert _sent(gate_on, monkeypatch, text) == text

    def test_zero_is_no_limit_of_words(self, gate_on, monkeypatch):  # noqa: F811
        _set(gate_on, monkeypatch, openrouter_readable_max_words=0)

        assert _sent(gate_on, monkeypatch, "a b c d") == "a b c d"


@pytest.fixture()
def crawled(gate_on, monkeypatch):  # noqa: F811
    """Four pages to fetch, the fetch replaced; the model answers by page (`asked`)."""
    async def fetch(url, session=None, **kwargs):
        return _Fetched()

    asked = []

    def answer(prompt):
        name = re.search(r"URL = \S+/(\S+)", prompt).group(1)
        asked.append(name)
        if name == "err":
            raise OSError("down")
        llm_openrouter.usage_totals["prompt_tokens"] += 10
        llm_openrouter.usage_totals["completion_tokens"] += 1
        return {"yes": "yes", "no": "no", "unsure": "perhaps"}[name]

    monkeypatch.setattr(gate_on["core"], "fetch_html", fetch)
    monkeypatch.setattr(llm_openrouter, "ask_openrouter_yesno", answer)
    for name in ("yes", "no", "unsure", "err"):
        _page(gate_on, name, readable=None, relevance=None, http_status=None, lang=None)
    return {**gate_on, "asked": asked}


def _crawl(env, monkeypatch, *extra):
    return _argv(env, monkeypatch, "land", "crawl", "--name=e", *extra)


class TestCrawlSaysItsCalls:

    def test_the_calls_are_split_after_the_summary(self, crawled, monkeypatch, capsys):
        assert _crawl(crawled, monkeypatch, "--llm=true", "--limit=10") == 1

        out = capsys.readouterr().out
        assert CRAWL_LINE.findall(out) == [("4", "1", "1", "1", "1", "0", "30", "3")]
        assert out.index("expressions processed") < out.index("[crawl] llm")

    def test_the_limit_bounds_the_calls(self, crawled, monkeypatch, capsys):
        _crawl(crawled, monkeypatch, "--llm=true", "--limit=2")

        assert sorted(crawled["asked"]) == ["no", "yes"]
        assert CRAWL_LINE.findall(capsys.readouterr().out)[0][0] == "2"

    def test_the_pages_the_run_cap_refused_are_counted(self, crawled, monkeypatch, capsys):
        _set(crawled, monkeypatch, openrouter_max_calls_per_run=1)

        _crawl(crawled, monkeypatch, "--llm=true", "--limit=4")

        assert len(crawled["asked"]) == 1
        found = CRAWL_LINE.findall(capsys.readouterr().out)[0]
        assert (found[0], found[5]) == ("1", "3")

    def test_no_call_without_the_option_and_no_line(self, crawled, monkeypatch, capsys):
        _crawl(crawled, monkeypatch, "--llm=false", "--limit=4")

        assert crawled["asked"] == []
        assert "[crawl] llm" not in capsys.readouterr().out

    def test_two_crawls_do_not_add_up(self, crawled, monkeypatch, capsys):
        _crawl(crawled, monkeypatch, "--llm=true", "--limit=1")
        _crawl(crawled, monkeypatch, "--llm=true", "--limit=1")

        assert [f[0] for f in CRAWL_LINE.findall(capsys.readouterr().out)] == ["1", "1"]
