"""Two-tier element grounder (M3).

Tier 1 (deterministic, always on):
  1. *exact*: the journey's literal selector, if it matches exactly one element.
     If that element is attached but hidden behind a collapsed disclosure or an
     inactive tab, the revealing control is clicked first (``exact+reveal``).
  2. *semantic*: DOM + accessibility candidates for the action kind are scored
     against the target's intent / role / accessible name / selector words
     (``scoring.py``). Accepted when confidence >= ``threshold``.
  Adaptive patience: while the page declares itself busy (aria-busy,
  progressbar) the grounder neither gives up at the normal timeout nor accepts
  a semantic match - it waits, up to ``patience_ms``.

Tier 2 (optional): only when Tier 1 ends below the threshold, the top-K Tier-1
candidates are shown to a VLM as numbered marks; it may pick one of them or
none. Every decision is logged as a ``GroundingRecord`` with tier, method,
confidence and latency.

The grounder only decides *where to interact*. Pass/fail stays in
``erp_qa.verification.assertions``.
"""
from __future__ import annotations

import time
from typing import Any

from playwright.sync_api import Page

from erp_qa.core.schemas import ElementTarget, GroundingRecord
from erp_qa.grounding.dom import BUSY_JS, CANDIDATES_JS, MARKS_ADD_JS, MARKS_REMOVE_JS
from erp_qa.grounding.scoring import Scored, confidence, describe, score_candidates
from erp_qa.grounding.tier2 import NullTier2, Tier2Provider


class GroundingError(RuntimeError):
    pass


_REVEAL_EXACT_JS = r"""
el => {
  const vis = e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
                     return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none'; };
  const d = el.closest('details:not([open])');
  if (d) { const s = d.querySelector(':scope > summary'); if (s && s !== el && !s.contains(el)) { s.setAttribute('data-qa-reveal', 'exact'); return true; } }
  const p = el.closest('[role=tabpanel]');
  if (p && p.id && (p.hidden || p.getAttribute('aria-hidden') === 'true' || !vis(p))) {
    const t = document.querySelector('[role=tab][aria-controls="' + p.id + '"]'); if (t) { t.setAttribute('data-qa-reveal', 'exact'); return true; }
  }
  return false;
}
"""


