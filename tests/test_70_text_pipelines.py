"""Text treatments steered from a corpus (C4e, Z3 to Z8, Z15).

`land consolidate --ids` recomputes the pages named and no other (Z3);
`land readable --merge` takes one of three closed names (Z4) and counts the
pages marked read without a text (Z5); `land readable` selects a protected
page that has no text yet, as the crawl does, and never rewrites a protected
page that has one (Z8); the mapping of `land normalize` holds the operations
done and no other (Z6), and a rename towards an address of the trash is
refused and counted (Z7); the Wayback lookup of `land readable` honours
`crawl_fallback_archive_org` (Z15). The last class checks what the
counter-test of C4e rests on: what a researcher coded or corrected keeps its
text and its excerpts through the three verbs. No network: the extraction
is replaced, and no test reaches Mercury, archive.org or a model.
"""
import asyncio
import csv
import datetime
import sqlite3

import pytest

from mwi import normalize_pipeline


TERM = "climat"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _now():
    return datetime.datetime(2026, 12, 17, 10, 0, 0)


@pytest.fixture()
def tland(fresh_db):
    """A land `t` whose dictionary holds one term, and a second land."""
    core, controller, m = (fresh_db["core"], fresh_db["controller"],
                           fresh_db["model"])
    controller.LandController.create(
        core.Namespace(name="t", desc="d", lang=["fr"]))
    controller.LandController.create(
        core.Namespace(name="autre", desc="d", lang=["fr"]))
    controller.LandController.addterm(core.Namespace(land="t", terms=TERM))
    land = m.Land.get(m.Land.name == "t")
    other = m.Land.get(m.Land.name == "autre")
    domain, _ = m.Domain.get_or_create(name="t.example")
    return {**fresh_db, "land": land, "other": other, "domain": domain}


def _page(env, path, land=None, **fields):
    m = env["model"]
    values = dict(depth=0, relevance=0, lang="fr")
    values.update(fields)
    return m.Expression.create(
        land=land or env["land"], domain=env["domain"],
        url="https://t.example/%s" % path, **values)


def _read_page(env, path, text=None, **fields):
    """A fetched page holding `text` (a sentence on the term by default)."""
    return _page(env, path, fetched_at=_now(), readable_at=_now(),
                 readable=text or "Le %s change vite. Le %s inquiete." % (
                     TERM, TERM), **fields)


def _code(env, page, start=3, end=9):
    m = env["model"]
    tag = m.Tag.get_or_none(m.Tag.land == page.land) or m.Tag.create(
        land=page.land, name="theme", sorting=0, color="#000000")
    text = m.Expression.get_by_id(page.id).readable or ""
    return m.TaggedContent.create(tag=tag, expression=page,
                                  text=text[start:end], from_char=start,
                                  to_char=end)


def _correct(env, page, stale=1):
    return env["model"].ExpressionText.create(
        expression=page, revision=1, corrected_at=_now(), corrected_by="u1",
        corrected_by_name="Ana", relevance_stale=stale)


def _tags(m):
    return m.DB.execute_sql(
        "SELECT id, expression_id, from_char, to_char, text"
        " FROM taggedcontent ORDER BY id").fetchall()


def _texts(m):
    return m.DB.execute_sql(
        "SELECT id, readable FROM expression ORDER BY id").fetchall()


def _consolidate(env, **options):
    core = env["core"]
    values = dict(name="t", limit=0, depth=None, minrel=None, ids=None)
    values.update(options)
    return env["controller"].LandController.consolidate(
        core.Namespace(**values))


def _extract_with(monkeypatch, texts):
    """Serve `texts` (url -> markdown, or None for a failure) in place of
    Mercury; return the urls asked for."""
    from mwi.readable_pipeline import MercuryReadablePipeline, MercuryResult
    asked = []

    async def extract(self, url):
        asked.append(url)
        text = texts.get(url, "Le %s est long et neuf ici. " % TERM * 4)
        if text is None:
            return MercuryResult(error="no text")
        return MercuryResult(title="Titre", markdown=text)

    monkeypatch.setattr(MercuryReadablePipeline, "_extract_with_mercury",
                        extract)
    return asked


def _readable(env, merge="smart_merge"):
    core = env["core"]
    return env["controller"].LandController.readable(core.Namespace(
        name="t", limit=None, depth=None, merge=merge, llm="false"))


# ---------------------------------------------------------------------------
# Z3: land consolidate --ids
# ---------------------------------------------------------------------------

