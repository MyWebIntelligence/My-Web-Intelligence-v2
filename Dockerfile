# Four stages: what builds (SQLite, Node packages, Python environment) stays out of
# the image that runs.
#
# Every image is named by the digest of its multi-architecture index (arm64 and
# amd64), so two builds start from the same bytes. The security fixes of Debian,
# Python and Node come with a new digest only: to take them, read the digest of the
# tag, write it here, then `make image` and `make image-check`:
#   docker buildx imagetools inspect python:3.11-slim-bookworm
# Debian removes the superseded versions of its packages, so `apt-get install`
# names none: it takes the current ones of the distribution.
ARG PYTHON_IMAGE=python:3.11-slim-bookworm@sha256:239247b4474bd06f64928957080b8b3f0e6b889288c1d1c9cbe77ad489628254

# --- SQLite, from the official source ----------------------------------------
# Debian 12 stays on 3.40.1, which can corrupt a WAL database when two connections
# write or checkpoint at the same instant (fixed in 3.51.3, sqlite.org/wal.html).
# To change version: the three values below, from sqlite.org/download.html.
ARG SQLITE_VERSION=3.55.0
FROM ${PYTHON_IMAGE} AS sqlite
ARG SQLITE_ARCHIVE=2026/sqlite-amalgamation-3550000.zip
ARG SQLITE_SHA3_256=d1ae05ff834bde94ce8d795034d3727ea12fae09711b96703539ba580b824214
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev
WORKDIR /build
RUN python -c "import hashlib, io, urllib.request, zipfile; \
data = urllib.request.urlopen('https://sqlite.org/$SQLITE_ARCHIVE', timeout=60).read(); \
found = hashlib.sha3_256(data).hexdigest(); \
assert found == '$SQLITE_SHA3_256', found; \
zipfile.ZipFile(io.BytesIO(data)).extractall()"
# The options of the Debian library, so that only the version changes. Left out:
# UPDATE_DELETE_LIMIT, which the amalgamation cannot take and no query uses.
RUN mkdir -p /opt/sqlite/lib && gcc -O2 -g0 -fPIC -shared -Wl,-soname,libsqlite3.so.0 \
      -DSQLITE_ENABLE_COLUMN_METADATA -DSQLITE_ENABLE_DBSTAT_VTAB \
      -DSQLITE_ENABLE_FTS3 -DSQLITE_ENABLE_FTS3_PARENTHESIS \
      -DSQLITE_ENABLE_FTS3_TOKENIZER -DSQLITE_ENABLE_FTS4 -DSQLITE_ENABLE_FTS5 \
      -DSQLITE_ENABLE_LOAD_EXTENSION -DSQLITE_ENABLE_MATH_FUNCTIONS \
      -DSQLITE_ENABLE_PREUPDATE_HOOK -DSQLITE_ENABLE_RTREE -DSQLITE_ENABLE_SESSION \
      -DSQLITE_ENABLE_STMTVTAB -DSQLITE_ENABLE_UNLOCK_NOTIFY \
      -DSQLITE_LIKE_DOESNT_MATCH_BLOBS -DSQLITE_MAX_VARIABLE_NUMBER=250000 \
      -DSQLITE_OMIT_LOOKASIDE -DSQLITE_SECURE_DELETE -DSQLITE_SOUNDEX \
      -DSQLITE_THREADSAFE=1 -DSQLITE_USE_URI -DHAVE_ISNAN \
      sqlite-amalgamation-*/sqlite3.c -o /opt/sqlite/lib/libsqlite3.so.0 -lm -ldl -lpthread

# --- mercury-parser, on a maintained Node -----------------------------------
# The whole tree comes from scripts/mercury/package-lock.json, each archive checked
# against its digest, and no script of a package runs. difflib, which Mercury asks of
# a GitHub branch, is fixed there on a commit, as an archive: git is not needed.
FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS mercury
WORKDIR /opt/mercury
COPY scripts/mercury/package.json scripts/mercury/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund

# --- Python environment, from the lockfile ----------------------------------
FROM ${PYTHON_IMAGE} AS python-env

# uv binary (pinned for reproducibility) — drives dependency install from uv.lock.
COPY --from=ghcr.io/astral-sh/uv:0.11.23@sha256:d0a0a753ab981624b49c97abc98821c1c09f4ca69d1ef5cee69c501be3d88479 /uv /uvx /usr/local/bin/

# Compiler and headers, for a dependency without a wheel on this platform.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libjpeg-dev libwebp-dev libopenjp2-7-dev libtiff-dev \
    zlib1g-dev libxml2-dev libxslt1-dev

WORKDIR /app

# - compile bytecode for faster container startup
# - copy link mode (bind mounts are unavailable across image layers)
# - never download a managed interpreter; use the image's system Python 3.11
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

