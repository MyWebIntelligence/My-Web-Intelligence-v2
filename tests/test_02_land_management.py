"""
Tests for land management: CRUD operations, terms, URLs management.
"""
import random
import string
import pytest


def rand_name(prefix="land"):
    """Generate random land name for tests."""
    letters = string.ascii_lowercase
    return f"{prefix}_" + "".join(random.choice(letters) for _ in range(8))


class TestLandCreate:
    """Tests for land creation."""

    def test_create_land_minimal(self, fresh_db):
        """land create --name=TestLand crée un land."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        ret = controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        assert ret == 1, "Land creation should succeed"
        land = model.Land.get_or_none(model.Land.name == name)
        assert land is not None, "Land should exist in database"
        assert land.name == name

    def test_create_land_with_description(self, fresh_db):
        """land create avec description stocke la description."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        desc = "Test land description"

        ret = controller.LandController.create(
            core.Namespace(name=name, desc=desc, lang=["fr"])
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        assert land.description == desc

    def test_create_land_with_lang(self, fresh_db):
        """land create avec --lang=en définit la langue."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")

        ret = controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["en"])
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        assert "en" in land.lang

    def test_create_land_with_multiple_langs(self, fresh_db):
        """land create avec --lang=fr,en stocke les deux langues."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")

        ret = controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr", "en"])
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        # Les langues sont stockées comme string comma-separated
        assert "fr" in land.lang
        assert "en" in land.lang

    def test_create_duplicate_land_fails(self, fresh_db, capsys):
        """Créer deux lands avec le même nom échoue : un message et le
        retour 0, sans exception (la trace Python était la seule réponse)."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")

        # Première création
        ret1 = controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        assert ret1 == 1

        # Deuxième création avec le même nom : refusée, le premier land reste
        ret2 = controller.LandController.create(
            core.Namespace(name=name, desc="Other land", lang=["en"])
        )

        assert ret2 == 0
        assert 'Land "%s" already exists' % name in capsys.readouterr().out
        lands = list(model.Land.select().where(model.Land.name == name))
        assert [land.description for land in lands] == ["Test land"]

    def test_create_keeps_another_integrity_error(self, fresh_db, monkeypatch,
                                                  capsys):
        """Seul un nom déjà pris est reconnu : une autre contrainte en échec,
        sur un nom libre, garde son exception et n'est pas annoncée comme
        un doublon."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        import peewee

        def failing_create(**fields):
            raise peewee.IntegrityError("CHECK constraint failed: land")

        monkeypatch.setattr(model.Land, "create", failing_create)

        with pytest.raises(peewee.IntegrityError):
            controller.LandController.create(
                core.Namespace(name=rand_name("test"), desc="d", lang=["fr"]))
        assert "already exists" not in capsys.readouterr().out


