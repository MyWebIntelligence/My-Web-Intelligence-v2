"""
Example settings for My Web Intelligence.

Copy this file to `settings.py` and fill in the blanks or replace values
with environment variables for your environment. All API keys default to
reading the `MWI_*` environment variables to simplify container setups.
"""

import os


def _env(name, default):
    """Value of the environment variable `name`, or `default` if unset or empty.

    docker-compose.yml relays its settings as `${VAR:-}`: a variable missing
    from `.env` reaches the container defined and empty. Read with
    `os.getenv`, `int('')` would raise at import and an empty string would
    replace a non-empty default. A value that is set but malformed still
    raises where it is converted. The leading underscore keeps this helper
    out of the settings that `scripts/install_utils.py` reads back.
    """
    return os.getenv(name) or default


# Paths & storage
# Allow override via env var for containerized runs
data_location = _env("MYWI_DATA_DIR", "data")

archive = False

default_timeout = 10  # Network HTTP timeout (crawl/fetch)

parallel_connections = 10  # Async HTTP concurrency for crawling

user_agent = ""  # Optionally set a custom UA

# ─────────────────────────────────────────────────────────────────────────
# Languages (sprint-multilang)
# ─────────────────────────────────────────────────────────────────────────
# Lands are created with `land create --lang=fr` (comma-separated list for
# multilingual lands, e.g. --lang=fr,en). Tokenization and stemming follow
# the land's language(s). Supported stemming languages (Snowball, ISO
# 639-1): ar, da, de, en, es, fi, fr, hu, it, nl, no, pt, ro, ru, sv —
# any other code falls back to lowercase identity (no stemming). ar/hu/ro
# have no NLTK punkt model and use a unicode fallback tokenizer. For
# non-French lands created before this feature, run:
#   python mywi.py db migrate && python mywi.py land relemm --name=LAND

# ─────────────────────────────────────────────────────────────────────────
# Crawl fallback cascade (sprint-403)
# ─────────────────────────────────────────────────────────────────────────
# When the primary aiohttp fetch returns a status that suggests TLS/JS
# bot detection (Cloudflare 403/429/etc.), MWI retries with progressively
# heavier strategies. The orchestrator preserves the original status code
# in expression.http_status — only `expression.fetch_method` (Sprint 4)
# tells you which strategy provided the body.
#
# crawl_fallback_curl_cffi: enable retry with curl_cffi (TLS-impersonating
#   client). Free, fast, ~70-80% effective on Cloudflare. Required dep:
#   `pip install curl_cffi` (in requirements.txt).
crawl_fallback_curl_cffi = True
crawl_fallback_curl_cffi_impersonate = "chrome120"  # or "safari17_2"

# crawl_fallback_playwright: real headless Chromium fallback. Solves
# Cloudflare JS challenges (cf_clearance) that curl_cffi cannot.
# OFF by default because each invocation costs ~3-5 seconds. Turn on
# only when curl_cffi is not enough for your sites.
# Requires: `playwright install chromium`.
crawl_fallback_playwright = False
crawl_fallback_playwright_max_concurrent = 4  # bounds RAM (1 page ~= 80 MB)
crawl_fallback_playwright_timeout_sec = 30

# crawl_fallback_archive_org: last resort of the cascade, the Wayback
# Machine (archive.org) asked for a snapshot of a page that did not answer
# 200 HTML. ON by default. Turn it off when a crawl must ask nothing of a
# host other than the page's own (closed network, local test bench). It
# covers the extraction too: `land readable` then makes no Wayback lookup
# after a Mercury failure.
crawl_fallback_archive_org = True

# crawl_allow_local_addresses: read the addresses of the local network
#   (127.0.0.1, 192.168.x.x, a name that resolves to one). Off: a page, a
#   link, a media or a redirection that leads to one is not read, so that the
#   answer of a router or of another service never enters a corpus. Turn it on
#   to crawl an intranet. Ollama and SearXNG are not concerned.
crawl_allow_local_addresses = False