# package=false → uv installs deps only and does not need the source tree.
# WITH_ML=1 adds the optional ML extras (FAISS + transformers/torch).
COPY pyproject.toml uv.lock .python-version ./
ARG WITH_ML=0
RUN uv sync --locked --no-dev $([ "$WITH_ML" = "1" ] && echo "--extra ml")

# --- The image that runs ----------------------------------------------------
FROM ${PYTHON_IMAGE}

# Shared libraries of the Node binary and of Pillow/lxml built from source.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libstdc++6 libjpeg62-turbo libwebp7 libwebpmux3 libwebpdemux2 \
    libopenjp2-7 libtiff6 libxml2 libxslt1.1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=mercury /usr/local/bin/node /usr/local/bin/node
COPY --from=mercury /opt/mercury/node_modules /opt/mercury/node_modules
RUN ln -s /opt/mercury/node_modules/@postlight/mercury-parser/cli.js /usr/local/bin/mercury-parser

WORKDIR /app
COPY --from=python-env /app/.venv /app/.venv

# The project venv on PATH, so `python mywi.py` resolves to it unchanged.
ENV PATH="/app/.venv/bin:$PATH"

# ENV PATH covers exec-form entrypoints and `docker compose exec mwi python ...`,
# but a login shell (the `mwi-run` service uses entrypoint ["bash","-lc"]) re-sources
# /etc/profile and would clobber PATH. Export the venv via profile.d so login shells
# resolve `python` to the project venv too — keeps docker-compose.yml unchanged.
RUN printf '%s\n' 'export PATH="/app/.venv/bin:$PATH"' > /etc/profile.d/10-uv-venv.sh

# Data read at run time live outside /root, which the runtime account cannot
# read: the NLTK tokenizers and, when built with them, the Playwright browsers.
ENV NLTK_DATA=/usr/share/nltk_data \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# The tokenizers at a fixed revision of nltk_data, checked before they are unpacked:
# with them in the image, nothing is downloaded at run time. To change revision, take
# a commit of github.com/nltk/nltk_data and the two digests of its index.xml.
ARG NLTK_DATA_REVISION=550b6625bcef1f2abff2ff770a5a0d272c9c6b2a
ARG PUNKT_SHA256=51c3078994aeaf650bfc8e028be4fb42b4a0d177d41c012b6a983979653660ec
ARG PUNKT_TAB_SHA256=e57f64187974277726a3417ca6f181ec5403676c717672eef6a748a7b20e0106
RUN for archive in "punkt:$PUNKT_SHA256" "punkt_tab:$PUNKT_TAB_SHA256"; do \
      python -c "import hashlib, io, urllib.request, zipfile; \
name, expected = '$archive'.split(':'); \
base = 'https://raw.githubusercontent.com/nltk/nltk_data/$NLTK_DATA_REVISION'; \
data = urllib.request.urlopen(base + '/packages/tokenizers/' + name + '.zip', timeout=60).read(); \
found = hashlib.sha256(data).hexdigest(); \
assert found == expected, (name, found); \
zipfile.ZipFile(io.BytesIO(data)).extractall('$NLTK_DATA/tokenizers')" || exit 1; \
    done

# The context holds the runtime entries only (.dockerignore, deny by default).
COPY . .

# settings.py comes from the template, never from the host; its values come
# from the environment. A personal settings.py can be mounted read-only over
# it.
COPY settings-example.py settings.py

# Optionally install Chromium with its system libraries, into
# PLAYWRIGHT_BROWSERS_PATH. --with-deps runs apt-get: root only, so here,
# before USER; there is no install step left inside the container.
ARG WITH_PLAYWRIGHT_BROWSERS=0
RUN if [ "$WITH_PLAYWRIGHT_BROWSERS" = "1" ]; then \
      python -m playwright install --with-deps chromium \
      && rm -rf /var/lib/apt/lists/*; \
    fi

# SQLite built above. 00-: its folder is searched before that of the system library,
# whatever the architecture. After Chromium, whose libraries could bring Debian's
# back; the build stops if Python still loads another version.
COPY --from=sqlite /opt/sqlite/lib/libsqlite3.so.0 /opt/sqlite/lib/libsqlite3.so.0
ARG SQLITE_VERSION
RUN echo /opt/sqlite/lib > /etc/ld.so.conf.d/00-sqlite.conf && ldconfig \
    && python -c "import sqlite3; found = sqlite3.sqlite_version; \
assert found == '$SQLITE_VERSION', found"

# Non-root runtime, last: every step above runs as root. The code under /app
# stays owned by root, so it is not writable at run time; the account owns
# /app/data only, the mount point of the data folder. MYWI_UID defaults to
# 10001, the uid of the API image.
ARG MYWI_UID=10001
RUN useradd --uid "$MYWI_UID" --create-home mwi \
    && mkdir -p /app/data \
    && chown mwi /app/data
USER mwi

CMD ["tail", "-f", "/dev/null"]
