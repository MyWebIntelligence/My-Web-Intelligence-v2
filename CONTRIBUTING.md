# Contributing to My Web Intelligence

Thank you for your interest in contributing to My Web Intelligence (MWI)! This document provides guidelines and instructions for contributing.

## How to Contribute

### Reporting Bugs

If you find a bug, please open an issue on GitHub with:

1. A clear, descriptive title
2. Steps to reproduce the bug
3. Expected behavior vs. actual behavior
4. Your environment (Python version, OS, Docker version if applicable)
5. Relevant log output or error messages

### Suggesting Features

Feature requests are welcome! Please open an issue with:

1. A clear description of the feature
2. The use case / research scenario it addresses
3. Any implementation ideas you have

### Submitting Pull Requests

1. **Fork the repository** and create your branch from `master`
2. **Set up your development environment** (the project uses [uv](https://docs.astral.sh/uv/); `pyproject.toml` + `uv.lock` are the source of truth):
   ```bash
   git clone https://github.com/YOUR_USERNAME/mwi.git
   cd mwi
   # Install uv once: curl -LsSf https://astral.sh/uv/install.sh | sh  (or brew/pipx)
   uv sync                 # creates .venv + installs base deps AND the dev/test tooling (dev group)
   uv run pytest           # or: make test   (Makefile targets already call `uv run`)
   # ML extras for embeddings/NLI work:  uv sync --extra ml
   ```

   When you change dependencies, edit `pyproject.toml`, then run `make lock`
   (which runs `uv lock` and regenerates the pinned `requirements.txt`).
   Commit `uv.lock`.

3. **Make your changes** following the code style guidelines below

4. **Write or update tests** for your changes:
   ```bash
   make test
   # or
   PYTHONPATH=. pytest tests/ -v
   ```

5. **Run code quality checks**:
   ```bash
   make lint        # blocking in CI
   make lint-all    # informational
   make typecheck   # informational
   ```

   `make lint` is exactly what CI blocks on (the flake8 bug class: syntax errors,
undefined names, impossible comparisons). `make lint-all` (full flake8) and
`make typecheck` (mypy) are informational — they report a measured debt that is
being paid down, and they do not fail the build.

6. **Commit your changes** with a clear commit message:
   ```
   Add feature X for research scenario Y

   - Detailed description of changes
   - Any breaking changes noted
   ```

7. **Push and open a Pull Request** against the `master` branch

## Code Style Guidelines

### Python Style

- Follow [PEP 8](https://pep8.org/) conventions
- Use meaningful variable and function names
- Maximum line length: 120 characters
- Use type hints where practical

### Documentation

- Document public functions and classes with docstrings
- Update README.md if adding new features or changing CLI commands

### Testing

- Write tests for new functionality
- Ensure existing tests pass before submitting PR: `make test` must stay green on `master`
- Target >85% code coverage for new code
- Use pytest fixtures from `tests/conftest.py`
- If you touch link extraction or classification, also run the offline
  benchmark: `make bench-cache MWI_BENCH_SOURCE_DB=/path/to/mwi.db` once,
  then `make bench-links` and `make bench-determinism`
- For HTTP-based tests, prefer `aioresponses` for `aiohttp`,
  and `unittest.mock.patch` at the call site for the other boundaries
  (`requests`, `trafilatura`, subprocess) — see existing tests `17–25` as examples.
- New tests must follow the `tests/test_NN_topic.py` flat layout and
  numerical ordering (next free slot: `test_62_*.py`)

## Development Setup

### Basic Setup

```bash
# Clone and install
git clone https://github.com/MyWebIntelligence/mwi.git
cd mwi
# Install uv once: curl -LsSf https://astral.sh/uv/install.sh | sh  (or brew/pipx)
uv sync                 # creates .venv + installs base deps AND the dev/test tooling (dev group)

# Initialize database
uv run python mywi.py db setup

# Run tests
make test                # Makefile targets already call `uv run`
```

When you change dependencies, edit `pyproject.toml`, then run `make lock`
(which runs `uv lock` and regenerates the pinned `requirements.txt`).
Commit `uv.lock`.

### Optional Dependencies

```bash
# For Mercury Parser (content extraction)
npm install -g @postlight/mercury-parser

# For Playwright (dynamic media extraction)
uv run python install_playwright.py

# For ML features (embeddings, NLI)
uv sync --extra ml
```

### Docker Development

```bash
# Build and run
docker compose up -d --build

# Execute commands
docker compose exec mwi python mywi.py land list

# View logs
docker compose logs -f mwi
```

## Project Structure

```
mwi/
├── cli.py              # Command-line interface
├── controller.py       # Business logic controllers
├── core.py             # Core algorithms
├── model.py            # Database schema (Peewee ORM)
├── export.py           # Export functionality
├── fetcher.py          # Cascade fetch strategies (sprint-403)
├── browser_pool.py     # Shared Playwright pool (sprint-403)
├── url_normalizer.py   # URL canonicalization (sprint-normalise)
├── body_links.py       # Link zone classification, leaf module (sprint body-links)
├── benchmark_body_links.py  # Offline benchmark, stratified estimator (sprint body-links)
└── ...                 # Other modules

tests/
├── conftest.py             # Shared fixtures
├── fixtures/               # Test data
├── test_01..08*.py         # Core JOSS test suite
├── test_09_url_normalize.py   # sprint-normalise
├── test_10_fetcher.py        # sprint-403 cascade core
├── test_11_curl_cffi_*.py    # sprint-403 curl_cffi
├── test_12_playwright_*.py   # sprint-403 Playwright
├── test_13_fetch_method.py   # sprint-403 audit column
├── test_14_retry_status.py   # sprint-403 backfill CLI
├── test_15_dynamic_media_pool.py  # sprint-403 BrowserPool sharing
├── test_16_serpapi_router.py # legacy SerpAPI single-engine router (`land urlist`)
├── test_17_search_models.py  # sprint-searchrouter — Peewee + dataclasses
├── test_18_search_provider_searxng.py  # sprint-searchrouter — SearXNG adapter
├── test_19_search_provider_brave.py    # sprint-searchrouter — Brave adapter
├── test_20_search_provider_serper.py   # sprint-searchrouter — Serper adapter
├── test_21_search_provider_serpapi.py  # sprint-searchrouter — SerpAPI adapter
├── test_22_search_provider_tavily.py   # sprint-searchrouter — Tavily adapter
├── test_23_search_router.py            # sprint-searchrouter — orchestration
├── test_24_search_controller.py        # sprint-searchrouter — CLI integration
├── test_25_search_integration.py       # sprint-searchrouter — end-to-end
├── test_26_multilang.py              # sprint-multilang — per-language lemmatisation
├── test_27_sprint_fixes.py           # P8-P11 fixes
├── test_28_link_context.py           # sprint link-context
├── test_29_fullhtml_linknetwork.py   # sprint fullhtml-linknetwork
├── test_30_markdown_link_parser.py   # sprint extractlinks — parser
├── test_31_consolidate_links.py      # sprint extractlinks — integration
├── test_32_validate_update.py        # sprint validate-update
├── test_33_domain_heuristics.py      # sprint-heuristique
├── test_34_benchmark.py              # sprint body-links — offline benchmark
├── test_35_body_links.py             # sprint body-links — extraction + classification
├── test_36_link_kind.py              # sprint body-links — `kind` column
├── test_37_link_profile_export.py    # sprint body-links — `--link-profile`
├── test_38_normalize_pipeline.py     # sprint body-links — normalize + mapping
├── test_39_mercury_subprocess.py     # sprint-upgrade — argv exec + timeout
├── test_40_perceptual_hash.py        # sprint-upgrade — dHash, migration 016
├── test_41_batch_pagination.py       # sprint-upgrade — keyset paging, one session
├── test_42_consolidate_atomic.py     # sprint-upgrade — atomicity + media reconcile
├── test_43_dryrun_guard.py           # sprint-upgrade — one simulation flag
├── test_44_readable_batching.py      # sprint-upgrade — ids then per-batch loading
├── test_45_exit_code.py              # sprint-upgrade — process exit codes
├── test_46_paragraph_occurrences.py  # sprint-upgrade — one occurrence per page
├── test_47_ci_workflow.py            # sprint-upgrade — CI contract
├── test_48_llm_gate_async.py         # async LLM gate, off the event loop
├── test_49_export_determinism.py     # sprint-upgrade — total ordering of exports
├── test_50_doc_links.py              # sprint-upgrade — README links resolve
├── test_51_planner_stats.py          # SQLite planner statistics and pragmas
├── test_52_link_coding.py            # four-judge LLM coding of links
├── test_53_resolve_twins.py          # twin re-attachment at export
├── test_54_durable_gates.py          # durable relevance gates (language, verdict)
├── test_55_version.py                # one version, `--version`, dated changelog
├── test_56_write_lock.py             # write lock, busy timeout
├── test_57_schema_level.py           # schema level, migrations, cascade guard
├── test_58_scoped_saves.py           # scoped saves
├── test_59_output_contract.py        # output contract read by MyWebAPI
├── test_60_packaging.py              # packaging, without Docker
└── test_61_maintenance_scripts.py    # maintenance scripts

docs/                                 # Versioned user guides. The list of them
                                      # is the README (Tutorials / Installation /
                                      # Search Router sections). Never link a
                                      # public document to a dot-directory:
                                      # `.gitignore` excludes them, so the file
                                      # would not exist for anyone who clones
                                      # the repository or downloads the archive.
```

**Mock HTTP for new tests**: prefer `aioresponses` (already used by tests
17–25) over patching internals. Pattern:

```python
from aioresponses import aioresponses
with aioresponses() as m:
    m.get("https://api.example/search", payload={"results": [...]})
    # … run async code that uses aiohttp.ClientSession
```

## Questions?

- Open an issue for questions about contributing
- Check existing issues and discussions first
- For research methodology questions, see the JOSS paper

## License

By contributing, you agree that your contributions will be licensed under the MIT License.
