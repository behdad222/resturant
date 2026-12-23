#!/usr/bin/env bash

set -Eeuo pipefail

# ==========================================
# Configuration (override via env vars)
# ==========================================

HUGO_VERSION="${HUGO_VERSION:-0.171.1}"
DART_SASS_VERSION="${DART_SASS_VERSION:-1.108.2}"

BASE_DIR="${BASE_DIR:-$HOME/hiran}"
REPO_DIR="${REPO_DIR:-$BASE_DIR/repo}"
TARGET_DIR="${TARGET_DIR:-$BASE_DIR/public}"
REPO_URL="${REPO_URL:-https://github.com/behdad222/resturant.git}"
BRANCH="${BRANCH:-main}"

LOCAL_BIN="$HOME/.local/bin"
LOCAL_DIR="$HOME/.local"

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()   { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; }

# ==========================================
# Detect architecture
# ==========================================

ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|amd64)
        HUGO_ARCH="amd64"
        SASS_ARCH="x64"
        ;;
    aarch64|arm64)
        HUGO_ARCH="arm64"
        SASS_ARCH="arm64"
        ;;
    *)
        error "Unsupported architecture: $ARCH"
        exit 1
        ;;
esac

log "Detected architecture: $ARCH (hugo=$HUGO_ARCH, sass=$SASS_ARCH)"

# ==========================================
# Check required tools
# ==========================================

for cmd in git curl tar; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        error "Required command not found: $cmd"
        exit 1
    fi
done

mkdir -p "$LOCAL_BIN" "$BASE_DIR" "$TARGET_DIR"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

# ==========================================
# 1. Install Hugo Extended
# ==========================================

HUGO_URL="https://github.com/gohugoio/hugo/releases/download/v${HUGO_VERSION}/hugo_extended_${HUGO_VERSION}_linux-${HUGO_ARCH}.tar.gz"

log "Downloading Hugo Extended v${HUGO_VERSION}..."
curl -fL --retry 5 --retry-delay 3 -C - "$HUGO_URL" -o "$TMP_DIR/hugo.tar.gz"

tar -xzf "$TMP_DIR/hugo.tar.gz" -C "$TMP_DIR" hugo
install -m 755 "$TMP_DIR/hugo" "$LOCAL_BIN/hugo"

log "Installed Hugo: $("$LOCAL_BIN/hugo" version)"

# ==========================================
# 2. Install Dart Sass
# ==========================================

SASS_URL="https://github.com/sass/dart-sass/releases/download/${DART_SASS_VERSION}/dart-sass-${DART_SASS_VERSION}-linux-${SASS_ARCH}.tar.gz"

log "Downloading Dart Sass v${DART_SASS_VERSION}..."
curl -fL --retry 5 --retry-delay 3 -C - "$SASS_URL" -o "$TMP_DIR/dart-sass.tar.gz"

rm -rf "$LOCAL_DIR/dart-sass"
tar -xzf "$TMP_DIR/dart-sass.tar.gz" -C "$LOCAL_DIR"

cat > "$LOCAL_BIN/sass" <<'EOF'
#!/usr/bin/env bash
exec "$HOME/.local/dart-sass/sass" "$@"
EOF
chmod 755 "$LOCAL_BIN/sass"

log "Installed Dart Sass: $("$LOCAL_BIN/sass" --version)"

# ==========================================
# 3. Ensure PATH in shell profile
# ==========================================

PATH_LINE='export PATH="$HOME/.local/bin:$HOME/.local/dart-sass:$PATH"'
for rc in "$HOME/.bashrc" "$HOME/.profile"; do
    if [ -f "$rc" ] && ! grep -Fq '.local/bin' "$rc"; then
        echo "" >> "$rc"
        echo "$PATH_LINE" >> "$rc"
        log "Added ~/.local/bin to $rc"
    fi
done

export PATH="$LOCAL_BIN:$LOCAL_DIR/dart-sass:$PATH"

# ==========================================
# 4. Clone repository (with submodules)
# ==========================================

if [ -d "$REPO_DIR/.git" ]; then
    warn "Repository already exists at $REPO_DIR — skipping clone."
else
    log "Cloning repository into $REPO_DIR..."
    git clone --branch "$BRANCH" --recurse-submodules "$REPO_URL" "$REPO_DIR"
fi

chmod +x "$REPO_DIR/scripts/server-build.sh" 2>/dev/null || true

# ==========================================
# Done
# ==========================================

echo
log "======================================"
log "SERVER SETUP COMPLETED"
log "======================================"
log "Repo dir:   $REPO_DIR"
log "Target dir: $TARGET_DIR"
log "Next step:  run $REPO_DIR/scripts/server-build.sh"
