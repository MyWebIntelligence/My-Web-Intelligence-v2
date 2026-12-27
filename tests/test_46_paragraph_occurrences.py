"""A11 - one paragraph OCCURRENCE per page (D-1), verbatim pairs marked (D-2).

`Paragraph.text_hash` was globally UNIQUE and `generate_embeddings_for_paragraphs`
did `get_or_create(text_hash=...)`. The first page to be vectorised anywhere in
the database owned that text for good:

- the same paragraph on two pages of one land produced ONE row, so the pair was
  invisible to `embedding similarity` and `pseudolinks` came out empty;
- across lands it was worse: generating land B returned (0, 0) because land A
  already owned the text, and `embedding reset A` moved the occurrence into B.
  Results depended on the ORDER in which lands had been processed -- the exact
  opposite of a reproducible tool;
- `--minrel` was evaluated on the OWNING page, so a relevance-0 page crawled
  first "stole" the paragraph from a relevant one;
- verbatim circulation (a press release reprinted word for word) was the one
  thing the tool could not see, while an edited reprint was linked.

D-1: the logical key becomes `(expression, text_hash)`. The vector is still
computed once per `(text_hash, model_name)` -- occurrences share the embedding
COST, not the row.

D-2: two pages carrying the identical paragraph are NOT dropped from the
similarity output; they are written under a distinct method, `verbatim`, so the
researcher chooses at analysis time between verbatim circulation and semantic
proximity. Folding them into `cosine` would drown real proximities: one
"Subscribe to our newsletter" block repeated over n pages yields C(n,2) pairs
at 1.0.
"""

import hashlib
import importlib.util
import os
from datetime import datetime

import peewee
import pytest


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _fake_provider(monkeypatch):
    import settings
    from mwi import embedding_pipeline
    monkeypatch.setattr(settings, "embed_provider", "fake")
    monkeypatch.setattr(embedding_pipeline, "settings", settings)
    return embedding_pipeline


def _land_with_pages(fresh_db, name, texts, relevance=1):
    """One land, one expression per text in `texts`."""
    m = fresh_db["model"]
    controller = fresh_db["controller"]
    core = fresh_db["core"]
    controller.LandController.create(
        core.Namespace(name=name, desc="d", lang=["fr"]))
    land = m.Land.get(m.Land.name == name)
    domain, _ = m.Domain.get_or_create(name="para.example")
    made = []
    for i, text in enumerate(texts):
        made.append(m.Expression.create(
            land=land, domain=domain,
            url="https://para.example/%s/%d" % (name, i),
            readable=text, relevance=relevance,
            fetched_at=datetime.now(), readable_at=datetime.now()))
    return land, made


SHARED = "Un paragraphe rigoureusement identique repris mot pour mot. " * 4
OTHER = "Un paragraphe tout a fait different, sur un autre sujet entier. " * 4
NEAR = SHARED + "Avec une phrase de plus a la fin du bloc de texte. "


def _paras(m, land):
    return list(m.Paragraph.select().join(m.Expression)
                .where(m.Expression.land == land))