class TestConsolidateIds:

    def test_the_selection_is_exactly_the_pages_named(self, tland, capsys):
        pages = [_read_page(tland, "p%d" % i) for i in range(4)]

        ret = _consolidate(tland, ids="%d,%d,%d" % (
            pages[2].id, pages[0].id, pages[2].id))

        out = capsys.readouterr().out
        assert ret == 1
        done = sorted(int(line.split("#")[1].split(":")[0])
                      for line in out.splitlines()
                      if line.startswith("Expression #"))
        assert done == [pages[0].id, pages[2].id]
        assert "2 expressions consolidated (0 errors, minrel=0)" in out

    def test_the_relevance_is_computed_again_for_the_pages_named_only(
            self, tland):
        m = tland["model"]
        aimed = _read_page(tland, "aimed")
        left = _read_page(tland, "left")
        _correct(tland, aimed)
        _correct(tland, left)

        _consolidate(tland, ids=str(aimed.id))

        assert m.Expression.get_by_id(aimed.id).relevance > 0
        assert m.ExpressionText.get_by_id(aimed.id).relevance_stale == 0
        assert m.Expression.get_by_id(left.id).relevance == 0
        assert m.ExpressionText.get_by_id(left.id).relevance_stale == 1

    @pytest.mark.parametrize("ids", ["", " , ", "abc", "3,x"])
    def test_an_empty_or_unreadable_list_is_refused(self, tland, capsys, ids):
        page = _read_page(tland, "p")

        ret = _consolidate(tland, ids=ids)

        out = capsys.readouterr().out
        assert ret == 0
        assert "--ids: give 1 to 500 page numbers, separated by commas" in out
        assert tland["model"].Expression.get_by_id(page.id).relevance == 0

    def test_more_than_500_pages_are_refused(self, tland, capsys):
        _read_page(tland, "p")

        ret = _consolidate(tland, ids=",".join(str(i) for i in
                                               range(1, 502)))

        assert ret == 0
        assert ("--ids: give 1 to 500 page numbers, separated by commas"
                in capsys.readouterr().out)

    def test_500_pages_are_accepted(self, tland, capsys):
        page = _read_page(tland, "p")
        ids = [page.id] + [page.id + 1000 + i for i in range(499)]

        ret = _consolidate(tland, ids=",".join(map(str, ids)))

        # Accepted as a list, refused for the numbers absent from the land.
        assert ret == 0
        assert "not found in land" in capsys.readouterr().out

    def test_a_page_of_another_land_or_absent_is_refused_before_any_write(
            self, tland, capsys):
        m = tland["model"]
        page = _read_page(tland, "p")
        stranger = _read_page(tland, "s", land=tland["other"])
        before = (_texts(m), m.ExpressionLink.select().count(),
                  m.Expression.get_by_id(page.id).relevance)

        ret = _consolidate(tland, ids="%d,%d,%d" % (page.id, stranger.id,
                                                    9999))

        out = capsys.readouterr().out
        assert ret == 0
        assert ('Page(s) %d, 9999 not found in land "t"' % stranger.id) in out
        assert "Consolidating land" not in out
        assert (_texts(m), m.ExpressionLink.select().count(),
                m.Expression.get_by_id(page.id).relevance) == before

    @pytest.mark.parametrize("minrel", [0, 1])
    def test_minrel_is_refused_with_ids(self, tland, capsys, minrel):
        page = _read_page(tland, "p")

        ret = _consolidate(tland, ids=str(page.id), minrel=minrel)

        out = capsys.readouterr().out
        assert ret == 0
        assert "--ids cannot be combined with --minrel" in out
        assert tland["model"].Expression.get_by_id(page.id).relevance == 0

    def test_without_ids_the_whole_land_is_consolidated(self, tland, capsys):
        for i in range(3):
            _read_page(tland, "p%d" % i)

        ret = _consolidate(tland)

        assert ret == 1
        assert ("3 expressions consolidated (0 errors, minrel=0)"
                in capsys.readouterr().out)


# ---------------------------------------------------------------------------
# Z4: land readable --merge, closed values
# ---------------------------------------------------------------------------

