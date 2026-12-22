"""The lines of standard output that MyWebAPI reads, pinned on the engine side.

MyWebAPI (the HTTP service that runs `mywi.py` in a subprocess) parses the
engine's stdout with regular expressions: progress markers while a job runs,
the record count of an export, and the result lines of eight verbs once the
job is over. Nothing in this repository held those lines: a reworded message
left every test green here while the service silently lost its progress bar
or its result. Each test below makes the REAL function print its line (the
network, the crawl worker, the SEO Rank call and the media analyzer are
replaced) and applies to it the expression the service uses, or looks in it
for the fixed line the service looks for.

The expressions are copied verbatim from MyWebAPI v1.2.0. Change one here only
together with the service, and the other way round.

| Expression                      | MyWebAPI v1.2.0 source           |
|---------------------------------|----------------------------------|
| PROGRESS_MARKERS['crawl']       | app/progress.py:47               |
| PROGRESS_MARKERS['consolidate'] | app/progress.py:49               |
| PROGRESS_MARKERS['seorank']     | app/progress.py:52               |
| PROGRESS_MARKERS['fix-archive'] | app/progress.py:59               |
| RECORDS_RE                      | app/artifacts.py:41              |
| RESULT_PATTERNS[kind]           | app/result_parser.py:14-136      |
| RESULT_LITERALS[kind]           | app/result_parser.py:96, :117    |

RESULT_PATTERNS holds one entry per parser of `_PARSERS`
(app/result_parser.py:139-148). Two of these parsers, when their expression
finds nothing, look with `in` for a fixed line: RESULT_LITERALS holds both.

The summary lines of `land crawl`, `land readable` and `land consolidate`
(`N expressions processed (M errors)`, `N expressions consolidated (M errors,
minrel=m)`) are read by no parser of the service: `SUMMARY_*` below are the
engine's own forms, pinned so that a change to them is a decision. So are the
batch counter of `land readable` (`Processing batch n/total`, READABLE_BATCH),
for which the service has no marker yet, and the one wording of a land that
is not found (MISSING_LAND), which the service's double of the engine prints.

The lines added by C4f (`LLM_VALIDATE_COUNTS` after the summary of `land llm
validate`, `SEORANK_STOPPED` before the statistics of `land seorank`) are
the engine's forms too: the service's parsers are written from them.
"""
import re
from datetime import datetime

import pytest

# --- copied from MyWebAPI v1.2.0, app/progress.py (group 1 is the current
# unit; the crawl marker's group 2 is the depth, not a total) ---------------
PROGRESS_MARKERS = {
    'crawl': re.compile(r"\bBatch (\d+) for depth (\d+)"),
    'consolidate': re.compile(r"\bConsolidation batch (\d+)"),
    'seorank': re.compile(r"\[seorank\]\s*Progress:\s*(\d+)/(\d+)\s*\(([\d.]+)%\)"),
    'fix-archive': re.compile(r"\bProgress:\s*(\d+)/(\d+)\s+expressions processed"),
}

# --- copied from MyWebAPI v1.2.0, app/artifacts.py:41 ----------------------
RECORDS_RE = re.compile(r"Successfully exported\s+(\d+)\s+records", re.IGNORECASE)

# --- copied from MyWebAPI v1.2.0, app/result_parser.py. `_grab(text, label)`
# searches rf"{label}:\s*(\d+)"; its labels are written out here. -----------
RESULT_PATTERNS = {
    'fix-archive-domains': (
        r"Total expressions:\s*(\d+)",
        r"Updated:\s*(\d+)",
        r"Errors:\s*(\d+)",
    ),
    'seorank': (
        r"\[seorank\]\s*Total processed:\s*(\d+)",
        r"\[seorank\]\s*Successful:\s*(\d+)",
        r"\[seorank\]\s*Failed:\s*(\d+)",
    ),
    'medianalyse': (
        r"Analyse termin[ée]+e?\s*:\s*(\d+)\s+m[ée]dias trait[ée]+s?",
    ),
    'normalize': (
        r"renamed:\s*(\d+)",
        r"merged:\s*(\d+)",
    ),
    'media-stats': (
        r"Total:\s*(\d+)\s*[—-]\s*analyzed:\s*(\d+)\s*[—-]\s*errors:\s*(\d+)",
        r"Exact duplicates \(SHA-256\):\s*(\d+) group\(s\),\s*(\d+) media",
        r"Near-duplicates \(dHash\):\s*(\d+) group\(s\),\s*(\d+) media",
        r"Near search \(distance <= (\d+)\):\s*(\d+) pair\(s\),\s*(\d+) media compared",
    ),
    'media-preview-deletion': (
        r"\[preview_deletion\]\s*(\d+) media would be deleted\s*\((\d+) not yet analyzed",
    ),
    'media-reanalyze': (
        r"\[reanalyze\]\s*(\d+) media re-analyzed",
        r"\[reanalyze\]\s*(\d+) non-conforming media deleted",
    ),
    'relemm': (
        r"Re-lemmatizing (\d+) term\(s\) for language\(s\):\s*(.+)",
        r"Purged (\d+) orphan word\(s\)",
    ),
}