class TestLandList:
    """Tests for land listing."""

    def test_list_empty(self, fresh_db, capsys):
        """land list sur DB vide : rien à lister n'est pas un échec."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        ret = controller.LandController.list(core.Namespace(name=None))

        # Nothing to list is a success; only an absent --name fails.
        assert ret == 1, "List should succeed when no lands exist"
        output = capsys.readouterr().out
        assert "No land created" in output

    def test_list_shows_created_lands(self, fresh_db, capsys):
        """Après création, land list affiche le land."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test", lang=["fr"])
        )

        ret = controller.LandController.list(core.Namespace(name=None))

        assert ret == 1
        output = capsys.readouterr().out
        assert name in output, "Created land should appear in list"

    def test_list_specific_land(self, fresh_db, capsys):
        """land list --name=X affiche les détails de X."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        desc = "Test land description"
        controller.LandController.create(
            core.Namespace(name=name, desc=desc, lang=["fr"])
        )

        ret = controller.LandController.list(core.Namespace(name=name))

        assert ret == 1
        output = capsys.readouterr().out
        assert name in output
        # La description devrait aussi apparaître
        assert desc in output or "description" in output.lower()

    def test_terms_follow_the_dictionary(self, fresh_db, capsys):
        """The order of the terms goes into the prompt of the language model."""
        from mwi import llm_openrouter
        controller, core, model = (fresh_db[k] for k in ("controller", "core", "model"))
        name = rand_name("test")
        controller.LandController.create(core.Namespace(name=name, desc="d", lang=["fr"]))
        land = model.Land.get(model.Land.name == name)
        words = [model.Word.create(term=term, lemma=term) for term in ("zinc", "ail, frais", "bois")]
        for word in reversed(words):
            model.LandDictionary.create(land=land, word=word)

        capsys.readouterr()
        controller.LandController.list(core.Namespace(name=name))

        assert "3 terms in land dictionary ['zinc', 'ail, frais', 'bois']" in capsys.readouterr().out
        assert llm_openrouter._get_land_terms(land) == ["zinc", "ail, frais", "bois"]


class TestLandAddTerm:
    """Tests for adding terms to lands."""

    def test_addterm_single(self, fresh_db):
        """land addterm ajoute un terme au dictionnaire."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        ret = controller.LandController.addterm(
            core.Namespace(land=name, terms="keyword")
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        # Vérifier qu'un mot a été ajouté au dictionnaire
        dict_count = model.LandDictionary.select().where(
            model.LandDictionary.land == land
        ).count()
        assert dict_count >= 1, "At least one term should be added"

    def test_addterm_multiple(self, fresh_db):
        """land addterm avec virgules ajoute plusieurs termes."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        ret = controller.LandController.addterm(
            core.Namespace(land=name, terms="keyword1, keyword2, keyword3")
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        dict_count = model.LandDictionary.select().where(
            model.LandDictionary.land == land
        ).count()
        assert dict_count >= 3, "Multiple terms should be added"

    def test_addterm_does_not_announce_a_known_term_as_created(self, fresh_db, capsys):
        """A term already in the dictionary is said to be there, not created."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        controller.LandController.addterm(core.Namespace(land=name, terms="keyword"))
        capsys.readouterr()

        ret = controller.LandController.addterm(
            core.Namespace(land=name, terms="keyword, other")
        )

        assert ret == 1
        lines = capsys.readouterr().out.splitlines()
        assert 'Term "keyword" already in land %s' % name in lines, lines
        assert 'Term "other" created in land %s' % name in lines, lines
        assert 'Term "keyword" created in land %s' % name not in lines, lines

    def test_addterm_counts_a_link_made_for_any_language(self, fresh_db, capsys):
        """On a land of two languages, a term whose link is missing for the
        first language only is linked again by this run: it is created."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        model = fresh_db["model"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr", "en"])
        )
        controller.LandController.addterm(core.Namespace(land=name, terms="keyword"))
        land = model.Land.get(model.Land.name == name)
        first = str(land.lang).split(',')[0].strip()
        word = model.Word.get((model.Word.term == "keyword") & (model.Word.lang == first))
        assert model.LandDictionary.delete().where(
            (model.LandDictionary.land == land) & (model.LandDictionary.word == word)
        ).execute() == 1
        capsys.readouterr()

        ret = controller.LandController.addterm(core.Namespace(land=name, terms="keyword"))

        assert ret == 1
        lines = capsys.readouterr().out.splitlines()
        assert 'Term "keyword" created in land %s' % name in lines, lines

    def test_addterm_to_nonexistent_land_fails(self, fresh_db):
        """Ajouter terme à land inexistant échoue."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        nonexistent_land = "land_that_does_not_exist_xyz"

        ret = controller.LandController.addterm(
            core.Namespace(land=nonexistent_land, terms="keyword")
        )

        assert ret == 0, "Adding term to non-existent land should fail"


