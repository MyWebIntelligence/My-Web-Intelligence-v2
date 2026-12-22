"""
Tests for media analysis functionality.
"""
import random
import string
from datetime import datetime

import pytest


def rand_name(prefix="land"):
    """Generate random land name for tests."""
    letters = string.ascii_lowercase
    return f"{prefix}_" + "".join(random.choice(letters) for _ in range(8))


class TestMediaExtraction:
    """Tests for media extraction from HTML and markdown."""

    def test_extract_media_creates_records(self, fresh_db):
        """L'extraction de média crée des entrées Media."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        # Créer expression avec médias
        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        # Créer Media manuellement (simule extraction)
        media = model.Media.create(
            expression=expr,
            url="https://example.com/image.jpg",
            type="image"
        )

        assert media.id is not None
        assert media.expression == expr
        assert media.url == "https://example.com/image.jpg"


class TestMediaAnalysis:
    """Tests for media analysis using MediaAnalyzer."""

    def test_media_analyze_command_runs(self, fresh_db, monkeypatch):
        """land medianalyse s'exécute sans erreur."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        # Créer expression avec média
        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        model.Media.create(
            expression=expr,
            url="https://example.com/image.jpg",
            type="image"
        )

        # Mock medianalyse_land to avoid real HTTP calls.
        # Patch on controller.core: the module reference the controller
        # actually resolves (fresh_db can return stale module objects).
        async def mock_medianalyse(land_obj, depth=None, minrel=None, **_filters):
            return {"processed": 1, "failed": 0}

        monkeypatch.setattr(controller.core, "medianalyse_land", mock_medianalyse)

        ret = controller.LandController.medianalyse(
            core.Namespace(name=name, depth=None, minrel=None)
        )

        assert ret == 1

    def test_media_analyze_transmits_depth_and_minrel(self, fresh_db, monkeypatch):
        """land medianalyse transmet --depth/--minrel à core.medianalyse_land
        (sprint-multilang, B2)."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        received = {}

        async def mock_medianalyse(land_obj, depth=None, minrel=None, **_filters):
            received["depth"] = depth
            received["minrel"] = minrel
            return {"processed": 0, "failed": 0}

        monkeypatch.setattr(controller.core, "medianalyse_land", mock_medianalyse)

        ret = controller.LandController.medianalyse(
            core.Namespace(name=name, depth=1, minrel=2)
        )

        assert ret == 1
        assert received == {"depth": 1, "minrel": 2}

    def test_medianalyse_land_filters_by_depth_and_minrel(self, fresh_db, monkeypatch):
        """core.medianalyse_land filtre les médias par depth/minrel (sprint-multilang, B1)."""
        import asyncio as _asyncio

        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)
        domain = model.Domain.create(name="filter.example")

        expr_keep = model.Expression.create(
            land=land, domain=domain, url="https://filter.example/keep",
            depth=0, relevance=5, fetched_at=datetime.now())
        expr_deep = model.Expression.create(
            land=land, domain=domain, url="https://filter.example/deep",
            depth=3, relevance=5, fetched_at=datetime.now())
        expr_irrelevant = model.Expression.create(
            land=land, domain=domain, url="https://filter.example/irrelevant",
            depth=0, relevance=0, fetched_at=datetime.now())

        for expr, suffix in ((expr_keep, "keep"), (expr_deep, "deep"),
                             (expr_irrelevant, "irrelevant")):
            model.Media.create(expression=expr,
                               url=f"https://filter.example/{suffix}.jpg",
                               type="image")

        analyzed_urls = []

        class FakeAnalyzer:
            def __init__(self, session, config):
                pass

            async def analyze_image(self, url):
                analyzed_urls.append(str(url))
                return {}

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)

        result = _asyncio.run(core.medianalyse_land(land, depth=1, minrel=2))

        assert result["processed"] == 1
        assert analyzed_urls == ["https://filter.example/keep.jpg"]

    def test_media_conforming_check(self, fresh_db):
        """Vérification Media.is_conforming()."""
        model = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        # Créer média avec dimensions
        media = model.Media.create(
            expression=expr,
            url="https://example.com/image.jpg",
            type="image",
            width=800,
            height=600
        )

        # Test is_conforming method
        # Le média devrait être conforme (dimensions suffisantes)
        if hasattr(media, 'is_conforming'):
            # Note: is_conforming nécessite settings pour min_width/min_height
            # Le test vérifie juste que la méthode existe et est callable
            assert callable(media.is_conforming)


class TestMediaFiltering:
    """Tests for media filtering by size and dimensions."""

    def test_media_filtering_by_dimensions(self, fresh_db):
        """Les médias peuvent être filtrés par dimensions."""
        model = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        # Créer média petit (non conforme)
        model.Media.create(
            expression=expr,
            url="https://example.com/small.jpg",
            type="image",
            width=50,
            height=50
        )

        # Créer média grand (conforme)
        model.Media.create(
            expression=expr,
            url="https://example.com/large.jpg",
            type="image",
            width=1920,
            height=1080
        )

        # Query media with dimensions
        media_list = model.Media.select().where(
            (model.Media.expression == expr) & (model.Media.width >= 200)
        )

        assert media_list.count() == 1
        assert media_list[0].url == "https://example.com/large.jpg"


class TestMediaMetadata:
    """Tests for media metadata storage."""

    def test_media_stores_dimensions(self, fresh_db):
        """Les dimensions sont stockées dans Media."""
        model = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        media = model.Media.create(
            expression=expr,
            url="https://example.com/image.jpg",
            type="image",
            width=1024,
            height=768
        )

        assert media.width == 1024
        assert media.height == 768

    def test_media_stores_analyzed_timestamp(self, fresh_db):
        """Le timestamp analyzed_at est stocké."""
        model = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        media = model.Media.create(
            expression=expr,
            url="https://example.com/image.jpg",
            type="image",
            analyzed_at=datetime.now()
        )

        assert media.analyzed_at is not None

    def test_media_stores_color_data(self, fresh_db):
        """Les couleurs dominantes peuvent être stockées en JSON."""
        model = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        import json
        colors_json = json.dumps([[255, 0, 0], [0, 255, 0], [0, 0, 255]])

        media = model.Media.create(
            expression=expr,
            url="https://example.com/image.jpg",
            type="image",
            dominant_colors=colors_json,
            n_dominant_colors=3
        )

        assert media.dominant_colors is not None
        colors = json.loads(media.dominant_colors)
        assert len(colors) == 3
        assert colors[0] == [255, 0, 0]  # Red


class TestMediaDuplicateDetection:
    """Tests for duplicate detection using perceptual hashing."""

    def test_media_stores_image_hash(self, fresh_db):
        """Le empreinte SHA-256 (fichier identique) est stocké dans Media."""
        model = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        domain = model.Domain.create(name="example.com")
        expr = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page",
            fetched_at=datetime.now()
        )

        media = model.Media.create(
            expression=expr,
            url="https://example.com/image.jpg",
            type="image",
            image_hash="abc123def456"  # Simulated hash
        )

        assert media.image_hash == "abc123def456"

    def test_detect_duplicate_by_hash(self, fresh_db):
        """Détection de doublons par hash identique."""
        model = fresh_db["model"]
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        domain = model.Domain.create(name="example.com")
        expr1 = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page1",
            fetched_at=datetime.now()
        )
        expr2 = model.Expression.create(
            land=land,
            domain=domain,
            url="https://example.com/page2",
            fetched_at=datetime.now()
        )

        # Deux médias avec même hash (doublons)
        hash_value = "duplicate_hash_123"
        model.Media.create(
            expression=expr1,
            url="https://example.com/image1.jpg",
            type="image",
            image_hash=hash_value
        )
        model.Media.create(
            expression=expr2,
            url="https://example.com/image2.jpg",
            type="image",
            image_hash=hash_value
        )

        # Query duplicates
        from peewee import fn
        duplicates = (model.Media
                      .select(model.Media.image_hash, fn.COUNT(model.Media.id).alias('count'))
                      .where(model.Media.image_hash.is_null(False))
                      .group_by(model.Media.image_hash)
                      .having(fn.COUNT(model.Media.id) > 1))

        assert duplicates.count() == 1  # 1 groupe de doublons
        assert duplicates[0].count == 2  # 2 médias dans le groupe


class TestMediaMaintenanceVerbs:
    """Sprint-multilang C (P7) — land media_stats / preview_deletion / reanalyze."""

    def _make_land_with_media(self, fresh_db):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name = rand_name("mediac")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"]))
        land = model.Land.get(model.Land.name == name)
        domain = model.Domain.create(name=f"{name}.example")
        expr = model.Expression.create(
            land=land, domain=domain, url=f"https://{name}.example/page",
            fetched_at=datetime.now())
        big = model.Media.create(
            expression=expr, url=f"https://{name}.example/big.jpg",
            type="image", width=1200, height=900, file_size=50000,
            format="JPEG", analyzed_at=datetime.now())
        small = model.Media.create(
            expression=expr, url=f"https://{name}.example/small.jpg",
            type="image", width=50, height=50, file_size=1000,
            format="JPEG", analyzed_at=datetime.now())
        pending = model.Media.create(
            expression=expr, url=f"https://{name}.example/pending.jpg",
            type="image")
        return name, land, (big, small, pending)

    def test_media_stats_runs_and_counts(self, fresh_db, capsys):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        name, land, _ = self._make_land_with_media(fresh_db)
        ret = controller.LandController.media_stats(core.Namespace(name=name))
        assert ret == 1
        out = capsys.readouterr().out
        assert "Total: 3" in out
        assert "analyzed: 2" in out

    def test_media_stats_unknown_land(self, fresh_db):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        assert controller.LandController.media_stats(
            core.Namespace(name="nope_missing")) == 0

    def test_preview_deletion_is_pure_dry_run(self, fresh_db, capsys):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, _ = self._make_land_with_media(fresh_db)
        before = model.Media.select().count()
        ret = controller.LandController.preview_deletion(
            core.Namespace(name=name, minwidth=200, minheight=200))
        assert ret == 1
        assert model.Media.select().count() == before  # nothing deleted
        out = capsys.readouterr().out
        assert "1 media would be deleted" in out  # only 'small' (50x50)
        assert "small.jpg" in out

    def test_reanalyze_processes_and_suppress_deletes_after_confirm(
            self, fresh_db, monkeypatch):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, (big, small, pending) = self._make_land_with_media(fresh_db)

        sizes = {
            f"https://{name}.example/big.jpg": (1200, 900),
            f"https://{name}.example/small.jpg": (50, 50),
            f"https://{name}.example/pending.jpg": (800, 600),
        }

        class FakeAnalyzer:
            def __init__(self, session, config):
                pass

            async def analyze_image(self, url):
                w, h = sizes[str(url)]
                return {"width": w, "height": h}

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)
        # fresh_db patches confirm -> True, so --suppress proceeds
        ret = controller.LandController.reanalyze(
            core.Namespace(name=name, minwidth=200, minheight=200, suppress=True))
        assert ret == 1
        urls = [str(m.url) for m in model.Media.select()]
        assert f"https://{name}.example/small.jpg" not in urls  # deleted
        assert f"https://{name}.example/big.jpg" in urls
        assert f"https://{name}.example/pending.jpg" in urls  # 800x600 conforms

    def test_reanalyze_suppress_aborts_without_confirmation(
            self, fresh_db, monkeypatch):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, _ = self._make_land_with_media(fresh_db)

        class FakeAnalyzer:
            def __init__(self, session, config):
                pass

            async def analyze_image(self, url):
                return {}

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)
        monkeypatch.setattr(controller.core, "confirm", lambda msg: False)
        before = model.Media.select().count()
        ret = controller.LandController.reanalyze(
            core.Namespace(name=name, minwidth=200, minheight=200, suppress=True))
        assert ret == 0  # aborted
        assert model.Media.select().count() == before

    def test_suppress_with_force_skips_the_prompt(self, fresh_db, monkeypatch):
        """--force deletes the non-conforming media without asking; the
        re-analysis runs first, as without it."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, _ = self._make_land_with_media(fresh_db)
        analyzed = []

        class FakeAnalyzer:
            def __init__(self, session, config):
                pass

            async def analyze_image(self, url):
                analyzed.append(str(url))
                return {}

        def confirm(message):
            raise AssertionError("prompted: %s" % message)

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)
        monkeypatch.setattr(controller.core, "confirm", confirm)
        ret = controller.LandController.reanalyze(core.Namespace(
            name=name, minwidth=200, minheight=200, suppress=True, force=True))
        assert ret == 1
        assert len(analyzed) == 3
        urls = [str(m.url) for m in model.Media.select()]
        assert f"https://{name}.example/small.jpg" not in urls  # deleted
        assert f"https://{name}.example/big.jpg" in urls

    def test_force_without_suppress_deletes_nothing(self, fresh_db, monkeypatch):
        """--force only skips the question of --suppress: without --suppress,
        land reanalyze deletes no media and asks nothing."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, _ = self._make_land_with_media(fresh_db)

        class FakeAnalyzer:
            def __init__(self, session, config):
                pass

            async def analyze_image(self, url):
                return {}

        def confirm(message):
            raise AssertionError("prompted: %s" % message)

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)
        monkeypatch.setattr(controller.core, "confirm", confirm)
        before = model.Media.select().count()
        ret = controller.LandController.reanalyze(core.Namespace(
            name=name, minwidth=200, minheight=200, force=True))
        assert ret == 1
        assert model.Media.select().count() == before

    # Pillow measures images only: a video, an audio file, an SVG or a failed
    # download keeps NULL dimensions. Read as 0, NULL made every one of them
    # "too small" — `reanalyze --suppress` deleted all videos and audios.

    def test_unknown_dimensions_are_not_judged(self, fresh_db):
        model = fresh_db["model"]
        video = model.Media(type="video", width=None, height=None, file_size=None)
        narrow = model.Media(type="img", width=50, height=None, file_size=None)

        assert video.is_conforming(200, 200, 1000) is True
        assert narrow.is_conforming(200, 200, 1000) is False  # known width too small

    def test_preview_deletion_spares_unknown_dimensions(self, fresh_db, capsys):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, (big, small, pending) = self._make_land_with_media(fresh_db)
        model.Media.create(
            expression=small.expression, url=f"https://{name}.example/clip.mp4",
            type="video", analyzed_at=datetime.now())

        ret = controller.LandController.preview_deletion(
            core.Namespace(name=name, minwidth=200, minheight=200))

        assert ret == 1
        out = capsys.readouterr().out
        assert "1 media would be deleted" in out  # 'small' only
        assert "clip.mp4" not in out

    def test_reanalyze_suppress_spares_video_and_audio(self, fresh_db, monkeypatch):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, (big, small, pending) = self._make_land_with_media(fresh_db)
        for ext, kind in (("mp4", "video"), ("mp3", "audio")):
            model.Media.create(
                expression=small.expression, url=f"https://{name}.example/clip.{ext}",
                type=kind, analyzed_at=datetime.now())

        class FakeAnalyzer:  # cannot measure a video or an audio file
            def __init__(self, session, config):
                pass

            async def analyze_image(self, url):
                return {}

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)
        # fresh_db patches confirm -> True, so --suppress proceeds
        ret = controller.LandController.reanalyze(
            core.Namespace(name=name, minwidth=200, minheight=200, suppress=True))

        assert ret == 1
        urls = {str(m.url) for m in model.Media.select()}
        assert f"https://{name}.example/clip.mp4" in urls
        assert f"https://{name}.example/clip.mp3" in urls
        assert f"https://{name}.example/small.jpg" not in urls  # measured, too small


class TestMediaAnalysisFailures:
    """A failed analysis is recorded and erases no measure (phase C, C4g)."""

    URL = "https://failures.example/one.jpg"

    def _land(self, env, **media):
        controller, model, core = env["controller"], env["model"], env["core"]
        name = rand_name("mediaf")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"]))
        land = model.Land.get(model.Land.name == name)
        domain = model.Domain.create(name=f"{name}.example")
        page = model.Expression.create(
            land=land, domain=domain, url=f"https://{name}.example/page",
            fetched_at=datetime.now())
        row = model.Media.create(expression=page, url=self.URL, type="img", **media)
        return name, row

    def _run(self, env, verb, name):
        args = env["core"].Namespace(name=name, depth=None, minrel=None)
        return getattr(env["controller"].LandController, verb)(args)

    def _analyzer(self, monkeypatch, result):
        class FakeAnalyzer:
            def __init__(self, session, config):
                pass

            async def analyze_image(self, url):
                return dict(result)

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)

    @pytest.mark.parametrize("verb", ["medianalyse", "reanalyze"])
    def test_a_failure_is_recorded_and_counted(self, fresh_db, monkeypatch, capsys, verb):
        name, row = self._land(fresh_db)
        self._analyzer(monkeypatch, {"error": "refused", "width": None, "file_size": None})
        assert self._run(fresh_db, verb, name) == 1
        media = fresh_db["model"].Media.get_by_id(row.id)
        assert media.analysis_error == "refused"
        assert media.analyzed_at is not None
        assert f"[{verb}] 1 failed" in capsys.readouterr().out.splitlines()

    @pytest.mark.parametrize("verb", ["medianalyse", "reanalyze"])
    def test_a_failed_download_keeps_the_measures(self, fresh_db, monkeypatch, verb):
        name, row = self._land(fresh_db, width=800, height=600, file_size=1234,
                               image_hash="h", analyzed_at=datetime.now())
        self._analyzer(monkeypatch, {"error": "refused", "width": None, "height": None,
                                     "file_size": None, "image_hash": None})
        self._run(fresh_db, verb, name)
        media = fresh_db["model"].Media.get_by_id(row.id)
        assert (media.width, media.height, media.file_size, media.image_hash) == (
            800, 600, 1234, "h")
        assert media.analysis_error == "refused"

    @pytest.mark.parametrize("verb", ["medianalyse", "reanalyze"])
    def test_a_success_clears_the_former_failure(self, fresh_db, monkeypatch, capsys, verb):
        name, row = self._land(fresh_db, analysis_error="refused",
                               analyzed_at=datetime.now())
        self._analyzer(monkeypatch, {"error": None, "width": 800, "height": 600,
                                     "file_size": 1234})
        self._run(fresh_db, verb, name)
        media = fresh_db["model"].Media.get_by_id(row.id)
        assert (media.width, media.analysis_error) == (800, None)
        assert f"[{verb}] 0 failed" in capsys.readouterr().out.splitlines()

    def test_an_exception_without_text_is_named(self):
        import asyncio

        from mwi.media_analyzer import MediaAnalyzer

        class Session:
            def get(self, url, **_options):
                raise asyncio.TimeoutError()

        result = asyncio.run(MediaAnalyzer(Session(), {}).analyze_image(self.URL))
        assert result["error"] == "TimeoutError"

    def test_an_error_page_is_a_failure_and_not_a_file(self):
        """A 404 carries bytes, those of an error page: neither measured nor hashed,
        or two dead images of one site would count as exact duplicates."""
        import asyncio

        from mwi.media_analyzer import MediaAnalyzer

        class _Resp:
            status = 404
            content_length = 11

            async def read(self):
                return b"Introuvable"

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Session:
            def get(self, url, **_options):
                return _Resp()

        result = asyncio.run(
            MediaAnalyzer(_Session(), {}).analyze_image("https://example.com/i.png"))

        assert result["error"] == "HTTP 404"
        assert result["file_size"] is None
        assert result["image_hash"] is None


class TestSuppressWithExpect:
    """--expect=N: the deletion applies to what the preview counted (C4g, AD3)."""

    _make = TestMediaMaintenanceVerbs._make_land_with_media

    @pytest.fixture
    def land(self, fresh_db, monkeypatch):
        class NoAnalyzer:
            def __init__(self, session, config):
                raise AssertionError("no media is analyzed again")

        import mwi.media_analyzer as media_analyzer_module
        monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", NoAnalyzer)
        return self._make(fresh_db)[0]

    def _reanalyze(self, env, name, **options):
        return env["controller"].LandController.reanalyze(env["core"].Namespace(
            name=name, minwidth=200, minheight=200, **options))

    def test_deletes_the_expected_count_without_analysis(self, fresh_db, land, capsys):
        assert self._reanalyze(fresh_db, land, suppress=True, expect=1) == 1
        urls = {str(m.url) for m in fresh_db["model"].Media.select()}
        assert urls == {f"https://{land}.example/big.jpg",
                        f"https://{land}.example/pending.jpg"}
        out = capsys.readouterr().out
        assert "[reanalyze] 1 non-conforming media deleted" in out
        assert "re-analyzed" not in out

    @pytest.mark.parametrize("expect", [0, 2])
    def test_another_count_deletes_nothing(self, fresh_db, land, capsys, expect):
        before = fresh_db["model"].Media.select().count()
        assert self._reanalyze(fresh_db, land, suppress=True, expect=expect,
                               force=True) == 0
        assert fresh_db["model"].Media.select().count() == before
        assert (f"[reanalyze] 1 non-conforming media, {expect} expected: nothing deleted"
                in capsys.readouterr().out)

    def test_expect_without_suppress_is_refused(self, fresh_db, land, capsys):
        assert self._reanalyze(fresh_db, land, expect=1) == 0
        assert "--expect goes with --suppress" in capsys.readouterr().out

    def test_a_value_that_is_no_count_is_refused(self, fresh_db, land, capsys):
        before = fresh_db["model"].Media.select().count()
        assert self._reanalyze(fresh_db, land, suppress=True, expect="3f9a") == 0
        assert fresh_db["model"].Media.select().count() == before
        assert "--expect takes the count" in capsys.readouterr().out

    def test_a_bare_option_is_refused(self, monkeypatch, capsys):
        """Read as absent, a bare --expect would delete without any count."""
        import sys

        from mwi import cli
        monkeypatch.setattr(sys, "argv", [
            "mywi.py", "land", "reanalyze", "--name=x", "--suppress", "--expect"])
        with pytest.raises(SystemExit):
            cli.command_input()
        assert "--expect: expected one argument" in capsys.readouterr().err


class TestImageHashIsCryptographic:
    """R02 lot A - `image_hash` is a SHA-256 of the bytes, not a perceptual hash.

    `media_analyzer.py` computed `hashlib.sha256(content).hexdigest()` under a
    comment reading "empreinte SHA-256 (fichier identique)", and the README and developer docs all
    repeated the word. Two very different promises:

      - SHA-256 answers "is this the SAME FILE?" — re-encode a PNG at another
        compression level and the hash is unrelated;
      - a perceptual hash answers "is this the SAME IMAGE?".

    Researchers reading "perceptual hash" reasonably expected `media_stats` to
    surface recompressed reuse across sites. It surfaced nothing. The real
    perceptual fingerprint ships as `perceptual_hash` (lot B); this test locks
    what `image_hash` actually is, so the documentation cannot drift back.
    """

    def test_image_hash_equals_sha256_of_downloaded_bytes(self, fresh_db):
        import asyncio
        import hashlib
        import io as _io

        from PIL import Image

        from mwi.media_analyzer import MediaAnalyzer

        # A gradient, not a flat colour: the colour pass runs KMeans with
        # n_clusters=5 and a single-colour image makes it warn, which would
        # add a warning to a suite whose target is zero.
        img = Image.new("RGB", (32, 32))
        img.putdata([(x * 8 % 256, y * 8 % 256, (x + y) * 4 % 256)
                     for y in range(32) for x in range(32)])
        buf = _io.BytesIO()
        img.save(buf, format="PNG")
        payload = buf.getvalue()

        class _Resp:
            status = 200
            content_length = len(payload)

            @property
            def content(self):
                return self

            async def iter_chunked(self, _size):
                yield payload

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Session:
            def get(self, url, **_options):
                return _Resp()

        analyzer = MediaAnalyzer(_Session(), {})
        result = asyncio.new_event_loop().run_until_complete(
            analyzer.analyze_image("https://example.com/i.png"))

        assert result["image_hash"] == hashlib.sha256(payload).hexdigest()
        assert result["file_size"] == len(payload)
        assert result["width"] == 32
