"""LLM pieces of M4 (optional; need Anthropic credentials).

``RawLogLLMBaseline`` is the *naive* baseline the spec asks the RCA agent to
beat: Claude gets the run's raw JSONL service log lines (nothing else: no span
tree, no assertions, no master-data probe) and must name the root service, the
fault category and cite log refs / span ids. Its verdict is put through the
same evidence validator as the agent's, so hallucinated ids are counted.

Without credentials ``available()`` is False and the evaluation reports the
baseline as *not run*; no numbers are produced for it. ``OllamaRawLogBaseline``
runs the identical baseline on a local open-weights model via Ollama.
"""
from __future__ import annotations

import time
from typing import Literal

from pydantic import BaseModel, Field

from erp_qa.core.schemas import SERVICES, EvidencePointer, JourneyRunResult, RCAVerdict
from erp_qa.grounding.tier2 import DEFAULT_MODEL, _has_credentials
from erp_qa.telemetry.otel_client import TraceIndex


class _LLMEvidence(BaseModel):
    kind: Literal["log", "span"]
    ref: str = Field(description="a log ref exactly as given (log:<service>:<n>) or a 16-hex span_id from the logs")
    quote: str = Field(description="verbatim text from that log line")


class _LLMVerdict(BaseModel):
    suspected_service: Literal["ui", "crm", "inventory", "billing", "fulfillment", "unknown"]
    fault_category: Literal["ui_drift", "logic_bug", "data_fault", "infra_error", "unknown"]
    summary: str
    evidence: list[_LLMEvidence]


PROMPT = (
    "You are doing root-cause analysis for a failed automated test of an order-to-cash ERP made of the services "
    "ui, crm, inventory, billing and fulfillment. Below are the raw structured log lines all services wrote "
    "during the test run, each prefixed with its reference. Decide which service contains the root cause (not "
    "merely where the error surfaced) and classify it as ui_drift (UI/API contract changed), logic_bug "
    "(wrong business logic), data_fault (bad or missing master data) or infra_error (crash/outage). Cite only "
    "log references and span ids that appear below, quoting the log text verbatim. If the logs do not support "
    "a conclusion answer unknown.\n\nTest step errors are not shown. Logs:\n"
)


class RawLogLLMBaseline:
    name = "baseline:raw_log_llm"

    def __init__(self, model: str | None = None, effort: str = "low", max_tokens: int = 8000):
        self.model = model or DEFAULT_MODEL
        self.effort = effort
        self.max_tokens = max_tokens
        self._client = None

    def available(self) -> tuple[bool, str]:
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False, "anthropic SDK not installed (pip install 'erp-agent-qa[vlm]')"
        if not _has_credentials():
            return False, "no Anthropic credentials (ant auth login, or set ANTHROPIC_API_KEY)"
        return True, "ok"

    def __call__(self, res: JourneyRunResult, idx: TraceIndex, journey=None) -> tuple[RCAVerdict, dict]:
        import anthropic

        if self._client is None:
            self._client = anthropic.Anthropic()
        body = _log_body(idx)
        t0 = time.perf_counter()
        meta: dict = {"model": self.model}
        try:
            resp = self._client.beta.messages.parse(
                model=self.model, max_tokens=self.max_tokens,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                output_config={"effort": self.effort}, output_format=_LLMVerdict,
                messages=[{"role": "user", "content": PROMPT + body}],
            )
        except (anthropic.APIConnectionError, anthropic.APIStatusError) as exc:
            meta.update(status="error", detail=str(exc)[:300], latency_ms=(time.perf_counter() - t0) * 1e3)
            return _unknown(res, self.name, "LLM call failed"), meta
        meta.update(latency_ms=(time.perf_counter() - t0) * 1e3, stop_reason=resp.stop_reason,
                    tokens_in=getattr(resp.usage, "input_tokens", None),
                    tokens_out=getattr(resp.usage, "output_tokens", None))
        out = resp.parsed_output
        if resp.stop_reason in ("refusal", "max_tokens") or out is None:
            meta["status"] = "error"
            return _unknown(res, self.name, f"stop_reason={resp.stop_reason}"), meta
        meta["status"] = "ok"
        return _to_verdict(res, out, f"{self.name}:{self.model}"), meta


