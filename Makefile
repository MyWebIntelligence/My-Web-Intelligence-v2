.PHONY: help test test-basic test-postgresql test-all test-cov test-quick test-apis test-integration lint lint-all typecheck clean install install-ml lock audit image image-check

# Default target
.DEFAULT_GOAL := help

help: ## Show this help message
	@echo "MyWebIntelligence - Test Commands"
	@echo "=================================="
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "Environment variables for API tests:"
	@echo "  MWI_SERPAPI_API_KEY     - SerpAPI key for search tests"
	@echo "  MWI_SEORANK_API_KEY     - SEO Rank API key"
	@echo "  MWI_OPENROUTER_API_KEY  - OpenRouter API key for LLM tests"

install: ## Install dependencies (base + dev group) into .venv via uv
	uv sync

install-ml: ## Install with optional ML extras (FAISS + transformers/torch)
	uv sync --extra ml

lock: ## Re-resolve and refresh uv.lock, then regenerate the two requirements files
	uv lock
	uv export --quiet --no-default-groups --no-emit-project --no-annotate -o requirements.txt
	uv export --quiet --extra ml --no-default-groups --no-emit-project --no-annotate -o requirements-ml.txt

# Advisories known and accepted, each for its reason, to read again at every change of
# version of the package:
# - GHSA-rr9w-vmjp-9cg9 (Pillow, ImageMath): no fixed version yet, and not used here;
# - GHSA-p9cj-vqc4-6qf6 (transformers, optional): in `transformers serve`, never started
#   here. The fixed version cuts some texts (those with "…") into other tokens, which
#   moves the NLI scores of a corpus: raise it knowingly, not in passing.
# Python 3.10 is left out: Pillow, soupsieve and filelock publish no fix for it any more.
AUDIT_ACCEPTED = --ignore-vuln GHSA-rr9w-vmjp-9cg9 --ignore-vuln GHSA-p9cj-vqc4-6qf6
AUDIT_PYTHON ?= 3.11

audit: ## Compare the whole lock, ML and dev included, with the published advisories (network)
	@file=$$(mktemp "$${TMPDIR:-/tmp}/mwi-audit.XXXXXX") && trap 'rm -f "$$file"' EXIT && \
	uv export --quiet --locked --all-extras --all-groups --no-emit-project --no-annotate -o "$$file" && \
	uvx --python "$(AUDIT_PYTHON)" --exclude-newer 2026-12-22 pip-audit@2.10.1 --progress-spinner off --disable-pip --require-hashes $(AUDIT_ACCEPTED) -r "$$file"

# Container image (needs Docker). Each value can be set on the command line:
#   make image WITH_PLAYWRIGHT_BROWSERS=1 MWI_IMAGE=mwi:playwright
#   make image-check MWI_IMAGE=mwi:playwright
MWI_IMAGE ?= mwi:latest
WITH_ML ?= 0
WITH_PLAYWRIGHT_BROWSERS ?= 0
MYWI_UID ?= 10001

image: ## Build the container image (Docker; MWI_IMAGE, WITH_ML, WITH_PLAYWRIGHT_BROWSERS, MYWI_UID)
	docker build --build-arg "WITH_ML=$(WITH_ML)" --build-arg "WITH_PLAYWRIGHT_BROWSERS=$(WITH_PLAYWRIGHT_BROWSERS)" --build-arg "MYWI_UID=$(MYWI_UID)" -t "$(MWI_IMAGE)" .

