# Changelog

All notable changes to MyWebIntelligence are documented in this file.
The format roughly follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added — corpora kept in PostgreSQL

- **`--db` takes a PostgreSQL corpus**, named by a `.mwipg` file: one schema of a
  server whose address and password stay in a private file
  (`MWI_PG_SERVERS_FILE`). Every command does the same work on both engines, and
  the test suite runs on both. SQLite stays the default and needs nothing new.
  See *PostgreSQL corpora* in the README.
- The file of the servers takes `host`, `port`, `dbname`, `user`, `password`,
  `sslmode` and `sslrootcert`. Any other key (`connect_timeout`, `sslcert`,
  `application_name`), which was ignored, now refuses that server, with its name.
- **`db copy --to=PATH` moves a corpus between SQLite and PostgreSQL**, either way.
  The copy is compared with the source before it is kept, and what the target
  cannot hold is listed with its original value. `Copy progress: 5/12 rows` tells
  where it stands, each row counted twice: loaded, then compared.
- `db copy` takes a PostgreSQL corpus that waits for `db migrate`: the copy is the
  backup to make first. It stays at the same level, and is migrated like the corpus.
- **Several commands work in one PostgreSQL corpus at the same time**, each on
  its own land. The domains and the words they share are created once.
- `--vacuum` on a PostgreSQL corpus waits up to a minute for the transactions
  already open, which would keep the room of the deleted rows, and says when it
  could not give everything back.
- A server older than PostgreSQL 17, or whose database is not in UTF8, is
  refused at the opening of the corpus, with its reason.
- A server that accepts the connection and then says nothing is given up after a
  few seconds, instead of holding the command.
- **The vectors of the passages are searchable by the server** when it has pgvector:
  `paragraph_vector` follows `paragraph_embedding`, with an index from 10,000
  vectors on. The vectors stay as text in both engines, and copies carry that.
- **`embedding similarity --method=cosine` and `cosine_lsh` compare by blocks**, on
  both engines: the same pairs and the same scores, 1,000 paragraphs of 1,536
  dimensions in a tenth of a second instead of a minute and a half. Vectors that
  cannot be read are counted aloud.
- The number of a paragraph is the same whether its text holds a zero byte or the
  `U+FFFD` a server keeps in its place: generating again after a copy adds none.
- `make test-postgresql`, and the same tests in the CI. New dependency:
  `psycopg[binary]`, loaded only when such a corpus is opened.

### Fixed

- **On PostgreSQL, a phrase of a long page is found, as on SQLite.** The index
  keeps 255 places of a word and counts none past 16 383: a phrase holding a word
  repeated more often, or standing further, went unfound without a word. Its
  pages are now read where the index cannot tell. **Every base needs `db migrate`**
  (migration 019): on PostgreSQL it rewrites the table of the index from what it
  holds, no page being read again, and searches wait meanwhile; on SQLite it
  changes nothing.
- **The prompt sent to the language model lists the terms of the land in a
  fixed order**, that of the dictionary. The query had none: a new index could
  have changed the prompt of a corpus.
- `land list` counts as one a term that holds a comma.
- **`embedding generate` waits two minutes for its provider**, no longer the 10 seconds
  of a page to crawl: a model served by Ollama takes longer to load, and each try
  gave it up half-way. `embed_timeout` (`MWI_EMBED_TIMEOUT`) sets the delay. A provider
  that does not answer ends the command with its reason, exit 1, without a Python trace.
- **A vector goes to its own passage.** `embedding generate` follows the numbers that
  `http`, `openai` and `mistral` give to their vectors (`index`), which may come in
  another order, and refuses an answer that does not tell whose they are. `gemini` and
  `huggingface` number nothing: another number of vectors than of texts is refused. So
  is, from any provider, an answer that has no list of vectors, as when it tells an
  error, which passed for a success, or whose vectors are not lists of numbers. An
  empty vector is no longer kept: the next run asks for its passage again, as for those
  an older version had kept. A page deleted while the provider answers no longer loses
  the vectors of its batch.
- **Only vectors that can be compared are kept, and compared.** `embedding generate`
  refuses an answer that holds a boolean, a number PostgreSQL cannot store, more than
  16,000 numbers, or another length than the latest vector kept for the model; a text
  met again is asked again when its kept vector has another length. A generation that
  receives no vector while passages wait ends with exit 1 and their number.
  `embedding similarity` leaves out, and counts, the vectors that are unreadable,
  empty, of zeros or of another length than most, and no longer reads the last passage
  for a neighbour FAISS could not find.
- `embed_http_headers` that cannot be read stops the command, which used to send the
  request without them; one that cannot be sent no longer shows its value. It ends with
  its reason, exit 1, without a Python trace; so do a missing `embed_api_url` and an
  unknown provider.
- `db copy` to a server keeps the copy, its report and its list of changed values when
  the connection closes badly after the last step. The list is also kept when an error
  of the machine keeps the server from being asked what became of that step.
- `--vacuum` says when the file keeps its size because another program reads the base.

### Changed — exports

- **Lines that had no fixed order have one.** The labels of a page in
  `tags` and the pages of equal rank in a few files followed the plan SQLite
  chose; they now follow their number. The rows and the values are the same.
- Exports read the corpus as they write, on both engines, without holding it
  in memory; those with the SEO Rank columns still read it whole first.

### BREAKING — `land normalize` without a review is refused

- **A script that applies `land normalize` has to give the plan it reviewed.**
  The dry run ends with `--expect=<fingerprint>`, which covers each rename,
  each merge and what each merge deletes. Without that value, the command asks
  on a terminal; elsewhere it is refused, exit 1, unless `--force` is given.
- **A reviewed run is one write transaction**: nothing is written if the plan
  has changed, and an interruption before the final save undoes it all. The file of `--mapping-out`
  appears once the run is saved. The write lock is held meanwhile, about four
  seconds for a thousand changes; `--limit` makes it shorter.
- The preview counts the embeddings, the similarities and the links too.

### Security — command line and files

- **A new land takes no name that a file or a message cannot hold.** `land
  create` refuses an empty name, one over 120 characters, a leading dot, `/`,
  `\` and control characters: `Land name refused: <reason>`, exit 1. A land
  created before keeps its name, and every command still takes it.
- **An export stays in the data folder whatever the name of the land**, which
  is cut only when the name of a file would pass 255 bytes.
- **`--db` refuses the database of another program.** A file that holds
  tables without being a MyWebIntelligence database is left untouched by
  every command, `db setup` included, in the data folder too. A database is
  recognised by the columns of its `land` table or by its migration history,
  whatever tables were added to it. An empty file is still accepted.
- **Migrations 013 and 015 read any index name.** A quote in a name stopped
  `db migrate`.
- **`reconstruct_domains.py` opens a database of the engine or none.** A
  mistyped `--db` created an empty file; another application's file ended in
  a traceback.
- **`docker-compose-setup.sh` reads `.env` without running it.** A path with a
  space now works; a `HOST_DATA_DIR` that holds a `$VARIABLE`, or a `\`
  sequence between double quotes, is refused.

### Security — network and secrets

- **Printed lines, errors and logs mask** the credentials of an address, the
  value of its sensitive parameters, the keys and the tokens of the settings,
  in the name of a domain too. The database and the exports are unchanged.
- **The guard of the local network judges each redirection of trafilatura
  before it is asked**, reads the host as the clients decode it
  (`http://%31%32%37.0.0.1/`), refuses an address that is not http(s) with a
  host, and judges the address each connection of `requests` and trafilatura
  reaches.
- **The engine follows the redirections `curl_cffi` meets**, each address judged
  before it is asked and after it is reached: curl let `0.0.0.0` and
  `[::ffff:127.0.0.1]` through. Behind a proxy with a local address, public
  redirections are followed again.
- An address is judged the same way under every supported Python, and a host
  over 253 characters is refused.
- The `Report:` line of `land resolution`, `land redomain` and `land malformed`
  masks the credentials of an address; the file of `--report` keeps them.
- **The copy of archive.org and the home pages of `domain crawl`** are
  decompressed under the 20,000,000 byte limit of the crawl; so are the direct
  requests of `domain crawl`.
- **The Gemini key is sent in the `x-goog-api-key` header**, no longer in the
  address, and does not follow a redirection to another host. The keys of
  Brave, Serper and Tavily follow no redirection.
- `search check` warns when the queries reach a public SearXNG over http, and
  one line says, before the first call, that `openrouter_max_calls_per_run = 0`
  sets no limit.
- **The installers and `test-apis.py` show no part of an API key.** They showed
  its first characters, and an error could show it whole. `test-apis.py` also
  says when a key has a space or an end of line around it.

### Security — what a page or a model could do

- **A hostile block of HTML no longer holds the link coder.** Four expressions
  read the block again from each of its characters when a tag, an attribute
  or an anchor had no end. The block is now read once, with the same result.
- **A link profile names link kinds only.** The names of
  `settings.link_profiles` went as they were into the SQL of the exports, and
  the links of a mistyped kind were missing from the network in silence, all
  of them when no name was right. An export that filters its links now
  refuses the profile and says which name is unknown. **A network exported
  earlier under a profile with a mistyped kind has to be exported again**;
  the default profiles are not concerned.
- **The relation models are loaded at a fixed commit.** The two proposed models
  have theirs in the code; `settings.nli_model_revisions` gives one to any
  other. Without it, the latest state is loaded and the command says so.

### Security — container image

- **What is downloaded for the image is checked against a digest.** Python,
  Node and uv are named by the digest of their multi-architecture index,
  Mercury Parser comes from `scripts/mercury/package-lock.json` and no script
  of a package runs, the NLTK tokenizers are checked before they are unpacked,
  and `uv sync` refuses a lock that no longer matches `pyproject.toml`. The
  packages of Debian come from its signed repositories, and Chromium from
  Playwright. Security fixes of the base images come with a new digest: the
  header of the `Dockerfile` says how to change it.
- **The containers start without privileges.** `docker-compose.yml` drops every
  Linux capability, forbids gaining new ones, and keeps at most 30 MB of logs.
- **`make image-check` runs a seventh check**: a page extracted by
  `mercury-parser`.

### Changed — continuous integration and requirements

- **anyio, filelock, setuptools and torch move to versions without a published
  advisory.** The NLI scores do not move. transformers stays at 5.12.1: its
  advisory is in `transformers serve`, never started here, and the fixed version
  cuts some texts into other tokens, which moves the scores of a corpus. On
  Python 3.10, filelock, Pillow and soupsieve no longer publish fixes: prefer
  Python 3.11.5 or later.
- **`requirements.txt` and `requirements-ml.txt` carry the digests of every
  package**, and pip refuses an archive that differs. `requirements-ml.txt` is now
  generated from the lock and complete: install it instead of `requirements.txt`,
  not after it.
- **`make audit`** compares the whole lock with the published advisories. A
  second workflow, `security.yml`, runs it and builds the image every week and
  when the lock or the `Dockerfile` changes. It holds back no merge.
- **Actions are named by commit**, with their version in a comment.
  `pre-commit-config.example.yaml`, never adopted, is removed.

### Fixed — an unreadable file or database is said in one line

- **`db setup` is one transaction**: interrupted, it leaves the database as it
  was instead of without its tables.
- **`land addurl --path` on a missing file, a folder or a binary file** prints
  one line on stderr and exits 1, without a traceback.
- **An error of SQLite on the database file** (locked, full disk, damaged, not
  a database) prints `Database error: <reason>` on stderr and exits 1. A
  defect of the code keeps its traceback.
- **A number of 19 digits or more in a list of ids** is refused like any other
  invalid line instead of stopping the command.

### Fixed — `domain crawl` on a bounded run

- **A next run goes on where the last one stopped.** With `--http`, a domain
  read again usually keeps its status, and the selection had no order: every
  run with the same `--limit` took the same domains and never reached the
  others. The domains read longest ago now come first.
- **A write made elsewhere during the run loses no domain.** The selection
  was read row by row while the domains were saved; one write by another
  connection, such as a tag set in the interface, and every later save failed
  with "database is locked". The selection is now read before the first fetch.

### Fixed — the size limit of a media applies while it is read

- **A file over `media_max_file_size` is no longer loaded whole.** The limit
  was checked on the size the server announces, then on the bytes once in
  memory: a server that announces none, or sends a small compressed body that
  grows, went past it. The reading now stops at the limit.

### Security — dependencies

- **aiohttp, Pillow, nltk, soupsieve, urllib3, multidict, lxml-html-clean and
  certifi move to versions without a published advisory.** aiohttp was held
  under 3.14 by the test double of its responses: the double is completed in
  `tests/conftest.py`. One advisory on Pillow has no corrected version yet.
  On Python 3.10, Pillow and soupsieve stop at the last versions that support
  it, 12.3.0 and 2.10: the corrected ones need Python 3.11, and 3.11.5 for
  soupsieve.

### Fixed — what a page or a command could do

- **A page over 20 MB is no longer loaded whole.** The body was read without
  a limit, and a small compressed page can grow to gigabytes. The reading now
  stops at the limit trafilatura sets on its own, in the retry through
  curl_cffi too; the page keeps its status, without content.
- **A server no longer chooses any codec of Python.** Named as the charset of
  a page, `punycode` takes hours to decode 20 MB. What is no charset of the
  web is now read as UTF-8.
- **archive.org is asked for the right page.** The address was sent as it is:
  from a `&` on, its parameters were lost, and the snapshot of another page
  could enter the corpus. It is now encoded, and asked over https.
- **`embedding reset --name=""` deletes nothing.** An empty shell variable was
  read as no name, that is every land.
- **The `.env` and the `settings.py` written by the installers are readable by
  their owner only**, and so are the backups they make: they hold the API keys.
  The files written before keep their mode.
- **The crawl reads nothing on the local network.** A page of the web could
  lead to a router or to another service of the machine, by a link, a media or
  a redirection, and what they answered entered the corpus. Such an address is
  refused, also behind a name or a redirection, and `land addurl` refuses it
  too. `crawl_allow_local_addresses = True` in `settings.py` lets an intranet be
  crawled. The floors of curl_cffi and trafilatura rise to 0.15 and 2.0, the
  versions installed already.
- **`--mapping-out`, `--report` and `--manifest` no longer replace a file.**
  Given the path of a database, they left a CSV in its place. A file already
  there is now refused before any work, as `--sheet` does: a run done again
  needs a new name.
- **`land addurl --path` no longer prints a line that is no address.** Given
  another file than the one meant, it printed what it held, keys included. The
  line is named by its number.

### Fixed — shortened addresses, video channels and the notice of X

- **A page at a shortened address takes the address it leads to.** A link
  through t.co, bit.ly, youtu.be or another known shortener made a page
  of the shortener, grouped under its domain. The crawl now asks the
  shortener where it leads, without following it, and the page takes that
  address, the short one kept in `original_url`; when the land already
  holds the destination, the page is merged into it with its links. A
  page coded, corrected, to review or assigned, a destination in the
  trash and a shortener that does not answer leave the page as it was.
  youtu.be is rewritten into the address of the video, with no request.
- **A video takes its channel from its page.** The address of a YouTube
  video does not name its channel: the crawl reads it in the page fetched
  (`itemprop="author"`), as `heuristic update --html` does, for every
  platform of the heuristics table whose address names no author.
  `land redomain` and `heuristic update` keep a domain found so. The
  consent screen Google or Yahoo shows a client in Europe instead of the
  page gives no domain.
- **`heuristic update --fetch-missing` asks YouTube's oEmbed, not its
  pages.** Reading the pages of the videos left drew refusals (429) after a
  few hundred. The catch-up now asks `youtube.com/oembed` for each, whose
  answer names the channel in a few bytes, and reports the count of
  channels read, refusals, answers without author and errors.
- **The notice of X is not the text of a page.** X answers a client
  without JavaScript with a notice instead of the post. The crawl keeps no
  text of such a page, and takes away the text stored before.
- **The footer of YouTube is not the text of a video.** When the footer of
  the site is all that is read of a video page, the crawl keeps no text and no
  language. The title, the description and the keywords of the page stay,
  the relevance is counted on the title, and `land readable` leaves the page
  alone. Pages collected before are not recalculated.
- **`land unshorten --name LAND`** applies both to the pages already
  stored: shortened addresses followed, notices of X taken away. Its dry
  run counts them without a request.

### Fixed — the publication date of a crawled page

- **`land crawl` writes `expression.published_at`.** The crawl kept the
  title, the language and the text of a page and dropped its date: only a
  dated search result or `land readable` ever filled the column. The date
  is the one the page declares (metadata, structured data, address, dated
  markup); the earlier of it and the date already stored is kept. A page
  that declares none stays empty: the extensive search of Trafilatura,
  which takes a year met in the page for a date, and the times met in its
  scripts, such as the version of the site, are not used, in
  `land readable` either. Pages crawled before keep their empty date until
  they are fetched again.

### Fixed — the address of a media keeps its case

- **The crawl stored every media address in lowercase.** The path of an
  address is case-sensitive: many sites answered 404 to it, so the image
  could be neither shown nor analysed. The address is stored as the page
  gives it. A row stored in lowercase takes its address back when its page
  is crawled again or by `land consolidate`, from the stored text and
  without a fetch; it keeps its number and its measures.

### Changed — the media of a page are those of its text

- **The crawl no longer opens a relevant page in a headless browser to
  collect its images.** That second harvest stored everything the page
  showed: menus, logos, advertisements, thumbnails of other articles. A
  media is now recorded only when the extracted text quotes it, as
  `land readable` and `land consolidate` already did. `extract_dynamic_medias`
  and the setting `dynamic_media_extraction` are gone; a `settings.py` that
  still carries it is read without effect. Chromium stays the last resort of
  the fetch. The media stored before are left in the base.

### Migration 018 — phase C schema (action required)

- **Run `db migrate` once, after a backup.** Migration 018 is additive: no
  column is dropped, renamed or retyped, and no existing table is rebuilt.
  It adds nine columns to `taggedcontent` (author, dates, revision, text
  revision, anchor), `tag.definition`, five columns to `searchquery`
  (crawl depth and date, date window, providers asked for), seven tables
  (`expressionstate`, `landstate`, `expressiontext`, `expressionquery`,
  `journal`, `removedexpression`, `removedlink`), two indexes on
  `expression`, a full text table `expression_fts` (title, standfirst and
  text; whole words, accents ignored, `word*` for truncation) and the
  triggers that keep it and two revision counters up to date for every
  writer. It rebuilds the full text index from the existing pages and runs
  `ANALYZE`: about a minute for 100 000 pages. Search results already tied
  to a page by the search log become its provenance, at depth 0; nothing
  else is inferred. `db setup` builds the same schema.
