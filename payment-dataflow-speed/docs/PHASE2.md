# Phase 2: agent communication

This separate SPEED mode tests adapted communication between original agents.
Application source files remain unchanged. Fault injection is disabled.

## Actual routing

```text
LLM-controlled system driver
  -> original C# CartAgent service (add/read)
  -> test RPC gateway -> original RecommendationAgent -> RecommendationService
  -> original Go CheckoutAgent native LLM/tool workflow
       -> CartAgent-backed CartService
       -> gateway -> CurrencyAgent -> original currency implementation
       -> gateway -> PaymentAgent -> original PaymentService -> isolated MongoDB
       -> gateway -> EmailAgent original LangGraph -> original DummyEmailService
       -> checkout order persistence and cart clearing
```

Gateways implement the existing service protobuf contracts and invoke the original
agent methods internally. They are explicitly **test-only adaptations**, not
production communication paths. Each Python agent has its own OS process to avoid
collisions between unrelated `app` modules. Catalog and shipping are declared
fixtures. No real payment processor or SMTP email delivery is used.

The system driver never bypasses checkout to force payment/email. Missing native
tool calls remain failures. This mode is separate from the payment-independent
checkout suite, ordinary per-agent suites and payment metamorphic tests.

## Scenarios and oracles

Five baseline workflows cover single/multiple items, currency conversion, expired
payment and empty-cart rejection. The LLM generates further schema-validated cases,
chooses execute/inspect/finish, and analyzes checkpoints. Deterministic checks decide
verdicts. The existing native checkout tool loop and original email/cart LLM paths
still execute; explanations do not substitute for observed communication.

Checks include amount/currency preservation, agent request mapping, real payment
persistence and returned transaction ID, order/item/recipient propagation,
confirmation only after successful payment, cart clearing on success, and no
confirmation/order persistence after rejection. Expired-card and empty-cart rules
are explicit workflow requirements; confirm these against the intended product
contract before attributing a violation to application code.

The original email RPC has no generated subject/body fields. Item loss, fractional
total loss and disconnected generated content remain visible findings. Gateways
do not repair these gaps. Email mapping derives its total from the actual incoming
order's unit prices, quantities and shipping; fixtures never replace that data.

All events share a workflow test ID. A gateway also records a unique invocation
span ID and whether correlation came from metadata or a sequential active-test
fallback. Some native outbound clients do not propagate metadata, so execution
is strictly sequential; concurrent or distributed correlation is not claimed.
An execution error stops the phase-2 worker before it starts another workflow,
so timed-out work cannot be correlated with a later test by the active-ID fallback.

## Coverage and reports

The finite handoff-field catalog measures **observed boundaries** separately from
**preserved values**. Missing handoffs stay uncovered and fail mandatory workflow
checks. A boundary observed with corrupted data is not a successful handoff.
Some obligations are conditional (currency conversion and successful confirmation).
Aggregate counts describe the declared catalog, not all possible system paths.

Original agent/service statement CFGs still report definitions, uses and bounded
DU paths. Frame IDs are namespaced per event file to avoid mixing executions from
different processes. There is no claim of exhaustive whole-system/interprocedural
DU-path coverage. Boundary observations are not original source-level definitions.

Outputs go into `results/phase2-<timestamp>-<pid>/`:

- `dashboard.html` / `report.json`: per-workflow statuses, handoff checkpoints,
  original local coverage, LLM analysis and evidence.
- `communication.json`: ordered gateway events, finite boundary checks and summary.
- `execution_traces.json`, `coverage.json`, `generated_tests.json`, `llm_calls.json`.

Gateway/service logs remain under the matching `runtime/job-.../` folder. Payment
uses a unique `phase2_payment_<job>_<pid>` database in the job-local Mongo instance;
its name is recorded in report metadata. Original checkout persists its orders in
that isolated Mongo instance's existing checkout database.

The existing dashboard displays each boundary as an LKW-style checkpoint and
exposes the full communication timeline under the selected test's execution details.
These added checkpoints are labeled test boundaries, not original agent LKWs.

## SPEED execution

Transfer updated testing code while preserving `config.env`, prepared dependencies,
images, runtime and results. If the multi-agent native setup has already completed
and source fingerprints still match, no dependency reinstall or native rebuild is
needed. Otherwise prepare once using `bash speed/setup.sh`.

Inside an existing working GPU allocation, from `payment-dataflow-speed`:

```bash
bash speed/run-phase2.sh
```

Use `DF_ROUNDS="0"` for the five-baseline pilot, then restore the prior value for
other modes. Phase 2 uses the existing rounds/model settings. It requires four
additional loopback ports, default 50071-50074, configurable as
`DF_PHASE2_PAYMENT_PORT`, `DF_PHASE2_CURRENCY_PORT`, `DF_PHASE2_EMAIL_PORT`,
`DF_PHASE2_RECOMMENDATION_PORT`. Only one job should use these ports at a time.

Exit 0 = all checks passed; 1 = observed violations; 2 = execution/analysis
incomplete. Prior checkout/payment findings may recur; connecting agents does
not guarantee they pass. GPU-container startup issues on SPEED still need a
working cluster configuration. Local validation is synthetic only.
