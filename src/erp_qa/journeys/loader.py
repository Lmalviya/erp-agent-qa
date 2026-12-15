"""Load and validate journey definitions (YAML -> ``Journey``)."""
from __future__ import annotations

from pathlib import Path

import yaml

from erp_qa.core.schemas import Journey


def load_journey(path: str | Path) -> Journey:
    data = yaml.safe_load(Path(path).read_text())
    return Journey.model_validate(data)


def load_journeys(directory: str | Path) -> list[Journey]:
    return [load_journey(p) for p in sorted(Path(directory).glob("*.yaml"))]
