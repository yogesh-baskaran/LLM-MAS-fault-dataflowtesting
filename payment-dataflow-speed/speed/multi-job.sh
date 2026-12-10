#!/encs/bin/bash
DF_ALLOCATED_TMP="${TMPDIR:-}"
source "$(dirname -- "$0")/environment.sh"
require_compute
load_modules
DF_PHASE2=0
if [[ "${1:-}" == phase2 ]]; then DF_PHASE2=1; fi
DF_METAMORPHIC_ARGS=()
case "${2:-standard}" in
  standard) ;;
  metamorphic) DF_METAMORPHIC_ARGS=(--metamorphic) ;;
  *) echo 'Unknown experiment mode.' >&2; exit 2 ;;
esac
if [[ "$DF_PHASE2" == 1 && ${#DF_METAMORPHIC_ARGS[@]} -gt 0 ]]; then
  echo 'Phase 2 and agent-level metamorphic testing are separate modes.' >&2; exit 2
fi
cd "$DF_ROOT"
export PYTHONDONTWRITEBYTECODE=1
export FAULT_MODE=NONE
export BOUNDARY_EVENTS_ENABLED=0
unset BOUNDARY_EVENTS_FILE
DF_PYTHON="$DF_ROOT/.venv/bin/python"
DF_JOB_RUNTIME="$DF_ROOT/runtime/job-$SLURM_JOB_ID-$(date -u +%Y%m%dT%H%M%SZ)-$$"
export DF_ACTIVE_TEST="$DF_JOB_RUNTIME/active-test.txt"
export SINGULARITYENV_DF_ACTIVE_TEST="$DF_ACTIVE_TEST"
mkdir -p "$DF_JOB_RUNTIME/service" "$DF_JOB_RUNTIME/mongo"
DF_MONGO_DATA="$DF_JOB_RUNTIME/mongo"
if [[ -n "$DF_ALLOCATED_TMP" && -d "$DF_ALLOCATED_TMP" && -w "$DF_ALLOCATED_TMP" && "$DF_ALLOCATED_TMP" != /speed-scratch/* ]]; then
  DF_MONGO_DATA="$DF_ALLOCATED_TMP/payment-dataflow-$SLURM_JOB_ID-$$/mongo"
  mkdir -p "$DF_MONGO_DATA"
fi
export DF_PAYMENT_SOURCE="$DF_ROOT/runtime/payment-source"
export DF_SERVICE_EVENTS="$DF_JOB_RUNTIME/service-events.jsonl"
export DF_PAYMENT_PORT
export OLLAMA_HOST="127.0.0.1:$DF_OLLAMA_PORT"
export OLLAMA_NUM_PARALLEL=1 OLLAMA_MAX_LOADED_MODELS=1
export SINGULARITYENV_OLLAMA_HOST="$OLLAMA_HOST"
export SINGULARITYENV_OLLAMA_MODELS="$OLLAMA_MODELS"
export SINGULARITYENV_OLLAMA_NUM_PARALLEL=1
export SINGULARITYENV_OLLAMA_MAX_LOADED_MODELS=1
export SINGULARITYENV_NODE_PATH="$DF_PAYMENT_SOURCE/node_modules"
export SINGULARITYENV_DF_PAYMENT_SOURCE="$DF_PAYMENT_SOURCE"
export SINGULARITYENV_DF_SERVICE_EVENTS="$DF_SERVICE_EVENTS"
export SINGULARITYENV_DF_PAYMENT_PORT="$DF_PAYMENT_PORT"

# Each job owns its listeners. A collision fails before any service starts.
"$DF_PYTHON" -m dataflow.preflight --ports "$DF_PAYMENT_PORT" "$DF_MONGO_PORT" "$DF_OLLAMA_PORT" "$DF_CART_PORT" "$DF_CURRENCY_PORT" "$DF_EMAIL_PORT" "$DF_RECOMMENDATION_PORT" "$DF_CHECKOUT_PORT" "$DF_CATALOG_PORT" "$DF_SHIPPING_PORT"
if [[ "$DF_PHASE2" == 1 ]]; then
  "$DF_PYTHON" -m dataflow.preflight --ports "$DF_PHASE2_PAYMENT_PORT" "$DF_PHASE2_CURRENCY_PORT" "$DF_PHASE2_EMAIL_PORT" "$DF_PHASE2_RECOMMENDATION_PORT"
fi
nvidia-smi -L > "$DF_JOB_RUNTIME/gpu.txt"
nvidia-smi > "$DF_JOB_RUNTIME/gpu-details.txt"
cp runtime/container-sha256.txt runtime/python-environment.txt "$DF_JOB_RUNTIME/"
cmp "$DF_REPO/src/paymentservice/package.json" "$DF_PAYMENT_SOURCE/package.json" || { echo 'Service dependencies changed; rerun setup.sh.' >&2; exit 2; }
cmp "$DF_REPO/src/paymentservice/proto/demo.proto" "$DF_PAYMENT_SOURCE/proto/demo.proto" || { echo 'Service proto changed; rerun setup.sh.' >&2; exit 2; }
singularity exec --bind "$DF_ROOT:$DF_ROOT:rw","$DF_REPO/src:$DF_REPO/src:ro" --pwd "$DF_ROOT" images/node.sif \
  node service/instrument.cjs "$DF_REPO/src/paymentservice/charge.js" "$DF_JOB_RUNTIME/service"

DF_OWNED_PIDS=()
cleanup() {
  for pid in "${DF_OWNED_PIDS[@]}"; do kill "$pid" 2>/dev/null || true; done
  for pid in "${DF_OWNED_PIDS[@]}"; do wait "$pid" 2>/dev/null || true; done
  if [[ "$DF_MONGO_DATA" != "$DF_JOB_RUNTIME/mongo" ]]; then
    cp -a "$DF_MONGO_DATA/." "$DF_JOB_RUNTIME/mongo/" || echo 'MongoDB archival failed; JSON results remain available.' >&2
  fi
}
trap cleanup EXIT
singularity exec --bind "$DF_ROOT:$DF_ROOT","$DF_MONGO_DATA:$DF_MONGO_DATA" images/mongo.sif mongod \
  --dbpath "$DF_MONGO_DATA" --bind_ip 127.0.0.1 --port "$DF_MONGO_PORT" \
  --logpath "$DF_JOB_RUNTIME/mongo.log" > "$DF_JOB_RUNTIME/mongo-console.log" 2>&1 &
DF_OWNED_PIDS+=("$!")
if [[ -n "$OLLAMA_BIN" ]]; then
  "$OLLAMA_BIN" serve > "$DF_JOB_RUNTIME/ollama.log" 2>&1 &
else
  singularity exec --nv --bind "/speed-scratch/$USER:/speed-scratch/$USER" images/ollama.sif /bin/ollama serve > "$DF_JOB_RUNTIME/ollama.log" 2>&1 &
fi
DF_OLLAMA_PID=$!
DF_OWNED_PIDS+=("$DF_OLLAMA_PID")
singularity exec --bind "$DF_ROOT:$DF_ROOT" --pwd "$DF_JOB_RUNTIME/service" images/node.sif \
  node server.cjs > "$DF_JOB_RUNTIME/paymentservice.log" 2>&1 &
DF_SERVICE_PID=$!
DF_OWNED_PIDS+=("$DF_SERVICE_PID")
"$DF_PYTHON" -m dataflow.preflight --wait-url "http://$OLLAMA_HOST/api/tags" --attempts 120 --pid "$DF_OLLAMA_PID"
"$DF_PYTHON" -m dataflow.preflight --wait-port "$DF_PAYMENT_PORT" --attempts 60 --pid "$DF_SERVICE_PID"
"$DF_PYTHON" -m dataflow.preflight --wait-port "$DF_MONGO_PORT" --attempts 60

# Additional services are job-local and sequentially correlated by test ID.
DF_SELECTED_AGENTS="${1:-all}"
if [[ "$DF_PHASE2" == 1 ]]; then DF_SELECTED_AGENTS=all; fi
"$DF_PYTHON" -c 'from dataflow.suite import select_agents; import sys; select_agents(sys.argv[1])' "$DF_SELECTED_AGENTS"
export DF_ACTIVE_TEST="$DF_JOB_RUNTIME/active-test.txt"
printf 'setup\n' > "$DF_ACTIVE_TEST"
export SINGULARITYENV_DF_ACTIVE_TEST="$DF_ACTIVE_TEST"
mkdir -p "$DF_JOB_RUNTIME/currency" "$DF_JOB_RUNTIME/cart" "$DF_JOB_RUNTIME/checkout"
export DF_CURRENCY_SOURCE="$DF_ROOT/runtime/currency-source"
for file in server.js package.json package-lock.json data/currency_conversion.json proto/demo.proto; do
 cmp "$DF_REPO/src/currencyservice/$file" "$DF_CURRENCY_SOURCE/$file" || { echo 'Currency source/dependencies changed; rerun setup-multi.sh.' >&2; exit 2; }
done
export DF_CURRENCY_ORIGINAL="$DF_CURRENCY_SOURCE/server.js"
export DF_CURRENCY_CATALOG="$DF_JOB_RUNTIME/currency/catalog.json"
export DF_CURRENCY_PORT
SINGULARITYENV_NODE_PATH="$DF_CURRENCY_SOURCE/node_modules" \
SINGULARITYENV_DF_SERVICE_EVENTS="$DF_JOB_RUNTIME/currency/events.jsonl" \
singularity exec --bind "$DF_ROOT:$DF_ROOT" --pwd "$DF_ROOT" images/node.sif \
 node instrumentation/javascript/currency.cjs > "$DF_JOB_RUNTIME/currency.log" 2>&1 &
DF_OWNED_PIDS+=("$!")
"$DF_PYTHON" -m dataflow.services --repo "$DF_REPO" --active-test "$DF_ACTIVE_TEST" \
 --events "$DF_JOB_RUNTIME/rpc.jsonl" --catalog-port "$DF_CATALOG_PORT" --shipping-port "$DF_SHIPPING_PORT" \
 --email-port "$DF_EMAIL_PORT" --recommendation-port "$DF_RECOMMENDATION_PORT" > "$DF_JOB_RUNTIME/services.log" 2>&1 &
DF_OWNED_PIDS+=("$!")
for port in "$DF_CURRENCY_PORT" "$DF_CATALOG_PORT" "$DF_SHIPPING_PORT" "$DF_EMAIL_PORT" "$DF_RECOMMENDATION_PORT"; do
 "$DF_PYTHON" -m dataflow.preflight --wait-port "$port" --attempts 60
done
case ",$DF_SELECTED_AGENTS," in
 *,cart,*|*,checkout,*|,all,)
  "$DF_PYTHON" -m dataflow.verify_native --root "$DF_ROOT" --repo "$DF_REPO"
  cp "$DF_ROOT/runtime/native/cart/catalog.json" "$DF_JOB_RUNTIME/cart/catalog.json"
  SINGULARITYENV_DF_NATIVE_EVENTS="$DF_JOB_RUNTIME/cart/events.jsonl" \
  SINGULARITYENV_DF_CART_PORT="$DF_CART_PORT" SINGULARITYENV_OLLAMA_URL="http://$OLLAMA_HOST" \
  SINGULARITYENV_OLLAMA_MODEL="$DF_MODEL" singularity exec --bind "$DF_ROOT:$DF_ROOT" \
    --pwd "$DF_ROOT/runtime/native/cart" images/dotnet.sif dotnet out/cartservice.dll > "$DF_JOB_RUNTIME/cart.log" 2>&1 &
  DF_OWNED_PIDS+=("$!")
  "$DF_PYTHON" -m dataflow.preflight --wait-port "$DF_CART_PORT" --attempts 90
 ;;
esac
DF_CHECKOUT_PAYMENT_TARGET="$DF_CATALOG_PORT"
DF_CHECKOUT_CURRENCY_TARGET="$DF_CURRENCY_PORT"
DF_CHECKOUT_EMAIL_TARGET="$DF_EMAIL_PORT"
if [[ "$DF_PHASE2" == 1 ]]; then
  DF_PHASE2_DATABASE="phase2_payment_${SLURM_JOB_ID}_$$"
  for DF_AGENT in payment currency emailservice recommendation; do
    case "$DF_AGENT" in
      payment) DF_AGENT_PORT="$DF_PHASE2_PAYMENT_PORT" ;;
      currency) DF_AGENT_PORT="$DF_PHASE2_CURRENCY_PORT" ;;
      emailservice) DF_AGENT_PORT="$DF_PHASE2_EMAIL_PORT" ;;
      recommendation) DF_AGENT_PORT="$DF_PHASE2_RECOMMENDATION_PORT" ;;
    esac
    "$DF_PYTHON" -B -m dataflow.interagent_bridge --agent "$DF_AGENT" --port "$DF_AGENT_PORT" \
      --repo "$DF_REPO" --runtime "$DF_JOB_RUNTIME" --active-test "$DF_ACTIVE_TEST" \
      --payment-port "$DF_PAYMENT_PORT" --currency-port "$DF_CURRENCY_PORT" --email-port "$DF_EMAIL_PORT" \
      --recommendation-port "$DF_RECOMMENDATION_PORT" --mongo-uri "mongodb://127.0.0.1:$DF_MONGO_PORT" \
      --database "$DF_PHASE2_DATABASE" --model "$DF_MODEL" --ollama-url "http://$OLLAMA_HOST" \
      > "$DF_JOB_RUNTIME/bridge-$DF_AGENT.log" 2>&1 &
    DF_BRIDGE_PID=$!
    DF_OWNED_PIDS+=("$DF_BRIDGE_PID")
    "$DF_PYTHON" -m dataflow.preflight --wait-port "$DF_AGENT_PORT" --attempts 90 --pid "$DF_BRIDGE_PID"
  done
  DF_CHECKOUT_PAYMENT_TARGET="$DF_PHASE2_PAYMENT_PORT"
  DF_CHECKOUT_CURRENCY_TARGET="$DF_PHASE2_CURRENCY_PORT"
  DF_CHECKOUT_EMAIL_TARGET="$DF_PHASE2_EMAIL_PORT"
fi
case ",$DF_SELECTED_AGENTS," in
 *,checkout,*|,all,)
  cp "$DF_ROOT/runtime/native/checkout/catalog.json" "$DF_JOB_RUNTIME/checkout/catalog.json"
  cp "$DF_ROOT/runtime/native/checkout-build.json" "$DF_JOB_RUNTIME/checkout/build.json"
  pushd "$DF_JOB_RUNTIME/checkout" >/dev/null
  DF_NATIVE_EVENTS="$DF_JOB_RUNTIME/checkout/events.jsonl" DF_CHECKOUT_PORT="$DF_CHECKOUT_PORT" \
  CART_SERVICE_ADDR="127.0.0.1:$DF_CART_PORT" PRODUCT_CATALOG_SERVICE_ADDR="127.0.0.1:$DF_CATALOG_PORT" \
  CURRENCY_SERVICE_ADDR="127.0.0.1:$DF_CHECKOUT_CURRENCY_TARGET" SHIPPING_SERVICE_ADDR="127.0.0.1:$DF_SHIPPING_PORT" \
  PAYMENT_SERVICE_ADDR="127.0.0.1:$DF_CHECKOUT_PAYMENT_TARGET" EMAIL_SERVICE_ADDR="127.0.0.1:$DF_CHECKOUT_EMAIL_TARGET" \
  OLLAMA_ADDR="http://$OLLAMA_HOST" OLLAMA_MODEL="$DF_MODEL" MONGO_URI="mongodb://127.0.0.1:$DF_MONGO_PORT" \
    "$DF_ROOT/runtime/native/checkout/checkout-agent" > "$DF_JOB_RUNTIME/checkout.log" 2>&1 &
  DF_OWNED_PIDS+=("$!")
  popd >/dev/null
  "$DF_PYTHON" -m dataflow.preflight --wait-port "$DF_CHECKOUT_PORT" --attempts 90
 ;;
esac
export DF_CART_PORT DF_CURRENCY_PORT DF_EMAIL_PORT DF_RECOMMENDATION_PORT DF_CHECKOUT_PORT DF_MONGO_PORT DF_OLLAMA_PORT DF_PAYMENT_PORT DF_MODEL DF_CONTEXT DF_ROUNDS DF_GENERATED_PER_ROUND DF_MAX_NODE_VISITS DF_MAX_PATHS
if [[ "$DF_PHASE2" == 1 ]]; then
  srun --overlap --ntasks=1 "$DF_PYTHON" -B -m dataflow.agent_worker --agent system \
    --repo "$DF_REPO" --runtime "$DF_JOB_RUNTIME" --active-test "$DF_ACTIVE_TEST" \
    --output "$DF_ROOT/results/phase2-$(date -u +%Y%m%dT%H%M%SZ)-$$" \
    --cart-port "$DF_CART_PORT" --checkout-port "$DF_CHECKOUT_PORT" --phase2-recommendation-port "$DF_PHASE2_RECOMMENDATION_PORT" \
    --phase2-payment-database "$DF_PHASE2_DATABASE" \
    --mongo-uri "mongodb://127.0.0.1:$DF_MONGO_PORT" --ollama-url "http://$OLLAMA_HOST" --model "$DF_MODEL" \
    --context "$DF_CONTEXT" --rounds "$DF_ROUNDS" --generated-per-round "$DF_GENERATED_PER_ROUND" \
    --max-paths "$DF_MAX_PATHS" --max-node-visits "$DF_MAX_NODE_VISITS"
else
  srun --overlap --ntasks=1 "$DF_PYTHON" -B -m dataflow.suite --root "$DF_ROOT" --repo "$DF_REPO" --runtime "$DF_JOB_RUNTIME" --agents "$DF_SELECTED_AGENTS" "${DF_METAMORPHIC_ARGS[@]}"
fi
