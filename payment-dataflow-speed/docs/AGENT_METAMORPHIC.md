# Agent-level metamorphic tests

Cart, currency, emailservice, recommendation and checkout each have three paired
baseline relationships. Payment retains its existing seven. This mode executes
original agents through existing test adapters and real service calls on SPEED;
application source and old results remain unchanged. Phase 2 is a separate mode.

| Agent | Relationships | Individual command |
| --- | --- | --- |
| Cart | Split/combined additions, reorder additions, clear twice | `bash speed/run-cart-metamorphic.sh` |
| Currency | Identity increment, double input, zero conversion | `bash speed/run-currency-metamorphic.sh` |
| Emailservice | Add 75 cents, add one item, confirmation to update | `bash speed/run-emailservice-metamorphic.sh` |
| Recommendation | Reorder context, duplicate context, get versus explain | `bash speed/run-recommendation-metamorphic.sh` |
| Checkout | Reorder items, equivalent quantities, independent repeat | `bash speed/run-checkout-metamorphic.sh` |
| Payment | Existing seven payment relationships | `bash speed/run-payment-metamorphic.sh` |
| All six sequentially | All relationships above, separate agent processes | `bash speed/run-all-metamorphic.sh` |

These scripts reuse the existing allocation, ports, environment and model. No
additional dependencies or native rebuild are needed when multi-agent setup has
already completed and source fingerprints match. Only one job should run at a
time. Preserve `config.env`, dependencies, images and results when updating.
Set `DF_ROUNDS="0"` for a baseline-only pilot. Each new suite executes 3 pairs /
6 executions. All six baseline suites together execute 22 pairs / 44 executions.
Further rounds add up to `DF_GENERATED_PER_ROUND` pairs per agent, not individual
executions. Restore an appropriate rounds setting before ordinary payment mode.

The LLM proposes allowed relation names and bounded parameters, guides the
execute/inspect/finish workflow, and explains recorded evidence. The harness
constructs immutable, schema-validated transformations. Deterministic checks set
verdicts; LLM disagreement cannot change them. Source and follow-up use distinct
test/user/order IDs so one case cannot contaminate the other's state.

Recommendation lists are random: eligibility, exclusions and counts are checked,
not exact ID equality. Email text may change: generation evidence, requested type,
delivered amounts and item counts are checked, not text equality. Currency scaling
allows three micro-units of comparison tolerance alongside the independent
conversion oracle. Cart/order IDs are normalized only where semantic equality is
expected; independent orders must have distinct order IDs and database records.

Checkout retains the payment-success fixture and existing catalog/shipping
fixtures. These are checkout-operation tests, not PaymentAgent validation or
inter-agent tests. Missing checkout tools still fail the independent contract.
No expired-card/payment scenarios are added to this mode.

An execution/RPC failure or missing evidence makes a relationship inconclusive.
A missing partner is pending. A completed execution violating its independent
contract or relation is a failure. Two identically wrong results do not establish
correctness: the relevant independent checks and input expectations are enforced.
For email, each relationship targets its named property; other original delivery
gaps remain visible in individual verdicts. A passing relationship cannot override
a failed individual execution contract, and the overall run still exits with 1.

Results contain the existing execution traces, LKW checkpoints, local coverage,
LLM calls, `metamorphic_specs.json`, `metamorphic_pairs.json` and `dashboard.html`.
An overall run also saves combined pair results and retains per-agent subreports.
The dashboard links pairs to source/follow-up tests and shows coverage contributed
by each follow-up relative to its source. These are bounded, intraprocedural
definition/use/path measurements, not exhaustive system coverage.

Exit 0: all required checks and analyses completed successfully; 1: violations;
2: execution/evidence/analysis incomplete. Existing email and checkout findings
can recur. Tests run on SPEED; local verification uses synthetic evidence only.