- **`db reindex` rebuilds the full text index.** It recreates
  `expression_fts` and its triggers when they are missing, rebuilds the
  index from the pages, checks it against them (`integrity-check`) and
  prints the count; exit `0` when the check fails. MyWebAPI names it when
  its search finds the index absent or unreadable.
- **SQLite with FTS5 is required.** Check an interpreter with
  `python -c "import sqlite3; sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE t USING fts5(x)')"`:
  no output means FTS5 is there. The suite ran with SQLite 3.47.1, and
  with 3.55.0, the version of the image.
- **No way back but the backup.** Code of an earlier version runs on a
  migrated base with a warning about the unknown version, and without the
  protections below. To go back, restore the backup made before the
  migration; what was written since is lost.
- **Tools that write the file without foreign keys** (mwiR, the sqlite3
  shell) leave the 018 rows of the pages or lands they delete. `db migrate`
  then prints `[migrate] Warning: rows of migration 018 point at a deleted
  page, land or query (<table> <n>, ...)` and still succeeds. After 018,
  write through the engine or the API only. The migration itself leaves
  out the search log rows whose page or query is gone, and says how many:
  `provenance: N log row(s) skipped, their page or query no longer exists`.
- **Writers of `expression` must use UPDATE**, never `INSERT OR REPLACE`:
  the replace deletes the row without the trigger that keeps the full text
  index in step, and the index is then damaged.

### Changed — the image builds SQLite 3.55.0

- **Debian 12 stays on 3.40.1**, which can corrupt a WAL database when two
  connections write or checkpoint at the same instant (fixed in 3.51.3). The
  image compiles the official source, checked against its SHA3-256, with the
  options of Debian; the build stops if Python loads another version, and
  `make image-check` reads it again. The file format does not change. An
  installation without Docker keeps the SQLite of its Python.

### Changed — pseudolink exports: `--minrel` applies to both ends (a network changes)

- `pseudolinks`, `pseudolinkspage` and `pseudolinksdomain` tested the
  relevance of the first page of a pair only. Which page comes first depends
  on the paragraph ids, so the same pair was kept or dropped according to the
  order of collection. Both pages must now reach `--minrel`.
- **A network exported earlier with `--minrel` above `0` may hold pairs that
  this version leaves out.** Export it again before comparing.

### Removed — the link reference set shipped with the code

- **`benchmarks/body_links/`, its two build scripts and `make bench-cache`,
  `bench-links`, `bench-determinism` are gone.** To measure the extraction, use
  `land linkreference` and `land linkbench` on a study of your own land.
- `python -m mwi.benchmark_body_links` now requires `--corpus`, `--gold` and
  `--out-dir`; `MWI_BENCH_DB` and `MWI_BENCH_GOLD` are no longer read.

### Changed — similarities: `--maxpairs` keeps the best pairs

- `embedding similarity` stopped at the first `--maxpairs` pairs met, in page
  order: the first pages of the land filled the cap. `cosine_lsh` now keeps
  the identical paragraphs, then the highest scores; `nli` keeps the closest
  pairs found by the recall step. At equal scores the lowest paragraph ids
  win, so two runs store the same pairs.
- The pairs kept stay in memory until the end of a capped run. Without
  `--maxpairs`, nothing changes.

### Changed — an unknown `--linkprofile` is refused

- `land export` fell back to the default profile after one line of text, and
  wrote a network of another kind than the one asked. It now prints the known
  profiles, writes nothing and exits `1`.

### Changed — the relevance gate reads the first 1,000 words of a page

- Every call of the OpenRouter gate (`land crawl`, `land readable`,
  `land consolidate`, `land llm validate`) sends the first 1,000 words of the
  page, where it sent its first 12,000 characters. The characters stay a second
  bound. `MWI_OPENROUTER_MAX_WORDS` (`openrouter_readable_max_words`) sets the
  number of words, `0` for none; a `settings.py` without it gets 1,000.
- **A verdict may differ from one given on a longer excerpt.** The verdicts
  stored are left as they are.
- `land crawl` says what its gate did, with `--llm=true` or as soon as it was
  asked: `[crawl] llm calls=… yes=… no=… unreadable=… errors=…
  budget_skipped=… prompt_tokens=… completion_tokens=…`. `budget_skipped`
  counts the pages fetched without a verdict beyond the cap of the run.

### Added — `land crawl --retry-before`: a long retry cut into runs

- **The gap.** `--retry-status` selects the pages by their code alone, in the
  order of their number. A page that fails again keeps its code: a second run
  under the same `--limit` read the same first pages, never the next ones.
- **The change.** `--retry-before <ISO date>`, with `--retry-status` only,
  leaves out the pages fetched since that date. Runs chained under one date
  retry each page once, then select nothing. Without it, nothing changes.

### Added — `land medianalyse` takes the images asked for, and no others

- **Images only.** Sounds and videos are left out of `land medianalyse` and
  `land reanalyze`, where each counted as a failure, and of the counts of
  `land preview_deletion` and `land media_stats`.
- **`--missing`** takes the images never analyzed or whose analysis failed,
  **`--limit N`** so many at most, **`--path FILE`** those of a file of
  numbers, one per line. Every option narrows the others. Never analyzed
  first, then the failed, the one tried longest ago first: batches go through
  the whole land, dead addresses included.
- The images are chosen once, at the start; no reading stays open during the
  downloads. `Image progress: 12/1000 images` follows the analysis, in a
  thousand lines at most.
- Tests: `tests/test_79_image_analysis_selection.py`.

### Added — remove a long list of pages, empty the trash

- **`land remove --path FILE --expect N`** removes the pages a file names, by
  short transactions: the other writers are served in between, a stop keeps
  what was done. Pages coded, corrected, to review or assigned are spared;
  with `--maxrel`, so are those scored above it since. `--ids` keeps its all
  or nothing rule.
- **`land purge --all --expect N`** purges every archive of the land, expired
  or not; the addresses stay excluded. `--vacuum` then compacts the file, once
  the free space was checked, and prints its size before and after. The links
  that wait for an address are searched by each of their ends: with one
  condition for both, SQLite read every waiting link of the land for each
  archive, and 65 000 archives took hours instead of two minutes.

### Added — `settings show` tells the archive.org fallback

- **`settings show`** prints `crawl_fallback_archive_org`, under the name of
  its attribute since no environment variable sets it. MyWebAPI reads it
  before asking archive.org for the copy of a page that no longer answers,
  so that one setting governs the crawl and the correction of a text.

### Added — `search delete`, a query leaves and its pages stay

- `search delete --land=X --query-id=N [--by ID --by-name NAME]` deletes a
  query of the history with its result lines. Every page it had brought
  stays, and the journal keeps where it came from: one `origin.keep` line per
  page (query text, search date, depth), one `query.remove` line for the act.
- The query is taken out of the trash archives too: SQLite gives the id of a
  deleted row to a later one, and a restored page would otherwise be tied to
  a query that never found it.

### Fixed — a text corrected during a crawl or an extraction

- `land crawl` and `land readable` open the save of a page with `BEGIN
  IMMEDIATE`: the base is held from the check of the correction mark to the
  write. A correction sent between the two used to make the page fail with
  `database is locked`; it now waits its turn. No corrected text was lost.

### Fixed — the media analysis reads its settings

- `land medianalyse` ignored `media_max_file_size`,
  `media_n_dominant_colors`, `media_download_timeout`, `media_max_retries`,
  `media_extract_colors` and `media_extract_exif`: the values of the code
  always applied. They are now read. A download is tried again on a network error only, never on an answer
  of the server.

### Fixed — the header of `land export --type=corpus`

- A title holding a quotation mark or a line break made the header of the
  file unreadable to a YAML reader, and `Date` stayed empty. Values are now
  quoted, and `Date` holds the publication date when the page has one.

### Fixed — `land restore` does not create a second copy of a page

- A page collected again under another form of its address while the first was
  in the trash (tracking parameters, trailing form) was restored beside it.
  The restoration now compares the normalized addresses and refuses, naming
  the page already there.

### Changed — the image: maintained Node, three build stages

- `mercury-parser` 2.2.1 runs on Node 24 instead of Node 18, no longer
  maintained. Compilers, headers, npm and git stay in the build stages and
  leave the image that runs.
- `docker/searxng/docker-compose.yml` names one version of SearXNG by its
  digest instead of `latest`.

### Added — exports of chosen pages and of sourced citations

- **`land export --type=selectioncsv` and `fullselectioncsv`** export the
  pages whose numbers the `--path` file gives, one per line, with the columns
  of `pagecsv` and `fullpagecsv`, whatever their relevance.
- **`tag export --type=citations`** writes each excerpt with its page, media,
  publication date, place, anchor state, coding date and coder. `--path`
  narrows it to the excerpts named.
- Both print `Selection: <n> asked, <k> exported, <m> not in the land`. A
  missing, empty or malformed file exports nothing: never the whole land.
  `--path` given to another export type is refused.

### Added — `land linkdraw` and `land linkcode`, a study of link coding

- **`land linkdraw --name LAND --limit N --sheet PATH`** freezes a seeded
  sample of the links of a land, stratified by place (in the text, in the page
  only), with its manifest: populations, exclusions and their reasons, links
  read twice, half kept for the decision, fingerprints.
- **`land linkcode --sheet PATH --expect SHA256`** codes that sample by the
  rules of `link_precode`, or by the model of the settings under a required
  `--max-calls` that covers the retries. `--dry-run TRUE` gives the number of
  calls and an estimate of the tokens.
- Both only read the base. The codes go to their own file, never to the sheet.

### Added — `land linkreference` and `land linkbench`, a bench on one's own land

- **`land linkreference --sheet PATH --expect SHA256 --codes JSON --reference PATH`**
  freezes the settled codes of a link study in one file: the links with their
  code, stratum and half, the stored HTML of their pages, the addresses of the
  closed network. An existing file is refused. Links left undetermined, and those
  whose page moved or lost its HTML, are counted out with their reason.
- **`land linkbench --reference PATH --expect SHA256 --partition tuning|decision`**
  replays one extraction (`--variant`, `--profile`) on one half of that file,
  offline, with the functions of the body link bench: counts, precision and
  recall per stratum, then weighted with their interval. An undefined rate is
  null, and a stratum without a link in that half makes the weighted rates null.

### Added — `settings check`, one request to one provider

- **`settings check --providers NAME`** asks one provider one question through
  the address, key and model of the treatments: `openrouter`, `seorank`,
  `searxng`, `brave`, `serper`, `serpapi` or `tavily`. One request, 10 seconds,
  no retry, no database opened. The request may be billed: at most 16 tokens of
  answer, one page, or one search.
- The last line, `Report: {json}`, names the outcome: `ok`, `not_configured`,
  `key_refused` (401, 403), `limit_reached` (402, 429), `timeout`, `unreachable`
  or `unexpected_answer`. It never holds a key, an address, the text of an
  exception or the body of an answer. `search check` and `settings show` still
  ask nobody.

### Added — `land resolution`, what stored HTML adds to a domain

- **`land resolution --name LAND [--limit N] [--report PATH]`** counts, platform
  by platform, the pages whose domain the stored HTML would name better than
  the address does. It writes nothing. Every page of a listed platform is in the
  denominator, with or without HTML: a platform without HTML keeps its line, and
  its rate is unknown, not zero. Two rates are given, over the pages read and over
  all the pages. Samples carry an address without its query and no text.
  `--limit` bounds the pages whose HTML is read, not those counted.

### Added — `land redomain`, domains recomputed from addresses

- **`land redomain --name LAND --dry-run TRUE`** lists the pages whose stored
  domain is not the one their address gives, with the former and the new one, and
  prints the fingerprint of the plan. `--expect FINGERPRINT` applies that plan and
  no other: a page added, gone or changed since refuses the whole run.
- Pages are written by batches of 500, each with its line in `journal`. A run cut
  between two batches resumes with the same `--expect`. Only `expression.domain_id`
  changes: texts, excerpts, paragraphs and links are not touched.
- A domain read in the stored HTML (`heuristic update --html`) is kept. An address
  without host is left as it is and counted.

### Added — `land malformed`, addresses cut by a bad link

- **`land malformed --name LAND --dry-run TRUE`** lists the pages whose address
  holds `)(`, `](`, `)[` or `javascript:`, or more opening than closing
  parentheses, each with one reason: read, protected, seed, cited or unused.
  `--expect FINGERPRINT` sends the unused ones to the trash (`land restore`).
- Links are never deleted. A page still cited stays; `land consolidate` rebuilds
  the links of the pages that cite it.

### Fixed — `land export --type=corpus` takes a page without title or text

- A page without title or without text stopped the export with a `TypeError`,
  so `--minrel=0` failed on a land being collected. The page is now written
  with its metadata alone. An absent standfirst was written as the word
  `None`: it is now empty.

### Added — search provenance and dated queries in the history

- **`search run`** writes the providers asked for in
  `searchquery.providers_requested` (lower case, joined by `+`; every
  configured provider when `--providers` is omitted), sets `created_at` at
  the launch instead of the end of the search, and ties each stored result
  to its query by one `expressionquery` row (depth 0), in the transaction
  of its `searchresultlog` row. Until now no query run after migration 018
  had a provenance row. It prints two lines more:
  `[search run] query id=<n>` after the write, and
  `[search run] <K> refused (removed from this land or not crawlable).`
  after the summary line; the existing lines and the exit code are
  unchanged.
- **`land urlist`** enters the history as one query, however many date
  windows it is cut into: one `searchquery` row (`strategy = urlist`,
  `providers_requested = serpapi:<engine>`, `date_from` and `date_to` of the
  whole period, `num_requested = 0`, `num_collected`, `usage_report` with the
  SerpAPI pages served, the errors, the last error status and the windows
  asked, done and failed, `completed_at` only when every window ended without
  error), one `searchresultlog` row per stored URL with the best rank SerpAPI
  returned, and one `expressionquery` row. The row is completed window after
  window, so an interruption only costs the window under way. The command
  prints `[urlist] query id=<n>` once; its exit codes are unchanged.
- Neither route adds a term to the dictionary.
- `expressionquery.found_at` is written in naive UTC, as every column of
  migration 018; the older columns (`created_at`, `completed_at`) stay in
  local time.
- Tests: `tests/test_68_search_provenance.py`.

### Fixed — search check finds the SerpAPI key that land urlist finds

- **The defect.** `land urlist` looked for the SerpAPI key in four
  sources, the last one `MWI_SERPAPI_API_KEY`; the SerpAPI provider, hence
  `search check`, ignored that variable. A base configured by it alone was
  told SerpAPI is not configured, while `land urlist` ran.
- **The fix.** One lookup, same order: the provider reads
  `MWI_SERPAPI_API_KEY` as its last source, and `land urlist` calls it.
- Tests: `tests/test_68_search_provenance.py::TestSerpApiKeyFromMwiVariable`.

### Fixed — land urlist counts an URL already known under its normalized form

- **The defect.** `land urlist` looked for a result in the land under its
  raw link. A page the land held under the normalized form of that link
  (trackers removed, for instance) was not found: `add_expression` returned
  it, and the command counted it `+new`.
- **The fix.** Existence is read on `normalize_url(link)`, as `land addurl`
  does: such a page counts as skipped. A page stored in the past under a
  link that was never normalized is no longer found by its raw form;
  `land normalize` merges those.
- Tests: `tests/test_68_search_provenance.py::TestUrlistTrace::test_url_known_under_its_normalized_form_is_skipped`.

### Added — crawl one search query to a target depth

- **`land crawl --query-id N [--max-depth D]`** reads the pages of one
  search query of the land only: its results (`expressionquery.depth = 0`),
  then the pages reached from them over the links stored in the land, level
  by level down to `D` (0 to 3), in one run. Without `--max-depth`, the
  depth of the last crawl of the query applies, else 1. `--depth` in its
  place reads one depth from the query alone, 0 to 3, so that the depths are
  crawled one after the other; `searchquery.crawled_at` is then set only when
  no page is left above that depth either. Both options together,
  `--max-depth` without `--query-id`, a depth outside 0 to 3 and a query
  absent from the land are refused before any write (controller code 0,
  exit 1).
- **Provenance by closure.** The pages a query reaches get one
  `expressionquery` row each, at the smallest depth from the query and the
  earliest date (`ON CONFLICT … DO UPDATE SET depth = min(…), found_at =
  min(…)`), computed at launch and after each level; no row is deleted. A
  page already fetched by the corpus or another query is tied without a new
  fetch; a page shared by two queries counts in both. The links of a page
  are followed while its depth from the query is below `D`, whatever its
  `expression.depth`; a page outside the query is never read. A crawl of the
  whole land extends, at its end, every query already crawled down to its
  `crawl_depth`.
- **Pages read at the last level.** A page read at the last level of a
  query crawl stores no outgoing link, and one read again there keeps the
  links it had. A deeper query crawl that reaches it above its last level,
  already fetched, relevant and without links, rebuilds them from its
  stored text with `land consolidate` (new `only` argument of
  `consolidate_land`), without a fetch, before the closure of the next
  level, and prints `[crawl] query id=<n> depth <d>/<D>: <k> page(s)
  relinked from their stored text`.
- **State of a query.** `searchquery.crawl_depth = D` and `crawled_at` NULL
  at launch; `crawled_at` (naive UTC) at the end only when no page of the
  query is left to fetch down to `D`.
- **Lines.** `[crawl] query id=<n> depth <d>/<D>: <k> page(s) to fetch` per
  level and `[crawl] query id=<n> queue: <r> page(s) left` at the end; the
  batch marker carries the depth from the query; the summary line and the
  exit codes are unchanged. Every crawl prints
  `[crawl] <n> link(s) to removed addresses` after its summary when a link
  towards an address removed from the land or excluded was refused.
- Tests: `tests/test_69_query_crawl.py`.

### Fixed — a page protected during its fetch keeps its links and media

- **The defect.** The crawl deleted the outgoing links of a page and wrote
  the links and media rows of its new text before the save, which checks
  that the page was not coded, corrected, marked or assigned meanwhile. Such
  a page kept its text but lost its links, and got those of a text it did
  not keep.
