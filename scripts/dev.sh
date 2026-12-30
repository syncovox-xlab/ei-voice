#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -d ".venv" ]]; then
  echo "[ei-voice] Creating Python virtualenv .venv ..."
  python3 -m venv .venv
  .venv/bin/pip install -e "packages/protocol[dev]" -e "packages/core[dev]" -e "packages/sim-mock[dev]"
fi

source .venv/bin/activate
export EI_REPLAYS_DIR="${EI_REPLAYS_DIR:-$ROOT_DIR/replays_runtime}"
mkdir -p "$EI_REPLAYS_DIR"

pids=()
cleanup() {
  echo ""
  echo "[ei-voice] Shutting down services..."
  for pid in "${pids[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "[ei-voice] Starting ei-core on http://127.0.0.1:8000 ..."
uvicorn ei_core.server:create_app --factory --host 0.0.0.0 --port 8000 &
pids+=("$!")
sleep 1

echo "[ei-voice] Starting zero-GPU sim-mock (20Hz) ..."
ei-sim-mock --core-ws-url ws://127.0.0.1:8000/ws/body &
pids+=("$!")

echo "[ei-voice] Starting 3-pane Web Console on http://127.0.0.1:5173 ..."
(cd web && npm run dev) &
pids+=("$!")

wait