class TestMergeClosed:

    def test_an_unknown_policy_is_refused_before_any_work(
            self, tland, monkeypatch, capsys):
        from mwi import readable_pipeline
        called = []

        async def pipeline(*args, **kwargs):
            called.append(args)
            return 0, 0

        monkeypatch.setattr(readable_pipeline, "run_readable_pipeline",
                            pipeline)

        ret = _readable(tland, merge="smart")

        out = capsys.readouterr().out
        assert ret == 0
        assert called == []
        assert ("--merge must be one of mercury_priority, preserve_existing,"
                " smart_merge") in out
        assert "Merge strategy:" not in out

    @pytest.mark.parametrize("merge", ["smart_merge", "mercury_priority",
                                       "preserve_existing"])
    def test_the_three_policies_are_accepted(self, tland, monkeypatch,
                                             merge):
        from mwi import readable_pipeline
        called = []

        async def pipeline(land, limit, depth, merge_strategy, llm,
                           **kwargs):
            called.append(merge_strategy)
            return 0, 0

        monkeypatch.setattr(readable_pipeline, "run_readable_pipeline",
                            pipeline)

        assert _readable(tland, merge=merge) == 1
        assert called == [merge]

    def test_the_pipeline_refuses_an_unknown_policy(self, tland):
        from mwi.readable_pipeline import run_readable_pipeline

        with pytest.raises(ValueError, match="merge strategy"):
            run(run_readable_pipeline(tland["land"], merge_strategy="smart"))


# ---------------------------------------------------------------------------
# Z5: extraction failures, one line after the summary
# ---------------------------------------------------------------------------

class TestExtractionFailures:

    def test_the_failures_are_counted_after_the_summary(
            self, tland, monkeypatch, capsys):
        ok = _page(tland, "ok", fetched_at=_now())
        ko = _page(tland, "ko", fetched_at=_now())
        _extract_with(monkeypatch, {str(ko.url): None})

        ret = _readable(tland)

        out = capsys.readouterr().out
        assert ret == 1
        assert "2 expressions processed (0 errors)" in out
        assert "[readable] 1 extraction failure(s)" in out
        assert (out.index("2 expressions processed (0 errors)")
                < out.index("[readable] 1 extraction failure(s)"))
        m = tland["model"]
        assert m.Expression.get_by_id(ko.id).readable is None
        assert m.Expression.get_by_id(ok.id).readable

    def test_no_line_without_a_failure(self, tland, monkeypatch, capsys):
        _page(tland, "ok", fetched_at=_now())
        _extract_with(monkeypatch, {})

        _readable(tland)

        assert "[readable]" not in capsys.readouterr().out

    def test_an_extraction_without_a_text_is_a_failure(
            self, tland, monkeypatch, capsys):
        """A page marked read whose text stays empty is counted, as the
        reading `text-status` counts it (review C4E-AB-2)."""
        empty = _page(tland, "empty", fetched_at=_now())
        _extract_with(monkeypatch, {str(empty.url): ""})

        _readable(tland)

        out = capsys.readouterr().out
        assert "[readable] 1 extraction failure(s)" in out
        row = tland["model"].Expression.get_by_id(empty.id)
        assert not row.readable
        assert row.readable_at is not None


# ---------------------------------------------------------------------------
# Z8: protected pages without a text are extracted
# ---------------------------------------------------------------------------

@pytest.fixture()
def marked(tland):
    """Fetched pages never extracted (`readable_at` NULL): two protected
    without a text (to review, assigned), two protected with a text (coded,
    corrected), one plain."""
    m = tland["model"]
    made = {
        "review": _page(tland, "review", fetched_at=_now()),
        "assigned": _page(tland, "assigned", fetched_at=_now()),
        "coded": _page(tland, "coded", fetched_at=_now(),
                       readable="Un texte code a la main."),
        "corrected": _page(tland, "corrected", fetched_at=_now(),
                           readable="Un texte corrige a la main."),
        "plain": _page(tland, "plain", fetched_at=_now()),
    }
    m.ExpressionState.create(expression=made["review"], to_review=1)
    m.ExpressionState.create(expression=made["assigned"], assigned_to="u2")
    _code(tland, made["coded"])
    _correct(tland, made["corrected"])
    return tland, made


def _correct_after_the_check(monkeypatch, module, m, page_id):
    """Let another connection correct the page right after the protection
    check of `module`, without waiting; the list returned says how it went."""
    check, outcome = module._keeps_its_text, []

    def checked(expression_id):
        kept = check(expression_id)
        other = sqlite3.connect(m.DB.database, timeout=0)
        try:
            other.execute("UPDATE expression SET readable = 'corrige'"
                          " WHERE id = ?", (page_id,))
            other.commit()
            outcome.append("corrected")
        except sqlite3.OperationalError as exc:
            outcome.append(str(exc))
        finally:
            other.close()
        return kept

    monkeypatch.setattr(module, "_keeps_its_text", checked)
    return outcome


