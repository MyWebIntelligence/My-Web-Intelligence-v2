"""Vectors under a budget, pairs of one run, no invented relation (C4h).

`embedding generate --limit` bounds the pages split, never the texts sent: a first lot
of ten pages paid for the whole land. `--maxtexts` bounds what is sent. A computation
replaces the pairs of its land for its method, all of them, and refuses to compare
vectors of two models or to store relations that no model gave.
"""

import re
import sys
from datetime import datetime
from types import SimpleNamespace

import pytest

SENT = re.compile(r"^\[embedding generate\] (\d+) texts sent, (\d+) paragraphs without a "
                  r"vector$", re.MULTILINE)


def _text(topic):
    return ("Un paragraphe entier consacre au sujet %s, assez long. " % topic) * 5


@pytest.fixture
def bench(fresh_db, monkeypatch):
    """The engine with the local provider, and the texts it is asked for."""
    import settings
    from mwi import embedding_pipeline, semantic_pipeline
    monkeypatch.setattr(settings, "embed_provider", "fake")
    monkeypatch.setattr(settings, "embed_model_name", "model-a")
    monkeypatch.setattr(settings, "similarity_backend", "bruteforce")
    monkeypatch.setattr(semantic_pipeline, "_nli_predictor", None)
    sent = []
    real = embedding_pipeline._embed_texts

    def spy(texts):
        sent.extend(texts)
        return real(texts)

    monkeypatch.setattr(embedding_pipeline, "_embed_texts", spy)
    return dict(fresh_db, settings=settings, sent=sent, semantic=semantic_pipeline)


def _land(env, name, texts, relevance=1):
    m, core = env["model"], env["core"]
    env["controller"].LandController.create(
        core.Namespace(name=name, desc="d", lang=["fr"]))
    land = m.Land.get(m.Land.name == name)
    domain, _ = m.Domain.get_or_create(name="similar.example")
    for i, text in enumerate(texts):
        m.Expression.create(
            land=land, domain=domain, url="https://similar.example/%s/%d" % (name, i),
            readable=text, relevance=relevance if isinstance(relevance, int) else relevance[i],
            fetched_at=datetime.now(), readable_at=datetime.now())
    return land


def _run(env, verb, **args):
    return getattr(env["controller"].EmbeddingController, verb)(env["core"].Namespace(**args))


def _pairs(env):
    s = env["model"].ParagraphSimilarity
    return sorted((p.source_paragraph_id, p.target_paragraph_id, p.method, p.score)
                  for p in s.select())


class TestBudget:

    def test_no_more_texts_are_sent_than_granted_and_the_rest_follows(self, bench, capsys):
        _land(bench, "budget", [_text("a"), _text("b"), _text("a"), _text("c")])

        assert _run(bench, "generate", name="budget", maxtexts=1) == 1
        assert len(bench["sent"]) == 1
        # Two pages carry the text sent: both have their vector, for one text paid.
        assert SENT.findall(capsys.readouterr().out) == [("1", "2")]

        assert _run(bench, "generate", name="budget", maxtexts=5) == 1
        assert len(bench["sent"]) == 3
        assert SENT.findall(capsys.readouterr().out) == [("2", "0")]

    def test_the_budget_crosses_the_batches(self, bench, monkeypatch):
        monkeypatch.setattr(bench["settings"], "embed_batch_size", 2)
        _land(bench, "batches", [_text(t) for t in "abcdef"])
        _run(bench, "generate", name="batches", maxtexts=3)
        assert len(bench["sent"]) == 3

    def test_without_a_budget_every_text_is_sent(self, bench, capsys):
        _land(bench, "all", [_text("a"), _text("b")])
        _run(bench, "generate", name="all")
        assert len(bench["sent"]) == 2
        assert SENT.findall(capsys.readouterr().out) == [("2", "0")]

    @pytest.mark.parametrize("budget", ["0", "-1", "dix"])
    def test_a_value_that_is_no_budget_is_refused(self, bench, budget, capsys):
        """Never read as an absent option, which sends everything."""
        _land(bench, "wrong", [_text("a")])
        assert _run(bench, "generate", name="wrong", maxtexts=budget) == 0
        assert bench["sent"] == []
        assert "--maxtexts" in capsys.readouterr().out

    def test_an_unknown_provider_invents_no_vector(self, bench, monkeypatch, capsys):
        monkeypatch.setattr(bench["settings"], "embed_provider", "mistrall")
        _land(bench, "unknown", [_text("a")])
        assert _run(bench, "check") == 0
        assert "mistrall" in capsys.readouterr().out
        assert _run(bench, "generate", name="unknown") == 0
        assert "mistrall" in capsys.readouterr().out
        assert bench["model"].ParagraphEmbedding.select().count() == 0


