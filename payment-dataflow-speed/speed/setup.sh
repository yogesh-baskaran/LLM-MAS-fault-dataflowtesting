#!/usr/bin/env bash
# Run ONCE on an allocated compute node, not the submit node.
source "$(dirname -- "$0")/environment.sh"
require_compute
case "${1:-}" in
  "") ;;
  --multi-only) ;;
  *) echo 'Usage: bash speed/setup.sh [--multi-only]' >&2; exit 2 ;;
esac
load_modules
cd "$DF_ROOT"

prepare_payment() (
  for file in requirements.txt package.json service/instrument.cjs service/trace.cjs service/server.cjs tests/test-service.cjs dataflow/preflight.py; do
    if [[ ! -f "$DF_ROOT/$file" ]]; then
      printf 'Missing testing-project file: %s\nTransfer this file from your local payment-dataflow-speed folder to the same location on SPEED, then rerun setup.\n' "$DF_ROOT/$file" >&2
      exit 2
    fi
  done
  python3 -m venv "$DF_ROOT/.venv"
  "$DF_ROOT/.venv/bin/python" -m pip install -r "$DF_ROOT/requirements.txt"
  "$DF_ROOT/.venv/bin/python" -m pip freeze > runtime/python-environment.txt

  # HPC containers; no Docker daemon or root access needed on SPEED.
  [[ -f images/node.sif ]] || singularity pull images/node.sif docker://node:22.16.0-bookworm-slim
  [[ -f images/mongo.sif ]] || singularity pull images/mongo.sif docker://mongo:7.0
  if [[ -z "$OLLAMA_BIN" ]]; then
    [[ -f images/ollama.sif ]] || singularity pull images/ollama.sif docker://ollama/ollama:latest
  fi

  # Copy the service dependencies to the testing project before installing anything.
  mkdir -p runtime/payment-source
  cp "$DF_REPO/src/paymentservice/package.json" runtime/payment-source/package.json
  cp "$DF_REPO/src/paymentservice/package-lock.json" runtime/payment-source/package-lock.json
  cp -R "$DF_REPO/src/paymentservice/proto" runtime/payment-source/
  export SINGULARITYENV_npm_config_cache="$DF_ROOT/cache/npm"
  singularity exec --bind "$DF_ROOT:$DF_ROOT" --pwd "$DF_ROOT/runtime/payment-source" images/node.sif npm ci --ignore-scripts
  singularity exec --bind "$DF_ROOT:$DF_ROOT" --pwd "$DF_ROOT" images/node.sif npm install --ignore-scripts
  singularity exec --bind "$DF_ROOT:$DF_ROOT:rw","$DF_REPO/src:$DF_REPO/src:ro" --pwd "$DF_ROOT" images/node.sif node tests/test-service.cjs "$DF_REPO"

  # Pull model inside an allocation. No GPU inference or payment tests in setup.
  export OLLAMA_HOST="127.0.0.1:$DF_OLLAMA_PORT"
  export SINGULARITYENV_OLLAMA_HOST="$OLLAMA_HOST"
  export SINGULARITYENV_OLLAMA_MODELS="$OLLAMA_MODELS"
  "$DF_ROOT/.venv/bin/python" -m dataflow.preflight --ports "$DF_OLLAMA_PORT"
  if [[ -n "$OLLAMA_BIN" ]]; then
    "$OLLAMA_BIN" serve > runtime/ollama-setup.log 2>&1 &
  else
    singularity exec --bind "/speed-scratch/$USER:/speed-scratch/$USER" images/ollama.sif /bin/ollama serve > runtime/ollama-setup.log 2>&1 &
  fi
  DF_SETUP_PID=$!
  trap 'kill "$DF_SETUP_PID" 2>/dev/null || true; wait "$DF_SETUP_PID" 2>/dev/null || true' EXIT
  "$DF_ROOT/.venv/bin/python" -m dataflow.preflight --wait-url "http://$OLLAMA_HOST/api/tags" --attempts 120 --pid "$DF_SETUP_PID"
  if [[ -n "$OLLAMA_BIN" ]]; then
    "$OLLAMA_BIN" pull "$DF_MODEL"
  else
    singularity exec --bind "/speed-scratch/$USER:/speed-scratch/$USER" images/ollama.sif /bin/ollama pull "$DF_MODEL"
  fi
)

if [[ "${1:-}" != --multi-only ]]; then
  prepare_payment
fi

for file in dataflow/prepare_native.py instrumentation/go/instrument.go instrumentation/go/trace.go instrumentation/csharp/Instrument.cs instrumentation/csharp/Program.cs instrumentation/javascript/currency.cjs; do
 [[ -f "$DF_ROOT/$file" ]] || { printf 'Missing update file: %s\nTransfer the complete testing update before setup.\n' "$DF_ROOT/$file" >&2; exit 2; }
done
export SINGULARITYENV_GOPATH="$DF_ROOT/cache/go"
export SINGULARITYENV_GOCACHE="$DF_ROOT/cache/go-build"
export SINGULARITYENV_CGO_ENABLED=0
export SINGULARITYENV_DOTNET_CLI_HOME="$DF_ROOT/cache/dotnet"
export SINGULARITYENV_NUGET_PACKAGES="$DF_ROOT/cache/nuget"
[[ -f images/go.sif ]] || singularity pull images/go.sif docker://golang:1.25
[[ -f images/dotnet.sif ]] || singularity pull images/dotnet.sif docker://mcr.microsoft.com/dotnet/sdk:8.0
mkdir -p runtime/currency-source
cp "$DF_REPO/src/currencyservice/package.json" runtime/currency-source/
cp "$DF_REPO/src/currencyservice/package-lock.json" runtime/currency-source/
cp "$DF_REPO/src/currencyservice/server.js" runtime/currency-source/
cp -R "$DF_REPO/src/currencyservice/proto" runtime/currency-source/
cp -R "$DF_REPO/src/currencyservice/data" runtime/currency-source/
SINGULARITYENV_npm_config_cache="$DF_ROOT/cache/npm" singularity exec --bind "$DF_ROOT:$DF_ROOT" \
 --pwd "$DF_ROOT/runtime/currency-source" images/node.sif npm ci --ignore-scripts
"$DF_ROOT/.venv/bin/python" -B -m dataflow.prepare_native --root "$DF_ROOT" --repo "$DF_REPO"
sha256sum images/*.sif > runtime/container-sha256.txt
echo 'Setup complete. To run all individual agent suites: bash speed/run-all.sh'
