"""Download the pinned external dataset subsets used by erp-agent-qa.

    python -m benchmarks.datasets.fetch            # everything below
    python -m benchmarks.datasets.fetch ocel       # one family

Files land in data/external/ (gitignored: third-party data is never committed).
Every archive is verified against a pinned SHA-256 so results stay reproducible.
Hosts needed: zenodo.org, huggingface.co (+ its CDN hosts for images).
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import httpx

from benchmarks.datasets import screenspot_pro

REPO = Path(__file__).resolve().parents[2]
DEST = REPO / "data" / "external"

# (family, relative path, url, sha256, licence / citation)
SOURCES = [
    ("ocel", "ocel/order_management.json",
     "https://zenodo.org/records/18376622/files/order_management.json?download=1",
     "8361c57f6ad55192dbe572ac345daa13fd9bba0edf1584f36a0c69eca882f9c9",
     "CC-BY-4.0 - Order Management Object-centric Event Log in OCEL 2.0 Standard (Zenodo 18376622)"),
    ("ocel", "ocel/3_o2c_json.zip",
     "https://zenodo.org/records/18333927/files/3_o2c.zip?download=1",
     "679903c8db33dd78b0231a42981a2a27c00e9f38ddac3e30055c07a20acb0b66",
     "CC-BY-4.0 - Collection of Object-Centric Event Logs, JSON spec, O2C log (Zenodo 18333927)"),
    ("rcaeval", "rcaeval/RE1-OB.zip",
     "https://zenodo.org/records/14590730/files/RE1-OB.zip?download=1",
     "4a709297e0a829f0f2ee8a7792a6d74da32d663c600565b7fffc860963b840c4",
     "RCAEval benchmark (Pham et al.), Zenodo 14590730 - metrics only"),
    ("rcaeval", "rcaeval/RE3-SS.zip",
     "https://zenodo.org/records/14590730/files/RE3-SS.zip?download=1",
     "6c760fe241e7c4ec11c280a55388b2361ddb31e074c1b97893b11c8c334def08",
     "RCAEval RE3 Sock Shop - metrics + logs (traces.csv header-only)"),
    ("rcaeval", "rcaeval/RE3-OB.zip",
     "https://zenodo.org/records/14590730/files/RE3-OB.zip?download=1",
     "4885c87665ee4f1c80734b0e8f0411f91f6dae5751b7506ee90a29f12d952ee7",
     "RCAEval RE3 Online Boutique - metrics + logs + traces"),
]
SCREENSPOT_APPS = ["excel_macos", "vscode_macos", "word_macos"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(families: set[str] | None = None) -> int:
    bad = 0
    for family, rel, url, digest, licence in SOURCES:
        if families and family not in families:
            continue
        path = DEST / rel
        if not (path.exists() and sha256(path) == digest):
            path.parent.mkdir(parents=True, exist_ok=True)
            print(f"  downloading {rel} ...", flush=True)
            with httpx.stream("GET", url, follow_redirects=True, timeout=600) as r:
                r.raise_for_status()
                with open(path, "wb") as fh:
                    for chunk in r.iter_bytes(1 << 20):
                        fh.write(chunk)
        ok = sha256(path) == digest
        bad += not ok
        print(f"  [{'ok' if ok else 'CHECKSUM MISMATCH'}] {rel}  ({licence})")
    if not families or "screenspot" in families:
        screenspot_pro.fetch(DEST / "screenspot_pro", SCREENSPOT_APPS, with_images=2)
        print(f"  [ok] screenspot_pro annotations {SCREENSPOT_APPS} @ {screenspot_pro.HF_REVISION[:10]} (MIT)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(fetch(set(sys.argv[1:]) or None))