- **The fix.** The media rows, the removal of the old links and the new
  links are written in the transaction of the save, after the check. A lock
  met on the media rows still costs those rows alone, now reported after the
  extraction line.
- Tests: `tests/test_69_query_crawl.py::TestProtection`.

### Fixed — a page marked before its first fetch is fetched

- **The defect.** The crawl left out every protected page, including one
  marked to review or assigned before it was ever fetched: it had no text to
  keep and was never collected while the mark stayed.
- **The fix.** The crawl leaves out the protected pages that hold a text;
  the others are fetched and keep their marks. The trash and
  `land normalize` keep the protection as it was; `land readable` follows
  the crawl (see below).
- Tests: `tests/test_69_query_crawl.py::TestProtection`.

### Added — the archive.org fallback of the crawl can be turned off

- **`crawl_fallback_archive_org`** (settings, `True` by default: nothing
  changes). Set to `False`, the fetch cascade no longer asks archive.org
  for a snapshot of a page that did not answer 200 HTML: every request of a
  crawl stays on the host of its page, as a closed network or a local test
  bench requires.
- Tests: `tests/test_10_fetcher.py::TestDefaultChainArchiveOrgSetting`.

### Added — consolidate the pages named: `land consolidate --ids`

- **`land consolidate --name L --ids 12,40,41`** recomputes these pages
  only (relevance, links, media), under the same rules as without `--ids`,
  with the same lines and the same summary; `relevance_stale` goes back to
  0 for each page scored on its stored text. The list is read as the trash
  reads its own (numbers separated by commas, duplicates dropped), 1 to 500
  pages. Refused before any write (controller code 0, exit 1): an empty or
  unreadable list, more than 500 pages, a number that is not a page of the
  land, and `--minrel`, which filters on a relevance that may be stale.
- Consolidation, with or without `--ids`, never writes `readable`.
- Tests: `tests/test_70_text_pipelines.py::TestConsolidateIds`.

### Changed — `land readable --merge` takes three names, no other

- **The defect.** An unknown strategy fell back on `smart_merge` in
  silence, while the run printed the name given.
- **The fix.** `smart_merge`, `mercury_priority` and `preserve_existing`
  are accepted; any other name is refused before any work (controller code
  0, exit 1), and `run_readable_pipeline` raises `ValueError` for it.
- The README no longer calls `preserve_existing` free of loss: like the
  two others, it rebuilds the links of the page from its final text and
  removes the media that text no longer cites.
- Tests: `tests/test_70_text_pipelines.py::TestMergeClosed`.

### Added — `land readable` counts its extraction failures

- A page for which no text is obtained (an extraction failure, or an
  extraction that answers an empty text and leaves the page without one) is
  marked read and counted in `processed`, as before. When there are any, a
  line is added after the
  summary: `[readable] <n> extraction failure(s)`. The existing lines do
  not change.
- Tests: `tests/test_70_text_pipelines.py::TestExtractionFailures`.

### Fixed — an error answer of Mercury is an extraction failure

- **The defect.** For a page it cannot read (a 404, any refused status),
  `mercury-parser` exits 0 and prints `{"error": true, "message": ...}`.
  `land readable` took that answer for a page without a text: the page was
  marked read, counted `Skipped (no changes)` and not as an extraction
  failure, and the Wayback lookup was never tried for it. Found by the
  bench of the platform (C4e), on a page answering 404.
- **The fix.** That answer is a failure carrying Mercury's message, not
  retried (the same page gives the same answer): it follows the failure
  path, the Wayback lookup when `crawl_fallback_archive_org` allows it,
  then the line `[readable] <n> extraction failure(s)`.
- Tests: `tests/test_70_text_pipelines.py::TestMercuryErrorAnswer`.

### Fixed — `land readable` extracts a page marked before any text

- **The defect.** `land readable` left out every protected page, including
  one marked to review or assigned before it had any text: it had nothing
  to keep and was never extracted while the mark stayed.
- **The fix.** The rule of the crawl: the selection and the write guard
  leave out the protected pages that hold a text; the others are extracted
  and keep their marks. A protected page with a text is never rewritten,
  whatever the strategy, including when it becomes protected during the run.
- Tests: `tests/test_70_text_pipelines.py::TestMarkedWithoutText`.

### Fixed — the mapping of `land normalize` holds what was done

- **The defect.** In a real run, a row of `--mapping-out` was emitted
  before its rename or merge: one that failed, or a merge refused because
  the duplicate became protected since the scan, stayed in the file.
- **The fix.** A row is written after its operation succeeded, and the file
  no longer waits for the end of the run: its header is written before the
  first operation and each row is flushed as soon as it is written, so a run
  stopped by an uncaught error or a signal keeps the rows of the merges it
  made. A winner whose promotion failed keeps its variant address: the
  merges into it are skipped and counted in `Skipped`, not mapped. The
  format (four columns) does not change; a simulation still maps its plan.
- Tests: `tests/test_70_text_pipelines.py::TestMappingAfterSuccess`.

### Fixed — a removed address does not come back under another form

- **The defect.** An address coming in is normalized, then was compared
  with the address kept in the trash as it was stored. Once the rules had
  changed (`url_normalization`), a page removed as
  `http://www.example.org/old/` came back as `https://example.org/old`,
  and even under the very address removed.
- **The fix.** The address of the trash is compared on its form under the
  current rules, for every route that adds a page (`land addurl`, search,
  crawl, readable) and after a purge too. Another land is not concerned,
  and a restoration lifts the refusal. A page the land already holds is
  still returned when a duplicate of it was removed. The links refused this
  way are counted by the crawl, and `land addurl` names the reason.
- Each row of the trash is normalized once per process and set of rules.
- `land restore` refuses an entry, its archive kept, when its page came back
  since the removal under the form the current rules give its address:
  `Refused #7: the address is already in the land, as <url>`. Remove that
  page first to take the archive instead. A page that was in the land before
  the removal does not refuse: the removal of a duplicate stays reversible.
- Tests: `tests/test_65_trash.py::TestVariantOfARemovedAddress`.

### Fixed — `land normalize` gives no page an address of the trash

- **The defect.** A rename did not read `removedexpression`: a page could
  take an address removed from the land or excluded from it, whose
  restoration was then refused.
- **The fix.** A rename towards such an address is refused, and so is a
  promotion with the merges of its group into the winner; the trash is read
  again in the transaction of each rename. Its addresses are compared in
  their normalized form, since the trash keeps the raw address of the page
  removed. A line is added after the
  summary, in a simulation as in a real run:
  `[normalize] <n> rename(s) refused (address in the trash)`; `--verbose`
  prints `REFUSE <url>` for each. The return code does not change.
- Tests: `tests/test_70_text_pipelines.py::TestTrash`.

### Changed — `crawl_fallback_archive_org` covers `land readable`

- Set to `False`, the setting also turns off the Wayback lookup that
  `land readable` makes after a Mercury failure: no request leaves for
  archive.org from the extraction either.
- Tests: `tests/test_70_text_pipelines.py::TestWaybackSetting`.

### Added — `land crawl --llm`: a collection without the paid judge

- **The defect.** The crawl called the OpenRouter gate on every page fetched
  as soon as the settings enabled it, without any option per run: a
  collection was a paid run, up to `openrouter_max_calls_per_run` calls.
- **The change.** `land crawl` reads `--llm`: `false` never calls the gate
  for this run, whatever the settings (line `OpenRouter gate: off for this
  run (--llm=false)`); absent or `true`, the settings decide, as before.
  The default of `--llm` is now absent (it was `false`): `land readable`
  and `land consolidate` read absent as `false`, unchanged.
- Tests: `tests/test_71_enrichments.py::TestCrawlLlmFlag`.

### Changed — `--issuecrawl` takes a value

- `--issuecrawl` (or `--issuecrawl=TRUE`) forces the controversy-analysis
  prompt, as before; `--issuecrawl=FALSE` now forces the standard prompt,
  even when `openrouter_issue_mode` is on; absent, the setting decides. Any
  other value is a usage error (exit 2). For `land crawl`, `land readable`,
  `land consolidate` and `land llm validate`; the summary of `land llm
  validate` prints `issuecrawl=True` only for the controversy prompt forced.
- Tests: `tests/test_71_enrichments.py::TestIssueCrawlValue`.

### Changed — `land llm validate` under an explicit budget

- **Stop at the run cap.** At the first page `openrouter_max_calls_per_run`
  refuses, the run stops with one line (`OpenRouter budget reached for this
  run (openrouter_max_calls_per_run=N): K page(s) left without a call`)
  instead of one line per page left. `--limit` stays the budget of the run:
  the pages sent, one call each, without retry.
- **One line added after the summary**, which does not change:
  `[llm validate] calls=<n> yes=<o> no=<x> unreadable=<u> errors=<e>
  budget_skipped=<b> prompt_tokens=<p> completion_tokens=<c>` (tokens as
  the service reported them for this run).
- **Exit code.** `1` when every page sent got no verdict (a failed call or
  an unreadable answer); nothing to validate stays a success.
- **`--dry-run` is refused** before any call (`--dry-run is not supported
  by this verb`, exit 1), whatever its value but `FALSE` (`--dry-run=yes`
  included): it used to be ignored, and the run was real.
- Tests: `tests/test_71_enrichments.py::TestLlmValidate`,
  `tests/test_59_output_contract.py::TestAddedLines`.

### Changed — `land seorank` stops on a refused key or a service down

- A `401`, `402` or `403` is no longer retried. After 5 pages in a row
  without data, the run stops with `[seorank] stopped after 5 consecutive
  failures`, before the statistics, which do not change.
- **Exit code.** `1` when every page processed failed; nothing selected
  stays a success. `--dry-run` is refused (`--dry-run is not supported by
  this verb`, exit 1), whatever its value but `FALSE`.
- `seorank_max_retries` and `seorank_retry_backoff` are in
  `settings-example.py`, with the defaults the code already applied.
- Tests: `tests/test_71_enrichments.py::TestSeorank`.

### Fixed — the SEO Rank key no longer reaches the output

- **The defect.** The key travels in the path of the address called; a
  network error or a timeout printed the exception, whose text holds that
  address, and the key with it.
- **The fix.** The messages print the type of the exception and the page;
  the key is replaced by `***` wherever it could appear (the page address,
  the preview of an undecodable body).
- Tests: `tests/test_71_enrichments.py::TestSeorankKey`.

### Added — the address of OpenRouter is a setting

- `openrouter_base_url` (`MWI_OPENROUTER_BASE_URL`, default
  `https://openrouter.ai/api/v1`), read by every call of the gate, the
  synchronous and the asynchronous one; `settings show` prints it. Absent
  or empty, the address used until now.
- Tests: `tests/test_71_enrichments.py::TestOpenRouterBaseUrl`.

### Fixed — the test suite cannot reach a paid service

- A guard of `tests/conftest.py` refuses every `requests` call to a host
  outside the loopback (`localhost`, `127.0.0.0/8`, `::1`) and fails the
  test that tried, even when the code under test swallowed the error; the
  tests marked for a real service are exempt. It found
  `tests/legacy/test_cli_commands.py::test_land_llm_validate_cli`, which
  reached openrouter.ai (its fake was set on a name the verb does not call)
  and checked nothing: it now replaces the transport and checks the
  verdicts.
- Tests: `tests/test_71_enrichments.py::TestNetworkGuard`.

### Added — trash of a land: `land remove`, `land restore`, `land purge`

- **`land remove --name L --ids 3,8 --expect FINGERPRINT`** archives pages
  with every row that depends on them (excerpts with a snapshot of their
  tag, paragraphs and embeddings, media, state, text record, provenance;
  search logs lose their key), then deletes them, all or nothing. Links to
  pages still present wait in `removedlink`, by address. The fingerprint
  (one line `id|url|excerpts|paragraphs|media|links` per page, SHA-256,
  16 hex characters) is the one of the preview: a page changed since then
  refuses the whole removal. A base without the cascades, or with a key to
  a page outside the archive, is refused before anything is written.
- **`land restore --name L --ids 7`** puts trash entries back, each on its
  own: numbers taken meanwhile are renumbered and their references
  rewritten, undecodable text comes back byte for byte, and every waiting
  link whose two ends are present is put back. An entry is refused, its
  archive kept, when it expired, when its address is in the land again,
  when a tag of its excerpts is gone or renamed, or when a column it holds
  no longer exists. Exit `0` when no entry came back.
- **`land purge --name L [--ids 7]`** empties the expired archives, or the
  named ones at once. The row stays and keeps the address out of the land.
- Retention: `trash_retention_days` (30, `MWI_TRASH_RETENTION_DAYS`); dates
  in UTC. `--by` and `--by-name` name who acted, in the trash and in the
  `journal` (origin `cli`, never the text).

### Changed — `domain crawl` keeps the texts corrected by hand

- `domain crawl` cleared the title, description and keywords of each domain
  it read again (a domain never read, or one selected by `--http`). MyWebAPI
  now lets a user correct these texts and records each correction in
  `journal` (entity `domain`, action `update`, detail keyed by field). The
  crawl keeps a corrected field, cleared ones included, and fills the others;
  `http_status` and `fetched_at` are recorded as before. A correction made
  while the page is being fetched is kept too.
- A base older than migration 018 has no journal: nothing changes there.
- Tests: `tests/test_27_sprint_fixes.py`.

### Added — settings show

- **`settings show`** prints one JSON line,
  `{"values": {...}, "secrets": {...}, "absent": [...]}`, for a fixed list
  of settings named by their environment variable (`mwi/settings_view.py`,
  `NAMES`): the value `settings.py` read for a non-secret (`true`/`false`,
  a number as text, an address without its `user:password@`), only whether
  an API key is set, never the key nor any part of it, and the names whose
  attribute `settings.py` does not define. The names the search providers
  and `land urlist` read in the environment before `settings.py`
  (`SEARXNG_BASE_URL`, `BRAVE_API_KEY`, `SERPER_API_KEY`, `SERPAPI_API_KEY`,
  `TAVILY_API_KEY`, `MWI_SERPAPI_API_KEY`; `ENV_FIRST`) are read in the same
  order, so a key set in the environment is reported as present even when
  `settings.py` does not define it. MyWebAPI runs it with the
  environment a job would receive, to tell whether a setting reaches the
  engine.
- Like `search check`, it skips the schema level check, opens no database
  and makes no network call. Exit `0`.
- `mywi.py --help` lists `settings` among the objects.

### Fixed — split_arg, addterm without terms

- **The defect.** `core.split_arg` filtered the empty pieces before it
  stripped them: `--terms="climate, "` added a term `""` whose empty lemma
  matched every word boundary, and inflated every relevance of the land at
  the next recomputation; `"a, ,b"` did the same. `land addterm` with no
  term at all (`--terms=""`) still recomputed the relevance of the whole
  land.
- **The fix.** Each piece is stripped, then the blank ones are dropped
  (`"climate, "` gives `climate`). `land addterm` without any term left
  prints `No term given — nothing to do`, recomputes nothing and exits `0`.
  An empty term already in a dictionary stays there: remove it by hand
  before the next recomputation.
- Tests: `tests/test_67_land_feed.py`.

### Changed — addurl reports created, present and refused URLs

- `land addurl` printed `Added URL: <url> to land <L>` and counted in
  `N URLs created in land <L>` an address the land already held. Each
  non-blank URL given now gets one line: `Added URL: <url> to land <L>` for
  a creation only, `Already in land: <url>` for an address the land holds
  after normalization (before the call, or given twice in it), `Refused
  URL: <url> (removed from this land)` or `Refused URL: <url> (not
  crawlable)`. `N URLs created in land <L>` counts the creations only and
  is followed by `M URLs already in land <L>, K refused`.
- The exit code does not change: `1` when URLs are given and every one is
  refused, `0` otherwise, a run of URLs all already in the land included.
- A URL holding a comma is cut by `--urls`; give it in a file with
  `--path`, one URL per line, where it stays whole (README, `land addurl`).
- Tests: `tests/test_67_land_feed.py`.

### Changed — land_relevance reads by pages of ids

- `core.land_relevance` (`land addterm`, `land relemm`) iterated one SELECT
  of the land's readable pages while it wrote their scores. On a land of
  several pages, a commit from another connection during the pass made the
  next write fail at once with `database is locked`, the busy timeout
  aside. It now reads pages of 500 ids (`id > last_id ORDER BY id`, each
  page read in full before its first write), as `land consolidate` does.
  The printed lines do not change. The announced count is read before the
  pass: a page given a text meanwhile is scored only if its id is above
  the page being written.
- Tests: `tests/test_67_land_feed.py::test_land_relevance_survives_a_commit_between_two_pages`.

### Changed — relevance counts each distinct lemma once (scores change)

- `core.expression_relevance` summed the hits of every dictionary word.
  `land addterm` and `land relemm` store a term once per land language, and
  two cases of one term ("climat", "Climat") are two words: when they share
  a lemma, each hit of that lemma counted twice or more. A page titled
  "Le climat change", with "climat" three times in its text, scored 13 in a
  `fr` land and 26 in a `fr,en` land with the same term. Each distinct
  lemma now counts once: 13 in both.
- **Scores change** at the next computation of a land where two dictionary
  words share a lemma: every multilingual land, and any land holding two
  cases of one term. A score already stored stays as it is until
  `land addterm`, `land relemm`, `land consolidate`, `land readable` or
  `land crawl` recomputes it. A `--minrel` threshold chosen on the old
  scores may need lowering; run `land relemm` on a land before producing
  figures from its scores.
- Tests: `tests/test_26_multilang.py::TestExpressionRelevance`
  (`test_a_lemma_shared_by_two_languages_counts_once`,
  `test_two_cases_of_one_term_count_once`,
  `test_distinct_lemmas_still_each_count`).

### BREAKING — protected pages (migration 018)

A page is protected when it is coded (it carries a tagged excerpt),
corrected, marked to review or assigned. One predicate,
`model.protected()`, decides it, and no treatment rewrites or deletes
such a page any more. It is read again when a page is written: a page
protected after a crawl or `land readable` selected it keeps its text:

- **`land delete --maxrel` keeps protected pages.** They used to be
  deleted with their excerpts by the cascade. The announcement changes:
  `N crawled expression(s) with relevance < M in land "L", K protected
  page(s) kept` (it counted `and K tagged content(s)` deleted).
- **`land crawl` skips protected pages**, with `--http` and
  `--retry-status` too, and prints `N protected page(s) skipped (coded,
  corrected, to review or assigned)` when there are any. A crawl with
  `--http=200` no longer replaces the text of a coded page.
