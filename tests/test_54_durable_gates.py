"""Relevance gates are durable: a page the crawl rejected stays rejected.

The crawl applies two gates — the Land's language and, when OpenRouter is
configured, the LLM verdict. Until 2026-10-02 neither left a lasting trace:
the crawl and `land readable` set `relevance = 0` without writing `validllm`,
and the later recalculations (`land consolidate`, `land addterm`,
`land relemm`) rebuilt a lexical score that ignored the language gate. A
rejected page came back above 0 and into every `--minrel=1` export.

Boundaries mocked per testing.md: the fetch (`core.fetch_html`) and the
OpenRouter call (`llm_openrouter.ask_openrouter_yesno`); everything else runs
on a real test database.
"""

import asyncio
from datetime import datetime
from unittest.mock import patch

import pytest

from mwi import llm_openrouter


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture()
def gate_on(fresh_db, monkeypatch):
    """Turn the gate ON everywhere the autouse fixture turned it off."""
    import settings

    from mwi import core
    for obj in (settings, llm_openrouter.settings, core.settings):
        monkeypatch.setattr(obj, 'openrouter_enabled', True, raising=False)
        monkeypatch.setattr(obj, 'openrouter_api_key', 'k', raising=False)
        monkeypatch.setattr(obj, 'openrouter_model', 'm', raising=False)
        monkeypatch.setattr(obj, 'openrouter_max_calls_per_run', 0,
                            raising=False)
        monkeypatch.setattr(obj, 'openrouter_readable_min_chars', 0,
                            raising=False)
    monkeypatch.setattr(llm_openrouter, '_call_count', 0, raising=False)
    return fresh_db


def _land_with_page(fresh_db, name, page_lang='fr', validllm=None,
                    relevance=None):
    m = fresh_db["model"]
    controller = fresh_db["controller"]
    core = fresh_db["core"]
    controller.LandController.create(
        core.Namespace(name=name, desc="d", lang=["fr"]))
    controller.LandController.addterm(
        core.Namespace(land=name, terms="climat"))
    land = m.Land.get(m.Land.name == name)
    domain, _ = m.Domain.get_or_create(name="gate.example")
    expr = m.Expression.create(
        land=land, domain=domain, url="https://gate.example/%s" % name,
        depth=0, title="climat", readable="Le climat change vite. " * 10,
        lang=page_lang, validllm=validllm, relevance=relevance,
        fetched_at=datetime.now(), readable_at=datetime.now())
    return land, expr


class _Fetched:
    status_code = '200'
    html = ("<html lang='fr'><body><p>%s</p></body></html>"
            % ("Le climat change vite. " * 40))
    method_used = 'aiohttp'
    error = None


async def _fake_fetch(url, session=None, **kwargs):
    return _Fetched()


def _update(expr):
    from mwi.readable_pipeline import ExpressionUpdate
    return ExpressionUpdate(
        expression_id=expr.id,
        field_updates={'readable': (expr.readable, "Le climat " * 30)},
        media_additions=[], link_additions=[], update_reason="test")


class TestCrawlRecordsTheVerdict:
    """Point 1 — the crawl gate writes validllm/validmodel, like `land llm validate`."""

    @pytest.mark.parametrize('worker', ['with_media_analysis', 'legacy'])
    @pytest.mark.parametrize('answer', ['oui', 'non'])
    def test_crawl_stores_the_verdict(self, gate_on, worker, answer):
        from mwi import core
        m = gate_on["model"]
        land, expr = _land_with_page(gate_on, "crawl_%s_%s" % (worker, answer))
        func = (core.crawl_expression_with_media_analysis
                if worker == 'with_media_analysis' else core.crawl_expression)

        with patch.object(core, 'fetch_html', _fake_fetch):
            with patch.object(llm_openrouter, 'ask_openrouter_yesno',
                              lambda prompt: answer):
                _run(func(expr, core.get_land_dictionary(land), None))

        fresh = m.Expression.get_by_id(expr.id)
        assert fresh.validllm == answer
        assert fresh.validmodel == 'm'
        assert (fresh.relevance > 0) if answer == 'oui' else (fresh.relevance == 0)

    def test_unreadable_answer_keeps_the_stored_rejection(self, gate_on):
        from mwi import core
        m = gate_on["model"]
        land, expr = _land_with_page(gate_on, "crawl_none", validllm='non')

        with patch.object(core, 'fetch_html', _fake_fetch):
            with patch.object(llm_openrouter, 'ask_openrouter_yesno',
                              lambda prompt: "peut-être"):
                _run(core.crawl_expression_with_media_analysis(
                    expr, core.get_land_dictionary(land), None))

        fresh = m.Expression.get_by_id(expr.id)
        assert fresh.validllm == 'non'
        assert fresh.relevance == 0

    def test_recrawl_with_the_gate_off_keeps_a_stored_rejection(self, fresh_db):
        """The autouse fixture leaves OpenRouter off: the stored 'non' still holds."""
        from mwi import core
        m = fresh_db["model"]
        land, expr = _land_with_page(fresh_db, "crawl_off", validllm='non')

        with patch.object(core, 'fetch_html', _fake_fetch):
            _run(core.crawl_expression_with_media_analysis(
                expr, core.get_land_dictionary(land), None))

        assert m.Expression.get_by_id(expr.id).relevance == 0


