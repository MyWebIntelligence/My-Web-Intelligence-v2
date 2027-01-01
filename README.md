# My Web Intelligence (MyWI)

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.18376428.svg)](https://doi.org/10.5281/zenodo.18376428)

MAIN REPOSITORY (FLAGSHIP)

This is the main entry point for My Web Intelligence.
Organization start page: https://github.com/MyWebIntelligence

MyWebIntelligence (MWI) is a reproducible research tool for digital methods in social sciences and communication studies. It supports: corpus collection, qualification (NLP/LLM-assisted but auditable), socio-semantic/network analysis, and exports for replication (CSV/JSON/GEXF). MWI is a Python-based tool that stores a corpus in a SQLite file or, at your choice, in a PostgreSQL server ([PostgreSQL corpora](#postgresql-corpora)).

For browsing the database, a tool like [SQLiteBrowser](https://sqlitebrowser.org/) can be very helpful.

This README is also available in French: [README_fr.md](README_fr.md)

## Table of Contents

- [Features](#features)
- [Tutorials](#tutorials)
- [Installation](#installation)
  - [Quick Start: Docker Compose (Recommended)](#quick-start-docker-compose-recommended)
  - [Manual Docker (Advanced)](#manual-docker-advanced)
  - [Local Installation](#local-installation)
  - [Helper Scripts](#helper-scripts)
- [Usage](#usage)
  - [General Notes](#general-notes)
  - [Land Management](#land-management)
    - [1. Create a New Land](#1-create-a-new-land)
    - [2. List Created Lands](#2-list-created-lands)
    - [3. Add Terms to a Land](#3-add-terms-to-a-land)
    - [4. Add URLs to a Land](#4-add-urls-to-a-land)
    - [5. Gather URLs from SerpAPI (Google)](#5-gather-urls-from-serpapi-google)
    - [6. Multi-API Search Router](#6-multi-api-search-router)
    - [7. Delete a Land or Expressions](#7-delete-a-land-or-expressions)
  - [Multilingual Lands](#multilingual-lands)
  - [Data Collection](#data-collection)
    - [1. Crawl Land URLs](#1-crawl-land-urls)
    - [2. Fetch Readable Content (Mercury Parser Pipeline)](#2-fetch-readable-content-mercury-parser-pipeline)
    - [3. Capture SEO Rank Metrics](#3-capture-seo-rank-metrics)
    - [4. Media Analysis](#4-media-analysis)
    - [5. Crawl Domains](#5-crawl-domains)
  - [Exporting Data](#exporting-data)
    - [1. Export Land Data](#1-export-land-data)
    - [2. Export Tag Data](#2-export-tag-data)
  - [Update Domains from Heuristic Settings](#update-domains-from-heuristic-settings)
  - [Land Consolidation Pipeline](#land-consolidation-pipeline)
  - [URL Normalization Pipeline](#url-normalization-pipeline)
  - [Testing](#testing)
- [Embeddings & Pseudolinks (User Guide)](#embeddings--pseudolinks-user-guide)
  - [Purpose](#purpose)
  - [Prerequisites & Install](#prerequisites--install)
  - [Models](#models)
  - [Settings (Key Reference)](#settings-key-reference)
  - [Commands & Parameters](#commands--parameters)
  - [Troubleshooting & Caution](#troubleshooting--caution)
  - [Best Practices — Performance](#best-practices--performance)
  - [Model Choice and Fallbacks](#model-choice-and-fallbacks)
  - [Progress & Logs](#progress--logs)
  - [Similarity Methods](#similarity-methods)
  - [ANN Backend Selection (FAISS)](#ann-backend-selection-faiss)
  - [Scalable Similarity (Large Lands)](#scalable-similarity-large-lands)
  - [NLI Relations (ANN + Cross‑Encoder)](#nli-relations-ann--crossencoder)
- [Troubleshooting & repairing](#troubleshooting--repairing)
  - [Keep the database schema current](#keep-the-database-schema-current)
  - [Repair archive.org domain attributions](#repair-archiveorg-domain-attributions)
  - [PostgreSQL corpora](#postgresql-corpora)
  - [SQLite Recovery](#sqlite-recovery)
- [For Developers](#for-developers)
  - [Architecture & Internals](#architecture--internals)
    - [File Structure & Flow](#file-structure--flow)
    - [Database Schema (via Peewee)](#database-schema-via-peewee)
    - [Main Workflows](#main-workflows)
    - [Implementation Notes](#implementation-notes)
    - [Settings](#settings)
    - [Testing (developer view)](#testing-developer-view)
    - [Extending](#extending)
  - [Subprocess call contract](#subprocess-call-contract)
- [License](#license)

## Features

*   **Land Creation & Management**: Organize your research into "lands," which are thematic collections of terms and URLs.
*   **Multi-API Search Router**: Collect URL seeds from up to five providers (SearXNG self-hosted, Brave, Serper, SerpAPI, Tavily) with `fallback` or `parallel` strategies, full per-query journal for reproducibility (JOSS). See [`docs/search_router.md`](docs/search_router.md).
*   **Web Crawling**: Crawl URLs associated with your lands to gather web page content.
*   **Content Extraction**: Process crawled pages to extract readable content.
*   **SEO Rank Enrichment**: Query the SEO Rank API for each expression and keep the raw JSON payload alongside the URL.
*   **Embeddings & Pseudolinks**: Paragraph-level embeddings, semantic similarity, and CSV export of "pseudolinks" between semantically close paragraphs across pages.
*   **Media Analysis & Filtering**: Automatic extraction and analysis of images, videos, and audio. Extracts metadata (dimensions, size, format, dominant colors, EXIF), supports intelligent filtering and deletion, duplicate detection, and batch asynchronous processing.
*   **Enhanced Media Detection**: Detects media files with both uppercase and lowercase extensions (.JPG, .jpg, .PNG, .png, etc.).
*   **Media of the Text Only**: A media is recorded when the extracted text of the page quotes it, lazy-loaded images included; menus, logos, advertisements and thumbnails of other articles are not.
*   **Domain Analysis**: Gather information about domains encountered during crawling.
*   **Data Export**: Export collected data in various formats (CSV, GEXF, raw corpus) for further analysis.
*   **Tag-based Analysis**: Export tag matrices and content for deeper insights.

## Tutorials

*   [`docs/mwi_tutorial.ipynb`](docs/mwi_tutorial.ipynb) — a complete research project from A to Z (land creation, multi-engine seeding, depth-bounded crawl, URL normalization, readable extraction, qualification, enrichments, exports), with an SQL audit after every step. Open it with `uv run --with jupyter --with pandas jupyter lab docs/mwi_tutorial.ipynb` (notebook-only dependencies, not installed by `uv sync`).
*   [`docs/mwi_tutorial_install.md`](docs/mwi_tutorial_install.md) — step-by-step installation walkthrough.
*   [`docs/mwi_tutorial_crawl.md`](docs/mwi_tutorial_crawl.md) — corpus-building tutorial on a French-language case study.

---

# Installation

**Three installation options:** Docker Compose (recommended), Docker manual, or Local Python.  
Run every command from the repository root unless stated otherwise. On Windows, use a Bash-capable terminal (Git Bash or WSL) for shell scripts; for Python commands use `python` or `py -3`.

> 📘 **Detailed guide:** See [docs/mwi_tutorial_install.md](docs/mwi_tutorial_install.md) for complete installation instructions with interactive setup scripts.

## Quick Start: Docker Compose (Recommended)

**One-command automated setup:**
```bash
./scripts/docker-compose-setup.sh [basic|api|llm]
```
`basic` is used by default when you omit the argument. Choose `api` to configure SerpAPI/SEO Rank/OpenRouter, or `llm` to also prepare the embeddings/NLI dependencies.

On Windows, run the script from a Bash-capable shell:
- Git Bash: `./scripts/docker-compose-setup.sh`
- PowerShell: `& "C:\Program Files\Git\bin\bash.exe" ./scripts/docker-compose-setup.sh`
- WSL: `wsl bash ./scripts/docker-compose-setup.sh`
Double-clicking the `.sh` file will not execute it.

**Or step-by-step (host terminal):**

1. Clone the project:
   ```bash
   git clone https://github.com/MyWebIntelligence/mwi.git
   cd mwi
   ```
2. Generate `.env` for Docker Compose (interactive wizard):
   ```bash
   python scripts/install-docker-compose.py
   ```
   On Windows you can also use `py -3 scripts/install-docker-compose.py`.
3. Build and start the container:
   ```bash
   docker compose up -d --build
   ```
   The image makes its own `settings.py` from `settings-example.py` at build:
   its values come from `.env`, which `docker-compose.yml` relays to the
   container. Nothing is created inside the container.
4. Initialize and verify the database:
   ```bash
   docker compose exec mwi python mywi.py db setup
   docker compose exec mwi python mywi.py land list
   ```
   `db setup` drops every table: on a data folder that already holds a
   database, run `db migrate` instead (the setup script makes that choice
   itself).

> ⚠️ The image carries no `settings.py` of the host: the build context admits the code only (`.dockerignore`), and a setting without an environment variable (the heuristics, `parallel_connections`) keeps the value of the template. To keep a personal `settings.py`, mount it read-only over `/app/settings.py` (commented example in `docker-compose.yml`); no installer runs inside the container.  
> The container runs as the account `mwi`, uid `10001` (build argument `MYWI_UID`, set in `.env`): on a Linux host the data folder must be writable by that uid, or build with `MYWI_UID=$(id -u)`. A folder made by root is given to it from the host, `sudo chown -R 10001 data`: the container has no privilege to do it, even as root.

**Where is my data?**

- Computer: `./data` (default) or path set in `.env`
- Container: `/app/data` (automatic mapping)

**Management:**
```bash
docker compose up -d       # Start
docker compose down        # Stop
docker compose logs mwi    # View logs
docker compose exec mwi bash  # Enter container
```

---

## Manual Docker (Advanced)

For quick tests or when Compose isn't available:
```bash
# Build (or: make image, then make image-check)
docker build -t mwi:latest .

# Run (settings come from the environment: add --env-file .env if you keep one)
docker run -dit --name mwi -v ~/mywi_data:/app/data mwi:latest

# Initialize (a new data folder; on an existing database, run db migrate)
docker exec -it mwi python mywi.py db setup

# Use
docker exec -it mwi python mywi.py land list
```

> ⚠️ The image makes its `settings.py` from `settings-example.py`: pass settings as environment variables (`-e NAME=value`, `--env-file .env`), or mount a personal file read-only (`-v "$PWD/settings.py:/app/settings.py:ro"`). The container runs as uid `10001`: on a Linux host, `~/mywi_data` must be writable by that uid.

**Build and check with `make`.** `make image` builds `MWI_IMAGE` (default `mwi:latest`) with the build arguments `WITH_ML`, `WITH_PLAYWRIGHT_BROWSERS` and `MYWI_UID` (defaults `0`, `0`, `10001`), each settable on the command line: `make image WITH_PLAYWRIGHT_BROWSERS=1 MWI_IMAGE=mwi:playwright`. `make image-check` (same `MWI_IMAGE`) runs seven checks on the built image and stops at the first failure: the uid, the content of `/app`, `settings.py` equal to the template, `import settings`, `python mywi.py search check` without network nor NLTK fallback warning, the version of SQLite, and a page extracted by `mercury-parser`; its last line is `image-check: OK`. Both need Docker.

**Same sources at every build.** The base images and `uv` are named by digest, Python packages come from `uv.lock`, Mercury Parser from `scripts/mercury/package-lock.json` (no package script runs), the NLTK tokenizers and SQLite are checked against their digest. The packages of Debian are the current ones of the distribution. Security fixes of the base images come with a new digest: the header of the `Dockerfile` says how to change it. `docker-compose.yml` starts the containers without any Linux capability (`cap_drop: ALL`, `no-new-privileges`) and keeps at most 30 MB of logs; for `docker run`, add `--cap-drop ALL --security-opt no-new-privileges`.

**Management:** `docker stop mwi` · `docker start mwi` · `docker rm mwi`

---

## Local Installation

**Prerequisites:** [uv](https://docs.astral.sh/uv/) and git. uv provisions the Python
interpreter (3.10+) and the virtual environment for you — no separate
`python`/`pip`/`venv` setup needed.

Install uv once:
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh        # macOS / Linux
# Windows (PowerShell): powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
# or: brew install uv   /   pipx install uv
```

**Quick setup:**
```bash
# 1. Clone
git clone https://github.com/MyWebIntelligence/mwi.git
cd mwi

# 2. Create the environment from the lockfile (base + dev tooling).
#    uv reads .python-version (3.11) and downloads that interpreter if missing.
uv sync

# 3. Configure (interactive wizard)
uv run python scripts/install-basic.py

# 4. Initialize database
uv run python mywi.py db setup

# 5. Verify
uv run python mywi.py land list
```

`db setup` drops every table of the database before it builds the schema. Its
prompt gives the absolute path of the file and what would be lost (the number
of lands, expressions and tagged contents; `0` for a new file); any answer
other than `Y` prints `Aborted` and exits `1`. The drops and the new schema are
one transaction: interrupted, the command leaves the database as it was.

`uv run <cmd>` executes inside the project venv and re-syncs it on the fly — no
`source .venv/bin/activate` required (you may still activate `.venv` manually if
you prefer). Editing dependencies? Change `pyproject.toml`, then run `make lock`
to refresh `uv.lock` and the two generated files, `requirements.txt` and
`requirements-ml.txt`. `make audit` compares the lock with the published
advisories. Prefer Python 3.11.5 or later: soupsieve publishes its security fixes
from that version on, and Pillow and filelock no longer do for 3.10.

**pip fallback (without uv).** Two files are generated from the lock, with the
version and the digests of every package (pip refuses an archive that differs):
`requirements.txt`, and `requirements-ml.txt`, the same plus the ML extras. The
classic flow keeps working:
```bash
python3 -m venv .venv && source .venv/bin/activate   # Windows: .\.venv\Scripts\activate
python -m pip install -U pip
python -m pip install -r requirements.txt            # or requirements-ml.txt: base + ML
python scripts/install-basic.py
python mywi.py db setup
```

**Optional steps:**

- **API configuration:** `uv run python scripts/install-api.py`
- **LLM/embeddings (ML extras):** `uv sync --extra ml && uv run python scripts/install-llm.py`
- **Headless browser (Playwright), last resort of the fetch:**
  - Browsers: `uv run python install_playwright.py`
  - Debian/Ubuntu libs: `sudo apt-get install libnspr4 libnss3 libdbus-1-3 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libxkbcommon0 libasound2`
  - Docker: set `MYWI_WITH_PLAYWRIGHT_BROWSERS=1` in `.env` and rebuild (`docker compose up -d --build`): Chromium and its system libraries come with the build, and nothing is installed inside the container
  - Used by the cascade fetch alone (`crawl_fallback_playwright=True` in
    `settings.py`): a single Chromium instance is launched per crawl regardless
    of how many pages need it.

**Cascade fetch dependency (sprint-403):** `requirements.txt` now includes
`curl_cffi>=0.15.0`. It enables TLS impersonation (Chrome 120) so that pages
returning `403`/`429` to plain `aiohttp` due to Cloudflare fingerprinting can
still be retrieved without launching a full browser. Enabled by default; can be
turned off with `crawl_fallback_curl_cffi = False` in `settings.py`.

**Troubleshooting NLTK (Windows/macOS):**
```bash
uv run python -m nltk.downloader punkt punkt_tab
# If SSL errors: uv pip install certifi
```

---

## Helper Scripts

**Quick starts**
- `scripts/docker-compose-setup.sh` — end-to-end Docker bootstrap (creates/backups `.env`, runs the wizard, builds, starts, initialises DB, and can smoke-test APIs/ML). Run `./scripts/docker-compose-setup.sh [basic|api|llm]`.

**Interactive configuration wizards**
- `scripts/install-docker-compose.py` — writes `.env` for Compose (timezone, host data path ↔ `/app/data`, Playwright/ML build flags, SerpAPI/SEO Rank/OpenRouter keys, embeddings/NLI defaults). Run `python scripts/install-docker-compose.py [--level basic|api|llm] [--output .env]`.
- `scripts/install-basic.py` — generates a minimal `settings.py` (storage path, network timeouts, concurrency, user agent, media analysis, default heuristics). Run `uv run python scripts/install-basic.py [--output settings.py]`.
- `scripts/install-api.py` — records SerpAPI, SEO Rank, and OpenRouter credentials into `settings.py` (with env-var fallbacks). Run `uv run python scripts/install-api.py [--output settings.py]`.
- `scripts/install-llm.py` — configures embeddings provider, NLI models/backends, retry and batching parameters after checking ML dependencies. Run `uv run python scripts/install-llm.py [--output settings.py]`.

**Diagnostics & recovery**
- `scripts/test-apis.py` — validates configured API keys; supports `--serpapi`, `--seorank`, `--openrouter`, or `--all` (add `-v` for verbose). Run `uv run python scripts/test-apis.py ...`.
- `scripts/sqlite_recover.sh` — non-destructive SQLite repair helper (see [SQLite Recovery](#sqlite-recovery)). Run `scripts/sqlite_recover.sh [INPUT_DB] [OUTPUT_DB]`.

**Utilities**
- `scripts/install-nltk.py` — downloads the `punkt` and `punkt_tab` tokenizers required by NLTK. Run `uv run python scripts/install-nltk.py`.
- `scripts/crawl_robuste.sh` — retry loop around `land crawl`, in rounds of 100 pages. Execute with `bash scripts/crawl_robuste.sh LAND_NAME [ROUNDS]` (the land name is required, `ROUNDS` defaults to 230); a round is retried when `land crawl` exits non-zero.
- `scripts/install_utils.py` — shared helper library for the interactive installers (not executable on its own).

---

# Usage

## General Notes

**Exit codes.** The code tells how the work went, not merely that the
command reached its end.

| Code | Meaning |
|------|---------|
| 0 | The work was done, or there was nothing to do (`land list` on a database without land, a `land crawl` with no page left to fetch). |
| 1 | A land not found (`land list --name=<absent>` included), a land name already taken (`Land "<name>" already exists`), a value refused (an unknown export type, a name no new land can take), a confirmation refused or a closed stdin (`Aborted (no input)`), an export without a record (`No records to export`; the file is written all the same), a run where every unit attempted failed, a write lost to a locked database, a `--db` file not found or of another program, a `--path` file that cannot be read, an error on the database file (locked, read-only, full, damaged: one line on stderr, `Database error: <reason>`), any other unhandled exception, with its traceback. |
| 2 | A usage error, reported by argparse (an unknown option, a missing value) or by the engine (an unknown object or verb, a missing sub-verb, a required argument absent): one line on stderr, such as `Invalid object nope`, without a traceback. |

A partial failure exits `0` with its count: when some units fail and at
least one succeeds, the summary line counts the errors
(`N expressions processed (M errors)`). Six commands fail when every unit
attempted failed: `land crawl`, `land readable`, `land consolidate` and
`db fix_archive_domains` (expressions tried, none processed or updated),
`land normalize` (changes skipped on an error, none renamed or merged) and
`land addurl` (URLs given, none added, every one refused as not
crawlable). Until 2026-09 every run exited `0`, so a chain like
`mywi.py land crawl ... && mywi.py land export ...` carried on after a step
that had failed. If a script of yours relied on that, it will now stop
where it should have stopped all along.

**Standard output.** Each line is written out as soon as it is printed,
into a pipe as on a terminal: a program that reads the output of
`mywi.py` line by line gets each progress line when it happens, and keeps
the lines printed before a command was killed. A land that does not exist
is reported on one line, the same for every command:
`Land "<name>" not found`.

*   **Version.** `uv run python mywi.py --version` prints
    `mywebintelligence <version>` and exits `0`. It needs neither `settings.py`
    nor a data folder, and `--help` does not list it. Wherever `--version`
    stands as a whole argument, the rest of that line is ignored and no
    command runs.
*   **Every command below is written for the local uv install** (the recommended
    one): `uv run python mywi.py ...`, run from the repository root. `uv run`
    executes inside the project's `.venv` — nothing to activate, and the
    environment is re-synced on the fly.
*   **Inside the Docker container, drop the `uv run ` prefix** and type
    `python mywi.py ...`: the image already puts its environment on the `PATH`.
    The same goes for a manually activated venv (pip fallback).
*   If using Docker, first execute `docker exec -it mwi bash` to enter the container. The shell runs as the account `mwi`, not as root: the prompt looks like `mwi@<container_id>:/app$`.

```bash
# Ensure the service is running
docker compose up -d
# Enter the container
docker compose exec mwi bash
# or
docker exec -it mwi bash
#  >>> Prompt typically looks like mwi@<container_id>:/app$

# Then run any application command — without `uv run`
python mywi.py land list
```

*   Arguments like `LAND_NAME` or `TERMS` are placeholders; replace them with your actual values.
*   The tutorial notebook (`docs/mwi_tutorial.ipynb`) additionally needs `jupyter` and `pandas` — intentionally **not** project dependencies (notebook-only). Let uv provide them for the session only: `uv run --with jupyter --with pandas jupyter lab docs/mwi_tutorial.ipynb`.

If you prefer an activated venv to the `uv run` prefix:

```bash
# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Windows Command Prompt (cmd.exe)
.\.venv\Scripts\activate.bat

# Then run any application command, without `uv run`
python mywi.py land list
```

## Land Management

A "Land" is a central concept in MyWI, representing a specific research area or topic.

---

### 1. Create a New Land

Create a new land (research topic/project).

```bash
uv run python mywi.py land create --name="MyResearchTopic" --desc="A description of this research topic"
```

| Option      | Type   | Required | Default | Description                                 |
|-------------|--------|----------|---------|---------------------------------------------|
| --name      | str    | Yes      |         | Name of the land (unique identifier)        |
| --desc      | str    | No       |         | Description of the land                     |
| --lang      | str    | No       | fr      | Language code for the land (default: fr)    |
| --fullhtml  | str    | No       | FALSE   | When `TRUE`, this land's crawls store the raw HTML in `expression.html` by default |

A name already taken is refused: the command prints
`Land "<name>" already exists`, writes nothing and exits `1`.

The name goes into the names of the exported files. A new land cannot take a
name that is empty, longer than 120 characters, starts with a dot, or holds
`/`, `\` or a control character: the command prints
`Land name refused: <reason>` and exits `1`. A land created before this rule
keeps its name, and every command still takes it.

**Example:**
```bash
uv run python mywi.py land create --name="AsthmaResearch" --desc="Research on asthma and air quality" --lang="en"

# Land that stores the full HTML of every crawled page by default
uv run python mywi.py land create --name="AsthmaArchive" --desc="HTML archive" --fullhtml=TRUE
```

---

### 2. List Created Lands

List all lands or show properties of a specific land.

- List all lands:
  ```bash
  uv run python mywi.py land list
  ```
- Show details for a specific land:
  ```bash
  uv run python mywi.py land list --name="MyResearchTopic"
  ```

| Option   | Type | Required | Default | Description                      |
|----------|------|----------|---------|----------------------------------|
| --name   | str  | No       |         | Name of the land to show details |

On a database without land, `land list` prints `No land created` and exits
`0`: nothing to list is not a failure. With `--name` of a land that does not
exist, it prints the same line and exits `1`.

The detailed view shows, for each land:
- Number of dictionary terms.
- Total expressions (and how many remain to crawl).
- HTTP status distribution.
- **Fetch methods distribution** (sprint-403): which strategy provided the HTML
  for each crawled page — `aiohttp`, `curl_cffi`, `playwright`, `archive_org`,
  or `unknown` for pages crawled before the migration.
- **Full HTML storage** (sprint-html): policy `ON|OFF` and the count + cumulative
  size of expressions whose raw HTML is archived in `expression.html`. Only
  shown when the policy is on or some legacy data exists. Example:
  `Full HTML: policy=ON — 156544 expressions stored (3812.7 MB)`.
- Embedding pipeline summary (paragraphs / embeddings / pseudolinks).

---

### 3. Add Terms to a Land

Add keywords or phrases to a land.

```bash
uv run python mywi.py land addterm --land="MyResearchTopic" --terms="keyword1, keyword2, related phrase"
```

| Option   | Type | Required | Default | Description                                 |
|----------|------|----------|---------|---------------------------------------------|
| --land   | str  | Yes      |         | Name of the land to add terms to            |
| --terms  | str  | Yes      |         | Comma-separated list of terms/keywords      |

Each piece is stripped of its surrounding spaces and a blank piece is
dropped: `"climate, "` adds `climate` alone. A term of several words stays
whole. With no term left (`--terms=" , "`), the command prints
`No term given — nothing to do`, exits `0` and recomputes nothing.

---

### 4. Add URLs to a Land

Add URLs to a land, either directly or from a file.

- Directly:
  ```bash
  uv run python mywi.py land addurl --land="MyResearchTopic" --urls="https://example.com/page1, https://anothersite.org/article"
  ```
- From a file (one URL per line):
  ```bash
  uv run python mywi.py land addurl --land="MyResearchTopic" --path="/path/to/your/url_list.txt"
  ```
  *(If using Docker, ensure this file is accessible within the container, e.g., in your mounted data volume.)*

| Option   | Type | Required | Default | Description                                 |
|----------|------|----------|---------|---------------------------------------------|
| --land   | str  | Yes      |         | Name of the land to add URLs to             |
| --urls   | str  | No       |         | Comma-separated list of URLs to add         |
| --path   | str  | No       |         | Path to a file containing URLs (one per line) |

`--urls` splits on the comma: a URL that holds a comma is cut in two. Give
such a URL in a file with `--path`, one URL per line, where it stays whole.
Each non-blank URL given gets one line, then two summary lines:

```text
Added URL: https://example.com/page1 to land MyResearchTopic
Already in land: https://anothersite.org/article
Refused URL: https://example.com/report.pdf (not crawlable)
Refused URL: https://example.com/old (removed from this land)
Refused line 7: not an http(s) address
1 URLs created in land MyResearchTopic
1 URLs already in land MyResearchTopic, 3 refused
```

`Added URL` is printed for a creation only. `Already in land` is an address
the land already holds after normalization, before the call or given twice
in it. A refused URL is not crawlable (not http(s), binary extension,
address of the local network) or was removed from this land (trash or
exclusion register). A line of the file that is no http(s) address is
named by its number, its text is not printed. A file that cannot be read
(absent, a folder, not UTF-8 text) adds nothing and exits `1`, on one line of
stderr: `--path: cannot read the file (<reason>)`. The command fails
(exit `1`) when URLs are given and every one is refused; a run whose URLs
are all already in the land succeeds.

---

### 5. Gather URLs from SerpAPI (Google)

Bootstrap a land with URLs coming from Google search results via SerpAPI. Only
new URLs are inserted; existing entries keep their data but receive a title if
one was returned by the API.

```bash
uv run python mywi.py land urlist --name="MyResearchTopic" --query="(gilets jaunes) OR (manifestation)" \
  --datestart=2023-01-01 --dateend=2023-03-31 --timestep=week
```

| Option      | Type  | Required | Default | Description |
|-------------|-------|----------|---------|-------------|
| --name      | str   | Yes      |         | Land receiving the URLs |
| --query     | str   | Yes      |         | Search query (any valid Boolean string) |
| --engine    | str   | No       | google  | SerpAPI engine: `google`, `bing`, or `duckduckgo`. Date filters require `google` or `duckduckgo`. |
| --datestart | str   | No       |         | Start of the date filter (`YYYY-MM-DD`) |
| --dateend   | str   | No       |         | End of the date filter (`YYYY-MM-DD`) |
| --timestep  | str   | No       | week    | Window size when iterating between dates (`day`, `week`, `month`) |
| --sleep     | float | No       | 1.0     | Base delay (seconds) between pages to respect rate limits |
| --lang      | str   | No       | fr      | Comma-separated language list; first value is used for SerpAPI |
| --progress  | flag  | No       | off     | Print one progress line per date window (auto-enabled when a date range is set) |

> **API key** — populate `settings.serpapi_api_key` or export
> `MWI_SERPAPI_API_KEY` before running the command.

A command enters the query history as one query, however many date windows
it is cut into: one `searchquery` row (`strategy = urlist`,
`providers_requested = serpapi:<engine>`, `date_from` and `date_to` at
midnight of the first and last day of the period, `NULL` without dates,
`num_requested = 0`, `num_collected` = distinct URLs stored, `usage_report`
with the SerpAPI pages served, the errors, the last error status and, for a
period, `windows`: the step, the windows asked, done and failed), then one
`searchresultlog` row per stored URL (best rank returned by SerpAPI, else the
arrival order; providers `serpapi:<engine>`) and one `expressionquery` row
(depth 0). The row is written with the first window and completed by each
next one: an interruption only costs the window under way. `completed_at`
stays empty when a window was abandoned or the command was stopped. The
command prints `[urlist] query id=<n>` once. An URL the land already holds
under its normalized form counts as skipped, not new. No term enters the dictionary. Exit codes are unchanged.

> **See also**: the new **Multi-API Search Router** (next section) is the
> recommended way to seed Lands in MWI v2. `land urlist` is preserved for
> compatibility and one-shot Google date-filtered scrapes.

---

### 6. Multi-API Search Router

Collect URL seeds from up to **five providers** in one shot — SearXNG
(self-hosted), Brave, Serper, SerpAPI, Tavily — with two orchestration
strategies (`fallback` to preserve quotas, `parallel` for triangulation).
Every collection is journaled in the `searchquery` and `searchresultlog`
tables for reproducibility (JOSS).

#### Quick start (SearXNG only — no API key required)

```bash
# 1. Give the local SearXNG instance its key, once (docker/searxng/.env is
#    ignored by git; the compose refuses to start without SEARXNG_SECRET),
#    then start it. It listens on 127.0.0.1:8888 only.
grep -qs "^SEARXNG_SECRET=" docker/searxng/.env || (umask 077; printf "SEARXNG_SECRET=%s\n" "$(openssl rand -hex 32)" >> docker/searxng/.env)
cd docker/searxng && docker compose up -d
cd ../..

# 2. Verify which providers are configured.
uv run python mywi.py search check
# searxng yes / brave no / serper no / serpapi no / tavily no

# 3. Run a search and seed a Land.
uv run python mywi.py land create --name=DemoSearch --desc="search router demo"
uv run python mywi.py search run --land=DemoSearch \
                          --query="humanités numériques" \
                          --limit=20 --strategy=fallback
```

#### Commands

| Command | Description |
|---------|-------------|
| `uv run python mywi.py search check` | Per-provider configured/unconfigured table, and a warning when `SEARXNG_BASE_URL` sends the queries over `http` to a public address |
| `uv run python mywi.py search run --land=X --query=… [--limit=20] [--strategy=fallback\|parallel] [--language=fr] [--providers=searxng,brave]` | Execute search, dedup URLs **after URL normalisation** (tracker/parameter-order/Wayback variants of one page are merged into a single result: providers concatenated, best rank kept, title and snippet backfilled), insert Expressions in the Land. **`--limit` caps results PER PROVIDER**, not in total: with `--strategy=parallel` and two providers you can get up to `limit x providers` distinct URLs (the merged list is never truncated — truncating it would throw away the triangulation `parallel` exists for). With `fallback` you get at most `limit`, from the first provider that answers. `SearchQuery.num_requested` therefore stores a per-provider figure. |
| `uv run python mywi.py search list --land=X` | List past `SearchQuery` rows for a Land |
| `uv run python mywi.py search delete --land=X --query-id=N` | Delete a query of the history; its pages stay, and the journal keeps the query each one came from |
| `uv run python mywi.py search usage --land=X` | Aggregate per-provider usage report (calls, errors, status, quota) |

Each `search run` writes one `searchquery` row: the providers asked for in
`providers_requested` (lower case, joined by `+`; every configured provider
when `--providers` is omitted), `created_at` at the launch, before the
providers answer, and one `expressionquery` row (depth 0) per stored result,
in the transaction of its `searchresultlog` row. Besides its existing lines
it prints `[search run] query id=<n>` after the write and
`[search run] <K> refused (removed from this land or not crawlable).` after
the summary line, K counting the results the engine refused. An empty
search and a search where every provider failed both exit `0` and both
write their row; `usage_report` tells them apart. No term enters the
dictionary.

#### Configuration

Add the keys you have to `settings.py`. The dot-env file is read by **Docker Compose only** — there is no dotenv loader in `mwi/`, so a key placed there is invisible to a local `uv run python mywi.py` run:

```bash
SEARXNG_BASE_URL=http://localhost:8888  # default
BRAVE_API_KEY=...                       # optional
SERPER_API_KEY=...                      # optional
SERPAPI_API_KEY=...                     # optional (falls back to legacy serpapi_api_key)
TAVILY_API_KEY=...                      # optional
SEARCH_DEFAULT_STRATEGY=fallback        # or "parallel"
SEARCH_PROVIDER_TIMEOUT=30              # seconds
```

A missing key silently disables the corresponding provider — the router
never errors on unconfigured backends.

> 📘 **Full documentation**:
> - User guide: [`docs/search_router.md`](docs/search_router.md) (commands, legal framework, JOSS reproducibility).
> - Developer guide: [`docs/search_router_architecture.md`](docs/search_router_architecture.md) (sequence diagram, recipe to add a new provider).
> - SearXNG setup: [`docs/searxng_setup.md`](docs/searxng_setup.md).

---

### 7. Delete a Land or Expressions

Delete an entire land or only expressions below a relevance threshold.

- Delete an entire land:
  ```bash
  uv run python mywi.py land delete --name="MyResearchTopic"
  ```
- Delete expressions with relevance lower than a specific value:
  ```bash
  uv run python mywi.py land delete --name="MyResearchTopic" --maxrel=MAXIMUM_RELEVANCE
  # e.g., --maxrel=1 drops the relevance-0 pages
  ```
  `--maxrel` is an **integer** and the comparison is **strict**
  (`relevance < maxrel`), so the smallest useful value is `1`. A value below 1
  is **refused**: relevance is either NULL or a non-negative integer, so
  `relevance < 0` would match nothing, and a bare `--maxrel` (which argparse
  reads as `0`) used to be taken for "no threshold" and deleted the entire
  land. Omit the option entirely if that is what you want.

  Before deleting, the command states exactly what it is about to remove and
  waits for a `Y`:

  ```text
  the ENTIRE land "MyResearchTopic" and all its data (1843 expression(s)) will be deleted, type 'Y' to proceed :
  12 crawled expression(s) with relevance < 1 in land "MyResearchTopic", 3 protected page(s) kept will be deleted, type 'Y' to proceed :
  ```

  With `--maxrel`, protected pages are kept and counted: a page that is
  coded (it carries a tagged excerpt), corrected, marked to review or
  assigned is never deleted by the threshold (since migration 018; it used
  to go with its excerpts). Deleting the whole land spares nothing; its
  announcement adds `of which N protected, N tagged content(s), N assigned
  page(s), N page(s) in the trash` when one of those counts is not zero.
  `--prune-orphans` spares a protected orphan. `--dry-run` prints the same
  announcement.
  Any answer other than `Y` prints `Aborted`, deletes nothing and exits `1`.
  `--force` deletes without the question and reads nothing on stdin: under
  `--force` the announcement is printed, without the question, followed by
  `(--force)`. Run the same command with `--dry-run` first to see it before
  anything is deleted. `--dry-run` still previews under `--force`, and the
  refusal on a database without cascades still holds.
  `--dry-run` ends with the count of expressions the command would delete,
  orphans included. `--expect=N` with that count binds the deletion to the
  preview: when the count is another one by then, nothing is deleted and the
  exit code is `1`. It holds for the three scopes, `--maxrel`,
  `--prune-orphans` and the whole land.
- Delete low-relevance pages **and** the uncrawled links they orphaned:
  ```bash
  # Preview first (counts orphans, deletes nothing)
  uv run python mywi.py land delete --name="MyResearchTopic" --maxrel=1 --prune-orphans --dry-run
  # Then apply
  uv run python mywi.py land delete --name="MyResearchTopic" --maxrel=1 --prune-orphans
  ```
  Deleting relevance-0 pages removes their outgoing links; the uncrawled URLs they
  had discovered can be left with no incoming link at all. `--prune-orphans` deletes
  those unreachable, still-uncrawled expressions (`depth > 0`, never fetched, no
  incoming link). Seeds (`depth 0`), crawled pages, and links still reachable from a
  surviving page are always kept.

| Option         | Type | Required | Default | Description                                         |
|----------------|------|----------|---------|-----------------------------------------------------|
| --name         | str  | Yes      |         | Name of the land to delete                          |
| --maxrel       | int  | No       |         | Only delete crawled expressions with `relevance < maxrel`. Must be **>= 1**; a lower or bare value is refused. Protected pages (coded, corrected, to review, assigned) are kept. Omit it to delete the whole land. |
| --prune-orphans| flag | No       | False   | After the --maxrel deletion, also delete uncrawled expressions left with no incoming link (depth>0, fetched_at IS NULL). With --maxrel absent, prunes only currently-orphaned uncrawled URLs (never deletes the whole land). |
| --dry-run      | flag | No       | False   | Preview only: report how many expressions/orphans would be deleted, without deleting anything |
| --force        | flag | No       | False   | Delete without the `Y` confirmation (stdin is not read). `--dry-run` still previews |
| --expect       | int  | No       |         | Count printed by `--dry-run`: delete nothing when it changed since |
| --vacuum       | flag | No       |         | Run VACUUM after deletion to reclaim disk space (slow on large databases) |


## Multilingual Lands

Relevance scoring is language-aware: tokenization and stemming use the
language(s) declared on the land (`--lang`), not just French.

```bash
# Single-language English land
uv run python mywi.py land create --name="EnglishTopic" --desc="..." --lang=en

# Multilingual land: one lemma per language for every term (union matching)
uv run python mywi.py land create --name="BilingualTopic" --desc="..." --lang=fr,en
uv run python mywi.py land addterm --land="BilingualTopic" --terms="work, policy"
```

Key facts:

- **Supported stemming languages** (Snowball, ISO 639-1): `ar`, `da`, `de`,
  `en`, `es`, `fi`, `fr`, `hu`, `it`, `nl`, `no`, `pt`, `ro`, `ru`, `sv`.
  Unsupported languages fall back to lowercase identity (no stemming).
- **Tokenization** uses the per-language NLTK punkt model when available;
  `ar`, `hu` and `ro` have no punkt model and use a unicode-aware fallback
  tokenizer (Cyrillic, Arabic and Greek scripts are fully supported).
- Each page is tokenized and stemmed in **its own language** when it belongs
  to the land's languages, otherwise in the land's primary language.
- A page whose detected language is outside the land's languages scores
  `0`, at the crawl and in every recalculation (`land readable`,
  `land consolidate`, `land addterm`, `land relemm`). A page without a
  detected language is not rejected.
- `search run` and `land urlist` inherit the land's primary language when
  `--language` / `--lang` is not given.
- **Existing non-French lands** created before this feature were lemmatized
  with the French stemmer. Fix them with:

  ```bash
  uv run python mywi.py db migrate                      # adds word.lang (migration 011)
  uv run python mywi.py land relemm --name="EnglishTopic"  # re-stems terms + recomputes relevance
  ```


## Data Collection

### 1. Crawl Land URLs

Crawl the URLs added to a land to fetch their content.

```bash
uv run python mywi.py land crawl --name="MyResearchTopic" [--limit=NUMBER] [--http=HTTP_STATUS_CODE] [--retry-status=CSV]
```

| Option         | Type   | Required | Default        | Description                                                                 |
|----------------|--------|----------|----------------|-----------------------------------------------------------------------------|
| --name         | str    | Yes      |                | Name of the land whose URLs to crawl                                        |
| --limit        | int    | No       |                | Maximum number of URLs to crawl in this run                                 |
| --http         | str    | No       |                | Re-crawl only pages that previously resulted in this HTTP error (e.g., 503) |
| --retry-status | str    | No       |                | Comma-separated codes to retry, ignoring `fetched_at` (e.g., `403,429`)     |
| --retry-before | str    | No       |                | With `--retry-status`: only the pages last fetched before this ISO date (local time without an offset), so that runs chained with `--limit` under one date never retry a page twice |
| --depth        | int    | No       |                | Only crawl URLs that remain to be crawled at the specified depth; with `--query-id`, the depth from the query, `0` to `3` |
| --query-id     | int    | No       |                | Crawl the pages of this search query of the land only (see below) |
| --max-depth    | int    | No       | last depth, else 1 | With `--query-id`: depth aimed at from the query, `0` (its results only) to `3`; not with `--depth` |
| --fullhtml     | str    | No       | (land default) | Override the land's HTML-storage policy (`TRUE`/`FALSE`) for this crawl     |
| --issuecrawl   | str    | No       | (setting)      | `TRUE` (or bare): controversy-analysis prompt for this run (see below); `FALSE`: the standard prompt, even when `openrouter_issue_mode` is on; absent: the `openrouter_issue_mode` setting |
| --llm          | str    | No       | (settings)     | OpenRouter gate of this run: `false` never calls it; absent or `true`, it is called when the settings enable it (see below) |

**Examples:**
```bash
uv run python mywi.py land crawl --name="AsthmaResearch"
uv run python mywi.py land crawl --name="AsthmaResearch" --limit=10
uv run python mywi.py land crawl --name="AsthmaResearch" --http=503
uv run python mywi.py land crawl --name="AsthmaResearch" --depth=2
uv run python mywi.py land crawl --name="AsthmaResearch" --depth=1 --limit=5
uv run python mywi.py land crawl --name="AsthmaResearch" --fullhtml=TRUE   # archive the raw HTML
uv run python mywi.py land crawl --name="AsthmaResearch" --retry-status=403,429   # backfill cascade
uv run python mywi.py land crawl --name="AsthmaResearch" --issuecrawl     # controversy-analysis gate
uv run python mywi.py land crawl --name="AsthmaResearch" --llm=false      # no paid LLM call
uv run python mywi.py land crawl --name="AsthmaResearch" --query-id=12 --max-depth=2   # one search query
uv run python mywi.py land crawl --name="AsthmaResearch" --query-id=12 --depth=1       # its depth 1 alone
```

> **Crawl one search query (`--query-id`, `--max-depth`)** — the results of
> `search run` and `land urlist` are tied to their query (depth 0 in
> `expressionquery`). `--query-id=N` reads the pages of that query only:
> its results, then the pages they link to, level by level down to
> `--max-depth`, in one run. With `--depth` instead, it reads the pages at
> that depth from the query alone, so that the depths can be crawled one
> after the other; the levels above lead to them without being fetched, the
> queue printed is the one of that depth, and the two options are refused
> together. A page reaches
> the query through the links stored in the land, whichever crawl stored
> them: a page the corpus or another query already fetched is tied to the
> query without being fetched again, and a page shared by two queries counts
> in both. The links of a page are followed while its depth from the query
> is below `--max-depth`; a page outside the query is never read. A page
> read at the last level of a crawl stores no outgoing link (and a page
> read again there keeps the ones it had): when a deeper crawl reaches it
> above its last level, already fetched and without links, its links are
> rebuilt from its stored text as `land consolidate` does, without a fetch,
> before the next level (line `[crawl] query id=<n> depth <d>/<D>: <k>
> page(s) relinked from their stored text`); a page of relevance 0 is left
> as it is, as the crawl follows none of its links. Without
> `--max-depth`, the depth of the last crawl of the query applies, else 1.
> A query of another land, `--max-depth` without `--query-id`, or a depth
> outside 0 to 3 is refused before anything is written (exit code 1). The
> crawl prints one line per level and the queue left at the end, then the
> usual summary (the batch marker carries the depth from the query):
> ```
> [crawl] query id=12 depth 0/2: 20 page(s) to fetch
> [crawl] query id=12 depth 1/2: 143 page(s) to fetch
> [crawl] query id=12 depth 2/2: 610 page(s) to fetch
> [crawl] query id=12 queue: 0 page(s) left
> 770 expressions processed (3 errors)
> ```
> `searchquery.crawl_depth` takes the depth aimed at as soon as the crawl
> starts, and `crawled_at` is cleared; `crawled_at` is set (UTC) at the end
> only when no page of the query is left to fetch down to that depth: a run
> cut by `--limit` or interrupted leaves it empty, and the next run reads
> what is left. A page fetched for another query never sets it. A crawl of
> the whole land ties what it finds to every query already crawled, down to
> the depth of its last crawl; a query never crawled keeps its results only.

> **Protected pages and removed addresses** — a page coded, corrected,
> marked to review or assigned keeps its text: the crawl does not read it
> again, `--http` and `--retry-status` included. A page marked or assigned
> before its first fetch has no text yet: it is fetched, and keeps its
> marks. A page protected while it was being fetched keeps its text, its
> links and its media. A link towards an address removed from the land or
> excluded is refused; the crawl counts them after its summary:
> `[crawl] 2 link(s) to removed addresses`.

> **LLM gate of a crawl (`--llm`)** — the crawl calls the OpenRouter gate on
> each page fetched as soon as the settings enable it (`openrouter_enabled`, a
> key and a model), a paid call per page. `--llm=false` turns it off for this
> run, whatever the settings (the crawl prints `OpenRouter gate: off for this
> run (--llm=false)`); without the option, or with `--llm=true`, the settings
> decide, as before. A page costs one call at most, so `--limit` bounds the
> calls of the run; the cap `openrouter_max_calls_per_run` bounds them too, and
> the pages beyond it are fetched without a verdict. With `--llm=true`, or as
> soon as the gate was asked, the crawl ends with one line:
> `[crawl] llm calls=… yes=… no=… unreadable=… errors=… budget_skipped=…
> prompt_tokens=… completion_tokens=…`. `land readable` and `land consolidate` read an absent
> `--llm` as `false`.

> **Controversy-analysis mode (`--issuecrawl`)** — when the OpenRouter gate is
> enabled, `--issuecrawl` (or `--issuecrawl=TRUE`) forces it into *issue mode*
> for this run, overriding the `openrouter_issue_mode` setting default;
> `--issuecrawl=FALSE` forces the standard prompt. Any other value is refused
> (exit code 2). In issue mode the gate keeps only
> editorial / position-taking pages that engage the project's issue (a stance,
> argument, opinion, analysis, or substantive information) and rejects
> index/summary/navigation pages and generic company-presentation pages. See
> [OpenRouter Relevance Gate](#optional-openrouter-relevance-gate-ai-yesno-filter)
> for details.

> **Anti-Cloudflare cascade** — if `aiohttp` returns a "retryable" status
> (`403`, `406`, `429`, `503`, `520`, `521`, `523`, `526`, `ERR`), MWI automatically falls
> back to `curl_cffi` (TLS impersonation, ON by default), then optionally
> Playwright (`crawl_fallback_playwright=True` to enable, ~3-5 s/page),
> then archive.org (ON by default; `crawl_fallback_archive_org = False` keeps
> every request of a crawl on the page's own host, and turns off the Wayback
> lookup of `land readable` as well). The strategy that finally provided the HTML is recorded
> in `expression.fetch_method` (visible in `uv run python mywi.py land list`).
> Use `--retry-status=403,429` to re-run the cascade on previously crawled
> URLs without resetting their `fetched_at`. Configuration block:
> `crawl_fallback_*` keys in `settings-example.py`.
>
> **The crawl reads nothing on the local network.** A page, a link, a media or
> a redirection that leads to `127.0.0.1`, `192.168.x.x` or a name that
> resolves to such an address is not read, so that the answer of a router or of
> another service never enters a corpus; the status of the page is `000`. Set
> `crawl_allow_local_addresses = True` in `settings.py` to crawl an intranet.
> The host is judged as the clients read it (`http://%31%32%37.0.0.1/` is
> `127.0.0.1`), then the address each connection reaches, at every redirection.
> Four limits. `curl_cffi` and Chromium look a name up again after it was
> judged: one that changes its address in between is asked, its answer dropped.
> Chromium follows a redirection before it can be judged: here too the local
> address is asked, its answer dropped. A script of a page read by Chromium may
> open a WebSocket to a local address and write in the page what it answers:
> nothing stops it. Behind an HTTP proxy named in the environment, which opens
> the connections itself, the names alone are judged, and the redirections
> Mercury Parser follows are not checked.
>
> **TLS certificates are not verified during `land crawl`.** This is a
> deliberate trade-off, not an oversight: institutional sites with expired or
> misconfigured certificates are common in historical corpora, and dropping
> them would silently bias the sample. The consequence is that the origin
> server is not cryptographically authenticated for this one code path — a
> stored page could in principle come from an unauthenticated intermediary.
> Every other network path (`land readable`, `land medianalyse`,
> `land reanalyze`, `domain crawl`, `heuristic update --fetch-missing`, and
> the `curl_cffi` fallback) does verify certificates. Re-enable verification
> if you ever collect from a network you do not control.

> **Full HTML archiving (`--fullhtml`, sprint-html)** — when active,
> the raw HTML returned by the cascade is persisted in `expression.html`
> **before** any extraction step. This means a page that successfully
> downloaded but failed Trafilatura/BeautifulSoup parsing (Cloudflare
> interstitials, JS-only sites, broken markup) is still archived —
> exactly the cases for which you typically enable the option.
> Storage size is capped at `settings.fullhtml_max_size_kb`
> (default 5 MB per page) to protect the SQLite WAL cache from
> pathological pages; set the cap to `0` to disable. Audit the
> archive size at any time with `uv run python mywi.py land list --name=X`
> (line `Full HTML: policy=ON — N stored (X.Y MB)`) or directly
> in SQL:
> ```sql
> SELECT fetch_method,
>        SUM(CASE WHEN html IS NOT NULL THEN 1 ELSE 0 END) AS with_html,
>        COUNT(*) AS total
>   FROM expression WHERE land_id=?
>   GROUP BY fetch_method;
> ```

> **Tip (Bash)** — Running multiple small batches can be faster than a single huge crawl. On macOS/Linux you can loop the crawler in one line:
> ```bash
> for i in {1..100}; do uv run python mywi.py land crawl --name="melenchon" --depth=0 --limit=100; done
> ```
> The loop is a **throughput** option, not a completeness one. Until
> 2026-09 it was silently load-bearing: batching used `OFFSET` over a
> selection the crawler itself shrinks, so a single run reached only about
> half of the pending URLs and you had to re-run it. That is fixed — one
> `land crawl` now visits every pending expression. If an older land still
> reports "remaining to crawl" after a clean run, just crawl it once more.

---

### 2. Fetch Readable Content (Mercury Parser Pipeline)

Extract high-quality, readable content using the **Mercury Parser autonomous pipeline**. This modern system provides intelligent content extraction with configurable merge strategies and automatic media/link enrichment.

**Prerequisites:** Requires the `mercury-parser` CLI tool — except for pages whose
raw HTML is already stored (`--fullhtml`), which are extracted locally and never
reach Mercury:
```bash
sudo npm install -g @postlight/mercury-parser
```

> **Stored HTML path.** When `expression.html` is available, the pipeline extracts
> from it with the exact same Trafilatura call as the crawl, so the two paths cannot
> drift apart and re-running `land readable` on a `--fullhtml` land does not
> needlessly rewrite every page (which would also replay the LLM gate). Until 2026-09
> this path filled an internal field the pipeline never read: pages came out dated as
> "read" with an empty body. A non-empty `readable` is also never replaced by a
> **shorter** one — stored HTML is capped by `settings.fullhtml_max_size_kb`, so
> re-extracting from a truncated archive could only lose text.
>
> If a land was affected, reset the marker on the empty ones and re-run (back up
> first, see [Keep the database schema current](#keep-the-database-schema-current)):
> ```sql
> UPDATE expression SET readable_at = NULL
>  WHERE land_id = <id> AND html IS NOT NULL
>    AND (readable IS NULL OR readable = '');
> ```
> then `land readable`, then `land consolidate`.

**Command:**
```bash
uv run python mywi.py land readable --name="MyResearchTopic" [--limit=NUMBER] [--depth=NUMBER] [--merge=STRATEGY] [--llm=true|false] [--issuecrawl]
```

| Option   | Type   | Required | Default | Description                                         |
|----------|--------|----------|---------|-----------------------------------------------------|
| --name   | str    | Yes      |         | Name of the land to process                         |
| --limit  | int    | No       |         | Maximum number of pages to process in this run      |
| --depth  | int    | No       |         | Maximum crawl depth to process (e.g., 2 = seeds + 2 levels) |
| --merge  | str    | No       | smart_merge | Merge strategy for content fusion (see below): `smart_merge`, `mercury_priority` or `preserve_existing`; any other value is refused before any work (exit code `1`) |
| --llm    | bool   | No       | false   | Enable OpenRouter relevance check (`true` to activate) |
| --issuecrawl | str | No      | (setting) | `TRUE` (or bare) forces the controversy-analysis prompt for this run, `FALSE` the standard one; absent: the `openrouter_issue_mode` setting |

**Merge Strategies:**

- **`smart_merge`** (default): Intelligent fusion based on field type
  - Titles: prefers longer, more informative titles
  - Content: Mercury Parser takes priority (cleaner extraction)
  - Descriptions: keeps the most detailed version
  
- **`mercury_priority`**: Mercury always overwrites existing data
  - Use for data migration or when Mercury extraction is preferred
  
- **`preserve_existing`**: Only fills empty fields, never overwrites
  - Keeps the text, title and description already stored; it is not free
    of loss: like the two others, it rebuilds the links of the page from
    its final text and removes the media that text no longer cites

**Pipeline Features:**

- **High-Quality Extraction**: Mercury Parser provides excellent content cleaning
- **Bidirectional Logic**: 
  - Empty database + Mercury content → Fills from Mercury
  - Full database + Empty Mercury → Preserves database (abstains)
  - Full database + Full Mercury → Applies merge strategy
- **Automatic Enrichment**: 
  - Extracts and links media files (images, videos)
  - Creates expression links from discovered URLs
  - Updates metadata (author, publication date, language)
  - Recalculates relevance scores
- **Progress**: each batch prints `Processing batch <n>/<total>` on standard
  output as it starts.
- **Links after an update**: the links of an updated page are rebuilt from
  its readable text alone. When at least one page was updated, the run
  prints, just before its summary line, a line that names
  `land consolidate --name=<land>`, which extracts them again, from the
  stored HTML too when the land keeps it.
- **Extraction failures**: a page for which no text is obtained, an error
  answer of Mercury included (a page answering 404), or an extraction that
  answers an empty text and leaves the page without one, is marked read all the
  same (it is not tried again) and counted in `processed`, not in the
  errors. When there are any, the run adds
  `[readable] <n> extraction failure(s)` after its summary line.
- **Protected pages**: a page that a researcher coded, corrected, marked to
  review or assigned, and that holds a text, is neither selected nor
  rewritten, whatever the strategy, including when it becomes protected
  during the run. A page marked or assigned before it had any text is
  extracted and keeps its marks: the rule of the crawl.
- **Wayback**: after a Mercury failure, the Wayback Machine is asked for a
  snapshot unless `crawl_fallback_archive_org = False`; that setting covers
  the extraction as well as the crawl.

**Examples:**
```bash
# Basic extraction with smart merge (default)
uv run python mywi.py land readable --name="AsthmaResearch"

# Process only first 50 pages with depth limit
uv run python mywi.py land readable --name="AsthmaResearch" --limit=50 --depth=2

# Mercury priority strategy (overwrites existing data)
uv run python mywi.py land readable --name="AsthmaResearch" --merge=mercury_priority

# Conservative strategy (only fills empty fields)
uv run python mywi.py land readable --name="AsthmaResearch" --merge=preserve_existing

# Advanced: Limited processing with specific strategy
uv run python mywi.py land readable --name="AsthmaResearch" --limit=100 --depth=1 --merge=smart_merge

# Trigger OpenRouter validation (requires OpenRouter configuration)
uv run python mywi.py land readable --name="AsthmaResearch" --llm=true

# Validate in controversy-analysis mode (issue mode) for this run
uv run python mywi.py land readable --name="AsthmaResearch" --llm=true --issuecrawl
```

**Output:** The pipeline provides detailed statistics including:
- Number of expressions processed
- Success/error rates
- Update counts per field type
- Performance metrics

**Note:** This pipeline replaces the legacy readable functionality, providing better content quality, robustness, and flexible merge strategies for different use cases.

---

### 3. Capture SEO Rank Metrics

Fetch SEO Rank metrics for each expression and store the raw JSON payload in the database.

**Prerequisites:**

- Provide `seorank_api_key` in `settings.py` or export `MWI_SEORANK_API_KEY` before running the command.
- Optionally adjust `seorank_request_delay` to respect the provider's throttling policy (default: one second between calls).

**Command:**
```bash
uv run python mywi.py land seorank --name="MyResearchTopic" [--limit=NUMBER] [--depth=NUMBER] [--force]
```

| Option   | Type    | Required | Default | Description |
|----------|---------|----------|---------|-------------|
| --name   | str     | Yes      |         | Land whose expressions will be enriched |
| --limit  | int     | No       |         | Maximum number of expressions to query in this run |
| --depth  | int     | No       |         | Restrict to expressions at a specific crawl depth |
| --http   | str     | No       | 200     | Filter by HTTP status (`all` to disable the filter) |
| --minrel | int     | No       | 1       | Only process expressions with `relevance` ≥ this value |
| --force  | boolean | No       | False   | Re-fetch even if `expression.seorank` already contains data |

**Behavior:**

- By default only expressions without SEO Rank data are selected. Use `--force` to refresh existing entries.
- `--http` defaults to `200`; pass `--http=all` (or `any`) to include every status code.
- `--minrel` (int) defaults to `1`; set to `0` to include pages with relevance `0`.
- `--limit` applies after filtering; set it to keep the run short during testing.
- Each successful call stores the JSON response as-is in the `expression.seorank` column (text field).
- Errors or non-200 HTTP responses are logged and the command continues with the next URL. A `401`, `402` or `403` (key or account refused) is not retried; other statuses, timeouts and network errors are tried up to `seorank_max_retries` times (default 3).
- After 5 URLs in a row without data the run stops, with `[seorank] stopped after 5 consecutive failures` before the statistics: the service is down or refuses the key.
- The API key travels in the path of the address called: no message prints that address nor the text of a network error, only the type of the error and the page, the key replaced by `***` wherever it could appear.
- `--limit` is the budget of the run: each page costs one to three requests. Exit code `1` when every page processed failed (nothing selected is a success). `--dry-run` is refused, whatever its value but `FALSE` (exit code `1`, nothing sent).

**Example:**
```bash
# Enrich the first 100 seed URLs (depth 0) for the "AsthmaResearch" land
uv run python mywi.py land seorank --name="AsthmaResearch" --depth=0 --limit=100

# Refresh every stored payload, regardless of current values
uv run python mywi.py land seorank --name="AsthmaResearch" --force
```

**Tip:** Once data is stored you can inspect it directly via SQLite (`SELECT seorank FROM expression WHERE id=…`) or load it in Python with `json.loads` for downstream analysis.

**Payload fields (SEO Rank API):**
- `sr_domain` – domain that the metrics refer to.
- `sr_rank` – provider’s global SEO Rank score (lower values indicate stronger authority).
- `sr_kwords` – number of tracked keywords the domain currently ranks for.
- `sr_traffic` – estimated monthly organic visits attributed to the domain.
- `sr_costs` – estimated ad-equivalent cost (in USD) of the organic traffic.
- `sr_ulinks` – count of outgoing links found on the analysed URL.
- `sr_hlinks` – total backlinks pointing to the URL (all HTTP links).
- `sr_dlinks` – number of unique referring domains that link to the URL.
- `fb_comments` – Facebook comments recorded for the URL.
- `fb_shares` – Facebook share events recorded for the URL.
- `fb_reac` – Facebook reactions (likes, etc.) recorded for the URL.


### 4. Media Analysis

Analyze the images associated with expressions in a land. This command fetches each image, measures its properties, and stores the results in the database. Sounds and videos are left out: nothing in them is measured.

```bash
uv run python mywi.py land medianalyse --name=LAND_NAME [--depth=DEPTH] [--minrel=MIN_RELEVANCE] [--missing] [--limit=N] [--path=NUMBERS_FILE]
```

| Option | Type | Required | Default | Description |
|---|---|---|---|---|
| `--name` | str | Yes | | Name of the land to analyze media for. |
| `--depth` | int | No | 0 | Only analyze media for expressions up to this crawl depth. |
| `--minrel` | int | No | 0 | Only analyze media for expressions with relevance greater than or equal to this value. |
| `--missing` | flag | No | off | Only the images never analyzed, or whose analysis failed. |
| `--limit` | int | No | all | At most so many images: the never analyzed first, then the failed, the one tried longest ago first. |
| `--path` | str | No | | Only the images of this file: their numbers, one per line. |

**Example:**
```bash
uv run python mywi.py land medianalyse --name="AsthmaResearch" --depth=2 --minrel=1 --missing --limit=1000
```

Every option narrows the others. The images are chosen once, at the start; `Image progress: 12/1000 images` follows the analysis.

**Notes:**
- This process downloads media files to perform detailed analysis.
- Configuration for media analysis (e.g., `media_min_width`, `media_max_file_size`) can be found in `settings.py`.
- The results, including dimensions, file size, format, dominant colors, EXIF data, and hashes, are stored in the database.
- **Two fingerprints, two questions.** `image_hash` is a SHA-256 of the downloaded bytes and answers *"is this the same FILE?"* — re-encode a PNG at another compression level and the hash is unrelated. `perceptual_hash` is a 64-bit dHash and answers *"is this the same IMAGE?"* — a photo reprinted by another outlet after a recompression or a resize keeps a close fingerprint, which is how you measure image circulation across a corpus. Until 2026-09 only the first existed, under a comment and a documentation that called it "perceptual".
- **`perceptual_hash` is NULL on everything analysed before migration 016.** It cannot be backfilled from the database — the bytes are not stored. Run `uv run python mywi.py db migrate`, then `uv run python mywi.py land reanalyze --name=LAND` to fill it. That re-downloads one file per media, so go in steps with `--limit` on a large land.
- **Your measurements survive `land consolidate`.** Since 2026-09 consolidation reconciles media rows by URL instead of deleting and recreating them, so analysed media keep their `id` and their enrichment columns.
- `land readable` (Mercury) sees **markdown images only**. Video, audio and HTML `<img>` media discovered by the crawl are still dropped on that path — this predates the reconciliation work and is unchanged. Run `land consolidate` after `land readable` if you need them back.

**Media maintenance verbs:**

```bash
# Aggregate statistics: totals, formats, dimension/size buckets, duplicates by hash
uv run python mywi.py land media_stats --name=LAND_NAME [--near=5]

# Pure dry-run: count + up to 20 example URLs of non-conforming media (deletes nothing)
uv run python mywi.py land preview_deletion --name=LAND_NAME [--minwidth=N] [--minheight=N] [--maxsize=MB]

# Re-analyze media (never-analyzed / errored first);
# --suppress deletes non-conforming media AFTER confirmation, --force without it
uv run python mywi.py land reanalyze --name=LAND_NAME [--limit=N] [--minwidth=N] [--minheight=N] [--maxsize=MB] [--suppress [--force] [--expect=N]]
```

With `--suppress`, the question comes after the re-analysis, which counts
the media to delete: `This will DELETE <n> non-conforming media from land
'<name>'. Type 'Y' to proceed:`. Any answer other than `Y` prints
`Aborted`, deletes nothing and exits `1`. `--force` deletes them without
the question and reads nothing on stdin. `land reanalyze` reads no
`--dry-run`: `land preview_deletion` with the same criteria counts the
analyzed media that fail them, as measured before the re-analysis.

To delete exactly what the preview counted, give its count: `--suppress
--expect=N` analyzes nothing again, and deletes nothing (exit `1`) when the
non-conforming media are no longer `N`.

`land medianalyse` and `land reanalyze` end with a count of failures
(`[medianalyse] 3 failed`, `[reanalyze] 3 failed`), each reason kept in
`analysis_error`. A download that brings nothing erases no measure already
taken; a later success clears the reason. Videos and audio files are not
taken: only images are measured.

Criteria defaults come from `settings.media_min_width`, `media_min_height`
and `media_max_file_size`. A width, height or file size that stays unknown
(NULL: a video, an audio file, an SVG, a failed download) is not judged:
`land preview_deletion` does not count such a media and
`land reanalyze --suppress` keeps it. A known value beyond its limit still
counts, whatever the others.

---

### 5. Crawl Domains

Get information from domains that were identified from expressions added to lands.

```bash
uv run python mywi.py domain crawl [--limit=NUMBER] [--http=HTTP_STATUS_CODE]
```

| Option   | Type   | Required | Default | Description                                                                 |
|----------|--------|----------|---------|-----------------------------------------------------------------------------|
| --limit  | int    | No       |         | Maximum number of domains to crawl in this run                              |
| --http   | str    | No       |         | Re-crawl only domains that previously resulted in this HTTP error (e.g., 503). `ERR` matches **all** failure statuses (`ERR_*`, `ARC_NO_HTML`, `REQ_NO_HTML`, `000`) |

**Examples:**
```bash
uv run python mywi.py domain crawl
uv run python mywi.py domain crawl --limit=5
uv run python mywi.py domain crawl --http=404
uv run python mywi.py domain crawl --http=ERR   # retry every failed domain
```

A title, description or keywords corrected by hand in MyWebAPI (a `journal` row on the domain) is kept: the crawl fills the other fields and records the HTTP status. The domains read longest ago come first, so the next bounded run goes on where the last one stopped.

---

## Exporting Data

Export data from your lands or tags for analysis in other tools.

### 1. Export Land Data

Export data from a land in various formats.

`pagecsv` and `pagegexf` include any SEO Rank fields stored in `expression.seorank`; missing or `unknown` values are exported as `na`.


```bash
uv run python mywi.py land export --name="MyResearchTopic" --type=EXPORT_TYPE [--minrel=MINIMUM_RELEVANCE]
```

| Option   | Type   | Required | Default | Description                                                                 |
|----------|--------|----------|---------|-----------------------------------------------------------------------------|
| --name   | str    | Yes      |         | Name of the land to export                                                  |
| --type   | str    | Yes      |         | Export type (see below)                                                     |
| --minrel | int    | No       |         | Minimum relevance for expressions to be included in the export              |

An export that writes no record prints `No records to export, check
crawling state or lower minimum relevance threshold` and exits `1`. The
file is written all the same: empty, or holding its header, or
`{"nodes": [], "links": []}` for the two JSON graphs.

The file is written in the data folder as
`export_land_<land>_<type>_<timestamp>` followed by the extension of its
type: `.csv` for the CSV types, the three `pseudolinks*` types included,
`.gexf`, `.json`, and `.zip` for `corpus` and `htmldump`. In the name of the
land, a slash, a backslash or a control character becomes `_`, and the name is
cut when that of a file would pass 255 bytes. The success line,
`Successfully exported <n> records to <path>`, prints the path written.
`nodelinkcsv` and `corpus` write several files from that base,
`<base>_<part>.csv` and `<base>_<nnnnn>.zip`: their line prints the base
followed by the pattern of these names, `<base>_*.csv` or `<base>_*.zip`.

**EXPORT_TYPE values:**
- `pagecsv`: CSV of pages
- `pagegexf`: GEXF graph of pages — **inter-domain edges only**. An edge between two pages of the same site is dropped, while `nodelinkcsv` (`*_pageslinks.csv`) and `pagesjson` keep it. Deliberate (a Gephi page map is usually read for inter-site circulation), but it means the GEXF and the CSV of the same land do not carry the same edge count: use `nodelinkcsv` or `pagesjson` for the complete page graph.
- `fullpagecsv`: CSV with full page content
- `nodecsv`: CSV of nodes
- `nodegexf`: GEXF graph of nodes
- `mediacsv`: CSV of media links
- `corpus`: Raw text corpus
- `pseudolinks`: CSV of semantic paragraph pairs (source/target expression, domain, paragraph indices, relation score, confidence, snippets)
- `pseudolinkspage`: CSV of page‑level aggregated pseudolinks (expression↔expression). Columns: Source_ExpressionID, Target_ExpressionID, Source_DomainID, Target_DomainID, PairCount, EntailCount, NeutralCount, ContradictCount, AvgRelationScore, AvgConfidence.
- `pseudolinksdomain`: CSV of domain‑level aggregated pseudolinks (domain↔domain). Columns: Source_DomainID, Source_Domain, Target_DomainID, Target_Domain, PairCount, EntailCount, NeutralCount, ContradictCount, AvgRelationScore, AvgConfidence. Intra-domain pairs (self-loops in the domain graph) are excluded.
- `nodelinkcsv`: Generates 4 CSV files for complete network analysis:
  - `*_pagesnodes.csv`: Expression nodes with all fields (id, url, domain_id, domain_name, title, description, keywords, lang, relevance, depth, http_status, created_at, published_at, fetched_at, approved_at, readable_at, validllm, validmodel) + dynamic SEO rank columns (sr_rank, sr_traffic, fb_shares, etc.)
  - `*_pageslinks.csv`: All expression links (source_id, source_url, source_domain_id, target_id, target_url, target_domain_id, context, dom, **kind**). Self-loops (source = target) are never exported. `kind` is the structural zone of the link (`body`, `nav`, `toc`, `reco`, `ref`) — see **Link profiles** below; rows written before migration 014 have no kind and are exported as `body`.
  - `*_domainnodes.csv`: Domain nodes with aggregations (id, name, title, description, http_status, nbexpressions, average_relevance, first_expression_date, last_expression_date)
  - `*_domainlinks.csv`: Aggregated inter-domain links (source_domain_id, source_domain_name, target_domain_id, target_domain_name, link_count)
  - With `--fullhtml=TRUE` (requires a land crawled with `--fullhtml`), emits the 4 `*fullhtml.csv` files **instead of** the base 4 — the flag *switches* which network is exported (not additive), so run a separate export without it to also get the MyWI network. These are the **raw link network** rebuilt from *every* `<a href>` in `expression.html` (closed network — targets restricted to corpus pages qualified by `--minrel`). `*_pageslinksfullhtml.csv` uses Gephi columns `Source,Target,Weight` (Weight left empty) plus `weightbody` (`1` if the edge exists in `ExpressionLink`), `weighthtml` (raw anchor multiplicity for edges found only in the stored HTML) and `citation` (`1` if the link appears in the source page's `readable` markdown — a citation written in the text by the author; `0` for nav/footer/raw-only links or when the readable is missing); `*_domainlinksfullhtml.csv` uses `in_mwi` + `out_mwi`. This lets you compare MyWI's *citation* link network (`ExpressionLink`, from the readable content) to a classic crawler's *whole-page* network. The export prints a 3-way coverage report (raw∩mywi / raw\mywi / mywi\raw). Without stored HTML the files are emitted empty (header only) with a warning.
- `nodesjson`: **Domain** graph as a force-graph `{nodes, links}` JSON file (for `react-force-graph`, D3, Sigma). One node per domain carrying at least one expression with `relevance >= minrel`, with 9 analytical fields (`id, name, title, description, keywords, nbexpressions, average_relevance, first_expression_date, last_expression_date`) **plus** `corpus` — a sorted array of that domain's expressions, each a nested object `{title, urlarticle, description, published_at}`. Links are directed inter-domain edges with `value` = page-to-page link count. Output is deterministic. Conforms to `docs/graph.schema.json`.
- `pagesjson`: **Page** graph as a force-graph `{nodes, links}` JSON file. One node per `Expression` with the `pagecsv` fields (minus `depth`/`readable`), `tags` as a sorted array, and `seorank` as a nested object (`{}` when absent). Absent values are JSON `null` (not the CSV `na` sentinel). Links are page-to-page edges of the closed `minrel` network (intra-domain kept, no aggregation, self-loops excluded). Output is deterministic. Conforms to `docs/graph.schema.json`.
- `selectioncsv`, `fullselectioncsv`: the columns of `pagecsv` and `fullpagecsv` for chosen pages only. `--path=FILE` is required and gives their numbers, one per line. `--minrel` does not apply: a chosen page is exported whatever its relevance, absent included. The command prints `Selection: <n> asked, <k> exported, <m> not in the land`. A missing, empty or malformed file exports nothing and exits `1`; the other types refuse `--path`.
- `htmldump` (sprint-html E): Zip archive of the raw HTML stored via
  `--fullhtml`. Contains one `{expression_id}.html` per expression where
  `html IS NOT NULL` plus a `manifest.csv` listing
  `id, url, http_status, fetch_method, fetched_at, relevance, size_bytes`
  for downstream replication tooling. Skips expressions with no stored HTML;
  honors `--minrel` like other exports.

**Examples:**
```bash
uv run python mywi.py land export --name="AsthmaResearch" --type=pagecsv
uv run python mywi.py land export --name="AsthmaResearch" --type=corpus --minrel=0.7
uv run python mywi.py land export --name="AsthmaResearch" --type=pseudolinks
uv run python mywi.py land export --name="AsthmaResearch" --type=pseudolinkspage
uv run python mywi.py land export --name="AsthmaResearch" --type=pseudolinksdomain
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --fullhtml=TRUE --minrel=1  # raw network only (omit flag for base 4)
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --link-profile=all  # keep every link kind
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1 --resolve-twins=TRUE  # re-attach links stored on URL twins
```

#### Link profiles (`--link-profile`)

Every link carries a **structural kind** telling where it sits in the source
page: `body` (the main text flow), `nav` (menus, headers, footers), `toc`
(tables of contents and anchor grids), `reco` (recommendation blocks), `ref`
(reference blocks). The kind is decided by deterministic **structural** rules
only — DOM position, sectioning ancestors, anchor density, prose share — never
by the words on the page, so they transfer to any language.

| profile | kinds exported |
|---|---|
| `citation` (default) | `body`, `ref` |
| `citation+reco` | `body`, `ref`, `reco` |
| `all` | every kind |

Reference blocks are **kept** by default: they are citations, and excluding
them costs far more in lost citations than it gains in noise removed.

Two things never change with the profile: rows with no kind (written before
migration 014) are always treated as `body`, and the **whole-page network**
(`*pageslinksfullhtml.csv`) is **never filtered** — it is the comparator you
use to judge the body network, so filtering it would remove the measurement.

Override the profiles in `settings.py` via `link_profiles`. The kinds are `body`,
`nav`, `toc`, `reco` and `ref`; an export that filters its links refuses a profile
that names another one.

#### Twin re-attachment (`--resolve-twins`)

The crawl attaches a link to a page record by **exact** normalized URL, and the
normalizer keeps the trailing slash by default (`trailing_slash = "preserve"`).
A body link written `https://site.org/page/` while the corpus page is
`https://site.org/page` is therefore stored towards a second record, a URL
**twin** that is never crawled (relevance NULL). The closed network of the
export drops that edge, while the raw-HTML pass of `--fullhtml`, which resolves
hrefs through a tolerant 3-key matching (normalized URL; lowercased URL without
trailing slash; host without `www` plus path), finds the same link and files
it as raw-only (`weightbody = 0`, `citation = 1`).

`--resolve-twins=TRUE` (`nodelinkcsv` only) applies that same matching to the
body links, on the same perimeter:

- every `ExpressionLink` row whose source qualifies by `--minrel` but whose
  target does not is re-attached to the corpus page its URL names (trailing
  slash, `www`, `http`/`https` or path-case variant);
- a target the matching cannot place (no match, or a key shared by two corpus
  pages) stays out; a resolution onto the source itself is dropped as a
  self-loop;
- when a direct edge and one or more twins land on the same (source, target),
  **one** edge survives: best kind first (`body` > `ref` > `reco` > `toc` >
  `nav`), the direct row before a twin on a tie; the surviving row supplies
  `context` and `dom`;
- `--link-profile` filters the **surviving** kind in `*_pageslinks.csv` and
  `*_domainlinks.csv`; `*_pageslinksfullhtml.csv` is still never filtered;
- node files are unchanged: the perimeter of the closed network is the same.

The option reads the database and never writes to it. Without it (default
`FALSE`), the output is the historical one, byte for byte. The export prints
the number of re-attached edges. On a land exported with `--fullhtml`, a
residual `weightbody = 0` edge with `citation = 1` is the signature of an
unresolved twin; with the option there should be none.

```bash
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1 --resolve-twins=TRUE
uv run python mywi.py land export --name="AsthmaResearch" --type=nodelinkcsv --minrel=1 --fullhtml=TRUE --resolve-twins=TRUE
```

```bash
uv run python mywi.py land export --name="AsthmaResearch" --type=nodesjson --minrel=1  # domain force-graph JSON
uv run python mywi.py land export --name="AsthmaResearch" --type=pagesjson --minrel=1  # page force-graph JSON
uv run python mywi.py land export --name="AsthmaArchive"  --type=htmldump --minrel=1
```

---

### 2. Export Tag Data

Export tag-based data for a land.

```bash
uv run python mywi.py tag export --name="MyResearchTopic" --type=EXPORT_TYPE [--minrel=MINIMUM_RELEVANCE]
```

| Option   | Type   | Required | Default | Description                                                                 |
|----------|--------|----------|---------|-----------------------------------------------------------------------------|
| --name   | str    | Yes      |         | Name of the land whose tags to export                                       |
| --type   | str    | Yes      |         | Export type (see below)                                                     |
| --minrel | int    | No       | 1       | Minimum relevance of the page that carries a tagged excerpt                 |

**EXPORT_TYPE values:**
- `matrix`: Tag co-occurrence matrix
- `content`: Content associated with tags

`--minrel` is an integer, `1` by default. An excerpt is exported when the
page that carries it has a relevance at or above the threshold; an excerpt
on a page below it, or on a page without relevance, is left out, and
counted; so is an excerpt whose tag has lost its parent tag, which has no
path to be written under. The command prints the line of `land export`,
`Successfully exported <n> records to <path>`, where `n` counts the rows of
the file (one per page for `matrix`, one per excerpt for `content`), then
the excerpts of the land that the threshold kept and left out:
`Tagged content: <k> exported, <l> left out by --minrel=<m>`. Without a row
to write, it prints `No records to export, check tagging state or lower
minimum relevance threshold` and the same `Tagged content` line, and exits
`1`; the file holds its header alone. `--minrel=0` takes in the pages of
relevance 0, not the pages without relevance.

`--type=citations` writes one row per excerpt with its source: `citation_id,
tag_id, tag, tag_path, content, expression_id, title, url, domain_id,
domain_name, published_at, relevance, from_char, to_char, anchor, coded_at,
coded_by`. An absent value is empty, a zero is `0`. With `--path=FILE`, the
numbers of the file, one per line, take the place of the threshold: these
excerpts and no other, with an empty `tag_path` when the tag has lost its
root, and the `Selection: <n> asked, <k> exported, <m> not in the land` line
instead of `Tagged content`.

**Examples:**
```bash
uv run python mywi.py tag export --name="AsthmaResearch" --type=matrix
uv run python mywi.py tag export --name="AsthmaResearch" --type=content --minrel=1
```

---

## Update Domains from Heuristic Settings

Re-group each expression's domain using the unified **platform heuristics
table** (`mwi/platform_heuristics.py`, 144 **host** entries — publishers
excluded; `{host: {"url", "html"}}`;
override via `settings.platform_heuristics`). It supersedes the flat
`settings.heuristics` dict. **Only listed platforms are ever re-grouped**; every
other host keeps its bare netloc.

```bash
# URL rules over listed platforms (safe — never a global re-baseline)
uv run python mywi.py heuristic update --land=LAND

# Preview without writing
uv run python mywi.py heuristic update --land=LAND --dry-run

# Resolve listed platforms from the page HTML (per-platform declarative signal)
uv run python mywi.py heuristic update --land=LAND --html

# Non-fullhtml land: fetch missing HTML on the fly (--limit is required)
uv run python mywi.py heuristic update --land=LAND --html --fetch-missing --limit=500
```

Options:

- `--land=LAND` — restrict to one land. `--limit=N` — cap expressions processed
  (or fetches with `--fetch-missing`). `--dry-run` — preview, write nothing.
- `--html` — resolve a listed platform's editorial entity from the page HTML via
  its declarative signal (`ldjson_author` / `canonical` / `og_url` /
  `rel_author` / `ldjson_publisher`), instead of the URL.
- `--fetch-missing` — with `--html`, fetch HTML on the fly for listed-host pages
  with no stored HTML. **Requires an explicit `--limit`**; the HTML is used, not
  persisted. A platform that declares an `oembed` endpoint (YouTube) is not
  read in its pages: its oEmbed answer names the channel (`author_url`), and
  the run prints how many were read, refused (429), without author or in
  error. `--limit` bounds the oEmbed requests and the page fetches each.

No database migration is required.

### Full-corpus reconstruction (recovery / rebaseline)

`heuristic update` only touches listed platforms. To recompute **every**
expression's domain from its URL (e.g. to clean section-path garbage left by an
older heuristic state), use the standalone reconstruction tool — dry-run by
default, `--apply` to write, chunked and URL-only (no network):

```bash
uv run python scripts/reconstruct_domains.py --name=LAND --db=data/mwi_x.db
uv run python scripts/reconstruct_domains.py --name=LAND --db=data/mwi_x.db --apply
```

## Land Consolidation Pipeline

The `land consolidate` pipeline is designed to re-compute and repair the internal structure of a land after the database has been modified by third-party applications (such as MyWebClient) or external scripts.

**Purpose:**  
- Recalculates the relevance score for each crawled page (expressions with a non-null `fetched_at`).
- Re-extracts and rebuilds all outgoing links (ExpressionLink) for these pages.
- **Reconciles** media (Media) by URL rather than rebuilding them: a media still referenced by the page keeps its row — same `id`, same measurements (dimensions, EXIF, hashes, dominant colours) — one that disappeared from the content is removed, and a new one is added. Before 2026-09 every consolidation wiped and recreated these rows, so the twelve enrichment columns went back to NULL and the `id` changed, which silently broke external joins on `mediacsv.id` (mwiR). If your measurements were lost that way, `land medianalyse` (or `land reanalyze`) recomputes them.
- Adds any missing documents referenced by links.
- Rebuilds the link graph, replacing any outdated or inconsistent data.
- **Respects stored LLM verdicts**: after the lexical recompute, any expression with `validllm='non'` keeps `relevance=0` — consolidation never resurrects a page the LLM previously rejected (`validllm='oui'` or NULL applies the lexical score as before). Without `--llm=true`, the verdict is read again when the page is written: a verdict stored by another process during the run (a `land llm validate`, say) is the one that decides the score. The language gate of the crawl holds too: a page whose detected language is outside the land's languages keeps `relevance=0`, and `--llm=true` does not send it to the LLM.

**When to use:**  
- After importing or modifying data in the database with external tools (e.g., MyWebClient).
- To restore consistency if links or media are out of sync with the actual page content.

**Command:**
```bash
uv run python mywi.py land consolidate --name=LAND_NAME [--limit=LIMIT] [--depth=NbDEEP] [--minrel=MIN_RELEVANCE] [--llm=true|false] [--issuecrawl]
```
- `--name` (required): Name of the land to consolidate.
- `--limit` (optional): Maximum number of pages to process.
- `--depth` (optional): Only process pages at the specified crawl depth.
- `--minrel` (optional): Only process pages with relevance ≥ this value.
- `--ids` (optional): Only process these pages, 1 to 500 numbers separated
  by commas (duplicates dropped), under the same rules, with the same
  treatment and the same summary. The command is refused before any write
  when the list is empty or longer than 500, when a number is not a page of
  the land, and with `--minrel`, which would filter on a relevance that may
  be stale. Use it to recompute the pages whose relevance a correction made
  stale (`expressiontext.relevance_stale = 1`): their flag goes back to 0.
- `--llm` (optional, default `false`): When `true`, re-run the OpenRouter relevance gate per expression (same idiom as `land readable --llm=true`), refresh `validllm`/`validmodel`, then apply the verdict gate above. If OpenRouter is not configured, the flag is ignored with a warning and consolidation proceeds without the LLM (still respecting stored verdicts). Use `--limit`/`--depth`/`--minrel` to bound LLM calls.
- `--issuecrawl` (optional): With `--llm=true`, `TRUE` (or bare) forces the gate into controversy-analysis mode for this run, `FALSE` into the standard prompt (both override the `openrouter_issue_mode` setting default).

**Example:**
```bash
uv run python mywi.py land consolidate --name="AsthmaResearch" --depth=0

# Re-validate with the LLM gate while consolidating
uv run python mywi.py land consolidate --name="AsthmaResearch" --llm=true --limit=200

# Same, in controversy-analysis mode
uv run python mywi.py land consolidate --name="AsthmaResearch" --llm=true --issuecrawl

# Recompute three pages only (their relevance, links and media)
uv run python mywi.py land consolidate --name="AsthmaResearch" --ids=12,40,41
```

Consolidation never writes the text of a page (`readable`), its title, its
description nor its dates.

**Notes:**
- Only pages that have already been crawled (`fetched_at` is set) are affected.
- **All-or-nothing per page.** Each expression is fully prepared first (relevance, link extraction, optional LLM gate) and only then rewritten inside a single short transaction. If anything fails mid-way — a locked database, a disk hiccup, a Ctrl-C — that page keeps its previous links, media and metadata instead of being left stripped. Consolidation is also exhaustive in one pass now, including with `--minrel` (it used to skip roughly a quarter of the pages it filtered on).
- Consolidation does **not** call the LLM by default; it only respects already-stored verdicts unless `--llm=true` is passed.
- For each page, the number of extracted links and media is displayed.
- This pipeline is especially useful after bulk imports, migrations, or when using third-party clients that may not maintain all MyWI invariants.

---

## URL Normalization Pipeline

Every URL ingested by MWI (seeds, SerpAPI results, links extracted at crawl
time, links from Mercury Parser) goes through `mwi.url_normalizer.normalize_url`
**before** being inserted into the database. This guarantees a single
canonical form per logical page and prevents duplicate Expressions caused by
URL variants (Wayback snapshots, tracker parameters, anchors, host case).

**Configuration** — see `settings.url_normalization` (and `settings-example.py`).
Conservative defaults: `unwrap_archive`, `lowercase_host`, `strip_trackers`,
`normalize_query_order` are ON; `force_https`, `strip_www`,
`strip_mobile_subdomain` are OFF (require explicit opt-in via env vars
`MWI_URL_FORCE_HTTPS=true`, `MWI_URL_STRIP_WWW=true`,
`MWI_URL_STRIP_MOBILE=true`).

**Provenance** — when normalization changes the URL, the original form is
preserved in `Expression.original_url` (NULL otherwise). Allows retroactive
auditing without re-crawling.

**Retroactive normalization** — Lands created before this pipeline can be
brought up to date with:

```bash
# Always backup first!
# WAL-safe backup. A plain `cp data/mwi.db` is NOT enough: the database
# runs in WAL mode, so committed transactions live in data/mwi.db-wal
# until a checkpoint — copying the main file alone can lose them.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"

# Preview (no DB writes)
uv run python mywi.py land normalize --name=LAND_NAME --dry-run --verbose

# Apply that very plan: the dry run ends with its fingerprint
uv run python mywi.py land normalize --name=LAND_NAME --expect=FINGERPRINT

# Apply + clear http_status so renamed URLs get re-crawled next time
# (dry run and real run take the same --reset-status and the same --limit)
uv run python mywi.py land normalize --name=LAND_NAME --reset-status --expect=FINGERPRINT

# Export the old_id -> new_id mapping (also produced in --dry-run)
uv run python mywi.py land normalize --name=LAND_NAME --dry-run --mapping-out=plan.csv
```

`--mapping-out`, `--report` and `--manifest` write a new file: a file already
there is refused before any work, whatever it holds.

**A real run is reviewed.** A merge deletes a page and cannot be undone. The
dry run ends with `[dry-run] --expect=<fingerprint> binds the run to this
plan`. The fingerprint covers each rename, each merge, and how many media,
paragraphs, embeddings, similarities, tagged snippets and links each deleted
page has. Without `--expect`, the command asks on a terminal, after the counts,
what is deleted included; any answer other than `Y` changes nothing.

A run reviewed either way is **one write transaction**. The plan is made again
under the lock: if it is another one by then, the run writes nothing, prints
`Refused: the plan is not the one expected` and exits `1`. Interrupted (Ctrl-C,
a full disk), it leaves the land as it was; a Ctrl-C during the final save comes
too late, the run is saved and the file of `--mapping-out` is there. No other
program can write to the database meanwhile, about four seconds for a thousand
changes and six minutes for a hundred thousand; `--limit` cuts a large land into
shorter runs.

`--force` skips the question; each change is then a transaction of its own, and
an interruption keeps those already made. A program that gives neither, with no
terminal, is refused with exit `1`: `Refused: the plan was not reviewed, give
the --expect of its dry run, or --force`.

**What `land normalize` does** — Expressions are planned by canonical-URL
group (every variant converging on the same target belongs to one group):

- If the canonical form is **not** present on any row: the **richest
  variant is promoted** (html > readable > relevance > fetched_at >
  smallest id) — UPDATE in place, fill `original_url` — and the other
  variants of the group are merged into it. This handles http/https, www
  and trailing-slash variants when the corresponding rules are newly
  enabled (a reviewed run never leaves two rows sharing the same URL).
- If the canonical form **is** already an Expression: every variant is
  merged into it — remap every `ExpressionLink` (incoming and outgoing) to
  the canonical, drop self-loops and pre-existing duplicates, **backfill
  the canonical's empty content fields** (`html`, `readable`, `title`,
  metadata, LLM verdict as a `(validllm, validmodel)` pair; `depth` takes
  the minimum; `relevance` is left untouched — run `land consolidate`
  afterwards to recompute it) from the duplicate without ever overwriting
  a non-empty field, then DELETE the redundant Expression (CASCADE removes
  its Media and Paragraph).
- **A protected duplicate is not merged.** A duplicate is protected when
  it carries tagged snippets, was corrected, is marked to review or is
  assigned (since migration 018; before it, tagged snippets only). Tagged
  snippets (`TaggedContent`) are manual annotations: nothing can recompute
  them, and their offsets point into the duplicate's own readable text.
  Such a duplicate keeps its URL, its links and its snippets, and is left
  out of the `--mapping-out` file. The report counts it on the line
  `Merges skipped (annotated duplicate): N`, in `--dry-run` as in a real
  run, and `--verbose` names each kept row (`KEEP <url>`). The land keeps
  that page twice and each later run counts it again; no option forces the
  merge. Such a duplicate leaves the plan before `--limit` applies: the
  scan line counts the merges that can run and, apart, the annotated
  duplicates kept, and the limit is spent on the former only. The snippets
  are counted again when each merge starts: a duplicate that another
  process annotated since the scan is kept too.
- **What the cascade destroys, and what brings it back.** `Media` comes back
  with `land consolidate` (and `land medianalyse` for the measurements);
  `Paragraph` / embeddings / similarities come back with `embedding generate`
  then `embedding similarity`. (Until 2026-09 this page claimed that
  consolidation also rebuilt Paragraph and TaggedContent; it never touched
  either.)
- **An address of the trash is taken by no page.** A rename towards an
  address removed from the land or excluded from it (`land remove`,
  `land purge`) is refused, and so is a promotion with the merges of its
  group into the winner; the page keeps its URL. The report adds
  `[normalize] <n> rename(s) refused (address in the trash)`, in
  `--dry-run` as in a real run, and `--verbose` names each one
  (`REFUSE <url>`). The trash is read again when each rename runs. Its
  addresses are compared in their normalized form: the trash keeps the raw
  address of the page removed.
- **The mapping holds what was done.** A reviewed run writes it beside the
  file named (`map.partial.csv` for `map.csv`) and gives it its name once
  everything is saved: a run refused, or interrupted before that, leaves no
  `map.csv`. A `.partial` file is what a killed run left; the next run stops
  rather than write over it. Its first row tells whether that run was saved.
  `old_id` and `new_id` differ: it was if the land has no page `old_id` any more.
  They are the same: it was if that page has the address `canonical_url`. Saved,
  give the file its name; not saved, delete it. With `--force`, each row is
  written and flushed once its rename or merge succeeded: a run stopped by an
  error or a signal keeps the rows of the merges it made. An operation that
  failed or was refused (a duplicate protected since the scan, an address of
  the trash) is not in it, nor a merge into a winner whose promotion failed
  (skipped: that page keeps its variant address). In `--dry-run` the file
  describes the plan.
- Wayback-of-Wayback chains are resolved transitively in one pass.
- The report counts `renamed`, `promoted`, `merged`, `collision groups`
  and `backfilled` fields. In `--dry-run`, the five `Cascade-deleted`
  lines count what the merges would delete, and one line counts the links of
  the merged pages. Link remapping and backfill are not simulated: one line
  says so in place of the four link counts.

**Deduplication runbook** (variant duplicates: http/https, www, trailing
slash) — to collapse an existing corpus polluted by URL-variant rows:

```bash
# 1. Backup (checkpoint the WAL first)
sqlite3 data/mwi.db "PRAGMA wal_checkpoint(TRUNCATE);"
# WAL-safe backup. A plain `cp data/mwi.db` is NOT enough: the database
# runs in WAL mode, so committed transactions live in data/mwi.db-wal
# until a checkpoint — copying the main file alone can lose them.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"

# 2. Enable the strict rules (also harden them in settings.py so future
#    crawls keep using them — otherwise variants reappear)
export MWI_URL_FORCE_HTTPS=true
export MWI_URL_STRIP_WWW=true
# and edit settings.py: "trailing_slash": "strip"  (no env override)

# 3. Audit, then apply (all or nothing, re-runnable, converges)
uv run python mywi.py land normalize --name=LAND_NAME --dry-run --verbose
uv run python mywi.py land normalize --name=LAND_NAME --expect=FINGERPRINT

# 4. Verify: a second dry-run reports 0 changes, and
#    SELECT url, COUNT(*) FROM expression WHERE land_id=? GROUP BY url
#    HAVING COUNT(*)>1;  returns no row

# 5. Recompute relevance and rebuild links/media from the merged readables
uv run python mywi.py land consolidate --name=LAND_NAME
```

Legacy exact duplicates (several rows already sharing the same canonical
URL) are also collapsed: the richest row survives, its siblings are merged
into it. Known limits: `https://site.com` and `https://site.com/` converge only
under the `strip` policy (the default `preserve` keeps them as two nodes);
`--limit` caps collision groups, and a group is never split (re-runs converge). On very large databases
prefer running on a local copy (SQLite I/O on cloud-synced drives is
slow), then move the file back.

**Archive.org circuit breaker** — when archive.org is unreachable (a frequent
occurrence since 2024), the readable pipeline's Wayback fallback opens a
process-wide breaker after 5 consecutive failures and skips the fallback for
5 minutes. Saves up to ~10s per expression during outages.

**Working on databases other than `data/mwi.db`** — every CLI command
accepts a global `--db PATH` flag that overrides the SQLite file location.
Useful for parallel projects, backups, or files received from collaborators
that aren't named `mwi.db`:

```bash
uv run python mywi.py land normalize --name=foo --db /path/to/projectA.db --dry-run
uv run python mywi.py db migrate --db ./backups/melenchon_v2.db
uv run python mywi.py land export --name=bar --db /tmp/incoming.db --type=pagecsv
```

A file that holds the tables of another program (accounts of a web interface,
for instance) is refused by every command, `db setup` included, and left as it
was: `--db: not a MyWebIntelligence database: <path>`, exit `1`. A database is
recognised by the columns of its `land` table or by its migration history, not
by the names of its tables; the tables you added to it do not matter.

Alternative without code change: `MYWI_DATA_DIR=/some/dir uv run python mywi.py …`
(the file must then be named `mwi.db` inside that directory, and `settings.py`
must read the variable, as the template and the files written by the
installers do).

---

## Testing

MyWI ships with a JOSS-grade test suite. Run `make test`: its last line gives the
current figures. Expect **2 skips** — the two live-network tests (curl_cffi,
Playwright), skipped by design — and a few **deselected** tests: those that need an
API key (`make test-apis`) or a live SearXNG instance (`make test-integration`).
Coverage was ~87% when last measured on 10 June 2026.

### Quick start

```bash
# Install test dependencies (uv installs the dev group — pytest, pytest-asyncio,
# aioresponses, pytest-cov — automatically). pip fallback: pip install -r requirements.txt
uv sync

# Basic tests, no API keys, no network (about a minute). Make targets call `uv run` internally.
make test

# Same, with coverage report (open htmlcov/index.html)
make test-cov
```

### Test structure

The suite is flat and numbered, `tests/test_NN_*.py`, one file per behaviour area.
`make list-tests` prints every test; the per-file counts move too often to be
worth copying here.

| Files | Area |
|-------|------|
| `test_01` – `test_08` | Core: installation and migrations, land management, crawl and extraction, exports, media analysis, embeddings, end-to-end workflows, raw HTML storage (`--fullhtml`) |
| `test_09` | URL normalization |
| `test_10` – `test_14` | Fetch cascade (aiohttp → curl_cffi → Playwright → archive.org), `fetch_method`, `--retry-status`, shared browser pool |
| `test_16` | SerpAPI router (`land urlist`) |
| `test_17` – `test_25` | Multi-API search router: models, the five providers, router, controller, integration |
| `test_26` | Multilingual lands |
| `test_27` | CLI fixes (confirmations, `--http=ERR`, truncation, dry-run) |
| `test_28` – `test_31` | Link context, raw-HTML link network, markdown link parser, link consolidation |
| `test_32` | LLM verdicts honoured by `consolidate`, controversy mode |
| `test_33` | Domain heuristics |
| `test_34` – `test_38` | Body links: offline benchmark, extraction, `kind` classification, `--link-profile` export, normalize pipeline |
| `test_39` – `test_50` | Robustness and reproducibility: Mercury subprocess, perceptual hash, keyset pagination, atomic consolidate, dry-run guards, readable batching, exit codes, paragraph occurrences, CI workflow, async LLM gate, export determinism, README links |
| `test_51` | SQLite planner statistics and pragmas |
| `test_52` | Four-judge LLM coding of links |
| `test_53` | Twin re-attachment at export (`--resolve-twins`) |
| `test_55` | One version: declarations, `--version`, dated changelog, citation metadata |
| `test_56` | Write lock: declared busy timeout, lock errors counted apart |
| `test_57` | Schema level: declared table names, migrations 001, 013 and 017, history written by `db setup`, level check before a command, cascade guard |
| `test_58` | Scoped saves: a command writes the columns it changes, an edit made meanwhile by another connection survives |
| `test_59` | Output contract: progress markers, export count and result lines that MyWebAPI reads, summary lines |
| `test_60` | Packaging, without Docker: the build context, the image and the files that build or start it |
| `test_61` | Maintenance scripts: what `prune_malformed_links.py` deletes and from which file, the backup of `sqlite_recover.sh`, the arguments of `crawl_robuste.sh` |
| `test_62` | Schema 018: a base migrated from 017 and a new one agree, replay and resume, full text and revision triggers, cascades, writers without foreign keys, exclusion of removed addresses, backup copy |
| `test_63` | Protected pages: one predicate, kept by the crawl, `land readable`, `land normalize`, `land delete --maxrel` and `--prune-orphans`; relevance marked fresh |
| `test_64` | `db reindex`: an index out of step or absent is rebuilt with its triggers, replay without effect, a failed check exits `0` |
| `test_65` | Trash: removal all or nothing on the preview fingerprint, restoration with renumbering and waiting links, expiry, refusals that keep the archive, purge and exclusion |
| `test_66` | `settings show`: one JSON line, a key set in the environment never printed, booleans and numbers as strings, an address without its credentials, a missing attribute listed absent, the environment read first where the engine reads it first, no level check and no database opened |
| `test_67` | Feeding a land: `split_arg` drops blank pieces, `land addterm` without a term recomputes nothing, `land addurl` lines and counts for created, present and refused URLs, a URL with a comma kept whole by `--path`, `land_relevance` by pages of ids through a commit of another connection |
| `test_68` | Search provenance: providers asked for, launch time, one provenance row per stored result of `search run` and none for a refused one, its query id and refused lines; one query per `land urlist` whatever its windows, with its period, usage, ranks and provenance, not completed when a window is abandoned or the command interrupted, an URL known under its normalized form skipped; no term added by either route |
| `test_69` | Crawl of one search query: the options and their refusals, the closure of its results over the stored links (chain, cycle, shortest path, other land, shared page), the counter-proof (the crawl of one query never reads a page of another alone), a page already fetched tied without a new fetch, one run to the depth aimed at, a page read at the last level relinked from its text by a deeper crawl, its links kept when read again there, the lines printed, `--limit`, `crawl_depth` and `crawled_at` (interruption, UTC), the corpus crawl that extends a crawled query; a page protected during its fetch keeps its links and media, a page marked before its first fetch is fetched; links to removed addresses counted |
| `test_70` | Text treatments: `land consolidate --ids` (exact selection, refusals, relevance and its stale flag), `--merge` closed, extraction failures counted (an error answer of Mercury included), a page marked before any text extracted and a protected page with a text never rewritten under the three strategies, the mapping of `land normalize` written after the operation, renames towards the trash refused, the Wayback lookup off with `crawl_fallback_archive_org`, texts and excerpt positions kept through the three verbs |
| `test_88` | PostgreSQL adapter: values, errors, locks, SQL translation, corpus creation, full text; nothing without `MWI_TEST_PG_DSN` |
| `test_89` | `db copy` between the engines: round trip of every table, rejected values written down, nothing left by a copy that fails, same exports, progress to the last row |
| `test_90` | Four commands at once in one PostgreSQL corpus: domains and words created once, collection of four lands together |
| `test_91` | Vectors: the comparison by blocks gives the pairs and scores of the one by one; on PostgreSQL the derived table follows, is made again, and is done without when pgvector is missing |
| `test_92` | PostgreSQL: the phrases of long pages give the pages of SQLite; a corpus made before receives them by `db migrate`, no page read again |
| `test_77` | `settings check`: each provider as a double on the loopback address, one request per check, refusals, limits, silence, closed port and unreadable answers named, no key printed, no database opened, nobody asked by `settings show` and `search check` |

Older smoke tests (`test_cli.py`, `test_core.py`, etc.) live in `tests/legacy/` and are kept for reference; `make test` runs them too.

### All Make targets

| Command | Purpose |
|---------|---------|
| `make test` (alias `make test-basic`) | Default suite without API keys |
| `make test-postgresql` | Default suite on PostgreSQL: `MWI_TEST_PG_DSN` names a server the tests may write on |
| `make test-quick` | Run only `test_01_installation.py` (smoke) |
| `make test-all` | Run *every* test, including those needing API keys |
| `make test-cov` / `make test-cov-open` | Coverage report (open in browser) |
| `make test-apis` | Tests gated by `MWI_SERPAPI_API_KEY`, `MWI_SEORANK_API_KEY`, `MWI_OPENROUTER_API_KEY` |
| `make test-integration` | Slow end-to-end tests (network) |
| `make lint` / `make lint-all` / `make typecheck` | flake8 bug class / full flake8 / mypy — all three block CI |
| `make audit` | Compare the lock with the published security advisories (network) |
| `make image` / `make image-check` | Build the container image, then check it (uid, content of `/app`, settings, CLI, SQLite, Mercury); both need Docker |
| `make test-01` … `make test-05` | Single file shortcuts |
| `make check` | `test-quick` + `test-cov` (recommended for CI) |
| `make joss-test` | Replays the JOSS evaluation flow |
| `make list-tests` / `make list-markers` | Discovery helpers |
| `make clean` | Remove `.pytest_cache`, `htmlcov`, `__pycache__` |

### API tests

Tests that hit external APIs are automatically skipped when keys are absent:

```bash
export MWI_SERPAPI_API_KEY="your_key"
export MWI_SEORANK_API_KEY="your_key"
export MWI_OPENROUTER_API_KEY="your_key"
make test-apis
```

### Further reading

**`--db PATH`** rebinds the SQLite file and **nothing else**: the file must already exist, and exports plus `lands/<id>/` still go to `settings.data_location`. Pointing `--db` at another project's database therefore writes that project's exports into the *current* data directory.

For pytest marker definitions, see `pytest.ini`. For CI configuration, see `.github/workflows/ci.yml`; `.github/workflows/security.yml` runs `make audit` and builds the image every week and when the lock or the `Dockerfile` changes, without holding back a merge.

CI blocks on three checks: `make lint` (the flake8 bug class: syntax errors,
undefined names, impossible comparisons), `make lint-all` (full flake8) and
`make typecheck` (mypy). All three are at zero, so a single message fails the
build. CI runs flake8 under Python 3.12, which also inspects f-string fields: a
local 3.11 environment can report fewer messages. To reproduce the CI verdict:
`uv run --locked --python 3.12 flake8 mwi/ --count` (this rebuilds `.venv`
under Python 3.12).

# Embeddings & Pseudolinks (User Guide)

## Purpose
- Build paragraph‑level vectors (embeddings) from pages, then link similar paragraphs across pages (“pseudolinks”).
- Optionally classify each pair with an NLI model (entailment/neutral/contradiction).
- Export paragraph links, plus aggregated links at page and domain levels.

Typical flow
1) Crawl + extract readable text
2) Generate embeddings (paragraph vectors)
3) Compute similarities (cosine or ANN+NLI)
4) Export as CSV (paragraph/page/domain)

## Prerequisites & Install
- Database initialized and pages have readable text.
- Install dependencies (uv — recommended):
  ```bash
  uv sync                # base
  uv sync --extra ml     # + NLI + FAISS acceleration
  ```
- pip fallback (without uv):
  ```bash
  python3 -m venv .venv && source .venv/bin/activate
  python -m pip install -U pip
  python -m pip install -r requirements.txt          # base
  python -m pip install -r requirements-ml.txt       # + NLI + FAISS acceleration
  ```
- Quick environment check:
  ```bash
  uv run python mywi.py embedding check
  ```


## Models
- Multilingual (recommended):
  - MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7
- Lightweight fallback (English):
  - typeform/distilbert-base-uncased-mnli
- Set in `settings.py:nli_model_name` (both examples are documented there).
- These two are loaded at a fixed commit of their Hugging Face repository. For another model, name its commit in
  `settings.py:nli_model_revisions`; without one, its latest state is loaded and the command says so.

## Settings (Key Reference)
- Embeddings (bi‑encoder):
  - `embed_provider`: 'fake' | 'http' | 'openai' | 'mistral' | 'gemini' | 'huggingface' | 'ollama'
  - `embed_model_name`, `embed_batch_size`, `embed_timeout`, `embed_min_paragraph_chars`, `embed_max_paragraph_chars`
  - `embed_similarity_method`: 'cosine' | 'cosine_lsh'
  - `embed_similarity_threshold` (for cosine‑based methods)
- ANN recall and NLI:
  - `similarity_backend`: 'faiss' | 'bruteforce'
  - `similarity_top_k`: neighbors per paragraph for ANN recall
  - `nli_model_name`, `nli_fallback_model_name`, `nli_model_revisions`
  - `nli_backend_preference`: 'auto' | 'transformers' | 'crossencoder' | 'fallback'
  - `nli_batch_size`, `nli_max_tokens`
  - `nli_torch_num_threads`: Torch threads (also set `OMP_NUM_THREADS` at runtime)
  - `nli_progress_every_pairs`, `nli_show_throughput`
- CPU env vars (export in your shell):
  - `OMP_NUM_THREADS=N` (FAISS/Torch/NumPy OpenMP threads)
  - Optional: `MKL_NUM_THREADS=N`, `OPENBLAS_NUM_THREADS=N`, `TOKENIZERS_PARALLELISM=false`

## Commands & Parameters
- Generate embeddings:
  ```bash
  uv run python mywi.py embedding generate --name=LAND [--limit N] [--maxtexts N]
  ```
  `--limit` bounds the pages split into paragraphs, not the cost: every paragraph of
  the land without a vector is then sent. `--maxtexts N` is the budget: at most N
  distinct texts are sent to the provider, the others wait for the next run.
- Compute similarities (pick one; a run replaces every pair of the land for its method):
  - Cosine (exact):
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine \
      --threshold=0.85 [--minrel R]
    ```
  - Cosine LSH (approximate):
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine_lsh \
      --lshbits=20 --topk=15 --threshold=0.85 [--minrel R] [--maxpairs M]
    ```
  - ANN + NLI:
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=nli \
      --backend=faiss|bruteforce --topk=10 [--minrel R] [--maxpairs M]
    ```
- Export CSVs:
  - Paragraph pairs:
    ```bash
    uv run python mywi.py land export --name=LAND --type=pseudolinks
    ```
  - Page‑level aggregation:
    ```bash
    uv run python mywi.py land export --name=LAND --type=pseudolinkspage
    ```
  - Domain‑level aggregation:
    ```bash
    uv run python mywi.py land export --name=LAND --type=pseudolinksdomain
    ```
- Utilities:
  - Check env: `uv run python mywi.py embedding check`
  - Reset embeddings for a land: `uv run python mywi.py embedding reset --name=LAND` (asks for `Y` confirmation; `--force` skips it)

## Troubleshooting & Caution
- “no NLI model” → the method `nli` stores nothing without a model, and keeps the former relations; install ML extras or switch to the safe EN model. Relations that are all `score=0`, `score_raw=0.5` come from an earlier version, which stored every pair as neutral in that case: compute them again.
- “vectors of several models” → the embedding model changed between two `embedding generate`: run `embedding reset`, then `embedding generate`.
- “a vector of the answer …” → the answer of the provider cannot be kept, and is refused whole: a boolean or another value that is no number, a number outside what PostgreSQL stores (32 bits), more than 16,000 numbers, or another length than the latest vector kept for this model. In the last case, if the model really changed under the same name, run `embedding reset` on each land that holds its former vectors, then `embedding generate`.
- “no vector received, N passage(s) without one” → passages wait and the provider gave none: exit code `1`. Check the provider and the model, then run `embedding generate` again.
- “N vector(s) unreadable / empty or of zeros / of another length than L, left out” → `embedding similarity` compares the others; `embedding reset`, then `embedding generate`, asks for them again.
- “No `score_raw` column” → run `uv run python mywi.py db migrate` once.
- macOS segfaults (OpenMP/Torch): pip‑only venv; try `OMP_NUM_THREADS=1`, then raise; optional `KMP_DUPLICATE_LIB_OK=TRUE`.
- Slow scoring: lower `nli_batch_size`, raise threads moderately, filter with `--minrel`, cap with `--maxpairs`.
- Too many pairs: raise `threshold`, increase `lshbits`, lower `topk`, or use `--minrel`.
- “database is locked” → another process is writing to the same SQLite file. A write waits up to 5 seconds for it (`busy_timeout`, set in `mwi/model.py`), then fails. `land crawl`, `land readable`, `land consolidate` and `land normalize` carry on with the rest of the land, print `Lock errors (database is locked): N` after their summary and exit with code `1`. As long as the other writer holds the lock, each write of the command waits the full delay and the command goes on: a command that ends on lock errors lasts longer as the land grows. The statistics refresh that closes every command does not wait for the lock: it prints `PRAGMA optimize skipped (database is locked)` at once, and the next command refreshes them. Wait for the other writer to finish, then run the command again. One case is not repaired by running `land crawl` again: when the lock was met while the media rows of a page were written, that page is counted as processed, not as an error; it keeps its readable text, its relevance and its links, misses those media rows, and the next `land crawl` skips it as already fetched. `land consolidate --name=LAND` writes back the media rows that the readable text references. A page that an earlier version stored without its text in that case is still skipped: `land crawl --name=LAND --http=200` gives it its text back, at a cost: it fetches again every page of the land stored with status 200 and replaces their readable text, except on protected pages (coded, corrected, to review or assigned), which it skips since migration 018. Back up the database first.

## Best Practices — Performance

Quick guidelines for speed vs. quality:

- Small/medium size (≤ ~50k paragraphs)
  - Simple and fast method: `cosine` with `--threshold=0.85` and `--minrel=1`.
  - Example:
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine \
      --threshold=0.85 --minrel=1
    ```

- Large size (≥ ~100k paragraphs)
  - Prefer `cosine_lsh` (approx) and bound the fan-out and output:
    - `--lshbits=18–22` (20 default)
    - `--topk=10–20`
    - `--threshold=0.85–0.90`
    - `--minrel=1–2`
    - `--maxpairs` to cap the total number of pairs (e.g., 5–10M)
  - Example:
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=cosine_lsh \
      --lshbits=20 --topk=15 --threshold=0.88 --minrel=1 --maxpairs=8000000
    ```

- NLI (ANN + Cross‑Encoder)
  - Use FAISS for recall if available: `--backend=faiss`.
  - Start small: `--topk=6–10`, `--minrel=1–2`, `--maxpairs=20k–200k`.
  - Choose the model:
    - Smoke test/quick CPU: DistilBERT MNLI (EN) → `typeform/distilbert-base-uncased-mnli`.
    - Multilingual quality: DeBERTa XNLI → `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` (requires `sentencepiece`).
  - Tune:
    - `nli_batch_size=32–96` depending on RAM.
    - `nli_max_tokens=384–512` if you want to truncate a bit more for speed.
  - Example:
    ```bash
    uv run python mywi.py embedding similarity --name=LAND --method=nli \
      --backend=faiss --topk=8 --minrel=2 --maxpairs=20000
    ```

- CPU & threads (in your venv)
  - Set threads: `export OMP_NUM_THREADS=N` (FAISS/Torch/NumPy),
    and `settings.py:nli_torch_num_threads = N` (Torch intra‑op).
  - Rule of thumb: N = (available cores − 1) to keep system headroom.
  - Keep `TOKENIZERS_PARALLELISM=false` to avoid unnecessary overhead.

- Throughput & logs
  - Track progress every `nli_progress_every_pairs` pairs, with throughput (pairs/s) and ETA.
  - If throughput is low, lower `nli_max_tokens` or `nli_batch_size`, and/or raise `--minrel`.

## Model Choice and Fallbacks

- Default NLI model can be multilingual (DeBERTa‑based) and may require `sentencepiece`.
- Safe alternative (English): `typeform/distilbert-base-uncased-mnli`.
- Configure in `settings.py:nli_model_name`.
- If no model can be loaded, the command exits with `1` and stores no relation.

## Progress & Logs

- Recall logs every few hundred paragraphs (candidate pairs count).
- NLI scoring logs progress every `settings.nli_progress_every_pairs` pairs with throughput and ETA.
- Final summary prints total pairs, elapsed time, and pairs/s.

## Similarity Methods

Pick a method with `--method` when running `embedding similarity`:

- `cosine`: exact pairwise cosine (O(n²)) on embeddings.
  - Compared by blocks of vectors: 20,000 paragraphs of 1,536 dimensions take about half a minute, four times more for twice as many. Uses `--threshold` and optional `--minrel`.
  - Does not use FAISS.
- `cosine_lsh`: approximate, LSH hyperplane bucketing + local brute-force.
  - Scales well without external libs. Uses `--lshbits`, `--topk`, `--threshold`, `--minrel`, `--maxpairs`.
  - Does not use FAISS.
- `nli` (aliases: `ann+nli`, `semantic`): two-step ANN + Cross‑Encoder NLI.
  - Step 1 (Recall): ANN top‑k per paragraph using FAISS if available, otherwise brute‑force.
  - Step 2 (Precision): Cross‑Encoder NLI returns RelationScore ∈ {-1, 0, 1} and ConfidenceScore.
  - Uses `--backend`, `--topk`, `--minrel`, `--maxpairs`. See below for FAISS.

## ANN Backend Selection (FAISS)

- Install FAISS (optional): `uv sync --extra ml` (pip fallback: `python -m pip install -r requirements-ml.txt`).
- CLI override: `--backend=faiss` to force FAISS recall for `--method=nli`.
- Settings default: `similarity_backend = 'faiss'` to prefer FAISS when no `--backend` is specified.
- Fallback: if FAISS is not installed or import fails, recall uses `bruteforce` automatically.
- Verify: `uv run python mywi.py embedding check` prints `FAISS: available` when detected.

## Scalable Similarity (Large Lands)

For large collections (hundreds of thousands to millions of paragraphs), prefer the LSH-based method and constrain search/output:

```bash
# LSH buckets + per-paragraph top-k + hard cap of total pairs
uv run python mywi.py embedding similarity \
  --name=MyResearchTopic \
  --method=cosine_lsh \
  --threshold=0.85 \
  --lshbits=20 \
  --topk=15 \
  --minrel=1 \
  --maxpairs=5000000
```

- `--method=cosine_lsh`: Approximate search using random hyperplanes; reduces candidate pairs drastically.
- `--lshbits`: Number of hyperplanes/bits (higher → finer buckets, e.g., 18–22).
- `--topk`: Keep only the top-K neighbors per paragraph (limits per-source fanout).
- `--threshold`: Cosine threshold; raising it reduces pair count.
- `--minrel`: Filter paragraphs by expression relevance (skip low-value content).
- `--maxpairs`: Hard cap on pairs written to DB. The best pairs are kept (identical paragraphs, then the highest scores for `cosine_lsh`, the closest pairs for `nli`), held in memory until the end of the run.

Tuning suggestions:
- Start with `--lshbits=20`, `--topk=10–20`, `--threshold=0.85`, `--minrel=1`.
- If too many pairs, increase `lshbits`, raise `threshold`, or lower `topk`.

## NLI Relations (ANN + Cross‑Encoder)

Classify logical relations between paragraphs (entailment/paraphrase = 1, neutral = 0, contradiction = -1) using a two‑step pipeline: ANN recall then Cross‑Encoder NLI.

Prerequisites (optional, installed only if you need NLI or faster ANN):
```bash
uv sync --extra ml   # Cross-Encoder NLI (sentence-transformers, transformers) + FAISS for faster ANN recall
# pip fallback: python -m pip install -r requirements-ml.txt
```

Command example:
```bash
# --backend: bruteforce, or faiss if installed · --topk: candidates per paragraph from ANN
# --minrel: optional relevance filter · --maxpairs: optional safety cap
uv run python mywi.py embedding similarity --name=MyResearchTopic --method=nli --backend=bruteforce --topk=50 --minrel=1 --maxpairs=2000000
```

Settings touch-points:
- `nli_model_name` (default: MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7)
- `nli_batch_size` (default: 64)
- `similarity_backend` ('bruteforce' | 'faiss')
- `similarity_top_k` (default: 50)

Quick recipes:
- Exact cosine (small set):
  ```bash
  uv run python mywi.py embedding similarity --name=MyResearchTopic --method=cosine --threshold=0.85 --minrel=1
  ```
- Approx cosine (large set, no deps):
  ```bash
  uv run python mywi.py embedding similarity --name=MyResearchTopic --method=cosine_lsh --lshbits=20 --topk=15 --threshold=0.85 --minrel=1 --maxpairs=5000000
  ```
- ANN + NLI with FAISS:
  ```bash
  uv sync --extra ml
  uv run python mywi.py embedding similarity --name=MyResearchTopic --method=nli --backend=faiss --topk=50 --minrel=1 --maxpairs=2000000
  ```

CSV export (pseudolinks):
- `uv run python mywi.py land export --name=MyResearchTopic --type=pseudolinks`
- Columns: `Source_ParagraphID, Target_ParagraphID, RelationScore, ConfidenceScore, Source_Text, Target_Text, Source_ExpressionID, Target_ExpressionID`

Quick environment check:
```bash
uv run python mywi.py embedding check
```

Shows provider config, optional libs (faiss/sentence-transformers/transformers), and DB tables availability.

# Troubleshooting & repairing

## Keep the database schema current

When pulling a newer version of MyWI, bring your existing database to the schema level of the code.

```bash
uv run python mywi.py db migrate
```

This command is idempotent: it applies the migrations that the history of `data/mwi.db` (or of the location specified via `MYWI_DATA_DIR`) does not record yet, then adds a few columns if they are still missing. Run it after every upgrade or before sharing a database. `db setup` records every migration as applied, so a database it has just created has nothing to migrate. When a tool that opens the file without foreign keys (mwiR, the sqlite3 shell) deleted pages or lands, the rows of migration 018 that pointed at them remain: `db migrate` counts them in a warning, `[migrate] Warning: rows of migration 018 point at a deleted page, land or query (...)`, and still succeeds.

Every other command checks that level before it opens the database (`db setup`, `db migrate`, `search check`, `settings show` and `settings check` excepted). On a database that is behind, it prints one line and exits `1` without running:

```text
[schema] /path/to/mwi.db is behind this code: 3 migration(s) pending, first 015_paragraph_occurrences. Back up the file, then run "db migrate" on it.
```

A file with no `land` table (an empty file, a database that `db setup` never built) is told to run `db setup` instead. A refused command leaves the file as it was: it is not created, a rollback-journal database is not switched to WAL, and no `-wal` or `-shm` file appears next to a WAL database that was closed cleanly. A file that SQLite cannot read is refused the same way, on the line `[schema] <path>: cannot read the schema level (<error>)`. A rollback-journal database left with its `-journal` file by an interrupted transaction is refused on a line that says so: back up both files, then open the database once with the `sqlite3` shell, which rolls the transaction back. Without `migrations/migrate.py`, every command subject to the check prints `[schema] Error: unable to locate migration manager module` and exits `1`. There is no override: to read a database you keep at an older level, use the revision that produced it. A database migrated by a newer revision prints a warning and runs.

For safety, back up the file before migrating:

```bash
# WAL-safe backup. A plain `cp data/mwi.db` is NOT enough: the database
# runs in WAL mode, so committed transactions live in data/mwi.db-wal
# until a checkpoint — copying the main file alone can lose them.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"
```

## Repair archive.org domain attributions

Older crawls sometimes attached `archive.org` (or `web.archive.org`) as the `domain` of an `Expression` even when the actual content came from another host (the Wayback Machine fallback). Run the maintenance command below to re-attribute those expressions to the correct domain by re-parsing the archived URL:

```bash
# Preview only — list affected expressions, write nothing
uv run python mywi.py db fix_archive_domains --dry-run

# Apply the re-attribution
uv run python mywi.py db fix_archive_domains
```

The command is non-destructive — it only updates the `expression.domain` foreign key and creates the missing `Domain` rows. Use `--dry-run` first to inspect what would change (nothing is written, and no `Domain` row is created). Run it after a `db migrate` if you suspect that archive.org is over-represented in your domain stats.

## Rebuild the full text index

The full text index of the pages (`expression_fts`, migration 018) follows `expression` through its triggers. A copy that lost it, or a writer that went round the triggers, leaves it absent or out of step: MyWebAPI then answers its searches with 503 `search_unavailable`. Rebuild it:

```bash
uv run python mywi.py db reindex
```

The verb recreates the table and its triggers when they are missing, rebuilds the index from title, standfirst and text of every page, checks it against the pages and prints their count; it exits `0` when the check fails. Replaying it changes nothing. It reads every page: about a minute for 100 000 pages, as for the migration. On PostgreSQL it also makes the table of the vectors again (see *PostgreSQL corpora*).

## Remove, restore and purge pages

Migration 018 gives every land a trash. A removal archives the pages with what depends on them, then deletes them; their address cannot come back by a crawl, a search, an import or a link, nor can a variant of it that `url_normalization` brings to the same form. Preview first (MyWebAPI does it with `POST /lands/{name}/remove/preview`), then remove on the fingerprint of the preview:

```bash
uv run python mywi.py land remove --name MyLand --ids 3,8 --expect 0123456789abcdef
uv run python mywi.py land restore --name MyLand --ids 7
uv run python mywi.py land purge --name MyLand
uv run python mywi.py land remove --name MyLand --path pages.txt --expect 58707 --maxrel 0
uv run python mywi.py land purge --name MyLand --all --expect 58707 --vacuum
```

A removal is all or nothing; it is refused when a page changed since the preview, or when the base lacks the cascades of migration 018. A restoration takes trash entries one by one and gives back excerpts, paragraphs, media, state, provenance and links; an entry is refused, its archive kept, after the retention (`trash_retention_days`, 30 days), when its address is back (since the removal, under the form `url_normalization` gives it, included), or when a tag of its excerpts is gone or renamed. `land purge` empties the expired archives (with `--ids`, the named ones now); the address stays excluded.

For a long list, `--path` names a file of page numbers, one per line, and `--expect` says how many it holds. The removal then goes by short transactions, so that a correction or a tag written meanwhile does not wait more than a few seconds. Pages coded, corrected, to review or assigned when their turn comes are spared, and with `--maxrel` those whose relevance went above it since. Stopping it keeps what was done; run it again for the rest.

`land purge --all` empties the whole trash of the land, expired or not; `--expect` gives the number of archives. With `--vacuum` the file is then compacted: nothing can be written to the base meanwhile, and it takes twice the size of the remaining data in free space, checked before anything is purged.

## Measure, then repair, the domains of a land

A page gets its domain from its address. On some platforms the address does not name the account; the stored HTML sometimes does. Measure what it would add before running `heuristic update --html`:

```bash
uv run python mywi.py land resolution --name MyLand --limit 5000 --report resolution.csv
```

Nothing is written to the database. Each platform of the heuristics table that hosts a page of the land has its line: pages, with and without HTML, read, named by their HTML, and changed by it. The rate over the pages read says how often the HTML helps; the rate over all the pages says how much the land would change. `--limit` bounds the pages whose HTML is read. The last line, `Report: {...}`, is the same report as JSON.

Recompute the domains of one land from its addresses, once the heuristics table changed. Back up the database first:

```bash
uv run python mywi.py land redomain --name MyLand --dry-run TRUE --report plan.csv
uv run python mywi.py land redomain --name MyLand --expect 0123456789abcdef
```

The dry run writes nothing and prints the fingerprint of its plan. The second command applies that plan or nothing. A domain read in the stored HTML is kept, and so is the domain of an address without host; the report counts both, and the pages that would lose the name of their account. If the run is cut, give the same command again: what the journal says done is not done twice. Former domains left without a page stay in the `domain` table.

## Follow shortened addresses

A link through a shortener (t.co, bit.ly, youtu.be...) gives a page of the shortener. The crawl follows such an address before it reads the page: the page takes the address it leads to, or is merged into the page of the land already there. For the pages stored before, back up the database first:

```bash
uv run python mywi.py land unshorten --name MyLand --dry-run TRUE
uv run python mywi.py land unshorten --name MyLand --report unshorten.csv
```

The dry run counts the shortened pages by shortener, and the pages whose text is the notice X shows to a client without JavaScript; it asks nothing of the network. The real run asks each shortener where it leads, renames or merges each page in its own transaction, and takes the notice of X away from the pages that hold it; a page coded, corrected, to review or assigned is left as it is. A page already read is read again at its new address by the next crawl. Merges are not reversible. `--limit` bounds the pages followed; `--report` writes one row per shortened page with its decision.

## Clear malformed addresses

A link badly cut in a page leaves an address such as `https://a.org/x)(b`. List them, then send to the trash those that nothing holds:

```bash
uv run python mywi.py land malformed --name MyLand --dry-run TRUE --report malformed.csv
uv run python mywi.py land malformed --name MyLand --expect 0123456789abcdef
```

An address is kept when its page was read, coded, corrected or assigned, when it was given at depth 0, or when a page cites it; the report gives the reason. No link is deleted: run `land consolidate` on the citing pages to rebuild theirs, after which an address left uncited can go. The second command is refused when a reason changed since the dry run. `land restore` brings the pages back.

### Study how the links are coded

| Command | Description |
|---------|-------------|
| `uv run python mywi.py land linkdraw --name LAND --limit N --sheet PATH [--manifest PATH] [--seed N] [--minrel N]` | Freeze a stratified sample: up to `N` links (1 to 1000) among those of the text, as many among those found in the page only |
| `uv run python mywi.py land linkcode --name LAND --sheet PATH --expect SHA256 [--method rules\|llm] [--max-calls N] [--dry-run TRUE] [--report PATH]` | Code that sample by the rules (default, no network) or by the model of the settings |

The unit is an ordered pair of pages of the land. The sheet holds the evidence of each link (anchor, paragraph, place in the page), the order to read them in, the links to read twice (a fifth of each stratum) and the half kept for the decision; it never holds a prediction. A link without evidence is left out, counted with its reason, and replaced by the next one of the draw. The same base and the same `--seed` (default 42) give the same file, and a larger `--limit` holds the smaller sample. Both verbs only read the base and end with a `Report: {...}` line.

`linkcode` refuses a sheet whose fingerprint is not `--expect`. With `--method=llm`, `--dry-run TRUE` counts the calls (two per link) and estimates the tokens of the prompts, without any call. A real run requires `--max-calls`, which covers the retries: a link without a readable answer is tried three times at most, then reported `not_coded`.

### Measure an extraction on the links that were coded

| Command | Description |
|---------|-------------|
| `uv run python mywi.py land linkreference --name LAND --sheet PATH --expect SHA256 --codes JSON --reference PATH [--manifest PATH]` | Freeze the settled codes of a study as a reference set, in a file of its own |
| `uv run python mywi.py land linkbench --name LAND --reference PATH --expect SHA256 --partition tuning\|decision [--variant current\|md\|html\|md+html\|raw] [--profile citation\|citation+reco\|all] [--report PATH] [--manifest PATH]` | Replay one extraction on one half of that set, offline |

`--codes` is a JSON object: `sheet_sha256`, `minrel` (that of the draw), `strata` (the population of each) and `codes`, one `{"place": ..., "cites": ...}` per item of the sheet. A link is expected in the network when it was read `EDITORIAL` and `yes`. The file holds the HTML of the pages and the addresses of the land: two runs on it see the same material, whatever happened to the base since. A published file is never replaced, and `linkbench` refuses one whose fingerprint is not `--expect`.

Rates are given per stratum first, then weighted by what each stratum stands for. An undefined rate is `null`, never zero: nothing kept, nothing expected, or a stratum without a link in that half. Each half is weighted by its own size, so the links left out are assumed to be like the others. Tune on `tuning`; keep `decision` for the last measure.

## Show the effective settings

| Command | Description |
|---------|-------------|
| `uv run python mywi.py settings show` | One JSON line, `{"values": {...}, "secrets": {...}, "absent": [...]}`, for a fixed list of settings named by their environment variable: the value read by `settings.py` for a non-secret (`true`/`false`, a number as text, an address without its `user:password@` nor the value of its sensitive parameters), only `true`/`false` for an API key, and the names whose attribute `settings.py` does not define; the names the engine reads in the environment first (`SEARXNG_BASE_URL` and the search provider keys) are read there first here too; `crawl_fallback_archive_org`, which no environment variable sets, is listed under the name of its attribute |

MyWebAPI runs it with the environment a job would receive, to tell whether a setting reaches the engine. The verb prints no key, nor any part of one; it opens no database, makes no network call and, like `search check`, skips the schema level check.

## Ask one provider whether it answers

| Command | Description |
|---------|-------------|
| `uv run python mywi.py settings check --providers NAME` | One real request to one provider, through the address, key and model of the treatments: `openrouter`, `seorank`, `searxng`, `brave`, `serper`, `serpapi` or `tavily`. The request may be billed: at most 16 tokens of answer, one page, or one search |

The last line is `Report: {"provider", "status", "http_status", "seconds", "tokens"}`:

| `status` | What came of it |
|----------|-----------------|
| `ok` | The provider answered as the treatments expect |
| `not_configured` | No key, no model, or OpenRouter off: nothing was asked |
| `key_refused` | HTTP 401 or 403 |
| `limit_reached` | HTTP 402 or 429, or the limit SerpAPI names in its answer |
| `timeout` | No answer within 10 seconds, for the connection or for a read |
| `unreachable` | No connection |
| `unexpected_answer` | Another HTTP status, an answer that cannot be read, or a search without any page |

The command asks once and never retries, opens no database, and prints neither the key, nor the address, nor the body of the answer. It exits `0` once the report is printed, whatever it says, and `1` without any request when `--providers` does not name exactly one of them. The check of SEO Rank is loose: any JSON object without an `error` key counts as an answer, as in `land seorank`.

## PostgreSQL corpora

A corpus lives in a SQLite file, which needs nothing else, or in a PostgreSQL
server, which lets several people write at the same time and takes corpora of
millions of pages. Every command does the same work on both and gives the same
result; the choice is made corpus by corpus.

A PostgreSQL corpus is one schema of a database. A small file stands for it,
under the extension `.mwipg`, and `--db` takes it like a SQLite file:

```json
{"format": 1, "engine": "postgresql", "server": "lab", "schema": "yellow_vests"}
```

The address and the password of the server are never in it. They are in a file
of your own, readable by you alone (`chmod 600`), that `MWI_PG_SERVERS_FILE`
names:

```json
{"format": 1, "servers": {"lab": {"host": "db.example.org", "port": 5432, "dbname": "mwi", "user": "mwi", "password": "..."}}}
```

The keys of a server are `host`, `port`, `dbname`, `user`, `password`,
`sslmode` and `sslrootcert`; any other one is refused.

```bash
export MWI_PG_SERVERS_FILE=/path/to/postgres_servers.json
uv run python mywi.py db setup --db data/yellow_vests.mwipg     # creates the schema
uv run python mywi.py land list --db data/yellow_vests.mwipg
```

- **Server**: PostgreSQL 17 or later, encoding UTF8. The account must be allowed
  to create a schema in the database. The image tested is
  `pgvector/pgvector:0.8.7-pg18-trixie`.
- **Writing at the same time**: a command that reads, decides and writes takes a
  lock on its corpus, as on SQLite; a write waits up to 5 seconds, then prints
  the same `database is locked`. Reading never waits. Two corpora of a server do
  not wait for each other. Several commands may treat different lands of one
  corpus together: between two writes, none waits for the others.
- **Text**: PostgreSQL holds valid UTF-8 without the NUL character. A page that
  carries one is stored with `U+FFFD` in its place, and a line says so.
- **Search**: words in the Latin alphabet are cut and folded as in SQLite; Greek
  and Cyrillic lose more accents here, so a search finds a little more. A phrase
  is found wherever it stands: where the index cannot tell, in a long page, its
  text is read, which takes longer. A word of more than 2,047 bytes is not
  indexed: the words on each side of it may pass for a phrase. A page of more
  than a million bytes of distinct words is findable by its start only, and a
  line says how much.
- **Vectors**: `embedding generate` keeps each vector as text on both engines. On a
  server that has [pgvector](https://github.com/pgvector/pgvector), a second table,
  `paragraph_vector`, follows them for the search of near passages, with an index
  from 10,000 vectors of one dimension on (4,000 dimensions at most). It is made by
  `embedding generate`, `db copy` and `db reindex`; `db copy` never reads it.
  Without pgvector a line says so, and nothing else changes. If the server loses
  pgvector afterwards, `db reindex` removes that table, which would refuse new vectors.
- **Moving a corpus**: `db copy` makes a new corpus on the other engine, in either
  direction, and leaves the first one as it is:

  ```bash
  uv run python mywi.py db copy --db data/yellow_vests.db --to data/yellow_vests.mwipg
  uv run python mywi.py db copy --db data/yellow_vests.mwipg --to data/yellow_vests_2.db
  ```

  The target must not exist yet (a schema: hold no table). It is read back and
  compared with the source, value by value, before it is kept. A copy that is
  interrupted leaves nothing, but for a process killed outright (`kill -9`, power
  cut): it may leave a hidden `.partial` file and a `<target>.rejects.csv`, to
  delete before the next try. If the server goes silent at the very last step, the
  copy says that nobody can tell whether it is there: look at the target before
  you try again. What the target does not give back as it was goes, with its
  original value, to `<target>.rejects.csv` (`--report` names another file): a text
  with a NUL character or invalid UTF-8, a number column that holds words, a date
  column where SQLite reads a number (`2020.10`), a row whose page is gone. A table
  or a column that is not of this program is named there with its number of rows;
  its values stay in the source. Views, indexes and triggers you added are not
  copied. Two gigabytes took four minutes one way and
  two the other on a laptop.
- **Backup**: `pg_dump --schema=yellow_vests` on the server, or `db copy` to a file,
  which also takes a corpus that waits for `db migrate`. The copy of the
  `.mwipg` file alone saves nothing. A `pg_dump` of one schema carries the table of the
  vectors but not pgvector: before restoring it into another database, run
  `CREATE EXTENSION vector SCHEMA public` there, or psql refuses that table. On a server
  without pgvector, restore from a `db copy` instead. `scripts/sqlite_recover.sh` and the
  `sqlite3` commands of this page are for SQLite files.

## SQLite Recovery

If your SQLite database becomes corrupted (e.g., "database disk image is malformed"), you can attempt a non-destructive recovery with the included helper script. It backs up the original DB, tries `sqlite3 .recover` (then `.dump` as a fallback), rebuilds a new DB, and verifies integrity.

Prerequisites:
- `sqlite3` available in your shell.

Steps:
```bash
chmod +x scripts/sqlite_recover.sh
# Usage: scripts/sqlite_recover.sh [INPUT_DB] [OUTPUT_DB]
scripts/sqlite_recover.sh data/mwi.db data/mwi_repaired.db
```

What it does:
- Backs up `data/mwi.db` through SQLite (`.backup`: one consistent file, WAL included) to `data/sqlite_repair_<timestamp>/backup/`; when SQLite cannot read it, copies the file and its `-wal` / `-shm` as they are, and says so
- Forces a WAL checkpoint on `data/mwi.db` itself: run it with no other writer on the database
- Attempts `.recover` first, falls back to `.dump` into `data/sqlite_repair_<timestamp>/dump/`
- Rebuilds `data/mwi_repaired.db`, runs `PRAGMA integrity_check;` and lists tables under `data/sqlite_repair_<timestamp>/logs/`

Validate the repaired DB with MyWI without replacing the original:
```bash
mkdir -p data/test-repaired
cp data/mwi_repaired.db data/test-repaired/mwi.db
MYWI_DATA_DIR="$PWD/data/test-repaired" uv run python mywi.py land list
```

If everything looks good, adopt the repaired DB (after a manual backup):
```bash
# WAL-safe backup. A plain `cp data/mwi.db` is NOT enough: the database
# runs in WAL mode, so committed transactions live in data/mwi.db-wal
# until a checkpoint — copying the main file alone can lose them.
sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"
mv data/mwi_repaired.db data/mwi.db
```

Note: You can temporarily point the app to a different data directory using the `MYWI_DATA_DIR` environment variable; it overrides `settings.py:data_location` for that session when `settings.py` reads it, as the template and any file written by the installers do. A `settings.py` that sets `data_location` to a plain path ignores the variable.

# For Developers

## Architecture & Internals

### File Structure & Flow

```
mywi.py  →  mwi/cli.py  →  mwi/controller.py  →  mwi/core.py & mwi/export.py
                                     ↘︎ mwi/model.py (Peewee ORM)
                                     ↘︎ mwi/embedding_pipeline.py (paragraph embeddings)
```

- **mywi.py**: Console entry-point, runs CLI.
- **mwi/cli.py**: Parses CLI args, dispatches commands to controllers.
- **mwi/controller.py**: Maps verbs to business logic in core/export/model.
- **mwi/core.py**: Main algorithms (crawling, parsing, pipelines, scoring, etc.).
- **mwi/export.py**: Exporters (CSV, GEXF, corpus).
- **mwi/model.py**: Database schema (Peewee ORM).

### Database Schema (via Peewee)

- **Land**: Research project/topic. Notable column: `fullhtml` (INTEGER, default `0`) — when set to `1` (via `land create --fullhtml=TRUE`), this Land's crawls store the raw HTML of each page in `Expression.html` by default.
- **Word**: Normalized vocabulary.
- **LandDictionary**: Many-to-many Land/Word.
- **Domain**: Unique website/domain.
- **Expression**: Individual URL/page. Extra columns added by recent migrations:
  - `html` (TEXT, nullable) — raw HTML preserved when `--fullhtml=TRUE` is in effect (migration `007`).
  - `seorank` (TEXT, nullable) — raw SEO Rank API JSON payload (migration `006`).
  - `validllm` (`oui`/`non`/null) and `validmodel` (OpenRouter model slug) — bulk LLM verdict (migration `005`).
- **ExpressionLink**: Directed link between Expressions.
- **Media**: Images, videos, audio in Expressions.
- **Paragraph / ParagraphEmbedding / ParagraphSimilarity**: Paragraph store, embeddings, and semantic links (pseudolinks).
- **Tag**: Hierarchical tags.
- **TaggedContent**: Snippets tagged in Expressions.

### Main Workflows

- **Project Bootstrap**: `uv run python mywi.py db setup`
- **Media Analysis**: `uv run python mywi.py land medianalyse --name=LAND_NAME [--depth=DEPTH] [--minrel=MIN_RELEVANCE] [--missing] [--limit=N] [--path=NUMBERS_FILE]`
- **Land Life-Cycle**: Create, add terms, add URLs, crawl, extract readable, export, clean/delete.
- **SEO Rank Enrichment**: `uv run python mywi.py land seorank --name=LAND [--limit N] [--depth D] [--force]`
- **Domain Processing**: `uv run python mywi.py domain crawl`
- **Tag Export**: `uv run python mywi.py tag export`
- **Heuristics Update**: `uv run python mywi.py heuristic update [--land=X] [--html] [--fetch-missing --limit=N]`
- **Embeddings & Similarity**:
  - Generate: `uv run python mywi.py embedding generate --name=LAND [--limit N] [--maxtexts N]`
  - Similarity: `uv run python mywi.py embedding similarity --name=LAND [--threshold 0.85] [--method cosine]`

### Implementation Notes

- **Relevance Score**: Weighted sum of lemma hits in title/content; each distinct lemma counts once, however many languages or cases of a term share it.
- **Async Batching**: Polite concurrency for crawling.
- **Media Extraction**: images (`.jpg`, `.jpeg`, `.png`, `.gif`, `.webp`, `.bmp`, `.svg`, any case), video and audio URLs are recorded in `Media`; measuring them (dimensions, EXIF, hashes, colors) is a separate step, `land medianalyse`.
- **Export**: Multiple formats, dynamic SQL, GEXF with attributes.
- **Printed addresses** (`mwi/redaction.py`): the lines and the errors printed show `***` for the credentials of an address, the value of its sensitive parameters (`token`, `key`, `password`, `signature`, etc.) and the keys and tokens of `settings.py` and of the environment. The other parameters (`utm_source`, `fbclid`, etc.) stay visible. The base, the exports and the files of `--report` keep every address whole.

### Settings

Key variables in `settings.py`:
- `data_location`, `user_agent`, `parallel_connections`, `default_timeout`, `archive`, `heuristics`.

#### Embeddings configuration
- `embed_provider`: 'fake' (local deterministic) or 'http'
- Providers supported: `fake`, `http`, `openai`, `mistral`, `gemini`, `huggingface`, `ollama`
- `embed_api_url`: URL for generic HTTP provider (POST {"model": name, "input": [texts...]})
- `embed_model_name`: model label stored alongside vectors
- `embed_batch_size`: batch size when calling the provider
- `embed_timeout`: seconds the provider has to answer one request (default 120), the loading of a local model included
- `embed_min_paragraph_chars` / `embed_max_paragraph_chars`: paragraph length bounds
- `embed_similarity_threshold` / `embed_similarity_method`: similarity gate and method
  
Provider-specific keys:
- OpenAI: `embed_openai_base_url` (default `https://api.openai.com/v1`), `embed_openai_api_key`
- Mistral: `embed_mistral_base_url` (default `https://api.mistral.ai/v1`), `embed_mistral_api_key`
- Gemini: `embed_gemini_base_url` (default `https://generativelanguage.googleapis.com/v1beta`), `embed_gemini_api_key` (sent in the `x-goog-api-key` header)
- Hugging Face: `embed_hf_base_url` (default `https://api-inference.huggingface.co/models`), `embed_hf_api_key`
- Ollama: `embed_ollama_base_url` (default `http://localhost:11434`)
  
Notes:
- OpenAI/Mistral expect payload `{ "model": name, "input": [texts...] }` and return `{ "data": [{"embedding": [...]}, ...] }`.
- Gemini uses `:batchEmbedContents` and returns `{ "embeddings": [{"values": [...]}, ...] }`.
- Hugging Face accepts `{ "inputs": [texts...] }` and typically returns a list of vectors.
- Ollama (local) does not batch: sequential calls to `/api/embeddings` with `{ "model": name, "prompt": text }`.

#### Optional: OpenRouter Relevance Gate (AI yes/no filter)

If enabled, pages are first judged by an LLM (via OpenRouter) as relevant (yes) or not (no). A "no" sets `relevance=0` and skips further processing; otherwise, the classic weighted relevance is computed. `land crawl`, `land readable --llm=true`, `land consolidate --llm=true` and `land llm validate` store the answer in `validllm` (`oui` or `non`) and the model in `validmodel`; an unreadable answer, or a gate that did not run, leaves the stored verdict as it is. A stored `validllm='non'` keeps the page at `relevance=0` through every later recalculation, the gate on or off, until a later run of the gate answers `oui`: `land crawl`, `land readable`, `land consolidate`, `land addterm` and `land relemm`. The language gate holds the same way: a page whose detected language is outside the land's languages scores `0` in each of them, and `land crawl`, `land readable --llm=true`, `land consolidate --llm=true` and `land llm validate` do not send it to the LLM. A page without a detected language is not rejected.

A gate error falls back on the weighted relevance. An error of the weighted
relevance itself (the tokenizer or the stemmer raising) is not a relevance of
`0`: `land crawl` and `land readable` count the page as an error and do not
save it, so the next run tries it again; `land consolidate` counts it as an
error and leaves the expression as it was; `land addterm` and `land relemm`
keep its stored score and close on
`Relevance: <n> expressions updated, <e> kept on a scoring error`.

The prompts are **English everywhere** and explicitly state the project's working
language (e.g. *"The project's working language is French (fr)"*), instructing the
model to reason within the project's cultural and linguistic context. The yes/no
parser accepts both `oui`/`non` and `yes`/`no`.

**Controversy-analysis mode (issue mode)** — when on, the gate keeps only
editorial / position-taking pages that engage the project's issue (a stance,
argument, opinion, analysis, or substantive information) and rejects
index/summary/navigation pages and generic company-presentation pages that do
not debate the issue (controversy-mapping tradition, Venturini/Latour). Same
yes/no verdict semantics; a `non` still forces `relevance=0`. Enable it globally
via the `openrouter_issue_mode` setting (env `MWI_OPENROUTER_ISSUE_MODE`), or
per-run with the `--issuecrawl` flag on `land crawl`, `land readable`,
`land consolidate --llm=true`, and `land llm validate` (the flag overrides the
setting default for that run: `TRUE` or bare for issue mode, `FALSE` for the
standard prompt).

Environment-configurable variables:
- `MWI_OPENROUTER_ENABLED` (default `false`)
- `MWI_OPENROUTER_API_KEY`
- `MWI_OPENROUTER_MODEL` (e.g. `openai/gpt-4o-mini`, `deepseek/deepseek-v4-flash`)
- `MWI_OPENROUTER_TIMEOUT` (default `15` seconds)
- `MWI_OPENROUTER_MAX_WORDS` (default `1000`) — first words of a page sent to the model; `0`: no limit of words
- `MWI_OPENROUTER_MAX_CHARS` (default `12000`) — second bound on the same text, in characters
- `MWI_OPENROUTER_MAX_CALLS` (default `500`) — cap on the calls of one run; `0`: no limit, which one line says before the first call
- `MWI_OPENROUTER_BASE_URL` (default `https://openrouter.ai/api/v1`) — address of the API, read by every gate call; change it only for a compatible service or a local test double
- `MWI_OPENROUTER_ISSUE_MODE` (default `false`) — global controversy-analysis mode for every gate call (`openrouter_issue_mode` in `settings.py`)

Note: When disabled or not configured, the system behaves exactly as before.

#### Bulk LLM Validation (yes/no)
Validate relevance in bulk via OpenRouter and record the verdict in DB (`expression.validllm`, `expression.validmodel`).

Command:
```bash
uv run python mywi.py land llm validate --name=LAND [--limit N] [--force] [--issuecrawl[=TRUE|FALSE]]
```

Requirements:
- In `settings.py`: set `openrouter_enabled=True`, and provide `openrouter_api_key` and `openrouter_model`.
- If your DB is old: `uv run python mywi.py db migrate` (applies the pending migrations).

`--issuecrawl` option:
- `TRUE` (or bare) forces the gate into controversy-analysis mode for this run, `FALSE` into the standard prompt (both override the `openrouter_issue_mode` setting default). See [OpenRouter Relevance Gate](#optional-openrouter-relevance-gate-ai-yesno-filter).

Behavior:
- For each expression without a verdict, call the LLM to answer yes/no.
- Saves `validllm` = `"oui"|"non"` (French) and `validmodel` = model slug.
  - Filtering: only processes expressions with no "oui/non" verdict where `readable` is NOT NULL and has length ≥ `openrouter_readable_min_chars`.
  - A page whose detected language is outside the land's languages is not sent and does not count against `--limit`; the summary line counts it apart (`hors langue`).
  - Respects `openrouter_readable_min_chars`, `openrouter_readable_max_words` and `openrouter_readable_max_chars`.
  - `--limit` is the budget of the run: the number of pages sent, one call each, without retry (absent or `0`: no limit). The run cap `openrouter_max_calls_per_run` bounds it too: at the first page the cap refuses, the run stops with one line, `OpenRouter budget reached for this run (openrouter_max_calls_per_run=N): K page(s) left without a call` (`K` counts the pages left within `--limit`, the language gate not applied to them).
  - If the verdict is `"non"`, the expression's `relevance` is set to `0`.
  - After the summary line, a line splits the pages sent and the tokens the service reported:
    ```
    [llm validate] calls=40 yes=31 no=7 unreadable=1 errors=1 budget_skipped=0 prompt_tokens=96112 completion_tokens=40
    ```
    `unreadable`: an answer neither yes nor no; `errors`: a failed call (timeout, `429`, `5xx`), nothing written, the page comes back at the next run.
  - Exit code `1` when every page sent got no verdict (nothing to validate is a success). `--dry-run` is refused before any call, whatever its value but `FALSE` (exit code `1`).

`--force` option:
- Also includes expressions with an existing `"non"` verdict in the selection (does not include `"oui"`).

#### SEO Rank enrichment

The `land seorank` command enriches each expression with the raw SEO Rank API payload. Configure these keys in `settings.py` (or via environment variables):

- `seorank_api_base_url`: Base endpoint (`MWI_SEORANK_API_BASE_URL`; `settings-example.py` ships `https://seo-rank.my-addr.com/api2/sr+fb`; absent or empty, `https://seo-rank.my-addr.com/api2/moz+sr+fb`).
- `seorank_api_key`: Required API key (`MWI_SEORANK_API_KEY` overrides the default).
- `seorank_timeout`: Request timeout in seconds (15 in the example; 30 when absent).
- `seorank_request_delay`: Pause between calls to stay polite with the provider.
- `seorank_max_retries` (3) and `seorank_retry_backoff` (2.0): tries per page and the backoff multiplier of the wait after a timeout or a network error; a `401`, `402` or `403` is never retried, and a run stops after 5 pages in a row without data.

By default the command only targets expressions with `http_status = 200` and `relevance ≥ 1`; pass `--http=all` or `--minrel=0` to broaden the selection.

Without a valid API key the command exits early. Use `--force` to refresh entries that already contain data in `expression.seorank`.

The service takes the key in the path of the address it is asked (`BASE/KEY/URL`), and offers no other way. The engine masks it in every line and every error it prints; a proxy that logs addresses would still record it.

#### SerpAPI bootstrap (`land urlist`)

The `land urlist` command queries a SerpAPI search engine (Google by default;
override with `--engine=bing|duckduckgo`) and pushes new URLs to a land.
Configure the following values in `settings.py` or via environment
variables:

- `serpapi_api_key`: Required API key (`MWI_SERPAPI_API_KEY` overrides the default).
- `serpapi_base_url`: Base endpoint (defaults to `https://serpapi.com/search`).
- `serpapi_timeout`: HTTP timeout in seconds.

Date filters (`--datestart`, `--dateend`, `--timestep`) are optional but must be
provided as valid `YYYY-MM-DD` strings when used, and they require
`--engine=google` or `--engine=duckduckgo`. The command sleeps between
pages (`--sleep`) to avoid rate limits; set it to `0` for tests/mocks only.
When a date range is provided (or when you add `--progress`), the CLI prints one
line per window indicating the covered dates and how many URLs SerpAPI returned.

### Testing (developer view)

- Active suite: the numbered files `tests/test_NN_*.py` (inventory in [Test structure](#test-structure)).
- Legacy smokes (`test_cli.py`, `test_core.py`, etc.) live under `tests/legacy/`. They **are** run by `make test`: `pytest.ini` sets `testpaths = tests` and pytest recurses. (This line claimed the opposite until 2026-09.)
- Conftest in `tests/conftest.py` sets up an isolated corpus per test: a SQLite file in a temp directory or, with `MWI_TEST_ENGINE=postgresql`, a schema dropped afterwards.
- See the full Make-target table in the [Testing](#testing) section above for entry points.

### Extending

- Add export: implement `Export.write_<type>`, update controller.
- Change language: pass `--lang` at land creation.
- Add headers/proxy: edit `settings` or patch session logic.
- Custom tags: use tag hierarchy, export flattens to paths.

## Subprocess call contract

What a program that runs `mywi.py` as a subprocess (an API, a job runner, a
shell script) can rely on. Each rule names the tests that guard it; a rule
that no test guards says so.

| Rule | Where | Test |
|------|-------|------|
| 1. Launch `python mywi.py <object> <verb> [options]` from the repository root, with the interpreter of the project environment. The engine is not an installable package: no entry point, `[tool.uv] package = false`. | `mywi.py`, `pyproject.toml` | not guarded |
| 2. Environment. `MYWI_DATA_DIR`, an absolute path, is where the default database (`mwi.db`), the exports, `lands/<id>/` and `nltk_data/` go, when `settings.py` reads it as the template does; empty, it counts as unset. Standard output is line buffered by `mywi.py` itself, so `PYTHONUNBUFFERED=1` changes nothing. `PYTHONDONTWRITEBYTECODE=1` keeps `.pyc` files out of the code tree. | `settings-example.py`, `mwi/model.py`, `mwi/core.py`, `mywi.py` | `tests/test_01_installation.py::TestSettingsTemplateEnvironment::test_empty_string_variables_fall_back_to_defaults`, `tests/test_09_url_normalize.py::TestDbOverrideDoesNotMoveExports::test_exports_stay_in_settings_data_location`, `tests/test_45_exit_code.py::TestStdoutIsLineBuffered::test_a_printed_line_survives_a_hard_exit`; `PYTHONDONTWRITEBYTECODE`: not guarded |
| 3. `--db PATH`: an absolute path to a file that exists. It rebinds the database and nothing else: the exports and `lands/<id>/` still go to the data folder. A missing file exits `1` with `--db: file not found: <path>`, and is not created. A file that holds tables without being a database of the engine exits `1` with `--db: not a MyWebIntelligence database: <path>`, and is left as it was. | `mwi/cli.py` (`_switch_database`) | `tests/test_09_url_normalize.py::TestDbOverride::test_switch_database_rebinds_to_new_path`, `tests/test_09_url_normalize.py::TestDbOverride::test_switch_database_missing_file_raises`, `tests/test_86_command_line_guards.py::TestDatabaseOfAnotherProgram::test_no_command_opens_it`, `tests/test_09_url_normalize.py::TestDbOverrideDoesNotMoveExports::test_exports_stay_in_settings_data_location` |
| 4. No command is read-only for the database file: every command that runs ends with `PRAGMA optimize`, which can write the planner statistics, failure included. `search check`, `settings show` and `settings check` do not open the database. Every command but `db setup`, `db migrate`, `search check`, `settings show` and `settings check` first reads the schema level; when a migration is pending it exits `1` without running, and without `PRAGMA optimize`. `db migrate` on a file without the `land` table exits `1` before the engine opens it, and leaves it as it was; so does `db migrate` on a file SQLite cannot read; so does `db migrate` on a database left with a hot journal, on the instruction of the schema level check. | `mwi/cli.py` (`call`, `_refresh_planner_statistics`) | `tests/test_51_planner_stats.py::TestPlannerStatistics::test_command_leaves_planner_statistics_behind`, `tests/test_57_schema_level.py::TestLevelCheck::test_search_check_is_exempt`, `tests/test_66_settings_view.py::TestDispatch::test_settings_show_is_exempt`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_lagging_database_exits_one`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_migrate_without_a_schema_exits_one`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_migrate_on_a_hot_journal_says_what_to_do` |
| 5. Standard input. Five sites ask a question: `db setup`, `land delete`, `land reanalyze --suppress` and the two of `embedding reset`. `--force` skips it for `land delete`, `land reanalyze --suppress` and `embedding reset`; `db setup` has no such option. A closed stdin is a refusal: `Aborted (no input)`, exit `1`. A sixth, `land normalize`, asks on a terminal only: a program gives the `--expect` of the dry run, or `--force`; without either it is refused, exit `1`, with a line that starts with `Refused: the plan was not reviewed`. With `--expect`, the run is one transaction: refused, interrupted or stopped by a lock, it has written nothing, and the file of `--mapping-out` does not exist. | `mwi/controller.py` | `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_closed_stdin_aborts_without_a_traceback`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_forced_delete_reads_no_stdin`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_cancelled_confirmation_exits_one_and_keeps_the_land`, `tests/test_86_command_line_guards.py::TestNormalizeIsReviewed` |
| 6. Exit codes: `0` when the work was done or there was nothing to do (a partial failure too, its errors counted in the summary), `1` for a refused or failed run, `2` for a usage error, on one line of stderr without a traceback. The full table is under **Exit codes**, in the general notes. | `mywi.py` | `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_success_exits_zero`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_business_failure_exits_one`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_engine_usage_error_exits_two`, `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_argparse_usage_error_still_exits_two` |
| 7. Resume by rerun, for four commands: `land crawl` selects the pages not fetched yet, `land readable` those not yet through the readable pipeline, `land seorank` those without an SEO rank (unless `--force`), and `land urlist` merges into the pages already in the land. A rerun after a killed run goes on where it stopped. No other command is documented to resume. | `mwi/core.py`, `mwi/readable_pipeline.py`, `mwi/controller.py` | `tests/test_41_batch_pagination.py::TestCrawlLandPagination::test_default_selection_processes_every_pending_expression` (`land crawl`); the three others: not guarded |
| 8. Import effects, for every command but `--version`: the engine loads `settings.py`, creates `<data folder>/nltk_data` and adds it to the NLTK search path, downloads `punkt` and `punkt_tab` when they are missing (network), sets `SSL_CERT_FILE` when unset and replaces the default HTTPS context of the process with one built on `certifi`. Without the tokenizers it prints a warning and uses a fallback tokenizer. `--version` is answered before that import. | `mwi/core.py`, `mywi.py` | `tests/test_55_version.py::TestVersionOption::test_loads_neither_the_cli_nor_settings`; the other effects: not guarded |
| 9. Every option is declared for every command: an option that the command does not read is accepted without an error and ignored (`land list --minrel=3` runs as `land list`). Only a name that no command declares is a usage error. | `mwi/cli.py` (`command_input`) | not guarded |
| 10. Scripts outside the dispatch. `scripts/prune_malformed_links.py` and `scripts/reconstruct_domains.py` write a database without going through `mwi.py`: no cascade guard, no `PRAGMA optimize`, and for the first one no schema level check. `scripts/sqlite_recover.sh` forces a WAL checkpoint on its input. Run them by hand, on a copy, with no other writer. | `scripts/` | `tests/test_61_maintenance_scripts.py::TestPruneMalformedLinks::test_db_option_targets_the_given_file`; the rule itself: not guarded |

---

# License

This project is licensed under the MIT License — see [LICENSE](LICENSE).
