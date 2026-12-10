# Payment metamorphic testing on SPEED

This is a separate experiment mode. Checkout is on hold; ordinary payment and
other suites are unchanged. Original application files are read-only inputs.
The original PaymentAgent calls the original instrumented PaymentService charge
implementation through real loopback gRPC; the original repository persists into
a real, isolated MongoDB database. This is Boutique's simulated payment logic,
not a connection to an external payment processor. Fault mode remains `NONE`.

## Run

Transfer the updated testing code to SPEED, preserving your existing `config.env`,
environment, images, caches and prior results. Use your working GPU allocation and
Ollama configuration. No new Python/Node dependencies or native rebuild is needed.
The known missing `nvidia-container-cli` cluster issue still blocks inference
where present; this mode does not bypass GPU/container startup failures.

From `payment-dataflow-speed` in an existing allocation:

```bash
bash speed/run-payment-metamorphic.sh
```

Alternatively: `bash speed/job.sh payment-metamorphic`.
Run only one experiment at a time because service ports are shared.
Normal `run-payment.sh` and `run-all.sh` do not include this new mode automatically.

The mode uses existing `DF_ROUNDS` and `DF_GENERATED_PER_ROUND` settings. Round zero
always schedules all seven baseline pairs (14 actual executions). Each later
round adds up to `DF_GENERATED_PER_ROUND` LLM-generated pairs. With 2 rounds and
6 pairs per round, the maximum is 19 pairs / 38 executions. Each execution has
LLM workflow and checkpoint-analysis calls, plus one analysis call per completed
pair. Allocate enough time; snapshots preserve completed work.

For a baseline-only pilot, set `DF_ROUNDS="0"` in your untracked `config.env`
temporarily. Restore it to at least 1 before running ordinary payment mode,
whose existing CLI requires one or more generated rounds.

## Relationships and contracts

Each pair executes a valid source payment first, then a bound transformation:

| Relation | Follow-up | Expected behavior |
| --- | --- | --- |
| Query rewording | Change only the query wording | Both succeed; each RPC/storage amount matches its input |
| Amount increase | Increase units by one | Both succeed and preserve their respective amounts |
| Expired card | Change future expiry to last year | Follow-up rejected; no new successful transaction record |
| Unsupported card | Replace Visa/MasterCard with Amex | Follow-up rejected; no new successful transaction record |
| Negative units | Set units=-1 and nanos=0 | Follow-up rejected under the explicit nonnegative-payment contract |
| Nanos overflow | Set nanos=1000000000 | Follow-up rejected under the Money-format contract |
| Independent repeat | Same inputs, new independent request | Both succeed with distinct transaction IDs and Mongo records |

All successful pairs must produce distinct records/transaction IDs because these
are independent requests. No equality requirement applies to timestamps. There
is no idempotency key, so the repeat relation is **not retry/idempotency testing**.
Negative-unit rejection is an explicit test requirement; confirm it with the
application owner before calling its violation a production defect. Existing
amount-validation findings may reappear as relationship violations.

The LLM proposes source amount/currency/card choices and allowed relation names,
targeting uncovered DU pairs. The harness validates that the source is within
the valid input domain and constructs the transformation deterministically.
Query rewording uses a fixed equivalent phrase. Full card numbers are never
accepted from the LLM. Source and follow-up execute through the same existing
LLM-controlled charge/inspect/finish workflow; there is no silent forced charge.

## Verdicts and evidence

Individual execution verdicts remain visible. A second, separate oracle computes
the relationship from the actual final outcomes, real RPC request/response data,
record deltas, stored amounts and transaction identities. It does not trust the
LLM's verdict or assume an individual test status proves the relationship.

- **Pass:** both executions establish the required relationship and evidence.
- **Fail:** a valid source establishes the precondition, but the recorded follow-up
  violates the relation or its RPC/persistence invariants.
- **Inconclusive:** execution failed, required evidence is missing, or the source
  did not establish the valid successful-payment precondition.
- **Pending:** the pair is not yet fully recorded, for example after interruption.

LLM explanations and disagreement indicators accompany the deterministic result.
Analysis failures do not rewrite a relationship verdict. Exit 0 means all checks
and required analyses completed successfully; 1 indicates observed violations;
2 indicates incomplete execution, evidence, preconditions or required analysis.

## Artifacts

Each run creates a new `results/run_<timestamp>_<id>/`, containing:

```text
report.json                  Executions, coverage and metamorphic relationships
metamorphic_pairs.json       Pair verdicts, deterministic checks and LLM analysis
metamorphic_specs.json       Source/follow-up fixtures and relation definitions
execution_traces.json        Individual workflow, LKW, RPC and Mongo evidence
coverage.json                Measured definitions, DU pairs and bounded DU paths
generated_tests.json          Actual scheduled cases by round
llm_calls.json               Model calls and token evidence
llm_analysis.json            Individual execution analyses
dashboard.html              Self-contained offline viewer
```

The dashboard distinguishes execution counts from pair counts, links each pair
to its source and follow-up, shows independent checks/LLM disagreements, and lists
additional definition/use/path coverage contributed by the follow-up relative to
its source. Source, follow-up and pair-union counts use the same static catalog.
Added pair coverage is not necessarily new to the entire run. Uncovered paths
have unknown feasibility; loops are bounded by the existing coverage engine.
No cross-execution or inter-agent DU paths, full feasible coverage, production
HTTP/LangGraph entry coverage or third-party library coverage are claimed.

Viewing the dashboard locally runs no experiment. Prior reports are not rewritten.
