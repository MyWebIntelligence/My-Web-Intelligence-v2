"""Vectors under a budget, pairs of one run, no invented relation (C4h).

`embedding generate --limit` bounds the pages split, never the texts sent: a first lot
of ten pages paid for the whole land. `--maxtexts` bounds what is sent. A computation
replaces the pairs of its land for its method, all of them, and refuses to compare
vectors of two models or to store relations that no model gave.
"""

import re
from datetime import datetime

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
        with pytest.raises(ValueError, match="mistrall"):
            _run(bench, "generate", name="unknown")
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
