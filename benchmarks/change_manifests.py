"""Derive a ChangeManifest for each mutation *mechanically*, as a commit diff would show it.

Benchmark-side (knows the mutation mechanism; the impact agent does not):
* Python: every ``if ...faults.active("<id>") ...:`` block is the changed hunk;
  its enclosing function and the identifiers / string constants on those lines
  are recorded. (The flag id itself is excluded: commits do not carry labels.)
* Templates: each template is rendered with the flag off and on against one
  generic stub page state; the changed output lines are the diff, from which
  element ids / test ids / names / words are extracted.
* Data: ``apply_sql`` is the migration; table, op, key values and columns are parsed.
"""
from __future__ import annotations

import ast
import difflib
import re
from pathlib import Path
from types import SimpleNamespace as NS

import jinja2

from erp_qa.impact.manifest import ChangeManifest, CodeChange, DataChange, TemplateChange
from erp_qa.impact.static_map import default_modules
from mock_erp.mutations.registry import Mutation

REPO = Path(__file__).resolve().parents[1]
TEMPLATES = REPO / "mock_erp" / "ui" / "templates"
GENERIC = {"ctx", "faults", "active", "self", "conn", "execute", "none", "true", "false", "not", "and", "or"}


def _idents_of(node: ast.AST, flag: str) -> list[str]:
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value != flag:
            out += re.findall(r"[A-Za-z_][\w-]*", n.value)
            if len(n.value) < 40:
                out.append(n.value)
        elif isinstance(n, ast.Name):
            out.append(n.id)
        elif isinstance(n, ast.Attribute):
            out.append(n.attr)
    return sorted({x for x in out if x.lower() not in GENERIC})


def _is_flag_test(test: ast.AST, flag: str) -> bool:
    for n in ast.walk(test):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "active"
                and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == flag):
            return True
    return False


def code_changes(flag: str) -> list[CodeChange]:
    out = []
    for svc, path in default_modules(REPO).items():
        tree = ast.parse(path.read_text())
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for n in ast.walk(fn):
                if isinstance(n, ast.If) and _is_flag_test(n.test, flag):
                    # innermost enclosing function wins
                    inner = [f for f in ast.walk(fn) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                             and f.lineno <= n.lineno <= (f.end_lineno or f.lineno)]
                    owner = max(inner, key=lambda f: f.lineno).name
                    out.append(CodeChange(service=svc, file=str(path.relative_to(REPO)), function=owner,
                                          identifiers=_idents_of(n, flag)))
    # de-duplicate (outer/inner walks)
    uniq = {(c.service, c.function, tuple(c.identifiers)): c for c in out}
    return list(uniq.values())


def _stub_context() -> dict:
    cust = NS(id="C-STUB", name="Stub Customer", tax_region="XX")
    order = NS(id=1, status="DRAFT", customer=cust, subtotal_cents=100, tax_cents=10, total_cents=110,
               failure_reason=None, lines=[NS(sku="SKU-STUB", qty=1, unit_price_cents=100)])
    return {"customers": [cust], "products": [NS(sku="SKU-STUB", name="Stub", unit_price_cents=100, stock_on_hand=1)],
            "order": order, "orders": [NS(id=1, customer_id="C-STUB", status="DRAFT", total_cents=110)],
            "error": None, "render_delay_ms": 6000, "request": None}


def _render(name: str, flag: str | None) -> list[str]:
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(str(TEMPLATES)), autoescape=True)
    env.filters["money"] = lambda c: f"{(c or 0) / 100:.2f}"
    env.globals["fault"] = lambda x: x == flag
    try:
        html = env.get_template(name).render(**_stub_context())
    except Exception as exc:  # pragma: no cover - template needs context not in the stub
        return [f"<render error {exc}>"]
    return [ln.strip() for ln in html.splitlines() if ln.strip()]


def template_changes(flag: str) -> list[TemplateChange]:
    out = []
    for p in sorted(TEMPLATES.glob("*.html")):
        if p.name == "base.html":
            continue
        before, after = _render(p.name, None), _render(p.name, flag)
        changed = [ln[2:] for ln in difflib.ndiff(before, after) if ln[:2] in ("+ ", "- ")]
        if not changed:
            continue
        text = "\n".join(changed)
        ids = re.findall(r'\b(?:id|data-testid|name|for|aria-controls)="([^"]+)"', text)
        words = re.findall(r">([^<>]{2,60})<", text)
        out.append(TemplateChange(file=p.name, element_ids=sorted(set(ids)),
                                  identifiers=sorted({w.strip() for w in words if w.strip()})))
    return out


def data_changes(m: Mutation) -> list[DataChange]:
    out = []
    for sql in m.apply_sql:
        op = re.match(r"\s*(UPDATE|DELETE\s+FROM|INSERT\s+INTO)\s+(\w+)", sql, re.I)
        if not op:
            continue
        keys = re.findall(r"WHERE\s+\w+\s*=\s*'([^']+)'", sql, re.I)
        cols = re.findall(r"SET\s+(\w+)\s*=", sql, re.I) + re.findall(r"WHERE\s+(\w+)\s*=", sql, re.I)
        out.append(DataChange(service=m.root_service, table=op.group(2), op=op.group(1).split()[0].upper(),
                              keys=keys, columns=cols))
    return out


def manifest_for(m: Mutation) -> ChangeManifest:
    return ChangeManifest(change_id=m.id, code=code_changes(m.id), templates=template_changes(m.id),
                          data=data_changes(m))


if __name__ == "__main__":
    from mock_erp.mutations.registry import CATALOG
    for m in CATALOG:
        print(manifest_for(m).model_dump_json(exclude_defaults=True))
