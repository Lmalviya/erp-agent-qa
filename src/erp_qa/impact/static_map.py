"""Static analysis of the system under test's *source* (read as text, never imported).

Builds, per service module:
* route table: ``(METHOD, path) -> handler function`` from ``@app.<method>("...")`` decorators;
* intra-module call graph, so a changed helper maps to every route whose
  handler reaches it;
* for the UI module, which templates each route renders.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


@dataclass
class ServiceMap:
    service: str
    routes: dict[str, str] = field(default_factory=dict)          # "POST /invoices" -> handler
    calls: dict[str, set[str]] = field(default_factory=dict)       # function -> callees (same module)
    templates: dict[str, set[str]] = field(default_factory=dict)   # handler -> template files

    def routes_reaching(self, function: str) -> set[str]:
        """Routes whose handler is, or transitively calls, ``function``."""
        out = set()
        for route, handler in self.routes.items():
            seen, stack = set(), [handler]
            while stack:
                f = stack.pop()
                if f == function:
                    out.add(route)
                    break
                if f in seen:
                    continue
                seen.add(f)
                stack.extend(self.calls.get(f, ()))
        return out

    def routes_rendering(self, template: str) -> set[str]:
        return {r for r, h in self.routes.items() if template in self.templates.get(h, set())}


def analyse_module(service: str, path: Path) -> ServiceMap:
    tree = ast.parse(path.read_text(), filename=str(path))
    sm = ServiceMap(service=service)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for name, fn in funcs.items():
        for dec in fn.decorator_list:
            if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr in HTTP_METHODS
                    and dec.args and isinstance(dec.args[0], ast.Constant)):
                sm.routes[f"{dec.func.attr.upper()} {dec.args[0].value}"] = name
        callees, tmpl = set(), set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Name) and f.id in funcs:
                    callees.add(f.id)
                if isinstance(f, ast.Attribute) and f.attr == "TemplateResponse":
                    for a in node.args:
                        if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.endswith(".html"):
                            tmpl.add(a.value)
        sm.calls[name] = callees
        sm.templates[name] = tmpl
    return sm


def analyse(modules: dict[str, Path]) -> dict[str, ServiceMap]:
    return {svc: analyse_module(svc, p) for svc, p in modules.items()}


def default_modules(repo: Path) -> dict[str, Path]:
    """Layout of the bundled mock ERP (the only SUT in this project)."""
    base = repo / "mock_erp"
    mods = {p.stem: p for p in (base / "services").glob("*.py") if not p.stem.startswith("_")}
    mods["ui"] = base / "ui" / "app.py"
    return mods


def enclosing_functions(path: Path) -> dict[int, str]:
    """line number -> innermost enclosing function name (for diff hunks)."""
    tree = ast.parse(path.read_text())
    out: dict[int, str] = defaultdict(str)
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for ln in range(fn.lineno, (fn.end_lineno or fn.lineno) + 1):
                out[ln] = fn.name  # inner functions are visited later and overwrite
    return out