# crawl_retry_status_codes: status strings that trigger retry-only
# strategies (curl_cffi, Playwright). Keep "ERR" to retry on unhandled
# exceptions during the primary fetch.
crawl_retry_status_codes = [
    "403",
    "406",
    "429",
    "503",
    "520",
    "521",
    "523",
    "526",
    "ERR",
]

# fullhtml_max_size_kb: maximum size (in KB) of the raw HTML stored in
# expression.html when --fullhtml is active (sprint-html E). Pages above
# this threshold are truncated at the cap to protect the SQLite WAL cache
# from pathological pages (single-page-apps with embedded base64 PDFs,
# >50 MB JSON dumps, etc.). Set to 0 to disable the cap entirely.
# Defaults to 5 MB which fits 99 % of HTML pages while keeping a 100 k
# URL Land under ~500 GB worst case.
fullhtml_max_size_kb = 5120

# Link-context (sprint link-context): tailles max des métadonnées de lien
# stockées dans expressionlink (migration 012). context = paragraphe markdown
# du readable contenant le lien ; dom_html = outerHTML du bloc ancêtre du <a>.
link_context_max_chars = 1000  # troncature de expressionlink.context
link_dom_html_max_chars = 4000  # troncature de expressionlink.dom_html

# Body-links (sprint body-links T2) : les liens du corps sont l'union de la
# sortie markdown de Trafilatura et de sa sortie HTML — cette derniere etait
# deja calculee pour les medias et n'etait jamais lue pour les liens.
# favor_recall elargit la frontiere du corps sur la SEULE jambe HTML : mesure
# sur un jeu de verite code a la main, +33 citations recuperees pour -0,002 de
# precision. Jamais applique a la jambe markdown, qui alimente
# expression.readable (pertinence, gate LLM, embeddings, export corpus) :
# l'y appliquer injecterait du boilerplate dans tous les corpus existants.
# Mettre a False pour retrouver le comportement d'avant le sprint.
link_favor_recall = True

# Classification structurelle des liens (sprint body-links T3). Deux seuils,
# tous deux SANS DIMENSION : un seuil sur une longueur absolue encoderait la
# longueur moyenne d'une phrase dans une langue donnee, un ratio non.
# - link_kind_grid_anchors : nombre d'ancres a partir duquel un conteneur est
#   une grille (sommaire, menu). Mediane mesuree : 180 ancres pour un
#   sommaire, 1 pour un lien du corps.
# - link_kind_cout_min : part minimale de texte HORS ancres pour qu'un bloc
#   compte comme de la prose. Mesure sur le corpus code : 0,95 pour un
#   paragraphe du corps, 0,36 pour un bloc de recommandation, 0,29 pour un
#   sommaire, 0,04 pour un menu. La precision est plate sur [0,50 ; 0,85] et
#   le rappel s'y effondre : on prend le bord bas du plateau.
link_kind_grid_anchors = 8
link_kind_cout_min = 0.50

# Profils de liens a l export (sprint body-links T4). Quelles natures
# structurelles appartiennent au reseau exporte. `citation` est le defaut :
# corps + blocs de references, soit les liens attribuables a l auteur du texte.
# Les references restent DEDANS : le jeu de verite les compte comme des
# citations, et les exclure convertirait des citations authentiques en pertes
# (rappel 0,92 -> 0,76 mesure).
# Natures connues : body, nav, toc, reco, ref ; tout autre nom est refuse a l export.
# `None` = aucun filtre. Le fichier page entiere (*pageslinksfullhtml.csv)
# n est JAMAIS filtre : c est le comparateur qui valide le sprint.
link_profiles = {
    "citation": ("body", "ref"),
    "citation+reco": ("body", "ref", "reco"),
    "all": None,
}

