"""Deterministic journey executor (the *static baseline* runner).

Binds every UI action to its literal ``ElementTarget.selector`` — no healing,
no fallback. In M2 this is the baseline whose failure rate under UI/schema
drift the M3 hybrid agent must beat; in M3 the grounder plugs in through
``ElementResolver``.

Outcome semantics (important for False-Pass accounting later):
* ``ERROR``  — the journey could not be *executed* (element missing, timeout,
  unexpected HTTP status). Downstream steps are SKIPPED and final assertions
  are not evaluated.
* ``FAILED`` — the journey executed, but a deterministic assertion was false.
* ``PASSED`` — every step executed and every assertion held.
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Any, Protocol

import httpx
from opentelemetry.trace import Status, StatusCode
from playwright.sync_api import Page, sync_playwright

from erp_qa.core.sandbox import Sandbox
from erp_qa.core.schemas import (
    APIAction,
    AssertionResult,
    ElementTarget,
    Journey,
    JourneyRunResult,
    Step,
    StepResult,
    UIAction,
    Verdict,
)
from erp_qa.core.templating import json_path_get, render
from erp_qa.execution.browser import launch_browser
from erp_qa.telemetry.tracing import ids, propagation_headers, runner_tracer
from erp_qa.verification.assertions import AssertionEngine


class StepExecutionError(RuntimeError):
    pass


class ElementResolver(Protocol):
    def resolve(self, page: Page, target: ElementTarget, timeout_ms: int, *, kind: str = "click",
                purpose: str = "action") -> Any: ...


class StaticSelectorResolver:
    """Baseline: the literal CSS selector or nothing."""

    name = "static"
    heals_assertions = False

    def resolve(self, page: Page, target: ElementTarget, timeout_ms: int, *, kind: str = "click",
                purpose: str = "action"):
        loc = page.locator(target.selector)
        try:
            loc.first.wait_for(state="attached", timeout=timeout_ms)
        except Exception as exc:
            raise StepExecutionError(f"element not found: {target.selector!r} ({target.intent})") from exc
        if loc.count() != 1:
            raise StepExecutionError(f"selector {target.selector!r} matched {loc.count()} elements")
        return loc


def new_run_id() -> str:
    return f"run-{time.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"


class JourneyExecutor:
    def __init__(self, sandbox: Sandbox, *, resolver: ElementResolver | None = None,
                 headless: bool = True, action_timeout_ms: int = 5000, contracts=None):
        self.sb = sandbox
        self.resolver = resolver or StaticSelectorResolver()
        self.contracts = contracts  # erp_qa.grounding.schema_heal.ContractStore (M3) or None
        self.headless = headless
        self.timeout_ms = action_timeout_ms
        self.tracer, self.provider = runner_tracer(sandbox.collector_url)
        self._pw_cm = None
        self._browser = None

    # ------------------------------------------------------------------ browser lifecycle
    def __enter__(self) -> "JourneyExecutor":
        """Keep one browser for many runs (each run still gets a fresh context: no shared cookies/cache)."""
        self._pw_cm = sync_playwright()
        pw = self._pw_cm.__enter__()
        self._browser = launch_browser(pw, headless=self.headless)
        return self

    def __exit__(self, *exc) -> None:
        if self._browser is not None:
            self._browser.close()
        if self._pw_cm is not None:
            self._pw_cm.__exit__(*exc)
        self._browser = self._pw_cm = None

    # ------------------------------------------------------------------ reset
    def reset_sandbox(self) -> float:
        t0 = time.perf_counter()
        # Every service (UI included) restores its baseline and clears injected faults.
        for name, svc in self.sb.services.items():
            httpx.post(f"{svc.url}/admin/reset", timeout=10).raise_for_status()
        return (time.perf_counter() - t0) * 1000

    # ------------------------------------------------------------------ run
    def run(self, journey: Journey, *, run_id: str | None = None, reset: bool = True) -> JourneyRunResult:
        run_id = run_id or new_run_id()
        reset_ms = self.reset_sandbox() if reset else None
        variables: dict[str, Any] = dict(journey.variables)
        started = time.time()
        t0 = time.perf_counter()
        step_results: list[StepResult] = []
        final_results: list[AssertionResult] = []

        owns_browser = self._browser is None
        if owns_browser:
            self.__enter__()
        try:
            context = self._browser.new_context()
            page = context.new_page()
            page.set_default_timeout(self.timeout_ms)
            with self.tracer.start_as_current_span(
                f"qa.journey {journey.journey_id}",
                attributes={"qa.journey_id": journey.journey_id, "qa.run_id": run_id,
                            "qa.resolver": getattr(self.resolver, "name", "custom")},
            ) as root:
                trace_id, _ = ids(root)
                aborted = False
                for step in journey.steps:
                    if aborted:
                        step_results.append(StepResult(step_id=step.step_id, status=Verdict.SKIPPED, latency_ms=0.0))
                        continue
                    sr = self._run_step(page, journey, run_id, step, variables)
                    step_results.append(sr)
                    aborted = sr.status == Verdict.ERROR or (
                        sr.status == Verdict.FAILED and any(a.inconclusive for a in sr.assertions))

                final_grounding = []
                if not aborted:
                    headers = propagation_headers(root, journey.journey_id, run_id, "final_assertions")
                    engine = self._engine(page, lambda: headers)
                    final_results = [engine.evaluate(a, variables) for a in journey.final_assertions]
                    final_grounding = self._drain()

                status = self._overall(step_results, final_results)
                root.set_attribute("qa.status", status.value)
                if status != Verdict.PASSED:
                    root.set_status(Status(StatusCode.ERROR, f"journey {status.value}"))
            context.close()
        finally:
            if owns_browser:
                self.__exit__(None, None, None)
        self.provider.force_flush()

        return JourneyRunResult(
            run_id=run_id, journey_id=journey.journey_id, status=status, trace_id=trace_id,
            started_at=started, duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            reset_ms=round(reset_ms, 2) if reset_ms is not None else None,
            variables=variables, steps=step_results, final_assertions=final_results,
            final_grounding=final_grounding,
        )

    def _engine(self, page: Page, headers_fn) -> AssertionEngine:
        heal_ui = getattr(self.resolver, "heals_assertions", False)
        return AssertionEngine(self.sb, page, headers_fn, ui_resolver=self.resolver if heal_ui else None,
                               contracts=self.contracts)

    def _drain(self) -> list:
        recs = list(getattr(self.resolver, "drain", lambda: [])())
        if self.contracts is not None:
            recs += self.contracts.drain()
        return recs

    @staticmethod
    def _overall(steps: list[StepResult], finals: list[AssertionResult]) -> Verdict:
        """A conclusive business-check failure dominates; otherwise any non-executable
        step or inconclusive check makes the run ERROR (could not verify)."""
        if any(s.status == Verdict.FAILED for s in steps) or any(not a.passed and not a.inconclusive for a in finals):
            return Verdict.FAILED
        if any(s.status == Verdict.ERROR for s in steps) or any(a.inconclusive for a in finals):
            return Verdict.ERROR
        return Verdict.PASSED

    # ------------------------------------------------------------------ step
    def _run_step(self, page: Page, journey: Journey, run_id: str, step: Step, variables: dict) -> StepResult:
        with self.tracer.start_as_current_span(
            f"qa.step {step.step_id}",
            attributes={"qa.journey_id": journey.journey_id, "qa.run_id": run_id, "qa.step_id": step.step_id,
                        "qa.action": f"{step.action.type}:{getattr(step.action, 'kind', step.action.method if isinstance(step.action, APIAction) else '')}"},
        ) as span:
            trace_id, span_id = ids(span)
            headers = propagation_headers(span, journey.journey_id, run_id, step.step_id)
            t0 = time.perf_counter()
            try:
                if isinstance(step.action, UIAction):
                    page.set_extra_http_headers(headers)
                    self._ui(page, step.action, variables)
                else:
                    self._api(step.action, variables, headers)
            except Exception as exc:
                latency = (time.perf_counter() - t0) * 1000
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))
                return StepResult(step_id=step.step_id, status=Verdict.ERROR, latency_ms=round(latency, 2),
                                  trace_id=trace_id, span_id=span_id, error=f"{type(exc).__name__}: {exc}"[:1000],
                                  grounding=self._drain())
            latency = (time.perf_counter() - t0) * 1000
            engine = self._engine(page, lambda: headers)
            results = [engine.evaluate(a, variables) for a in step.assertions]
            if all(r.passed for r in results):
                status = Verdict.PASSED
            elif any(not r.passed and not r.inconclusive for r in results):
                status = Verdict.FAILED
            else:  # only inconclusive checks: the page is not in an observable state -> abort like a missing element
                status = Verdict.ERROR
            if status != Verdict.PASSED:
                span.set_status(Status(StatusCode.ERROR, "assertion failed"))
            span.set_attribute("qa.step_latency_ms", round(latency, 2))
            return StepResult(step_id=step.step_id, status=status, latency_ms=round(latency, 2),
                              trace_id=trace_id, span_id=span_id, assertions=results, grounding=self._drain())

    def _ui(self, page: Page, a: UIAction, variables: dict) -> None:
        if a.kind == "navigate":
            resp = page.goto(f"{self.sb.ui_url}{render(a.path, variables)}", wait_until="load")
            if resp is None or resp.status >= 400:
                raise StepExecutionError(f"navigate {a.path} -> HTTP {resp.status if resp else 'n/a'}")
            return
        loc = self.resolver.resolve(page, a.target, self.timeout_ms,
                                    kind="read" if a.kind == "capture_text" else a.kind, purpose="action")
        if a.kind == "click":
            if a.expect_navigation:
                with page.expect_navigation(wait_until="load", timeout=self.timeout_ms * 2):
                    loc.click()
            else:
                loc.click()
        elif a.kind == "fill":
            loc.fill(str(render(a.value, variables)))
        elif a.kind == "select":
            loc.select_option(str(render(a.value, variables)))
        elif a.kind == "capture_text":
            text = loc.first.inner_text().strip()
            if a.capture_regex:
                m = re.search(a.capture_regex, text)
                if not m:
                    raise StepExecutionError(f"capture regex {a.capture_regex!r} did not match {text!r}")
                text = m.group(1)
            variables[a.capture_as] = int(text) if text.isdigit() else text

    def _api(self, a: APIAction, variables: dict, headers: dict) -> None:
        r = httpx.request(a.method, f"{self.sb.url(a.service)}{render(a.path, variables)}",
                          json=render(a.json_body, variables), headers=headers, timeout=15)
        if a.expect_status is not None and r.status_code != a.expect_status:
            raise StepExecutionError(f"{a.method} {a.path}: expected HTTP {a.expect_status}, got {r.status_code}: {r.text[:200]}")
        if a.captures:
            body = r.json()
            for var, path in a.captures.items():
                if self.contracts is not None:
                    variables[var], _ = self.contracts.lookup(a.service, a.path, path, body)
                else:
                    variables[var] = json_path_get(body, path)
