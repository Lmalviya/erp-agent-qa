"""Boot an isolated sandbox (own ports + temp var dir) for e2e tests."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from erp_qa.core.sandbox import Sandbox

BASE_PORT = int(os.environ.get("ERP_TEST_BASE_PORT", "18100"))
COLLECTOR_PORT = int(os.environ.get("ERP_TEST_COLLECTOR_PORT", "14318"))


@pytest.fixture(scope="session")
def sandbox(tmp_path_factory) -> Sandbox:
    var_dir = tmp_path_factory.mktemp("erp_var")
    env = {**os.environ, "ERP_VAR_DIR": str(var_dir), "ERP_BASE_PORT": str(BASE_PORT),
           "ERP_COLLECTOR_PORT": str(COLLECTOR_PORT)}
    proc = subprocess.Popen([sys.executable, "-m", "mock_erp", "up"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    manifest = Path(var_dir) / "sandbox.json"
    deadline = time.monotonic() + 60
    while not manifest.exists():
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            pytest.fail(f"sandbox failed to start:\n{proc.stdout.read()}")
        time.sleep(0.2)
    sb = Sandbox.load(manifest)
    httpx.get(f"{sb.ui_url}/health", timeout=5).raise_for_status()
    yield sb
    proc.send_signal(signal.SIGINT)  # exercises the launcher's graceful shutdown path
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
