"""Exports of chosen pages and of sourced citations (C4j).

`land export --type=selectioncsv|fullselectioncsv` and `tag export --type=citations`
write exactly the numbers of the `--path` file. A missing, empty or unreadable file is
refused: none of them ever falls back on the whole land.
"""
import csv
import glob
import os
import zipfile

import pytest


@pytest.fixture
def coded_land(fresh_db):
    """Two lands; in the first, pages with and without a relevance, title or text."""
    model, core = fresh_db["model"], fresh_db["core"]
    lands = {}
    for name in ("chosen", "other"):
        fresh_db["controller"].LandController.create(
            core.Namespace(name=name, desc="d", lang=["fr"]))
        lands[name] = model.Land.get(model.Land.name == name)
    domain = model.Domain.create(name="journal.example")

    def page(land, slug, **fields):
        return model.Expression.create(
            land=lands[land], domain=domain, url=f"https://journal.example/{slug}", **fields)

    pages = {
        "high": page("chosen", "high", title="Élan", readable="Texte accentué",
                     description="Chapeau", relevance=5, published_at="2020-01-02"),
        "zero": page("chosen", "zero", title="Zéro", readable="Autre", relevance=0),
        "unscored": page("chosen", "unscored"),
        "bare": page("chosen", "bare", relevance=3),
        "other": page("other", "other", title="Voisine", readable="x", relevance=9),
    }
    root = model.Tag.create(land=lands["chosen"], name="Acteurs", parent=None,
                            sorting=1, color="#FF0000")
    leaf = model.Tag.create(land=lands["chosen"], name="État", parent=root,
                            sorting=2, color="#00FF00")
    foreign = model.Tag.create(land=lands["other"], name="Ailleurs", parent=None,
                               sorting=1, color="#0000FF")

    def excerpt(tag, key, text, start, end, **fields):
        return model.TaggedContent.create(
            tag=tag, expression=pages[key], text=text, from_char=start, to_char=end, **fields)

    excerpts = {
        "leaf": excerpt(leaf, "high", 'Texte, "accentué"', 0, 14, anchor="exact",
                        created_at="2026-12-01 10:00:00", created_by="7",
                        created_by_name="Amara"),
        "root": excerpt(root, "unscored", "Sans pertinence", 3, 9),
        "foreign": excerpt(foreign, "other", "Voisin", 0, 6),
    }
    return {**fresh_db, "pages": pages, "excerpts": excerpts, "tags": (root, leaf)}


def _ids_file(tmp_path, text):
    path = tmp_path / "ids.txt"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _written(env, pattern):
    return sorted(glob.glob(os.path.join(str(env["data_dir"]), pattern)))


def _rows(path):
    with open(path, encoding="utf-8") as file:
        return list(csv.DictReader(file))


def _land_export(env, kind, path, minrel=None):
    return env["controller"].LandController.export(
        env["core"].Namespace(name="chosen", type=kind, path=path, minrel=minrel))


def _citations(env, path=None, minrel=None):
    return env["controller"].TagController.export(
        env["core"].Namespace(name="chosen", type="citations", path=path, minrel=minrel))


@pytest.mark.parametrize("kind, twin", [("selectioncsv", "pagecsv"),
                                        ("fullselectioncsv", "fullpagecsv")])
def test_a_selection_holds_its_pages_whatever_their_relevance(coded_land, tmp_path, capsys,
                                                              kind, twin):
    pages = coded_land["pages"]
    chosen = [pages["unscored"].id, pages["high"].id, pages["zero"].id]
    path = _ids_file(tmp_path, "\n".join(map(str, chosen)) + "\n")

    assert _land_export(coded_land, kind, path, minrel=4) == 1

    (written,) = _written(coded_land, f"export_land_chosen_{kind}_*.csv")
    rows = _rows(written)
    assert [int(row["id"]) for row in rows] == sorted(chosen)
    assert "Selection: 3 asked, 3 exported, 0 not in the land" in capsys.readouterr().out
    # The columns are those of the type of the whole land.
    assert _land_export(coded_land, twin, None, minrel=0) == 1
    (whole,) = _written(coded_land, f"export_land_chosen_{twin}_*.csv")
    assert list(rows[0]) == list(_rows(whole)[0])


def test_a_page_gone_or_of_another_land_is_counted_not_replaced(coded_land, tmp_path, capsys):
    pages = coded_land["pages"]
    path = _ids_file(tmp_path, f"{pages['high'].id}\n{pages['other'].id}\n99999\n"
                               f"{pages['high'].id}\n")

    assert _land_export(coded_land, "selectioncsv", path) == 1

    (written,) = _written(coded_land, "export_land_chosen_selectioncsv_*.csv")
    assert [row["url"] for row in _rows(written)] == ["https://journal.example/high"]
    assert "Selection: 3 asked, 1 exported, 2 not in the land" in capsys.readouterr().out


@pytest.mark.parametrize("content", ["", "\n \n", "12\nabc\n", "-3\n", "1,2\n", None])
@pytest.mark.parametrize("verb", ["land", "tag"])
def test_a_file_that_names_nothing_exports_nothing(coded_land, tmp_path, capsys, content, verb):
    path = (str(tmp_path / "absent.txt") if content is None
            else _ids_file(tmp_path, content))

    code = (_land_export(coded_land, "selectioncsv", path) if verb == "land"
            else _citations(coded_land, path))

    assert code == 0
    assert "--path" in capsys.readouterr().out
    assert _written(coded_land, "export_*") == []


