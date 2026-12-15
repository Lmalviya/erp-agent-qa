"""Core contracts for erp-agent-qa (Pydantic v2).

Layering rule enforced by these types (see 00_system_overview):
* ``Action``s say *how to interact* (resolved later by the grounder in M3).
* ``Assertion``s say *whether business state is correct*; they are evaluated
  only by deterministic code in ``erp_qa.verification.assertions``. No LLM
  output type can produce an ``AssertionResult``.
* ``RCAVerdict`` evidence must reference spans/log lines that exist; the
  ``validate_evidence`` helper enforces that against a span set.
"""
from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

SERVICES = ("ui", "crm", "inventory", "billing", "fulfillment")
ServiceName = Literal["ui", "crm", "inventory", "billing", "fulfillment"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ============================================================================ targets
class ElementTarget(_Strict):
    """A UI element described redundantly.

    ``selector`` is what the static baseline uses. ``intent``/``role``/
    ``name``/``text`` are semantic hints the M3 grounder uses when the selector
    no longer resolves (UI drift). Journeys must always supply ``intent``.
    """

    intent: str = Field(min_length=3, description="Human description, e.g. 'Create order button'")
    selector: str = Field(description="CSS selector used by the deterministic tier")
    role: str | None = Field(default=None, description="ARIA role, e.g. button, combobox")
    name: str | None = Field(default=None, description="Accessible name / label text")
    text: str | None = Field(default=None, description="Visible text")


# ============================================================================ actions
class UIAction(_Strict):
    type: Literal["ui"] = "ui"
    kind: Literal["navigate", "click", "fill", "select", "capture_text"]
    target: ElementTarget | None = None
    path: str | None = Field(default=None, description="For navigate: path relative to ui_url")
    value: str | None = Field(default=None, description="For fill/select; supports {var} templating")
    capture_as: str | None = Field(default=None, description="For capture_text: variable name")
    capture_regex: str | None = Field(default=None, description="Optional regex; group 1 is captured")
    expect_navigation: bool = Field(default=False, description="Click submits a form / navigates")

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "navigate" and not self.path:
            raise ValueError("navigate requires path")
        if self.kind != "navigate" and self.target is None:
            raise ValueError(f"{self.kind} requires target")
        if self.kind in ("fill", "select") and self.value is None:
            raise ValueError(f"{self.kind} requires value")
        if self.kind == "capture_text" and not self.capture_as:
            raise ValueError("capture_text requires capture_as")
        return self


class APIAction(_Strict):
    type: Literal["api"] = "api"
    service: ServiceName
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str
    json_body: dict[str, Any] | list[Any] | None = None
    expect_status: int | None = None
    captures: dict[str, str] = Field(default_factory=dict, description="var name -> dotted JSON path")


Action = Annotated[Union[UIAction, APIAction], Field(discriminator="type")]


# ============================================================================ assertions
CompareOp = Literal["eq", "ne", "gt", "ge", "lt", "le", "contains", "matches"]


class DBAssertion(_Strict):
    """Read-only SQL against a service's SQLite DB; compare result rows exactly."""

    type: Literal["db"] = "db"
    id: str
    service: ServiceName
    sql: str
    params: dict[str, Any] = Field(default_factory=dict)
    expect_rows: list[dict[str, Any]] | None = None
    expect_row_count: int | None = None

    @model_validator(mode="after")
    def _check(self):
        if self.expect_rows is None and self.expect_row_count is None:
            raise ValueError("db assertion needs expect_rows or expect_row_count")
        if not self.sql.lstrip().lower().startswith(("select", "with")):
            raise ValueError("db assertions must be read-only SELECT/WITH queries")
        return self


class APIAssertion(_Strict):
    type: Literal["api"] = "api"
    id: str
    service: ServiceName
    path: str
    json_path: str = Field(description="Dotted path, list indexes allowed: 'lines.0.sku'")
    op: CompareOp = "eq"
    expected: Any
    expect_status: int = 200


class UIAssertion(_Strict):
    type: Literal["ui"] = "ui"
    id: str
    target: ElementTarget
    op: Literal["text_eq", "text_contains", "visible", "hidden"] = "text_eq"
    expected: str | None = None


class InvariantAssertion(_Strict):
    """Named deterministic business invariant from the invariant registry."""

    type: Literal["invariant"] = "invariant"
    id: str
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


Assertion = Annotated[
    Union[DBAssertion, APIAssertion, UIAssertion, InvariantAssertion], Field(discriminator="type")
]


# ============================================================================ journeys
class Step(_Strict):
    step_id: str = Field(pattern=r"^[a-z0-9_]+$")
    description: str
    action: Action
    assertions: list[Assertion] = Field(default_factory=list)


class Journey(_Strict):
    journey_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]+$")
    title: str
    tags: list[str] = Field(default_factory=list)
    services: list[ServiceName] = Field(description="Services the journey is expected to touch")
    variables: dict[str, Any] = Field(default_factory=dict)
    steps: list[Step] = Field(min_length=1)
    final_assertions: list[Assertion] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_ids(self):
        step_ids = [s.step_id for s in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("duplicate step_id")
        a_ids = [a.id for s in self.steps for a in s.assertions] + [a.id for a in self.final_assertions]
        if len(a_ids) != len(set(a_ids)):
            raise ValueError("duplicate assertion id")
        return self


# ============================================================================ results
class Verdict(str, Enum):
    PASSED = "passed"
    FAILED = "failed"     # an assertion evaluated to False
    ERROR = "error"       # the journey could not be executed (e.g. element not found)
    SKIPPED = "skipped"


class AssertionResult(_Strict):
    assertion_id: str
    type: str
    passed: bool
    expected: Any = None
    actual: Any = None
    message: str = ""
    inconclusive: bool = Field(
        default=False,
        description="The check could not be evaluated (target element / JSON key absent). Never a pass; "
                    "the journey is reported as ERROR, not FAILED, unless a conclusive check failed.")
    healed: str | None = Field(
        default=None,
        description="Set when the *location* of the observed value was healed (UI element re-grounded or API "
                    "field remapped). The comparison itself is always the strict deterministic one.")


class GroundingRecord(_Strict):
    """One grounding decision (M3). Produced by the grounder, never by assertions.

    ``tier`` 1 = deterministic selector / DOM+accessibility matching; 2 = VLM/LLM
    fallback over the same candidate set. ``healed`` means the literal selector
    (or JSON path) would not have worked as-is.
    """

    purpose: Literal["action", "assertion", "api_field"]
    intent: str
    selector: str
    tier: Literal[1, 2] | None = Field(description="None = unresolved")
    method: str = Field(description="exact | exact+reveal | semantic | semantic+reveal | vlm | field_remap | unresolved")
    healed: bool = False
    confidence: float | None = None
    margin: float | None = None
    candidates: int = 0
    chosen: str | None = Field(default=None, description="Short descriptor of the element/field actually used")
    tier2: Literal["not_needed", "disabled", "unavailable", "no_candidates", "ok", "rejected", "error"] = "not_needed"
    tier2_detail: str | None = None
    latency_ms: float = 0.0
    tier1_latency_ms: float = 0.0
    tier2_latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0


class StepResult(_Strict):
    step_id: str
    status: Verdict
    latency_ms: float
    trace_id: str | None = None
    span_id: str | None = None
    error: str | None = None
    assertions: list[AssertionResult] = Field(default_factory=list)
    grounding: list[GroundingRecord] = Field(default_factory=list)


class JourneyRunResult(_Strict):
    run_id: str
    journey_id: str
    status: Verdict
    trace_id: str | None
    started_at: float
    duration_ms: float
    reset_ms: float | None = None
    variables: dict[str, Any] = Field(default_factory=dict)
    steps: list[StepResult]
    final_assertions: list[AssertionResult] = Field(default_factory=list)
    final_grounding: list[GroundingRecord] = Field(default_factory=list)

    @property
    def failed_assertions(self) -> list[AssertionResult]:
        out = [a for s in self.steps for a in s.assertions if not a.passed]
        return out + [a for a in self.final_assertions if not a.passed]


# ============================================================================ telemetry
class TelemetrySpan(_Strict):
    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    span_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    parent_span_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    name: str
    service: str
    kind: str
    start_ns: int
    end_ns: int
    status_code: Literal["UNSET", "OK", "ERROR"]
    status_message: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    events: list[dict[str, Any]] = Field(default_factory=list)
    run_id: str | None = None
    journey_id: str | None = None
    step_id: str | None = None

    @property
    def duration_ms(self) -> float:
        return (self.end_ns - self.start_ns) / 1e6


# ============================================================================ RCA
FaultCategory = Literal["ui_drift", "logic_bug", "data_fault", "infra_error", "unknown"]


class EvidencePointer(_Strict):
    kind: Literal["span", "log", "db_diff", "ui_diff", "assertion", "metric"]
    ref: str = Field(description="span_id, 'log:<service>:<line_no>', assertion id, ...")
    trace_id: str | None = None
    quote: str = Field(description="Verbatim excerpt supporting the claim", max_length=2000)


class RCAVerdict(_Strict):
    run_id: str
    journey_id: str
    suspected_service: ServiceName | Literal["unknown"]
    ranked_services: list[ServiceName] = Field(max_length=len(SERVICES))
    fault_category: FaultCategory
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str
    evidence: list[EvidencePointer] = Field(default_factory=list)
    produced_by: str = Field(description="Component/model that produced the verdict")

    @model_validator(mode="after")
    def _check(self):
        if self.fault_category != "unknown" and not self.evidence:
            raise ValueError("a classified verdict must cite at least one evidence pointer")
        if len(set(self.ranked_services)) != len(self.ranked_services):
            raise ValueError("ranked_services must be unique")
        if self.suspected_service != "unknown" and self.ranked_services and self.ranked_services[0] != self.suspected_service:
            raise ValueError("suspected_service must be ranked first")
        return self

    def validate_evidence(self, spans: list[TelemetrySpan], assertion_ids: set[str] | None = None) -> list[str]:
        """Return a list of evidence refs that do NOT resolve (hallucinated pointers)."""
        span_ids = {s.span_id for s in spans}
        bad = []
        for ev in self.evidence:
            if ev.kind == "span" and ev.ref not in span_ids:
                bad.append(ev.ref)
            elif ev.kind == "assertion" and assertion_ids is not None and ev.ref not in assertion_ids:
                bad.append(ev.ref)
        return bad