- **`land readable` no longer selects a protected page**, and counts as
  skipped a page protected since its selection.
- **`land consolidate` and the relevance recount** mark the relevance of a
  corrected page fresh only if the text they scored is still the page's.
- **`land normalize` keeps every protected duplicate**, no longer only a
  duplicate with excerpts; the line `Merges skipped (annotated duplicate)`
  counts them all. A merged duplicate hands its search provenance to the
  canonical page (smallest depth, earliest date). A protected canonical
  page is not filled with the duplicate's text.
- **`land delete --prune-orphans` spares a protected orphan.**
- **Deleting a whole land** still deletes everything; its announcement adds
  `of which N protected, N tagged content(s), N assigned page(s), N page(s)
  in the trash` when one of those counts is not zero.
- **An address removed from a land is not added to it again** by search,
  import, link or normalization (`removedexpression`, filled by the
  removal verbs to come).

### Action required — Docker installations

- **The SearXNG instance no longer starts without its key.**
  `docker/searxng/docker-compose.yml` requires the variable
  `SEARXNG_SECRET` and stops with a message naming it when it is missing;
  `docker/searxng/settings.yml` no longer carries a key. Before the next
  `docker compose up -d` in `docker/searxng/`: generate a key
  (`openssl rand -hex 32`) and write `SEARXNG_SECRET=<key>` in
  `docker/searxng/.env`, which git ignores. The key the tracked file
  carried is public: an instance that used it gets a new one this way.
  The port is now published on `127.0.0.1` only.
- **The image no longer carries the `settings.py` of the host.** The build
  context admits the code only, and the image makes its `settings.py` from
  `settings-example.py`: its values come from the environment (`.env`,
  relayed by `docker-compose.yml`). A setting that lived only in the
  `settings.py` of the host, without a variable (the heuristics,
  `parallel_connections`), is back to the value of the template in the
  container. To keep a personal `settings.py`, mount it read-only over
  `/app/settings.py`. An image built earlier still holds the `settings.py`
  of the host, with the keys written in it: remove it once the new one is
  built.
- **The container no longer runs as root.** It runs as the account `mwi`,
  uid `10001` by default (build argument `MYWI_UID`). On a Linux host, the
  data folder must be writable by that uid: give it the folder, or build
  with `--build-arg MYWI_UID=$(id -u)`.

### BREAKING — behaviour a script driving `mywi.py` will notice

- **`land normalize` no longer merges an annotated duplicate.** A duplicate
  that carries tagged excerpts (`taggedcontent` rows) was merged like any
  other and the cascade deleted its excerpts. It is now left as it is: the
  row, its links and its excerpts stay, it is absent from the
  `--mapping-out` file, and the summary gains one line,
  `Merges skipped (annotated duplicate): N`, with `--dry-run` as without.
  The exit code does not change. The scan line counts the merges that can
  run and, apart, the duplicates kept:
  `N duplicates to merge (G collision groups), M annotated duplicates kept.`
  Symptom: a second run reports the same kept duplicates again, and a
  script that expected one row per page after `land normalize` still finds
  the annotated variants.
- **Deletes that count on a missing cascade are refused.** `land normalize`,
  `land delete --maxrel` and `land delete --prune-orphans` delete
  expressions and count on `ON DELETE CASCADE` to remove their links, media,
  paragraphs and tagged excerpts. On a database file where one of those keys
  to `expression` is absent or does not cascade, the command prints one line
  that names the columns
  (`[cascade] No ON DELETE CASCADE to expression on <table.column>, ...`)
  and exits `1` without deleting anything. With `--dry-run` the line is
  printed and the simulation goes on. Deleting a whole land is not affected,
  and a database built by `db setup` has every cascade. Symptom: the three
  commands fail with that line on a database whose tables this model did not
  create (imported, or rebuilt by `CREATE TABLE AS`).
- **A database behind the code is refused.** Every command except
  `db setup`, `db migrate` and `search check` reads the migration history
  before it runs. When a migration is pending it prints one line and exits
  `1` without running:
  `[schema] <path> is behind this code: N migration(s) pending, first
  <version>. Back up the file, then run "db migrate" on it.` A file without
  a `land` table, empty or not created yet, is told to run `db setup`
  instead of ending on `no such table: land`. There is no override: a
  database kept at an older level is read with the revision that wrote it.
  Symptom: after the upgrade, every command on an existing database fails
  with that line until `db migrate` has run. This includes a database
  created by an earlier `db setup`, which recorded no history. Two more
  lines refuse a command the same way, with exit code `1`:
  `[schema] <path>: cannot read the schema level (<error>)` when SQLite
  cannot read the file, and
  `[schema] Error: unable to locate migration manager module` for every
  command subject to the check when `migrations/migrate.py` is missing.
  `db migrate` itself now refuses a database left with a hot journal
  (`<path>-journal`) and exits `1`, with the instruction to back up both
  files, then open the database once with the `sqlite3` shell, which rolls
  the journal back; it used to roll the journal back and migrate.
- **`land crawl`, `land readable`, `land consolidate` and `land normalize`
  exit `1` when a write met a lock.** A write that another writer blocked
  past the 5 s delay was counted as one more error and the command still
  exited `0`. The
  command now prints `Lock errors (database is locked): N` after its summary
  and exits `1`. The summary lines are unchanged and the rest of the land is
  processed as before. Symptom: a job reported as failed while another
  process was writing to the same database; run it again once that process
  is done. One case is not repaired by that rerun: a page whose media rows
  met the lock during `land crawl` is counted as processed, not as an
  error; it keeps its readable text, its relevance and its links, misses
  those media rows, and the next `land crawl` skips it. `land consolidate`
  writes those rows back from the readable text. A lock met while the
  dynamic media of a page are extracted leaves the page with its text,
  without those media.
- **The exit code says whether the work was done.** `land export` without
  a record and `tag export` without a row exit `1`, the file being written
  all the same. `land crawl`, `land readable`, `land consolidate`,
  `db fix_archive_domains`, `land normalize` and `land addurl` exit `1`
  when every unit they attempted failed; a partial failure still exits
  `0` with its count. `land list` without `--name` on a database without
  land exits `0`. An unknown object or verb, a missing sub-verb and a
  required argument absent exit `2`, the code of argparse, on one line of
  stderr without a traceback; they exited `1` on a traceback. A prompt
  that reads a closed stdin prints `Aborted (no input)` and exits `1`, and
  a second `land create` of the same name prints
  `Land "<name>" already exists` and exits `1`, where both ended on a
  traceback. Symptom: a chain that went on after an empty export or a
  crawl without a single page now stops there, and a pilot that retries a
  code `1` gets a `2` for an argument it built wrong. The table of the
  three codes is in the general notes of `README.md` and `README_fr.md`.
- **The three `pseudolinks*` exports write a `.csv` file**, and the
  success line of `land export` prints the path written: the file, or for
  `nodelinkcsv` and `corpus` the base followed by `_*.csv` or `_*.zip`.
  Symptom: a script that looked for a `pseudolinks*` file without
  extension, or opened the path of the success line, finds another name.
- **`tag export` prints the line of `land export`**,
  `Successfully exported <n> records to <path>`, followed by
  `Tagged content: <k> exported, <l> left out by --minrel=<m>`. It printed
  `Successfully exported <path>`, without a count, whatever it wrote.
  Symptom: a script that read the path from the old line reads it after
  `records to`.
- **Stored relevances can change at the next recalculation of a
  database.** A page that the LLM gate or the language had rejected stays
  at `0` in every computation of the relevance: `land crawl`,
  `land readable`, `land consolidate`, `land addterm` and `land relemm`.
  Such a page that one of those commands had scored again above `0` goes
  back to `0` the next time one of them scores it: `land addterm` and
  `land relemm` score every page with a readable text, `land consolidate`
  the pages it selects, `land crawl` and `land readable` the pages they
  fetch or update. A recrawl of a page that carries `validllm='non'`, the
  gate off or its answer unreadable, deletes the outgoing links of the
  page without rebuilding them, adds none of its targets to the land and
  sets no `approved_at`, as for a page the gate rejects during the run;
  `land consolidate` rebuilds those links. `land llm validate` selects
  the pages without a verdict: it no longer asks again for the pages that
  `land crawl` or `land readable --llm=true` judged with the gate on;
  `--force` adds back the `non` ones, and no option asks again for an
  `oui`. Symptom: after `land addterm`, `land relemm` or
  `land consolidate`, an export with `--minrel=1` lists fewer pages, and
  `tag export --minrel=1` leaves out the tagged content of those pages,
  and a link export made after such a recrawl misses the links of those
  pages until `land consolidate` has run, and a `land llm validate` run
  after a `land crawl` or a `land readable --llm=true` with the gate on
  examines fewer pages. Run the command on a copy of the database first
  and compare the relevances when its scores are in use.

### Fixed — `land llm validate` applies the language gate

- **The defect.** `land crawl`, `land readable --llm=true` and
  `land consolidate --llm=true` send the LLM judge no page whose detected
  language is outside the languages of the land: such a page scores `0`
  whatever the answer. `land llm validate` sent it all the same, a paid
  call for nothing.
- **The fix.** It skips those pages, as the other three do
  (`core.rejected_by_language`; a page of unknown language is still sent),
  and writes no verdict on them. Its summary line counts them apart:
  `hors langue=<n>`; `examinées` no longer includes them. `--limit` counts
  the pages sent, so that a skipped page, which keeps no verdict, does not
  hold a place in every later run.
- Tests: `tests/test_54_durable_gates.py::TestLlmValidateAppliesTheLanguageGate`,
  five tests: three cases of the gate, the summary count and `--limit`.

### Fixed — `land addterm` no longer announces a known term as created

- **The defect.** `land addterm` printed `Term "<term>" created in land
  <land>` for every term, including one the dictionary of the land already
  held.
- **The fix.** Such a term prints `Term "<term>" already in land <land>`;
  `created` is kept for a term linked to the land by this run, for at least
  one of its languages. The exit code does not change.
- Tests: `tests/test_02_land_management.py::TestLandAddTerm::test_addterm_does_not_announce_a_known_term_as_created`,
  `tests/test_02_land_management.py::TestLandAddTerm::test_addterm_counts_a_link_made_for_any_language`.

### Fixed — `db migrate` refuses a file without the schema, without a traceback

- **The defect.** On a file without the MyWI schema (an empty file, a
  SQLite file of another application), `db migrate` ran migration 001
  and ended on a peewee traceback (`no such table: media`), after writing
  its history table into the file.
- **The fix.** Before any migration, the tables of the file are read
  through the read-only connection of the schema level check: without the
  `land` table, one line names `db setup` and the command exits `1`,
  leaving the file as it was. A file SQLite cannot read gets one line too;
  a database left with a hot journal gets the instruction of the schema
  level check (back up, then `sqlite3 <file> "PRAGMA quick_check"`) and
  exits `1` (see the breaking changes above).
- Tests: `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_migrate_without_a_schema_exits_one`,
  three cases, and `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_migrate_on_a_hot_journal_says_what_to_do`,
  in a subprocess.

### Fixed — `land urlist` saves the title and the date only

- **The defect.** When a search result gave a page a title or a date,
  `land urlist` saved the whole row: on a page loaded before, what another
  writer had stored meanwhile in another column (its text, its relevance)
  went back to its former value. That page is either the one the land
  already holds under the URL of the result, or the one `add_expression`
  returns for another form of that URL.
- **The fix.** Both saves write the two columns they set.
- Tests: `tests/test_58_scoped_saves.py::test_urlist_writes_the_title_and_the_date_only`,
  two cases.

### Added — `--db` on `prune_malformed_links.py`, which counts the tagged content it deletes

- **The defect.** `scripts/prune_malformed_links.py` deletes malformed
  orphan pages, and `ON DELETE CASCADE` deletes their tagged content with
  them: the script counted the pages only. It opened the database of
  `settings.data_location`, with no way to name another file, and advised
  a plain `cp` of the database as a backup, which can miss the rows still
  in the WAL.
- **The fix.** The dry run and `--apply` print the number of tagged
  contents that go with the pages, `--apply` before it deletes. `--db PATH`
  works as `mywi.py --db`: the file must exist, and only the database is
  re-bound. The backup advice is `sqlite3 ... ".backup ..."`, with the rule:
  on a copy, with no other writer.
- Tests: `tests/test_61_maintenance_scripts.py::TestPruneMalformedLinks`,
  five tests on a temporary database.

### Fixed — `sqlite_recover.sh` backs up through SQLite, `crawl_robuste.sh` takes its land

- **Before.** `scripts/sqlite_recover.sh` backed a database up by copying
  the file and its `-wal` and `-shm` one by one, which does not make a
  consistent copy of a database another process still writes.
  `scripts/crawl_robuste.sh` crawled the land `giletsjaunes` in 230
  rounds, both written in the script.
- **Now.** `sqlite_recover.sh` backs up by `.backup`, one consistent file
  with the WAL rows in it; when SQLite cannot read the file, it copies the
  three files as they are and says so. It still forces a WAL checkpoint on
  the source: run it with no other writer. As before, a missing input
  file stops it with code `1`; the `.backup` step does not create it.
  `crawl_robuste.sh` takes the land name as its first argument, required,
  and the number of rounds as its second (default `230`); without a land
  name it prints its usage and exits `2`. Its header says when `land crawl`
  exits non-zero, which is what triggers a retry.
- Tests: `tests/test_61_maintenance_scripts.py::TestShellScripts`, seven
  tests (skipped without `bash`, the recovery ones also without
  `sqlite3`): six run the scripts, one checks that no script advises a
  plain `cp` of the database.

### Fixed — the Docker setup script keeps an existing database

- **The defect.** `scripts/docker-compose-setup.sh` ran `db setup` at each
  run, and `db setup` drops every table: on a data folder already in use,
  only its prompt kept a second run from emptying the database. The script
  also copied `settings-example.py` to a `settings.py` on the host, which
  the image no longer reads.
- **The fix.** The database step runs `db setup` only when the data folder
  holds no database yet: no `mwi.db`, an empty one, or one without a `land`
  table. Otherwise it runs `db migrate` and says so. The file is read by
  the Python of the host, read-only; without Python, a non-empty file is
  kept; a file that cannot be read as SQLite is kept too, and `db migrate`
  reports on it. The `settings.py` step is removed.
- Tests: `tests/test_60_packaging.py::TestSetupScript`, eight runs of the
  script with a fake `docker` that logs its arguments, two of them without
  Python on the `PATH`.

### Fixed — a `settings.py` written by an installer reads `MYWI_DATA_DIR`

- **The defect.** `scripts/install_utils.py::write_settings`, used by the
  three installers, wrote `data_location` as a literal string: in a
  `settings.py` they wrote, `MYWI_DATA_DIR` had no effect. A Windows path
  went between double quotes as typed: a backslash before `U` or `N` broke
  the file (`SyntaxError` at import), one before `n` or `t` became a
  newline or a tab in the path.
- **The fix.** `data_location` is written as
  `os.getenv("MYWI_DATA_DIR") or '<typed path>'`: the variable wins when
  set and not empty, the typed path, written by `repr`, is the default. The
  Docker wizard leaves that line as it is.
- Tests: `tests/test_01_installation.py::TestInstallWizardSerialization`,
  `::test_generated_data_location_defers_to_the_environment` and
  `::test_generated_data_location_keeps_the_typed_path_as_default`, and
  `::TestDockerWizardDataLocation::test_read_written_by_the_installers_is_kept`.

### Added — `make image` and `make image-check`

- **The need.** The Makefile had no image target, and nothing checked a
  built image: what entered it, the account it runs as and its settings
  were only read in the Dockerfile.
- **The targets.** `make image` builds `MWI_IMAGE` (default `mwi:latest`,
  the name the compose uses) with the build arguments `WITH_ML`,
  `WITH_PLAYWRIGHT_BROWSERS` and `MYWI_UID`, each settable on the command
  line; by default it runs
  `docker build --build-arg "WITH_ML=0" --build-arg "WITH_PLAYWRIGHT_BROWSERS=0" --build-arg "MYWI_UID=10001" -t "mwi:latest" .`.
  `make image-check` runs five checks on the image and stops at the first
  failure: the account is `MYWI_UID`; `/app` holds exactly the entries
  that `.dockerignore` readmits, plus `settings.py`, `.venv` and `data`;
  `settings.py` is the template; `import settings` passes;
  `python mywi.py search check`, run without network, exits `0` without
  the NLTK fallback warning. Its last line is `image-check: OK`. Both
  targets need Docker: they are not part of `make test` and add no pytest
  marker.
- Tests: `tests/test_60_packaging.py::TestMakefile::test_image_targets_are_defined`,
  for both targets (defined, listed in `.PHONY`, described for
  `make help`).

### Fixed — the compose relays the search settings and the uid of the image

- **Before.** `.env.example` offered seven variables of the search router
  (`SEARXNG_BASE_URL`, `BRAVE_API_KEY`, `SERPER_API_KEY`,
  `SERPAPI_API_KEY`, `TAVILY_API_KEY`, `SEARCH_DEFAULT_STRATEGY`,
  `SEARCH_PROVIDER_TIMEOUT`) under the title of the Docker Compose
  configuration, and `docker-compose.yml` passed none of them to the
  containers. The service `playwright-setup` installed Chromium in a
  one-shot container.
- **Now.** The seven reach `mwi` and `mwi-run` as `${VAR:-}`: a variable
  missing from `.env` arrives empty, and the template then falls back to
  its default. `MYWI_UID` is a build argument read from `.env`. The service
  `playwright-setup` is removed: the account of the image cannot install
  anything, and Chromium comes with the build
  (`MYWI_WITH_PLAYWRIGHT_BROWSERS=1`, then `docker compose up -d --build`).
  A commented mount shows how to put a personal `settings.py`, read-only,
  over the one of the image. `.env.example` documents `MYWI_UID`, says
  that the compose sets `MYWI_DATA_DIR` itself, and that `localhost` in
  `SEARXNG_BASE_URL` is the container itself when the CLI runs in it.
- **Symptom.** `docker compose run --rm playwright-setup` reports that the
  service does not exist.
- Tests: `tests/test_60_packaging.py::TestComposeEnvironment`,
  `::test_every_env_example_key_reaches_the_container` and
  `::test_runtime_uid_is_a_build_argument`, on both files read as text.