class TestMarkedWithoutText:

    def test_protected_pages_without_a_text_are_selected(self, marked):
        env, made = marked
        from mwi.readable_pipeline import MercuryReadablePipeline

        ids = MercuryReadablePipeline()._get_expressions_to_process(
            env["land"], None, None)

        assert sorted(ids) == sorted(made[key].id for key in
                                     ("review", "assigned", "plain"))

    def test_a_marked_page_is_extracted_and_keeps_its_marks(
            self, marked, monkeypatch):
        env, made = marked
        m = env["model"]
        _extract_with(monkeypatch, {})

        _readable(env)

        for key in ("review", "assigned"):
            assert m.Expression.get_by_id(made[key].id).readable, key
        state = m.ExpressionState.get_by_id(made["review"].id)
        assert state.to_review == 1
        assert m.ExpressionState.get_by_id(
            made["assigned"].id).assigned_to == "u2"

    @pytest.mark.parametrize("merge", ["smart_merge", "mercury_priority",
                                       "preserve_existing"])
    def test_a_protected_page_with_a_text_is_never_rewritten(
            self, marked, monkeypatch, merge):
        env, made = marked
        m = env["model"]
        texts_before = {key: m.Expression.get_by_id(made[key].id).readable
                        for key in ("coded", "corrected")}
        tags = _tags(m)
        asked = _extract_with(monkeypatch, {})

        _readable(env, merge=merge)

        for key in ("coded", "corrected"):
            page = m.Expression.get_by_id(made[key].id)
            assert page.readable == texts_before[key], (merge, key)
            assert page.readable_at is None
            assert str(page.url) not in asked
        assert _tags(m) == tags

    @pytest.mark.parametrize("merge", ["smart_merge", "mercury_priority",
                                       "preserve_existing"])
    def test_a_page_given_a_text_and_protected_since_the_selection_is_not_written(
            self, tland, merge):
        m, core = tland["model"], tland["core"]
        from mwi.readable_pipeline import (ExpressionUpdate, MergeStrategy,
                                           MercuryReadablePipeline)
        page = _page(tland, "late", fetched_at=_now(), readable="Mon texte.")
        update = ExpressionUpdate(
            expression_id=page.id,
            field_updates={"readable": (page.readable, "Un texte plus long.")},
            media_additions=[], link_additions=[], update_reason="test")
        m.ExpressionState.create(expression=page, to_review=1)

        written = run(MercuryReadablePipeline(
            merge_strategy=MergeStrategy(merge), llm_enabled=False
        )._apply_updates(page, update, core.get_land_dictionary(tland["land"])))

        assert written is False
        assert m.Expression.get_by_id(page.id).readable == "Mon texte."

    def test_a_correction_between_the_check_and_the_write_waits_its_turn(
            self, tland, monkeypatch):
        """The check and the write are one step for another writer: a
        correction sent between the two waits, and the page is not lost."""
        m, core = tland["model"], tland["core"]
        from mwi import readable_pipeline
        page = _page(tland, "race", fetched_at=_now(), readable="Mon texte.")
        outcome = _correct_after_the_check(monkeypatch, readable_pipeline, m,
                                           page.id)
        update = readable_pipeline.ExpressionUpdate(
            expression_id=page.id,
            field_updates={"readable": (page.readable, "Un texte plus long.")},
            media_additions=[], link_additions=[], update_reason="test")

        written = run(readable_pipeline.MercuryReadablePipeline(
            llm_enabled=False)._apply_updates(
                page, update, core.get_land_dictionary(tland["land"])))

        assert outcome == ["database is locked"]
        assert written is True
        assert m.Expression.get_by_id(page.id).readable == "Un texte plus long."

    def test_the_crawl_holds_the_base_from_its_check_to_its_write(
            self, tland, monkeypatch):
        m, core = tland["model"], tland["core"]
        page = _page(tland, "race", readable="Mon texte.")
        outcome = _correct_after_the_check(monkeypatch, core, m, page.id)
        page.readable, page.http_status = "Texte du crawl.", "200"

        core._save_crawled(page, [m.Expression.http_status])

        assert outcome == ["database is locked"]
        stored = m.Expression.get_by_id(page.id)
        assert (stored.readable, stored.http_status) == ("Texte du crawl.",
                                                         "200")

    def test_a_page_marked_since_the_selection_without_a_text_is_written(
            self, tland):
        m, core = tland["model"], tland["core"]
        from mwi.readable_pipeline import (ExpressionUpdate,
                                           MercuryReadablePipeline)
        page = _page(tland, "late", fetched_at=_now())
        update = ExpressionUpdate(
            expression_id=page.id,
            field_updates={"readable": (None, "Un texte extrait.")},
            media_additions=[], link_additions=[], update_reason="test")
        m.ExpressionState.create(expression=page, assigned_to="u3")

        written = run(MercuryReadablePipeline(llm_enabled=False)._apply_updates(
            page, update, core.get_land_dictionary(tland["land"])))

        assert written is True
        assert m.Expression.get_by_id(page.id).readable == "Un texte extrait."
        assert m.ExpressionState.get_by_id(page.id).assigned_to == "u3"


