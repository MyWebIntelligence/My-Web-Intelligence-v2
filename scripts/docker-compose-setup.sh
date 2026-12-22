#!/usr/bin/env bash
# ===========================================================================
# MyWebIntelligence - Docker Compose Quick Setup
# ===========================================================================
#
# This script provides a streamlined setup for MyWI using Docker Compose.
# It automates common installation tasks with sensible defaults.
#
# Usage:
#   ./scripts/docker-compose-setup.sh [LEVEL]
#
# LEVEL (optional):
#   basic - Core functionality only (default)
#   api   - Basic + external APIs (SerpAPI, SEO Rank, OpenRouter)
#   llm   - Complete with ML/embeddings/NLI
#
# Examples:
#   ./scripts/docker-compose-setup.sh           # Basic installation
#   ./scripts/docker-compose-setup.sh api       # With APIs
#   ./scripts/docker-compose-setup.sh llm       # Full installation
#
# ===========================================================================

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Helper functions
info() {
    echo -e "${BLUE}ℹ${NC} $1"
}

success() {
    echo -e "${GREEN}✓${NC} $1"
}

error() {
    echo -e "${RED}✗${NC} $1"
}

warning() {
    echo -e "${YELLOW}⚠${NC} $1"
}

section() {
    echo ""
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    echo -e "${BLUE}$1${NC}"
    echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
}

# Banner
echo ""
echo "┌─────────────────────────────────────────────────┐"
echo "│  MyWebIntelligence - Docker Compose Setup      │"
echo "└─────────────────────────────────────────────────┘"
echo ""

# Parse arguments
LEVEL="${1:-basic}"

if [[ ! "$LEVEL" =~ ^(basic|api|llm)$ ]]; then
    error "Invalid level: $LEVEL"
    echo ""
    echo "Usage: $0 [basic|api|llm]"
    exit 1
fi

info "Installation level: $LEVEL"
echo ""

# Check prerequisites
section "Checking Prerequisites"

# Check Docker
if ! command -v docker &> /dev/null; then
    error "Docker not found"
    info "Install Docker Desktop from: https://www.docker.com/products/docker-desktop/"
    exit 1
fi
success "Docker installed"

# Check Docker Compose
if ! docker compose version &> /dev/null; then
    error "Docker Compose not found"
    info "Docker Compose comes with Docker Desktop"
    exit 1
fi
success "Docker Compose installed"

# Check Python (for interactive script)
if ! command -v python3 &> /dev/null && ! command -v python &> /dev/null; then
    warning "Python not found - will use manual .env setup"
    USE_PYTHON=false
else
    success "Python installed"
    USE_PYTHON=true
fi

# Step 1: Create .env file
section "Configuration Setup"

if [ -f .env ]; then
    warning ".env file already exists"
    read -p "Overwrite existing .env? [y/N] " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        info "Keeping existing .env"
    else
        # Backup existing .env
        BACKUP_FILE=".env.backup.$(date +%Y%m%d_%H%M%S)"
        cp .env "$BACKUP_FILE"
        success "Backed up to $BACKUP_FILE"

        # Run interactive setup
        if [ "$USE_PYTHON" = true ]; then
            info "Running interactive configuration..."
            python3 scripts/install-docker-compose.py --level="$LEVEL" || python scripts/install-docker-compose.py --level="$LEVEL"
        else
            info "Copying .env.example to .env"
            cp .env.example .env
            warning "Please edit .env manually to add your API keys"
        fi
    fi
else
    # No existing .env, create new one
    if [ "$USE_PYTHON" = true ]; then
        info "Running interactive configuration..."
        python3 scripts/install-docker-compose.py --level="$LEVEL" || python scripts/install-docker-compose.py --level="$LEVEL"
    else
        info "Copying .env.example to .env"
        cp .env.example .env

        # Set ML flag for LLM level
        if [ "$LEVEL" = "llm" ]; then
            sed -i.bak 's/MYWI_WITH_ML=0/MYWI_WITH_ML=1/' .env && rm .env.bak
        fi

        warning "Please edit .env manually to add your API keys"
    fi
