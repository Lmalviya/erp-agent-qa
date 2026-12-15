"""M5 report arithmetic on hand-made runs (no stack, no browser)."""
from __future__ import annotations

from benchmarks.report import build, render_md


def _run(seed, cfg, state, jid, status, exposed, rca=None, tier2=None):
    g = [{"purpose": "action", "tier": 2 if tier2 == "ok" else 1, "method": "vlm" if tier2 else "exact",
          "healed": tier2 == "ok", "tier2": tier2 or "not_needed", "tier2_latency_ms": 5000.0 if tier2 else None,
          "tokens_in": 1300 if tier2 else 0, "tokens_out": 50 if tier2 else 0}]
    r = {"type": "run", "seed": seed, "config": cfg, "state": state, "journey_id": jid, "exposed": exposed,
         "status": status, "duration_ms": 500.0, "step_latency_ms": [10.0, 30.0], "grounding": g}
    if rca is not None:
        row = {"loc_top1": rca, "loc_top3": True, "cat_ok": rca, "joint": rca, "n_evidence": 2,
               "invalid_evidence": []}
        r["rca"] = {"index_ms": 1, "probe_ms": 1, "agent_ms": 0.2,
                    "methods": {m: dict(row) for m in ("agent", "agent_no_probe", "baseline:assertion_owner",
                                                       "baseline:first_error_span", "baseline:most_error_logs")}}
    return r


def test_report_rates_pairs_and_stability():
    drift, fault = "ui.customer_select_relabelled", "logic.billing_wrong_gst_rate"
    runs = []
    for s in (0, 1):
        runs += [_run(s, "static", "clean", "j1", "passed", None),
                 _run(s, "static", drift, "j1", "error", True),
                 _run(s, "static", fault, "j1", "passed" if s == 0 else "failed", True),   # a false pass in seed 0
                 _run(s, "hybrid_rca", "clean", "j1", "passed", None),
                 _run(s, "hybrid_rca", drift, "j1", "passed", True, tier2="ok"),
                 _run(s, "hybrid_rca", fault, "j1", "failed", True, rca=(s == 0))]
    data = {"meta": {"generated_at": "t", "git_rev": "x", "python": "3", "machine": "m", "seeds": [0, 1],
                     "configs": ["static", "hybrid_rca"], "journeys": 1, "states": ["clean", drift, fault],
                     "threshold": 0.5, "tier2": {"backend": "ollama", "model": "vlm", "available": True, "reason": "ok"},
                     "wall_clock_s_this_invocation": 1, "mutations_left_active_after_final_reset": {}},
            "impact": [], "runs": runs}
    S = build(data, "journeys/golden")
    st, hy = S["across_seeds"]["static"], S["across_seeds"]["hybrid_rca"]
    assert st["false_pass_fault_exposed"]["pooled"]["k"] == 1 and st["false_pass_fault_exposed"]["max"] == 1.0
    assert hy["false_pass_fault_exposed"]["pooled"]["rate"] == 0.0
    assert st["heal_success_heldout_drift"]["pooled"]["rate"] == 0.0
    assert hy["heal_success_heldout_drift"]["pooled"]["k"] == 2
    assert S["paired"]["hybrid_rca vs static: heldout_drift_exposed"]["only_hybrid_rca"] == 2
    assert S["rca"]["pooled"]["agent"]["joint"]["k"] == 1 and S["rca"]["analysed_runs"] == 2
    assert S["stability"]["static"]["cells_with_differing_status"] == 1
    assert S["cost"]["hybrid_rca"]["tier2_calls"] == 2 and S["cost"]["hybrid_rca"]["tokens_in_per_run"] == round(2600 / 6, 2)
    assert S["cost"]["hybrid_rca"]["paid_api_calls"] == 0
    assert "False-pass rate" in render_md(S)