# ---------------------------------------------------------------------------
# Z6 and Z7: the mapping of land normalize, the trash
# ---------------------------------------------------------------------------

@pytest.fixture()
def dedup_rules(monkeypatch):
    from mwi import url_normalizer
    monkeypatch.setattr(url_normalizer.settings, "url_normalization",
                        {"force_https": True, "strip_www": True,
                         "trailing_slash": "strip"}, raising=False)


def _variants(env, urls):
    m = env["model"]
    return [m.Expression.create(land=env["land"], domain=env["domain"],
                                url=url, depth=0, relevance=1)
            for url in urls]


def _trash(env, url):
    env["model"].RemovedExpression.create(
        land=env["land"], url=url, original_id=999, removed_at=_now(),
        expires_at=_now(), schema_level="018")


def _normalize(env, tmp_path, dry_run=None):
    out = str(tmp_path / "mapping.csv")
    ret = env["controller"].LandController.normalize(env["core"].Namespace(
        force=True,
        name="t", dry_run=dry_run, reset_status=None, verbose=None, limit=0,
        mapping_out=out))
    with open(out, encoding="utf-8") as handle:
        rows = list(csv.reader(handle))[1:]
    return ret, rows


class TestMappingAfterSuccess:

    def test_a_failed_merge_is_not_in_the_mapping(
            self, tland, dedup_rules, tmp_path, monkeypatch):
        canonical, duplicate = _variants(
            tland, ["https://t.example/m", "http://www.t.example/m"])
        renamed, = _variants(tland, ["http://www.t.example/r"])

        def boom(*args, **kwargs):
            raise RuntimeError("merge failed on purpose")

        monkeypatch.setattr(normalize_pipeline, "_merge_one", boom)

        ret, rows = _normalize(tland, tmp_path)

        assert ret == 1
        assert [int(row[0]) for row in rows] == [renamed.id]
        assert tland["model"].Expression.get_or_none(
            tland["model"].Expression.id == duplicate.id) is not None

    def test_a_failed_rename_is_not_in_the_mapping(
            self, tland, dedup_rules, tmp_path, monkeypatch):
        renamed, = _variants(tland, ["http://www.t.example/r"])

        def boom(*args, **kwargs):
            raise RuntimeError("rename failed on purpose")

        monkeypatch.setattr(normalize_pipeline, "_rename_one", boom)

        ret, rows = _normalize(tland, tmp_path)

        assert ret == 0
        assert rows == []
        assert str(tland["model"].Expression.get_by_id(renamed.id).url) == (
            "http://www.t.example/r")

    def test_a_merge_refused_since_the_plan_is_not_in_the_mapping(
            self, tland, dedup_rules, monkeypatch):
        m = tland["model"]
        canonical, duplicate = _variants(
            tland, ["https://t.example/m", "http://www.t.example/m"])
        rows = []
        real = normalize_pipeline._merge_one

        def marked_meanwhile(dup, canon, *args, **kwargs):
            m.ExpressionState.create(expression=dup.id, to_review=1)
            return real(dup, canon, *args, **kwargs)

        monkeypatch.setattr(normalize_pipeline, "_merge_one",
                            marked_meanwhile)

        totals = normalize_pipeline.normalize_land(tland["land"],
                                                   mapping_sink=rows.append)

        assert (totals["merged"], totals["annotated_kept"]) == (0, 1)
        assert rows == []

    def test_a_row_done_stays_in_the_file_when_the_run_breaks(
            self, tland, dedup_rules, tmp_path, monkeypatch):
        """Each row reaches the file once its operation is done: a run that
        stops on an uncaught error keeps the merges it made (review
        C4E-AB-1)."""
        m = tland["model"]
        first = _variants(tland, ["https://t.example/a",
                                  "http://www.t.example/a"])
        _variants(tland, ["https://t.example/b", "http://www.t.example/b"])
        real = normalize_pipeline._merge_one
        calls = []

        def stop_at_the_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise KeyboardInterrupt("stopped on purpose")
            return real(*args, **kwargs)

        monkeypatch.setattr(normalize_pipeline, "_merge_one",
                            stop_at_the_second)
        out = str(tmp_path / "mapping.csv")

        with pytest.raises(KeyboardInterrupt):
            tland["controller"].LandController.normalize(
                tland["core"].Namespace(force=True, name="t", dry_run=None,
                                        reset_status=None, verbose=None,
                                        limit=0, mapping_out=out))

        with open(out, encoding="utf-8") as handle:
            rows = list(csv.reader(handle))
        assert rows[0] == ["old_id", "new_id", "old_url", "canonical_url"]
        assert [(int(r[0]), int(r[1])) for r in rows[1:]] == [
            (first[1].id, first[0].id)]
        assert m.Expression.get_or_none(
            m.Expression.id == first[1].id) is None

    def test_no_merge_into_a_winner_whose_promotion_failed(
            self, tland, dedup_rules, tmp_path, monkeypatch):
        """The winner keeps its variant address: a merge into it would map
        a canonical address no page holds (review C4E-AB-3)."""
        m = tland["model"]
        winner, loser = _variants(tland, ["http://www.t.example/g",
                                          "http://t.example/g"])

        def boom(*args, **kwargs):
            raise RuntimeError("promotion failed on purpose")

        monkeypatch.setattr(normalize_pipeline, "_rename_one", boom)
        rows = []

        totals = normalize_pipeline.normalize_land(tland["land"],
                                                   mapping_sink=rows.append)

        assert (totals["renamed"], totals["merged"], totals["skipped"]) == (
            0, 0, 2)
        assert rows == []
        assert m.Expression.get_or_none(m.Expression.id == loser.id) is not None
        assert str(m.Expression.get_by_id(winner.id).url) == (
            "http://www.t.example/g")

    def test_a_simulation_still_maps_the_plan(self, tland, dedup_rules,
                                              tmp_path):
        canonical, duplicate = _variants(
            tland, ["https://t.example/m", "http://www.t.example/m"])

        ret, rows = _normalize(tland, tmp_path, dry_run="TRUE")

        assert ret == 1
        assert [(int(r[0]), int(r[1])) for r in rows] == [
            (duplicate.id, canonical.id)]