fi

# Step 2: Create data directory
section "Data Directory Setup"

# Read HOST_DATA_DIR from .env, as data: the file holds values, it is never
# run. As for Docker Compose, the last `NAME=` or `NAME:` line counts, quotes
# and end-of-line comment are taken off, ~ is the home directory, and a value
# in quotes may go over several lines. Without such a line, the variable of the
# shell, then ./data. What Compose would read otherwise is refused.
DATA_DIR="${HOST_DATA_DIR:-}"
LINE_RE='^[[:space:]]*(export[[:space:]]+)?([^[:space:]=:#]+)[[:space:]]*[=:][[:space:]]*(.*)$'
FOUND="" VALUE="" UNCLOSED="" OPEN=""
closes() {  # does this text hold the quote $OPEN, other than escaped?
    local REST="${1//\\\\/}"
    [[ "${REST//\\$OPEN/}" == *"$OPEN"* ]]
}
if [ -f .env ]; then
    while IFS= read -r LINE || [ -n "$LINE" ]; do
        LINE="${LINE#$'\xef\xbb\xbf'}"      # the byte order mark of some editors
        if [ -n "$OPEN" ]; then             # inside a value of several lines
            if closes "$LINE"; then OPEN=""; fi
            continue
        fi
        if [[ ! "$LINE" =~ $LINE_RE ]]; then continue; fi
        NAME="${BASH_REMATCH[2]}" TEXT="${BASH_REMATCH[3]}"
        if [[ "$TEXT" == [\"\']* ]]; then
            OPEN="${TEXT:0:1}"
            if closes "${TEXT:1}"; then OPEN=""; fi
        fi
        if [ "$NAME" = "HOST_DATA_DIR" ]; then
            FOUND=1 VALUE="$TEXT" UNCLOSED="$OPEN"
        fi
    done < .env
fi
if [ -n "$FOUND" ]; then
    case "$VALUE" in        # UNSAFE: a variable, or an escape between quotes
        \'*) DATA_DIR="${VALUE#\'}"; DATA_DIR="${DATA_DIR%%\'*}"
             UNSAFE='\\$' ;;
        \"*) DATA_DIR="${VALUE#\"}"; DATA_DIR="${DATA_DIR%%\"*}"
             UNSAFE='\$|\\([abcfnrtv0\\]|$)' ;;
        *) DATA_DIR="${VALUE%% #*}"
           DATA_DIR="${DATA_DIR%"${DATA_DIR##*[![:space:]]}"}"
           UNSAFE='\$' ;;
    esac
    if [ -n "$UNCLOSED" ] || [[ "$DATA_DIR" =~ $UNSAFE ]]; then
        error "HOST_DATA_DIR in .env holds a variable, a \\ sequence or an open quote:"
        printf '  %s\n' "$VALUE"
        info "Write the full path on one line, with / between the folders"
        exit 1
    fi
    if [[ "$DATA_DIR" == "~" || "$DATA_DIR" == "~/"* ]]; then
        DATA_DIR="$HOME${DATA_DIR#\~}"
    fi
fi
DATA_DIR="${DATA_DIR:-./data}"
# Compose mounts this folder, even when the shell sets the variable otherwise.
export HOST_DATA_DIR="$DATA_DIR"

if [ ! -d "$DATA_DIR" ]; then
    mkdir -p "$DATA_DIR"
    success "Created data directory: $DATA_DIR"
else
    info "Data directory exists: $DATA_DIR"
fi

# Step 3: Build and start Docker Compose. The image makes its own
# settings.py from settings-example.py: none is needed on the host.
section "Building Docker Image"

info "This may take several minutes on first run..."
echo ""

# Build with appropriate flags
if docker compose up -d --build; then
    success "Docker Compose services built and started"
else
    error "Docker Compose build failed"
    exit 1
fi

# Step 4: Initialize the database, or migrate the one already there
section "Database Initialization"

# Wait for container to be ready
sleep 2

# db setup drops every table: it runs only when the data folder holds no
# database yet (no mwi.db, an empty one, or one without a land table). The
# file is read here by the Python of the host, read-only; without Python, a
# non-empty file counts as a database. A file that cannot be read is not
# set up either: db migrate then reports what is wrong with it.
DB_FILE="$DATA_DIR/mwi.db"
DB_STATE=new
if [ -s "$DB_FILE" ]; then
    DB_STATE=existing
    if [ "$USE_PYTHON" = true ]; then
        PYTHON_BIN="$(command -v python3 || command -v python)"
        DB_STATE="$("$PYTHON_BIN" -c '
import sqlite3, sys
from pathlib import Path
try:
    con = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True)
    land = con.execute("SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?",
                       ("table", "land")).fetchone()
    con.close()
except sqlite3.Error:
    land = True
print("existing" if land else "new")
' "$DB_FILE")"
    fi
fi

if [ "$DB_STATE" = new ]; then
    info "Initializing database..."
    if docker compose exec mwi python mywi.py db setup; then
        success "Database initialized"
    else
        error "Database initialization failed"
        exit 1
    fi
else
    info "Existing database kept: $DB_FILE (db migrate, not db setup)"
    if docker compose exec mwi python mywi.py db migrate; then
        success "Database migrated"
    else
        error "Database migration failed"
        exit 1
    fi
fi

# Step 5: Verify installation
section "Verification"

info "Checking installation..."
# Probe with `db migrate` (idempotent, succeeds on an empty database). The
# exit code reflects the outcome (A09). `land list` on a brand-new install
# prints "No land created" and exits 0, nothing to list being no failure;
# it used to exit 1 there, which is why it is not the probe.
if docker compose exec mwi python mywi.py db migrate &> /dev/null; then
    success "MyWI is running correctly"
else
    warning "MyWI may not be configured correctly"
fi

# Test APIs if configured
if [ "$LEVEL" = "api" ] || [ "$LEVEL" = "llm" ]; then
    info "Testing API connections..."
    docker compose exec mwi python scripts/test-apis.py --all || warning "Some API tests failed (may need configuration)"
fi

# Check ML environment for LLM level
if [ "$LEVEL" = "llm" ]; then
    info "Checking ML environment..."
    docker compose exec mwi python mywi.py embedding check || warning "ML environment may need configuration"
fi

# Final summary
section "Installation Complete!"

echo ""
success "MyWI is ready to use!"
echo ""

info "Data location: $DATA_DIR"
info "Container: mwi (running)"
echo ""

info "Next steps:"
echo "  1. Create a research land:"
echo "     docker compose exec mwi python mywi.py land create --name=\"MyResearch\" --desc=\"Description\""
echo ""
echo "  2. Add terms:"
echo "     docker compose exec mwi python mywi.py land addterm --land=\"MyResearch\" --terms=\"keyword1, keyword2\""
echo ""
echo "  3. Add URLs:"
echo "     docker compose exec mwi python mywi.py land addurl --land=\"MyResearch\" --urls=\"https://example.com\""
echo ""
echo "  4. Crawl URLs:"
echo "     docker compose exec mwi python mywi.py land crawl --name=\"MyResearch\""
echo ""

info "Management commands:"
echo "  docker compose up -d          # Start services"
echo "  docker compose down           # Stop services"
echo "  docker compose logs mwi       # View logs"
echo "  docker compose exec mwi bash  # Enter container"
echo ""

if [ "$LEVEL" = "llm" ]; then
    info "LLM features:"
    echo "  Generate embeddings:"
    echo "     docker compose exec mwi python mywi.py embedding generate --name=\"MyResearch\""
    echo ""
    echo "  Compute similarities:"
    echo "     docker compose exec mwi python mywi.py embedding similarity --name=\"MyResearch\" --method=cosine"
    echo ""
    echo "  Export pseudolinks:"
    echo "     docker compose exec mwi python mywi.py land export --name=\"MyResearch\" --type=pseudolinks"
    echo ""
fi

warning "Important:"
echo "  - Do NOT commit .env to version control (contains API keys)"
echo "  - Your data is persistent in: $DATA_DIR"
echo ""

success "Setup complete!"
echo ""
