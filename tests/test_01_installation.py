"""
Tests for database setup, migrations, and installation verification.
"""
import os
import pytest


class TestDatabaseSetup:
    """Tests for database setup functionality."""

    def test_db_setup_creates_database(self, fresh_db):
        """Vérifie que db setup crée mwi.db."""
        db_path = os.path.join(fresh_db["data_dir"], "mwi.db")
        assert os.path.exists(db_path), "Database file should exist"

    def test_db_setup_creates_required_tables(self, fresh_db):
        """Vérifie la présence de toutes les tables requises."""
        model = fresh_db["model"]
        expected_tables = [
            "land", "domain", "expression", "expressionlink",
            "word", "landdictionary", "media",
            "paragraph", "paragraph_embedding", "paragraph_similarity",
            "tag", "taggedcontent"
        ]

        # Query sqlite_master pour obtenir la liste des tables
        cursor = model.DB.execute_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        actual_tables = [row[0] for row in cursor.fetchall()]

        # Vérifier que toutes les tables attendues existent
        for table in expected_tables:
            assert table in actual_tables, f"Table '{table}' should exist"

    def test_db_setup_idempotent(self, fresh_db):
        """Exécuter db setup deux fois ne cause pas d'erreur."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        # Exécuter setup une deuxième fois
        ret = controller.DbController.setup(core.Namespace())
        assert ret == 1, "Second setup should succeed"

        # Vérifier que les tables existent toujours
        model = fresh_db["model"]
        cursor = model.DB.execute_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
        tables = [row[0] for row in cursor.fetchall()]
        assert len(tables) >= 12, "Tables should still exist after second setup"


class TestDatabaseMigrate:
    """Tests for database migration functionality."""

    def test_db_migrate_on_fresh_db(self, fresh_db):
        """migrate sur DB fraîche ne cause pas d'erreur."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        # Exécuter migrate
        ret = controller.DbController.migrate(core.Namespace())
        assert ret == 1, "Migration should succeed on fresh database"

    def test_db_migrate_is_idempotent(self, fresh_db):
        """Exécuter migrate plusieurs fois ne cause pas d'erreur."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        # Exécuter migrate deux fois
        ret1 = controller.DbController.migrate(core.Namespace())
        ret2 = controller.DbController.migrate(core.Namespace())

        assert ret1 == 1, "First migration should succeed"
        assert ret2 == 1, "Second migration should succeed"


class TestDatabaseIntegrity:
    """Tests for database integrity and structure."""

    def test_expression_table_has_validllm_column(self, fresh_db):
        """Vérifie que la table expression a la colonne validllm."""
        model = fresh_db["model"]

        # Query pour obtenir les colonnes de la table expression
        cursor = model.DB.execute_sql("PRAGMA table_info(expression)")
        columns = [row[1] for row in cursor.fetchall()]

        assert "validllm" in columns, "Expression table should have validllm column"
        assert "validmodel" in columns, "Expression table should have validmodel column"

    def test_expression_table_has_seorank_column(self, fresh_db):
        """Vérifie que la table expression a la colonne seorank."""
        model = fresh_db["model"]

        cursor = model.DB.execute_sql("PRAGMA table_info(expression)")
        columns = [row[1] for row in cursor.fetchall()]

        assert "seorank" in columns, "Expression table should have seorank column"

    def test_media_table_has_analysis_columns(self, fresh_db):
        """Vérifie que la table media a les colonnes d'analyse."""
        model = fresh_db["model"]

        cursor = model.DB.execute_sql("PRAGMA table_info(media)")
        columns = [row[1] for row in cursor.fetchall()]

        expected_columns = [
            "width", "height", "file_size", "format",
            "dominant_colors", "exif_data", "image_hash", "analyzed_at"
        ]

        for col in expected_columns:
            assert col in columns, f"Media table should have {col} column"

    def test_paragraph_tables_exist(self, fresh_db):
        """Vérifie que les tables de paragraphes existent."""
        model = fresh_db["model"]

        cursor = model.DB.execute_sql(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'paragraph%'"
        )
        para_tables = [row[0] for row in cursor.fetchall()]

        assert "paragraph" in para_tables, "paragraph table should exist"
        assert "paragraph_embedding" in para_tables, "paragraph_embedding table should exist"
        assert "paragraph_similarity" in para_tables, "paragraph_similarity table should exist"


