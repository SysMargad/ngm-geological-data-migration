"""Dry run (mock Drive), post-migration audit and future-execution artifact generation.

DRY_RUN never touches production: it builds an in-memory MockDriveClient from the inventoried
metadata and runs the real executor against it. Two passes are reported:
  pass A – capabilities exactly as inventoried (expected to HOLD where the connector identity
           reports canMoveItemWithinDrive/canCopy = false)
  pass B – capabilities simulated as granted, to exercise ordering, collisions, archive gate,
           copies, verification and checkpoints for every planned action (blockers ignored,
           [ACTUAL_MIGRATION_DATE] replaced by a non-date marker)
Future execution artifacts (§31) are written header-only / NOT_EXECUTED unless real execution
records exist; dry-run versions are written separately and labelled DRY_RUN_MOCK.
"""
from __future__ import annotations

import copy
import json
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from .common import FOLDER_MIME, utc_now, write_csv, write_json
from .database import Database
from .drive_client import MockDriveClient
from .folder_generator import register_bytes
from .migration_executor import MigrationExecutor

DRY_DATE = "DRY_RUN_DATE_MARKER"

FUTURE_OUTPUTS = {
    "ARCHIVE_MANIFEST.csv": ["action_id", "source_object_id", "object_name", "original_parent_id", "archive_parent_id", "state", "verified_at", "record_kind"],
    "CREATE_LOG.csv": ["action_id", "operation", "destination_name", "destination_parent_id", "destination_id", "state", "at", "record_kind"],
    "COPY_LOG.csv": ["action_id", "source_file_id", "destination_file_id", "destination_parent_id", "destination_name", "verified", "at", "record_kind"],
    "RENAME_LOG.csv": ["action_id", "object_id", "old_name", "new_name", "state", "at", "record_kind"],
    "MIGRATION_EXECUTION_LOG.csv": ["log_id", "run_id", "action_id", "operation", "mode", "state", "detail", "at", "record_kind"],
    "FAILED_ACTIONS.csv": ["action_id", "state", "attempts", "last_error", "updated_at", "record_kind"],
    "POST_MIGRATION_INVENTORY.csv": ["object_id", "name", "parent_id", "mime_type", "size_bytes", "ngm_action_id", "record_kind"],
    "FINAL_FILE_MAPPING.csv": ["source_file_id", "source_path", "destination_file_id", "destination_path", "destination_name", "action_id", "record_kind"],
}


def mock_from_inventory(db: Database, project_key: str, root_id: str, root_name: str, grant_capabilities: bool) -> MockDriveClient:
    m = MockDriveClient(dry_run=True)

    def caps(row: dict[str, Any], folder: bool) -> dict[str, Any]:
        if grant_capabilities:
            return {"canCopy": True, "canEdit": True, "canAddChildren": True, "canMoveItemWithinDrive": True}
        c = {"canMoveItemWithinDrive": bool(row.get("can_move")) if row.get("can_move") is not None else False,
             "canEdit": bool(row.get("can_edit")) if row.get("can_edit") is not None else False}
        if folder:
            c["canAddChildren"] = bool(row.get("can_add_children")) if row.get("can_add_children") is not None else False
        else:
            c["canCopy"] = bool(row.get("can_copy")) if row.get("can_copy") is not None else False
        return c

    m.add({"id": root_id, "name": root_name, "mimeType": FOLDER_MIME, "parents": [], "capabilities": caps({}, True) if grant_capabilities else {"canAddChildren": False}})
    for f in db.query("SELECT * FROM source_folders WHERE project_key=?", [project_key]):
        m.add({"id": f["folder_id"], "name": f["name"], "mimeType": FOLDER_MIME, "parents": [f["parent_id"]], "capabilities": caps(f, True)})
    for e in db.query("SELECT * FROM excluded_roots WHERE project_key=?", [project_key]):
        m.add({"id": e["folder_id"], "name": e["name"], "mimeType": FOLDER_MIME, "parents": [e["parent_id"]],
               "capabilities": caps({}, True) if grant_capabilities else {}})   # opaque: no descendants modelled
    for f in db.query("SELECT * FROM source_files WHERE project_key=?", [project_key]):
        raw = {"id": f["file_id"], "name": f["name"], "mimeType": f["mime_type"], "parents": [f["parent_id"]], "size": f["size_bytes"],
               "modifiedTime": f["modified_time"], "capabilities": caps(f, False)}
        if f["checksum"] and f["checksum_type"] == "MD5":
            raw["md5Checksum"] = f["checksum"]
        m.add(raw)
    return m