# --- copied from MyWebAPI v1.2.0, app/result_parser.py:96 and :117 ---------
RESULT_LITERALS = {
    'media-preview-deletion': "[preview_deletion] No criteria given",
    'media-reanalyze': "[reanalyze] No non-conforming media to delete",
}

# --- the engine's own summary lines (read by no parser of the service) -----
SUMMARY_PROCESSED = re.compile(r"^(\d+) expressions processed \((\d+) errors\)$",
                               re.MULTILINE)
SUMMARY_CONSOLIDATED = re.compile(
    r"^(\d+) expressions consolidated \((\d+) errors, minrel=(\d+)\)$", re.MULTILINE)
READABLE_BATCH = re.compile(r"^Processing batch (\d+)/(\d+)$", re.MULTILINE)
MISSING_LAND = 'Land "%s" not found'
# --- lines added by C4f (Q6, Q9) ---------------------------------------------
LLM_VALIDATE_SUMMARY = re.compile(
    r"^Validation LLM terminée: examinées=(\d+), mises à jour=(\d+), "
    r"hors langue=(\d+), modèle=(\S+), force=(True|False), "
    r"issuecrawl=(True|False)$", re.MULTILINE)
LLM_VALIDATE_COUNTS = re.compile(
    r"^\[llm validate\] calls=(\d+) yes=(\d+) no=(\d+) unreadable=(\d+) "
    r"errors=(\d+) budget_skipped=(\d+) prompt_tokens=(\d+) "
    r"completion_tokens=(\d+)$", re.MULTILINE)
SEORANK_STOPPED = re.compile(
    r"^\[seorank\] stopped after (\d+) consecutive failures$", re.MULTILINE)
# --- lines added by C4g (AD2, AD3) --------------------------------------------
MEDIA_FAILED = re.compile(r"^\[(medianalyse|reanalyze)\] (\d+) failed$", re.MULTILINE)
MEDIA_UNEXPECTED = re.compile(
    r"^\[reanalyze\] (\d+) non-conforming media, (\d+) expected: nothing deleted$",
    re.MULTILINE)
# --- the embedding verbs (C4h) -------------------------------------------------
EMBEDDING_CREATED = re.compile(
    r"^Paragraphs created: (\d+), embeddings created: (\d+)$", re.MULTILINE)
EMBEDDING_SENT = re.compile(
    r"^\[embedding generate\] (\d+) texts sent, (\d+) paragraphs without a vector$",
    re.MULTILINE)
SIMILARITIES = re.compile(r"^Similarities stored: (\d+)$", re.MULTILINE)
SIMILARITIES_SPLIT = re.compile(
    r"^(\d+) paires (cosine|cosine_lsh), (\d+) paires verbatim$", re.MULTILINE)
EMBEDDING_DELETED = re.compile(
    r"^Deleted land=(.+): paragraphs=(\d+), embeddings=(\d+), similarities=(\d+)$",
    re.MULTILINE)


def _land(env, name, lang="fr"):
    env["controller"].LandController.create(
        env["core"].Namespace(name=name, desc="contract", lang=[lang]))
    return env["model"].Land.get(env["model"].Land.name == name)


def _page(model, land, url, **fields):
    domain, _ = model.Domain.get_or_create(name=url.split('/')[2])
    return model.Expression.create(land=land, domain=domain, url=url, **fields)