class TestLandAddUrl:
    """Tests for adding URLs to lands."""

    def test_addurl_direct(self, fresh_db):
        """land addurl --urls ajoute l'URL."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        url = "https://example.com/test"
        ret = controller.LandController.addurl(
            core.Namespace(land=name, urls=url, path=None)
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        expr = model.Expression.get_or_none(
            (model.Expression.land == land) & (model.Expression.url == url)
        )
        assert expr is not None, "URL should be added as expression"

    def test_addurl_multiple(self, fresh_db):
        """land addurl --urls="url1, url2" ajoute les deux."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        urls = "https://example.com/test1, https://example.com/test2"
        ret = controller.LandController.addurl(
            core.Namespace(land=name, urls=urls, path=None)
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        expr_count = model.Expression.select().where(
            model.Expression.land == land
        ).count()
        assert expr_count == 2, "Two URLs should be added"

    def test_addurl_from_file(self, fresh_db, tmp_path):
        """land addurl --path lit les URLs du fichier."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        # Créer un fichier avec des URLs
        url_file = tmp_path / "urls.txt"
        url_file.write_text(
            "https://example.com/1\nhttps://example.com/2\nhttps://example.com/3",
            encoding="utf-8"
        )

        ret = controller.LandController.addurl(
            core.Namespace(land=name, urls=None, path=str(url_file))
        )

        assert ret == 1
        land = model.Land.get(model.Land.name == name)
        expr_count = model.Expression.select().where(
            model.Expression.land == land
        ).count()
        assert expr_count == 3, "Three URLs from file should be added"

    def test_addurl_deduplication(self, fresh_db):
        """Ajouter la même URL deux fois ne crée pas de doublon."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        url = "https://example.com/test"

        # Ajouter la première fois
        controller.LandController.addurl(
            core.Namespace(land=name, urls=url, path=None)
        )

        # Ajouter la deuxième fois
        controller.LandController.addurl(
            core.Namespace(land=name, urls=url, path=None)
        )

        land = model.Land.get(model.Land.name == name)
        expr_count = model.Expression.select().where(
            (model.Expression.land == land) & (model.Expression.url == url)
        ).count()
        assert expr_count == 1, "URL should not be duplicated"

    def test_addurl_creates_domain(self, fresh_db):
        """Ajouter URL crée le Domain associé."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        url = "https://example.com/test"
        controller.LandController.addurl(
            core.Namespace(land=name, urls=url, path=None)
        )

        domain = model.Domain.get_or_none(model.Domain.name == "example.com")
        assert domain is not None, "Domain should be created"


class TestLandDelete:
    """Tests for land deletion."""

    def test_delete_land(self, fresh_db, monkeypatch):
        """land delete supprime le land et cascade."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )

        # Auto-confirm delete
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None)
        )

        assert ret == 1
        land = model.Land.get_or_none(model.Land.name == name)
        assert land is None, "Land should be deleted"

    def test_delete_with_maxrel(self, fresh_db, monkeypatch):
        """land delete --maxrel=5 ne supprime que relevance < 5."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        from datetime import datetime

        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"])
        )
        land = model.Land.get(model.Land.name == name)

        # Créer des expressions avec différentes relevances ET fetched_at (requis pour maxrel)
        # Note: maxrel est traité comme int par le controller, donc on utilise des entiers
        domain = model.Domain.create(name="example.com")
        model.Expression.create(
            land=land, domain=domain, url="https://example.com/1",
            relevance=3, fetched_at=datetime.now()
        )
        model.Expression.create(
            land=land, domain=domain, url="https://example.com/2",
            relevance=7, fetched_at=datetime.now()
        )

        # Auto-confirm delete
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=5)
        )

        assert ret == 1
        # Le land devrait toujours exister
        land = model.Land.get_or_none(model.Land.name == name)
        assert land is not None, "Land should still exist when using maxrel"

        # Seule l'expression avec relevance < 5 devrait être supprimée
        expr_count = model.Expression.select().where(
            model.Expression.land == land
        ).count()
        assert expr_count == 1, "Only low relevance expression should be deleted"

    @staticmethod
    def _prompt_fails(core, monkeypatch):
        def confirm(message):
            raise AssertionError("prompted: %s" % message)

        monkeypatch.setattr(core, "confirm", confirm, raising=True)

    def test_force_skips_the_prompt(self, fresh_db, monkeypatch, capsys):
        """--force deletes without asking, as for `embedding reset`; the
        announcement is printed all the same."""
        controller, model, core = (fresh_db["controller"], fresh_db["model"],
                                   fresh_db["core"])
        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"]))
        self._prompt_fails(core, monkeypatch)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None, force=True))

        out = capsys.readouterr().out
        assert ret == 1
        assert model.Land.get_or_none(model.Land.name == name) is None
        assert ('the ENTIRE land "%s" and all its data (0 expression(s)) '
                'will be deleted (--force)' % name) in out
        assert "Land %s deleted" % name in out

    def test_force_keeps_the_dry_run(self, fresh_db, monkeypatch, capsys):
        """--dry-run still previews under --force: nothing is deleted."""
        controller, model, core = (fresh_db["controller"], fresh_db["model"],
                                   fresh_db["core"])
        name = rand_name("test")
        controller.LandController.create(
            core.Namespace(name=name, desc="Test land", lang=["fr"]))
        self._prompt_fails(core, monkeypatch)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None, force=True, dry_run='TRUE'))

        assert ret == 1
        assert model.Land.get_or_none(model.Land.name == name) is not None
        assert "[dry-run] the ENTIRE land" in capsys.readouterr().out

    def test_delete_nonexistent_land(self, fresh_db):
        """Supprimer un land inexistant échoue proprement."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        nonexistent_land = "land_that_does_not_exist_xyz"

        ret = controller.LandController.delete(
            core.Namespace(name=nonexistent_land, maxrel=None)
        )

        assert ret == 0, "Deleting non-existent land should fail gracefully"