# ─────────────────────────────────────────────────────────────────────────
# Media fingerprints (sprint-upgrade R02 lot B)
# ─────────────────────────────────────────────────────────────────────────
# Two fingerprints, two questions. `media.image_hash` is a SHA-256 of the
# downloaded bytes: "is this the SAME FILE?". `media.perceptual_hash` is a
# 64-bit dHash: "is this the SAME IMAGE?" — a photo reprinted elsewhere after
# a recompression or a resize keeps a close fingerprint and gets an unrelated
# SHA-256. No extra dependency: the dHash is computed with Pillow.
#
# media_near_duplicate_distance: Hamming distance (out of 64) below which two
# images are considered the same. 5 is conservative; raise it to catch heavier
# edits (crops, watermarks) at the cost of false positives.
media_near_duplicate_distance = 5
# media_near_duplicate_max: `land media_stats --near=N` compares every
# analysed media with every other one, which is quadratic. Above this many
# media the search is refused rather than left to run for hours; narrow the
# scope with --minrel / --depth instead.
media_near_duplicate_max = 20000

# ─────────────────────────────────────────────────────────────────────────
# Readable pipeline (Mercury Parser)
# ─────────────────────────────────────────────────────────────────────────
# mercury_timeout: wall-clock bound, in seconds, for one `mercury-parser`
# call during `land readable`. Mercury already bounds header fetching; what
# this protects against is a body served at a trickle or a frozen Node
# process holding a batch slot forever. On expiry the process is killed and
# reaped, the page is marked failed, and the run continues — there is NO
# second attempt (a page that hangs will hang again; the useful retry is a
# targeted re-run or the Wayback fallback).
mercury_timeout = int(_env("MWI_MERCURY_TIMEOUT", "60"))

# Cut Domains