class TestOccurrencePerPage:

    def test_same_text_on_two_pages_makes_two_occurrences(self, fresh_db,
                                                          monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "occ_two", [SHARED, SHARED])

        created, embedded = pipeline.generate_embeddings_for_paragraphs(land)

        paras = _paras(m, land)
        assert len(paras) == 2
        assert len({p.text_hash for p in paras}) == 1
        assert len({p.expression_id for p in paras}) == 2
        assert created == 2 and embedded == 2

        vectors = [m.ParagraphEmbedding.get(
            m.ParagraphEmbedding.paragraph == p.id).embedding for p in paras]
        assert vectors[0] == vectors[1]

    def test_repeated_paragraph_inside_one_page_stays_one_row(self, fresh_db,
                                                              monkeypatch):
        """The key is (expression, text_hash): a page repeating itself is one row."""
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "occ_self",
                                   [SHARED + "\n\n" + SHARED])

        pipeline.generate_embeddings_for_paragraphs(land)

        assert len(_paras(m, land)) == 1

    def test_two_lands_are_independent(self, fresh_db, monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land_a, _ = _land_with_pages(fresh_db, "occ_a", [SHARED])
        land_b, _ = _land_with_pages(fresh_db, "occ_b", [SHARED])

        assert pipeline.generate_embeddings_for_paragraphs(land_a) == (1, 1)
        assert pipeline.generate_embeddings_for_paragraphs(land_b) == (1, 1)
        assert len(_paras(m, land_a)) == 1
        assert len(_paras(m, land_b)) == 1

    def test_rerun_creates_nothing(self, fresh_db, monkeypatch):
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "occ_rerun", [SHARED, OTHER])

        pipeline.generate_embeddings_for_paragraphs(land)

        assert pipeline.generate_embeddings_for_paragraphs(land) == (0, 0)

    def test_deleting_one_page_leaves_the_other_intact(self, fresh_db,
                                                       monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, made = _land_with_pages(fresh_db, "occ_del", [SHARED, SHARED])
        pipeline.generate_embeddings_for_paragraphs(land)

        made[0].delete_instance(recursive=True)

        survivors = _paras(m, land)
        assert len(survivors) == 1
        assert m.ParagraphEmbedding.get_or_none(
            m.ParagraphEmbedding.paragraph == survivors[0].id) is not None

    def test_reset_of_one_land_does_not_touch_the_other(self, fresh_db,
                                                        monkeypatch):
        m = fresh_db["model"]
        controller, core = fresh_db["controller"], fresh_db["core"]
        pipeline = _fake_provider(monkeypatch)
        land_a, _ = _land_with_pages(fresh_db, "occ_reset_a", [SHARED])
        land_b, _ = _land_with_pages(fresh_db, "occ_reset_b", [SHARED])
        pipeline.generate_embeddings_for_paragraphs(land_a)
        pipeline.generate_embeddings_for_paragraphs(land_b)

        controller.EmbeddingController.reset(
            core.Namespace(name="occ_reset_a", force=True))

        assert len(_paras(m, land_a)) == 0
        assert len(_paras(m, land_b)) == 1


class TestVectorIsComputedOncePerText:

    def test_provider_is_called_once_per_distinct_text(self, fresh_db,
                                                       monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        seen = []
        real = pipeline._embed_texts

        def spy(texts, *args, **kwargs):
            seen.append(list(texts))
            return real(texts)

        monkeypatch.setattr(pipeline, "_embed_texts", spy)

        land_a, _ = _land_with_pages(fresh_db, "vec_a", [SHARED, SHARED])
        pipeline.generate_embeddings_for_paragraphs(land_a)

        assert sum(len(b) for b in seen) == 1, (
            "two occurrences of one text must cost one provider call")

        seen.clear()
        land_b, _ = _land_with_pages(fresh_db, "vec_b", [SHARED])
        created, embedded = pipeline.generate_embeddings_for_paragraphs(land_b)

        assert (created, embedded) == (1, 1)
        assert sum(len(b) for b in seen) == 0, (
            "the vector is reused across lands, the row is not")
        assert m.ParagraphEmbedding.select().count() == 3

    def test_a_vector_from_another_model_is_not_reused(self, fresh_db,
                                                       monkeypatch):
        import settings
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land_a, _ = _land_with_pages(fresh_db, "vec_model_a", [SHARED])
        pipeline.generate_embeddings_for_paragraphs(land_a)

        monkeypatch.setattr(settings, "embed_model_name", "another-model")
        seen = []
        real = pipeline._embed_texts

        def spy(texts, *args, **kwargs):
            seen.append(list(texts))
            return real(texts)

        monkeypatch.setattr(pipeline, "_embed_texts", spy)
        land_b, _ = _land_with_pages(fresh_db, "vec_model_b", [SHARED])
        pipeline.generate_embeddings_for_paragraphs(land_b)

        assert sum(len(b) for b in seen) == 1
        models = [e.model_name for e in m.ParagraphEmbedding.select()]
        assert len(models) == 2 and len(set(models)) == 2

    def test_provider_returning_fewer_vectors_does_not_raise(self, fresh_db,
                                                             monkeypatch):
        pipeline = _fake_provider(monkeypatch)
        monkeypatch.setattr(pipeline, "_embed_texts",
                            lambda texts, *a, **k: [])
        land, _ = _land_with_pages(fresh_db, "vec_empty", [SHARED, OTHER])

        created, embedded = pipeline.generate_embeddings_for_paragraphs(land)

        assert created == 2
        assert embedded == 0

    def test_a_silent_provider_ends_the_command_with_its_reason(
            self, fresh_db, monkeypatch, capsys):
        import requests
        import settings
        from argparse import Namespace
        m, pipeline = fresh_db["model"], _fake_provider(monkeypatch)
        controller = fresh_db["controller"]
        monkeypatch.setattr(settings, "embed_batch_size", 1)
        land, _ = _land_with_pages(fresh_db, "vec_silent", [SHARED, OTHER])
        real, calls = pipeline._embed_texts, []

        def silent_the_second_time(texts):
            calls.append(texts)
            if len(calls) == 2:
                raise requests.exceptions.ReadTimeout("http://u:secret@host/ timed out")
            return real(texts)

        monkeypatch.setattr(pipeline, "_embed_texts", silent_the_second_time)
        args = Namespace(name="vec_silent", limit=None, maxtexts=None)

        assert controller.EmbeddingController.generate(args) == 0
        out = capsys.readouterr().out
        assert "timed out" in out and "run the command again" in out
        assert "secret" not in out
        assert m.ParagraphEmbedding.select().count() == 1

        assert controller.EmbeddingController.generate(args) == 1
        assert m.ParagraphEmbedding.select().count() == 2
        assert len(calls) == 3

    @pytest.mark.parametrize("configured, expected", [(None, 120), (45, 45)])
    @pytest.mark.parametrize("provider", [
        "http", "openai", "mistral", "gemini", "huggingface", "ollama"])
    def test_the_provider_has_its_own_delay(self, monkeypatch, provider,
                                            configured, expected):
        """Not the delay of a page being crawled: a model takes longer to load."""
        import requests
        import settings
        from mwi import embedding_pipeline as pipeline
        monkeypatch.setattr(settings, "embed_provider", provider)
        monkeypatch.setattr(settings, "embed_api_url", "http://host/", raising=False)
        monkeypatch.setattr(settings, "default_timeout", 10)
        monkeypatch.delattr(settings, "embed_timeout", raising=False)
        if configured is not None:
            monkeypatch.setattr(settings, "embed_timeout", configured, raising=False)
        given = []

        def send(self, request, **kwargs):
            given.append(kwargs["timeout"])
            raise requests.exceptions.ConnectionError("stop here")

        monkeypatch.setattr(requests.Session, "send", send)

        with pytest.raises(requests.exceptions.ConnectionError):
            pipeline._embed_texts(["text"])
        assert given == [expected]


class TestAnswerOfTheProvider:
    """A vector goes to its own text, or nowhere: a wrong one is never seen again."""

    #: As a paragraph keeps them.
    ONE, TWO = SHARED.strip(), OTHER.strip()

    @staticmethod
    def _answers(monkeypatch, *answers, provider="http"):
        """The provider gives these answers, one a call; return the texts it was sent."""
        import requests
        import settings
        pipeline = _fake_provider(monkeypatch)
        monkeypatch.setattr(settings, "embed_provider", provider)
        monkeypatch.setattr(settings, "embed_api_url", "http://host/", raising=False)
        monkeypatch.setattr(settings, "embed_http_headers", {}, raising=False)
        sent, left = [], list(answers)

        def post(url, json, **kwargs):
            sent.append(json["input"])
            answer = requests.Response()
            answer.status_code = 200
            answer.json = lambda: {"data": left.pop(0)}
            return answer

        monkeypatch.setattr(requests, "post", post)
        return pipeline, sent

    @staticmethod
    def _stored(m):
        return {row.paragraph.text: row.embedding for row in m.ParagraphEmbedding.select()}

    @pytest.mark.parametrize("provider", ["http", "openai", "mistral"])
    def test_the_numbers_of_the_answer_give_the_order(self, monkeypatch, provider):
        pipeline, _ = self._answers(monkeypatch, [
            {"index": 2, "embedding": [0, 2]}, {"index": 0, "embedding": [1, 0]}],
            provider=provider)
        assert pipeline._embed_texts(["a", "b", "c"]) == [[1, 0], [], [0, 2]]

    def test_an_answer_without_numbers_keeps_its_order(self, monkeypatch):
        pipeline, _ = self._answers(monkeypatch, [{"embedding": [1, 0]}, {"embedding": [0, 1]}])
        assert pipeline._embed_texts(["a", "b"]) == [[1, 0], [0, 1]]

    @pytest.mark.parametrize("numbers", [
        (0, 0), (1, 2), (-1, 0), (0, None), (False, True), ("0", "1"), (None,), (0, 1, 2),
        ([0], [1]), ({}, {}), (None, None, None)])
    def test_an_answer_that_does_not_tell_whose_they_are_is_refused(
            self, fresh_db, monkeypatch, capsys, numbers):
        """Two texts are sent. A vector given to the wrong one looks like a good one."""
        from argparse import Namespace
        m = fresh_db["model"]
        self._answers(monkeypatch, [{"index": n, "embedding": [1, 0]} for n in numbers])
        _land_with_pages(fresh_db, "vec_whose", [SHARED, OTHER])
        args = Namespace(name="vec_whose", limit=None, maxtexts=None)
        assert fresh_db["controller"].EmbeddingController.generate(args) == 0
        said = capsys.readouterr().out
        assert "%d vectors for 2 texts" % len(numbers) in said
        assert "gave no" not in said
        assert m.ParagraphEmbedding.select().count() == 0

    @pytest.mark.parametrize("provider, answer", [
        ("huggingface", [1.0, 0.0]),
        ("huggingface", [[1.0, 0.0]]),
        ("huggingface", [[[1.0, 0.0]], [[0.0, 1.0]]]),
        ("huggingface", [[], [[0.0, 1.0]]]),
        ("huggingface", {"error": "loading"}),
        ("huggingface", [[1.0, None], [0.0, 1.0]]),
        ("gemini", {"embeddings": [{"values": [1.0, 0.0]}]}),
        ("gemini", {"embeddings": [None, None]}),
        ("gemini", {"embeddings": None}),
        ("gemini", {}),
        ("http", [[1.0, 0.0], [0.0, 1.0]]),
        ("http", {"data": []}),
        ("http", {"data": [{"embedding": [None, 1.0]}, {"embedding": [1.0, 1.0]}]}),
        ("openai", {"error": {"message": "overloaded"}}),
        ("openai", {"data": None}),
        ("openai", {"data": [{"embedding": [[1.0]]}, {"embedding": [[1.0]]}]}),
        ("mistral", {"data": ["a", "b"]}),
        ("huggingface", 3),
        ("http", {"data": [{"embedding": [float("nan"), 1.0]}, {"embedding": [1.0, 1.0]}]}),
        ("http", {"data": [{"embedding": [10 ** 400, 1.0]}, {"embedding": [1.0, 1.0]}]}),
        ("ollama", {"error": "model not found"}),
        ("ollama", 3),
        ("ollama", [])])
    def test_an_answer_that_cannot_be_used_ends_the_command(
            self, fresh_db, monkeypatch, capsys, provider, answer):
        """Two texts are sent. Neither a Python trace, nor a success without a vector."""
        import requests
        from argparse import Namespace
        m = fresh_db["model"]
        self._answers(monkeypatch, provider=provider)
        given = requests.Response()
        given.status_code = 200
        given.json = lambda: answer
        monkeypatch.setattr(requests, "post", lambda *a, **k: given)
        monkeypatch.setattr(requests.Session, "post", lambda *a, **k: given)
        _land_with_pages(fresh_db, "vec_count", [SHARED, OTHER])
        args = Namespace(name="vec_count", limit=None, maxtexts=None)
        assert fresh_db["controller"].EmbeddingController.generate(args) == 0
        assert "stopped at the provider" in capsys.readouterr().out
        assert m.ParagraphEmbedding.select().count() == 0

    @pytest.mark.parametrize("answer, texts", [
        ([1.0, 0.0], ["a"]), ([[1.0, 0.0]], ["a"]), ([[1.0, 0.0], [0.0, 1.0]], ["a", "b"])])
    def test_the_shapes_of_huggingface_that_are_kept(self, monkeypatch, answer, texts):
        import requests
        pipeline, _ = self._answers(monkeypatch, provider="huggingface")
        given = requests.Response()
        given.status_code = 200
        given.json = lambda: answer
        monkeypatch.setattr(requests, "post", lambda *a, **k: given)
        assert pipeline._embed_texts(texts) == [[1.0, 0.0], [0.0, 1.0]][:len(texts)]

    @pytest.mark.parametrize("provider, answers, kept", [
        ("gemini", [{"embeddings": [{"values": [1.0]}, {"values": None}]}], [[1.0], []]),
        ("gemini", [{"embeddings": [{}, {"values": [1.0]}]}], [[], [1.0]]),
        ("huggingface", [[[1.0], None]], [[1.0], []]),
        ("ollama", [{"embedding": [1.0]}, {"embedding": None}], [[1.0], []])])
    def test_a_vector_that_is_missing_takes_no_other_away(
            self, monkeypatch, provider, answers, kept):
        import requests
        pipeline, _ = self._answers(monkeypatch, provider=provider)
        left = list(answers)

        def post(*_args, **_options):
            given = requests.Response()
            given.status_code = 200
            answer = left.pop(0)
            given.json = lambda: answer
            return given

        monkeypatch.setattr(requests, "post", post)
        monkeypatch.setattr(requests.Session, "post", post)
        assert pipeline._embed_texts(["a", "b"]) == kept

    @pytest.mark.parametrize("provider, name", [
        ("openai", "openai"), ("mistral", "mistral"), ("gemini", "gemini"), ("huggingface", "hf")])
    def test_a_key_that_cannot_be_sent_is_not_shown(
            self, fresh_db, monkeypatch, capsys, provider, name):
        """Copied with its end of line: `requests` refuses it, and quotes it."""
        from argparse import Namespace
        _fake_provider(monkeypatch)
        monkeypatch.setattr("settings.embed_provider", provider)
        monkeypatch.setattr("settings.embed_%s_api_key" % name, "s3cret-abcdef-123\n")
        _land_with_pages(fresh_db, "vec_key", [SHARED])
        args = Namespace(name="vec_key", limit=None, maxtexts=None)
        assert fresh_db["controller"].EmbeddingController.generate(args) == 0
        said = capsys.readouterr().out
        assert "header value" in said and "s3cret" not in said

    @pytest.mark.parametrize("name, value", [
        ("embed_http_headers", "{"), ("embed_api_url", ""), ("embed_provider", "opnai")])
    def test_a_setting_that_cannot_be_used_ends_the_command_with_its_reason(
            self, fresh_db, monkeypatch, capsys, name, value):
        from argparse import Namespace
        self._answers(monkeypatch)
        monkeypatch.setattr("settings." + name, value)
        _land_with_pages(fresh_db, "vec_setting", [SHARED])
        args = Namespace(name="vec_setting", limit=None, maxtexts=None)
        assert fresh_db["controller"].EmbeddingController.generate(args) == 0
        said = capsys.readouterr().out
        assert "stopped by a setting" in said
        assert (value if name == "embed_provider" else name) in said

    @pytest.mark.parametrize("nothing", [[], None])
    def test_an_empty_vector_is_not_kept_and_is_asked_again(self, fresh_db, monkeypatch,
                                                            nothing):
        m = fresh_db["model"]
        pipeline, sent = self._answers(
            monkeypatch,
            [{"index": 0, "embedding": nothing}, {"index": 1, "embedding": [0, 1]}],
            [{"index": 0, "embedding": [1, 0]}])
        land, _ = _land_with_pages(fresh_db, "vec_hole", [self.ONE, self.TWO])

        assert pipeline.generate_embeddings_for_paragraphs(land) == (2, 1)
        assert self._stored(m) == {self.TWO: "[0, 1]"}
        assert pipeline.generate_embeddings_for_paragraphs(land) == (0, 1)
        assert self._stored(m) == {self.ONE: "[1, 0]", self.TWO: "[0, 1]"}
        assert sent == [[self.ONE, self.TWO], [self.ONE]]

    def test_an_empty_vector_kept_before_is_not_copied(self, fresh_db, monkeypatch):
        m = fresh_db["model"]
        pipeline, sent = self._answers(
            monkeypatch, [{"index": 0, "embedding": []}], [{"index": 0, "embedding": [1, 0]}])
        land_a, _ = _land_with_pages(fresh_db, "vec_old", [self.ONE])
        assert pipeline.generate_embeddings_for_paragraphs(land_a) == (1, 0)
        m.ParagraphEmbedding.create(paragraph=m.Paragraph.get(), embedding="[]", norm=1.0,
                                    model_name=pipeline.settings.embed_model_name)
        land_b, _ = _land_with_pages(fresh_db, "vec_new", [self.ONE])

        assert pipeline.generate_embeddings_for_paragraphs(land_b) == (1, 1)
        assert sent == [[self.ONE], [self.ONE]]

    def test_an_empty_vector_kept_before_gives_way_to_the_true_one(self, fresh_db, monkeypatch):
        m = fresh_db["model"]
        pipeline, sent = self._answers(
            monkeypatch, *[[{"index": 0, "embedding": []}]] * 2,
            [{"index": 0, "embedding": [1, 0]}])
        land, _ = _land_with_pages(fresh_db, "vec_mended", [SHARED])
        assert pipeline.generate_embeddings_for_paragraphs(land) == (1, 0)
        m.ParagraphEmbedding.create(paragraph=m.Paragraph.get(), embedding="[]", norm=1.0,
                                    model_name=pipeline.settings.embed_model_name)

        assert pipeline.generate_embeddings_for_paragraphs(land) == (0, 0)
        assert self._stored(m) == {self.ONE: "[]"}
        assert pipeline.generate_embeddings_for_paragraphs(land) == (0, 1)
        assert self._stored(m) == {self.ONE: "[1, 0]"}
        assert sent == [[self.ONE]] * 3

    def test_a_passage_deleted_meanwhile_loses_no_other(self, fresh_db, monkeypatch):
        """The provider takes minutes: a page may go while it answers."""
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "vec_gone", [self.ONE, self.TWO])
        real = pipeline._embed_texts

        def deleted_meanwhile(texts):
            m.Paragraph.delete().where(m.Paragraph.text == self.ONE).execute()
            return real(texts)

        monkeypatch.setattr(pipeline, "_embed_texts", deleted_meanwhile)
        assert pipeline.generate_embeddings_for_paragraphs(land) == (2, 1)
        assert list(self._stored(m)) == [self.TWO]

    @pytest.mark.parametrize("written", [
        '{"Authorization": "Bearer s3cret"', '["s3cret"]', 3,
        {"Authorization": "Bearer s3cret\r"}, {"Authorization": " s3cret"},
        {"Authorization": "Bearer s3cret\u2026"}, {"X-Key": ["s3cret"]}, {"X-Key": 3},
        {"X-\u00e9": "s3cret"}])
    def test_headers_that_cannot_be_read_stop_the_command(self, monkeypatch, written):
        """Sent without them, the request is refused for another reason than the true one."""
        pipeline, sent = self._answers(monkeypatch, [])
        monkeypatch.setattr(pipeline.settings, "embed_http_headers", written)
        with pytest.raises(pipeline.Misconfigured, match="embed_http_headers") as told:
            pipeline._embed_texts(["a"])
        assert "s3cret" not in str(told.value)
        assert sent == []

    @pytest.mark.parametrize("written, expected", [
        (None, {}), ("", {}), ({}, {}),
        ('{"X-Key": "k"}', {"X-Key": "k"}), ({"X-Key": "k"}, {"X-Key": "k"}),
        ({"X-Key": "\u00e9"}, {"X-Key": "\u00e9"}), ('{"Accept": null}', {"Accept": None})])
    def test_headers_that_can_be_read_are_sent(self, monkeypatch, written, expected):
        import requests
        pipeline, _ = self._answers(monkeypatch, [{"embedding": [1]}])
        given, post = [], requests.post

        def noted(url, headers, **kwargs):
            given.append(headers)
            return post(url, **kwargs)

        monkeypatch.setattr(requests, "post", noted)
        monkeypatch.setattr(pipeline.settings, "embed_http_headers", written)
        assert pipeline._embed_texts(["a"]) == [[1]]
        assert given == [expected]


class TestVerbatimMethod:
    """D-2: identical text is a pair, but under its own method."""

    def _similarities(self, m, method=None):
        q = m.ParagraphSimilarity.select()
        if method is not None:
            q = q.where(m.ParagraphSimilarity.method == method)
        return list(q)

    def test_identical_pages_yield_one_verbatim_pair_and_no_cosine_pair(
            self, fresh_db, monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "vb_same", [SHARED, SHARED])
        pipeline.generate_embeddings_for_paragraphs(land)

        pipeline.compute_paragraph_similarities(land, threshold=0.9,
                                                method='cosine')

        verbatim = self._similarities(m, pipeline.METHOD_VERBATIM)
        assert len(verbatim) == 1
        assert verbatim[0].score == 1.0
        assert verbatim[0].score_raw == 1.0
        assert self._similarities(m, 'cosine') == []

    def test_near_but_distinct_text_stays_cosine(self, fresh_db, monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "vb_near", [SHARED, NEAR])
        pipeline.generate_embeddings_for_paragraphs(land)

        pipeline.compute_paragraph_similarities(land, threshold=0.5,
                                                method='cosine')

        assert len(self._similarities(m, 'cosine')) == 1
        assert self._similarities(m, pipeline.METHOD_VERBATIM) == []

    def test_one_run_produces_both_natures(self, fresh_db, monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "vb_both",
                                   [SHARED, SHARED, NEAR])
        pipeline.generate_embeddings_for_paragraphs(land)

        total = pipeline.compute_paragraph_similarities(land, threshold=0.5,
                                                        method='cosine')

        methods = sorted(s.method for s in self._similarities(m))
        assert pipeline.METHOD_VERBATIM in methods
        assert 'cosine' in methods
        assert total == len(methods)

    def test_maxpairs_caps_both_natures_together(self, fresh_db, monkeypatch):
        m = fresh_db["model"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "vb_cap",
                                   [SHARED, SHARED, NEAR, NEAR])
        pipeline.generate_embeddings_for_paragraphs(land)

        total = pipeline.compute_paragraph_similarities(
            land, threshold=0.5, method='cosine', max_pairs=2)

        assert total == 2
        assert len(self._similarities(m)) == 2

    def test_pseudolinks_export_exposes_the_method_column(self, fresh_db,
                                                          monkeypatch):
        import csv
        import glob
        controller, core = fresh_db["controller"], fresh_db["core"]
        pipeline = _fake_provider(monkeypatch)
        land, _ = _land_with_pages(fresh_db, "vb_export",
                                   [SHARED, SHARED, NEAR])
        pipeline.generate_embeddings_for_paragraphs(land)
        pipeline.compute_paragraph_similarities(land, threshold=0.5,
                                                method='cosine')

        rc = controller.LandController.export(
            core.Namespace(name="vb_export", type="pseudolinks", minrel=0))
        assert rc == 1

        matches = sorted(glob.glob(os.path.join(
            str(fresh_db["data_dir"]), "export_land_*_pseudolinks_*")))
        assert matches, "no pseudolinks export written"
        path = matches[-1]
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        assert 'Method' in rows[0]
        assert {r['Method'] for r in rows} == {'cosine',
                                               pipeline.METHOD_VERBATIM}

        rc = controller.LandController.export(core.Namespace(
            name="vb_export", type="pseudolinks", minrel=0,
            method=pipeline.METHOD_VERBATIM))
        assert rc == 1
        path = sorted(glob.glob(os.path.join(
            str(fresh_db["data_dir"]),
            "export_land_*_pseudolinks_*")))[-1]
        with open(path, newline="", encoding="utf-8") as fh:
            filtered = list(csv.DictReader(fh))
        assert {r['Method'] for r in filtered} == {pipeline.METHOD_VERBATIM}


# --------------------------------------------------------------------------
# migration 015
# --------------------------------------------------------------------------

DDL_003 = """
CREATE TABLE paragraph (
    id INTEGER PRIMARY KEY,
    expression_id INTEGER NOT NULL REFERENCES expression(id) ON DELETE CASCADE,
    domain_id INTEGER NOT NULL REFERENCES domain(id) ON DELETE CASCADE,
    para_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    text_hash VARCHAR(64) NOT NULL UNIQUE,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
)
"""

DDL_PEEWEE_OLD = """
CREATE TABLE paragraph (
    id INTEGER PRIMARY KEY,
    expression_id INTEGER NOT NULL REFERENCES expression(id) ON DELETE CASCADE,
    domain_id INTEGER NOT NULL REFERENCES domain(id) ON DELETE CASCADE,
    para_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    text_hash VARCHAR(64) NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
)
"""

SUPPORT_DDL = [
    "CREATE TABLE expression (id INTEGER PRIMARY KEY, url TEXT)",
    "CREATE TABLE domain (id INTEGER PRIMARY KEY, name TEXT)",
    """CREATE TABLE paragraph_embedding (
        id INTEGER PRIMARY KEY,
        paragraph_id INTEGER NOT NULL UNIQUE
            REFERENCES paragraph(id) ON DELETE CASCADE,
        embedding TEXT NOT NULL, norm REAL, model_name VARCHAR(100) NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE paragraph_similarity (
        source_paragraph_id INTEGER NOT NULL
            REFERENCES paragraph(id) ON DELETE CASCADE,
        target_paragraph_id INTEGER NOT NULL
            REFERENCES paragraph(id) ON DELETE CASCADE,
        score REAL NOT NULL, score_raw REAL, method VARCHAR(30) NOT NULL,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (source_paragraph_id, target_paragraph_id, method))""",
]


def _load_migration(name):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(here, 'migrations', name)
    spec = importlib.util.spec_from_file_location(name[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _legacy_db(tmp_path, paragraph_ddl, created_at_null=False):
    db = peewee.SqliteDatabase(str(tmp_path / "old.db"),
                               pragmas={'foreign_keys': 1})
    db.connect()
    for ddl in SUPPORT_DDL:
        db.execute_sql(ddl)
    db.execute_sql(paragraph_ddl)
    if 'UNIQUE' not in paragraph_ddl:
        db.execute_sql("CREATE UNIQUE INDEX paragraph_text_hash "
                       "ON paragraph(text_hash)")
    db.execute_sql("INSERT INTO expression (id, url) VALUES (1, 'a'), (2, 'b')")
    db.execute_sql("INSERT INTO domain (id, name) VALUES (1, 'd')")
    stamp = "NULL" if created_at_null else "CURRENT_TIMESTAMP"
    for pid, (expr, text) in enumerate(
            [(1, "alpha"), (1, "beta"), (2, "gamma")], start=1):
        db.execute_sql(
            "INSERT INTO paragraph (id, expression_id, domain_id, para_index,"
            " text, text_hash, created_at) VALUES (?, ?, 1, ?, ?, ?, %s)"
            % stamp,
            (pid, expr, pid, text,
             hashlib.sha256(text.encode()).hexdigest()))
        db.execute_sql(
            "INSERT INTO paragraph_embedding (paragraph_id, embedding, norm,"
            " model_name) VALUES (?, '[0.1]', 1.0, 'm')", (pid,))
    db.execute_sql(
        "INSERT INTO paragraph_similarity (source_paragraph_id,"
        " target_paragraph_id, score, method) VALUES (1, 3, 0.9, 'cosine')")
    return db


def _unique_indexes(db, table='paragraph'):
    out = {}
    for row in db.execute_sql("PRAGMA index_list('%s')" % table).fetchall():
        name, unique = row[1], row[2]
        if not unique:
            continue
        cols = [c[2] for c in
                db.execute_sql("PRAGMA index_info('%s')" % name).fetchall()]
        out[name] = cols
    return out


class TestMigration015:

    @pytest.mark.parametrize('ddl,null_stamp', [
        pytest.param(DDL_003, True, id="inline_unique_autoindex"),
        pytest.param(DDL_PEEWEE_OLD, False, id="named_unique_index"),
    ])
    def test_upgrade_is_idempotent_and_lossless(self, fresh_db, tmp_path,
                                                monkeypatch, ddl, null_stamp):
        m = fresh_db["model"]
        db = _legacy_db(tmp_path, ddl, created_at_null=null_stamp)
        migration = _load_migration('015_paragraph_occurrences.py')
        monkeypatch.setattr(m, "DB", db)

        migration.upgrade()
        migration.upgrade()

        uniques = _unique_indexes(db)
        assert not any(cols == ['text_hash'] for cols in uniques.values()), (
            "the global unique index on text_hash must be gone")
        assert any(cols == ['expression_id', 'text_hash']
                   for cols in uniques.values()), (
            "the composite unique index must exist")

        counts = {t: db.execute_sql("SELECT COUNT(*) FROM %s" % t)
                  .fetchone()[0]
                  for t in ('paragraph', 'paragraph_embedding',
                            'paragraph_similarity')}
        assert counts == {'paragraph': 3, 'paragraph_embedding': 3,
                          'paragraph_similarity': 1}
        assert db.execute_sql("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute_sql(
            "SELECT COUNT(*) FROM paragraph WHERE created_at IS NULL"
        ).fetchone()[0] == 0
        db.close()

    def test_a_unique_index_with_quotes_in_its_name_is_dropped(
            self, fresh_db, tmp_path, monkeypatch):
        """The name comes from the file, which may be anybody's."""
        m = fresh_db["model"]
        db = _legacy_db(tmp_path, DDL_PEEWEE_OLD)
        db.execute_sql("DROP INDEX paragraph_text_hash")
        db.execute_sql('CREATE UNIQUE INDEX "l\'index ""unique""" '
                       'ON paragraph(text_hash)')
        migration = _load_migration('015_paragraph_occurrences.py')
        monkeypatch.setattr(m, "DB", db)

        migration.upgrade()

        assert _unique_indexes(db) == {
            'paragraph_expression_id_text_hash': ['expression_id', 'text_hash']}
        assert db.execute_sql("SELECT COUNT(*) FROM paragraph").fetchone()[0] == 3
        db.close()

    def test_two_pages_can_share_a_hash_after_upgrade(self, fresh_db,
                                                      tmp_path, monkeypatch):
        m = fresh_db["model"]
        db = _legacy_db(tmp_path, DDL_003)
        migration = _load_migration('015_paragraph_occurrences.py')
        monkeypatch.setattr(m, "DB", db)
        migration.upgrade()

        shared = hashlib.sha256(b"alpha").hexdigest()
        db.execute_sql(
            "INSERT INTO paragraph (expression_id, domain_id, para_index,"
            " text, text_hash) VALUES (2, 1, 9, 'alpha', ?)", (shared,))

        assert db.execute_sql(
            "SELECT COUNT(*) FROM paragraph WHERE text_hash = ?", (shared,)
        ).fetchone()[0] == 2
        with pytest.raises(peewee.IntegrityError):
            db.execute_sql(
                "INSERT INTO paragraph (expression_id, domain_id, para_index,"
                " text, text_hash) VALUES (2, 1, 10, 'alpha', ?)", (shared,))
        db.close()

    def test_cascade_still_works_after_rebuild(self, fresh_db, tmp_path,
                                               monkeypatch):
        m = fresh_db["model"]
        db = _legacy_db(tmp_path, DDL_003)
        migration = _load_migration('015_paragraph_occurrences.py')
        monkeypatch.setattr(m, "DB", db)
        migration.upgrade()

        db.execute_sql("DELETE FROM expression WHERE id = 1")

        assert db.execute_sql(
            "SELECT COUNT(*) FROM paragraph").fetchone()[0] == 1
        assert db.execute_sql(
            "SELECT COUNT(*) FROM paragraph_embedding").fetchone()[0] == 1
        db.close()

    @pytest.mark.sqlite_only
    def test_already_migrated_database_is_left_byte_identical(self, fresh_db,
                                                              capsys):
        m = fresh_db["model"]
        migration = _load_migration('015_paragraph_occurrences.py')
        before = m.DB.execute_sql(
            "SELECT sql FROM sqlite_master WHERE tbl_name = 'paragraph' "
            "ORDER BY name").fetchall()

        migration.upgrade()

        after = m.DB.execute_sql(
            "SELECT sql FROM sqlite_master WHERE tbl_name = 'paragraph' "
            "ORDER BY name").fetchall()
        assert after == before
        assert 'skipping' in capsys.readouterr().out

    def test_refuses_to_run_inside_an_open_transaction(self, fresh_db,
                                                       tmp_path, monkeypatch):
        """PRAGMA foreign_keys is a no-op inside a transaction.

        Running the rebuild with foreign_keys still ON would make
        `DROP TABLE paragraph` cascade into embeddings and similarities.
        """
        m = fresh_db["model"]
        db = _legacy_db(tmp_path, DDL_003)
        migration = _load_migration('015_paragraph_occurrences.py')
        monkeypatch.setattr(m, "DB", db)

        with db.atomic():
            with pytest.raises(RuntimeError):
                migration.upgrade()

        assert db.execute_sql(
            "SELECT COUNT(*) FROM paragraph_embedding").fetchone()[0] == 3
        db.close()