def _build_orphan_graph(fresh_db):
    """Build the reference graph for orphan-pruning tests.

    seed     : depth 0, fetched_at=NULL, relevance NULL  -> uncrawled seed
    p0       : depth 0, fetched (crawled), relevance 0    -> deleted by maxrel=1
    r5       : depth 1, fetched (crawled), relevance 5    -> survivor (crawled orphan)
    c_orphan : depth 1, fetched_at=NULL                   -> linked only by p0
    c_multi  : depth 1, fetched_at=NULL                   -> linked by p0 AND r5
    links    : p0->c_orphan, p0->c_multi, r5->c_multi
    """
    from datetime import datetime
    controller = fresh_db["controller"]
    model = fresh_db["model"]
    core = fresh_db["core"]

    name = rand_name("orph")
    controller.LandController.create(
        core.Namespace(name=name, desc="d", lang=["fr"])
    )
    land = model.Land.get(model.Land.name == name)
    domain, _ = model.Domain.get_or_create(name="example.com")
    now = datetime.now()

    def expr(slug, depth, relevance=None, fetched=False):
        return model.Expression.create(
            land=land, domain=domain,
            url="https://example.com/%s" % slug,
            depth=depth, relevance=relevance,
            fetched_at=(now if fetched else None),
        )

    nodes = {
        "seed": expr("seed", 0),
        "p0": expr("p0", 0, relevance=0, fetched=True),
        "r5": expr("r5", 1, relevance=5, fetched=True),
        "c_orphan": expr("c_orphan", 1),
        "c_multi": expr("c_multi", 1),
    }
    model.ExpressionLink.create(source=nodes["p0"], target=nodes["c_orphan"])
    model.ExpressionLink.create(source=nodes["p0"], target=nodes["c_multi"])
    model.ExpressionLink.create(source=nodes["r5"], target=nodes["c_multi"])
    return name, land, nodes