class OllamaRawLogBaseline:
    """The same naive raw-log baseline, served by a local Ollama model (CPU is fine).

    Same prompt, same closed answer schema (enforced by Ollama's ``format`` JSON
    schema), same evidence validation; only the model differs. Greedy decoding
    (temperature 0, fixed seed) so a rerun gives the same answers.
    """

    name = "baseline:raw_log_llm_local"

    def __init__(self, model: str, host: str = "http://127.0.0.1:11434", num_ctx: int = 8192,
                 num_predict: int = 768, timeout_s: float = 900.0):
        self.model, self.host = model, host.rstrip("/")
        self.num_ctx, self.num_predict, self.timeout_s = num_ctx, num_predict, timeout_s

    def available(self) -> tuple[bool, str]:
        import httpx
        try:
            tags = httpx.get(f"{self.host}/api/tags", timeout=5).json()
        except Exception as exc:  # noqa: BLE001 - any failure means "not reachable"
            return False, f"Ollama not reachable at {self.host}: {exc}"[:200]
        names = {m.get("name") for m in tags.get("models", [])} | {m.get("model") for m in tags.get("models", [])}
        if self.model not in names:
            return False, f"model {self.model!r} not pulled in Ollama"
        return True, "ok"

    def __call__(self, res: JourneyRunResult, idx: TraceIndex, journey=None) -> tuple[RCAVerdict, dict]:
        import httpx
        body = {
            "model": self.model, "stream": False, "format": _LLMVerdict.model_json_schema(),
            "messages": [{"role": "user", "content": PROMPT + _log_body(idx)}],
            "options": {"temperature": 0, "seed": 0, "num_ctx": self.num_ctx, "num_predict": self.num_predict},
        }
        t0 = time.perf_counter()
        meta: dict = {"model": self.model, "backend": "ollama"}
        try:
            r = httpx.post(f"{self.host}/api/chat", json=body, timeout=self.timeout_s)
            r.raise_for_status()
            d = r.json()
        except Exception as exc:  # noqa: BLE001
            meta.update(status="error", detail=str(exc)[:300], latency_ms=(time.perf_counter() - t0) * 1e3)
            return _unknown(res, self.name, "LLM call failed"), meta
        meta.update(latency_ms=(time.perf_counter() - t0) * 1e3, tokens_in=d.get("prompt_eval_count"),
                    tokens_out=d.get("eval_count"), done_reason=d.get("done_reason"))
        text = (d.get("message") or {}).get("content", "")
        meta["raw"] = text[:4000]
        try:
            out = _LLMVerdict.model_validate_json(text)
        except ValueError as exc:
            meta.update(status="unparseable", detail=str(exc)[:300])
            return _unknown(res, self.name, "unparseable answer"), meta
        meta["status"] = "ok"
        return _to_verdict(res, out, f"{self.name}:{self.model}"), meta


def _log_body(idx: TraceIndex) -> str:
    return "\n".join(f"{lg.ref} {lg.raw}" for lg in idx.logs) or "(no log lines)"


def _to_verdict(res: JourneyRunResult, out: _LLMVerdict, produced_by: str) -> RCAVerdict:
    ev = [EvidencePointer(kind=e.kind, ref=e.ref, quote=e.quote[:2000]) for e in out.evidence]
    svc = out.suspected_service
    cat = out.fault_category if ev else "unknown"
    return RCAVerdict(run_id=res.run_id, journey_id=res.journey_id, suspected_service=svc,
                      ranked_services=[svc] if svc in SERVICES else [], fault_category=cat,
                      confidence=1.0 if svc != "unknown" else 0.0, summary=out.summary[:2000], evidence=ev,
                      produced_by=produced_by)


def _unknown(res: JourneyRunResult, name: str, why: str) -> RCAVerdict:
    return RCAVerdict(run_id=res.run_id, journey_id=res.journey_id, suspected_service="unknown",
                      ranked_services=[], fault_category="unknown", confidence=0.0, summary=why, evidence=[],
                      produced_by=name)