class TestEmbeddingCheck:
    """Tests for embedding environment check."""

    def test_embedding_check_runs(self, fresh_db, capsys):
        """embedding check retourne succès et affiche le statut."""
        controller = fresh_db["controller"]
        core = fresh_db["core"]

        # Exécuter embedding check
        ret = controller.EmbeddingController.check(core.Namespace())

        # Le check peut retourner 0 si des clés API manquent, mais ne devrait pas crasher
        assert ret in [0, 1], "Embedding check should return 0 or 1"

        # Vérifier l'output
        output = capsys.readouterr().out
        assert "Embedding" in output or "provider" in output.lower(), \
            "Output should mention embedding provider"


class TestDatabasePragmas:
    """Tests for database configuration and pragmas."""

    @pytest.mark.sqlite_only
    def test_database_has_wal_mode(self, fresh_db):
        """Vérifie que la base de données utilise le mode WAL."""
        model = fresh_db["model"]

        cursor = model.DB.execute_sql("PRAGMA journal_mode")
        journal_mode = cursor.fetchone()[0]

        assert journal_mode.upper() == "WAL", "Database should use WAL journal mode"

    def test_database_has_foreign_keys_enabled(self, fresh_db):
        """Vérifie que les foreign keys sont activées."""
        model = fresh_db["model"]

        cursor = model.DB.execute_sql("PRAGMA foreign_keys")
        fk_enabled = cursor.fetchone()[0]

        assert fk_enabled == 1, "Foreign keys should be enabled"


class TestInstallWizardSerialization:
    """Tests for the settings.py generation in scripts/install_utils.py."""

    @staticmethod
    def _load_install_utils():
        import importlib.util
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "scripts" / "install_utils.py"
        spec = importlib.util.spec_from_file_location("install_utils", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_write_settings_preserves_generated_expressions(self, tmp_path):
        """Régression : les expressions int(os.getenv(...))/float(os.getenv(...))
        générées par install-api.py / install-llm.py étaient re-quotées par
        write_settings, produisant un settings.py avec SyntaxError."""
        import py_compile
        import importlib.util

        install_utils = self._load_install_utils()
        out = tmp_path / "settings_generated.py"

        config = {
            "data_location": "data",
            "user_agent": "test-agent",
            "openrouter_api_key": 'os.getenv("MWI_OPENROUTER_API_KEY", "sk-test")',
            "openrouter_timeout": 'int(os.getenv("MWI_OPENROUTER_TIMEOUT", "15"))',
            "openrouter_enabled": 'os.getenv("MWI_OPENROUTER_ENABLED", "true").lower() == "true"',
            "nli_entailment_threshold": 'float(os.getenv("MWI_NLI_ENTAILMENT_THRESHOLD", "0.8"))',
            "similarity_top_k": 'int(os.getenv("MWI_SIMILARITY_TOP_K", "50"))',
        }
        install_utils.write_settings(config, str(out))

        # Le fichier généré doit être du Python valide…
        py_compile.compile(str(out), doraise=True)

        # …et les expressions doivent s'évaluer (pas devenir des chaînes)
        spec = importlib.util.spec_from_file_location("settings_generated", out)
        generated = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generated)
        assert generated.openrouter_timeout == 15
        assert generated.openrouter_enabled is True
        assert generated.nli_entailment_threshold == 0.8
        assert generated.similarity_top_k == 50
        assert generated.user_agent == "test-agent"

    def _generated_data_location(self, tmp_path, typed_path):
        """data_location of a settings.py written by write_settings, loaded now."""
        import importlib.util
        install_utils = self._load_install_utils()
        out = tmp_path / "settings_generated.py"
        install_utils.write_settings({"data_location": typed_path}, str(out))
        spec = importlib.util.spec_from_file_location("settings_generated", out)
        generated = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(generated)
        return generated.data_location

    def test_generated_data_location_defers_to_the_environment(self, tmp_path, monkeypatch):
        """The wizards wrote the typed path as a literal: MYWI_DATA_DIR had no effect."""
        monkeypatch.setenv("MYWI_DATA_DIR", "/app/data")

        assert self._generated_data_location(tmp_path, "/home/me/mwi-data") == "/app/data"

    @pytest.mark.parametrize("variable", [None, ""])
    def test_generated_data_location_keeps_the_typed_path_as_default(
            self, tmp_path, monkeypatch, variable):
        """Unset or empty, the variable leaves the typed path; backslashes survive."""
        if variable is None:
            monkeypatch.delenv("MYWI_DATA_DIR", raising=False)
        else:
            monkeypatch.setenv("MYWI_DATA_DIR", variable)

        assert self._generated_data_location(tmp_path, "/home/me/mwi-data") == "/home/me/mwi-data"
        windows = r"C:\Users\me\mwi data\new"
        assert self._generated_data_location(tmp_path, windows) == windows


