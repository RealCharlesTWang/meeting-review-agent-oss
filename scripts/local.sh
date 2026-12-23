#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
asr_dir="$repo_dir/services/asr"
backend_dir="$repo_dir/services/backend"
web_dir="$repo_dir/apps/web"
checkpoint="${ASR_MODEL_DIR:-$repo_dir/.local/models/moss-8bit}"
review_env="$backend_dir/.env.deepseek"

usage() {
  printf '%s\n' 'Usage: ./scripts/local.sh setup|start' \
    '  setup  Install dependencies, download MOSS weights, and build the frontend.' \
    '  start  Start local storage, the API, both workers, and the frontend.'
}

fail() {
  printf 'Error: %s\n' "$1" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null || fail "Install $1 and make it available on PATH."
}

checkpoint_ready() {
  [[ -s "$checkpoint/config.json" && -s "$checkpoint/tokenizer.json" ]] &&
    [[ -s "$checkpoint/model.safetensors" || -s "$checkpoint/model-00000-of-00001.safetensors" ]]
}

setup() {
  require_command npm
  uv sync --project "$asr_dir" --locked --python 3.13
  uv sync --project "$backend_dir" --locked --python 3.13
  if ! checkpoint_ready; then
    [[ -z "${ASR_MODEL_DIR:-}" ]] || fail "ASR_MODEL_DIR must point to a complete MLX checkpoint."
    uv run --project "$asr_dir" --locked hf download vanch007/mlx-MOSS-Transcribe-Diarize-8bit \
      --revision 7210aef739be6b9e068fba9b1d60369ec053655b \
      --local-dir "$checkpoint"
  fi
  (cd "$web_dir" && npm ci && NEXT_TELEMETRY_DISABLED=1 npm run build)
  printf '\n%s\n' 'Setup complete. Add your DeepSeek key, then run ./scripts/local.sh start.'
}

select_docker() {
  docker_cli=(docker)
  if ! docker version --format '{{.Server.Version}}' >/dev/null 2>&1; then
    if [[ -z "${DOCKER_CONTEXT:-}" && -z "${DOCKER_HOST:-}" ]] &&
      docker --context desktop-linux version --format '{{.Server.Version}}' >/dev/null 2>&1; then
      docker_cli+=(--context desktop-linux)
    else
      fail 'Start Docker and check that your local Docker context is connected.'
    fi
  fi
  "${docker_cli[@]}" compose version >/dev/null || fail 'Install Docker Compose v2.'
}

wait_for_http() {
  local service="$1" url="$2" pid="${3:-}" attempt
  for ((attempt = 0; attempt < 90; attempt++)); do
    if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
      fail "$service stopped during startup. See $log_dir."
    fi
    if curl --fail --silent --max-time 2 --noproxy '*' "$url" >/dev/null 2>&1; then
      return
    fi
    sleep 1
  done
  fail "$service did not become ready at $url."
}

start_component() {
  local name="$1" directory="$2"
  shift 2
  (cd "$directory" && exec "$@") >"$log_dir/$name.log" 2>&1 &
  last_pid=$!
  component_pids+=("$last_pid")
  component_names+=("$name")
}

stop_components() {
  local pid
  if [[ -n "${component_pids[0]-}" ]]; then
    kill "${component_pids[@]}" 2>/dev/null || true
    for pid in "${component_pids[@]}"; do
      wait "$pid" 2>/dev/null || true
    done
  fi
}

start() {
  local log_dir last_pid port index
  local component_pids=() component_names=()
  local review_command=(uv run --locked --no-sync)
  local docker_cli

  require_command docker
  require_command curl
  for port in 3000 8001 8002; do
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
      fail "Port $port is already in use. Stop the existing process before starting."
    fi
  done
  [[ -f "$web_dir/.next/BUILD_ID" ]] && checkpoint_ready ||
    fail 'Run ./scripts/local.sh setup first.'
  checkpoint="$(cd "$checkpoint" && pwd)"
  if [[ -f "$review_env" ]]; then
    review_command+=(--env-file "$review_env")
  fi
  if ! (cd "$backend_dir" && "${review_command[@]}" python -c '
from backend.config import Settings

key = Settings.from_env().deepseek_api_key
raise SystemExit(0 if key and key.get_secret_value().strip() else 1)
') >/dev/null 2>&1; then
    fail 'Run setup, then set BACKEND_DEEPSEEK_API_KEY in services/backend/.env.deepseek or export it.'
  fi

  select_docker
  "${docker_cli[@]}" compose -f "$backend_dir/compose.yaml" up -d --wait
  wait_for_http MinIO 'http://127.0.0.1:19000/minio/health/ready'
  (cd "$backend_dir" && uv run --locked --no-sync python -m backend.bootstrap)

  mkdir -p "$repo_dir/.local/logs"
  log_dir="$(mktemp -d "$repo_dir/.local/logs/session.XXXXXX")"
  trap 'stop_components' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM

  start_component asr "$asr_dir" env "ASR_MODEL_DIR=$checkpoint" HF_HUB_OFFLINE=1 \
    uv run --locked --no-sync uvicorn asr_service.app:create_app --factory --host 127.0.0.1 --port 8001 --workers 1
  wait_for_http ASR 'http://127.0.0.1:8001/healthz' "$last_pid"
  start_component backend "$backend_dir" uv run --locked --no-sync \
    uvicorn backend.app:create_app --factory --host 127.0.0.1 --port 8002
  wait_for_http Backend 'http://127.0.0.1:8002/healthz' "$last_pid"
  start_component transcription-worker "$backend_dir" uv run --locked --no-sync python -m backend.worker
  start_component review-worker "$backend_dir" "${review_command[@]}" python -m backend.analysis_worker
  start_component web "$web_dir" env NEXT_TELEMETRY_DISABLED=1 \
    node node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port 3000
  wait_for_http Web 'http://127.0.0.1:3000' "$last_pid"

  printf '\nOpen http://127.0.0.1:3000\nLogs: %s\nPress Ctrl-C to stop the local processes.\n' "$log_dir"
  while true; do
    for index in "${!component_pids[@]}"; do
      if ! kill -0 "${component_pids[$index]}" 2>/dev/null; then
        fail "${component_names[$index]} stopped. See $log_dir."
      fi
    done
    sleep 1
  done
}

case "${1:-}" in
  -h|--help)
    usage
    exit 0
    ;;
  setup|start) ;;
  *)
    usage >&2
    exit 2
    ;;
esac
[[ $# -eq 1 ]] || fail 'Expected one command. See ./scripts/local.sh --help.'
[[ "$(uname -s)" = Darwin && "$(uname -m)" = arm64 ]] ||
  fail 'Run this launcher on an Apple Silicon Mac using a native arm64 shell.'
require_command uv
require_command node
node -e 'const [major, minor] = process.versions.node.split(".").map(Number);
  process.exit(major > 20 || (major === 20 && minor >= 9) ? 0 : 1);' ||
  fail 'Install Node.js 20.9 or newer.'
cd "$repo_dir"
"$1"