class TestTrash:

    @pytest.mark.parametrize("dry_run", [None, "TRUE"])
    def test_a_rename_to_an_address_of_the_trash_is_refused(
            self, tland, dedup_rules, tmp_path, capsys, dry_run):
        m = tland["model"]
        page, kept = _variants(tland, ["http://www.t.example/gone",
                                       "http://www.t.example/kept"])
        _trash(tland, "https://t.example/gone")

        ret, rows = _normalize(tland, tmp_path, dry_run=dry_run)

        out = capsys.readouterr().out
        assert ret == 1
        assert "[normalize] 1 rename(s) refused (address in the trash)" in out
        assert "renamed: 1, merged: 0" in out
        assert [int(row[0]) for row in rows] == [kept.id]
        assert str(m.Expression.get_by_id(page.id).url) == (
            "http://www.t.example/gone")

    def test_a_promotion_to_an_address_of_the_trash_is_refused_whole(
            self, tland, dedup_rules, tmp_path, capsys):
        m = tland["model"]
        made = _variants(tland, ["http://www.t.example/gone",
                                 "http://t.example/gone"])
        _trash(tland, "https://t.example/gone")

        ret, rows = _normalize(tland, tmp_path)

        out = capsys.readouterr().out
        assert ret == 1
        assert "[normalize] 2 rename(s) refused (address in the trash)" in out
        assert rows == []
        assert sorted(str(m.Expression.get_by_id(p.id).url) for p in made) == [
            "http://t.example/gone", "http://www.t.example/gone"]

    def test_the_trash_is_read_again_when_the_rename_runs(
            self, tland, dedup_rules, monkeypatch):
        m = tland["model"]
        page, = _variants(tland, ["http://www.t.example/late"])
        rows = []
        real = normalize_pipeline._collect_pairs

        def plan_then_remove(land):
            planned = real(land)
            _trash(tland, "https://t.example/late")
            return planned

        monkeypatch.setattr(normalize_pipeline, "_collect_pairs",
                            plan_then_remove)

        totals = normalize_pipeline.normalize_land(tland["land"],
                                                   mapping_sink=rows.append)

        assert (totals["renamed"], totals["refused_removed"]) == (0, 1)
        assert rows == []
        assert str(m.Expression.get_by_id(page.id).url) == (
            "http://www.t.example/late")

    @pytest.mark.parametrize("dry_run", [None, "TRUE"])
    def test_an_address_of_the_trash_in_a_variant_form_is_refused(
            self, tland, dedup_rules, tmp_path, capsys, dry_run):
        """The trash keeps the raw address of the page removed: compared on
        its normalized form (review C4E-AB-4)."""
        m = tland["model"]
        page, = _variants(tland, ["http://t.example/gone"])
        _trash(tland, "http://www.t.example/gone")

        ret, rows = _normalize(tland, tmp_path, dry_run=dry_run)

        out = capsys.readouterr().out
        assert "[normalize] 1 rename(s) refused (address in the trash)" in out
        assert rows == []
        assert str(m.Expression.get_by_id(page.id).url) == (
            "http://t.example/gone")

    def test_a_variant_form_put_in_the_trash_after_the_plan_is_refused(
            self, tland, dedup_rules, monkeypatch):
        m = tland["model"]
        page, = _variants(tland, ["http://t.example/late"])
        real = normalize_pipeline._trash_addresses
        calls = []

        def then_remove(land, after=0):
            calls.append(after)
            found = real(land, after)
            if len(calls) == 1:
                _trash(tland, "http://www.t.example/late/")
            return found

        monkeypatch.setattr(normalize_pipeline, "_trash_addresses",
                            then_remove)
        rows = []

        totals = normalize_pipeline.normalize_land(tland["land"],
                                                   mapping_sink=rows.append)

        assert len(calls) == 2
        assert (totals["renamed"], totals["refused_removed"]) == (0, 1)
        assert rows == []
        assert str(m.Expression.get_by_id(page.id).url) == (
            "http://t.example/late")

    def test_no_line_without_a_refusal(self, tland, dedup_rules, tmp_path,
                                       capsys):
        _variants(tland, ["http://www.t.example/r"])

        _normalize(tland, tmp_path)

        assert "[normalize]" not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Z5: an error answer of Mercury is a failure (found by the bench of C4e)