class TestOneRun:

    def test_a_second_run_replaces_the_pairs_of_the_first(self, bench):
        """With --minrel, the pairs of the pages left out stayed, under the former
        threshold: the land held the pairs of two runs under one method."""
        _land(bench, "runs", [_text("a"), _text("b"), _text("c")], relevance=[0, 0, 1])
        _run(bench, "generate", name="runs")
        _run(bench, "similarity", name="runs", method="cosine", threshold=0.1)
        assert len(_pairs(bench)) == 3
        _run(bench, "similarity", name="runs", method="cosine", threshold=0.1, minrel=1)
        assert _pairs(bench) == []

    def test_the_pairs_of_another_land_stay(self, bench):
        for name in ("mine", "theirs"):
            _land(bench, name, [_text("a"), _text("b")])
            _run(bench, "generate", name=name)
            _run(bench, "similarity", name=name, method="cosine", threshold=0.1)
        before = _pairs(bench)
        assert len(before) == 2
        _run(bench, "similarity", name="mine", method="cosine", threshold=1.0)
        assert _pairs(bench) == before[1:]

    @pytest.mark.parametrize("method", ["cosine", "cosine_lsh", "nli"])
    def test_vectors_of_two_models_are_not_compared(self, bench, monkeypatch, method, capsys):
        land = _land(bench, "models", [_text("a"), _text("b")])
        _run(bench, "generate", name="models", maxtexts=1)
        _run(bench, "similarity", name="models", method="cosine", threshold=0.1)
        monkeypatch.setattr(bench["settings"], "embed_model_name", "model-b")
        _run(bench, "generate", name="models")
        capsys.readouterr()
        assert _run(bench, "similarity", name="models", method=method, threshold=0.1) == 0
        assert "model-a, model-b" in capsys.readouterr().out
        assert land.name == "models" and _pairs(bench) == []


class TestNliWithoutAModel:

    def test_no_relation_is_invented_and_the_former_ones_stay(self, bench, monkeypatch, capsys):
        """Without a library, every pair was stored as neutral over the real relations."""
        _land(bench, "nli", [_text("a"), _text("b")])
        _run(bench, "generate", name="nli")
        semantic = bench["semantic"]
        monkeypatch.setattr(semantic, "_get_nli_predictor",
                            lambda: lambda pairs: [(1, 0.9) for _ in pairs])
        monkeypatch.setattr(semantic, "_nli_backend", "transformers")
        assert _run(bench, "similarity", name="nli", method="nli") == 1
        before = _pairs(bench)
        assert [p[2:] for p in before] == [("nli", 1.0)]

        monkeypatch.setattr(semantic, "_nli_backend", "fallback")
        assert _run(bench, "similarity", name="nli", method="nli") == 0
        assert _pairs(bench) == before
        assert "[embedding similarity] no NLI model" in capsys.readouterr().out


MDEBERTA = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"
DISTILBERT = "typeform/distilbert-base-uncased-mnli"