def _fake_analyzer(monkeypatch, sizes=None):
    """Replace the media analyzer: no download, the given sizes per URL."""
    import mwi.media_analyzer as media_analyzer_module

    class FakeAnalyzer:
        def __init__(self, session, config):
            pass

        async def analyze_image(self, url):
            if sizes is None:
                return {}
            width, height = sizes[str(url)]
            return {"width": width, "height": height}

    monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)


def _seorank_ready(env, monkeypatch, answers):
    """A key, no delay, and a SEO Rank call that answers from `answers`."""
    controller, core = env["controller"], env["core"]
    monkeypatch.setattr(controller.settings, "seorank_api_key", "k", raising=False)
    monkeypatch.setattr(core.settings, "seorank_request_delay", 0, raising=False)
    monkeypatch.setattr(core, "fetch_seorank_for_url",
                        lambda url, api_key: answers[url])


def _archived(model, land, count, unwrappable=0):
    """`count` pages filed under web.archive.org, `unwrappable` of them with
    no original URL to extract."""
    domain = model.Domain.create(name="web.archive.org")
    for i in range(count):
        model.Expression.create(
            land=land, domain=domain,
            url="https://web.archive.org/web/20200101000000/https://site%d.example/a" % i)
    for i in range(unwrappable):
        model.Expression.create(land=land, domain=domain,
                                url="https://web.archive.org/web/%d/" % i)


class TestProgressMarkers:
    """The four markers the service turns into a progress value, and the
    batch counter of `land readable`, which it does not read yet."""

    def test_crawl_batch_marker(self, fresh_db, monkeypatch, capsys):
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        land = _land(fresh_db, "contract_crawl")
        _page(m, land, "https://a.example/0", depth=0)
        _page(m, land, "https://a.example/1", depth=1)

        async def worker(expr, dictionary, session, **kwargs):
            return 1

        monkeypatch.setattr(core, "crawl_expression_with_media_analysis", worker)

        controller.LandController.crawl(
            core.Namespace(name="contract_crawl", limit=0, http=None, depth=None))

        found = PROGRESS_MARKERS['crawl'].findall(capsys.readouterr().out)
        assert found == [("1", "0"), ("1", "1")]

    def test_consolidate_batch_marker(self, fresh_db, capsys):
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        land = _land(fresh_db, "contract_consolidate")
        _page(m, land, "https://a.example/page", depth=0, relevance=1,
              readable="A paragraph without any link.", readable_at=datetime.now())

        controller.LandController.consolidate(
            core.Namespace(name="contract_consolidate", limit=0, depth=None, minrel=0))

        found = PROGRESS_MARKERS['consolidate'].findall(capsys.readouterr().out)
        assert found == ["1"]

    def test_seorank_progress_marker(self, fresh_db, monkeypatch, capsys):
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        land = _land(fresh_db, "contract_seorank")
        urls = ["https://a.example/%d" % i for i in range(3)]
        for url in urls:
            _page(m, land, url, http_status="200", relevance=1)
        _seorank_ready(fresh_db, monkeypatch, {url: {"sr_rank": 1} for url in urls})

        controller.LandController.seorank(core.Namespace(
            name="contract_seorank", limit=None, depth=None, http=None,
            minrel=None, force=False))

        found = PROGRESS_MARKERS['seorank'].findall(capsys.readouterr().out)
        assert found == [("3", "3", "100.0")]

    def test_fix_archive_progress_marker(self, fresh_db, capsys):
        """The marker comes every 100 expressions: 100 are needed."""
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        _archived(m, _land(fresh_db, "contract_archive"), 100)

        controller.DbController.fix_archive_domains(
            core.Namespace(dryrun=False, limit=None))

        found = PROGRESS_MARKERS['fix-archive'].findall(capsys.readouterr().out)
        assert found == [("100", "100")]

    def test_readable_batch_marker(self, fresh_db, monkeypatch, capsys):
        """The engine's own form, with the total the crawl marker lacks."""
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        land = _land(fresh_db, "contract_readable")
        _page(m, land, "https://a.example/page", depth=0,
              fetched_at=datetime.now(), http_status="200")
        from mwi.readable_pipeline import MercuryReadablePipeline, MercuryResult

        async def extract(self, url):
            return MercuryResult(title="A title", markdown="A readable text.")

        monkeypatch.setattr(MercuryReadablePipeline, "_extract_with_mercury",
                            extract)

        controller.LandController.readable(core.Namespace(
            name="contract_readable", limit=0, depth=None, merge="smart_merge",
            llm="false"))

        found = READABLE_BATCH.findall(capsys.readouterr().out)
        assert found == [("1", "1")]


