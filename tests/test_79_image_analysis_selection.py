"""`land medianalyse` takes images only, and exactly those asked for."""
import random
import string
from datetime import datetime, timedelta

import pytest


def _name():
    return "land_" + "".join(random.choices(string.ascii_lowercase, k=8))


@pytest.fixture
def corpus(fresh_db, monkeypatch):
    """Seven files on two pages; what the analyzer is asked for lands in `asked`.

    | file        | page | state                        |
    | never       | near | never analyzed               |
    | failed      | near | failed yesterday             |
    | done        | near | analyzed two days ago        |
    | never_deep  | deep | never analyzed               |
    | failed_old  | deep | failed three days ago        |
    | sound, film | near | never analyzed, not an image |
    """
    core, controller, model = fresh_db["core"], fresh_db["controller"], fresh_db["model"]
    name = _name()
    controller.LandController.create(core.Namespace(name=name, desc="d", lang=["fr"]))
    land = model.Land.get(model.Land.name == name)
    domain = model.Domain.create(name="images.example")
    near = model.Expression.create(land=land, domain=domain, depth=0, relevance=5,
                                   url="https://images.example/near")
    deep = model.Expression.create(land=land, domain=domain, depth=2, relevance=0,
                                   url="https://images.example/deep")
    now = datetime.now()
    rows = {
        "done": (near, "img", now - timedelta(days=2), None),
        "failed": (near, "img", now - timedelta(days=1), "refused"),
        "never": (near, "img", None, None),
        "failed_old": (deep, "img", now - timedelta(days=3), "refused"),
        "never_deep": (deep, "img", None, None),
        "sound": (near, "audio", None, None),
        "film": (near, "video", None, None),
    }
    ids = {key: model.Media.create(expression=page, type=kind, analyzed_at=at,
                                   analysis_error=error,
                                   url=f"https://images.example/{key}").id
           for key, (page, kind, at, error) in rows.items()}
    asked = []

    class FakeAnalyzer:
        def __init__(self, session, config):
            pass

        async def analyze_image(self, url):
            asked.append(str(url).rsplit("/", 1)[1])
            error = "refused" if asked[-1].startswith("failed") else None
            return {"error": error, "width": 10, "height": 10, "file_size": 5}

    import mwi.media_analyzer as media_analyzer_module
    monkeypatch.setattr(media_analyzer_module, "MediaAnalyzer", FakeAnalyzer)

    def run(verb="medianalyse", **options):
        args = core.Namespace(**{"name": name, "depth": None, "minrel": None, "missing": False,
                                 "limit": None, "path": None, **options})
        return getattr(controller.LandController, verb)(args)

    return {**fresh_db, "name": name, "ids": ids, "asked": asked, "run": run}


def test_only_images_are_taken(corpus, capsys):
    assert corpus["run"]() == 1
    assert sorted(corpus["asked"]) == ["done", "failed", "failed_old", "never", "never_deep"]
    out = capsys.readouterr().out.splitlines()
    assert "Analyse terminée : 5 médias traités" in out
    model = corpus["model"]
    assert model.Media.get_by_id(corpus["ids"]["sound"]).analyzed_at is None


def test_missing_takes_the_never_analyzed_then_the_failed(corpus):
    """The contra-proof of the card: an image already analyzed is never taken again."""
    assert corpus["run"](missing=True) == 1
    assert corpus["asked"] == ["never", "never_deep", "failed_old", "failed"]


def test_a_limit_takes_the_most_useful_first(corpus):
    assert corpus["run"](limit=3) == 1
    assert corpus["asked"] == ["never", "never_deep", "failed_old"]


def test_batches_never_take_the_same_failure_twice_in_a_row(corpus):
    """The oldest failure first: a dead address does not block the batches."""
    corpus["run"](missing=True, limit=3)
    corpus["asked"].clear()
    corpus["run"](missing=True, limit=3)
    assert corpus["asked"] == ["failed", "failed_old"]


def test_every_filter_narrows_the_others(corpus):
    assert corpus["run"](missing=True, depth=0, minrel=1) == 1
    assert corpus["asked"] == ["never", "failed"]