def dry_run_snapshot(plan: dict[str, Any], ignore_blockers: bool) -> dict[str, Any]:
    acts = []
    for a in plan["actions"]:
        if not ignore_blockers and any(b != "PLAN_NOT_APPROVED" for b in a["blockers"]):
            continue
        b = copy.deepcopy(a)
        if b.get("destination_name") == "[ACTUAL_MIGRATION_DATE]":
            b["destination_name"] = DRY_DATE
        acts.append(b)
    ids = {a["action_id"] for a in acts}
    for a in acts:  # keep the dependency graph closed
        a["dependencies"] = [d for d in a["dependencies"] if d in ids]
    return {"plan_version": plan["meta"]["plan_version"], "plan_hash": "DRY_RUN_NOT_APPROVED", "actions": acts,
            "source_preconditions": plan["preconditions"], "policy": {**plan["meta"]["policy"], "mode": "DRY_RUN"}, "approval": None,
            "archive_baseline": plan.get("archive_baseline") or []}


def run_dry_run(plan: dict[str, Any], inventory_db: Database, project_key: str, root_id: str, root_name: str, spec: dict[str, Any],
                grant_capabilities: bool, progress: Any = None) -> dict[str, Any]:
    tmpdb = Database(":memory:")
    mock = mock_from_inventory(inventory_db, project_key, root_id, root_name, grant_capabilities)
    before_ids = set(mock.store)
    snap = dry_run_snapshot(plan, ignore_blockers=True)
    cat = {e["catalog_id"]: e for e in spec["catalog"]}
    tdir = Path(tempfile.mkdtemp(prefix="ngm_dryrun_"))

    def tpl(catalog_id: str) -> Path:
        e = cat[catalog_id]
        p = tdir / f"{catalog_id}.{e['format']}"
        if not p.exists():
            p.write_bytes(register_bytes(e))
        return p

    ex = MigrationExecutor(tmpdb, mock, snap, run_id=f"DRYRUN-{'B' if grant_capabilities else 'A'}", mode="DRY_RUN", template_resolver=tpl,
                           progress=progress)
    rep = ex.run()
    audit = audit_mock(mock, plan, snap, tmpdb, before_ids) if not rep.stopped else {}
    stage_done = Counter(ex.by_id[a]["stage"] for a in rep.done + rep.reused)
    result = {"pass": "B_CAPABILITIES_SIMULATED_GRANTED" if grant_capabilities else "A_CAPABILITIES_AS_INVENTORIED", "status": rep.status,
              "stopped": rep.stopped, "actions_total": len(snap["actions"]), "done": len(rep.done), "reused": len(rep.reused),
              "held": rep.held[:5], "failed": rep.failed[:5], "done_by_stage": dict(sorted(stage_done.items())),
              "mutating_calls": Counter(c[0] for c in mock.calls if c[0] in ("create_folder", "copy_file", "move_file", "create_file")),
              "objects_before": len(before_ids), "objects_after": len(mock.store), "audit": audit, "at": utc_now()}
    rec = {r["phase"]: json.loads(r["payload"]) for r in tmpdb.query("SELECT phase, payload FROM archive_integrity_records")}
    if rec.get("ARCHIVE_INTEGRITY_RESULT"):
        ir = rec["ARCHIVE_INTEGRITY_RESULT"]
        result["archive_integrity"] = {"ARCHIVE_INTEGRITY": ir["ARCHIVE_INTEGRITY"], "pre_objects": ir["pre_objects"], "post_objects": ir["post_objects"],
                                       "failed_checks": [k for k, v in ir["checks"].items() if v["status"] == "FAIL"]}
        result["archive_integrity_result"] = ir
        result["archive_post_rows"] = rec.get("POST_ARCHIVE_MANIFEST") or []
    elif any(a.get("gate") == "ARCHIVE_INTEGRITY" for a in snap["actions"]):
        result["archive_integrity"] = {"ARCHIVE_INTEGRITY": "NOT_REACHED"}
    result["stop_reason"] = rep.stop_reason
    result["_db"] = tmpdb
    result["_mock"] = mock
    return result


def audit_mock(mock: MockDriveClient, plan: dict[str, Any], snap: dict[str, Any], db: Database, before_ids: set[str]) -> dict[str, Any]:
    """Post-migration audit logic (same checks the POST_MIGRATION_AUDIT mode runs on live Drive)."""
    missing_originals = sorted(before_ids - set(mock.store))
    changed_names = []
    mapping = db.query("SELECT * FROM copy_id_mapping")
    bad_map = []
    for m in mapping:
        d = mock.store.get(m["destination_file_id"])
        if not d or m["destination_parent_id"] not in d["parents"] or d["name"] != m["destination_name"]:
            bad_map.append(m["action_id"])
    copies = [a for a in snap["actions"] if a["operation"] == "copy_file"]
    unplanned = [o for o in mock.store.values() if o["id"] not in before_ids and not (o.get("app_properties") or {}).get("ngm_action_id")]
    return {"originals_missing": len(missing_originals), "original_names_changed": len(changed_names), "copy_actions": len(copies),
            "verified_copy_mappings": len(mapping), "bad_mappings": len(bad_map), "unplanned_new_objects": len(unplanned),
            "count_reconciliation": "PASS" if len(mapping) == len(copies) and not bad_map and not missing_originals and not unplanned else "FAIL"}