class TestLandPruneOrphans:
    """Tests for `land delete --prune-orphans` (sprint delete-orphelin, TDD)."""

    @staticmethod
    def _alive(model, node):
        return model.Expression.get_or_none(model.Expression.id == node.id) is not None

    def test_delete_maxrel_without_prune_keeps_orphans(self, fresh_db, monkeypatch):
        """T8 (non-regression): --maxrel alone never touches uncrawled orphans."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=1)
        )

        assert ret == 1
        assert self._alive(model, nodes["p0"]) is False      # crawled rel<1 deleted
        assert self._alive(model, nodes["c_orphan"]) is True  # orphan SURVIVES (legacy)

    def test_prune_orphans_real_deletes_uncrawled_orphan(self, fresh_db, monkeypatch):
        """T1: with the flag, the uncrawled orphan is pruned after the maxrel pass."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=1, prune_orphans=True, dry_run=False)
        )

        assert ret == 1
        assert self._alive(model, nodes["p0"]) is False        # maxrel
        assert self._alive(model, nodes["c_orphan"]) is False   # pruned orphan
        assert self._alive(model, nodes["r5"]) is True          # survivor
        assert self._alive(model, nodes["seed"]) is True        # seed
        assert model.Land.get_or_none(model.Land.name == name) is not None

    def test_prune_orphans_protects_seed(self, fresh_db, monkeypatch):
        """T2: a depth-0 seed (no incoming link) is never pruned."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        controller.LandController.delete(
            core.Namespace(name=name, maxrel=1, prune_orphans=True, dry_run=False)
        )

        assert self._alive(model, nodes["seed"]) is True

    def test_prune_orphans_protects_multiparent(self, fresh_db, monkeypatch):
        """T3: a child still linked by a surviving parent is not an orphan."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        controller.LandController.delete(
            core.Namespace(name=name, maxrel=1, prune_orphans=True, dry_run=False)
        )

        assert self._alive(model, nodes["c_multi"]) is True  # r5 still links it

    def test_prune_orphans_protects_crawled_orphan(self, fresh_db, monkeypatch):
        """T4: a crawled page with no incoming link is kept (only uncrawled pruned)."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)  # r5 is crawled, no inbound
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        controller.LandController.delete(
            core.Namespace(name=name, maxrel=1, prune_orphans=True, dry_run=False)
        )

        assert self._alive(model, nodes["r5"]) is True

    def test_prune_orphans_dry_run_changes_nothing(self, fresh_db, monkeypatch):
        """T5: --dry-run reports but deletes nothing."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        before = model.Expression.select().where(
            model.Expression.land == land
        ).count()
        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=1, prune_orphans=True, dry_run=True)
        )
        after = model.Expression.select().where(
            model.Expression.land == land
        ).count()

        assert ret == 1
        assert after == before  # nothing deleted in dry-run

    def test_prune_orphans_dry_run_matches_real(self, fresh_db):
        """T6: the dry-run projection equals what the real run deletes."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land, nodes = _build_orphan_graph(fresh_db)

        projected, _ = core.prune_orphan_expressions(land, dry_run=True, maxrel=1)

        # perform the maxrel delete exactly as the controller would
        model.Expression.delete().where(
            (model.Expression.land == land)
            & (model.Expression.relevance < 1)
            & (model.Expression.fetched_at.is_null(False))
        ).execute()
        deleted, _ = core.prune_orphan_expressions(land, dry_run=False)

        assert projected == deleted == 1  # only c_orphan

    def test_prune_orphans_alone_does_not_delete_land(self, fresh_db, monkeypatch):
        """T7: --prune-orphans without --maxrel prunes current orphans, keeps the land."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        domain = model.Domain.get(model.Domain.name == "example.com")
        pre_orphan = model.Expression.create(
            land=land, domain=domain, url="https://example.com/pre_orphan",
            depth=2, relevance=None, fetched_at=None,  # uncrawled, no inbound link
        )
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None, prune_orphans=True, dry_run=False)
        )

        assert ret == 1
        assert model.Land.get_or_none(model.Land.name == name) is not None  # NOT nuked
        assert self._alive(model, nodes["p0"]) is True   # no maxrel -> crawled kept
        assert self._alive(model, nodes["r5"]) is True
        assert self._alive(model, nodes["c_orphan"]) is True  # still linked by p0
        assert self._alive(model, nodes["c_multi"]) is True
        assert self._alive(model, pre_orphan) is False    # genuine orphan pruned

    def test_prune_orphans_alone_announces_only_the_orphans(self, fresh_db, monkeypatch):
        """T9: the prompt names the orphans, never "the ENTIRE land" — the land stays."""
        model = fresh_db["model"]
        core = fresh_db["core"]
        controller = fresh_db["controller"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        domain = model.Domain.get(model.Domain.name == "example.com")
        model.Expression.create(
            land=land, domain=domain, url="https://example.com/pre_orphan",
            depth=2, relevance=None, fetched_at=None,  # uncrawled, no inbound link
        )
        seen = []
        monkeypatch.setattr(core, "confirm",
                            lambda msg: seen.append(msg) or False, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None, prune_orphans=True, dry_run=False)
        )

        assert ret == 0  # confirmation refused, nothing deleted
        assert len(seen) == 1
        assert "ENTIRE" not in seen[0]
        assert "1 uncrawled orphan(s)" in seen[0]
        assert name in seen[0]