### Fixed — SearXNG keeps no key in a tracked file and listens on loopback

- **Before.** `docker/searxng/settings.yml` carried a literal
  `secret_key`, which the compose did not override, and the compose
  published `8888:8080` on every interface of the machine.
- **Now.** The key comes from the variable `SEARXNG_SECRET`, required by
  the compose (`${SEARXNG_SECRET:?...}`, with a message that says where
  to write it); `settings.yml` names the variable in a comment. The port
  is published as `127.0.0.1:8888:8080`.
- Tests: `tests/test_60_packaging.py::TestSearxngCompose`,
  `::test_no_literal_secret_is_tracked` (its failure names line numbers,
  never the key), `::test_secret_is_a_required_variable` and
  `::test_port_is_published_on_loopback`.

### Fixed — the build context holds the code only

- **The defect.** `.dockerignore` listed what to leave out and `COPY . .`
  copied the rest: `settings.py` with its keys, `.env` when present, and
  every local folder of the working tree entered each image built from it.
- **The fix.** `.dockerignore` denies everything, then readmits by name the
  nine entries the image runs: `mywi.py`, `mwi`, `migrations`, `scripts`,
  `install_playwright.py`, `settings-example.py`, `pyproject.toml`,
  `uv.lock`, `.python-version`. Inside those folders, the Python caches,
  the folder metadata of macOS, database files and env files are excluded
  again.
- Tests: `tests/test_60_packaging.py::TestBuildContext`, three tests on the
  file as text, which apply its rules the way Docker does (the last rule
  that matches decides).

### Changed — the image runs as a non-root account and makes its own settings

- **Before.** The container ran as root, the image held the `settings.py`
  of the host, and the NLTK tokenizers were downloaded to the home of root.
- **Now.** The image creates the account `mwi`, uid `MYWI_UID` (build
  argument, default `10001`, the uid of the API image), and runs as it;
  `USER` comes after every step that needs root. The code under `/app`
  stays owned by root and is not writable at run time; the account owns
  `/app/data`, the mount point of the data folder. `settings.py` is a copy
  of `settings-example.py` made at build, after `COPY . .`. The tokenizers
  go to `NLTK_DATA=/usr/share/nltk_data` and the Playwright browsers to
  `PLAYWRIGHT_BROWSERS_PATH=/ms-playwright`, both readable by the account.
  `CMD` is unchanged.
- **Symptom.** A shell opened in the container is not root: `apt-get` and
  writes under `/app` outside `data` are refused.
- Tests: `tests/test_60_packaging.py::TestDockerfile`,
  `::test_last_user_is_not_root`,
  `::test_settings_comes_from_the_template_at_build`,
  `::test_shared_data_live_outside_root_home` and
  `::test_code_stays_owned_by_root`.

### Changed — the image is based on Debian 12, Chromium comes with its libraries

- **Before.** The base was `python:3.11-slim-bullseye`. Under
  `WITH_PLAYWRIGHT_BROWSERS=1` the build ran `install_playwright.py`, which
  installs Chromium without its system libraries, and the Docker wizard
  then had root install them by `apt-get` inside the container.
- **Now.** The base is `python:3.11-slim-bookworm`, and `libtiff5-dev`
  becomes `libtiff-dev`. Under `WITH_PLAYWRIGHT_BROWSERS=1` the build runs
  `python -m playwright install --with-deps chromium`, as root, before the
  account takes over. `install_playwright.py` is unchanged and serves the
  local installation. `scripts/install-docker-compose.py` no longer prints
  the `apt-get` step: the libraries come with the build, and adding them
  later means a rebuild with `MYWI_WITH_PLAYWRIGHT_BROWSERS=1`.
- Tests:
  `tests/test_60_packaging.py::TestDockerfile::test_chromium_comes_with_its_system_dependencies`.

### Fixed — an empty environment variable no longer breaks the settings template

- **The defect.** `docker-compose.yml` relays the settings as `${VAR:-}`:
  a variable missing from `.env` reaches the container defined and empty.
  `settings-example.py` converted ten of them with `int()` or `float()`
  (`MWI_MERCURY_TIMEOUT`, `MWI_OPENROUTER_TIMEOUT`,
  `MWI_OPENROUTER_MIN_CHARS`, `MWI_OPENROUTER_MAX_CHARS`,
  `MWI_OPENROUTER_MAX_CALLS`, `MWI_NLI_TORCH_THREADS`,
  `MWI_SIMILARITY_TOP_K`, `MWI_NLI_ENTAILMENT_THRESHOLD`,
  `MWI_NLI_CONTRADICTION_THRESHOLD`, `SEARCH_PROVIDER_TIMEOUT`): an empty
  one raised `ValueError` when `settings` was imported, and no command
  ran. Thirteen string reads whose default is not empty returned the empty
  string in place of the default, without an error.
- **The fix.** A private helper, `_env(name, default)`, returns the default
  when the variable is unset or empty, and the twenty-three reads go
  through it. A value that is set but malformed
  (`MWI_OPENROUTER_TIMEOUT=abc`) still raises. Booleans and the keys whose
  default is empty are read as before. The comment of the search router
  section no longer mentions a `.env` file at the project root: the engine
  reads none (Docker Compose reads one for its own substitutions). The
  Docker wizard (`scripts/install-docker-compose.py`) no longer turns that
  read of `data_location` back into `os.getenv`.
- **What it does not reach.** A `settings.py` copied from an earlier
  template keeps its old reads: copy the template again, or make the same
  change by hand.
- Tests: `tests/test_01_installation.py::TestSettingsTemplateEnvironment`,
  three tests on the template loaded by its path, `settings` not imported,
  and `TestDockerWizardDataLocation`, two tests.

### Added — `--force` on `land delete` and `land reanalyze --suppress`

- **The need.** Both commands asked for a `Y` on stdin and `embedding reset`
  alone read `--force`: a pilot that does not run in a terminal had to
  write on stdin to delete a land or the non-conforming media of a land.
  `--force` was accepted by both and ignored, the question was asked.
- **The option.** `land delete --force` and `land reanalyze --suppress --force`
  delete without the question and read nothing on stdin, as
  `embedding reset --force` does. In place of the question,
  `land delete --force` prints the announcement followed by `(--force)`,
  the tagged content counted by `--maxrel` included. The rest stays:
  `--dry-run` still previews `land delete` and deletes nothing, the refusal
  of `--maxrel` and `--prune-orphans` on a database without cascades still
  holds, and the question of `land reanalyze`, without `--force`, still
  comes after the re-analysis, which counts the media to delete. The help
  of `--force` and `--suppress` says so. `land reanalyze` and
  `embedding reset` read no `--dry-run`.
- Tests: `tests/test_02_land_management.py::TestLandDelete::test_force_skips_the_prompt`
  and `::test_force_keeps_the_dry_run`;
  `tests/test_05_media_analysis.py::TestMediaMaintenanceVerbs::test_suppress_with_force_skips_the_prompt`
  and `::test_force_without_suppress_deletes_nothing`;
  `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_forced_delete_reads_no_stdin`,
  in a real process; `tests/test_57_schema_level.py::TestCascadeGuard::test_force_does_not_skip_the_refusal`,
  with `--maxrel` and with `--prune-orphans`.

### Fixed — a page rejected by the language or by the LLM gate stays rejected

- **The defect.** Neither gate left a lasting trace in the score. On a
  "no" of the LLM gate, `land crawl` and `land readable --llm=true` set
  `relevance=0` without writing `validllm`; on a detected language
  outside the land's languages, `land crawl` set `relevance=0` and the
  language alone remained. The later computations rebuilt a lexical
  score: `land addterm` and `land relemm` applied no gate,
  `land consolidate` the stored verdict alone, `land readable` and a
  `land crawl` with the gate off the verdict of their own run alone. A
  rejected page came back above `0` and into every `--minrel=1` export.
- **The fix.** One rule, `core.gated_relevance`: `0` for a page whose
  detected language is outside the land's languages (a page without a
  detected language is not rejected) or whose stored verdict is
  `validllm='non'`, the lexical score otherwise. The two crawl workers
  and `land readable` store the answer of the gate, `oui` or `non` with
  the model in `validmodel`, as `land llm validate` does, and leave the
  stored verdict as it is on an unreadable answer or when the gate does
  not run; the relevance they write follows that rule. `land readable`
  computes the lexical score before it calls the gate, as it did, so that
  a scoring error costs no call. `land addterm` and `land relemm`
  (`core.land_relevance`) score with that rule too. `land consolidate`
  scores no page of another language and applies the same two gates
  (`core.rejected_by_gate`) to the lexical score it computes before its
  write, where it tested `validllm='non'` alone. `land crawl`,
  `land readable` and `land consolidate --llm=true` send no page of
  another language to the LLM. A scoring error stays the error of its
  unit, and a page that the language gate rejects is not scored.
- **Stored relevances can change** at the next recalculation of a
  database: pages rejected by the judge or by the language go back to
  `0`. The schema does not change.
- Tests: `tests/test_54_durable_gates.py`, fourteen tests:
  `TestCrawlRecordsTheVerdict` (six, both crawl workers),
  `TestReadableRecordsTheVerdict` (two) and
  `TestRecalculationsApplyTheGates` (six). In
  `tests/test_26_multilang.py::TestExpressionRelevance`, consolidate and
  readable do not score a page of another language (two tests). In
  `tests/test_48_llm_gate_async.py`, `land crawl` (both workers),
  `land consolidate --llm=true` and `land readable` send no page of
  another language to the gate, and a scoring error of `land readable`
  makes no gate call.

### Fixed — a media of unknown size is not judged, `land readable` names `land consolidate`

- **The defect, media.** `Media.is_conforming` read a NULL width, height
  or file size as `0`. Pillow measures images only: a video, an audio
  file, an SVG or a failed download keeps NULL dimensions, so each of them
  was too small for any `--minwidth` or `--minheight`.
  `land preview_deletion` counted them among the media to delete and
  `land reanalyze --suppress` deleted them, every video and audio file of
  the land among them.
- **The fix.** An unknown value is not judged: `Media.is_conforming`
  compares the known values only, and `land preview_deletion` no longer
  counts a NULL width or height as too small. A known value beyond its
  limit still makes the media non conforming, whatever the others.
- **The defect, readable.** `land readable` rebuilds the links of a page
  it updates from the readable text alone: the links that
  `land consolidate` also takes from the stored HTML were gone until the
  next consolidation, and nothing said so.
- **The fix.** When at least one page was updated, the run prints, just
  before its summary line,
  `Links of <n> updated page(s) now come from their readable text alone:
  run "land consolidate --name=<land>" to extract them again, from the
  stored HTML too when the land keeps it.`
- Tests: `tests/test_05_media_analysis.py::TestMediaMaintenanceVerbs::test_unknown_dimensions_are_not_judged`,
  `::test_preview_deletion_spares_unknown_dimensions` and
  `::test_reanalyze_suppress_spares_video_and_audio`;
  `tests/test_44_readable_batching.py::TestReadableRemindsToConsolidate::test_reminder_names_the_command`,
  with and without an updated page.

### Fixed — progress reaches a pipe, one wording for a missing land, no second lock delay

- **The defects.** `land readable` counted its batches with
  `logger.info`, and nothing in the engine configures logging: the
  counter reached neither a terminal nor a pilot. Into a pipe, standard
  output was block buffered, so the lines printed before a hard end (a
  killed job) never reached the reader. Three verbs said a missing land
  their own way: `Land "<name>" introuvable` (`land medianalyse`),
  `[seorank] Error: Land "<name>" not found` (`land seorank`) and
  `Land "<name>" non trouvé` (`land llm validate`). Under a lock held by
  another writer, the `PRAGMA optimize` that closes every command waited
  the whole busy timeout a second time, after the command had paid it on
  its own writes, then printed `PRAGMA optimize skipped (database is
  locked)`.
- **The fix.** `land readable` prints `Processing batch <n>/<total>` on
  standard output as each batch starts. `mywi.py` sets standard output
  to line buffering as it starts, when the stream allows it. The three
  verbs print `Land "<name>" not found`, the line of every other verb;
  the help lines of `land seorank` that follow stay. `PRAGMA optimize`
  runs with a busy timeout of `0`, restored after it: under a lock it
  gives up at once, with the same line, and the next command refreshes
  the statistics. `core.delete_media`, which ran no query and which only
  a legacy test called, is removed with that test.
- Tests: `tests/test_44_readable_batching.py::TestBatchCounterIsPrinted::test_two_batches_print_their_counter`;
  `tests/test_59_output_contract.py::TestProgressMarkers::test_readable_batch_marker`
  and `::TestMissingLandMessage::test_one_wording`, on the three verbs;
  `tests/test_45_exit_code.py::TestStdoutIsLineBuffered::test_a_printed_line_survives_a_hard_exit`,
  in a real process; `tests/test_56_write_lock.py::TestClosingOptimize::test_a_held_lock_costs_no_second_delay`.

### Changed — `land delete` and `db setup` say what a prompt destroys

- **The defect.** A refused `land delete` printed nothing after its prompt.
  Its `--maxrel` announcement counted the expressions only, while the
  cascade also deletes the tagged content they carry. The prompt of
  `db setup` said `Warning, existing data will be lost` without naming the
  file: with `--db` or another data folder, nothing told which database,
  and how much of a corpus, was about to go.
- **The fix.** A refused `land delete` prints `Aborted`; the exit code stays
  `1`. With `--maxrel`, the announcement of the dry run and of the prompt
  reads `N crawled expression(s) with relevance < M in land "<name>" and
  K tagged content(s)`. The prompt of `db setup` keeps its first words and
  goes on with the absolute path of the database and the number of lands,
  expressions and tagged contents it holds, `0` for a table not created
  yet. Both prompts still wait for `Y`.
- Tests: `tests/test_02_land_management.py::TestLandDeleteMaxrelGuard::test_refusal_prints_aborted`
  and `::test_maxrel_scope_counts_the_tagged_content`;
  `tests/test_45_exit_code.py::TestDbSetupRefusal::test_prompt_names_the_database_and_the_losses`
  and `::test_prompt_resolves_a_relative_database_path`.

### Fixed — a failed media pass keeps the text, `land consolidate` follows the stored verdict

- **The defect, crawl.** The readable text of a page was assigned, and its
  links extracted, after the media pass, in the same `try`. An exception
  there, a lock on `Media.create` above all, left the page counted as
  processed, stored without its text, its relevance computed on the title
  alone and its links lost; the next `land crawl` skipped it. The log said
  `Trafilatura failed on raw HTML`.
- **The fix.** The text is assigned as soon as it is retained and the
  links are extracted before the media rows are written: such a failure
  costs the page those rows alone, and prints
  `Media or link extraction failed for <url>, readable text kept: <error>`.
  `land consolidate` writes the rows back from the readable text. A page
  stored without its text before this fix is still skipped by
  `land crawl`; `land crawl --http=200` repairs it at the cost the
  troubleshooting section states.
- **The defect, consolidate.** `land consolidate` applied
  `validllm='non'` gives `0` to the verdict loaded with the row. A verdict
  stored by another process during the run was kept by the scoped save,
  but the score written did not follow it.
- **The fix.** Without a verdict of its own (`--llm=true`), consolidate
  reads the verdict again when it writes the expression, after the
  `DELETE` of its links has taken the write lock, and the score follows
  it.
- Tests: `tests/test_56_write_lock.py::TestSwallowedLockErrors::test_a_lock_on_the_media_rows_keeps_the_text_and_the_links`;
  `tests/test_58_scoped_saves.py::test_consolidate_score_follows_a_concurrent_verdict`,
  a rejection and an acceptance stored meanwhile, and
  `::test_consolidate_reads_the_verdict_inside_its_write`.

### Fixed — a scoring error is no longer a relevance of `0`

- **The defect.** `core.expression_relevance` caught every exception of
  the tokenizer or the stemmer, printed it and returned `0`: a page whose
  scoring failed was stored as irrelevant, below every `--minrel`, and
  `land consolidate` replaced the failed score by the stored one and
  counted the page as processed.
- **The fix.** `expression_relevance` lets the error through, and each
  caller counts it as the error of its unit. `land crawl` and
  `land readable`: the page joins the error count of the batch and is not
  saved, so the next run tries it again. `land consolidate`: the
  expression is an error, before any write; its score, links and media
  stay. `land addterm` and `land relemm` (`core.land_relevance`): the row
  keeps its stored score, the loop goes on, and a closing line counts
  both, `Relevance: <n> expressions updated, <e> kept on a scoring error`.
  The OpenRouter gate of the crawl workers and of `land readable` keeps
  its fallback on the lexical score; the scoring call left its `try`, so a
  scoring error is no longer printed as an `OpenRouter gate error` and
  scored a second time.
- Tests: `tests/test_26_multilang.py::TestExpressionRelevance`, six tests:
  `expression_relevance` raises, `land_relevance` keeps the stored score,
  and the error counted by `land consolidate`, `land crawl`, the deprecated
  `core.crawl_expression` and `land readable`.

### Changed — export files are named by their type, the success line prints the path written

- **The defect.** The three `pseudolinks*` exports wrote a CSV without
  extension. `nodelinkcsv` and `corpus` removed `.csv` or `.zip` wherever
  it appeared in the path, so a data folder named `out.csv.d` became
  `out.d` and the export ended on `FileNotFoundError`. The success line
  printed the base name, a path that does not exist.
- **The fix.** `Export.extension` gives the extension of every type in one
  place, read by `Export.write`; `pseudolinks`, `pseudolinkspage` and
  `pseudolinksdomain` get `.csv`. `nodelinkcsv` and `corpus` strip the
  suffix at the end of the name only. `Export.written_path` gives the path
  that the success line of `land export` prints: the file written, or for
  `nodelinkcsv` and `corpus` the base followed by the pattern of their
  files, `<base>_*.csv` and `<base>_*.zip`. Timestamp and base name do not
  change. Symptom: a script that looked for a `pseudolinks*` file without
  extension no longer finds it.
- Tests: `tests/test_04_export.py::TestExportFileNames`. The double of
  `Export` in `tests/legacy/test_cli_commands.py::test_core_export_land_and_tags`
  gains `written_path`.

### Changed — usage errors exit `2` without a traceback, a closed stdin is a refusal

- **The defect.** An unknown object or verb, a missing sub-verb and a
  required argument absent raised a `ValueError`: a traceback and exit
  `1`, which a pilot cannot tell from a failed job. A confirmation read
  from a closed stdin, as when the pilot does not confirm, ended on an
  `EOFError` traceback.
