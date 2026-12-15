"""ScreenSpot-Pro adapter (GUI grounding on professional high-resolution apps).

Source: Hugging Face dataset ``likaixin/ScreenSpot-Pro`` (MIT licence per the
dataset card). One annotation file per application/platform under
``annotations/*.json``; screenshots under ``images/<app>_<platform>/``.

Standard metric: a prediction is correct when the predicted click point lies
inside the target bbox ([x1, y1, x2, y2] in absolute screenshot pixels).
Used in M3 to evaluate the Tier-2 VLM grounder outside our own console.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

HF_REPO = "likaixin/ScreenSpot-Pro"
HF_REVISION = "210e78d3844251110bff86c95835ebd37a6930fa"  # pinned dataset commit
_BASE = f"https://huggingface.co/datasets/{HF_REPO}/resolve/{HF_REVISION}"


class GroundingSample(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    img_filename: str
    bbox: list[float] = Field(min_length=4, max_length=4)
    instruction: str = Field(min_length=1)
    application: str
    platform: str
    img_size: list[int] = Field(min_length=2, max_length=2)
    ui_type: Literal["text", "icon"]
    group: str

    @model_validator(mode="after")
    def _bbox_inside_image(self):
        x1, y1, x2, y2 = self.bbox
        w, h = self.img_size
        if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
            raise ValueError(f"{self.id}: bbox {self.bbox} not inside image {self.img_size}")
        return self

    def hit(self, x: float, y: float) -> bool:
        x1, y1, x2, y2 = self.bbox
        return x1 <= x <= x2 and y1 <= y <= y2

    @property
    def center(self) -> tuple[float, float]:
        x1, y1, x2, y2 = self.bbox
        return (x1 + x2) / 2, (y1 + y2) / 2


def load_annotations(path: str | Path) -> list[GroundingSample]:
    """Load one annotations/*.json file or every file in a directory."""
    p = Path(path)
    files = sorted(p.glob("*.json")) if p.is_dir() else [p]
    return [GroundingSample.model_validate(r) for f in files for r in json.loads(f.read_text())]


def fetch(dest: str | Path, apps: list[str], with_images: int = 0) -> Path:
    """Download annotation files (and the first N images of each) at the pinned revision."""
    dest = Path(dest)
    (dest / "annotations").mkdir(parents=True, exist_ok=True)
    with httpx.Client(follow_redirects=True, timeout=120) as c:
        for app in apps:
            r = c.get(f"{_BASE}/annotations/{app}.json")
            r.raise_for_status()
            (dest / "annotations" / f"{app}.json").write_bytes(r.content)
            for s in json.loads(r.content)[:with_images]:
                img = dest / "images" / s["img_filename"]
                if not img.exists():
                    img.parent.mkdir(parents=True, exist_ok=True)
                    ri = c.get(f"{_BASE}/images/{s['img_filename']}")
                    ri.raise_for_status()
                    img.write_bytes(ri.content)
    return dest