# ---------------------------------------------------------------------------

# What mercury-parser prints, exit code 0, for a page answering 404.
MERCURY_ERROR = (b'{"error": true, "message": "Resource returned a response status'
                 b' code of 404 and resource was instructed to reject non-200'
                 b' status codes.", "failed": true}')


class _AnsweringProc:
    """A mercury-parser process that answers `stdout` with exit code 0."""

    returncode = 0

    def __init__(self, stdout):
        self._stdout = stdout

    async def communicate(self):
        return self._stdout, b""


def _mercury_answers(monkeypatch, stdout):
    """Replace the subprocess of Mercury; return the argv of each call."""
    calls = []

    async def fake_exec(*argv, **kwargs):
        calls.append(list(argv))
        return _AnsweringProc(stdout)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    return calls


class TestMercuryErrorAnswer:

    def test_an_error_answer_is_an_error_and_is_not_retried(
            self, fresh_db, monkeypatch):
        from mwi.readable_pipeline import MercuryReadablePipeline
        calls = _mercury_answers(monkeypatch, MERCURY_ERROR)

        result = run(MercuryReadablePipeline()._run_mercury(
            "http://127.0.0.1/absente"))

        assert result.error == (
            "Resource returned a response status code of 404 and resource"
            " was instructed to reject non-200 status codes.")
        assert result.markdown is None
        assert len(calls) == 1

    def test_an_answer_with_a_text_is_no_error(self, fresh_db, monkeypatch):
        from mwi.readable_pipeline import MercuryReadablePipeline
        _mercury_answers(monkeypatch, b'{"title": "T", "content": "Texte"}')

        result = run(MercuryReadablePipeline()._run_mercury(
            "http://127.0.0.1/p"))

        assert (result.error, result.markdown) == (None, "Texte")

    def test_a_missing_page_counts_as_an_extraction_failure(
            self, tland, monkeypatch, capsys):
        import settings
        monkeypatch.setattr(settings, "crawl_fallback_archive_org", False,
                            raising=False)
        page = _page(tland, "absente", fetched_at=_now())
        _mercury_answers(monkeypatch, MERCURY_ERROR)

        _readable(tland)

        out = capsys.readouterr().out
        assert "[readable] 1 extraction failure(s)" in out
        assert "Skipped URL (no changes)" not in out
        m = tland["model"]
        row = m.Expression.get_by_id(page.id)
        assert row.readable is None
        assert row.readable_at is not None


# ---------------------------------------------------------------------------
# Z15: the Wayback lookup of land readable honours the archive.org setting
# ---------------------------------------------------------------------------