- **The fix.** `core.UsageError`, a subclass of `ValueError`, is raised by
  `core.check_args` and by the three refusals of `cli.dispatch` and
  `cli.call`, with their messages unchanged. `mywi.main` catches it alone,
  writes the message on stderr and exits `2`, the code of argparse: the
  `2` of the exit code table now covers both. A `ValueError` raised
  anywhere else keeps its traceback and exit `1`. `core.confirm` reads a
  closed stdin as a refusal: it prints `Aborted (no input)` on a line of
  its own and the command exits `1`, nothing deleted. Where the command
  has its own refusal line, `Aborted` follows. `core.confirm` is the
  one place the engine reads stdin, so an `EOFError` met elsewhere keeps
  its traceback.
- Tests: `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_engine_usage_error_exits_two`,
  in a real process on `nope list`, `land nope`, `land llm` and
  `land create --desc=d`, and `::test_closed_stdin_aborts_without_a_traceback`.
  `tests/legacy/test_cli_commands.py` still expects a `ValueError` from
  `cli.dispatch` and gets one.

### Changed — the exit code says whether the work was done

- **The defect.** The code said that the controller reached its end, not
  that the work was done. An export without a record and a run where every
  unit failed exited `0`; `land list` on a database without land exited
  `1`; a second `land create` of the same name ended on a traceback.
- **The rule.** `0`: the work was done, or there was nothing to do. `1`: a
  land not found, a land name already taken, a value or a confirmation
  refused, an export without a record, a run where every unit attempted
  failed, a write lost to a lock, a `--db` file not found, an exception.
  `2`: an argparse usage error. A partial failure stays `0`, its errors
  counted in the summary line. The table is in the general notes of
  `README.md` and `README_fr.md`, the rule in the docstring of
  `mywi.main`.
- **Codes that change.** `land list` without `--name` on a database
  without land exits `0` (`No land created`); with `--name` of an absent
  land it still exits `1`. `land create` of a name already taken prints
  `Land "<name>" already exists`, writes nothing and exits `1`.
  `land export` without a record exits `1` after its unchanged
  `No records to export` line, the file being written all the same
  (`core.export_land` returns the record count). `land crawl`,
  `land readable`, `land consolidate` and `db fix_archive_domains` exit
  `1` when expressions were tried and none was processed or updated;
  `land normalize` when changes were skipped on an error and none was
  renamed or merged; `land addurl` when URLs were given and none was
  added. Their summary lines are unchanged. Symptom: a chain of commands
  that went on after an empty export or a crawl without a single page now
  stops there.
- Tests: `tests/test_45_exit_code.py::TestOutcomeDecidesTheCode` and
  `::TestRealProcessExitCodes::test_duplicate_land_exits_one_without_a_traceback`;
  `tests/test_02_land_management.py::TestLandCreate::test_create_keeps_another_integrity_error`,
  where a constraint other than the name keeps its exception.
  Rewritten with the rule: `tests/test_02_land_management.py`,
  `::TestLandCreate::test_create_duplicate_land_fails` and
  `::TestLandList::test_list_empty`; the two `test_empty_graph` of
  `tests/test_04_export.py`;
  `tests/test_06_embeddings.py::TestPseudolinksExport::test_export_pseudolinksdomain_aggregated`,
  whose fixture holds no pair between two domains; in
  `tests/test_56_write_lock.py`, `test_a_page_error_is_not_a_lock_error`
  and `test_a_normalize_failure_is_not_a_lock_error`, which gain a second
  unit that succeeds. The doubles of `core.export_land` and
  `core.export_tags` return a count.

### Changed — `tag export` counts what it writes and what it leaves out

- **The defect.** `tag export` printed `Successfully exported <path>`
  whatever it wrote, a CSV reduced to its header included, and `--minrel`
  left out without a word an excerpt carried by a page of relevance 0 or
  without relevance.
- **The lines.** The success line is the one of `land export`,
  `Successfully exported <n> records to <path>`, one row per page for
  `matrix` and per excerpt for `content`. It is followed by
  `Tagged content: <k> exported, <l> left out by --minrel=<m>`: the
  excerpts of the land that the threshold kept and left out, those of a
  page without relevance and those of a tag whose parent is missing
  among the latter. Without a row the command
  prints `No records to export, check tagging state or lower minimum
  relevance threshold`, the same count line, and exits `1`. The
  `Error exporting` branch, out of reach from the CLI, is gone.
- `Export.export_tags` returns the number of data rows written and
  `Export.tagged_content_counts` the two counts. `--minrel` is documented:
  an integer, `1` by default, compared with the relevance of the page that
  carries the excerpt (`README.md`, `README_fr.md`, section 14 of
  `docs/mwi_tutorial.md`).
- Tests: `tests/test_04_export.py::TestTagExport::test_counts_exported_and_left_out`,
  `::test_annotation_on_a_zero_relevance_page_is_reported`,
  `::test_excerpt_of_a_tag_without_root_is_left_out`, and the record
  count added to `::test_tag_export_matrix`;
  `tests/test_45_exit_code.py::TestOutcomeDecidesTheCode::test_tag_export_without_row_is_a_failure`;
  `tests/test_59_output_contract.py::TestExportLine::test_tag_export_success_line`,
  where the pattern of MyWebAPI reads the count.

### Fixed — `land readable` counts its lock errors apart

- **The defect.** A write of `land readable` lost to a lock held by
  another writer was one more page error and the command still succeeded:
  the lock counter covered `land crawl`, `land consolidate` and
  `land normalize` only.
- **The fix.** `run_readable_pipeline` takes a `lock_sink`, as
  `core.crawl_land` does, and hands it every page error that
  `model.is_lock_error` recognises. The command prints
  `Lock errors (database is locked): N` after its unchanged summary and
  exits `1`. No helper of the pipeline swallows a write: the page error is
  the one place to count.
- Tests: `tests/test_56_write_lock.py::TestLockErrors::test_readable_reports_and_fails`,
  the lock held around the writes of one page of two. Three doubles of
  `run_readable_pipeline` with a closed signature take `**kwargs`.

### Fixed — `land crawl` and `land readable` save the columns they write

- **The defect.** Same full-row `save()` as in the entry below, at six more
  places: the two ends of `crawl_expression_with_media_analysis` and of
  `crawl_expression`, and the two saves of the readable pipeline. A crawl
  loads its expression, then spends seconds on the network: a `seorank`
  payload or an edited text stored by another process in that interval went
  back to the value loaded before the fetch.
- **What.** A crawl whose extraction yields a text writes `fetched_at`,
  `http_status`, `fetch_method`, `readable`, `title`, `description`,
  `keywords`, `lang`, `relevance`, `readable_at` and `approved_at`. A crawl
  whose extraction yields nothing writes `fetched_at`, `http_status` and
  `fetch_method`, and no longer touches the stored text. Both write `html`
  when the land keeps the raw page (`--fullhtml`). `land readable` writes
  the fields its extraction changed and `readable_at`, plus `relevance` and
  `approved_at` when the text changed; a failed attempt writes
  `readable_at` alone.
- **For whoever extends a crawl.** The two lists are
  `_CRAWL_FETCH_COLUMNS` and `_CRAWL_CONTENT_COLUMNS` in `mwi/core.py`. A
  column that a crawl comes to assign and that is in neither is computed
  and not saved, without an error.
- Tests: `tests/test_58_scoped_saves.py`.

### Fixed — relevance, consolidation, heuristic and normalization save their own columns

- **The defect.** Peewee's `save()` without `only=` writes every column of
  the row from the values the object held when it was loaded. Five such
  saves came after a relevance recomputation, an extraction or the scan of a
  whole land. A column that another process changed in that interval (a
  readable text edited from an interface, a verdict stored by
  `land llm validate`, a status stored by a crawl) went back to its former
  value, without an error.
- **What.** Each of these saves names its columns. `land addterm` and
  `land relemm` write `relevance`. `land consolidate` writes `relevance`,
  and `validllm` with `validmodel` only when `--llm` returned a verdict.
  `heuristic update` writes `domain`. A rename of `land normalize` writes
  `url`, `domain` and `original_url`, plus `http_status` and `fetched_at`
  under `--reset-status`. A merge writes on the canonical row the fields it
  filled from the duplicate.
- **Not covered.** On a land of several rows, a commit by another process
  while `land addterm` or `land relemm` iterates still makes their next
  write fail at once with `database is locked`: the command stops on the
  error and can be run again. `land urlist` keeps its full-row saves.
- Tests: `tests/test_58_scoped_saves.py`.

### Changed — `land normalize` keeps a duplicate that carries tagged excerpts

- **The defect.** A merge deletes the duplicate, and `ON DELETE CASCADE`
  deleted its tagged excerpts with it. They are manual annotations: no
  command recomputes them. The summary reported the loss after the fact
  (`Cascade-deleted TaggedContent: N`) and nothing asked for a
  confirmation.
- **What.** When it makes its plan, `normalize_land` counts the rows the
  delete of each duplicate would take. A duplicate with at least one tagged
  excerpt leaves the plan: it is neither merged nor sent to the mapping, in
  a simulation as in a real run (see the breaking changes above). The
  totals gain `annotated_kept`, the controller prints it when it is above
  0, and `--verbose` prints one `KEEP <url>` line per kept row. When no row
  holds the canonical URL, the winner of the group is still renamed and the
  annotated variant keeps its own URL.
- **`--limit`.** The kept duplicates leave the plan before the limit slices
  it. Counted in the slice, they took their share of the budget again on
  each run; with as many of them at the head of the plan as the limit, no
  merge ran and reruns did not converge.
- **An excerpt written during the run.** A real run counts the excerpts
  again as the first statement of each merge transaction, before any link
  moves. A duplicate that another process annotated since the plan is kept
  and counted with the others; its row was already sent to the mapping.
- **Not covered.** The excerpts are not moved to the canonical row: their
  offsets point into the duplicate's own readable text. No option forces
  the merge.
- Tests: `tests/test_38_normalize_pipeline.py::TestAnnotatedDuplicates`,
  `::TestLimitSemantics`.

### Fixed — `land normalize --dry-run` counts what the merges would delete

- **The defect.** A simulation left the three cascade counters at 0 and
  printed them: `Cascade-deleted Media: 0` on a land whose real run then
  deleted media. It printed the four link lines at 0 as well, although it
  remaps no link. The docstring said both modes computed the same counts.
- **What.** For each duplicate it would merge, a simulation counts the
  `media` and `paragraph` rows the delete would take and prints them on
  the `Cascade-deleted` lines. The `TaggedContent` line stays at 0, since
  an annotated duplicate is no longer merged (entry above). In a simulation
  only, the four link lines are replaced by
  `Link remapping and backfill: not simulated, a real run counts them`.
  The `Would renamed: N, merged: N` line and the output of a real run are
  unchanged.
- Tests: `tests/test_38_normalize_pipeline.py::TestDryRunCascadeCounts`.

### Added — a guard on the deletes that count on a cascade

- **The defect.** The model declares the cascades, but only the file says
  whether a table has them. On a table without its key, deleting an
  expression left the rows that pointed at it: one media or one tagged
  excerpt per deleted expression in the tests, with no error.
- **What.** `model.missing_cascades()` reads `PRAGMA foreign_key_list` of
  `expressionlink`, `media`, `paragraph` and `taggedcontent` and returns the
  columns whose key to `expression` is absent or is not `CASCADE`.
  `LandController.normalize` and the `--maxrel` and `--prune-orphans`
  branches of `LandController.delete` refuse a real run when it returns any
  (see the breaking changes above). The check comes before the mapping file
  of `land normalize` is opened and before the confirmation of
  `land delete`.
- **Not covered.** The keys from `paragraph_embedding` and
  `paragraph_similarity` to `paragraph` and the `SET NULL` key of
  `searchresultlog` are not read. No command rebuilds a table that lacks its
  keys.
- Tests: `tests/test_57_schema_level.py::TestCascadeGuard`.

### Added — the schema level is checked before a command runs

- **The defect.** No command read `schema_migrations`. A database behind
  the code was used as it was and failed on the first column it lacked.
- **What.** `cli.call`, the point every command passes through, asks
  `DbController.schema_is_current()` first. A pending migration refuses the
  command (see the breaking changes above). A recorded version that this
  code does not know, left by a newer revision, prints a warning and lets
  the command run.
- **A refusal does not touch the file.** `migrations/migrate.py::schema_status`
  reads the history through a read-only connection of its own, before the
  engine opens its connection. That connection is a write: it creates an
  absent file, gives an empty one its first page and switches a
  rollback-journal database to WAL. After a refusal the file has the same
  size, the same content and the same journal mode.
- **How the file is read.** An absent or empty file is not opened. A
  database whose `-wal` file is absent or empty is opened with
  `immutable=1`: nothing is created next to it. A plain read-only
  connection to a WAL database creates its `-shm` and `-wal` files, and
  fails where it cannot, such as a folder that cannot be written. A `-wal`
  file that holds frames is read with `mode=ro` and left as it is; that
  read creates the `-shm` file if it is missing. A `-journal` file that is
  not empty is read with `mode=ro` too: an immutable read would ignore it.
  When that journal is hot (a transaction cut by a crash), SQLite refuses
  the read-only read, and the command is refused on
  `[schema] <path>: an interrupted transaction left <path>-journal behind`,
  which tells to back up both files and open the database once with the
  `sqlite3` shell, which rolls the transaction back. The path is
  percent-encoded for the URI (spaces, `?`, `#`, `%`).
- **A read error is a refusal, not a traceback.** Any `sqlite3.Error`
  raised by that read prints
  `[schema] <path>: cannot read the schema level (<error>)` and the command
  exits `1` without running.
- Tests: `tests/test_57_schema_level.py::TestLevelCheck`,
  `::TestRefusalLeavesTheFileAlone`;
  `tests/test_45_exit_code.py::TestRealProcessExitCodes::test_lagging_database_exits_one`.

### Changed — `db setup` records the schema level

- **The defect.** `db setup` builds the tables of the model, which are at
  the level of the last migration, but left no history. The next
  `db migrate` replayed all seventeen migrations on tables that already had
  what they add.
- **What.** `db setup` writes every migration version into
  `schema_migrations`, in place of any history the file carried. A
  `db migrate` run after it prints no `Applying migration` line and applies
  nothing. A history emptied by hand is still replayed in full.
- **The one index only a migration created.** `idx_pemb_model`, on
  `paragraph_embedding(model_name)`, came from migration 003 alone, which a
  database built by `db setup` no longer runs. The model now declares it
  under the same name: a new database and a migrated one carry the same
  index, once.
- **`db setup` needs the migrations folder.** When `migrations/migrate.py`
  cannot be located, `db setup` prints
  `[setup] Error: unable to locate migration manager module` and exits `1`
  before it drops anything, as `db migrate` already did.
- **Symptom.** A script that counted the `applied successfully.` lines of
  `db migrate` after `db setup` now counts zero.
- Tests: `tests/test_57_schema_level.py::TestSetupRecordsVersions`.

### Fixed — `db migrate` fails when its column check fails

- **The defect.** After the pending migrations, `db migrate` checks nine
  columns of `expression`, `land` and `expressionlink` and adds the missing
  ones. When that check raised, the command printed
  `[migrate] Warning: columns check failed` and still exited `0`: a schema
  that had not been verified was reported as current.
- **What.** The same failure now prints
  `[migrate] Error: columns check failed: <reason>` and the command exits
  `1`. The check itself is kept: it still repairs a database whose history
  says more than its columns. A migration that raises was never caught and
  still ends the command on its traceback.
- Tests: `tests/test_57_schema_level.py::TestMigrateColumnNet`.

### Changed — migration 001 no longer carries a second manager

- **The defect.** `migrations/001_add_media_analysis.py` embedded a
  `MigrationManager` of its own, run when the file was launched as a
  script. It recorded `executed_at` in `schema_migrations`, where
  `migrations/migrate.py` records `applied_at`: two histories that neither
  manager could read from the other.
- **What.** The class and the `__main__` block are gone; `upgrade()` and
  `downgrade()` are unchanged. `db migrate` is the only way to apply a
  migration. Launched directly, the file now does nothing and exits `0`.
- Tests: `tests/test_57_schema_level.py::TestMigration001`.

### Fixed — migration 013 no longer indexes a column sequence twice

- **The defect.** The model declares the five composite indexes of
  `expression` that migration 013 also creates under its own names
  (`idx_expression_land_*`). On a database built by `db setup` and then
  passed through `db migrate`, each of the five column sequences was indexed
  twice. The second copy takes space and is maintained on every write,
  without serving any query the first does not serve.
- **What.** Migration 013 skips a composite when an index of another name
  already carries the same column sequence, and says which one. A table
  without indexes still gets the five composites and the two single-column
  ones. A partial index does not count as a duplicate.
- **Limit.** The comparison bears on the sequence of columns, not on their
  sort order: an index on the same columns with one of them `DESC` makes
  the composite be skipped.
- **Not undone.** A database that already ran the former 013 keeps its
  duplicates: the migration is recorded there and does not run again.
- Tests: `tests/test_57_schema_level.py::TestMigration013`.

### Fixed — migration 017 creates the two content columns of `media`

- **The defect.** `media.content_tags` and `media.nsfw_score` are declared
  by the model and written by the media analysis, but no migration created
  them. A `media` table older than these columns and upgraded by
  `db migrate` alone lacked both.
- **What.** Migration `017_add_media_content_columns` adds them, nullable
  and without backfill. It is idempotent: on a database that already
  carries both columns it changes nothing and only enters the history.
- Tests: `tests/test_57_schema_level.py::TestMigration017`.

### Changed — every model declares its table name, peewee floor at 4.1.0

- **The defect.** Six models out of fourteen declared `table_name`. The
  other eight (`land`, `domain`, `expression`, `word`, `tag`,
  `taggedcontent`, `searchquery`, `searchresultlog`) took their name from
  Peewee's naming convention, although `mwi/export.py` and the API read
  several of them in raw SQL.
- **What.** Each model now declares its name in its `Meta`, with the value
  it already had. The schema that `db setup` creates is unchanged.
- **Dependency floor.** `pyproject.toml` asked for `peewee>=3.15.0` while
  the lock and the suite run 4.1.0. The floor is now `peewee>=4.1.0`, the
  only version the tests exercise; `pyproject.example.toml` and the
  specifier recorded in `uv.lock` follow.
