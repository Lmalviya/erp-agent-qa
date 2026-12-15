# ADR-003 · RCA trace indexing, evidence-first verdicts and the reference-data probe

* **Status:** Accepted (Milestone 4, 2026-12-15)
* **Related:** [ADR-001](ADR-001_mock_erp_and_state_reset.md) (baseline snapshots), [ADR-004](ADR-004_fault_injection_and_ground_truth.md)
  (ground truth), [M4 report](../milestones/M4_rca_agent_report.md), code in `src/erp_qa/telemetry/otel_client.py` and `src/erp_qa/rca/`

## Context

M4 must say, for a failed QA run, **which service holds the root cause** and **what kind of fault it is** (ui_drift / logic_bug /
data_fault / infra_error). The verdict must cite span and log evidence that exists (no hallucinated span ids). It must also beat a naive
raw-log LLM baseline. The fault catalog separates the error surface from the root cause on purpose:

| Fault | Where it shows | Root |
|---|---|---|
| `infra.fulfillment_event_500` | crm returns 502 to the test | fulfillment (RuntimeError in the event consumer) |
| `data.crm_invalid_tax_region` | billing 422 "unknown tax region IN-XX" | crm (customer master data) |
| `data.billing_missing_tax_rate` | billing 422 "unknown tax region DE" | billing (rate table) |
| `logic.crm_drops_customer_email` | fulfillment notification has an empty recipient | crm (drops the field when building the request) |
| `api.billing_tax_field_renamed` | API check cannot find `tax_amt` | billing (response contract moved) |

The two tax-region faults produce **identical spans and logs**: the same route, status, message shape and call chain. Only the data
the error is about differs. No amount of trace analysis can separate them.

## Decisions

1. **One `TraceIndex` per run** (`telemetry/otel_client.py`).
   * Spans come from the collector (`/api/spans?run_id=`). Logs come from the services' JSONL files; the log handler already stamps
     `trace_id`/`span_id`/`qa.run_id` (M1).
   * Each log line gets the stable reference `log:<service>:<line_no>`, so a pointer can be re-read from disk after the fact.
   * The index provides:
     * parent/child links;
     * *error spans*: ERROR status, HTTP ≥ 400, or an exception event;
     * *origin error spans*: error spans with no erroring descendant, i.e. where an error started rather than where it was
       propagated;
     * the caller of a SERVER span.
   * `LogStore` tails the files incrementally, because the logs grow through a ~600-run evaluation. Spans are exported
     synchronously (`SimpleSpanProcessor`, M1), so a short settle poll is enough.

2. **The RCA agent is deterministic and evidence-first** (`rca/rca_agent.py`). Each rule emits *signals*: a service, a weight and the
   evidence pointers that justify it. The verdict ranks services by summed weight and cites the top service's evidence first.
   * **Origin error, 5xx or exception** → `infra_error` on that service, weight 3.
   * **Origin error, 4xx** → `data_fault`. The rejecting service gets weight 3. If the reference-data probe (decision 3) finds a
     master-data row that was deleted, or changed *to the key the error is about*, that row's owner gets weight 4.
   * **Silent input loss.** A WARNING that says its input was missing or unknown, in a request that *succeeded*, blames the caller
     that built the request (`logic_bug`, weight 2.5).
   * **Conclusive failed check.** A DB/API/invariant assertion votes `logic_bug` for the service that owns the checked data
     (weight 1). Invariants map to an owner through `INVARIANT_OWNER`.
   * **Inconclusive check or unresolved grounding** → `ui_drift` for the service whose contract moved, weight 2.
   * **Consequences.** When an unexpected origin error exists, check and drift signals are scaled by 0.25: a rejected confirm
     *explains* the missing invoice rather than adding evidence against billing.
   * **Expected rejections.** Error spans inside a step that *passed* (negative journeys that expect 4xx) are ignored.
   * **Category** = the strongest kind of evidence present: infra > data > logic > drift. With no signal at all the verdict is
     `unknown` and cites nothing.

3. **Reference-data probe** (`rca/refdata.py`). For each service, tables that already hold rows in the baseline snapshot (customers,
   products, tax_rates) are diffed read-only against the snapshot, reporting deleted, inserted and changed cells. A diff is used only
   when it *mentions a key quoted by the error* (log fields or key-like tokens such as `IN-XX` or `SKU-1002`). Stock changes made by
   the run are therefore ignored.
   *Assumption, stated plainly:* production systems answer "who changed this master data?" from an audit log or CDC stream. The
   sandbox has a known-good snapshot (ADR-001) instead. The evaluation reports the agent **with and without** the probe
   (`agent_no_probe`), so the size of this advantage is visible rather than hidden.

4. **Every pointer is validated** (`rca/evidence.py`). The validator applies to the agent, every baseline and the LLM baseline.
   * `span`: the span id exists in the run and the trace id matches.
   * `log`: the ref exists in the run and the quote occurs in that line.
   * `assertion`: the id exists in the result.
   * `db_diff`: the diff exists in the probe output.
   * `ui_diff`: a grounding record with that step and selector exists.

   "No hallucinated span ids" is therefore a measured count (invalid pointers, and verdicts with ≥ 1 invalid pointer), not a
   property assumed from the code.

5. **Baselines.**
   * Three naive deterministic baselines (`rca/baselines.py`): the earliest error span; the service with the most warning/error logs;
     the owner of the first failed assertion.
   * The naive **raw-log LLM baseline** (`rca/llm.py`): Claude sees only the run's raw JSONL log lines and answers through a closed
     structured-output schema. Its pointers go through the same validator. **Without credentials it reports unavailable and the
     evaluation prints "not run"**; it never produces numbers in that state.

6. **RCAEval uses separate, label-agnostic localisers** (`rca/localise.py`). RCAEval cases have no assertions, grounding or master
   data, so only the trace/log reasoning carries over.
   * **Traces.** Error spans after injection blame the *callee named in the operation*. In RE3-OB the faulty service often emits no
     spans and only its callers see the error: the same surface ≠ root idea as origin errors. A latency shift per callee is added.
   * **Logs.** Post-injection error lines whose masked template is new, attributed to the emitter and to any service the line names,
     plus the drop in a service's log volume.
   * **Metrics (RE1-OB, metrics only).** BARO-style robust z (median/IQR of the pre-injection window).

   The formulas were fixed before the full runs. The first two cases per dataset were inspected while debugging and are reported
   separately. AC@k is computed with **ties broken uniformly at random** (expected value), so a ranking with no information scores
   exactly like random.

## Consequences

* The agent is cheap: it is plain Python over a few dozen spans (latency in the M4 report). It is also explainable: every rank comes
  from listed signals with resolvable pointers.
* The rules encode knowledge of *kinds* of evidence (origin vs. propagated error, input-missing wording, data ownership of a check),
  not of specific faults. They were nevertheless written while looking at two runs per fault (the `dev` split). The M4 report gives
  results on the remaining runs separately.
* The probe is the only component that uses the sandbox's privileged knowledge of "known good". Its contribution is reported as an
  ablation.
* Not done (logged in 04_deferred): an LLM narrator over the agent's evidence, RCA for *passing* runs that needed healing (drift
  notices), and metric evidence for the mock ERP (it exports no metrics).
