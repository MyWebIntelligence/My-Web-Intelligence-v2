"""Feeding a land: `land addterm`, `land addurl` and the relevance pass.

A trailing comma in `--terms` gave an empty term whose empty lemma matched
every word boundary and inflated each relevance of the land. `land addterm`
without any term still recomputed the whole land. `land addurl` printed
`Added URL` for an address already in the land, and its count mixed
creations with addresses found again. `land_relevance` wrote while its
SELECT was still being iterated.
"""
import datetime
import sqlite3

import pytest


def _land(env, name="feed", lang="fr"):
    env["controller"].LandController.create(
        env["core"].Namespace(name=name, desc="feed", lang=[lang]))
    return env["model"].Land.get(env["model"].Land.name == name)


def _addurl(env, urls=None, path=None, land="feed"):
    return env["controller"].LandController.addurl(
        env["core"].Namespace(land=land, urls=urls, path=path))


def _lines(capsys):
    return capsys.readouterr().out.splitlines()


# --- core.split_arg --------------------------------------------------------

@pytest.mark.parametrize("raw, pieces", [
    ("climat, ", ["climat"]),
    ("a, ,b", ["a", "b"]),
    (" , ", []),
    ("", []),
    ("a,,b", ["a", "b"]),
    (" mot composé , autre", ["mot composé", "autre"]),
], ids=["trailing_comma", "blank_piece", "blanks_only", "empty",
        "double_comma", "inner_space_kept"])
def test_split_arg_drops_blank_pieces(test_env, raw, pieces):
    assert test_env["core"].split_arg(raw) == pieces


# --- land addterm -----------------------------------------------------------

def test_addterm_without_term_does_nothing(fresh_db, monkeypatch, capsys):
    core, m = fresh_db["core"], fresh_db["model"]
    _land(fresh_db)

    def no_recomputation(land):
        raise AssertionError("land_relevance must not run without a term")

    monkeypatch.setattr(core, "land_relevance", no_recomputation)
    capsys.readouterr()

    ret = fresh_db["controller"].LandController.addterm(
        core.Namespace(land="feed", terms=" , "))

    assert ret == 1
    assert _lines(capsys) == ["No term given — nothing to do"]
    assert m.Word.select().count() == 0


def test_addterm_trailing_comma_adds_no_empty_term(fresh_db, capsys):
    core, m = fresh_db["core"], fresh_db["model"]
    _land(fresh_db)
    capsys.readouterr()

    ret = fresh_db["controller"].LandController.addterm(
        core.Namespace(land="feed", terms="climat, "))

    assert ret == 1
    assert [w.term for w in m.Word.select()] == ["climat"]
    assert 'Term "" created in land feed' not in _lines(capsys)


# --- land addurl -------------------------------------------------------------

def test_addurl_reports_a_created_url(fresh_db, capsys):
    _land(fresh_db)
    capsys.readouterr()

    ret = _addurl(fresh_db, urls="https://example.com/a")

    assert ret == 1
    assert _lines(capsys) == [
        "Added URL: https://example.com/a to land feed",
        "1 URLs created in land feed",
        "0 URLs already in land feed, 0 refused",
    ]


def test_addurl_reports_a_url_already_in_the_land(fresh_db, capsys):
    m = fresh_db["model"]
    _land(fresh_db)
    _addurl(fresh_db, urls="https://example.com/a")
    capsys.readouterr()

    ret = _addurl(fresh_db, urls="https://example.com/a")

    assert ret == 1, "a replay is not a failure"
    assert _lines(capsys) == [
        "Already in land: https://example.com/a",
        "0 URLs created in land feed",
        "1 URLs already in land feed, 0 refused",
    ]
    assert m.Expression.select().count() == 1


def test_addurl_reports_a_url_repeated_in_one_call(fresh_db, capsys):
    m = fresh_db["model"]
    _land(fresh_db)
    capsys.readouterr()

    ret = _addurl(fresh_db,
                  urls="https://example.com/a, https://EXAMPLE.com/a")

    assert ret == 1
    assert _lines(capsys) == [
        "Added URL: https://example.com/a to land feed",
        "Already in land: https://EXAMPLE.com/a",
        "1 URLs created in land feed",
        "1 URLs already in land feed, 0 refused",
    ]
    assert m.Expression.select().count() == 1


def test_addurl_reports_a_url_that_is_not_crawlable(fresh_db, capsys):
    m = fresh_db["model"]
    _land(fresh_db)
    capsys.readouterr()

    ret = _addurl(fresh_db, urls="https://example.com/report.pdf")

    assert ret == 0, "every URL given refused: nothing succeeded"
    assert _lines(capsys) == [
        "Refused URL: https://example.com/report.pdf (not crawlable)",
        "0 URLs created in land feed",
        "0 URLs already in land feed, 1 refused",
    ]
    assert m.Expression.select().count() == 0


