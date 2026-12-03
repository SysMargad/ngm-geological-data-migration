"""Execution policy and production-write guard.

Every Drive mutation in the system goes through ExecutionGuard.authorize(). The guard only
permits a mutation when ALL of the following hold:
  * policy mode is APPROVED_EXECUTION (or ROLLBACK for rollback operations),
  * allow_production_write is true (and allow_production_delete for deletes, which the
    software never issues anyway),
  * an approved plan snapshot exists, is unmodified, and its hash equals the expected hash,
  * the requested action id belongs to the approved snapshot.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import canonical_json, read_json, sha256_text

MODES = ("DEVELOPMENT", "AUDIT_ONLY", "MIGRATION_PLAN", "DRY_RUN", "APPROVED_EXECUTION", "POST_MIGRATION_AUDIT", "ROLLBACK")
MUTATING_OPS = {"create_folder", "create_file", "copy_file", "move_file", "rename_file", "set_app_properties", "delete_file", "trash_file",
                "update_permissions"}
NEVER_ALLOWED_OPS = {"delete_file", "trash_file", "update_permissions"}


class ProductionWriteBlocked(PermissionError):
    """Raised whenever a production mutation is attempted without full approval."""


@dataclass
class ExecutionPolicy:
    mode: str = "MIGRATION_PLAN"
    allow_production_write: bool = False
    allow_production_delete: bool = False
    allow_overwrite: bool = False
    ai_during_execution: bool = False
    archive_policy: str = "FULL_ORIGINAL_PRESERVATION"
    migration_policy: str = "ARCHIVE_AND_COPY"
    max_concurrency: int = 4
    max_retries: int = 5
    backoff_base_seconds: float = 1.0
    backoff_max_seconds: float = 64.0
    policy_version: str = "EP-1.0"
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "ExecutionPolicy":
        d = read_json(path)
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d and k != "extra"}
        pol = cls(**known)
        pol.extra = {k: v for k, v in d.items() if k not in cls.__dataclass_fields__}
        pol.validate()
        return pol

    def validate(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"Unknown mode {self.mode}")
        if self.ai_during_execution:
            raise ValueError("AI_DURING_EXECUTION must be false (deterministic execution only)")
        if self.allow_production_delete:
            raise ValueError("allow_production_delete is not supported by this system")
        if self.allow_overwrite:
            raise ValueError("allow_overwrite is not supported by this system")

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__ if k != "extra"}

    def policy_hash(self) -> str:
        return sha256_text(canonical_json(self.as_dict()))


class ApprovedPlan:
    """Immutable approved-plan snapshot (JSON) with self-hash verification."""

    def __init__(self, snapshot_path: Path):
        self.path = Path(snapshot_path)
        self.data = read_json(self.path)
        self.action_ids = {a["action_id"] for a in self.data.get("actions", [])}

    @property
    def plan_hash(self) -> str:
        return self.data["plan_hash"]

    def verify(self, expected_hash: str | None = None) -> None:
        recomputed = compute_plan_hash(self.data["actions"], self.data["source_preconditions"], self.data["policy"])
        if recomputed != self.data.get("plan_hash"):
            raise ProductionWriteBlocked("Approved snapshot content does not match its recorded plan hash (tampered or stale).")
        if expected_hash is not None and expected_hash != recomputed:
            raise ProductionWriteBlocked("Plan hash supplied by operator differs from approved snapshot hash.")
        appr = self.data.get("approval") or {}
        if not appr.get("approved_by") or not appr.get("approval_ref"):
            raise ProductionWriteBlocked("Snapshot carries no explicit approval record.")


def compute_plan_hash(actions: list[dict[str, Any]], source_preconditions: list[dict[str, Any]], policy: dict[str, Any]) -> str:
    payload = {
        "actions": sorted(actions, key=lambda a: a["action_id"]),
        "source_preconditions": sorted(source_preconditions, key=lambda s: s["source_id"]),
        "policy": policy,
    }
    return sha256_text(canonical_json(payload))


class ExecutionGuard:
    def __init__(self, policy: ExecutionPolicy, approved_plan: ApprovedPlan | None = None, expected_hash: str | None = None):
        self.policy = policy
        self.approved_plan = approved_plan
        self.expected_hash = expected_hash
        self._verified = False

    def authorize(self, operation: str, action_id: str | None = None) -> None:
        if operation not in MUTATING_OPS:
            return  # read operations are always allowed
        if operation in NEVER_ALLOWED_OPS:
            raise ProductionWriteBlocked(f"Operation '{operation}' is never permitted by this system.")
        if self.policy.mode not in ("APPROVED_EXECUTION", "ROLLBACK"):
            raise ProductionWriteBlocked(f"Mode {self.policy.mode} does not permit production mutation '{operation}'.")
        if not self.policy.allow_production_write:
            raise ProductionWriteBlocked("allow_production_write is false.")
        if self.approved_plan is None:
            raise ProductionWriteBlocked("No approved plan snapshot loaded.")
        if not self._verified:
            self.approved_plan.verify(self.expected_hash)
            self._verified = True
        if action_id is None or action_id not in self.approved_plan.action_ids:
            raise ProductionWriteBlocked(f"Action {action_id!r} is not part of the approved plan.")


def load_guard(policy_path: Path, snapshot_path: Path | None = None, expected_hash: str | None = None) -> ExecutionGuard:
    pol = ExecutionPolicy.load(policy_path)
    snap = ApprovedPlan(snapshot_path) if snapshot_path and Path(snapshot_path).exists() else None
    return ExecutionGuard(pol, snap, expected_hash)


def dump_policy(policy: ExecutionPolicy, path: Path) -> None:
    Path(path).write_text(json.dumps(policy.as_dict(), indent=2) + "\n", encoding="utf-8")