# Seven checks on the built image, stopping at the first failure:
# 1. the account is MYWI_UID, not root;
# 2. /app holds exactly the entries readmitted by .dockerignore, plus
#    settings.py, .venv and data made at build: nothing of the host;
# 3. settings.py is the template;
# 4. `import settings` passes;
# 5. `search check` (which opens no database) exits 0 without the NLTK
#    fallback warning. Run without network: the tokenizers must come
#    from the image, not from a download at run time;
# 6. SQLite is the version the Dockerfile builds;
# 7. mercury-parser extracts a page served inside the container.
image-check: ## Check the built image: uid, content of /app, settings, CLI, SQLite, Mercury (Docker)
	@uid=$$(docker run --rm "$(MWI_IMAGE)" id -u); \
	test "$$uid" = "$(MYWI_UID)" || { echo "image-check: uid is '$$uid', expected $(MYWI_UID)"; exit 1; }
	@expected=$$({ grep '^!' .dockerignore | cut -c2-; printf '%s\n' settings.py .venv data; } | LC_ALL=C sort | tr '\n' ' '); \
	found=$$(docker run --rm "$(MWI_IMAGE)" ls -A /app | LC_ALL=C sort | tr '\n' ' '); \
	test "$$found" = "$$expected" || { echo "image-check: /app holds [$$found], expected [$$expected]"; exit 1; }
	@docker run --rm "$(MWI_IMAGE)" python -c "import filecmp, sys; sys.exit(not filecmp.cmp('settings-example.py', 'settings.py', shallow=False))" \
	|| { echo "image-check: settings.py differs from settings-example.py"; exit 1; }
	@docker run --rm "$(MWI_IMAGE)" python -c "import settings" \
	|| { echo "image-check: import settings failed"; exit 1; }
	@out=$$(docker run --rm --network none "$(MWI_IMAGE)" python mywi.py search check 2>&1) \
	|| { printf '%s\n' "$$out"; echo "image-check: search check failed"; exit 1; }; \
	if printf '%s\n' "$$out" | grep -q "NLTK"; then printf '%s\n' "$$out"; echo "image-check: NLTK data not found in the image"; exit 1; fi
	@expected=$$(sed -n 's/^ARG SQLITE_VERSION=//p' Dockerfile); \
	found=$$(docker run --rm "$(MWI_IMAGE)" python -c "import sqlite3; print(sqlite3.sqlite_version)"); \
	test "$$found" = "$$expected" || { echo "image-check: SQLite is '$$found', expected '$$expected'"; exit 1; }
	@out=$$(docker run --rm --network none "$(MWI_IMAGE)" sh -c 'cd /tmp && { echo "<article>"; for n in 1 2 3 4 5; do \
	echo "<p>Sentence $$n of the page, long enough, with its commas, to pass for the text of an article.</p>"; done; echo "</article>"; } > page.html; \
	python -m http.server 8099 >/dev/null 2>&1 & sleep 3; mercury-parser http://127.0.0.1:8099/page.html' 2>&1); \
	printf '%s\n' "$$out" | grep -q '"content".*Sentence 5 of the page' || { printf '%s\n' "$$out"; echo "image-check: mercury-parser extracted nothing"; exit 1; }
	@echo "image-check: OK"

lint: ## BLOCKING in CI: the bug-class subset of flake8 (syntax, undefined names)
	@echo "Linting (bug class only: E9,F63,F7,F82)..."
	uv run --locked flake8 mwi tests --count --select=E9,F63,F7,F82 --show-source --statistics

# BLOCKING in CI since 2026-09-19 (both targets below). Caveat worth knowing:
# flake8's verdict DEPENDS ON THE INTERPRETER RUNNING IT. Since Python 3.12
# (PEP 701) the tokenizer emits tokens inside f-string replacement fields, so
# pycodestyle finally inspects them -- `f"{getattr(x,'y','')}"` is 2 x E231 on
# 3.12 and silent on 3.11. The CI `quality` job runs 3.12 and is therefore the
# authority; a local `.venv` on 3.11 UNDER-reports. To reproduce the CI verdict:
#   uv run --locked --python 3.12 flake8 mwi/ --count
# Be aware it REBUILDS .venv under 3.12; the next `make test` rebuilds it back.
# That churn is why the version is not pinned in the recipes themselves.
lint-all: ## BLOCKING in CI: the full flake8 report
	@echo "Full flake8 report..."
	uv run --locked flake8 mwi/ --count --statistics

# mypy must run ON the floor it is configured to CHECK. `[tool.mypy]
# python_version = "3.10"` asks it to reason as 3.10; in a 3.12 venv the INSTALLED
# numpy stubs use PEP 695 (`type X = ...`) and mypy then refuses to read them --
# "Type statement is only supported in Python 3.12 and greater", an error coming
# from a dependency, not from our code. The CI `types` job pins 3.10 for exactly
# this reason. Locally the default .venv (3.11) also passes; 3.12 does not.
typecheck: ## BLOCKING in CI: mypy on the mwi package (CI pins Python 3.10)
	@echo "Type checking..."
	uv run --locked mypy mwi

test: test-basic ## Run basic tests (no API keys required) - alias for test-basic

test-basic: ## Run basic tests without API keys
	@echo "Running basic tests (no API keys required)..."
	PYTHONPATH=. uv run pytest tests/ -v -m "not (serpapi or seorank or openrouter or mercury or playwright or integration)"

