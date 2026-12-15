"""Single-command launcher for the mock O2C ERP sandbox.

    python -m mock_erp up            # foreground; Ctrl-C stops everything
    python -m mock_erp up --detach   # background; writes var/sandbox.pids
    python -m mock_erp status | reset | down

Start order: collector -> leaf services -> CRM -> UI, each gated on /health.
On success a sandbox manifest (var/sandbox.json) is written; the QA agent
discovers URLs / DB paths / the collector from it and never imports mock_erp.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time

import httpx

from mock_erp.common.settings import DB_SERVICES, Settings

APPS = [  # (logical name, ASGI app path) in start order
    ("collector", "mock_erp.collector.app:app"),
    ("inventory", "mock_erp.services.inventory:app"),
    ("billing", "mock_erp.services.billing:app"),
    ("fulfillment", "mock_erp.services.fulfillment:app"),
    ("crm", "mock_erp.services.crm:app"),
    ("ui", "mock_erp.ui.app:app"),
]


def _url(s: Settings, name: str) -> str:
    return s.collector_url if name == "collector" else s.url(name)


def _port(s: Settings, name: str) -> int:
    return s.collector_port if name == "collector" else s.port(name)


def _wait_healthy(url: str, proc: subprocess.Popen, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{url} exited early with code {proc.returncode}")
        try:
            if httpx.get(f"{url}/health", timeout=0.5).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise TimeoutError(f"{url} not healthy after {timeout}s")


def write_manifest(s: Settings) -> dict:
    manifest = {
        "schema_version": 1,
        "ui_url": s.url("ui"),
        "collector_url": s.collector_url,
        "services": {
            name: {
                "url": s.url(name),
                "db_path": str(s.db_path(name)) if name in DB_SERVICES else None,
                "baseline_snapshot": str(s.snapshot_path(name)) if name in DB_SERVICES else None,
                "log_path": str(s.log_path(name)),
            }
            for name in ("ui", *DB_SERVICES)
        },
    }
    s.manifest_path.write_text(json.dumps(manifest, indent=2))
    return manifest


def up(detach: bool) -> int:
    s = Settings.from_env()
    s.ensure_dirs()
    # Fresh baseline every boot: drop stale live DBs and snapshots.
    for name in DB_SERVICES:
        s.db_path(name).unlink(missing_ok=True)
        s.snapshot_path(name).unlink(missing_ok=True)
    env = {**os.environ, "ERP_VAR_DIR": str(s.var_dir), "ERP_BASE_PORT": str(s.base_port),
           "ERP_COLLECTOR_PORT": str(s.collector_port), "ERP_HOST": s.host}
    procs: list[tuple[str, subprocess.Popen]] = []
    log_dir = s.var_dir / "logs"
    try:
        for name, target in APPS:
            out = open(log_dir / f"{name}.stdout.log", "w")
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", target, "--host", s.host, "--port", str(_port(s, name)),
                 "--log-level", "warning", "--no-access-log"],
                env=env, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=detach,
            )
            procs.append((name, proc))
            _wait_healthy(_url(s, name), proc)
            print(f"  [ok] {name:<12} {_url(s, name)}")
    except Exception as exc:
        print(f"startup failed: {exc}", file=sys.stderr)
        for _, p in procs:
            p.terminate()
        return 1
    write_manifest(s)
    (s.var_dir / "sandbox.pids").write_text(json.dumps({n: p.pid for n, p in procs}))
    print(f"Mock O2C ERP is up. Console: {s.url('ui')}  Manifest: {s.manifest_path}")
    if detach:
        return 0

    stop = False

    def _sig(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)
    while not stop and all(p.poll() is None for _, p in procs):
        time.sleep(0.25)
    for name, p in reversed(procs):
        if p.poll() is None:
            p.terminate()
    for _, p in procs:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
    (s.var_dir / "sandbox.pids").unlink(missing_ok=True)
    print("Mock O2C ERP stopped.")
    return 0


def down() -> int:
    s = Settings.from_env()
    pidfile = s.var_dir / "sandbox.pids"
    if not pidfile.exists():
        print("no detached sandbox found")
        return 0
    for name, pid in reversed(list(json.loads(pidfile.read_text()).items())):
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"  stopped {name} (pid {pid})")
        except ProcessLookupError:
            pass
    pidfile.unlink()
    return 0


def status() -> int:
    s = Settings.from_env()
    ok = True
    for name, _ in APPS:
        try:
            healthy = httpx.get(f"{_url(s, name)}/health", timeout=1).status_code == 200
        except httpx.HTTPError:
            healthy = False
        ok &= healthy
        print(f"  [{'up' if healthy else 'DOWN'}] {name:<12} {_url(s, name)}")
    return 0 if ok else 1


def reset() -> int:
    """Restore every DB to baseline and clear every mutation flag (UI included)."""
    s = Settings.from_env()
    for name in ("ui", *DB_SERVICES):
        r = httpx.post(f"{s.url(name)}/admin/reset", timeout=5)
        r.raise_for_status()
        print(f"  reset {name:<12} {r.json()['elapsed_ms']} ms")
    return 0


def mutate(action: str, mutation_id: str | None) -> int:
    from mock_erp.mutations.registry import CATALOG, get_mutation

    s = Settings.from_env()
    if action == "list":
        for m in CATALOG:
            print(f"  {m.id:<36} {m.group:<16} {m.rca_label:<12} root={m.root_service:<12} preserving={m.behavior_preserving}")
        return 0
    if action == "active":
        for svc in ("ui", *DB_SERVICES):
            print(f"  {svc:<12} {httpx.get(f'{s.url(svc)}/admin/mutations', timeout=5).json()['active']}")
        return 0
    m = get_mutation(mutation_id)
    url = f"{s.url(m.root_service)}/admin/mutations/{m.id}"
    r = httpx.post(url, timeout=10) if action == "apply" else httpx.delete(url, timeout=10)
    print(f"  {action} {m.id} on {m.root_service}: HTTP {r.status_code} {r.json()}")
    return 0 if r.status_code == 200 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mock_erp", description="Mock O2C ERP sandbox")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_up = sub.add_parser("up", help="start collector + 4 services + UI")
    p_up.add_argument("--detach", action="store_true")
    sub.add_parser("down")
    sub.add_parser("status")
    sub.add_parser("reset")
    p_mut = sub.add_parser("mutate", help="fault injectors: list | active | apply ID | revert ID")
    p_mut.add_argument("action", choices=["list", "active", "apply", "revert"])
    p_mut.add_argument("mutation_id", nargs="?")
    args = ap.parse_args(argv)
    if args.cmd == "mutate":
        if args.action in ("apply", "revert") and not args.mutation_id:
            ap.error("mutation_id required")
        return mutate(args.action, args.mutation_id)
    if args.cmd == "up":
        return up(args.detach)
    return {"down": down, "status": status, "reset": reset}[args.cmd]()


if __name__ == "__main__":
    sys.exit(main())