heuristics = {
    # =========================================================================
    # Social media — extract user/page/profile as logical domain
    # =========================================================================
    "facebook.com": r"([a-z0-9\-_]+\.facebook\.com/(?!(?:permalink\.php)|(?:notes)|(?:share)|(?:sharer)|(?:login)|(?:help)|(?:watch)|(?:events)|(?:groups)|(?:marketplace)|(?:gaming)|(?:stories))[a-zA-Z0-9\.\-_]+)/?\??",
    "twitter.com": r"([a-z0-9\-_]*\.?twitter\.com/(?!(?:hashtag)|(?:search)|(?:home)|(?:share)|(?:explore)|(?:login)|(?:i/)|(?:settings)|(?:notifications)|(?:messages)|(?:compose)|(?:tos)|(?:privacy))[a-zA-Z0-9\.\-_]+)",
    "x.com": r"([a-z0-9\-_]*\.?x\.com/(?!(?:hashtag)|(?:search)|(?:home)|(?:share)|(?:explore)|(?:login)|(?:i/)|(?:settings)|(?:notifications)|(?:messages)|(?:compose)|(?:tos)|(?:privacy))[a-zA-Z0-9\.\-_]+)",
    "instagram.com": r"([a-z0-9\-_]+\.instagram\.com/(?!(?:explore)|(?:accounts)|(?:about)|(?:legal)|(?:developer)|(?:p/)|(?:reel/)|(?:stories/))[a-zA-Z0-9\.\-_]+)/?\??",
    "linkedin.com": r"([a-z0-9\-_]+\.linkedin\.com/(?:in|company)/[a-zA-Z0-9\.\-_]+)/?\??",
    "tiktok.com": r"([a-z0-9\-_]*\.?tiktok\.com/@[a-zA-Z0-9\.\-_]+)",
    "reddit.com": r"([a-z0-9\-_]*\.?reddit\.com/r/(?!(?:all)|(?:popular)|(?:home))[a-zA-Z0-9\.\-_]+)",
    "threads.net": r"([a-z0-9\-_]*\.?threads\.net/@[a-zA-Z0-9\.\-_]+)",
    "bsky.app": r"([a-z0-9\-_]*\.?bsky\.app/profile/[a-zA-Z0-9\.\-_]+)",
    "t.me": r"(t\.me/(?!(?:addstickers)|(?:joinchat)|(?:addtheme)|(?:share)|(?:login)|(?:auth)|(?:dl))[a-zA-Z0-9\.\-_]+)",
    "telegram.me": r"(telegram\.me/(?!(?:addstickers)|(?:joinchat)|(?:share))[a-zA-Z0-9\.\-_]+)",
    "vk.com": r"(vk\.com/(?!(?:feed)|(?:im)|(?:friends)|(?:search)|(?:login)|(?:join)|(?:about)|(?:away\.php)|(?:share\.php))[a-zA-Z0-9\.\-_]+)",
    "pinterest.com": r"([a-z0-9\-_]+\.pinterest\.com/(?!(?:pin)|(?:search)|(?:ideas)|(?:today)|(?:business))[a-zA-Z0-9\.\-_]+)/?\??",
    "pinterest.fr": r"([a-z0-9\-_]+\.pinterest\.fr/(?!(?:pin)|(?:search)|(?:ideas))[a-zA-Z0-9\.\-_]+)/?\??",
    "snapchat.com": r"([a-z0-9\-_]*\.?snapchat\.com/add/[a-zA-Z0-9\.\-_]+)",
    # =========================================================================
    # Video platforms — extract channel/user as logical domain
    # =========================================================================
    "youtube.com": r"([a-z0-9\-_]+\.youtube\.com/(?!(?:watch)|(?:results)|(?:feed)|(?:shorts)|(?:playlist)|(?:gaming)|(?:premium)|(?:about))[a-zA-Z0-9@\.\-_]+)/?\??",
    "vimeo.com": r"([a-z0-9\-_]+\.vimeo\.com/(?!(?:search)|(?:categories)|(?:watch)|(?:features)|(?:about))[a-zA-Z0-9\.\-_]+)/?\??",
    "dailymotion.com": r"([a-z0-9\-_]+\.dailymotion\.com/(?!(?:video)|(?:search)|(?:topic)|(?:explore))[a-zA-Z0-9\.\-_]+)/?\??",
    "twitch.tv": r"([a-z0-9\-_]*\.?twitch\.tv/(?!(?:directory)|(?:search)|(?:downloads)|(?:jobs)|(?:turbo)|(?:settings)|(?:subscriptions)|(?:p/))[a-zA-Z0-9\.\-_]+)",
    "rumble.com": r"(rumble\.com/(?:c|user)/[a-zA-Z0-9\.\-_]+)",
    "odysee.com": r"(odysee\.com/@[a-zA-Z0-9\.\-_:]+)",
    "bitchute.com": r"(bitchute\.com/channel/[a-zA-Z0-9\.\-_]+)",
    # =========================================================================
    # Blogging platforms — path-based (subdomain ones handled by netloc)
    # =========================================================================
    "medium.com": r"([a-z0-9\-_]*\.?medium\.com/(?!(?:search)|(?:explore)|(?:topics)|(?:me/)|(?:plans)|(?:about)|(?:creators)|(?:tag/)|(?:membership)|(?:p/))[a-zA-Z0-9@\.\-_]+)",
    "dev.to": r"(dev\.to/(?!(?:search)|(?:tags)|(?:top)|(?:latest)|(?:enter)|(?:about)|(?:contact)|(?:privacy)|(?:terms)|(?:t/)|(?:pod)|(?:videos))[a-zA-Z0-9\.\-_]+)",
    "note.com": r"(note\.com/(?!(?:search)|(?:explore)|(?:ranking)|(?:topics)|(?:hashtag)|(?:login)|(?:signup))[a-zA-Z0-9\.\-_]+)",
    "ameblo.jp": r"(ameblo\.jp/(?!(?:search)|(?:hashtag)|(?:login))[a-zA-Z0-9\.\-_]+)",
    "slideshare.net": r"([a-z0-9\-_]+\.slideshare\.net/(?!(?:search)|(?:explore)|(?:featured))[a-zA-Z0-9\.\-_]+)/?\??",
    # =========================================================================
    # Code & documentation platforms
    # =========================================================================
    "github.com": r"(github\.com/(?!(?:search)|(?:explore)|(?:trending)|(?:login)|(?:join)|(?:settings)|(?:notifications)|(?:marketplace)|(?:sponsors)|(?:features)|(?:pricing)|(?:about)|(?:topics)|(?:collections)|(?:events)|(?:orgs))[a-zA-Z0-9\.\-_]+)",
    "gitlab.com": r"(gitlab\.com/(?!(?:explore)|(?:search)|(?:help)|(?:users/sign_in)|(?:dashboard))[a-zA-Z0-9\.\-_]+)",
    "bitbucket.org": r"(bitbucket\.org/(?!(?:product)|(?:account)|(?:dashboard)|(?:search))[a-zA-Z0-9\.\-_]+)",
    # =========================================================================
    # Audio & podcast platforms
    # =========================================================================
    "soundcloud.com": r"(soundcloud\.com/(?!(?:search)|(?:discover)|(?:stream)|(?:upload)|(?:you/)|(?:charts)|(?:tags/)|(?:stations)|(?:login)|(?:pages))[a-zA-Z0-9\.\-_]+)",
    "anchor.fm": r"(anchor\.fm/(?!(?:switch)|(?:dashboard))[a-zA-Z0-9\.\-_]+)",
    "open.spotify.com": r"(open\.spotify\.com/(?:show|artist)/[a-zA-Z0-9]+)",
    # =========================================================================
    # Crowdfunding, events & creator platforms
    # =========================================================================
    "patreon.com": r"(patreon\.com/(?!(?:search)|(?:explore)|(?:login)|(?:signup)|(?:about)|(?:policy)|(?:careers)|(?:c/))[a-zA-Z0-9\.\-_]+)",
    "ko-fi.com": r"(ko-fi\.com/(?!(?:explore)|(?:about)|(?:gold)|(?:manage))[a-zA-Z0-9\.\-_]+)",
    "gofundme.com": r"(gofundme\.com/f/[a-zA-Z0-9\.\-_]+)",
    "change.org": r"(change\.org/p/[a-zA-Z0-9\.\-_]+)",
    "linktr.ee": r"(linktr\.ee/(?!(?:admin)|(?:s/))[a-zA-Z0-9\.\-_]+)",
    "eventbrite.com": r"(eventbrite\.com/o/[a-zA-Z0-9\.\-_]+)",
    "eventbrite.fr": r"(eventbrite\.fr/o/[a-zA-Z0-9\.\-_]+)",
    "meetup.com": r"(meetup\.com/(?!(?:find)|(?:topics)|(?:cities)|(?:login)|(?:register)|(?:about)|(?:help))[a-zA-Z0-9\.\-_]+)",
    # =========================================================================
    # E-commerce — extract seller/shop as logical domain
    # =========================================================================
    "etsy.com": r"(etsy\.com/(?:shop|people)/[a-zA-Z0-9\.\-_]+)",
    # =========================================================================
    # Academic / research
    # =========================================================================
    "researchgate.net": r"(researchgate\.net/profile/[a-zA-Z0-9\.\-_]+)",
    "academia.edu": r"([a-z0-9\-_]*\.?academia\.edu/(?!(?:search)|(?:Documents)|(?:login)|(?:signup)|(?:about)|(?:hiring))[a-zA-Z0-9\.\-_]+)",
    # =========================================================================
    # Wiki platforms — subdomain = wiki identity
    # =========================================================================
    "fandom.com": r"([a-z0-9\-_]+\.fandom\.com)",
}

