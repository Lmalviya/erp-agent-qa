"""M4 add-on: the naive raw-log LLM baseline on a local open-weights model (Ollama, CPU).

Offline and paired: it re-reads the *same* non-passing runs that a finished
``run_rca_eval`` scored (spans from the collector's SQLite, read-only; log lines
from the services' JSONL files), asks the LLM for a verdict from the raw log
lines only, validates every pointer, and compares with the agent's verdicts on
those identical runs (exact McNemar).

Answers are checkpointed per run (``<out>.partial.jsonl``) so a multi-hour CPU
run can resume.

    ollama serve &   # with the model pulled
    python -m benchmarks.run_rca_llm_eval --model huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M
"""
from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import time
from pathlib import Path

from benchmarks.run_baseline import _git_rev
from benchmarks.run_m3_eval import mcnemar_exact, pct
from benchmarks.run_rca_eval import _metrics, _row
from erp_qa.core.schemas import JourneyRunResult, TelemetrySpan, Verdict
from erp_qa.rca.evidence import invalid_evidence
from erp_qa.rca.llm import OllamaRawLogBaseline
from erp_qa.rca.rca_agent import RCAContext
from erp_qa.telemetry.otel_client import LogStore, TraceIndex

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "benchmarks" / "results"
SERVICES = ("ui", "crm", "inventory", "billing", "fulfillment")
METHOD = "baseline:raw_log_llm_local"


