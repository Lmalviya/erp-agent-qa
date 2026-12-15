"""Tier-1 semantic scoring: ElementTarget vs DOM/accessibility candidates.

Pure functions, no browser — unit-testable. The scorer never sees an
assertion's *expected value*, so it cannot "heal" towards whichever element
happens to show the right answer (see ADR-002, false-pass guard).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from erp_qa.core.schemas import ElementTarget

# Generic UI-vocabulary normalisation (not tied to any page or mutation).
ABBREV = {
    "btn": "button", "qty": "quantity", "cust": "customer", "num": "number", "no": "number", "nbr": "number",
    "desc": "description", "addr": "address", "amt": "amount", "ref": "reference", "msg": "message",
    "err": "error", "info": "information", "nav": "navigation", "img": "image", "cnt": "count",
    "txt": "text", "lbl": "label", "dlg": "dialog", "chk": "checkbox", "sel": "select", "pwd": "password",
}
# Words that describe *what kind* of control, not *which* one.
ROLE_WORDS = {
    "button": "button", "link": "link", "dropdown": "combobox", "combobox": "combobox", "select": "combobox",
    "picker": "combobox", "input": "textbox", "field": "textbox", "textbox": "textbox", "box": None,
    "tab": "tab", "heading": "heading", "title": None, "checkbox": "checkbox",
}
STOP = {"the", "a", "an", "of", "to", "for", "in", "on", "and", "or", "with", "this", "that", "page", "element", "control"}
KIND_ROLES = {
    "click": {"button", "link", "tab", "menuitem"},
    "fill": {"textbox", "spinbutton", "searchbox"},
    "select": {"combobox", "listbox"},
}
WEIGHTS = {"role": 0.30, "name": 0.30, "ident": 0.25, "intent": 0.15}


def tokens(*texts: str | None) -> set[str]:
    out: set[str] = set()
    for t in texts:
        if not t:
            continue
        t = re.sub(r"([a-z])([A-Z])", r"\1 \2", t)  # camelCase
        for w in re.split(r"[^A-Za-z0-9]+", t.lower()):
            if not w or w in STOP or w.isdigit():
                continue
            w = ABBREV.get(w, w)
            if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
                w = w[:-1]
            out.add(w)
    return out


def dice(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def selector_tokens(selector: str) -> set[str]:
    # '#create-order-btn', '[data-testid=x]', 'form .y' -> identifier words only
    idents = re.findall(r"[#.]([A-Za-z0-9_-]+)|=\s*['\"]?([A-Za-z0-9_-]+)", selector or "")
    return tokens(*[a or b for a, b in idents])


@dataclass
class Scored:
    cand: dict
    score: float
    parts: dict = field(default_factory=dict)


def target_role(target: ElementTarget, kind: str) -> str | None:
    """Explicit role, else the role word that is the *head noun* of the intent
    ("Customer dropdown" -> combobox; "Order number in heading" -> none: the head
    is "number", "heading" sits in a prepositional modifier)."""
    if target.role:
        return target.role.lower()
    head = re.split(r"\b(?:in|on|of|from|under|inside|within|next to|near)\b", target.intent.lower())[0]
    words = [w for w in re.split(r"[^a-z0-9]+", head) if w]
    return ROLE_WORDS.get(words[-1]) if words else None


def score_candidates(target: ElementTarget, kind: str, cands: list[dict]) -> list[Scored]:
    want_role = target_role(target, kind)
    t_name = tokens(target.name, target.text)
    t_intent = {w for w in tokens(target.intent) if w not in ROLE_WORDS}
    t_sel = {w for w in selector_tokens(target.selector)}
    allowed = KIND_ROLES.get(kind)
    out: list[Scored] = []
    for c in cands:
        role = (c.get("role") or "").lower()
        if allowed is not None and role not in allowed:
            continue
        if c.get("disabled") and kind in ("click", "fill", "select"):
            continue
        # Visible text is a *name* only for clickables (a button's text is its label). For
        # fields, dropdowns and read targets the text is the current value / option list
        # and says nothing about which element it is.
        c_name = tokens(c["aria_label"], c["label"], c["text"] if kind == "click" else "", c["placeholder"],
                        c["title"], c.get("context", ""))
        c_ident = tokens(c["id"], c["testid"], c["name"], c.get("field", ""))
        parts = {
            "name": dice(t_name or t_intent, c_name),
            "ident": dice(t_sel, c_ident),
            "intent": dice(t_intent, c_name | c_ident),
        }
        weights = dict(WEIGHTS)
        if want_role:
            parts["role"] = 1.0 if role == want_role else 0.0
        else:  # no role expectation (e.g. a read target): redistribute its weight
            weights.pop("role")
        total = sum(weights.values())
        s = sum(weights[k] * parts[k] for k in weights) / total
        out.append(Scored(cand=c, score=round(s, 4), parts={k: round(v, 3) for k, v in parts.items()}))
    out.sort(key=lambda x: (-x.score, x.cand["idx"]))
    return out


def confidence(ranked: list[Scored], min_margin: float) -> tuple[float, float]:
    """(confidence, margin). Confidence is the top score, scaled down when the
    runner-up is too close for the choice to be unambiguous."""
    if not ranked:
        return 0.0, 0.0
    s1 = ranked[0].score
    s2 = ranked[1].score if len(ranked) > 1 else 0.0
    margin = s1 - s2
    conf = s1 if margin >= min_margin else s1 * (margin / min_margin)
    return round(conf, 4), round(margin, 4)


def describe(c: dict) -> str:
    bits = [c["tag"]]
    if c["id"]:
        bits.append(f"#{c['id']}")
    if c["role"]:
        bits.append(f"role={c['role']}")
    name = c["aria_label"] or c["label"] or c["text"] or c["placeholder"]
    if name:
        bits.append(f"name={name[:40]!r}")
    if c.get("context"):
        bits.append(f"ctx={c['context'][:20]!r}")
    if c.get("reveal") is not None:
        bits.append(f"behind={c['reveal_text']!r}")
    return " ".join(bits)