class TestExportLine:
    """The record count the service stores with the artifact of an export."""

    def test_land_export_success_line(self, populated_land, capsys):
        controller, core = populated_land["controller"], populated_land["core"]

        controller.LandController.export(core.Namespace(
            name=populated_land["name"], type="pagecsv", minrel=0))

        found = RECORDS_RE.findall(capsys.readouterr().out)
        assert found == ["20"]

    def test_tag_export_success_line(self, fresh_db, capsys):
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        land = _land(fresh_db, "contract_tags")
        expr = _page(m, land, "https://a.example/page", relevance=1)
        tag = m.Tag.create(land=land, name="Topic", parent=None, sorting=1,
                           color="#000000")
        m.TaggedContent.create(tag=tag, expression=expr, text="snippet",
                               from_char=0, to_char=7)

        controller.TagController.export(core.Namespace(
            name="contract_tags", type="content", minrel=None))

        found = RECORDS_RE.findall(capsys.readouterr().out)
        assert found == ["1"]


class TestSummaryLines:
    """The closing count of three verbs, in the engine's own form."""

    def test_crawl_summary_line(self, fresh_db, monkeypatch, capsys):
        controller, core = fresh_db["controller"], fresh_db["core"]
        _land(fresh_db, "contract_crawl_summary")

        async def crawl_land(land, limit, http, depth, **kwargs):
            return 2, 1

        monkeypatch.setattr(core, "crawl_land", crawl_land)

        controller.LandController.crawl(core.Namespace(
            name="contract_crawl_summary", limit=0, http=None, depth=None))

        assert SUMMARY_PROCESSED.findall(capsys.readouterr().out) == [("2", "1")]

    def test_readable_summary_line(self, fresh_db, monkeypatch, capsys):
        controller, core = fresh_db["controller"], fresh_db["core"]
        _land(fresh_db, "contract_readable_summary")

        async def run_readable_pipeline(land, limit, depth, merge, llm, **kwargs):
            return 3, 1

        from mwi import readable_pipeline
        monkeypatch.setattr(readable_pipeline, "run_readable_pipeline",
                            run_readable_pipeline)

        controller.LandController.readable(core.Namespace(
            name="contract_readable_summary", limit=None, depth=None,
            merge="smart_merge", llm="false"))

        assert SUMMARY_PROCESSED.findall(capsys.readouterr().out) == [("3", "1")]

    def test_consolidate_summary_line(self, fresh_db, monkeypatch, capsys):
        controller, core = fresh_db["controller"], fresh_db["core"]
        _land(fresh_db, "contract_consolidate_summary")

        async def consolidate_land(land, *args, **kwargs):
            return 4, 2

        monkeypatch.setattr(core, "consolidate_land", consolidate_land)

        controller.LandController.consolidate(core.Namespace(
            name="contract_consolidate_summary", limit=0, depth=None, minrel=0))

        found = SUMMARY_CONSOLIDATED.findall(capsys.readouterr().out)
        assert found == [("4", "2", "0")]