def test_a_selection_without_its_file_is_refused(coded_land, capsys):
    assert _land_export(coded_land, "selectioncsv", None) == 0
    assert "--path" in capsys.readouterr().out
    assert _written(coded_land, "export_*") == []


def test_the_types_of_the_whole_land_refuse_a_file_of_numbers(coded_land, tmp_path, capsys):
    path = _ids_file(tmp_path, str(coded_land["pages"]["high"].id))

    assert _land_export(coded_land, "pagecsv", path) == 0
    assert coded_land["controller"].TagController.export(coded_land["core"].Namespace(
        name="chosen", type="matrix", path=path, minrel=0)) == 0

    assert "--path" in capsys.readouterr().out
    assert _written(coded_land, "export_*") == []


def test_citations_carry_their_source_and_tell_zero_from_absent(coded_land, tmp_path, capsys):
    excerpts, leaf = coded_land["excerpts"], coded_land["tags"][1]
    path = _ids_file(tmp_path, f"{excerpts['leaf'].id}\n{excerpts['root'].id}\n"
                               f"{excerpts['foreign'].id}\n")

    assert _citations(coded_land, path) == 1

    (written,) = _written(coded_land, "export_tags_chosen_citations_*.csv")
    by_id = {int(row["citation_id"]): row for row in _rows(written)}
    assert set(by_id) == {excerpts["leaf"].id, excerpts["root"].id}
    page = coded_land["pages"]["high"]
    assert by_id[excerpts["leaf"].id] == {
        "citation_id": str(excerpts["leaf"].id), "tag_id": str(leaf.id), "tag": "État",
        "tag_path": "Acteurs_État", "content": 'Texte, "accentué"',
        "expression_id": str(page.id), "title": "Élan",
        "url": "https://journal.example/high", "domain_id": str(page.domain_id),
        "domain_name": "journal.example", "published_at": "2020-01-02 00:00:00", "relevance": "5",
        "from_char": "0", "to_char": "14", "anchor": "exact",
        "coded_at": "2026-12-01 10:00:00", "coded_by": "Amara"}
    bare = by_id[excerpts["root"].id]
    assert (bare["tag_path"], bare["from_char"]) == ("Acteurs", "3")
    assert [bare[k] for k in ("title", "published_at", "relevance", "anchor", "coded_by")] == [
        "", "", "", "", ""]
    assert "Selection: 3 asked, 2 exported, 1 not in the land" in capsys.readouterr().out


def test_a_citation_of_a_tag_without_root_is_kept_with_no_path(coded_land, tmp_path):
    model, (root, leaf) = coded_land["model"], coded_land["tags"]
    model.Tag.update(parent=leaf).where(model.Tag.id == root.id).execute()
    path = _ids_file(tmp_path, str(coded_land["excerpts"]["leaf"].id))

    assert _citations(coded_land, path) == 1

    (written,) = _written(coded_land, "export_tags_chosen_citations_*.csv")
    (row,) = _rows(written)
    assert (row["tag"], row["tag_path"]) == ("État", "")


def test_citations_of_the_whole_land_follow_the_threshold(coded_land, capsys):
    assert _citations(coded_land) == 1

    (written,) = _written(coded_land, "export_tags_chosen_citations_*.csv")
    assert [row["tag"] for row in _rows(written)] == ["État"]
    assert "Tagged content: 1 exported, 1 left out by --minrel=1" in capsys.readouterr().out


def test_corpus_keeps_a_page_without_title_text_or_standfirst(coded_land):
    code = coded_land["controller"].LandController.export(
        coded_land["core"].Namespace(name="chosen", type="corpus", minrel=0))

    assert code == 1
    (written,) = _written(coded_land, "export_land_chosen_corpus_*.zip")
    page = coded_land["pages"]["bare"]
    with zipfile.ZipFile(written) as archive:
        assert len(archive.namelist()) == 3
        (name,) = [n for n in archive.namelist() if n.startswith(f"{page.id}-")]
        text = archive.read(name).decode("utf-8")
    assert 'Title: ""' in text
    assert 'Description: ""' in text
    assert "None" not in text


def test_the_tags_of_a_page_follow_their_coding(coded_land):
    """Each once, in the order the page received them, on both engines."""
    from mwi.export import TAG_NAMES
    model, page = coded_land["model"], coded_land["pages"]["high"]
    names = ["zut", "ail", "État", "mer", "bol", "ail", "zut", "coq"]
    for name in names:
        tag, _ = model.Tag.get_or_create(land=page.land, name=name, defaults={
            "parent": None, "sorting": 9, "color": "#000000"})
        model.TaggedContent.create(tag=tag, expression=page, text="t", from_char=0, to_char=1)
    given = model.DB.execute_sql(
        "SELECT %s FROM expression e WHERE e.id = ?" % TAG_NAMES, (page.id,)).fetchone()[0]
    assert given == "État,zut,ail,mer,bol,coq"
