"""Playwright browser bootstrap with a fallback to a preinstalled Chromium."""
from __future__ import annotations

import os
from pathlib import Path

from playwright.sync_api import Browser, Error, Playwright

KNOWN_CHROMIUM_PATHS = ("/opt/pw-browsers/chromium",)


def launch_browser(p: Playwright, headless: bool = True) -> Browser:
    explicit = os.environ.get("ERP_QA_CHROMIUM")
    if explicit:
        return p.chromium.launch(headless=headless, executable_path=explicit)
    try:
        return p.chromium.launch(headless=headless)
    except Error as first:
        for candidate in KNOWN_CHROMIUM_PATHS:
            if Path(candidate).exists():
                return p.chromium.launch(headless=headless, executable_path=candidate)
        raise first