def _removed(env, land, url):
    """An address kept out of the land by its trash register."""
    now = datetime.datetime.now()
    env["model"].RemovedExpression.create(
        land=land, url=url, original_id=1, removed_at=now,
        expires_at=now + datetime.timedelta(days=30), schema_level="018")


def test_addurl_reports_a_url_removed_from_the_land(fresh_db, capsys):
    m = fresh_db["model"]
    land = _land(fresh_db)
    _removed(fresh_db, land, "https://example.com/gone")
    capsys.readouterr()

    ret = _addurl(fresh_db, urls="https://example.com/gone")

    assert ret == 0
    assert _lines(capsys) == [
        "Refused URL: https://example.com/gone (removed from this land)",
        "0 URLs created in land feed",
        "0 URLs already in land feed, 1 refused",
    ]
    assert m.Expression.select().count() == 0


def test_addurl_counts_a_mixed_list_exactly(fresh_db, tmp_path, capsys):
    m = fresh_db["model"]
    land = _land(fresh_db)
    _addurl(fresh_db, urls="https://example.com/known")
    _removed(fresh_db, land, "https://example.com/gone")
    path = tmp_path / "urls.txt"
    path.write_text("\n".join([
        "https://example.com/new1",
        "https://example.com/known",
        "",
        "https://example.com/report.pdf",
        "https://example.com/new2",
        "https://example.com/gone",
        "https://example.com/new1",
    ]) + "\n", encoding="utf-8")
    capsys.readouterr()

    ret = _addurl(fresh_db, path=str(path))

    lines = _lines(capsys)
    assert ret == 1
    assert lines[-2:] == [
        "2 URLs created in land feed",
        "2 URLs already in land feed, 2 refused",
    ]
    assert sum(line.startswith("Added URL: ") for line in lines) == 2
    assert sum(line.startswith("Already in land: ") for line in lines) == 2
    assert sum(line.startswith("Refused URL: ") for line in lines) == 2
    assert m.Expression.select().where(m.Expression.land == land).count() == 3


def test_addurl_path_keeps_a_url_with_a_comma_whole(fresh_db, tmp_path,
                                                    capsys):
    m = fresh_db["model"]
    land = _land(fresh_db)
    path = tmp_path / "urls.txt"
    path.write_text("https://example.com/a,b\n", encoding="utf-8")
    capsys.readouterr()

    ret = _addurl(fresh_db, path=str(path))

    assert ret == 1
    assert _lines(capsys)[-2:] == [
        "1 URLs created in land feed",
        "0 URLs already in land feed, 0 refused",
    ]
    assert [e.url for e in m.Expression.select().where(
        m.Expression.land == land)] == ["https://example.com/a,b"]


# --- core.land_relevance ------------------------------------------------------

def _readable_pages(env, land, count):
    m = env["model"]
    host = m.Domain.create(name="example.com")
    return [m.Expression.create(land=land, domain=host, depth=0,
                                url="https://example.com/%d" % n,
                                readable="text %d" % n, relevance=0)
            for n in range(count)]


def test_land_relevance_survives_a_commit_between_two_pages(fresh_db,
                                                            monkeypatch,
                                                            capsys):
    """Another connection commits while the pass is between two pages: the
    pass goes on and scores every page. Before the pages of ids, the save
    of the second page failed at once with "database is locked"."""
    core, m = fresh_db["core"], fresh_db["model"]
    land = _land(fresh_db)
    pages = _readable_pages(fresh_db, land, 3)
    monkeypatch.setattr(core, "RELEVANCE_PAGE", 1)
    calls = []

    def relevance_after_a_commit(dictionary, loaded):
        if not calls:
            other = sqlite3.connect(m.DB.database)
            try:
                other.execute("UPDATE expression SET readable = ? WHERE id = ?",
                              ("edited elsewhere", pages[-1].id))
                other.commit()
            finally:
                other.close()
        calls.append(loaded.id)
        return 7

    monkeypatch.setattr(core, "expression_relevance", relevance_after_a_commit)
    capsys.readouterr()

    core.land_relevance(land)

    assert calls == [p.id for p in pages]
    assert [m.Expression.get_by_id(p.id).relevance for p in pages] == [7, 7, 7]
    assert m.Expression.get_by_id(pages[-1].id).readable == "edited elsewhere"
    assert _lines(capsys) == [
        "Updating relevances for 3 expressions, it may take some time.",
        "Relevance: 3 expressions updated, 0 kept on a scoring error",
    ]