# Platform heuristics (sprint-heuristique) — UNIFIED table superseding the flat
# `heuristics` dict above. Domain resolution now reads a per-platform rule
#     {host: {"url": <regex|None>, "html": <signal>}}
# where "url" extracts the editorial entity from the path (channel/handle/...)
# and "html" is the declarative signal `heuristic update --html` uses to recover
# it from the page (ldjson_author / canonical / og_url / rel_author / ...). The
# canonical 144-host table (hebergeurs only — editeurs/press excluded, LCEN
# criterion) — your URL regexes above are merged in, the YouTube
# channel over-capture fixed) lives in mwi/platform_heuristics.py.
#
# The flat `heuristics` dict above is now IGNORED by domain resolution — kept
# only for reference. To customize, define `platform_heuristics` below (same
# {host: {"url", "html"}} shape); leave it undefined to use the built-in table.
# Only hosts listed in the table are ever re-grouped; every other host keeps its
# bare netloc. Example:
# platform_heuristics = {
#     "youtube.com": {"url": r"(youtube\.com/(?:@[\w.-]+|channel/UC[\w-]+))",
#                     "html": "ldjson_author"},
#     "mediapart.fr": {"url": None, "html": "ldjson_author"},
# }

# Media Analysis Settings
media_analysis = True
media_min_width = 200
media_min_height = 200
media_max_file_size = 10 * 1024 * 1024  # 10MB
media_download_timeout = 30
media_max_retries = 2
media_analyze_content = False
media_extract_colors = True
media_extract_exif = True
media_n_dominant_colors = 5


