r"""Persistent per-action checkpoints (state is written BEFORE and AFTER every mutation).

States: PENDING -> IN_PROGRESS -> DONE_VERIFIED
                             \-> UNCERTAIN (timeout after send; must be reconciled)
                             \-> HOLD (permission/source-change/conflict; human review)
                             \-> FAILED_RETRYABLE (transient, bounded retries exhausted)
Resume only trusts DONE_VERIFIED; IN_PROGRESS/UNCERTAIN are reconciled against Drive before any retry.
"""
from __future__ import annotations

from typing import Any

from .common import utc_now
from .database import Database

TERMINAL_OK = "DONE_VERIFIED"
NEEDS_RECONCILE = ("IN_PROGRESS", "UNCERTAIN")


class CheckpointManager:
    def __init__(self, db: Database, run_id: str):
        self.db = db
        self.run_id = run_id

    def get(self, action_id: str) -> dict[str, Any] | None:
        rows = self.db.query("SELECT * FROM checkpoints WHERE action_id=?", [action_id])
        return rows[0] if rows else None

    def state(self, action_id: str) -> str:
        cp = self.get(action_id)
        return cp["state"] if cp else "PENDING"

    def set(self, action_id: str, idem: str, state: str, destination_id: str | None = None, error: str | None = None, bump: bool = False) -> None:
        cur = self.get(action_id)
        attempts = (cur["attempts"] if cur else 0) + (1 if bump else 0)
        self.db.upsert_many("checkpoints", [{"action_id": action_id, "run_id": self.run_id, "idempotency_key": idem, "state": state,
                                             "attempts": attempts, "destination_id": destination_id if destination_id is not None else (cur or {}).get("destination_id"),
                                             "last_error": error, "updated_at": utc_now()}], ["action_id"])

    def log(self, action_id: str | None, operation: str, mode: str, state: str, detail: str = "") -> None:
        with self.db.transaction():
            self.db.conn.execute("INSERT INTO execution_log (run_id, action_id, operation, mode, state, detail, at) VALUES (?,?,?,?,?,?,?)",
                                 (self.run_id, action_id, operation, mode, state, detail[:2000], utc_now()))

    def clear_hold(self, action_id: str, reviewer_ref: str, reason: str) -> None:
        """Explicit human clearance of a HOLD (logged). The action is re-evaluated on resume, starting
        with a reconciliation lookup, so a partially applied earlier attempt is never duplicated."""
        if not reviewer_ref or not reason:
            raise ValueError("Clearing a HOLD requires a reviewer reference and a reason.")
        cur = self.get(action_id)
        if not cur or cur["state"] != "HOLD":
            raise ValueError(f"{action_id} is not in HOLD state")
        self.set(action_id, cur["idempotency_key"], "HOLD_CLEARED", error=None)
        self.log(action_id, "clear_hold", "REVIEW", "HOLD_CLEARED", f"by={reviewer_ref} reason={reason}")

    def summary(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.db.query("SELECT state, COUNT(*) n FROM checkpoints GROUP BY state"):
            out[r["state"]] = r["n"]
        return out

    def destination_map(self) -> dict[str, str]:
        return {r["action_id"]: r["destination_id"] for r in self.db.query("SELECT action_id, destination_id FROM checkpoints WHERE state='DONE_VERIFIED' AND destination_id IS NOT NULL")}
