"""Tier-2 grounding: a vision-language model chooses among Tier-1's candidates.

Design constraints (ADR-002):
* Set-of-marks: the model sees a screenshot with numbered boxes drawn over the
  *existing* candidate elements plus their text descriptors, and may only answer
  with one of those numbers or "none". It cannot invent a selector or click
  coordinates, so its output is validated against a closed set.
* It decides *how to interact* only. It never sees assertion expected values
  and never produces a pass/fail.
* Without credentials the provider reports ``unavailable``; the runner counts
  that and fails the step as unresolved. Nothing is simulated.
"""
from __future__ import annotations

import base64
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from erp_qa.core.schemas import ElementTarget

DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_OLLAMA_MODEL = "huggingface.co/ggml-org/Qwen2.5-VL-3B-Instruct-GGUF:Q4_K_M"


@dataclass
class Tier2Choice:
    status: str  # ok | rejected | error | unavailable
    index: int | None = None
    detail: str | None = None
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0


class Tier2Provider(Protocol):
    name: str

    def available(self) -> tuple[bool, str]: ...

    def choose(self, *, screenshot_png: bytes, target: ElementTarget, kind: str,
               candidates: list[dict]) -> Tier2Choice: ...


class NullTier2:
    """Tier 2 switched off (the DOM-only configuration)."""

    name = "disabled"

    def available(self) -> tuple[bool, str]:
        return False, "tier 2 disabled by configuration"

    def choose(self, **_) -> Tier2Choice:  # pragma: no cover - never called when unavailable
        return Tier2Choice(status="unavailable", detail="disabled")


class _GroundingAnswer(BaseModel):
    found: bool = Field(description="true if one of the numbered elements is the requested one")
    index: int = Field(description="the number of the chosen element; -1 if found is false")
    reason: str = Field(description="one short sentence")


def _has_credentials() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    if os.environ.get("ANTHROPIC_FEDERATION_RULE_ID") and os.environ.get("ANTHROPIC_ORGANIZATION_ID"):
        return True
    cfg = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "anthropic"
    return cfg.is_dir() and any(cfg.iterdir())


def grounding_prompt(target: ElementTarget, kind: str, candidates: list[dict]) -> str:
    """The set-of-marks question, shared by every Tier-2 backend."""
    listing = "\n".join(f"[{c['idx']}] {c['_desc']}" for c in candidates)
    want = {"click": "click", "fill": "type into", "select": "choose an option in", "read": "read the value of"}[kind]
    return (
        "You are grounding one step of an automated UI test against a web page screenshot. "
        "Red numbered boxes mark the only elements you may choose from; their descriptions are listed below.\n\n"
        f"The test wants to {want}: {target.intent!r}"
        + (f" (originally labelled {target.name or target.text!r})" if (target.name or target.text) else "")
        + (f", expected role {target.role!r}" if target.role else "")
        + ".\nThe page may have been redesigned since the test was written, so labels and ids can differ. "
        "Choose the element that serves the same purpose. If none does, answer found=false; "
        "a wrong choice is worse than no choice.\n\nCandidates:\n" + listing
    )


def _checked(ans: _GroundingAnswer | None, candidates: list[dict], **kw) -> Tier2Choice:
    """Closed-set validation: only an offered candidate number is accepted."""
    valid = {c["idx"] for c in candidates}
    if ans is None or not ans.found or ans.index not in valid:
        return Tier2Choice(status="rejected", detail=(ans.reason if ans else "unparseable")[:300], **kw)
    return Tier2Choice(status="ok", index=ans.index, detail=ans.reason[:300], **kw)


class ClaudeTier2:
    """Claude vision grounding over set-of-marks screenshots (Anthropic SDK)."""

    name = "claude"

    def __init__(self, model: str | None = None, effort: str = "low", max_tokens: int = 8000):
        self.model = model or os.environ.get("ERP_QA_TIER2_MODEL", DEFAULT_MODEL)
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

    def _get_client(self):
        if self._client is None:
            import anthropic
            self._client = anthropic.Anthropic()
        return self._client

    def choose(self, *, screenshot_png: bytes, target: ElementTarget, kind: str,
               candidates: list[dict]) -> Tier2Choice:
        import anthropic

        prompt = grounding_prompt(target, kind, candidates)
        t0 = time.perf_counter()
        try:
            resp = self._get_client().beta.messages.parse(
                model=self.model,
                max_tokens=self.max_tokens,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": self.effort},
                output_format=_GroundingAnswer,
                messages=[{"role": "user", "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                 "data": base64.standard_b64encode(screenshot_png).decode()}},
                    {"type": "text", "text": prompt},
                ]}],
            )
        except anthropic.APIConnectionError as exc:
            return Tier2Choice(status="error", detail=f"connection: {exc}"[:300], latency_ms=_ms(t0))
        except anthropic.APIStatusError as exc:
            return Tier2Choice(status="error", detail=f"HTTP {exc.status_code}: {exc.message}"[:300], latency_ms=_ms(t0))
        usage = getattr(resp, "usage", None)
        tin = (getattr(usage, "input_tokens", 0) or 0) if usage else 0
        tout = (getattr(usage, "output_tokens", 0) or 0) if usage else 0
        if resp.stop_reason in ("refusal", "max_tokens"):
            return Tier2Choice(status="error", detail=f"stop_reason={resp.stop_reason}", latency_ms=_ms(t0),
                               tokens_in=tin, tokens_out=tout)
        return _checked(resp.parsed_output, candidates, latency_ms=_ms(t0), tokens_in=tin, tokens_out=tout)


class OllamaTier2:
    """The same set-of-marks grounding, served by a local vision model through Ollama (CPU is fine).

    Same prompt, same closed answer schema (Ollama ``format`` = JSON schema),
    same closed-set validation; greedy decoding with a fixed seed.
    """

    name = "ollama"

    def __init__(self, model: str | None = None, host: str | None = None, num_ctx: int = 8192,
                 num_predict: int = 256, timeout_s: float = 600.0):
        self.model = model or os.environ.get("ERP_QA_TIER2_OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL)
        self.host = (host or os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")).rstrip("/")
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

    def choose(self, *, screenshot_png: bytes, target: ElementTarget, kind: str,
               candidates: list[dict]) -> Tier2Choice:
        import httpx
        body = {
            "model": self.model, "stream": False, "format": _GroundingAnswer.model_json_schema(),
            "messages": [{"role": "user", "content": grounding_prompt(target, kind, candidates),
                          "images": [base64.standard_b64encode(screenshot_png).decode()]}],
            "options": {"temperature": 0, "seed": 0, "num_ctx": self.num_ctx, "num_predict": self.num_predict},
        }
        t0 = time.perf_counter()
        try:
            r = httpx.post(f"{self.host}/api/chat", json=body, timeout=self.timeout_s)
            r.raise_for_status()
            d = r.json()
        except Exception as exc:  # noqa: BLE001
            return Tier2Choice(status="error", detail=f"ollama: {exc}"[:300], latency_ms=_ms(t0))
        kw = {"latency_ms": _ms(t0), "tokens_in": d.get("prompt_eval_count") or 0,
              "tokens_out": d.get("eval_count") or 0}
        try:
            ans = _GroundingAnswer.model_validate_json((d.get("message") or {}).get("content", ""))
        except ValueError:
            ans = None
        return _checked(ans, candidates, **kw)


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 2)