# OpenRouter relevance gate (disabled by default)
openrouter_enabled = os.getenv("MWI_OPENROUTER_ENABLED", "false").lower() == "true"
openrouter_api_key = os.getenv("MWI_OPENROUTER_API_KEY", "")
openrouter_model = _env("MWI_OPENROUTER_MODEL", "deepseek/deepseek-v4-flash")
# Exemples de modèles compatibles OpenRouter (mini/éco)
# Renseignez `openrouter_model` avec l'un de ces slugs si vous activez la passerelle
openrouter_model_examples = [
    # OpenAI
    "openai/gpt-mini-latest",
    # Google
    "google/gemini-3-flash-preview",
    # Meta (Llama 3.x Instruct – 8B)
    "meta-llama/llama-3.1-8b-instruct",
    # Mistral
    "mistralai/mistral-small-latest",
    # Qwen (Alibaba)
    "qwen/qwen2.5-7b-instruct",
    # Deepseek
    "deepseek/deepseek-v4-flash",
]
# "Controversy analysis" mode: when True, the LLM gate uses a stricter prompt
# that keeps only editorial / position-taking pages on the project's issue and
# drops index/navigation and generic company-presentation pages. Global default
# for every gate call (crawl, readable, consolidate, llm validate); the
# --issuecrawl CLI flag overrides it per run.
openrouter_issue_mode = (
    os.getenv("MWI_OPENROUTER_ISSUE_MODE", "false").lower() == "true"
)
openrouter_timeout = int(_env("MWI_OPENROUTER_TIMEOUT", "15"))
# Bounds to control costs/latency
openrouter_readable_min_chars = int(_env("MWI_OPENROUTER_MIN_CHARS", "140"))
openrouter_readable_max_chars = int(_env("MWI_OPENROUTER_MAX_CHARS", "12000"))
# First words of a page sent to the model; the characters above stay a second
# bound. 0: no limit of words.
openrouter_readable_max_words = int(_env("MWI_OPENROUTER_MAX_WORDS", "1000"))
# Per-run safety cap on LLM gate calls. Set to 0 (or MWI_OPENROUTER_MAX_CALLS=0)
# for no limit — e.g. a full `land llm validate` over a large land in one run:
# one line says so before the first call.
openrouter_max_calls_per_run = int(_env("MWI_OPENROUTER_MAX_CALLS", "500"))
# Address of the OpenRouter API (chat completions are posted under it). Change
# it only to point the gate at a compatible service or a local test double.
openrouter_base_url = _env("MWI_OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")


# SEO Rank enrichment (land seorank)
seorank_api_base_url = _env(
    "MWI_SEORANK_API_BASE_URL", "https://seo-rank.my-addr.com/api2/sr+fb"
)
seorank_api_key = os.getenv("MWI_SEORANK_API_KEY", "")
seorank_timeout = 15  # seconds
seorank_request_delay = 1.0  # polite sleep between API calls
# Tries per page (a 401, 402 or 403 is never retried) and the backoff
# multiplier of the wait after a timeout or a network error. A run stops after
# 5 pages in a row without data.
seorank_max_retries = 3
seorank_retry_backoff = 2.0

# SerpAPI enrichment (land urlist)
serpapi_api_key = os.getenv("MWI_SERPAPI_API_KEY", "")
serpapi_base_url = "https://serpapi.com/search"
serpapi_timeout = 15  # seconds
serpapi_max_retries = (
    3  # attempts per request on timeout / 429 / 5xx (backoff 2s, 4s, 8s…)
)


