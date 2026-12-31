#!/bin/bash
# stream-remote — user-level Ollama install for the VLM task tier.
#
# Downloads the standalone linux-amd64 build into ~/ollama (no sudo,
# no package manager), writes a systemd --user service that keeps the
# API on localhost only, pulls the pointer model, and warms it once.
# The model loads on demand and evicts OLLAMA_KEEP_ALIVE after the
# last call — nothing sits resident eating VRAM.
#
#   deploy/linux/ollama.sh [model]
#
# Env overrides: OLLAMA_KEEP_ALIVE (default 10m), OLLAMA_CONTEXT_LENGTH
# (default 4096), OLLAMA_PORT (default 11434). GPU is detected by
# Ollama itself; a CUDA-capable card just works, CPU-only runs slower.
set -euo pipefail
MODEL="${1:-ahmadwaqar/holo-3.1:4b}"
# Small embed model the off-hours reviewer uses for semantic episode
# clustering (~274MB, only resident during a review run).
EMBED_MODEL="${2:-nomic-embed-text}"
KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-10m}"
CTX="${OLLAMA_CONTEXT_LENGTH:-4096}"
PORT="${OLLAMA_PORT:-11434}"
DEST="$HOME/ollama"
UNIT_DIR="$HOME/.config/systemd/user"
TARBALL="https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst"

[ "$(uname -s)" = "Linux" ] || { echo "linux-only: $(uname -s)" >&2; exit 1; }
[ "$(uname -m)" = "x86_64" ] || { echo "linux-amd64 only: $(uname -m)" >&2; exit 1; }
command -v curl >/dev/null || { echo "curl required" >&2; exit 1; }
command -v tar >/dev/null || { echo "tar required" >&2; exit 1; }
tar --zstd --version >/dev/null 2>&1 || { echo "tar with zstd support required" >&2; exit 1; }

mkdir -p "$DEST"
if [ ! -x "$DEST/bin/ollama" ]; then
    echo "-> downloading ollama to $DEST"
    curl -fsSL -o "$DEST/ollama.tar.zst" "$TARBALL"
    tar --zstd -xf "$DEST/ollama.tar.zst" -C "$DEST"
else
    echo "-> ollama already installed at $DEST"
fi
"$DEST/bin/ollama" --version | tail -1

mkdir -p "$UNIT_DIR"
cat > "$UNIT_DIR/ollama.service" <<EOF
[Unit]
Description=Ollama server
After=network-online.target

[Service]
ExecStart=%h/ollama/bin/ollama serve
ExecStartPost=/bin/sh -c "sleep 5; %h/ollama/bin/ollama run $MODEL warmup >/dev/null 2>&1; exit 0"
Restart=on-failure
RestartSec=3
Environment=OLLAMA_HOST=127.0.0.1:$PORT OLLAMA_KEEP_ALIVE=$KEEP_ALIVE OLLAMA_LOAD_TIMEOUT=5m OLLAMA_CONTEXT_LENGTH=$CTX OLLAMA_NUM_PARALLEL=1

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now ollama
sleep 2
systemctl --user is-active --quiet ollama || {
    echo "ollama.service failed to start:" >&2
    journalctl --user -u ollama -n 15 --no-pager >&2
    exit 1
}
curl -sf -m 5 "http://127.0.0.1:$PORT/api/version" >/dev/null

echo "-> pulling $MODEL (may take a while on first install)"
OLLAMA_HOST="127.0.0.1:$PORT" "$DEST/bin/ollama" pull "$MODEL"
OLLAMA_HOST="127.0.0.1:$PORT" "$DEST/bin/ollama" pull "$EMBED_MODEL"

# The user slice must outlive the login session for the service to
# survive reboots; linger is a root flag we cannot set ourselves.
if [ "$(loginctl show-user "$USER" -p Linger 2>/dev/null | cut -d= -f2)" != "yes" ]; then
    echo "NOTE: lingering is off — the service stops when you log out."
    echo "      enable with: sudo loginctl enable-linger $USER"
fi

echo "-> ollama serving $MODEL on 127.0.0.1:$PORT"
echo "   stream-remote reads STREAM_REMOTE_OLLAMA (default this URL),"
echo "   STREAM_REMOTE_MODEL (default $MODEL) and STREAM_REMOTE_EMBED_MODEL"
echo "   (default $EMBED_MODEL) — no env needed for defaults."