- Tests: `tests/test_57_schema_level.py::TestTableNames`.

### Changed — lock errors are counted apart from the other errors

- **The defect.** `database is locked` on one expression was reported as an
  error of that expression, in the same total as a page that could not be
  extracted, and nothing in the result told the two apart.
- **The count.** `model.is_lock_error` recognises a lock failure (a Peewee
  `OperationalError` whose message contains `locked`). `core.crawl_land` and
  `core.consolidate_land` take a `lock_sink` callable that receives each one;
  their `(processed, errors)` result is unchanged and still includes them.
  `normalize_land` adds a `lock_errors` counter to its totals.
- **Nothing swallowed uncounted.** Three helpers catch every exception and
  carry on: the media rows of the content extraction, the dynamic media
  extraction, the link metadata absorbed by a merge. A lock that hits one of
  them is now counted, although the page or the merge itself goes through.
  N is therefore a number of lock failures, not of pages. A page that went
  through after a lock on its media rows has no readable text: the breaking
  change above names the command that takes it again.
- Tests: `tests/test_56_write_lock.py::TestLockErrors`,
  `::TestSwallowedLockErrors`. The lock is held by a second connection.

### Changed — the write-lock delay is declared

- **What.** `busy_timeout` joins the single pragma set
  (`model.SQLITE_PRAGMAS`) at 5000 ms, and `--db` inherits it. A write waits
  that long for another writer of the same file, then fails with
  `database is locked`.
- **No change in effect.** The connection already waited 5000 ms through the
  driver default (measured 2026-11-26, peewee 4.1.0). The value is now
  written in one place and can be revised there.
- Tests: `tests/test_56_write_lock.py::TestBusyTimeout`, where a second
  connection really holds the lock. The test database now opens under
  `model.SQLITE_PRAGMAS` too, instead of a private copy of the set.

### Changed — link-coding judges are no longer asked for a `review` flag

- **What.** The P-LOC and P-CIT prompts asked each judge to return `review`
  (true below 0.90 confidence, or on two codes). Nothing read it: the panel's
  contested axes are computed from the majorities. The instruction and the
  field are gone; `confidence` stays.
- **Consequence.** The text of both judge prompts changed, so a coding run made
  after this release uses a new protocol version. Compare it with an earlier
  campaign only after re-coding a common sample with both versions.

### Added — token usage in the link-coding manifest

- `llm_openrouter.ask_openrouter_chat` adds the `usage` counts of every
  OpenRouter response (prompt and completion tokens) to a per-process total,
  written under the `usage` key of the `code_links` manifest: the measured
  basis for costing a run.

### Changed — a retired model is no longer offered by the installers

- The interactive model menu of `scripts/install-api.py` and
  `scripts/install-docker-compose.py`, the `openrouter_model_examples` lists
  and the README examples no longer offer a model slug its provider has
  retired.

### Fixed — a failed media analysis is recorded and erases no measure

- `land medianalyse` lost the reason of a failure: the file passed for
  analyzed, without a measure nor an error. It now writes `analysis_error`,
  as `land reanalyze` did, and a later success clears it.
- A download that brings no byte keeps the measures already taken
  (dimensions, size, hashes, colours): both verbs overwrote them with NULL.
- An HTTP error (404, 403, 503) is a failure, recorded as `HTTP 404`. The
  bytes of the error page were measured and hashed as if they were the file:
  two dead images of one site counted as exact duplicates.
- A timeout, which carries no text, is recorded by its name
  (`TimeoutError`) instead of an empty error.
- Both verbs print a new last line, `[medianalyse] <n> failed` and
  `[reanalyze] <n> failed`. The existing lines and exit codes do not change.

### Added — `land reanalyze --suppress --expect=N`

- Deletes what `land preview_deletion` counted: nothing is analyzed again,
  and nothing is deleted (exit `1`) when the non-conforming media are no
  longer `N`. Without `--expect`, the command does what it did.

### Added — `land delete --expect=N`

- The dry run ends with the number of expressions the command would delete,
  orphans included. With `--expect=N`, nothing is deleted (exit `1`) when that
  number changed since. It holds for `--maxrel`, `--prune-orphans` and the whole
  land. Without `--expect`, the command does what it did.

### Added — `embedding generate --maxtexts=N`, a budget for the vectors

- At most `N` distinct texts are sent to the provider; the other paragraphs
  wait for the next run. `--limit` bounds the pages split, never the cost:
  a first lot of ten pages paid for every paragraph of the land.
- A new line closes the report: `[embedding generate] <n> texts sent, <m>
  paragraphs without a vector`. The existing line does not change.

### Fixed — similarities of one run, of one model, and of a real model

- `embedding similarity` replaces every pair of the land for its method.
  With `--minrel`, the pairs of the pages left out stayed, computed under
  other options.
- It refuses, with exit code `1`, to compare the vectors of several models.
- `--method=nli` without a loadable model exits with `1` and keeps the former
  relations. It deleted them and stored every pair as neutral.
- An unknown `embed_provider` raises an error, and `embedding check` says so.
  It gave the local test vectors under the name of the model.
- Paragraphs are read in the order of their ids: the pairs kept under
  `--maxpairs` no longer depend on the query plan.

## [2.0.0] - 2026-11-25

### BREAKING — read this first if an automation suddenly stops working

Three interface changes ship in this release. None was preceded by an
inventory of the n8n scenarios, cron jobs and shell wrappers that drive
`mywi.py` (a deliberate call: correct them as they surface). If a pipeline of
yours goes quiet, the cause is almost certainly one of these three, and this
entry is here so the diagnosis takes a minute.

- **`--dryrun` (glued) is removed. Use `--dry-run`.** Only
  `db fix_archive_domains` still documented the glued spelling. Symptom:
  `unrecognized arguments: --dryrun` and exit code 2.
- **`--dry-run=FALSE` now means a real run** on `land delete` and
  `heuristic update`. It used to be read as a simulation on those two commands
  (`bool("FALSE")` is `True`), so a command that looked like it was applying
  changes silently did nothing. If you passed `=FALSE` expecting a no-op, it
  will now act.
- **The exit code now reflects the outcome.** `0` success, `1` business failure
  (land not found, nothing to do, a **cancelled confirmation**, an unhandled
  exception), `2` argparse usage error. Every run used to exit `0`, so a chain
  like `cmd1 && cmd2` carried on after a step that had failed. Typical symptom
  of the change: a scenario that "suddenly does nothing" right after a step
  which had been failing silently for months — look at that step, it is the
  real bug and it is now visible. `scripts/docker-compose-setup.sh` had its
  health probe switched from `land list` (which legitimately exits 1 on a
  brand-new install) to `db migrate`.

### Added — `--version` prints the engine version without loading the CLI

- **The option.** `python mywi.py --version` prints
  `mywebintelligence <version>` on standard output and exits `0`. The number
  is `mwi.__version__`, a literal in `mwi/__init__.py`; a test keeps it equal
  to the other six declarations (`pyproject.toml`, `uv.lock`, `CITATION.cff`,
  `codemeta.json`, `scripts/__init__.py`, `pyproject.example.toml`).
- **No side effect.** `mywi.py` answers before it imports `mwi.cli`: no
  `settings.py` is needed and no data folder is created. That is why the
  option is not declared in argparse, and why `--help` does not list it.
- **Exact token.** Only `--version` as a whole argument is answered, wherever
  it sits on the line, and the rest of the line is ignored. `--versions`,
  `--version=1` and `-V` still reach argparse and exit `2`.
- Tests: `tests/test_55_version.py`,
  `tests/test_45_exit_code.py::TestRealProcessExitCodes`.

### Fixed — a linked image no longer hides the page it links to

- **The defect.** The markdown link reader stopped at the first `]` of
  `[![alt](img.png)](https://example.org/page)` — the inner image's — and
  returned the image URL as a hyperlink: the edge pointed at a picture and
  the cited page was lost. The image reader already handled the construct.
- **The fix.** In link mode the outer destination is the link and the inner
  image stays an image, for every consumer of the shared reader (markdown
  leg of crawl and consolidate, Mercury, `citation` column of the whole-page
  export).
- **Scope.** Trafilatura 2.1.0 never emits a linked image in its markdown (it
  drops the link around the image), so crawl, consolidate and the body-links
  benchmark are unaffected; Mercury output and older `readable` texts are.
- Tests: `tests/test_30_markdown_link_parser.py::TestLinkedImageInLinkMode`.

### Fixed — `land delete --prune-orphans` alone announced the whole land

Without `--maxrel`, the confirmation prompt read "the ENTIRE land … + N
uncrawled orphan(s) will be deleted", although only the orphans go and the
land stays. It now names the orphans alone; the `--dry-run` output was
already right. Tests: `tests/test_02_land_management.py::TestLandPruneOrphans`.

### Added — `--resolve-twins` on `land export` (URL twins of corpus pages)

- **The defect.** The crawl attaches a link to a record by exact normalized
  URL and the normalizer preserves the trailing slash, so a body link written
  `.../page/` towards the corpus page `.../page` lands on a second record,
  never crawled (relevance NULL). The closed network dropped the edge; the
  raw-HTML pass, which resolves through the tolerant 3-key matching, found the
  same link and filed it raw-only. Measured on a research corpus: 3 455 body
  edges of the whole-page network, one third of the body network, 90 % of them
  by trailing slash alone.
- **The option.** `--resolve-twins=TRUE` (`nodelinkcsv` only) re-attaches every
  `ExpressionLink` row whose source qualifies but whose target does not to the
  corpus page the same matching names, on the same perimeter: unify the
  matching, never the perimeter. Unplaceable or ambiguous targets stay out,
  resolutions onto the source are dropped. One edge per (source, target):
  best kind first, direct row before twin on a tie. `--link-profile` filters
  the surviving kind; the whole-page network stays unfiltered.
- **Default unchanged.** Without the option the four link files are the
  historical output, byte for byte. The option only reads the database.
- Tests: `tests/test_53_resolve_twins.py`.

### Added — a real perceptual fingerprint on media (migration 016)

`media.image_hash` is a SHA-256 of the downloaded bytes: it answers "is this
the same FILE?". The code comment and the documentation called it a
"perceptual hash", which is a different promise — and the one researchers
acted on: re-encode an image at another compression level and the SHA-256 is
unrelated, so `media_stats` never surfaced the reuse of a photo across sites.

`media.perceptual_hash` now carries a 64-bit dHash (16 hex characters):
grayscale, resize to 9x8, one bit per pair of neighbouring pixels. Two images
are alike when the Hamming distance is small (default threshold 5/64,
`settings.media_near_duplicate_distance`). No new dependency — it is fifteen
lines of Pillow.

`land media_stats` now prints two sections, `Exact duplicates (SHA-256)` and
`Near-duplicates (dHash)`. `--near=N` additionally searches by distance; it is
opt-in because it is quadratic, and it refuses to run above
`settings.media_near_duplicate_max` (20 000) rather than churn for hours.

**The column is NULL for every media analysed before this migration** and
cannot be backfilled — the bytes are not kept. Run `db migrate`, then
`land reanalyze --name=LAND` (one download per media; use `--limit` in steps).

### Fixed — the user guides are back in the repository

Seven guides had been moved in June into a hidden directory that
`.gitignore` excludes (`.*/`). `git ls-tree -r HEAD docs/` listed two files
while both READMEs pointed at guides that nobody cloning the repository — or
downloading the Zenodo archive — could open: 13 of 17 relative links were dead.

`docs/` now carries `mwi_tutorial.md` / `.ipynb`, `mwi_tutorial_install.md`,
`mwi_tutorial_crawl.md`, `search_router.md`, `search_router_architecture.md`
and `searxng_setup.md`. The install link points at `mwi_tutorial_install.md`
(the old `INSTALL_ZERO_bis.md` no longer exists). Pointers from those guides to
unpublished files were rewritten, and one false claim was corrected on the way:
`expression.http_status` reflects the strategy that **delivered** the HTML, not
the origin server — it has done so since 2026-05-08.

`tests/test_50_doc_links.py` now fails the build if a README links to something
that does not exist or that lives under a dot-directory.

### Fixed — a paragraph is an occurrence of a page (migration 015)

`paragraph.text_hash` was UNIQUE across the whole database, so the first page
vectorised **anywhere** owned that text. Consequences, all of them silent:
the same paragraph on two pages produced one row and the pair never reached
`embedding similarity` (`pseudolinks` came out empty); generating a second land
returned `(0, 0)` because another land already owned the text, and
`embedding reset` on one land moved the occurrence into the other — results
depended on the order in which lands had been processed. `--minrel` was also
evaluated on the *owning* page, so a relevance-0 page crawled first could steal
a paragraph from a relevant one.

The logical key is now `(expression, text_hash)`. The embedding is still
computed once per `(text_hash, model_name)`: occurrences share the provider
cost, not the row.

**Migration**: `db migrate` applies `015_paragraph_occurrences`. On databases
built by migration 003 the uniqueness came from an inline column constraint,
which SQLite implements as an undroppable autoindex — the table is rebuilt (row
counts checked before and after, foreign keys verified). **Back up first**:
`sqlite3 data/mwi.db ".backup data/mwi.db.bak_$(date +%Y%m%d_%H%M%S)"`. Then
re-run `embedding generate` (no provider call: existing vectors are reused) and
`embedding similarity`. `land list` will report more paragraphs than before —
that is the fix, not a duplication.

### Added — `verbatim` similarity method and a `Method` column on pseudolinks

Two pages carrying a rigorously identical paragraph are now reported under
their own method, `verbatim` (score 1.0), instead of being folded into
`cosine`/`nli` — verbatim circulation and semantic proximity are different
objects, and one repeated boilerplate block over n pages would otherwise add
C(n,2) pairs at 1.0 and drown real proximities. The `pseudolinks` export gains
a `Method` column, and `--method=verbatim|cosine|cosine_lsh|nli|all` restricts
the file to one of them. `ParagraphSimilarity` already carried `method` in its
composite key, so no migration was needed. The page- and domain-level
aggregations are unchanged and do not count verbatim pairs.

### Fixed — `land readable` fills the body of pages extracted from stored HTML

When `expression.html` was available the pipeline extracted locally (no network,
no Mercury) but wrote the result to a field it never read back, so the page was
timestamped as "read", reported as updated because its title had changed, and
kept an empty body. The local extraction now uses the exact same Trafilatura
call as the crawl, which also means re-running `land readable` on a
`--fullhtml` land no longer rewrites every page (and no longer replays the LLM
gate on each of them).

A non-empty `readable` is now never replaced by a **shorter** one: stored HTML
is capped by `settings.fullhtml_max_size_kb`, so re-extracting from a truncated
archive could only lose text. Longer extractions still replace as before.

Affected pages are the ones with stored HTML and an empty `readable`; the README
(*Fetch Readable Content*) carries the one-query recovery runbook.

### Changed — `land readable` memory is bounded, not just its concurrency

The pipeline held every selected row — `html` blobs included — for the whole
run. It now freezes the selection as a list of ids and loads one batch at a
time: measured 39.4 MB → 4.0 MB on 200 pages of 200 KB. No behaviour change.

### Fixed — the simulation flag is honoured, and simulates nothing into the database

- `land delete` and `heuristic update` read the flag through `core.get_dryrun`
  like every other command. Before, `land delete --dryrun` deleted the land and
  `heuristic update --dryrun` reassigned domains for real, without even asking
  for confirmation.
- `heuristic update --dry-run --html --fetch-missing` no longer goes to the
  network. A "simulation" used to issue real HTTP requests.
- `db fix_archive_domains --dry-run` no longer creates `Domain` rows. The
  `get_or_create` ran before the guard, so a simulation left new domains behind
  and the next `domain crawl` went out to fetch them. It now prints
  `Would create new domain: …` and writes nothing.

### Changed — `land delete` refuses a `--maxrel` below 1, and says what it will delete

`--maxrel=0`, a negative value, or a bare `--maxrel` (argparse turns it into 0)
all fell through to "delete the entire land", because the controller could not
tell an absent option from a zero. Since `relevance` is NULL or a non-negative
integer, `relevance < 0` matches nothing — the intent could never have been to
delete everything. These now print why they are refused and return without
touching anything, *before* the confirmation prompt.

The confirmation prompt (and the dry-run line) now name the exact scope:
`the ENTIRE land "X" and all its data (N expression(s))` versus
`N crawled expression(s) with relevance < R in land "X"`, plus
`+ N uncrawled orphan(s)` with `--prune-orphans`. Both scopes used to print the
same sentence. Omitting `--maxrel` still deletes the whole land: that is
deliberate and unchanged.

### Changed — Node identity, id mapping, one resolution ladder (sprint body-links, T1)

Neutral on the benchmark by design, and it closes by PROVING that neutrality:
`make bench-links` returns precision 0.9162 and recall 0.9210 before and after,
with byte-identical nominative lists. Node duplicates never caused a lookup
failure — the relaxed rung of the resolution ladder already absorbed them — so
this is graph quality and a migration deliverable, not a metric.

- **Root path converges under `strip`.** `_apply_trailing_slash` kept `'/'` as
  `'/'` while `''` stayed `''`, so the two root forms never met under the one
  policy whose purpose is to make them meet. **Only `strip` changes**:
  `preserve` is the default on every existing land and touching it would
  rename nodes everywhere at the next `land normalize`. A test pins that.
- **Percent-escapes are uppercased** (RFC 3986 §2.1), on path and query, never
  decoded. Unconditional: it is the only transformation here that cannot merge
  two distinct resources. Gain on the test land is 1 node and 3 edges — it
  ships for conformance, not for yield, and it is the one change that renames
  URLs under every policy.
- **`path_casefold`** (opt-in, default off) uses `lower()`, not `casefold()`:
  the project uses one case operation everywhere, and `casefold()` changes
  length (`ß` → `ss`), which would turn a normalized URL into a 404 when it is
  re-fetched. Applied before the escape step, otherwise it would lowercase the
  hex digits back.
- **`strip_trackers_by_host`** matches on a host suffix BOUNDARY — `h == key`
  or `h.endswith('.' + key)`, never a bare `endswith`, which would make
  `notlinkedin.com` match `linkedin.com`. Case-sensitive, like the global
  list. `?s=` and `?ref=` stay untouched off the listed hosts: `?s=` is the
  WordPress search query and stripping it collapses every result page onto the
  site root, a silent and irreversible node merge.