# --- Embedding Settings ---

# Embedding settings (bi-encoder)
# Provider: one of 'fake', 'http', 'openai', 'mistral', 'gemini', 'huggingface', 'ollama'
embed_provider = _env("MWI_EMBED_PROVIDER", "mistral")

# Common
embed_model_name = _env("MWI_EMBED_MODEL", "mistral-embed")
embed_batch_size = 32
# Seconds a provider has to answer one request, the loading of a local model included.
embed_timeout = int(_env("MWI_EMBED_TIMEOUT", "120"))
embed_min_paragraph_chars = 150
embed_max_paragraph_chars = 6000
embed_similarity_threshold = 0.75
embed_similarity_method = "cosine"  # 'cosine' | 'cosine_lsh'
embed_max_retries = 5
embed_backoff_initial = 1.0
embed_backoff_multiplier = 2.0
embed_backoff_max = 30.0
embed_sleep_between_batches = 0.0

# Generic HTTP provider
embed_api_url = os.getenv("MWI_EMBED_API_URL", "")
embed_http_headers = {}

# OpenAI API
embed_openai_base_url = "https://api.openai.com/v1"
embed_openai_api_key = os.getenv("MWI_OPENAI_API_KEY", "")

# Mistral API
embed_mistral_base_url = "https://api.mistral.ai/v1"
embed_mistral_api_key = os.getenv("MWI_MISTRAL_API_KEY", "")

# Google Gemini (Generative Language API)
embed_gemini_base_url = "https://generativelanguage.googleapis.com/v1beta"
embed_gemini_api_key = os.getenv("MWI_GEMINI_API_KEY", "")

# Hugging Face Inference API
embed_hf_base_url = "https://api-inference.huggingface.co/models"
embed_hf_api_key = os.getenv("MWI_HF_API_KEY", "")

# Ollama local API
embed_ollama_base_url = _env("MWI_OLLAMA_BASE_URL", "http://localhost:11434")

# --- Semantic Search & NLI Settings ---
embedding_model_name = embed_model_name

# Cross-Encoder (NLI) model
nli_model_name = _env(
    "MWI_NLI_MODEL_NAME",
    "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
)
nli_batch_size = 64

# Backend preference: 'auto', 'transformers', 'crossencoder', 'fallback'
nli_backend_preference = _env("MWI_NLI_BACKEND", "fallback")

# CPU threading
nli_torch_num_threads = int(_env("MWI_NLI_TORCH_THREADS", "1"))

# Fallback NLI model
nli_fallback_model_name = _env(
    "MWI_NLI_FALLBACK_MODEL_NAME",
    "typeform/distilbert-base-uncased-mnli",
)

# Commit at which an NLI model is loaded from Hugging Face, by model name. The two
# models above have theirs in `mwi/semantic_pipeline.py`. Another model without an
# entry here is loaded in its latest state, which its authors can change. The commit
# is the `sha` of https://huggingface.co/api/models/<name>.
nli_model_revisions = {
    # "owner/model": "0123456789abcdef0123456789abcdef01234567",
}

# Max tokens fed to the NLI tokenizer/model
nli_max_tokens = 512

# Progress reporting during NLI scoring
nli_progress_every_pairs = 1000
nli_show_throughput = True

# ANN Backend Configuration (recall)
similarity_backend = _env("MWI_SIMILARITY_BACKEND", "faiss")
similarity_top_k = int(_env("MWI_SIMILARITY_TOP_K", "50"))

# Trash of a land (`land remove|restore|purge`, migration 018): days a removed
# page can be restored. From then on the restoration is refused and `land purge`
# empties the archive; the address stays excluded from the land.
trash_retention_days = int(_env("MWI_TRASH_RETENTION_DAYS", "30"))

# NLI Classification Thresholds
nli_entailment_threshold = float(_env("MWI_NLI_ENTAILMENT_THRESHOLD", "0.8"))
nli_contradiction_threshold = float(_env("MWI_NLI_CONTRADICTION_THRESHOLD", "0.8"))