class TestAddedLines:
    """The lines C4f adds after (or before) the unchanged ones."""

    def test_llm_validate_counts_line(self, fresh_db, monkeypatch, capsys):
        from mwi import llm_openrouter
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        for obj in {id(o): o for o in (controller.settings,
                                       llm_openrouter.settings)}.values():
            monkeypatch.setattr(obj, "openrouter_enabled", True, raising=False)
            monkeypatch.setattr(obj, "openrouter_api_key", "k", raising=False)
            monkeypatch.setattr(obj, "openrouter_model", "org/model", raising=False)
            monkeypatch.setattr(obj, "openrouter_max_calls_per_run", 2, raising=False)
            monkeypatch.setattr(obj, "openrouter_readable_min_chars", 0, raising=False)
        monkeypatch.setattr(llm_openrouter, "_call_count", 0)
        answers = iter(["oui", "peut-être"])
        monkeypatch.setattr(llm_openrouter, "ask_openrouter_yesno",
                            lambda prompt: next(answers))
        land = _land(fresh_db, "contract_validate")
        for i in range(3):
            _page(m, land, "https://a.example/%d" % i, readable="Un texte.")

        controller.LandController.llm_validate(
            core.Namespace(name="contract_validate", limit=None, force=False))

        out = capsys.readouterr().out
        assert LLM_VALIDATE_SUMMARY.findall(out) == [
            ("2", "1", "0", "org/model", "False", "False")]
        assert LLM_VALIDATE_COUNTS.findall(out) == [
            ("2", "1", "0", "1", "0", "1", "0", "0")]
        assert out.index("Validation LLM") < out.index("[llm validate]")

    def test_seorank_stopped_line(self, fresh_db, monkeypatch, capsys):
        controller, core, m = (fresh_db["controller"], fresh_db["core"],
                               fresh_db["model"])
        land = _land(fresh_db, "contract_seorank_stop")
        urls = ["https://a.example/%d" % i for i in range(6)]
        for url in urls:
            _page(m, land, url, http_status="200", relevance=1)
        _seorank_ready(fresh_db, monkeypatch, {url: None for url in urls})

        controller.LandController.seorank(core.Namespace(
            name="contract_seorank_stop", limit=None, depth=None, http=None,
            minrel=None, force=False))

        out = capsys.readouterr().out
        assert SEORANK_STOPPED.findall(out) == ["5"]
        assert out.index("stopped after") < out.index("[seorank] Total processed")


# Each scenario runs the real verb and returns {pattern index: groups}.

def _fix_archive_domains(env, monkeypatch):
    _archived(env["model"], _land(env, "result_archive"), 1, unwrappable=1)
    env["controller"].DbController.fix_archive_domains(
        env["core"].Namespace(dryrun=False, limit=None))
    return {0: ("2",), 1: ("1",), 2: ("1",)}


def _seorank(env, monkeypatch):
    land = _land(env, "result_seorank")
    urls = ["https://a.example/%d" % i for i in range(3)]
    for url in urls:
        _page(env["model"], land, url, http_status="200", relevance=1)
    _seorank_ready(env, monkeypatch, {urls[0]: {"sr_rank": 1},
                                      urls[1]: {"sr_rank": 2}, urls[2]: None})
    env["controller"].LandController.seorank(env["core"].Namespace(
        name="result_seorank", limit=None, depth=None, http=None, minrel=None,
        force=False))
    return {0: ("3",), 1: ("2",), 2: ("1",)}


def _medianalyse(env, monkeypatch):
    m = env["model"]
    land = _land(env, "result_medianalyse")
    expr = _page(m, land, "https://a.example/page", relevance=1)
    for name in ("one", "two"):
        m.Media.create(expression=expr, url="https://a.example/%s.jpg" % name,
                       type="img")
    _fake_analyzer(monkeypatch)
    env["controller"].LandController.medianalyse(
        env["core"].Namespace(name="result_medianalyse", depth=None, minrel=None))
    return {0: ("2",)}


def _normalize(env, monkeypatch):
    from mwi import url_normalizer
    monkeypatch.setattr(url_normalizer.settings, 'url_normalization',
                        {'force_https': True, 'strip_www': True,
                         'trailing_slash': 'strip'}, raising=False)
    m = env["model"]
    land = _land(env, "result_normalize")
    _page(m, land, "http://www.a.example/solo", depth=0)
    _page(m, land, "https://b.example/x", depth=0)
    _page(m, land, "http://www.b.example/x", depth=0)
    env["controller"].LandController.normalize(
        env["core"].Namespace(force=True, name="result_normalize"))
    return {0: ("1",), 1: ("1",)}


def _media_land(env, name):
    """One page, two analysed media sharing both fingerprints, one pending."""
    m = env["model"]
    land = _land(env, name)
    expr = _page(m, land, "https://%s.example/page" % name.replace("_", "-"))
    base = "https://%s.example/" % name.replace("_", "-")
    for media_name, width, height in (("big", 1200, 900), ("small", 50, 50)):
        m.Media.create(expression=expr, url=base + media_name + ".jpg", type="img",
                       width=width, height=height, file_size=1000, format="JPEG",
                       image_hash="same", perceptual_hash="ffff0000ffff0000",
                       analyzed_at=datetime.now())
    m.Media.create(expression=expr, url=base + "pending.jpg", type="img")
    return base


