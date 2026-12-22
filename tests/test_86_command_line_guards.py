"""What the command line refuses, and how it says so: the name of a new land,
a file it cannot read, a database of another program, a merge nobody reviewed.
"""

import pytest


class TestNameOfANewLand:
    """The name goes into file names and into one-line messages."""

    @pytest.mark.parametrize("name", [
        "", "   ", "a/b", "../outside", "a\\b", "a\nb", "a\x00b", "a\x7fb",
        "a\x85b", "a\u2028b", "a\udcffb", ".hidden", "x" * 121,
    ])
    def test_a_name_out_of_the_rule_creates_nothing(self, fresh_db, capsys, name):
        model, core = fresh_db["model"], fresh_db["core"]
        capsys.readouterr()

        ret = fresh_db["controller"].LandController.create(
            core.Namespace(name=name, desc="d", lang=["fr"]))

        out = capsys.readouterr().out
        assert ret == 0
        assert out.startswith("Land name refused: ") and out.count("\n") == 1
        assert model.Land.select().count() == 0

    @pytest.mark.parametrize("name", [
        "a", "Gilets jaunes", "Élections 2027", "l'eau", "v1.2", "a_b-c",
        "سترات صفراء", "x" * 120,
    ])
    def test_an_ordinary_name_is_kept_as_it_is(self, fresh_db, name):
        model, core = fresh_db["model"], fresh_db["core"]

        assert fresh_db["controller"].LandController.create(
            core.Namespace(name=name, desc="d", lang=["fr"])) == 1

        assert [land.name for land in model.Land.select()] == [name]

    def test_a_land_already_there_keeps_its_name(self, fresh_db, capsys):
        """The rule is asked at creation only."""
        model, core = fresh_db["model"], fresh_db["core"]
        lands = fresh_db["controller"].LandController
        name = ".old " + "x" * 120
        land = model.Land.create(name=name, description="d", lang="fr")
        domain = model.Domain.create(name="a.eu")
        model.Expression.create(land=land, domain=domain, url="https://a.eu/p",
                                depth=0, relevance=1, fetched_at="2026-01-01")

        assert lands.list(core.Namespace(name=name)) == 1
        assert name in capsys.readouterr().out
        assert lands.export(core.Namespace(name=name, type="pagecsv", minrel=0)) == 1
