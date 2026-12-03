"""Archive preservation (Option B ARCHIVE_AND_COPY) helpers.

* apply_migration_date – the ONLY way [ACTUAL_MIGRATION_DATE] becomes concrete: an explicit,
  user-supplied ISO date at approval time (never 'today' implicitly). Returns new action dicts.
* archive_readonly_check – read-only pre-approval check of archive candidates (capabilities,
  current parent, name collisions in the planned container) using any DriveReader.
* self-recursion guard – the archive root must not be inside any branch that is being moved.
"""
from __future__ import annotations

import copy
import datetime as dt
from typing import Any

from .common import collision_key

DATE_TOKEN = "[ACTUAL_MIGRATION_DATE]"


def validate_migration_date(value: str) -> str:
    try:
        d = dt.date.fromisoformat(value)
    except ValueError as e:
        raise ValueError(f"Migration date must be ISO YYYY-MM-DD, got {value!r}") from e
    if d.isoformat() != value:
        raise ValueError(f"Migration date must be ISO YYYY-MM-DD, got {value!r}")
    return value


def apply_migration_date(actions: list[dict[str, Any]], date: str) -> list[dict[str, Any]]:
    date = validate_migration_date(date)
    out = []
    for a in actions:
        b = copy.deepcopy(a)
        if b.get("destination_name") == DATE_TOKEN:
            b["destination_name"] = date
        b["blockers"] = [x for x in b["blockers"] if x != "ARCHIVE_DATE_NOT_SET"]
        out.append(b)
    return out


def archive_self_recursion(archive_root_path: str, moved_paths: list[str]) -> list[str]:
    return [m for m in moved_paths if archive_root_path == m or archive_root_path.startswith(m + "/")]


def archive_readonly_check(client: Any, archive_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Read-only: confirm each archive candidate still exists under its recorded parent and report capability."""
    out = []
    names: dict[str, list[str]] = {}
    for r in archive_rows:
        if not r["action"].startswith("MOVE_INTACT"):
            continue
        names.setdefault(collision_key(r["object_name"]), []).append(r["source_object_id"])
        try:
            o = client.get(r["source_object_id"])
            status = "OK" if r["original_parent_id"] in o["parents"] else "PARENT_CHANGED"
            cap = o.get("can_move")
        except Exception as e:  # noqa: BLE001 - reported, not raised (read-only check)
            status, cap = f"UNREADABLE:{type(e).__name__}", None
        out.append({"source_object_id": r["source_object_id"], "name": r["object_name"], "status": status,
                    "can_move_item_within_drive": cap, "capability_status": "CONFIRMED" if cap else "NOT_CONFIRMED"})
    for k, ids in names.items():
        if len(ids) > 1:
            for o in out:
                if o["source_object_id"] in ids:
                    o["status"] += ";NAME_COLLISION_IN_ARCHIVE_CONTAINER"
    return out