def _media_stats(env, monkeypatch):
    _media_land(env, "result_stats")
    env["controller"].LandController.media_stats(
        env["core"].Namespace(name="result_stats", near=0))
    return {0: ("3", "2", "0"), 1: ("1", "2"), 2: ("1", "2"), 3: ("0", "1", "2")}


def _media_preview_deletion(env, monkeypatch):
    _media_land(env, "result_preview")
    env["controller"].LandController.preview_deletion(
        env["core"].Namespace(name="result_preview", minwidth=200, minheight=200))
    return {0: ("1", "1")}


def _media_reanalyze(env, monkeypatch):
    base = _media_land(env, "result_reanalyze")
    _fake_analyzer(monkeypatch, sizes={base + "big.jpg": (1200, 900),
                                       base + "small.jpg": (50, 50),
                                       base + "pending.jpg": (800, 600)})
    # fresh_db answers yes to every confirmation.
    env["controller"].LandController.reanalyze(env["core"].Namespace(
        name="result_reanalyze", minwidth=200, minheight=200, suppress=True))
    return {0: ("3",), 1: ("1",)}


def _relemm(env, monkeypatch):
    m, controller, core = env["model"], env["controller"], env["core"]
    controller.LandController.create(
        core.Namespace(name="result_relemm", desc="contract", lang=["fr", "en"]))
    controller.LandController.addterm(core.Namespace(land="result_relemm",
                                                     terms="test, keyword"))
    m.Word.create(term="orphan", lemma="orphan", lang="fr")
    controller.LandController.relemm(core.Namespace(name="result_relemm"))
    return {0: ("2", "fr, en"), 1: ("1",)}


SCENARIOS = {
    'fix-archive-domains': _fix_archive_domains,
    'seorank': _seorank,
    'medianalyse': _medianalyse,
    'normalize': _normalize,
    'media-stats': _media_stats,
    'media-preview-deletion': _media_preview_deletion,
    'media-reanalyze': _media_reanalyze,
    'relemm': _relemm,
}


def _no_criteria(env, monkeypatch):
    """Neither a flag nor a setting gives a deletion criterion."""
    controller = env["controller"]
    for name in ("media_min_width", "media_min_height", "media_max_file_size"):
        monkeypatch.setattr(controller.settings, name, 0, raising=False)
    _media_land(env, "literal_preview")
    controller.LandController.preview_deletion(
        env["core"].Namespace(name="literal_preview", minwidth=0, minheight=0))


def _nothing_to_suppress(env, monkeypatch):
    """Every media conforms once re-analyzed."""
    base = _media_land(env, "literal_reanalyze")
    _fake_analyzer(monkeypatch, sizes={base + name + ".jpg": (1200, 900)
                                       for name in ("big", "small", "pending")})
    env["controller"].LandController.reanalyze(env["core"].Namespace(
        name="literal_reanalyze", minwidth=200, minheight=200, suppress=True))


LITERAL_SCENARIOS = {
    'media-preview-deletion': _no_criteria,
    'media-reanalyze': _nothing_to_suppress,
}


class TestResultLines:
    """The result dict the service extracts from the end of a finished job."""

    # Ids are prefixed: a bare `seorank` id is a keyword that
    # conftest.pytest_runtest_setup reads as the marker of a test that needs
    # a SEO Rank key, and skips.
    @pytest.mark.parametrize('kind', sorted(RESULT_PATTERNS),
                             ids=lambda kind: 'parser_' + kind)
    def test_result_line_matches_the_pilot_parser(self, kind, fresh_db,
                                                  monkeypatch, capsys):
        expected = SCENARIOS[kind](fresh_db, monkeypatch)
        out = capsys.readouterr().out

        found = {}
        for index, pattern in enumerate(RESULT_PATTERNS[kind]):
            match = re.search(pattern, out)
            found[index] = match.groups() if match else None
        assert found == expected, out

    @pytest.mark.parametrize('kind', sorted(RESULT_LITERALS),
                             ids=lambda kind: 'literal_' + kind)
    def test_fixed_line_matches_the_pilot_parser(self, kind, fresh_db,
                                                 monkeypatch, capsys):
        LITERAL_SCENARIOS[kind](fresh_db, monkeypatch)
        out = capsys.readouterr().out

        assert RESULT_LITERALS[kind] in out, out