def _file(tmp_path, *numbers):
    path = tmp_path / "numbers.txt"
    path.write_text("".join(f"{n}\n" for n in numbers), encoding="utf-8")
    return str(path)


def test_a_list_takes_its_images_and_says_what_it_leaves(corpus, tmp_path, capsys):
    ids = corpus["ids"]
    path = _file(tmp_path, ids["done"], ids["never"], ids["sound"], 999999)
    assert corpus["run"](path=path) == 1
    assert corpus["asked"] == ["never", "done"]
    out = capsys.readouterr().out.splitlines()
    assert "[medianalyse] 2 of the 4 numbers are no image of this selection" in out


def test_a_list_goes_with_missing_and_a_limit(corpus, tmp_path):
    ids = corpus["ids"]
    path = _file(tmp_path, ids["done"], ids["failed"], ids["failed_old"])
    assert corpus["run"](path=path, missing=True, limit=1) == 1
    assert corpus["asked"] == ["failed_old"]


@pytest.mark.parametrize("content", ["", "12\nabc\n"])
def test_an_unreadable_list_analyzes_nothing(corpus, tmp_path, content):
    path = tmp_path / "numbers.txt"
    path.write_text(content, encoding="utf-8")
    assert corpus["run"](path=str(path)) == 0
    assert corpus["run"](path=str(tmp_path / "absent.txt")) == 0
    assert corpus["asked"] == []


def test_the_progress_gives_its_total(corpus, capsys):
    corpus["run"](missing=True, limit=2)
    lines = [line for line in capsys.readouterr().out.splitlines() if "progress" in line]
    assert lines == ["Image progress: 0/2 images", "Image progress: 1/2 images",
                     "Image progress: 2/2 images"]


def test_the_progress_of_a_long_analysis_stays_under_a_thousand_lines(corpus, monkeypatch, capsys):
    core = corpus["core"]
    # Numbers of no image: each is passed, only the lines are looked at.
    monkeypatch.setattr(core, "image_selection", lambda *a: list(range(100001, 102502)))
    corpus["run"]()
    lines = [line for line in capsys.readouterr().out.splitlines() if "progress" in line]
    assert len(lines) <= 1001
    assert (lines[0], lines[-1]) == ("Image progress: 0/2501 images",
                                     "Image progress: 2501/2501 images")


def test_nothing_to_take_is_said(corpus, capsys):
    assert corpus["run"](minrel=99) == 1
    assert "Analyse terminée : 0 médias traités" in capsys.readouterr().out


def test_an_image_removed_meanwhile_is_passed(corpus, monkeypatch, capsys):
    """The trash may take the page of an image while the analysis runs."""
    model, ids = corpus["model"], corpus["ids"]
    import mwi.media_analyzer as media_analyzer_module
    former = media_analyzer_module.MediaAnalyzer.analyze_image

    async def analyze_and_remove(self, url):
        model.Media.delete().where(model.Media.id == ids["never_deep"]).execute()
        return await former(self, url)

    monkeypatch.setattr(media_analyzer_module.MediaAnalyzer, "analyze_image", analyze_and_remove)
    assert corpus["run"](missing=True) == 1
    assert corpus["asked"] == ["never", "failed_old", "failed"]
    assert "Analyse terminée : 3 médias traités" in capsys.readouterr().out


def test_the_resumed_analysis_and_the_preview_count_images_only(corpus, capsys):
    assert corpus["run"]("preview_deletion", minwidth=200) == 1
    assert "(2 not yet analyzed" in capsys.readouterr().out
    assert corpus["run"]("reanalyze") == 1
    assert sorted(corpus["asked"]) == ["done", "failed", "failed_old", "never", "never_deep"]


def test_the_command_line_reads_the_options(monkeypatch, fresh_db):
    import mwi.cli as cli
    seen = {}
    monkeypatch.setattr(cli.LandController, "medianalyse",
                        staticmethod(lambda args: seen.update(vars(args)) or 1))
    monkeypatch.setattr("sys.argv", ["mywi.py", "land", "medianalyse", "--name=x",
                                     "--missing", "--limit=5", "--path=numbers.txt"])
    assert cli.command_input() == 1
    assert (seen["missing"], seen["limit"], seen["path"]) == (True, 5, "numbers.txt")