class TestReadableRecordsTheVerdict:
    """Point 1 — the gate of `land readable --llm=true` is recorded too."""

    def test_readable_stores_a_rejection(self, gate_on):
        from mwi.readable_pipeline import MercuryReadablePipeline
        m, core = gate_on["model"], gate_on["core"]
        land, expr = _land_with_page(gate_on, "readable_non")
        pipeline = MercuryReadablePipeline(llm_enabled=True)

        with patch.object(llm_openrouter, 'ask_openrouter_yesno',
                          lambda prompt: "non"):
            _run(pipeline._apply_updates(expr, _update(expr),
                                         core.get_land_dictionary(land)))

        fresh = m.Expression.get_by_id(expr.id)
        assert fresh.validllm == 'non'
        assert fresh.validmodel == 'm'
        assert fresh.relevance == 0

    def test_readable_without_the_gate_keeps_a_stored_rejection(self, fresh_db):
        from mwi.readable_pipeline import MercuryReadablePipeline
        m, core = fresh_db["model"], fresh_db["core"]
        land, expr = _land_with_page(fresh_db, "readable_kept",
                                     validllm='non', relevance=0)
        pipeline = MercuryReadablePipeline(llm_enabled=False)

        _run(pipeline._apply_updates(expr, _update(expr),
                                     core.get_land_dictionary(land)))

        assert m.Expression.get_by_id(expr.id).relevance == 0


class TestRecalculationsApplyTheGates:
    """Point 2 — every recalculation re-applies the language gate and the stored verdict."""

    @pytest.mark.parametrize('page_lang,validllm,expect_zero', [
        pytest.param('fr', None, False, id="accepted_page_scores"),
        pytest.param('en', None, True, id="foreign_language_stays_zero"),
        pytest.param('fr', 'non', True, id="llm_rejection_stays_zero"),
        pytest.param('', None, False, id="unknown_language_is_no_rejection"),
    ])
    def test_land_relevance(self, fresh_db, page_lang, validllm, expect_zero):
        m, core = fresh_db["model"], fresh_db["core"]
        land, expr = _land_with_page(
            fresh_db, "lr_%s_%s" % (page_lang or 'x', validllm),
            page_lang=page_lang, validllm=validllm, relevance=0)

        core.land_relevance(land)

        relevance = m.Expression.get_by_id(expr.id).relevance
        assert (relevance == 0) if expect_zero else (relevance > 0)

    def test_addterm_does_not_resurrect_a_foreign_page(self, fresh_db):
        m, core = fresh_db["model"], fresh_db["core"]
        controller = fresh_db["controller"]
        land, expr = _land_with_page(fresh_db, "addterm_en", page_lang='en',
                                     relevance=0)

        controller.LandController.addterm(
            core.Namespace(land=land.name, terms="change"))

        assert m.Expression.get_by_id(expr.id).relevance == 0

    def test_consolidate_applies_the_language_gate(self, fresh_db):
        m, core = fresh_db["model"], fresh_db["core"]
        land, expr = _land_with_page(fresh_db, "conso_en", page_lang='en',
                                     relevance=0)

        _run(core.consolidate_land(land))

        assert m.Expression.get_by_id(expr.id).relevance == 0


class TestLlmValidateAppliesTheLanguageGate:
    """`land llm validate` sends no page that the language gate rejects, as
    the crawl, `land readable --llm=true` and consolidate do: a paid call for
    a page that scores 0 whatever the answer."""

    @staticmethod
    def _validate(fresh_db, land, limit=None):
        """Run `land llm validate` on the land, every answer `oui`; return
        its code and the prompts sent."""
        controller, core = fresh_db["controller"], fresh_db["core"]
        prompts = []

        def answer(prompt):
            prompts.append(prompt)
            return "oui"

        with patch.object(llm_openrouter, 'ask_openrouter_yesno', answer):
            ret = controller.LandController.llm_validate(
                core.Namespace(name=land.name, limit=limit, force=False))
        return ret, prompts

    @pytest.mark.parametrize('page_lang,asked', [
        pytest.param('fr', 1, id="accepted_page_is_asked"),
        pytest.param('en', 0, id="foreign_page_is_not_asked"),
        pytest.param('', 1, id="unknown_language_is_asked"),
    ])
    def test_only_pages_of_the_land_languages_are_sent(self, gate_on,
                                                       page_lang, asked):
        m = gate_on["model"]
        land, expr = _land_with_page(gate_on, "validate_%s" % (page_lang or 'x'),
                                     page_lang=page_lang, relevance=0)

        ret, prompts = self._validate(gate_on, land)

        assert ret == 1
        assert len(prompts) == asked
        assert m.Expression.get_by_id(expr.id).validllm == ('oui' if asked else None)

    def test_summary_counts_the_skipped_pages(self, gate_on, capsys):
        """A skipped page is not silent: the summary line counts it apart."""
        land, _ = _land_with_page(gate_on, "validate_summary", page_lang='en',
                                  relevance=0)
        capsys.readouterr()

        ret, _ = self._validate(gate_on, land)

        assert ret == 1
        assert 'hors langue=1' in capsys.readouterr().out

    def test_limit_counts_the_pages_sent(self, gate_on, capsys):
        """`--limit N` stops once N pages are sent. Applied to the selection,
        it would let the skipped pages, which keep no verdict, take the first
        N places at every run, and the pages of the land would never be sent."""
        m = gate_on["model"]
        land, foreign = _land_with_page(gate_on, "validate_limit",
                                        page_lang='en', relevance=0)
        first, second = [m.Expression.create(
            land=land, domain=foreign.domain,
            url="https://gate.example/validate_limit/%d" % n, depth=0,
            title="climat", readable=foreign.readable, lang='fr',
            fetched_at=datetime.now(), readable_at=datetime.now())
            for n in (1, 2)]
        capsys.readouterr()

        ret, prompts = self._validate(gate_on, land, limit=1)

        assert ret == 1
        assert len(prompts) == 1
        assert [m.Expression.get_by_id(e.id).validllm
                for e in (foreign, first, second)] == [None, 'oui', None]
        assert 'hors langue=1' in capsys.readouterr().out