class TestWaybackSetting:

    def _pipeline(self, monkeypatch, allowed):
        import settings
        from mwi import readable_pipeline
        from mwi.readable_pipeline import (MercuryReadablePipeline,
                                           MercuryResult)
        sessions = []

        class FakeSession:
            def __init__(self, *args, **kwargs):
                sessions.append(kwargs)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            def get(self, *args, **kwargs):
                raise readable_pipeline.aiohttp.ClientError("no network")

        async def mercury_fails(self, url):
            return MercuryResult(error="unreachable")

        monkeypatch.setattr(readable_pipeline.aiohttp, "ClientSession",
                            FakeSession)
        monkeypatch.setattr(MercuryReadablePipeline, "_run_mercury",
                            mercury_fails)
        monkeypatch.setattr(settings, "crawl_fallback_archive_org", allowed,
                            raising=False)
        return MercuryReadablePipeline(), sessions

    def test_off_no_lookup_is_made(self, fresh_db, monkeypatch, capsys):
        pipeline, sessions = self._pipeline(monkeypatch, False)

        result = run(pipeline._extract_with_mercury("http://example.org/p"))

        assert result.error == "unreachable"
        assert sessions == []
        assert "No Wayback snapshot" not in capsys.readouterr().out

    def test_on_the_lookup_is_made(self, fresh_db, monkeypatch):
        pipeline, sessions = self._pipeline(monkeypatch, True)

        result = run(pipeline._extract_with_mercury("http://example.org/p"))

        assert result.error == "unreachable"
        assert len(sessions) == 1


# ---------------------------------------------------------------------------
# Counter-test guarantees (T03, T10)
# ---------------------------------------------------------------------------

@pytest.fixture()
def mixed(tland, dedup_rules):
    """A land mixing protected and plain pages, with variants to merge.

    `coded` and `corrected` are canonical pages whose duplicate (plain,
    with a longer text) is merged into them; `loose` is a coded duplicate,
    kept; `fresh` waits for its extraction; `plain` is an ordinary page."""
    m = tland["model"]
    made = {
        "coded": _read_page(tland, "coded", text="Le %s code. Fin." % TERM),
        "coded_dup": m.Expression.create(
            land=tland["land"], domain=tland["domain"],
            url="http://www.t.example/coded", depth=1, fetched_at=_now(),
            readable_at=_now(), readable="Un texte bien plus long " * 9),
        "corrected": _read_page(tland, "corrected",
                                text="Le %s corrige. Fin." % TERM),
        "corrected_dup": m.Expression.create(
            land=tland["land"], domain=tland["domain"],
            url="http://www.t.example/corrected", depth=1, fetched_at=_now(),
            readable_at=_now(), readable="Un autre texte plus long " * 9),
        "loose": m.Expression.create(
            land=tland["land"], domain=tland["domain"],
            url="http://www.t.example/plain", depth=1, fetched_at=_now(),
            readable_at=_now(), readable="Le %s du doublon code." % TERM),
        "plain": _read_page(tland, "plain"),
        "fresh": _page(tland, "fresh", fetched_at=_now()),
    }
    _code(tland, made["coded"])
    _code(tland, made["loose"], 3, 9)
    _correct(tland, made["corrected"])
    return tland, made


class TestCounterTest:

    def test_a_merge_keeps_the_text_and_excerpts_of_a_canonical_page(
            self, mixed):
        env, made = mixed
        m = env["model"]
        texts = {key: m.Expression.get_by_id(made[key].id).readable
                 for key in ("coded", "corrected")}
        tags = _tags(m)

        totals = normalize_pipeline.normalize_land(env["land"])

        assert totals["merged"] == 2
        assert totals["annotated_kept"] == 1
        assert totals["tagged_lost"] == 0
        for key in ("coded", "corrected"):
            assert m.Expression.get_by_id(made[key].id).readable == texts[key]
            assert m.Expression.get_or_none(
                m.Expression.id == made[key + "_dup"].id) is None
        assert _tags(m) == tags

    def test_consolidate_never_writes_readable(self, mixed):
        env, made = mixed
        m = env["model"]
        texts = _texts(m)

        _consolidate(env)
        _consolidate(env, ids=",".join(str(p.id) for p in made.values()))

        assert _texts(m) == texts

    def test_excerpt_positions_hold_through_the_three_verbs(
            self, mixed, monkeypatch):
        env, made = mixed
        m = env["model"]
        _extract_with(monkeypatch, {})
        tags = _tags(m)
        coded = {made[key].id: m.Expression.get_by_id(made[key].id).readable
                 for key in ("coded", "loose")}

        _readable(env)
        assert _tags(m) == tags
        _consolidate(env, ids="%d,%d,%d" % (made["coded"].id,
                                            made["loose"].id,
                                            made["plain"].id))
        assert _tags(m) == tags
        normalize_pipeline.normalize_land(env["land"])
        assert _tags(m) == tags

        assert m.Expression.get_by_id(made["fresh"].id).readable
        for page_id, text in coded.items():
            assert m.Expression.get_by_id(page_id).readable == text
        for _id, page_id, start, end, excerpt in _tags(m):
            text = m.Expression.get_by_id(page_id).readable
            assert text[start:end] == excerpt