class HybridGrounder:
    """``ElementResolver`` implementation with Tier-1 / Tier-2 routing."""

    heals_assertions = True

    def __init__(self, tier2: Tier2Provider | None = None, *, threshold: float = 0.5, min_margin: float = 0.15,
                 settle_ms: int = 800, poll_ms: int = 200, patience_ms: int = 15000, top_k: int = 8):
        self.tier2 = tier2 or NullTier2()
        self.threshold = threshold
        self.min_margin = min_margin
        self.settle_ms = settle_ms
        self.poll_ms = poll_ms
        self.patience_ms = patience_ms
        self.top_k = top_k
        ok, why = self.tier2.available()
        self._tier2_ok, self._tier2_why = ok, why
        self.name = "hybrid" if not isinstance(self.tier2, NullTier2) else "dom_only"
        self._records: list[GroundingRecord] = []

    # ------------------------------------------------------------------ log
    def drain(self) -> list[GroundingRecord]:
        out, self._records = self._records, []
        return out

    def _log(self, **kw) -> GroundingRecord:
        rec = GroundingRecord(**kw)
        self._records.append(rec)
        return rec

    # ------------------------------------------------------------------ resolve
    def resolve(self, page: Page, target: ElementTarget, timeout_ms: int, *, kind: str = "click",
                purpose: str = "action") -> Any:
        t0 = time.perf_counter()
        base = dict(purpose=purpose, intent=target.intent, selector=target.selector)
        last: tuple[list[Scored], float, float] | None = None
        busy_seen = False
        while True:
            elapsed = (time.perf_counter() - t0) * 1000
            # ---- Tier 1a: literal selector
            exact = page.locator(target.selector)
            try:
                n = exact.count()
            except Exception:
                n = 0
            if n == 1:
                if kind == "read" or exact.is_visible():
                    waited = elapsed > timeout_ms  # only found thanks to busy-page patience
                    self._log(**base, tier=1, method="exact+wait" if waited else "exact", healed=waited,
                              confidence=1.0, chosen=target.selector,
                              latency_ms=_ms(t0), tier1_latency_ms=_ms(t0), tier2=self._t2_default())
                    return exact
                if exact.evaluate(_REVEAL_EXACT_JS):
                    page.locator('[data-qa-reveal="exact"]').first.click()
                    exact.wait_for(state="visible", timeout=2000)
                    self._log(**base, tier=1, method="exact+reveal", healed=True, confidence=1.0,
                              chosen=target.selector, latency_ms=_ms(t0), tier1_latency_ms=_ms(t0),
                              tier2=self._t2_default())
                    return exact
            # ---- Tier 1b: semantic DOM/accessibility match (never on a busy page)
            busy = bool(page.evaluate(BUSY_JS))
            busy_seen = busy_seen or busy
            if not busy and elapsed >= self.settle_ms:
                cands = page.evaluate(CANDIDATES_JS, kind)
                ranked = score_candidates(target, kind, cands)
                conf, margin = confidence(ranked, self.min_margin)
                last = (ranked, conf, margin)
                if ranked and conf >= self.threshold:
                    loc = self._use(page, ranked[0].cand)
                    self._log(**base, tier=1, method="semantic+reveal" if ranked[0].cand.get("reveal") is not None
                              else "semantic", healed=True, confidence=conf, margin=margin, candidates=len(ranked),
                              chosen=describe(ranked[0].cand), latency_ms=_ms(t0), tier1_latency_ms=_ms(t0),
                              tier2=self._t2_default())
                    return loc
            limit = self.patience_ms if busy else timeout_ms
            if elapsed >= limit:
                break
            page.wait_for_timeout(self.poll_ms)

        t1_ms = _ms(t0)
        ranked, conf, margin = last if last else ([], 0.0, 0.0)
        detail_busy = " (page still busy at patience limit)" if busy_seen and not last else ""
        # ---- Tier 2 fallback
        if not self._tier2_ok:
            self._log(**base, tier=None, method="unresolved", confidence=conf, margin=margin, candidates=len(ranked),
                      chosen=describe(ranked[0].cand) if ranked else None,
                      tier2="disabled" if isinstance(self.tier2, NullTier2) else "unavailable",
                      tier2_detail=self._tier2_why, latency_ms=_ms(t0), tier1_latency_ms=t1_ms)
            raise GroundingError(f"could not ground {target.intent!r} ({target.selector}): tier-1 confidence "
                                 f"{conf:.2f} < {self.threshold}{detail_busy}; tier 2 {self._tier2_why}")
        if not ranked:
            self._log(**base, tier=None, method="unresolved", candidates=0, tier2="no_candidates",
                      latency_ms=_ms(t0), tier1_latency_ms=t1_ms)
            raise GroundingError(f"could not ground {target.intent!r}: no candidate elements{detail_busy}")
        top = [r.cand for r in ranked[: self.top_k]]
        # Re-tag: candidate attributes are still on the page from the last scan.
        for c in top:
            c["_desc"] = describe(c)
        t2 = time.perf_counter()
        try:
            page.evaluate(MARKS_ADD_JS, top)
            shot = page.screenshot(type="png")
        finally:
            page.evaluate(MARKS_REMOVE_JS)
        choice = self.tier2.choose(screenshot_png=shot, target=target, kind=kind, candidates=top)
        t2_ms = _ms(t2)
        if choice.status != "ok":
            self._log(**base, tier=None, method="unresolved", confidence=conf, margin=margin, candidates=len(ranked),
                      tier2=choice.status, tier2_detail=choice.detail, latency_ms=_ms(t0), tier1_latency_ms=t1_ms,
                      tier2_latency_ms=t2_ms, tokens_in=choice.tokens_in, tokens_out=choice.tokens_out)
            raise GroundingError(f"could not ground {target.intent!r}: tier 2 {choice.status}: {choice.detail}")
        cand = next(c for c in top if c["idx"] == choice.index)
        loc = self._use(page, cand)
        self._log(**base, tier=2, method="vlm", healed=True, confidence=conf, margin=margin, candidates=len(ranked),
                  chosen=describe(cand), tier2="ok", tier2_detail=choice.detail, latency_ms=_ms(t0),
                  tier1_latency_ms=t1_ms, tier2_latency_ms=t2_ms, tokens_in=choice.tokens_in,
                  tokens_out=choice.tokens_out)
        return loc

    # ------------------------------------------------------------------ helpers
    def _t2_default(self) -> str:
        return "not_needed"

    @staticmethod
    def _use(page: Page, cand: dict):
        if cand.get("reveal") is not None:
            page.locator(f'[data-qa-reveal="{cand["reveal"]}"]').first.click()
        loc = page.locator(f'[data-qa-cand="{cand["idx"]}"]')
        if cand.get("reveal") is not None:
            loc.wait_for(state="visible", timeout=2000)
        return loc


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 2)
