"""Business-process dependency graph from an OCEL 2.0 log.

The union of the per-object-type directly-follows graphs (``OcelLog.object_centric_dfg``)
gives "after activity A, the process continues with B". The impact agent uses
it to propagate a change at one process step to the steps downstream of it.

Mapping service routes to OCEL activity names is an explicit, documented
assumption (``ROUTE_ACTIVITY``): the reference log (``order_management``) is a
generic order-to-cash process, not a trace of this mock ERP.
"""
from __future__ import annotations

from collections import Counter, defaultdict

# Mock-ERP route -> closest activity in the OCEL order-management process.
ROUTE_ACTIVITY = {
    "crm POST /orders": "place order",
    "crm POST /orders/{order_id}/confirm": "confirm order",
    "inventory POST /reservations": "pick item",
    "billing POST /invoices": "pay order",
    "fulfillment POST /shipments": "create package",
}


class ProcessGraph:
    def __init__(self, dfg_by_type: dict[str, Counter], min_share: float = 0.01):
        edges: Counter = Counter()
        for c in dfg_by_type.values():
            edges.update(c)
        out_total: Counter = Counter()
        for (a, _b), n in edges.items():
            out_total[a] += n
        self.succ: dict[str, set[str]] = defaultdict(set)
        for (a, b), n in edges.items():
            if a != b and n >= min_share * out_total[a]:
                self.succ[a].add(b)
        self.activities = {a for a, _ in edges} | {b for _, b in edges}

    def downstream(self, activity: str) -> set[str]:
        seen, stack = set(), [activity]
        while stack:
            a = stack.pop()
            for b in self.succ.get(a, ()):
                if b not in seen:
                    seen.add(b)
                    stack.append(b)
        seen.discard(activity)
        return seen

    @staticmethod
    def activities_of(routes: set[str]) -> set[str]:
        return {ROUTE_ACTIVITY[r] for r in routes if r in ROUTE_ACTIVITY}