class TestMediaLines:
    """The lines added by C4g, after the ones the service already reads."""

    def test_the_failures_close_both_reports(self, fresh_db, monkeypatch, capsys):
        _medianalyse(fresh_db, monkeypatch)
        assert MEDIA_FAILED.findall(capsys.readouterr().out) == [("medianalyse", "0")]
        _media_reanalyze(fresh_db, monkeypatch)
        assert MEDIA_FAILED.findall(capsys.readouterr().out) == [("reanalyze", "0")]

    def test_another_count_than_the_preview_is_said(self, fresh_db, monkeypatch, capsys):
        _media_land(fresh_db, "result_unexpected")
        fresh_db["controller"].LandController.reanalyze(fresh_db["core"].Namespace(
            name="result_unexpected", minwidth=200, minheight=200, suppress=True,
            expect="4"))
        assert MEDIA_UNEXPECTED.findall(capsys.readouterr().out) == [("1", "4")]


class TestEmbeddingLines:
    """The lines of the embedding verbs, read by the service since C4h."""

    def test_each_report(self, fresh_db, monkeypatch, capsys):
        controller, core = fresh_db["controller"].EmbeddingController, fresh_db["core"]
        monkeypatch.setattr(fresh_db["controller"].settings, "embed_provider", "fake")
        land = _land(fresh_db, "result_embedding")
        for n, readable in enumerate(("mot " * 60, "mot " * 60, "sujet " * 60)):
            _page(fresh_db["model"], land, "https://embedding.example/%d" % n,
                  readable=readable)
        capsys.readouterr()

        controller.generate(core.Namespace(name="result_embedding", maxtexts="9"))
        out = capsys.readouterr().out
        assert EMBEDDING_CREATED.findall(out) == [("3", "3")], out
        assert EMBEDDING_SENT.findall(out) == [("2", "0")], out

        controller.similarity(core.Namespace(
            name="result_embedding", method="cosine", threshold=0.0))
        out = capsys.readouterr().out
        assert SIMILARITIES.findall(out) == ["3"], out
        assert SIMILARITIES_SPLIT.findall(out) == [("2", "cosine", "1")], out

        controller.reset(core.Namespace(name="result_embedding", force=True))
        out = capsys.readouterr().out
        assert EMBEDDING_DELETED.findall(out) == [("result_embedding", "3", "3", "3")], out


# Each verb is run on a land that does not exist, with what it checks before
# the land made ready: the SEO Rank key, the OpenRouter judge.

def _medianalyse_absent(env, monkeypatch, name):
    env["controller"].LandController.medianalyse(
        env["core"].Namespace(name=name, depth=None, minrel=None))


def _seorank_absent(env, monkeypatch, name):
    monkeypatch.setattr(env["controller"].settings, "seorank_api_key", "k",
                        raising=False)
    env["controller"].LandController.seorank(env["core"].Namespace(
        name=name, limit=None, depth=None, http=None, minrel=None, force=False))


def _llm_validate_absent(env, monkeypatch, name):
    settings = env["controller"].settings
    monkeypatch.setattr(settings, "openrouter_enabled", True, raising=False)
    monkeypatch.setattr(settings, "openrouter_api_key", "k", raising=False)
    monkeypatch.setattr(settings, "openrouter_model", "org/model",
                        raising=False)
    env["controller"].LandController.llm_validate(
        env["core"].Namespace(name=name, limit=None, force=False))


MISSING_LAND_SCENARIOS = {
    'medianalyse': _medianalyse_absent,
    'seorank': _seorank_absent,
    'llm validate': _llm_validate_absent,
}


class TestMissingLandMessage:
    """Three verbs said it their own way (`introuvable`, `non trouvé`,
    `[seorank] Error: Land ...`) where every other verb prints one line."""

    # Prefixed ids, as above: a bare `seorank` id would skip the test.
    @pytest.mark.parametrize('verb', sorted(MISSING_LAND_SCENARIOS),
                             ids=lambda verb: 'verb_' + verb.replace(' ', '_'))
    def test_one_wording(self, verb, fresh_db, monkeypatch, capsys):
        MISSING_LAND_SCENARIOS[verb](fresh_db, monkeypatch, "absent_land")
        out = capsys.readouterr().out

        assert MISSING_LAND % "absent_land" in out.splitlines(), out
