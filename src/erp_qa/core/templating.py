"""Tiny, explicit {var} templating for journey values (no eval, no Jinja)."""
from __future__ import annotations

import re
from typing import Any

_VAR = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def render(value: Any, variables: dict[str, Any]) -> Any:
    if isinstance(value, str):
        full = _VAR.fullmatch(value)
        if full:  # "{order_id}" keeps the variable's native type
            return variables[full.group(1)]
        return _VAR.sub(lambda m: str(variables[m.group(1)]), value)
    if isinstance(value, dict):
        return {k: render(v, variables) for k, v in value.items()}
    if isinstance(value, list):
        return [render(v, variables) for v in value]
    return value


def json_path_get(doc: Any, path: str) -> Any:
    cur = doc
    for part in path.split(".") if path else []:
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            if part not in cur:
                raise KeyError(f"json path '{path}': missing key '{part}'")
            cur = cur[part]
        else:
            raise KeyError(f"json path '{path}': cannot descend into {type(cur).__name__}")
    return cur