- **`MWI_URL_TRAILING_SLASH`** added: `trailing_slash` was the only URL rule
  with no environment variable, which made the `strip` policy unreachable
  without editing a gitignored file.
- **`land normalize --mapping-out=PATH`** writes `old_id,new_id,old_url,
  canonical_url`. `old_id == new_id` marks a renaming rather than a merge. The
  pipeline takes a `mapping_sink` callable instead of a path, so it stays free
  of file I/O; the return type is unchanged. **Produced in `--dry-run` too**,
  which is its highest-value use: deciding whether to apply at all. An
  unwritable path fails in a second, before any merge — merges are not
  reversible.
- **Deterministic plan order.** `_collect_pairs` walked dicts built from a
  SELECT with no ORDER BY: the mapping, the execution order and the `--limit`
  slice all depended on SQLite's query plan. Now sorted by id.
- **`--limit` caps collision GROUPS, not elementary operations.** The previous
  formula spent the budget on renames first, so on a land with more pending
  renames than `limit` no merge ever ran — and merges are the risky half
  (edge remapping, backfill, cascading delete), precisely the one an operator
  slices in order to rehearse. Note: the arithmetic of the old formula was
  correct, contrary to what the sprint card claimed; the defect was its
  semantics.
- **One resolution ladder.** `Export._host_path_key` and
  `Export._index_url_key` are gone and `_fullhtml_lookup` delegates to
  `link_context`. Characterisation tests on 30 witness hrefs — malformed
  hosts, archive wrappers, an ambiguous key — were run GREEN against the old
  copy before deleting it, so the refactor cannot be hiding a pre-existing
  divergence. **The PERIMETER stays separate**: the export indexes only
  expressions at `relevance >= minrel` because its file is a closed network,
  while `consolidate` indexes the whole land because it resolves in order to
  avoid creating a duplicate. A test pins that too.

### Added — Link profiles at export (sprint body-links, T4)

- **`kind` column appended at the END** of `*_pageslinks.csv` and
  `*_pageslinksfullhtml.csv`, so consumers selecting columns by name are
  unaffected. `NULL` is exported as `body`. Raw-only edges of the whole-page
  network carry an EMPTY kind, never `body`: a link absent from the body has
  no structural zone to report.
- **`--link-profile`** on `land export` (`citation` by default,
  `citation+reco`, `all`), overridable through `settings.link_profiles`. An
  unknown name falls back to the default with a warning rather than raising
  mid-export. `citation` names what the profile selects: the links attributable
  to the text's author (body plus reference blocks), as opposed to the links
  the site's own apparatus contributes (`nav`, `toc`, `reco`).
- **One point of control.** The filter is applied inside
  `Export.get_sql_cursor`, which every link query routes through. The
  whole-page network executes its SQL directly and is therefore **structurally
  exempt**: it is the comparator that validates the sprint, and filtering it
  would destroy the only measurement that says whether the body network is
  improving. A test asserts both files are byte-identical under every profile.
- **Bibliographies stay in the default profile.** The ground truth labels every
  `REF_BIB` link `EDITORIAL`; excluding them would turn 64 genuine citations
  into losses and drop recall from 0.92 to 0.76.

### Measured — the precision target is not reachable with structural rules

Reported rather than worked around. After T3 the benchmark stands at precision
**0.9162**, recall **0.9210**, with 55 false positives: RECO 21, X_OTHER 9,
NAV 8, META_REFTOOL 7, DATA_LISTING 3, TOC 2, NOMAJ 2, EDIT 2, META_BOILER 1.

- A **perfect** recommendation-block rule would yield precision **0.9462** --
  still short of the 0.95 target. Reaching it requires excluding a second
  family (reference tools and listings: 0.9621), which is a scoping decision,
  not a rule-writing one.
- No structural rule found separates recommendation blocks from genuine
  citations at a useful rate. The container prose ratio separates them in the
  median (0.93 against 0.48) but the distributions overlap: every candidate
  threshold removes roughly as many true citations as false ones. The best
  combination found (repeated sibling pattern, container prose ratio and
  anchor count) gains 1.0 point of precision for 0.5 point of recall -- below
  the admission threshold of 2 F1 points this sprint set for itself, so **no
  reco rule was shipped**.

### Added — Structural link classification, ExpressionLink.kind (sprint body-links, T3)

- **Migration 014** adds `expressionlink.kind`, `.kind_rule` and `.origin`
  (idempotent, template of 012, no backfill). `kind` is the structural zone
  (`body`/`nav`/`toc`/`reco`/`ref`), `kind_rule` the rule that decided, and
  `origin` the extraction leg. Zone and provenance are kept in separate
  columns on purpose: merging them would make the invariant "retained <=>
  kind == body" unfalsifiable. **NULL means `body`** everywhere it is read, so
  no pre-014 edge is ever excluded retroactively.
- **`body_links.classify`** returns `(kind, kind_rule)` from structural
  evidence only -- counts, lengths, ratios and booleans, never text. It reads
  the RAW DOM: Trafilatura's HTML output carries no class, no id and no
  sectioning element, so a rule written against it would be silently inert.
- **`LinkDomInfo` carries the structural features**, filled inside the single
  `find_all('a')` loop, with per-ancestor anchor counts computed in one
  ASCENDING pass -- a descending `find_all` per link is quadratic on a table
  of contents (median 180 anchors per block). The anchor's LENGTH is stored,
  never its text: storing the text is what makes a lexical rule easy to write.
- **Best occurrence wins.** `extract_link_dom_map` takes an optional `rank`
  callable; with it, a URL present both in the menu and in the body keeps its
  body occurrence. First-occurrence-wins was structurally biased toward
  navigation, which sits at the top of the document (median anchor position
  0.16 against 0.49 for a body link), and it dragged `context`/`dom`
  along with it.
- **Two rules, both qualified by measurement.** A sectioning element that is
  mostly prose is NOT an annex -- templates routinely wrap a whole article in
  `<header>`, and the unqualified rule exiled 4 genuine citations. An anchor
  grid is measured on the CONTAINER, not on the block ancestor -- a table of
  contents wraps each entry in its own `<p>`, which hides the grid entirely.
  Both failures are frozen as tests.
- **No lexical rule**, enforced two ways: an allowlist of tokens read off the
  module's AST and declared **in the test**, not in the module; and the same
  fixture replayed in Japanese, which must yield identical verdicts.
- **Two adjacent fixes.** `readable_pipeline` refused no self-loop, unlike the
  other two write sites. And a node merge that collided on the composite key
  deleted the losing edge outright, silently dropping its `context`/`dom`
  since 012 and its `kind` since 014: `normalize_pipeline._absorb_link` now
  folds the better kind and the non-empty fields into the survivor first.
- **Measured** (`make bench-links`, profile `citation`): precision **0.8792
  -> 0.9162**, recall 0.9249 -> 0.9210. False positives 82 -> 55, of which
  table-of-contents links fall from 27 to **2**. One citation out of
  659 is lost to the classification (coded `EDIT_LIST`). Remaining false
  positives: RECO 21, X_OTHER 9, NAV 8, META_REFTOOL 7, DATA_LISTING 3,
  NOMAJ 2, TOC 2, EDIT 2, META_BOILER 1.

### Added — Body links from Trafilatura's HTML output (sprint body-links, T2)

- **New leaf module `mwi/body_links.py`.** `extract_body_links(md_content,
  readable_html, base_url, soup=None)` returns the ordered, deduplicated union
  of Trafilatura's markdown links and the anchors of its HTML output, each
  carrying its origin (`md` / `html` / `both` / `raw`) and its literal markdown
  token. It never runs Trafilatura itself and reuses the caller's parse, so the
  page stays within its HTML-parse budget. Imports neither `core` nor `model`.
- **The HTML output is finally read for links.** It was already computed for
  media extraction and thrown away. Wired into `core._extract_content_and_links`
  and into `core.consolidate_land` (which recomputes it from the stored
  `expression.html` under `--fullhtml`).
- **`favor_recall` on the HTML leg only**, behind `settings.link_favor_recall`
  (default `True`). Never on the markdown leg: that one feeds
  `expression.readable`, hence relevance, the LLM gate, embeddings and the
  corpus export, and widening it would inject boilerplate into every corpus.
- **`url=` is now passed to both Trafilatura calls**, improving relative-href
  resolution at the source.
- **One parse instead of two.** `readable_html` was parsed twice in a row
  (`media_lines`, then `extract_medias`); the single parse is shared with the
  new link leg, so the HTML leg costs nothing.
- **`consolidate_land` no longer iterates a `set`.** Link order was
  `PYTHONHASHSEED`-dependent, which made the winning edge — and therefore its
  `context`/`dom` — non-deterministic. The legacy BS4-on-readable fallback is
  kept for lands without stored HTML, so no link is lost.
- **`link_context._resolve_href`** factors the single definition of what counts
  as an outgoing hyperlink, now shared by `extract_link_dom_map`,
  `extract_all_links` and `body_links`.
- **Measured** (`make bench-links`, gold v1): weighted recall **0.8557 ->
  0.9249**, precision 0.8812 -> 0.8792 (-0.002). The recall target of the sprint
  is met by this ticket alone. Remaining false positives, 82: TOC 27, RECO 21,
  X_OTHER 9, NAV 8, META_REFTOOL 7, NOMAJ 4, DATA_LISTING 3, EDIT 2,
  META_BOILER 1. Work counters confirm 2 Trafilatura calls and 1 parse per page.
  No migration, no model change.

### Added — Body-links benchmark and stratified gold set (sprint body-links, T0)

- **Ground truth** `benchmarks/body_links/gold_v1.csv` (1543 coded links of the
  research corpus, 13 columns) plus `benchmarks/body_links/README.md`
  documenting provenance, the labelling function, and the limits of validity.
  Projected by `scripts/build_gold_v1.py` from a frozen 3-judge coding campaign;
  the file is versioned and immutable (a new labelling function yields `gold_v2`).
- **Stratified estimator.** The coding sample was drawn separately from the
  `retained` (600 of 7442) and `eliminated` (943 of 8559) strata, at different
  rates. Precision and recall are therefore ratios of Horvitz-Thompson totals,
  with a linearized 95% interval. The raw recall under-reports by ~4.5 points
  (0.813 vs **0.856**); it is still printed, explicitly labelled as biased.
- **Benchmark** `mwi/benchmark_body_links.py` (`make bench-links`): replays the
  extractor against the gold, offline and read-only, and reports precision,
  recall, the confusion matrix, population estimates, the volume of kept edges
  (Goodhart guard), false-kept by `place_code`, misses by `anchor_tag`, and
  deterministic work counters. Wall clock is isolated in `bench_perf.json`,
  excluded from the compared outputs.
- **Offline bench corpus** `scripts/build_bench_cache.py` (`make bench-cache`):
  extracts once the ~1100 gold source pages and the 20930 closed-network nodes
  from a land database into a ~60 MB SQLite, hashed per page. The benchmark
  never opens a multi-GB land database; the source is opened read-only, with
  `immutable=1` when the WAL is provably empty.
- **`make bench-determinism`**: two runs under different `PYTHONHASHSEED` must
  produce byte-identical outputs. Verified on the real corpus.
- **`link_context.build_url_index` / `add_to_url_index` / `resolve_url_in_index`
  accept an optional `rules` argument** to freeze URL normalization. Without it
  the resolution ladder reads the local configuration, which would make the
  measured metrics machine-dependent. `None` keeps the previous behaviour.
- **Baseline** (commit `cd850ea`, extractor replayed): precision **0.8812**
  (+/- 0.0247), weighted recall **0.8557** (+/- 0.0196), TP 536 / FP 72 / FN 123.
  False positives: TOC 27, RECO 17, NAV 8, META_REFTOOL 7, X_OTHER 6,
  DATA_LISTING 3, NOMAJ 2, EDIT 2 — **no REF_BIB**, which the gold counts as a
  citation (`place_group` EDITORIAL, an older naming). Loss attribution of the 123 misses: 26 recovered by Trafilatura's
  HTML output, 33 more by `favor_recall` on that leg, 64 reachable only from the
  raw HTML. No migration, no model change.

### Added — Unified Platform Heuristics & HTML-aware Domain Resolution (sprint-heuristique)

- **Unified platform heuristics table** (`mwi/platform_heuristics.py`, 144
  **host** entries — publishers/éditeurs excluded, LCEN criterion —
  `{host: {"url": regex|None, "html": signal}}`, overridable via
  `settings.platform_heuristics`). It **supersedes** the flat `settings.heuristics`
  dict (existing URL regexes merged in verbatim) and fixes the YouTube
  `channel`/`c`/`user` over-capture that collapsed every channel to one node.
  `domain_from_url` now reads this table; **only listed hosts are ever refined**,
  every other host keeps its bare netloc.
- `heuristic update` gains `--html`: for listed platforms it resolves the
  editorial entity from the page HTML via the platform's **declarative signal**
  (`ldjson_author` / `canonical` / `og_url` / `rel_author` / `ldjson_publisher`)
  instead of the URL, then re-resolves through the URL rule.
- `heuristic update` is now **safe by default**: it only re-groups listed-host
  expressions (never a global re-baseline), gains `--land`, honors `--limit`,
  and adds **`--dry-run`** (preview without writing). Writes are chunked and
  deterministic (`order_by(id)`).
- New `--fetch-missing` flag (requires `--html` **and** an explicit `--limit`):
  volatile async fetch of the HTML for listed-host expressions with no stored
  HTML. The HTML is used, not stored. Skipped under `--dry-run`.
- New `scripts/reconstruct_domains.py` — full-corpus domain reconstruction from
  URLs (dry-run by default, `--apply` to write); recovery/rebaseline tool that
  cleans section-path garbage left by an older heuristic state.
- New read-only diagnostic `scripts/measure_heuristic_resolution.py`.
- **No migration.** New tests `tests/test_33_domain_heuristics.py` (42 tests).

### Added — LLM Verdicts & Controversy Mode (sprint validate-update)

- `land consolidate` now **respects stored LLM verdicts**. After the lexical
  relevance recompute, an expression with `validllm='non'` has its relevance
  forced to `0` — consolidate no longer silently resurrects pages the LLM had
  rejected. `validllm='oui'` or `NULL` keeps the lexical score as before.
  Consolidate does **not** call the LLM by default.
- New `land consolidate --llm=true` flag (same idiom as `land readable
  --llm=true`) — re-runs the OpenRouter relevance gate per expression
  (respecting `openrouter_readable_min_chars`), refreshes `validllm`/`validmodel`,
  then applies the verdict gate. If OpenRouter is not configured, the flag is
  ignored with a warning and consolidate proceeds without LLM (still respecting
  stored verdicts). Bound LLM calls with `--limit`/`--depth`/`--minrel`.
- New **controversy-analysis mode** for the LLM relevance gate, reachable two ways:
  - Global switch: setting `openrouter_issue_mode` (env `MWI_OPENROUTER_ISSUE_MODE`,
    default `false`) — honored by **every** gate call: crawl, readable,
    consolidate, `llm validate`.
  - Per-run override: CLI flag `--issuecrawl` on `land crawl`, `land readable`,
    `land consolidate` (with `--llm=true`), and `land llm validate`. The flag
    forces issue mode for that run; when absent, the gate falls back to the
    settings default.
  In issue mode the prompt keeps only editorial / position-taking pages that
  engage the project's issue (a stance, argument, opinion, analysis, or
  substantive information) and rejects index/summary/navigation pages and generic
  company-presentation pages that do not debate the issue (controversy-mapping
  tradition — Venturini/Latour). Same yes/no verdict semantics; `validllm='non'`
  still forces relevance `0`.
- New tests `tests/test_32_validate_update.py`.

### Changed

- LLM gate prompts are now **English everywhere** and explicitly state the
  project's working language (e.g. "The project's working language is French
  (fr)"), instructing the model to think and reason within that linguistic and
  cultural context. This applies to both the standard relevance prompt and the
  controversy/issue prompt, and **supersedes** the previous French/English
  template split (sprint-multilang "D7"). The yes/no parser still accepts
  oui/non and yes/no.
- Settings: new `openrouter_issue_mode` (env `MWI_OPENROUTER_ISSUE_MODE`,
  default `false`).

### Added — Multi-API Search Router (sprint-searchrouter)

- New `mwi/search/` package — orchestrates URL collection across 5 providers:
  SearXNG (self-hosted, primary), Brave, Serper, SerpAPI, Tavily.
- Two orchestration strategies: `fallback` (preserve quotas) and `parallel`
  (triangulation — Rogers, *Doing Digital Methods*, 2019).
- New CLI verbs `python mywi.py search {run,list,usage,check}`.
  - `search run --land=… --query=…` — execute a search and seed Expressions.
  - `search list --land=…` — list past queries.
  - `search usage --land=…` — aggregate per-provider usage report.
  - `search check` — display configured/unconfigured providers.
- New tables `searchquery` and `searchresultlog` (migration `010_add_search_tables.py`).
  Reproducibility (JOSS): every collection persists query text, strategy,
  language, language, and per-provider usage report.
- Docker Compose stack for self-hosted SearXNG (`docker/searxng/`).
- Documentation: `docs/searxng_setup.md`, `docs/search_router.md`,
  `docs/search_router_architecture.md`.
- Settings: `SEARXNG_BASE_URL`, `BRAVE_API_KEY`, `SERPER_API_KEY`,
  `SERPAPI_API_KEY`, `TAVILY_API_KEY`, `SEARCH_DEFAULT_STRATEGY`,
  `SEARCH_PROVIDER_TIMEOUT`. All optional — adapters with no key are
  silently skipped.
- 81 new tests (`tests/test_17` → `tests/test_25`), 89 % coverage on
  `mwi/search/`. One additional integration test is skipped by design
  when no live SearXNG instance is reachable.

### Changed

- `mwi/search.py` (the historical SerpAPI engine router for `land urlist`)
  was renamed to `mwi/serpapi_router.py` to free the `mwi/search/` package
  namespace. Public behaviour preserved — `core.SerpApiError` and
  `core.fetch_serpapi_url_list` aliases unchanged.
- `tests/test_16_search_router.py` renamed to `tests/test_16_serpapi_router.py`.

### Notes for users

- `land urlist` (single-engine SerpAPI) is **preserved** — both flows can
  coexist. New deployments should prefer `search run` (multi-provider,
  journaled, JOSS-compliant).
