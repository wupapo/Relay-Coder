#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# RelayCoder + opencode.ai hybrid launcher
#
#  1. Starts the RelayCoder proxy server (background)
#  2. Waits for the proxy to be reachable
#  3. Launches opencode.ai pointed at the proxy
#  4. On exit: shuts down the proxy
# ─────────────────────────────────────────────────────────────────────────────
set -e

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROXY_PORT="${RELAYCODER_PROXY_PORT:-8000}"
PROXY_LOG="${REPO_ROOT}/logs/proxy.log"
PID_FILE="/tmp/relaycoder-proxy.pid"
PY="${RELAYCODER_PYTHON:-/usr/local/bin/python3}"

mkdir -p "$(dirname "$PROXY_LOG")"

cleanup() {
  if [ -f "$PID_FILE" ]; then
    PID="$(cat "$PID_FILE")"
    if kill -0 "$PID" 2>/dev/null; then
      echo "[start_hybrid] Stopping proxy (pid $PID)..."
      kill "$PID" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
  fi
}
trap cleanup EXIT INT TERM

# 1. Start proxy
echo "[start_hybrid] Starting RelayCoder proxy on port $PROXY_PORT..."
cd "$REPO_ROOT"
PYTHONPATH="$REPO_ROOT" "$PY" -m relaycoder.proxy --port "$PROXY_PORT" >"$PROXY_LOG" 2>&1 &
PROXY_PID=$!
echo "$PROXY_PID" > "$PID_FILE"
echo "[start_hybrid] Proxy pid=$PROXY_PID  log=$PROXY_LOG"

# 2. Wait for proxy to be reachable (up to 20s)
echo "[start_hybrid] Waiting for proxy /health..."
for i in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:${PROXY_PORT}/health" >/dev/null 2>&1; then
    echo "[start_hybrid] Proxy is up."
    break
  fi
  if ! kill -0 "$PROXY_PID" 2>/dev/null; then
    echo "[start_hybrid] ❌ Proxy died during startup. Tail of log:"
    tail -20 "$PROXY_LOG"
    exit 1
  fi
  sleep 0.5
done

# 3. Verify opencode is installed
if ! command -v opencode >/dev/null 2>&1; then
  echo
  echo "[start_hybrid] ❌ opencode.ai is not installed."
  echo "    Install via:"
  echo "      brew install sst/tap/opencode"
  echo "    OR:"
  echo "      curl -fsSL https://opencode.ai/install | bash"
  echo "    OR:"
  echo "      npm install -g opencode-ai"
  exit 1
fi

# 3a. Pre-flight: ensure opencode can write its config directory.
# Common gotcha on macOS: ~/.config gets created by some installer with sudo,
# leaving it owned by root and unwritable to the user — opencode then crashes
# with EACCES: permission denied, mkdir '~/.config/opencode'.
OC_CFG_DIR="${HOME}/.config"
if [ -d "$OC_CFG_DIR" ] && [ ! -w "$OC_CFG_DIR" ]; then
  echo
  echo "[start_hybrid] ❌ ${OC_CFG_DIR} exists but is not writable by you."
  echo "    Current ownership:"
  ls -ld "$OC_CFG_DIR" | sed 's/^/      /'
  echo
  echo "    Fix with EITHER:"
  echo "      sudo chown -R \"\$USER\":staff ~/.config        # fixes everything in ~/.config"
  echo "    OR (narrower):"
  echo "      sudo mkdir -p ~/.config/opencode"
  echo "      sudo chown -R \"\$USER\":staff ~/.config/opencode"
  echo
  exit 1
fi
mkdir -p "${OC_CFG_DIR}/opencode" 2>/dev/null || true

# 4. Launch opencode using this folder's config
echo "[start_hybrid] Launching opencode.ai (config: $REPO_ROOT/opencode_hybrid/opencode.json)"
cd "$REPO_ROOT/opencode_hybrid"
opencode "$@"

# trap will cleanup on exit