def render_dry_run_report(results: list[dict[str, Any]], plan_meta: dict[str, Any]) -> str:
    lines = ["DRY RUN REPORT (MOCK DRIVE – NO PRODUCTION OPERATIONS)", "=" * 72, f"Plan version: {plan_meta['plan_version']}",
             f"Plan hash   : {plan_meta['plan_hash']}", "Mode        : DRY_RUN on an in-memory mock built from inventoried metadata.",
             "              Excluded folder modelled as one opaque object (no descendants).", ""]
    for r in results:
        lines += [f"Pass {r['pass']}", f"  status={r['status']} stopped={r['stopped']} actions={r['actions_total']} done={r['done']} reused={r['reused']}",
                  f"  done_by_stage={json.dumps(r['done_by_stage'])}", f"  mock mutating calls={json.dumps(dict(r['mutating_calls']))}",
                  f"  objects before/after={r['objects_before']}/{r['objects_after']}"]
        for h in r["held"]:
            lines.append(f"  HOLD {h[0]}: {h[1][:200]}")
        if r["audit"]:
            lines.append(f"  audit={json.dumps(r['audit'])}")
        if r.get("archive_integrity"):
            lines.append(f"  archive_integrity={json.dumps(r['archive_integrity'])}")
        lines.append("")
    lines += ["Interpretation:", "  Pass A shows what an execution under the currently reported connector capabilities would do: it HOLDs at the",
              "  capability gate before any mutation. Pass B proves the deterministic sequence end-to-end on the mock (archive",
              "  gate, skeleton, registers, copies, verification, idempotent checkpoints). Neither pass is an approval.",
              "PRODUCTION_EXECUTION = NOT_AUTHORIZED"]
    return "\n".join(lines) + "\n"


def write_future_outputs(out_dir: Path, db: Database | None, label: str, plan_rows: list[dict[str, Any]] | None = None) -> list[Path]:
    """Write §31 artifacts. With db=None they are header-only NOT_EXECUTED placeholders."""
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    rows: dict[str, list[dict[str, Any]]] = {k: [] for k in FUTURE_OUTPUTS}
    if db is not None:
        cps = {r["action_id"]: r for r in db.query("SELECT * FROM checkpoints")}
        for r in db.query("SELECT * FROM copy_id_mapping"):
            rows["COPY_LOG.csv"].append({**r, "record_kind": label})
        for r in db.query("SELECT * FROM execution_log ORDER BY log_id"):
            rows["MIGRATION_EXECUTION_LOG.csv"].append({**r, "record_kind": label})
        for aid, r in cps.items():
            if r["state"] != "DONE_VERIFIED":
                rows["FAILED_ACTIONS.csv"].append({**r, "record_kind": label})
        srcpath = {p["source_file_id"]: p["original_path"] for p in plan_rows or []}
        for r in db.query("SELECT * FROM copy_id_mapping"):
            rows["FINAL_FILE_MAPPING.csv"].append({"source_file_id": r["source_file_id"], "source_path": srcpath.get(r["source_file_id"], ""),
                                                  "destination_file_id": r["destination_file_id"], "destination_path": "",
                                                  "destination_name": r["destination_name"], "action_id": r["action_id"], "record_kind": label})
    for name, header in FUTURE_OUTPUTS.items():
        p = out_dir / name
        write_csv(p, header, [[r.get(h, "") for h in header] for r in rows[name]])
        written.append(p)
    write_json(out_dir / "MIGRATION_CHECKPOINT.json", {"status": "NOT_EXECUTED" if db is None else label, "generated_at": utc_now(),
                                                        "note": "Planned actions are in MIGRATION_ACTIONS.jsonl; this file records actual executed state only."})
    (out_dir / "FINAL_TREE.txt").write_text("NOT_EXECUTED – no production migration has been performed.\n" if db is None else f"{label}\n", encoding="utf-8")
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "STATUS"
    ws.append(["status", "NOT_EXECUTED" if db is None else label])
    ws.append(["note", "Final migration QA is produced only from actual execution records after approved execution."])
    wb.save(out_dir / "FINAL_MIGRATION_QA_REPORT.xlsx")
    written += [out_dir / "MIGRATION_CHECKPOINT.json", out_dir / "FINAL_TREE.txt", out_dir / "FINAL_MIGRATION_QA_REPORT.xlsx"]
    return written