# Note: Tests SerpAPI et autres tests avec API keys sont volontairement omis
# car ils nécessitent des clés API réelles et sont testés dans les tests legacy


class TestLandDeleteMaxrelGuard:
    """A05 - `--maxrel` below 1 must be refused, never read as "delete all".

    `LandController.delete` defaulted maxrel to 0, so it could not tell
    "absent" from "0"; `cli.py` declares `--maxrel` with nargs='?' const=0, so
    a bare `--maxrel` also arrived as 0. Both fell into the `elif not prune`
    branch and deleted the ENTIRE land after a confirmation prompt whose
    wording was identical in both scopes. `--maxrel=-1` did the same.

    The absent-maxrel case (delete the whole land) is deliberate, documented
    and pinned by test_delete_land / test_07 / legacy: it is NOT changed here.
    """

    def _land_with_content(self, fresh_db):
        from datetime import datetime
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]

        name = rand_name("guard")
        controller.LandController.create(
            core.Namespace(name=name, desc="d", lang=["fr"]))
        land = model.Land.get(model.Land.name == name)
        domain, _ = model.Domain.get_or_create(name="example.com")
        a = model.Expression.create(land=land, domain=domain,
                                    url="https://example.com/a", depth=0,
                                    relevance=3, fetched_at=datetime.now())
        b = model.Expression.create(land=land, domain=domain,
                                    url="https://example.com/b", depth=1,
                                    relevance=0, fetched_at=datetime.now())
        model.ExpressionLink.create(source=a, target=b)
        model.Media.create(expression=a, url="https://example.com/i.jpg",
                           type="img")
        return name, land

    @pytest.mark.parametrize("maxrel,extra", [
        pytest.param(0, {}, id="zero"),
        pytest.param(-1, {}, id="minus_one"),
        pytest.param(-5, {}, id="minus_five"),
        pytest.param(0, {"prune_orphans": True}, id="zero_with_prune"),
        pytest.param(0, {"dry_run": "TRUE"}, id="zero_with_dry_run"),
    ])
    def test_non_positive_maxrel_is_refused_and_deletes_nothing(
            self, fresh_db, monkeypatch, capsys, maxrel, extra):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land = self._land_with_content(fresh_db)

        calls = []
        monkeypatch.setattr(core, "confirm",
                            lambda msg: calls.append(msg) or True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=maxrel, **extra))

        assert ret == 0
        assert calls == [], "the guard must fire before any confirmation"
        assert model.Land.get_or_none(model.Land.name == name) is not None
        assert model.Expression.select().where(
            model.Expression.land == land).count() == 2
        assert model.ExpressionLink.select().count() == 1
        assert model.Media.select().count() == 1
        out = capsys.readouterr().out
        assert "--maxrel" in out
        assert "[dry-run]" not in out

    def test_absent_maxrel_still_announces_and_deletes_the_entire_land(
            self, fresh_db, monkeypatch, capsys):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land = self._land_with_content(fresh_db)

        seen = []
        monkeypatch.setattr(core, "confirm",
                            lambda msg: seen.append(msg) or True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None))

        assert ret == 1
        assert len(seen) == 1
        assert "ENTIRE" in seen[0]
        assert name in seen[0]
        assert "2 expression" in seen[0]
        assert model.Land.get_or_none(model.Land.name == name) is None

    def test_positive_maxrel_announces_the_narrow_scope(self, fresh_db,
                                                        monkeypatch):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        name, land = self._land_with_content(fresh_db)

        seen = []
        monkeypatch.setattr(core, "confirm",
                            lambda msg: seen.append(msg) or True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=5))

        assert ret == 1
        assert "ENTIRE" not in seen[0]
        assert name in seen[0]
        assert "relevance < 5" in seen[0]

    def test_dry_run_without_maxrel_announces_the_whole_land(
            self, fresh_db, monkeypatch, capsys):
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land = self._land_with_content(fresh_db)

        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None, dry_run="TRUE"))

        assert ret == 1
        out = capsys.readouterr().out
        assert "[dry-run]" in out
        assert "ENTIRE" in out
        assert model.Land.get_or_none(model.Land.name == name) is not None

    def test_dry_run_prune_only_reports_orphans_not_the_whole_land(
            self, fresh_db, monkeypatch, capsys):
        controller = fresh_db["controller"]
        core = fresh_db["core"]
        name, land, nodes = _build_orphan_graph(fresh_db)
        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)

        ret = controller.LandController.delete(core.Namespace(
            name=name, maxrel=None, prune_orphans=True, dry_run="TRUE"))

        assert ret == 1
        out = capsys.readouterr().out
        assert "uncrawled orphan(s) would be pruned" in out
        assert "ENTIRE" not in out

    def test_bare_maxrel_flag_from_argv_is_refused(self, fresh_db, monkeypatch):
        """End-to-end: argparse turns a bare `--maxrel` into 0 (const=0).

        Proves the guard neutralises it without touching cli.py, which
        test_16 introspects as source.
        """
        import sys
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        cli = fresh_db["cli"]
        name, land = self._land_with_content(fresh_db)

        monkeypatch.setattr(core, "confirm", lambda msg: True, raising=True)
        monkeypatch.setattr(sys, "argv",
                            ["mywi.py", "land", "delete",
                             "--name=%s" % name, "--maxrel"])

        cli.command_input()

        assert model.Land.get_or_none(model.Land.name == name) is not None
        assert model.Expression.select().where(
            model.Expression.land == land).count() == 2

    def test_refusal_prints_aborted(self, fresh_db, monkeypatch, capsys):
        """A refused prompt printed nothing: the command ended on the prompt
        line and exited 1 without saying that nothing was deleted."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land = self._land_with_content(fresh_db)
        monkeypatch.setattr(core, "confirm", lambda msg: False, raising=True)
        capsys.readouterr()

        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=None))

        assert ret == 0
        assert capsys.readouterr().out.splitlines() == ["Aborted"]
        assert model.Land.get_or_none(model.Land.name == name) is not None

    def test_maxrel_keeps_a_coded_page_and_counts_it(self, fresh_db,
                                                     monkeypatch, capsys):
        """Since migration 018, `--maxrel` spares a coded page (decision Q4
        of phase C): the page under the threshold that carries an excerpt
        stays, and the announcement counts it as kept. It used to be deleted
        with its excerpt, by the cascade. The page kept by the threshold is
        not counted."""
        controller = fresh_db["controller"]
        model = fresh_db["model"]
        core = fresh_db["core"]
        name, land = self._land_with_content(fresh_db)
        kept = model.Expression.get(
            model.Expression.url == "https://example.com/a")
        doomed = model.Expression.get(
            model.Expression.url == "https://example.com/b")
        tag = model.Tag.create(land=land, name="Topic", parent=None, sorting=1,
                               color="#000000")
        for expression in (kept, doomed):
            model.TaggedContent.create(tag=tag, expression=expression,
                                       text="snippet", from_char=0, to_char=7)
        seen = []
        monkeypatch.setattr(core, "confirm",
                            lambda msg: seen.append(msg) or False, raising=True)
        scope = ('0 crawled expression(s) with relevance < 1 in land "%s", '
                 '1 protected page(s) kept' % name)

        dry = controller.LandController.delete(
            core.Namespace(name=name, maxrel=1, dry_run="TRUE"))
        out = capsys.readouterr().out
        ret = controller.LandController.delete(
            core.Namespace(name=name, maxrel=1))

        assert dry == 1
        assert "[dry-run] %s would be deleted" % scope in out.splitlines()
        assert ret == 0
        assert seen == ["%s will be deleted, type 'Y' to proceed : " % scope]
        assert model.TaggedContent.select().count() == 2