test-postgresql: ## The basic tests on PostgreSQL (MWI_TEST_PG_DSN names a server to write on)
	@[ -n "$$MWI_TEST_PG_DSN" ] || { echo "MWI_TEST_PG_DSN is not set"; exit 1; }
	MWI_TEST_ENGINE=postgresql PYTHONPATH=. uv run pytest tests/ -m "not (serpapi or seorank or openrouter or mercury or playwright or integration)"

test-all: ## Run all tests including those requiring API keys
	@echo "Running all tests..."
	PYTHONPATH=. uv run pytest tests/ -v

test-quick: ## Quick smoke test (installation only)
	@echo "Running quick smoke test..."
	PYTHONPATH=. uv run pytest tests/test_01_installation.py -v

test-cov: ## Run tests with coverage report
	@echo "Running tests with coverage..."
	PYTHONPATH=. uv run pytest tests/ --cov=mwi --cov-report=html --cov-report=term -m "not (serpapi or seorank or openrouter or mercury or playwright or integration)"
	@echo ""
	@echo "Coverage report generated: htmlcov/index.html"

test-cov-open: test-cov ## Run tests with coverage and open report
	@echo "Opening coverage report..."
	@command -v open >/dev/null 2>&1 && open htmlcov/index.html || \
	command -v xdg-open >/dev/null 2>&1 && xdg-open htmlcov/index.html || \
	command -v start >/dev/null 2>&1 && start htmlcov/index.html || \
	echo "Please open htmlcov/index.html manually"

test-apis: ## Run API tests (requires API keys)
	@echo "Running API tests..."
	@if [ -z "$$MWI_SERPAPI_API_KEY" ] && [ -z "$$MWI_SEORANK_API_KEY" ] && [ -z "$$MWI_OPENROUTER_API_KEY" ]; then \
		echo "Warning: No API keys set. Tests will be skipped."; \
		echo "Set MWI_SERPAPI_API_KEY, MWI_SEORANK_API_KEY, or MWI_OPENROUTER_API_KEY"; \
	fi
	PYTHONPATH=. uv run pytest tests/ -v -m "serpapi or seorank or openrouter"

test-integration: ## Run integration tests (slow, requires APIs)
	@echo "Running integration tests..."
	PYTHONPATH=. uv run pytest tests/ -v -m "integration"

test-01: ## Run test_01_installation.py
	PYTHONPATH=. uv run pytest tests/test_01_installation.py -v

test-02: ## Run test_02_land_management.py
	PYTHONPATH=. uv run pytest tests/test_02_land_management.py -v

test-03: ## Run test_03_data_collection.py
	PYTHONPATH=. uv run pytest tests/test_03_data_collection.py -v -m "not (serpapi or seorank or openrouter)"

test-04: ## Run test_04_export.py
	PYTHONPATH=. uv run pytest tests/test_04_export.py -v

test-05: ## Run test_05_media_analysis.py
	PYTHONPATH=. uv run pytest tests/test_05_media_analysis.py -v

clean: ## Clean test artifacts and cache
	@echo "Cleaning test artifacts..."
	rm -rf .pytest_cache
	rm -rf htmlcov
	rm -rf .coverage
	rm -rf __pycache__
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	@echo "Clean complete"

list-tests: ## List all available tests
	@echo "Listing all tests..."
	PYTHONPATH=. uv run pytest tests/ --collect-only -q

list-markers: ## Show available pytest markers
	@echo "Available pytest markers:"
	PYTHONPATH=. uv run pytest --markers | grep -A 1 "@pytest.mark"

check: test-quick test-cov ## Run quick test + coverage (recommended for CI)

# JOSS evaluation commands
joss-install: install ## Install for JOSS evaluation
	@echo "Installation complete for JOSS evaluation"
	@echo "Run 'make joss-test' to run all tests"

joss-test: ## Run tests for JOSS evaluation
	@echo "======================================"
	@echo "JOSS Evaluation Test Suite"
	@echo "======================================"
	@echo ""
	@echo "1. Running basic tests..."
	@$(MAKE) test-basic
	@echo ""
	@echo "2. Generating coverage report..."
	@$(MAKE) test-cov
	@echo ""
	@echo "======================================"
	@echo "JOSS Evaluation Complete"
	@echo "======================================"
	@echo ""
	@echo "Results:"
	@echo "  - All basic tests passed ✓"
	@echo "  - Coverage report: htmlcov/index.html"
	@echo ""
	@echo "Optional: Run 'make test-apis' if you have API keys configured"