# ────────────────────────────────────────────────────────────────────────
# URL normalization (sprint-normalise)
# ────────────────────────────────────────────────────────────────────────
# Configures the canonicalization pipeline applied to every URL ingested
# into MWI (seeds, SerpAPI results, links extracted at crawl time, etc.).
# See mwi/url_normalizer.py.
#
# Conservative defaults: only operations that don't risk breaking existing
# Lands are enabled by default. force_https / strip_www / strip_mobile
# require explicit opt-in.
url_normalization = {
    "unwrap_archive": True,
    # Unwrap linkedin.com/redir?url=… and cold-join?session_redirect=…
    # wrappers to their real target. Off by default (may diverge existing
    # lands, like force_https/strip_www). See sprint-extractlinks LINK-6.
    "unwrap_linkedin_redirect": os.getenv("MWI_URL_UNWRAP_LINKEDIN", "false").lower()
    == "true",
    "lowercase_host": True,
    "force_https": os.getenv("MWI_URL_FORCE_HTTPS", "false").lower() == "true",
    "strip_www": os.getenv("MWI_URL_STRIP_WWW", "false").lower() == "true",
    "strip_mobile_subdomain": os.getenv("MWI_URL_STRIP_MOBILE", "false").lower()
    == "true",
    "strip_trackers": [
        "utm_*",
        "fbclid",
        "gclid",
        "mc_eid",
        "ref_src",
        "_ga",
        "yclid",
        "_openstat",
        "wt_*",
        "msclkid",
        "igshid",
        "spm",
    ],
    "normalize_query_order": True,
    # sprint body-links T1 : seule regle d URL sans variable d env, ce
    # qui rendait la policy strip inatteignable sans editer ce fichier.
    "trailing_slash": _env("MWI_URL_TRAILING_SLASH", "preserve"),
    # Trackers par hote (suffixe, frontiere de label). Scopes parce que
    # le meme nom de parametre n a pas la meme nature partout : ?s= est
    # la requete de recherche WordPress, la depouiller collapse toutes
    # les pages de resultats sur la racine du site.
    "strip_trackers_by_host": {
        "linkedin.com": ["trk", "originalSubdomain", "trackingId",
                         "lipi", "licu"],
    },
    # Minuscule le CHEMIN. OFF par defaut : fusionne des ressources
    # qu un serveur sensible a la casse sert separement, et l URL
    # normalisee est celle qui sera stockee puis re-crawlee.
    "path_casefold": os.getenv("MWI_URL_PATH_CASEFOLD", "false").lower()
    == "true",
}


# ────────────────────────────────────────────────────────────────────────
# Multi-API search router (sprint-searchrouter)
# ────────────────────────────────────────────────────────────────────────
# Configuration for `python mywi.py search …` — a multi-provider URL
# collector independent from the historical `land urlist` SerpAPI path.
# Every value can be overridden by an environment variable of the same
# name.

# Self-hosted SearXNG instance — primary, free provider. The default
# matches the docker-compose published in `docker/searxng/`.
SEARXNG_BASE_URL = _env("SEARXNG_BASE_URL", "http://localhost:8888")

# Commercial providers — keep these as None unless you have credentials.
BRAVE_API_KEY = os.getenv("BRAVE_API_KEY")
SERPER_API_KEY = os.getenv("SERPER_API_KEY")
SERPAPI_API_KEY = os.getenv("SERPAPI_API_KEY")  # distinct from the historical
# `serpapi_api_key` (snake-case)
# used by `land urlist`. The
# search router falls back to
# the snake-case key when the
# UPPER one is unset.
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")

# Default orchestration strategy:
#   - "fallback" preserves quotas (try providers in order, stop at first hit).
#   - "parallel" triangulates (query everyone in parallel and merge results).
SEARCH_DEFAULT_STRATEGY = _env("SEARCH_DEFAULT_STRATEGY", "fallback")

# Per-provider HTTP timeout in seconds.
SEARCH_PROVIDER_TIMEOUT = int(_env("SEARCH_PROVIDER_TIMEOUT", "30"))