class TestRevisionOfTheRelationModel:
    """The weights are those of one commit of the model's repository: whoever
    publishes there cannot change the relations of a corpus."""

    @pytest.fixture
    def loaded(self, bench, monkeypatch):
        """(what was loaded, name, revision) for each load, by stand-ins of
        the two libraries: no weight is downloaded."""
        calls = []

        def loader(kind):
            def from_pretrained(name, revision=None, **_):
                calls.append((kind, name, revision))
                if kind == "model":
                    raise OSError("no network in the tests")
            return SimpleNamespace(from_pretrained=from_pretrained)

        def cross_encoder(name, num_labels=None, revision=None):
            calls.append(("cross-encoder", name, revision))
            return SimpleNamespace()

        quiet = SimpleNamespace(set_verbosity_error=lambda: None)
        monkeypatch.setitem(sys.modules, "sentence_transformers",
                            SimpleNamespace(CrossEncoder=cross_encoder))
        monkeypatch.setitem(sys.modules, "transformers", SimpleNamespace(
            AutoTokenizer=loader("tokenizer"), AutoModelForSequenceClassification=loader("model")))
        monkeypatch.setitem(sys.modules, "transformers.utils", SimpleNamespace(logging=quiet))
        monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "sentencepiece", SimpleNamespace())
        monkeypatch.setattr(bench["semantic"], "_nli_backend", "")
        monkeypatch.delattr(bench["settings"], "nli_model_revisions", raising=False)
        return dict(bench, calls=calls)

    def _load(self, env, monkeypatch, name, backend):
        monkeypatch.setattr(env["settings"], "nli_model_name", name)
        monkeypatch.setattr(env["settings"], "nli_backend_preference", backend)
        env["semantic"]._get_nli_predictor()
        return env["calls"]

    @pytest.mark.parametrize("name", [MDEBERTA, DISTILBERT])
    def test_both_libraries_load_the_fixed_commit(self, loaded, monkeypatch, name):
        crossed = list(self._load(loaded, monkeypatch, name, "crossencoder"))
        loaded["calls"].clear()
        monkeypatch.setattr(loaded["semantic"], "_nli_predictor", None)
        plain = self._load(loaded, monkeypatch, name, "transformers")

        assert [call[:2] for call in crossed] == [("cross-encoder", name)]
        assert [call[:2] for call in plain] == [("tokenizer", name), ("model", name)]
        revisions = {call[2] for call in crossed + plain}
        assert len(revisions) == 1
        assert re.fullmatch(r"[0-9a-f]{40}", revisions.pop() or "")

    def test_the_fallback_model_is_fixed_too(self, loaded, monkeypatch):
        """Without sentencepiece another model is loaded: at its own commit."""
        monkeypatch.setitem(sys.modules, "sentencepiece", None)
        monkeypatch.setattr(loaded["settings"], "nli_fallback_model_name", DISTILBERT)

        calls = self._load(loaded, monkeypatch, MDEBERTA, "transformers")

        assert {call[1] for call in calls} == {DISTILBERT}
        assert all(re.fullmatch(r"[0-9a-f]{40}", call[2] or "") for call in calls)

    def test_another_model_takes_the_commit_of_the_settings(self, loaded, monkeypatch, capsys):
        monkeypatch.setattr(loaded["settings"], "nli_model_revisions", {"me/mine": "f" * 40},
                            raising=False)

        assert self._load(loaded, monkeypatch, "me/mine", "crossencoder") == [
            ("cross-encoder", "me/mine", "f" * 40)]
        assert "nli_model_revisions" not in capsys.readouterr().out

    def test_a_model_without_a_commit_is_loaded_and_said(self, loaded, monkeypatch, capsys):
        assert self._load(loaded, monkeypatch, "me/mine", "crossencoder") == [
            ("cross-encoder", "me/mine", None)]
        assert "settings.nli_model_revisions" in capsys.readouterr().out


class TestErrorOfTheRelationModel:

    def test_the_credentials_of_an_address_are_masked(self, bench, monkeypatch, capsys):
        def refused(*args, **kwargs):
            raise OSError("403 for url: https://me:hidden1@hub.test/m?token=hidden2")

        loader = SimpleNamespace(from_pretrained=refused)
        for name, module in {
                "sentence_transformers": SimpleNamespace(CrossEncoder=refused),
                "transformers": SimpleNamespace(
                    AutoTokenizer=loader, AutoModelForSequenceClassification=loader),
                "transformers.utils": SimpleNamespace(logging=None),
                "torch": SimpleNamespace(), "sentencepiece": SimpleNamespace()}.items():
            monkeypatch.setitem(sys.modules, name, module)
        monkeypatch.setattr(bench["semantic"], "_nli_predictor", None)
        monkeypatch.setattr(bench["settings"], "nli_backend_preference", "auto", raising=False)

        bench["semantic"]._get_nli_predictor()

        shown = capsys.readouterr().out
        assert shown.count("https://***@hub.test/m?token=***") == 2
        assert "hidden" not in shown
