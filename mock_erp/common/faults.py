"""In-process fault-injection state for one service."""
from __future__ import annotations

import threading

from mock_erp.mutations.registry import get_mutation


class FaultState:
    def __init__(self, service: str):
        self.service = service
        self._active: set[str] = set()
        self._lock = threading.Lock()

    def active(self, mutation_id: str) -> bool:
        return mutation_id in self._active

    def ids(self) -> list[str]:
        return sorted(self._active)

    def activate(self, mutation_id: str, db=None) -> None:
        m = get_mutation(mutation_id)
        if m.root_service != self.service:
            raise ValueError(f"{mutation_id} targets {m.root_service}, not {self.service}")
        with self._lock:
            if mutation_id in self._active:
                return
            if m.is_data:
                with db.tx() as conn:
                    for sql in m.apply_sql:
                        conn.execute(sql)
            self._active.add(mutation_id)

    def deactivate(self, mutation_id: str, db=None) -> None:
        m = get_mutation(mutation_id)
        with self._lock:
            if mutation_id not in self._active:
                return
            if m.is_data:
                with db.tx() as conn:
                    for sql in m.revert_sql:
                        conn.execute(sql)
            self._active.discard(mutation_id)

    def clear(self) -> None:
        """Forget all flags (data mutations are undone by the snapshot restore)."""
        with self._lock:
            self._active.clear()
