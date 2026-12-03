"""Rollback planning and (separately authorised) rollback execution.

* Rollback actions are derived ONLY from actual execution records (DONE_VERIFIED checkpoints +
  copy_id_mapping), never from the plan alone - so pre-existing objects are never touched.
* Newly created objects are QUARANTINED (moved into 99. Archive/04. Needs Review/ROLLBACK_QUARANTINE_<run>)
  - never deleted. Archive originals are restored to their recorded original parent.
* If an original parent no longer exists or a same-name object occupies it -> HOLD for review.
* Execution requires mode ROLLBACK, allow_production_write and an approved rollback snapshot.
"""
from __future__ import annotations

from typing import Any

from .common import collision_key, stable_id, utc_now
from .database import Database
from .policy import compute_plan_hash


def build_rollback_plan(db: Database, snapshot: dict[str, Any], quarantine_parent_id: str, run_label: str) -> dict[str, Any]:
    acts = {a["action_id"]: a for a in snapshot["actions"]}
    done = {r["action_id"]: r for r in db.query("SELECT * FROM checkpoints WHERE state='DONE_VERIFIED'")}
    q_aid = stable_id("RBA", "QUARANTINE_FOLDER", run_label)
    out: list[dict[str, Any]] = [{"action_id": q_aid, "seq": 0, "operation": "create_folder", "destination_parent_id": quarantine_parent_id,
                                  "destination_name": f"ROLLBACK_QUARANTINE_{run_label}", "reason": "Quarantine container for created objects"}]
    # S1 archive structure is RETAINED: it holds the preserved originals and the quarantine itself
    created = [a for a in sorted(acts.values(), key=lambda x: -x["seq"]) if a["action_id"] in done and a["operation"] in ("copy_file", "create_file", "create_folder")
               and a["stage"] != "S1_ARCHIVE_CREATE" and done[a["action_id"]]["destination_id"]]
    # only top-most created folders need moving (children move with them); copies/files first
    created_folder_ids = {done[a["action_id"]]["destination_id"] for a in created if a["operation"] == "create_folder"}
    seq = 1
    for a in created:
        dest = done[a["action_id"]]["destination_id"]
        parent_created = False
        if a["operation"] != "create_folder":
            # files inside newly created folders travel with the top folder; a file created directly inside an EXISTING folder
            # (e.g. a preserved root file copied back to the source root) must be quarantined on its own
            fp = a.get("destination_folder_plan_id")
            maker = next((x for x in acts.values() if x["operation"] == "create_folder" and x.get("destination_folder_plan_id") == fp), None)
            parent_created = bool(maker and maker["action_id"] in done and done[maker["action_id"]]["destination_id"] in created_folder_ids)
        else:
            parent_ref = a.get("destination_parent_ref") or ""
            parent_action = acts.get(parent_ref) or next((x for x in acts.values() if x.get("destination_folder_plan_id") == parent_ref), None)
            parent_created = bool(parent_action and parent_action["action_id"] in done and done[parent_action["action_id"]]["destination_id"] in created_folder_ids)
        if parent_created:
            continue
        out.append({"action_id": stable_id("RBA", "QUARANTINE", a["action_id"]), "seq": seq, "operation": "move_file", "object_id": dest,
                    "expected_marker": a["action_id"], "destination_parent_ref": q_aid, "reason": f"Quarantine object created by {a['action_id']}"})
        seq += 1
    for a in sorted(acts.values(), key=lambda x: -x["seq"]):
        if a["operation"] == "move_file" and a["action_id"] in done:
            out.append({"action_id": stable_id("RBA", "RESTORE", a["action_id"]), "seq": seq, "operation": "move_file", "object_id": a["source_id"],
                        "restore_parent_id": a["expected_source"]["parent_id"], "restore_name": a["expected_source"]["name"],
                        "reason": "Restore archived original to recorded parent"})
            seq += 1
    policy = {**snapshot["policy"], "mode": "ROLLBACK"}
    return {"rollback_of_plan": snapshot["plan_version"], "actions": out, "source_preconditions": [], "policy": policy,
            "plan_hash": compute_plan_hash(out, [], policy), "created_at": utc_now(), "approval": None}


class RollbackExecutor:
    def __init__(self, client: Any, rollback_snapshot: dict[str, Any]):
        self.client = client
        self.snap = rollback_snapshot
        self.created: dict[str, str] = {}
        self.results: list[dict[str, Any]] = []

    def run(self) -> list[dict[str, Any]]:
        for a in sorted(self.snap["actions"], key=lambda x: x["seq"]):
            try:
                self.results.append({"action_id": a["action_id"], "status": self._one(a)})
            except Exception as e:  # noqa: BLE001 - every failure is a HOLD for review, never a silent skip
                self.results.append({"action_id": a["action_id"], "status": f"HOLD:{type(e).__name__}:{e}"})
                break
        return self.results

    def _one(self, a: dict[str, Any]) -> str:
        if a["operation"] == "create_folder":
            r = self.client.create_folder(a["destination_name"], a["destination_parent_id"], a["action_id"], {"ngm_action_id": a["action_id"]})
            self.created[a["action_id"]] = r["id"]
            return "DONE"
        obj = self.client.get(a["object_id"])
        if "restore_parent_id" in a:
            try:
                par = self.client.get(a["restore_parent_id"])
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(f"ORIGINAL_PARENT_MISSING {a['restore_parent_id']}") from e
            if par.get("trashed"):
                raise RuntimeError("ORIGINAL_PARENT_TRASHED")
            items, _ = self.client.list_children(a["restore_parent_id"], None, 1000)
            if any(collision_key(i["name"]) == collision_key(a["restore_name"]) and i["id"] != a["object_id"] for i in items):
                raise RuntimeError("ORIGINAL_PARENT_NAME_CONFLICT")
            self.client.move_file(a["object_id"], obj["parents"][0], a["restore_parent_id"], a["action_id"])
            return "RESTORED"
        if (obj.get("app_properties") or {}).get("ngm_action_id") != a["expected_marker"]:
            raise RuntimeError("OBJECT_NOT_CREATED_BY_MIGRATION (marker mismatch) - pre-existing objects are never moved")
        self.client.move_file(a["object_id"], obj["parents"][0], self.created[a["destination_parent_ref"]], a["action_id"])
        return "QUARANTINED"