def _spans(conn: sqlite3.Connection, run_id: str) -> list[TelemetrySpan]:
    out = []
    for r in conn.execute("SELECT * FROM spans WHERE run_id = ? ORDER BY start_ns", (run_id,)):
        d = dict(r)
        for k in ("attributes", "events"):
            if isinstance(d.get(k), str):
                d[k] = json.loads(d[k] or ("{}" if k == "attributes" else "[]"))
        out.append(TelemetrySpan.model_validate(d))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(RESULTS / "m4_rca_v2.json"), help="a run_rca_eval output to replay")
    ap.add_argument("--model", required=True)
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--var", default=str(REPO / "var"))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--out", default="m4_rca_llm_local")
    args = ap.parse_args(argv)

    src = json.loads(Path(args.results).read_text())
    runs = [r for r in src["runs"] if r["status"] != "passed"][: args.limit]
    llm = OllamaRawLogBaseline(args.model, args.host)
    ok, why = llm.available()
    if not ok:
        raise SystemExit(f"LLM baseline not available: {why}")
    var = Path(args.var)
    conn = sqlite3.connect(f"file:{var / 'telemetry' / 'traces.sqlite3'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    logs = LogStore({s: var / "logs" / f"{s}.jsonl" for s in SERVICES})
    part = RESULTS / f"{args.out}.partial.jsonl"
    done = {}
    if part.exists():
        for line in part.read_text().splitlines():
            d = json.loads(line)
            done[d["run_id"]] = d
    t_start = time.time()
    for i, r in enumerate(runs, 1):
        if r["run_id"] in done:
            continue
        idx = TraceIndex(r["run_id"], _spans(conn, r["run_id"]), logs.for_run(r["run_id"]))
        stub = JourneyRunResult(run_id=r["run_id"], journey_id=r["journey_id"], status=Verdict(r["status"]),
                                trace_id=None, started_at=0, duration_ms=0, steps=[])
        v, meta = llm(stub, idx)
        row = _row(v, invalid_evidence(v, RCAContext(index=idx, result=stub, diffs=[])), r["root"], r["label"])
        row["llm"] = meta
        rec = {"run_id": r["run_id"], "mutation": r["mutation"], "journey_id": r["journey_id"],
               "n_logs": len(idx.logs), "n_spans": len(idx.spans), "row": row}
        with open(part, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
        done[r["run_id"]] = rec
        print(f"  [{i}/{len(runs)}] {r['mutation']:<38} {r['journey_id']:<16} -> {v.suspected_service}/"
              f"{v.fault_category}  joint={row['joint']} invalid={len(row['invalid_evidence'])} "
              f"{meta.get('latency_ms', 0) / 1e3:.0f}s {meta.get('status')}", flush=True)

    # ------------------------------------------------------------ summary (paired with the agent's verdicts)
    for r in runs:
        r["methods"][METHOD] = done[r["run_id"]]["row"]
    s: dict = {"source_results": Path(args.results).name, "source_git_rev": src["summary"].get("git_rev"),
               "git_rev": _git_rev(), "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               "python": platform.python_version(), "model": args.model, "backend": "ollama (CPU)",
               "decoding": {"temperature": 0, "seed": 0, "num_ctx": llm.num_ctx, "num_predict": llm.num_predict},
               "runs": len(runs), "wall_clock_s_this_invocation": round(time.time() - t_start, 1)}
    s["overall"] = {m: _metrics(runs, m) for m in ("agent", "agent_no_probe", "baseline:assertion_owner", METHOD)}
    s["heldout_split"] = {m: _metrics([r for r in runs if r["split"] == "heldout"], m)
                          for m in ("agent", "agent_no_probe", METHOD)}
    s["mcnemar_vs_llm"] = {}
    for m in ("agent", "agent_no_probe"):
        for key in ("loc_top1", "joint"):
            a = sum(1 for r in runs if r["methods"][m][key] and not r["methods"][METHOD][key])
            b = sum(1 for r in runs if not r["methods"][m][key] and r["methods"][METHOD][key])
            s["mcnemar_vs_llm"][f"{m}:{key}"] = {"agent_only": a, "llm_only": b, "p": mcnemar_exact(a, b)}
    metas = [r["methods"][METHOD]["llm"] for r in runs]
    s["llm_status"] = {k: sum(1 for m in metas if m.get("status") == k) for k in {m.get("status") for m in metas}}
    lat = [m["latency_ms"] / 1e3 for m in metas if "latency_ms" in m]
    s["llm_latency_s"] = {"p50": pct(lat, 50), "p95": pct(lat, 95), "total": round(sum(lat), 1)}
    s["llm_tokens"] = {"in_p50": pct([m.get("tokens_in") or 0 for m in metas], 50),
                       "out_p50": pct([m.get("tokens_out") or 0 for m in metas], 50)}
    per = {}
    for r in runs:
        p = per.setdefault(r["mutation"], {"label": r["label"], "root": r["root"], "n": 0, "agent_joint": 0,
                                           "llm_joint": 0, "llm_loc": 0, "llm_answers": {}})
        x = r["methods"][METHOD]
        p["n"] += 1
        p["agent_joint"] += r["methods"]["agent"]["joint"]
        p["llm_joint"] += x["joint"]
        p["llm_loc"] += x["loc_top1"]
        k = f"{x['service']}/{x['category']}"
        p["llm_answers"][k] = p["llm_answers"].get(k, 0) + 1
    s["per_mutation"] = per
    (RESULTS / f"{args.out}.json").write_text(json.dumps({"summary": s, "runs": [done[r["run_id"]] for r in runs]},
                                                         indent=1))
    (RESULTS / f"{args.out}.md").write_text(render_md(s))
    print(render_md(s))
    return 0


def _c(m: dict | None, k: str) -> str:
    return f"{m[k]['rate']:.3f} ({m[k]['k']}/{m[k]['n']})" if m else "-"


def render_md(s: dict) -> str:
    L = [f"# M4 raw-log LLM baseline on a local model @ `{s['git_rev']}`", "",
         f"Model `{s['model']}` via {s['backend']}, decoding {s['decoding']}. Replays the {s['runs']} non-passing runs "
         f"of `{s['source_results']}` (agent verdicts @ `{s['source_git_rev']}`) - identical runs, paired comparison. "
         f"The LLM sees only the runs' raw JSONL log lines (same prompt and answer schema as the Claude variant).", "",
         f"LLM answer status: {s['llm_status']}; latency per run p50 {s['llm_latency_s']['p50']} s, p95 "
         f"{s['llm_latency_s']['p95']} s, total {s['llm_latency_s']['total']} s; tokens p50 in/out "
         f"{s['llm_tokens']['in_p50']}/{s['llm_tokens']['out_p50']}.", ""]
    for title, key in (("All runs", "overall"), ("Held-out runs", "heldout_split")):
        L += [f"## {title}", "", "| method | loc top-1 | category | joint | unknown | pointers | invalid | "
              "verdicts w/ invalid |", "|---|---|---|---|---|---|---|---|"]
        for m, x in s[key].items():
            L.append(f"| {m} | {_c(x, 'loc_top1')} | {_c(x, 'category')} | {_c(x, 'joint')} | {x['unknown_rate']:.3f} | "
                     f"{x['evidence_pointers']} | {x['invalid_pointers']} | {x['verdicts_with_invalid_pointer']} |")
        L.append("")
    L += ["## Paired exact McNemar (agent vs local LLM)", "", "```", json.dumps(s["mcnemar_vs_llm"], indent=1), "```",
          "", "## Per fault", "", "| fault | label | root | n | agent joint | LLM joint | LLM loc | LLM answers |",
          "|---|---|---|---|---|---|---|---|"]
    for k, p in s["per_mutation"].items():
        L.append(f"| {k} | {p['label']} | {p['root']} | {p['n']} | {p['agent_joint']} | {p['llm_joint']} | "
                 f"{p['llm_loc']} | {p['llm_answers']} |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
