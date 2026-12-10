# Checkout repair integration and independent verification

Original application source is never edited. Default `DF_CHECKOUT_VARIANT=repaired`
applies the labelled `checkout_repaired_v2` runtime-copy changes, derived from the
isolated debug experiment, to checkout in individual, metamorphic and Phase 2 runs.
Reports include the build variant and repair hashes. `source_unchanged` refers to
original source integrity, not unchanged runtime behavior or proof of a repair.

Repairs include tool-use prompt clarification, observed tool-response formats,
field-aware numeric arguments, bounded feedback, per-stage correction allowances,
completion/duplicate guards and product-by-product lookup checks before shipping
or payment. Corrections do not fabricate tool results. Independent assertions can
still fail for amounts, returned prices, downstream agents or incomplete workflows.

The individual checkout suite has ten control/challenge cases. A valid control is
not guaranteed to pass. Payment remains a success fixture, but checkout-owned charge
totals, unit prices, shipping and actual remaining cart are now checked independently.
Prices come from the original catalog; the declared shipping fixture is USD 5.
Conversion uses the catalog rate table with a 0.00001 tolerance for rounding.
This does not test PaymentService's own validation implementation.

Phase 2 still routes through real agent gateways, including PaymentAgent; it gains
the same independent arithmetic checks and per-product lookup assertions. Empty
and expired attempts are expected to produce FAILED attempt records, matching the
original server's unconditional audit insertion. They must not become successful
orders. Downstream payment/email defects are not silently repaired.

## SPEED update

Transfer this complete testing update into the existing payment-dataflow-speed
folder, preserving config.env, .venv, node_modules, images, caches and results.
Existing config files default to repaired automatically; no full setup download
is required for this code update. In an existing compute allocation:

```bash
cd "/speed-scratch/y_baskar/fall 2026/LLM-MAS-fault-dataflowtesting/payment-dataflow-speed"
source speed/environment.sh
load_modules
"$DF_ROOT/.venv/bin/python" -m checkout_repairs.test_checkout_controls
"$DF_ROOT/.venv/bin/python" -m checkout_repairs.test_oracles
"$DF_ROOT/.venv/bin/python" -m dataflow.prepare_native --root "$DF_ROOT" --repo "$DF_REPO"
bash speed/run-checkout.sh
bash speed/run-phase2.sh
```

Start Bash first (`bash`) if the login shell is csh/tcsh. Run commands sequentially;
the scripts share dedicated service ports. Other existing entry points remain:
`bash speed/run-all.sh`, `bash speed/run-all-metamorphic.sh`, and individual scripts.
Run Phase 2 only after checking the isolated suite's remaining failures.

For an unchanged checkout baseline, set `DF_CHECKOUT_VARIANT="original"` in
config.env, then rebuild before running. Switching variants or changing repairs
requires a rebuild. Verification rejects stale/mismatched builds. Repaired runs
can cover modified branches; their coverage must not be presented as unchanged
original-code certification. Helper internals remain outside the method catalog.

Local validation uses synthetic evidence only: Go agent/client/tool tests include
blocking shipping when one cart product is unpriced. Python controls verify the
contract and arithmetic assertions, including the observed USD 42.99 undercharge
versus expected USD 82.96. They do not establish that live SPEED experiments pass.

## Array response regression fix (repaired v2)

Validated textual tool requests may be a single object, consecutive objects, or
a JSON array, including supported fenced blocks. Arrays are flattened in their
original order only after validating all requests; no partial dispatch occurs.
Empty/malformed arrays, unknown tools, non-object arguments, duplicate top-level
request/argument keys, mixed final-order data, and batches above 16 are adapter
errors, not premature final-order responses. Native tool calls remain unchanged.
Independent product lookup arrays are permitted by the existing agent dispatcher;
dependent operation batches are still rejected before execution.

Regression tests reproduce the one-product and two-product arrays from job
1581344. Go agent, adapter and tool tests and 15 Python controls passed locally.
Live assertions, arithmetic expectations and recovery budgets are unchanged.
This fixes a compatibility-layer defect, not the separate incorrect-total or
empty-model-response issues. Effective context-window investigation is outstanding.

Transfer the updated testing files and rebuild via dataflow.prepare_native before
rerunning checkout. Verification rejects old repair hashes; no full dependency
setup is needed. Compare the same baseline cases, separately from generated ones.