class TestNoKeyIsShown:
    """The installers and `test-apis.py` say that a key is there, never a
    part of it: their output is copied into messages and bug reports."""

    KEY = "sk-Zq8Wv3Kp7Lm2Xc9Rt5"

    @staticmethod
    def _load(name, monkeypatch):
        import importlib.util
        import sys
        from pathlib import Path
        scripts = Path(__file__).resolve().parents[1] / "scripts"
        monkeypatch.setattr(sys, "path", list(sys.path))    # the scripts add to it
        monkeypatch.syspath_prepend(str(scripts))
        spec = importlib.util.spec_from_file_location("script_under_test", scripts / name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _assert_hidden(self, capsys):
        captured = capsys.readouterr()
        shown = captured.out + captured.err
        pieces = {self.KEY[i:i + 4] for i in range(len(self.KEY) - 3)}
        assert not [piece for piece in pieces if piece in shown], shown
        return shown

    def test_the_summary_of_an_installer(self, monkeypatch, capsys):
        install_utils = self._load("install_utils.py", monkeypatch)
        monkeypatch.setattr(install_utils, "ask_bool", lambda *args, **kwargs: True)

        assert install_utils.confirm_config(
            {"serpapi_api_key": self.KEY, "embed_provider": "mistral"},
            ["serpapi_api_key", "embed_provider"])
        print(install_utils.truncate_secret(self.KEY))

        shown = self._assert_hidden(capsys)
        assert "serpapi_api_key: ***" in shown
        assert "embed_provider: mistral" in shown

    def test_the_docker_installer(self, monkeypatch, capsys):
        wizard = self._load("install-docker-compose.py", monkeypatch)
        monkeypatch.setattr(wizard, "ask_bool", lambda *args, **kwargs: True)
        monkeypatch.setattr(wizard, "ask_secret", lambda *args, **kwargs: self.KEY)
        monkeypatch.setattr(wizard, "ask_string", lambda *args, default="", **kwargs: default)
        monkeypatch.setattr(wizard, "ask_choice", lambda *args, default="", **kwargs: default)
        config = {}

        wizard.configure_api_docker(config)
        wizard.display_env_summary(config)

        shown = self._assert_hidden(capsys)
        assert config["MWI_SERPAPI_API_KEY"] == self.KEY
        assert "SerpAPI: ***" in shown

    @pytest.mark.parametrize("answer", ["exception", "refusal", "unexpected"])
    @pytest.mark.parametrize("service", ["serpapi", "seorank", "openrouter"])
    def test_the_api_tester(self, monkeypatch, capsys, service, answer):
        """The address of a request holds the key, and so may an exception or
        an answer that repeats the address."""
        from types import SimpleNamespace

        import requests
        tester = self._load("test-apis.py", monkeypatch)
        echo = "GET https://api.test/%s/page?api_key=%s" % (self.KEY, self.KEY)

        def request(url, **kwargs):
            if answer == "exception":
                raise requests.exceptions.InvalidURL(echo)
            return SimpleNamespace(status_code=500 if answer == "refusal" else 200,
                                   text=echo, json=lambda: {"request": echo})

        monkeypatch.setattr(requests, "get", request)
        monkeypatch.setattr(requests, "post", request)
        settings = SimpleNamespace(
            serpapi_api_key=self.KEY, seorank_api_key=self.KEY, openrouter_api_key=self.KEY,
            seorank_api_base_url="https://api.test", openrouter_enabled=True)

        assert getattr(tester, "test_" + service)(settings, verbose=True) is False

        assert "API key: ***" in self._assert_hidden(capsys)

    # An id that is the name of a marker, `serpapi`, would skip the test.
    @pytest.mark.parametrize("service", ["serpapi", "seorank", "openrouter"], ids="{} key".format)
    def test_a_key_with_an_end_of_line(self, monkeypatch, capsys, service):
        """A key read from a file: it is sent without its end of line, that
        `requests` refused with a message quoting the key, and this is said."""
        from types import SimpleNamespace

        import requests
        tester = self._load("test-apis.py", monkeypatch)
        sent = []

        def request(url, **kwargs):
            sent.append("%s %s" % (url, kwargs))
            raise requests.exceptions.InvalidHeader("refused: %r" % (self.KEY + "\n"))

        monkeypatch.setattr(requests, "get", request)
        monkeypatch.setattr(requests, "post", request)
        settings = SimpleNamespace(
            seorank_api_base_url="https://api.test", openrouter_enabled=True,
            **{service + "_api_key": self.KEY + "\n"})

        assert getattr(tester, "test_" + service)(settings, verbose=True) is False

        assert self.KEY in sent[0] and self.KEY + "\\n" not in sent[0] and "\n" not in sent[0]
        shown = self._assert_hidden(capsys)
        assert service + "_api_key: " in shown and "InvalidHeader" in shown

    def test_an_answer_that_repeats_the_key_encoded(self, monkeypatch):
        import json
        from urllib.parse import quote, quote_plus
        tester = self._load("test-apis.py", monkeypatch)
        key = "a b/c+d'\"é\\e"

        for form in (key, quote(key), quote(key, safe=""), quote_plus(key), quote_plus(key, safe="/"),
                     repr(key)[1:-1], json.dumps(key)[1:-1],
                     json.dumps(key, ensure_ascii=False)[1:-1]):
            assert tester.without_key("<%s>" % form, key) == "<***>"


class TestSettingsTemplateEnvironment:
    """In the template, a variable defined but empty is unset.

    docker-compose.yml relays its settings as `${VAR:-}`, so a variable
    missing from `.env` reaches the container defined and empty. The
    template read it with `int(os.getenv(name, default))`: `int('')` raised
    at import, and a string read returned `''` in place of its default.

    The template is loaded by its path under another module name: `settings`
    is never imported here, and the local `settings.py` plays no part.
    """

    # (variable, attribute, default written in the template)
    NUMERIC = (
        ("MWI_MERCURY_TIMEOUT", "mercury_timeout", 60),
        ("MWI_OPENROUTER_TIMEOUT", "openrouter_timeout", 15),
        ("MWI_EMBED_TIMEOUT", "embed_timeout", 120),
        ("MWI_OPENROUTER_MIN_CHARS", "openrouter_readable_min_chars", 140),
        ("MWI_OPENROUTER_MAX_CHARS", "openrouter_readable_max_chars", 12000),
        ("MWI_OPENROUTER_MAX_WORDS", "openrouter_readable_max_words", 1000),
        ("MWI_OPENROUTER_MAX_CALLS", "openrouter_max_calls_per_run", 500),
        ("MWI_NLI_TORCH_THREADS", "nli_torch_num_threads", 1),
        ("MWI_SIMILARITY_TOP_K", "similarity_top_k", 50),
        ("MWI_NLI_ENTAILMENT_THRESHOLD", "nli_entailment_threshold", 0.8),
        ("MWI_NLI_CONTRADICTION_THRESHOLD", "nli_contradiction_threshold", 0.8),
        ("SEARCH_PROVIDER_TIMEOUT", "SEARCH_PROVIDER_TIMEOUT", 30),
    )

    # (variable, attribute, key in a dict attribute or None): the string
    # reads whose default is not empty.
    STRINGS = (
        ("MYWI_DATA_DIR", "data_location", None),
        ("MWI_OPENROUTER_MODEL", "openrouter_model", None),
        ("MWI_SEORANK_API_BASE_URL", "seorank_api_base_url", None),
        ("MWI_EMBED_PROVIDER", "embed_provider", None),
        ("MWI_EMBED_MODEL", "embed_model_name", None),
        ("MWI_OLLAMA_BASE_URL", "embed_ollama_base_url", None),
        ("MWI_NLI_MODEL_NAME", "nli_model_name", None),
        ("MWI_NLI_BACKEND", "nli_backend_preference", None),
        ("MWI_NLI_FALLBACK_MODEL_NAME", "nli_fallback_model_name", None),
        ("MWI_SIMILARITY_BACKEND", "similarity_backend", None),
        ("MWI_URL_TRAILING_SLASH", "url_normalization", "trailing_slash"),
        ("SEARXNG_BASE_URL", "SEARXNG_BASE_URL", None),
        ("SEARCH_DEFAULT_STRATEGY", "SEARCH_DEFAULT_STRATEGY", None),
    )

    @staticmethod
    def _load_template():
        import importlib.util
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "settings-example.py"
        spec = importlib.util.spec_from_file_location("settings_template", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _strings(self, module):
        values = {}
        for variable, attribute, key in self.STRINGS:
            value = getattr(module, attribute)
            values[variable] = value if key is None else value[key]
        return values

    def test_empty_numeric_variables_fall_back_to_defaults(self, monkeypatch):
        for variable, _, _ in self.NUMERIC:
            monkeypatch.setenv(variable, "")

        template = self._load_template()

        assert {a: getattr(template, a) for _, a, _ in self.NUMERIC} == {
            a: default for _, a, default in self.NUMERIC}

    def test_empty_string_variables_fall_back_to_defaults(self, monkeypatch):
        """The same cause reaches the string reads whose default is not empty."""
        for variable, _, _ in self.STRINGS:
            monkeypatch.delenv(variable, raising=False)
        defaults = self._strings(self._load_template())
        assert all(isinstance(v, str) and v for v in defaults.values()), defaults

        for variable, _, _ in self.STRINGS:
            monkeypatch.setenv(variable, "")

        assert self._strings(self._load_template()) == defaults

    def test_malformed_number_still_raises(self, monkeypatch):
        """No silent fallback: a wrong value is not replaced by the default."""
        monkeypatch.setenv("MWI_OPENROUTER_TIMEOUT", "abc")

        with pytest.raises(ValueError):
            self._load_template()


class TestDockerWizardDataLocation:
    """The Docker wizard leaves the `_env` read of the template as it is.

    `update_settings_data_location` rewrote every `data_location` line that
    was not the `os.getenv` form, the `_env` read of the template included.
    """

    @staticmethod
    def _wizard(tmp_path, monkeypatch, settings_text):
        import importlib.util
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        (tmp_path / "settings.py").write_text(settings_text, encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        monkeypatch.syspath_prepend(str(root / "scripts"))
        spec = importlib.util.spec_from_file_location(
            "install_docker_compose", root / "scripts" / "install-docker-compose.py")
        wizard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wizard)
        return wizard

    def test_template_read_is_kept(self, tmp_path, monkeypatch):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        template = (root / "settings-example.py").read_text(encoding="utf-8")
        wizard = self._wizard(tmp_path, monkeypatch, template)

        wizard.update_settings_data_location("/app/data")

        assert (tmp_path / "settings.py").read_text(encoding="utf-8") == template

    def test_literal_path_is_rewritten(self, tmp_path, monkeypatch):
        """Guard, green before and after: a typed path still defers to the variable."""
        wizard = self._wizard(tmp_path, monkeypatch,
                              "import os\ndata_location = '/home/me/mwi-data'\n")

        wizard.update_settings_data_location("/app/data")

        text = (tmp_path / "settings.py").read_text(encoding="utf-8")
        assert "/home/me/mwi-data" not in text
        assert 'data_location = os.getenv("MYWI_DATA_DIR", "data")' in text

    def test_read_written_by_the_installers_is_kept(self, tmp_path, monkeypatch):
        """The installers write a read of the variable: the typed default stays."""
        import importlib.util
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(
            "install_utils", root / "scripts" / "install_utils.py")
        install_utils = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(install_utils)
        install_utils.write_settings({"data_location": "/home/me/mwi-data"},
                                     str(tmp_path / "written.py"))
        written = (tmp_path / "written.py").read_text(encoding="utf-8")
        wizard = self._wizard(tmp_path, monkeypatch, written)

        wizard.update_settings_data_location("/app/data")

        assert (tmp_path / "settings.py").read_text(encoding="utf-8") == written


class TestRequirementsComeFromTheLock:
    """CONTRACT: the two files of the pip fallback are written by `make lock`.

    requirements-ml.txt was kept by hand, with lower bounds only: pip took
    whatever PyPI served that day. Both are exports of `uv.lock` now, every
    package with its version and the digests of its archives, so that pip
    refuses an archive that is not the one of the lock.
    """

    FILES = ("requirements.txt", "requirements-ml.txt")

    @staticmethod
    def _requirements(name):
        """[(package, version, digests)] of a requirements file."""
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        text = (root / name).read_text(encoding="utf-8").replace("\\\n", " ")
        found = []
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            match = re.match(r"([a-z0-9-]+)(?:\[[^\]]*\])?==([^\s;]+)", line)
            assert match, "%s: not an exact version: %s" % (name, line[:80])
            found.append((match.group(1), match.group(2),
                          re.findall(r"--hash=sha256:([0-9a-f]{64})", line)))
        return found

    @pytest.mark.parametrize("name", FILES)
    def test_every_package_has_the_version_and_digests_of_the_lock(self, name):
        import re
        from pathlib import Path

        lock = (Path(__file__).resolve().parent.parent / "uv.lock").read_text(
            encoding="utf-8")
        locked = {}
        for block in lock.split("[[package]]")[1:]:
            head = re.match(r'\s*name = "([^"]+)"\nversion = "([^"]+)"', block)
            locked[head.groups()] = set(re.findall(r'hash = "sha256:([0-9a-f]{64})"', block))

        requirements = self._requirements(name)

        assert len(requirements) > 50, requirements
        wrong = [(package, version) for package, version, digests in requirements
                 if not digests or set(digests) != locked.get((package, version))]
        assert not wrong, "%s has left uv.lock, run `make lock`: %s" % (name, wrong)

    def test_the_ml_file_is_the_base_and_the_extra(self):
        """One file is enough for pip: it checks no archive of a package that a
        file does not name, and refuses the whole installation instead."""
        import re
        from pathlib import Path

        base, ml = ({(p, v) for p, v, _ in self._requirements(name)} for name in self.FILES)
        pyproject = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(
            encoding="utf-8")
        # Regex, not tomllib: the CI matrix still runs 3.10.
        block = re.search(r"^ml\s*=\s*\[(.*?)\]", pyproject, re.MULTILINE | re.DOTALL)
        assert block, "no `ml = [...]` extra in pyproject.toml"
        extra = set(re.findall(r'"([A-Za-z0-9-]+)[^"]*"', block.group(1)))

        assert base < ml, sorted(base - ml)
        assert extra and extra <= {p for p, _ in ml}, extra
