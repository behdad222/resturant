#!/usr/bin/env bash

set -Eeuo pipefail

# ==========================================
# Configuration (override via env vars)
# ==========================================

BASE_DIR="${BASE_DIR:-$HOME/hiran}"
REPO_DIR="${REPO_DIR:-$BASE_DIR/repo}"
TARGET_DIR="${TARGET_DIR:-$BASE_DIR/public}"
BRANCH="${BRANCH:-main}"
LOCK_FILE="${LOCK_FILE:-/tmp/hiran-deploy.lock}"

export PATH="$HOME/.local/bin:$HOME/.local/dart-sass:$PATH"

IF_CHANGED=0
if [ "${1:-}" = "--if-changed" ]; then
    IF_CHANGED=1
fi

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()   { echo -e "${GREEN}[INFO]${NC} $(date '+%Y-%m-%d %H:%M:%S') $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $(date '+%Y-%m-%d %H:%M:%S') $1"; }
error() { echo -e "${RED}[ERROR]${NC} $(date '+%Y-%m-%d %H:%M:%S') $1"; }

# ==========================================
# Prevent overlapping runs
# ==========================================

if command -v flock >/dev/null 2>&1; then
    exec 9>"$LOCK_FILE"
    if ! flock -n 9; then
        warn "Another deployment is already running. Exiting."
        exit 0
    fi
fi

# ==========================================
# Check dependencies & repo
# ==========================================

for cmd in git hugo sass; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        error "$cmd not found in PATH ($PATH). Run scripts/server-setup.sh first."
        exit 1
    fi
done

if [ ! -d "$REPO_DIR/.git" ]; then
    error "Git repository not found at $REPO_DIR. Run scripts/server-setup.sh first."
    exit 1
fi

cd "$REPO_DIR"

# ==========================================
# Fetch & check changes
# ==========================================

OLD_REV="$(git rev-parse HEAD)"

log "Fetching latest changes from origin/$BRANCH..."
git fetch origin "$BRANCH"

NEW_REV="$(git rev-parse "origin/$BRANCH")"

if [ "$IF_CHANGED" -eq 1 ] && [ "$OLD_REV" = "$NEW_REV" ] && [ -f "$TARGET_DIR/index.html" ]; then
    log "No changes detected ($OLD_REV). Skipping build."
    exit 0
fi

log "Updating working tree: ${OLD_REV:0:7} -> ${NEW_REV:0:7}"
git reset --hard "origin/$BRANCH"

log "Updating submodules..."
git submodule sync --recursive
git submodule update --init --recursive

# ==========================================
# Build Hugo into temporary directory
# ==========================================

mkdir -p "$TARGET_DIR"
TMP_DIR="$(mktemp -d "${BASE_DIR}/public.tmp.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT

log "Building Hugo site..."
hugo --gc --minify --destination "$TMP_DIR"

if [ ! -f "$TMP_DIR/index.html" ]; then
    error "Build verification failed: index.html not found in $TMP_DIR"
    exit 1
fi

FILE_COUNT="$(find "$TMP_DIR" -type f | wc -l | tr -d ' ')"
BUILD_SIZE="$(du -sh "$TMP_DIR" | awk '{print $1}')"
log "Build succeeded ($FILE_COUNT files, $BUILD_SIZE)."

# ==========================================
# Publish locally (safe for Nginx & Docker bind mounts)
# ==========================================

# mktemp -d creates dirs with 0700; set web-readable permissions before syncing
chmod 755 "$TMP_DIR"
find "$TMP_DIR" -type d -exec chmod 755 {} +
find "$TMP_DIR" -type f -exec chmod 644 {} +

log "Syncing build to $TARGET_DIR..."
if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete --chmod=Du=rwx,Dg=rx,Do=rx,Fu=rw,Fg=r,Fo=r "$TMP_DIR/" "$TARGET_DIR/"
else
    # Fallback without rsync: keep directory inode intact
    find "$TARGET_DIR" -mindepth 1 -delete
    cp -a "$TMP_DIR/." "$TARGET_DIR/"
fi

chmod 755 "$TARGET_DIR"

log "Deployment completed successfully! (commit ${NEW_REV:0:7})"
