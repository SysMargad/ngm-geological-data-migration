"""Migration manifests (read-only; no Drive access).

Three manifests are derived from the current plan state and the local database:

* FILE_MANIFEST.csv            one row per inventoried source file: where it is now, where the original
                               goes in the archive, and where the new copy is created (if any).
* FOLDER_MANIFEST.csv          every source folder (before -> archive path) and every target folder to
                               create (path, action, stage); plus FOLDER_TREE_AFTER.txt.
* POST_MIGRATION_MANIFEST.csv  one row per mutating plan action with planned values; the execution
                               columns are filled ONLY from real execution records (checkpoints /
                               copy_id_mapping of the project database). Before execution every row is
                               NOT_EXECUTED. Dry runs use an in-memory database and never appear here.

MANIFEST_SUMMARY.json records counts, reconciliation checks and the SHA-256 of every manifest file.
An Excel workbook with the same data is written for review.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .common import sanitize_cell, sha256_file, utc_now, write_json

ACTION_MN = {
    "COPY_KEEP_ORIGINAL": "Шинэ бүтэц рүү хуулна (нэр хэвээр)",
    "COPY_RENAME": "Шинэ бүтэц рүү шинэ нэрээр хуулна",
    "COPY_BUNDLE": "Багцаар нь шинэ бүтэц рүү хуулна",
    "ARCHIVE_ONLY": "Зөвхөн архивт хадгална (хуулахгүй)",
    "NEEDS_REVIEW": "Хяналт шаардлагатай: эх нь архивт, хуулбар хийгдэхгүй",
    "REFERENCE_ONLY": "Байранд нь үлдэнэ",
    "EXCLUDE": "Хасагдсан",
}
COPY_ACTIONS = ("COPY_KEEP_ORIGINAL", "COPY_RENAME", "COPY_BUNDLE")
MUTATING_OPS = ("create_folder", "move_file", "copy_file", "create_file")

FILE_COLS = ["no", "file_id", "file_name", "original_path", "mime_type", "size_bytes", "modified_time", "top_branch",
             "migration_action", "action_mn", "archive_path", "new_copy_path", "bundle_id", "duplicate_status", "review_status",
             "blockers", "reason", "action_id", "migration_id"]
FOLDER_COLS = ["part", "folder_ref", "folder_name", "path_before", "path_after", "depth", "action", "action_id", "stage", "status", "note"]
POST_COLS = ["seq", "action_id", "stage", "operation", "source_id", "original_path", "planned_destination_path", "planned_name",
             "planned_size_bytes", "migration_id", "execution_state", "run_id", "result_object_id", "result_parent_id", "verified",
             "executed_at", "last_error"]


def _archive_lookup(archive: list[dict[str, Any]]):
    moved = sorted((a for a in archive if a["action"].startswith("MOVE_INTACT")), key=lambda a: -len(a["original_path"]))

    def find(path: str) -> str:
        for a in moved:
            o = a["original_path"]
            if path == o or path.startswith(o + "/"):
                return a["archive_target_path"] + path[len(o):]
        return ""
    return find


def _action_paths(plan: dict[str, Any], root_label: str) -> dict[str, str]:
    tf = {t["plan_id"]: t["target_path"] for t in plan["target_folders"]}
    acts = {a["action_id"]: a for a in plan["actions"]}
    arch_by_src = {a["source_object_id"]: a for a in plan["archive"]}
    out: dict[str, str] = {}

    def path(aid: str, depth: int = 0) -> str:
        if aid in out:
            return out[aid]
        a = acts[aid]
        p = ""
        if a["operation"] == "move_file" and a.get("source_id") in arch_by_src:
            p = arch_by_src[a["source_id"]]["archive_target_path"]
        elif a.get("destination_folder_plan_id") in tf:
            base = tf[a["destination_folder_plan_id"]]
            p = base if a["operation"] == "create_folder" else f"{base}/{a.get('destination_name') or ''}"
        else:
            ref = a.get("destination_parent_ref") or ""
            if ref in acts and depth < 50:
                p = f"{path(ref, depth + 1)}/{a.get('destination_name') or ''}"
            elif ref in tf:
                p = f"{tf[ref]}/{a.get('destination_name') or ''}"
            elif ref.startswith("DRIVE_ID:"):
                p = f"{root_label}/{a.get('destination_name') or ''}"
        out[aid] = p
        return p

    for aid in acts:
        if acts[aid]["operation"] in MUTATING_OPS:
            path(aid)
    return out


def build_manifests(plan: dict[str, Any], db, project_key: str, root_label: str, gda_id: str | None = None) -> dict[str, Any]:
    find_archive = _archive_lookup(plan["archive"])
    tf_path = {t["plan_id"]: t["target_path"] for t in plan["target_folders"]}

    # ---- file manifest -------------------------------------------------------------------------------
    files = []
    for i, r in enumerate(sorted(plan["plan_rows"], key=lambda r: (r["original_path"], r["source_file_id"])), 1):
        act = r["migration_action"]
        new = ""
        if act in COPY_ACTIONS and r.get("target_folder_path"):
            new = f"{r['target_folder_path']}/{r.get('proposed_physical_filename') or r['original_filename']}"
        files.append({"no": i, "file_id": r["source_file_id"], "file_name": r["original_filename"], "original_path": r["original_path"],
                      "mime_type": r["source_mime_type"], "size_bytes": r["source_size_bytes"], "modified_time": r["source_modified_time"],
                      "top_branch": r.get("top_branch", ""), "migration_action": act, "action_mn": ACTION_MN.get(act, act),
                      "archive_path": find_archive(r["original_path"]), "new_copy_path": new, "bundle_id": r.get("bundle_id") or "",
                      "duplicate_status": r.get("duplicate_status") or "", "review_status": r.get("review_status") or "",
                      "blockers": r.get("blockers") or "", "reason": r.get("reason") or "", "action_id": r.get("action_id") or "",
                      "migration_id": r["migration_id"]})

    # ---- folder manifest ---------------------------------------------------------------------------
    creates = {a["destination_folder_plan_id"]: a for a in plan["actions"] if a["operation"] == "create_folder" and a.get("destination_folder_plan_id")}
    top_moves = {a["source_id"]: a for a in plan["actions"] if a["operation"] == "move_file"}
    folders = []
    src_folders = db.query("SELECT folder_id, name, full_path, depth FROM source_folders WHERE project_key=? "
                           "AND inventory_status NOT LIKE 'NOT_SEEN%' ORDER BY full_path", [project_key])
    for f in src_folders:
        ap = find_archive(f["full_path"])
        mv = top_moves.get(f["folder_id"])
        if mv:
            action, note = "MOVE_INTACT_TO_ARCHIVE", "Top-level branch moved intact (ID unchanged)."
        elif ap:
            action, note = "MOVES_WITH_PARENT", "Travels inside its moved parent; ID, name and contents unchanged."
        elif gda_id and f["folder_id"] == gda_id:
            action, note = "KEEP_RECEIVES_NEW_SKELETON", ""
        else:
            action, note = "KEEP_IN_PLACE", ""
        folders.append({"part": "SOURCE_FOLDER", "folder_ref": f["folder_id"], "folder_name": f["name"], "path_before": f["full_path"],
                        "path_after": ap or f["full_path"], "depth": f["depth"], "action": action, "action_id": mv["action_id"] if mv else "",
                        "stage": mv["stage"] if mv else "", "status": "PLANNED_NOT_APPROVED" if mv or ap else "", "note": note})
    for e in plan["excluded"]:
        ap = find_archive(e["full_path"])
        mv = top_moves.get(e["folder_id"])
        folders.append({"part": "EXCLUDED_FOLDER", "folder_ref": e["folder_id"], "folder_name": e["name"], "path_before": e["full_path"],
                        "path_after": ap or e["full_path"], "depth": "",
                        "action": "MOVE_INTACT_TO_ARCHIVE_OPAQUE" if mv else ("MOVES_WITH_PARENT_OPAQUE" if ap else "UNTOUCHED"),
                        "action_id": mv["action_id"] if mv else "", "stage": mv["stage"] if mv else "", "status": "PLANNED_NOT_APPROVED" if mv else "",
                        "note": "Excluded: contents never inspected or copied."})
    for t in sorted(plan["target_folders"], key=lambda t: t["target_path"]):
        c = creates.get(t["plan_id"])
        folders.append({"part": "TARGET_FOLDER", "folder_ref": t["plan_id"], "folder_name": t["target_path"].rsplit("/", 1)[-1],
                        "path_before": "", "path_after": t["target_path"], "depth": t.get("depth", ""),
                        "action": "CREATE_FOLDER" if c else t["origin"], "action_id": c["action_id"] if c else "", "stage": c["stage"] if c else "",
                        "status": t["status"], "note": t.get("origin", "")})

    # ---- post-migration manifest (execution columns only from real records) ------------------------
    apath = _action_paths(plan, root_label)
    cps = {r["action_id"]: r for r in db.query("SELECT * FROM checkpoints")} if db.scalar("SELECT COUNT(*) FROM checkpoints") else {}
    cmap = {r["action_id"]: r for r in db.query("SELECT * FROM copy_id_mapping")} if db.scalar("SELECT COUNT(*) FROM copy_id_mapping") else {}
    src_path = {r["source_file_id"]: r["original_path"] for r in plan["plan_rows"]}
    src_path.update({a["source_object_id"]: a["original_path"] for a in plan["archive"]})
    post = []
    for a in sorted((a for a in plan["actions"] if a["operation"] in MUTATING_OPS), key=lambda a: a["seq"]):
        cp, cm = cps.get(a["action_id"]) or {}, cmap.get(a["action_id"]) or {}
        post.append({"seq": a["seq"], "action_id": a["action_id"], "stage": a["stage"], "operation": a["operation"],
                     "source_id": a.get("source_id") or "", "original_path": src_path.get(a.get("source_id") or "", ""),
                     "planned_destination_path": apath.get(a["action_id"], ""), "planned_name": a.get("destination_name") or "",
                     "planned_size_bytes": (a.get("expected_source") or {}).get("size_bytes", ""), "migration_id": a.get("migration_id") or "",
                     "execution_state": cp.get("state") or "NOT_EXECUTED", "run_id": cp.get("run_id") or cm.get("run_id") or "",
                     "result_object_id": cm.get("destination_file_id") or cp.get("destination_id") or "",
                     "result_parent_id": cm.get("destination_parent_id") or "", "verified": {1: "YES", 0: "NO"}.get(cm.get("verified"), ""),
                     "executed_at": cp.get("updated_at") or cm.get("at") or "", "last_error": cp.get("last_error") or ""})
    return {"files": files, "folders": folders, "post": post, "tf_path": tf_path}


def render_tree_after(plan: dict[str, Any]) -> str:
    """Folder-only tree of the planned end state (new skeleton + archive with the branches moved intact)."""
    paths = {t["target_path"] for t in plan["target_folders"]}
    moved = {}
    for a in plan["archive"]:
        if a["action"].startswith("MOVE_INTACT"):
            moved[a["archive_target_path"]] = a
            parts = a["archive_target_path"].split("/")
            for k in range(1, len(parts)):
                paths.add("/".join(parts[:k]))
            paths.add(a["archive_target_path"])
    lines = ["PLANNED FOLDER STRUCTURE AFTER MIGRATION (not executed; plan not approved)", ""]
    for p in sorted(paths):
        depth = p.count("/")
        name = p.rsplit("/", 1)[-1]
        tag = ""
        if p in moved:
            a = moved[p]
            n = a.get("files_in_subtree")
            tag = "  [moved intact" + (f": {n} files" if n is not None else ": contents not inspected") + "]" if a["object_kind"] != "FILE" else "  [file moved intact]"
        lines.append("    " * depth + name + ("" if p in moved and moved[p]["object_kind"] == "FILE" else "/") + tag)
    return "\n".join(lines) + "\n"


def write_manifests(out_dir: Path, plan: dict[str, Any], db, project_key: str, root_label: str, prefix: str,
                    inventory_file_count: int, gda_id: str | None = None, version: str = "v01") -> dict[str, Any]:
    from .report_generator import csv_bytes
    out_dir.mkdir(parents=True, exist_ok=True)
    m = build_manifests(plan, db, project_key, root_label, gda_id)
    outputs = {"FILE_MANIFEST.csv": (FILE_COLS, m["files"]), "FOLDER_MANIFEST.csv": (FOLDER_COLS, m["folders"]),
               "POST_MIGRATION_MANIFEST.csv": (POST_COLS, m["post"])}
    for name, (cols, rows) in outputs.items():
        (out_dir / name).write_bytes(csv_bytes(cols, [[r.get(c) for c in cols] for r in rows]))
    (out_dir / "FOLDER_TREE_AFTER.txt").write_text(render_tree_after(plan), encoding="utf-8")

    files, post = m["files"], m["post"]
    by_act = Counter(f["migration_action"] for f in files)
    copy_rows = [f for f in files if f["migration_action"] in COPY_ACTIONS]
    executed = sum(1 for p in post if p["execution_state"] != "NOT_EXECUTED")
    checks = {
        "file_rows_equal_inventory": len(files) == inventory_file_count,
        "unique_file_ids": len({f["file_id"] for f in files}) == len(files),
        "every_copy_has_new_path": all(f["new_copy_path"] for f in copy_rows),
        "copy_rows_equal_copy_actions": len(copy_rows) == sum(1 for p in post if p["operation"] == "copy_file"),
        "files_without_archive_path": sum(1 for f in files if not f["archive_path"] and f["migration_action"] != "REFERENCE_ONLY"),
        "post_rows_without_destination": sum(1 for p in post if not p["planned_destination_path"]),
    }
    ok = (checks["file_rows_equal_inventory"] and checks["unique_file_ids"] and checks["every_copy_has_new_path"]
          and checks["copy_rows_equal_copy_actions"] and checks["files_without_archive_path"] == 0 and checks["post_rows_without_destination"] == 0)

    xlsx = out_dir / f"{prefix}_MIGRATION_MANIFEST_{version}.xlsx"
    _write_xlsx(xlsx, plan, m, by_act, checks, ok, executed)
    meta = plan["meta"]
    summary = {
        "generated_at": utc_now(), "project_key": project_key, "file_prefix": prefix, "plan_version": meta["plan_version"],
        "plan_hash": meta["plan_hash"], "artifact_version": version, "approval_state": meta.get("approval_state"), "production_execution": "NOT_AUTHORIZED",
        "files": {"rows": len(files), "by_action": dict(by_act), "known_bytes": sum(f["size_bytes"] or 0 for f in files),
                  "copy_rows": len(copy_rows), "copy_bytes": sum(f["size_bytes"] or 0 for f in copy_rows)},
        "folders": dict(Counter(f["part"] for f in m["folders"])),
        "post_migration": {"rows": len(post), "by_operation": dict(Counter(p["operation"] for p in post)), "executed_rows": executed,
                           "state": "NOT_EXECUTED" if executed == 0 else "PARTIAL_OR_COMPLETE_SEE_ROWS"},
        "reconciliation": {**checks, "status": "PASS" if ok else "FAIL"},
        "sha256": {p.name: sha256_file(p) for p in sorted(out_dir.iterdir()) if p.is_file() and p.name != "MANIFEST_SUMMARY.json"},
    }
    write_json(out_dir / "MANIFEST_SUMMARY.json", summary)
    return summary


def _write_xlsx(path: Path, plan, m, by_act, checks, ok, executed) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "README"
    meta = plan["meta"]
    info = [["Migration manifest", ""], ["Plan version", meta["plan_version"]], ["Plan hash", meta["plan_hash"]],
            ["Approval", meta.get("approval_state") or "NOT_APPROVED"], ["Production execution", "NOT_AUTHORIZED"],
            ["Reconciliation", "PASS" if ok else "FAIL"], ["", ""],
            ["Хуудас", "Агуулга"],
            ["FILE_MANIFEST", "Файл бүр: одоогийн зам → архивын зам → шинэ хуулбарын зам, үйлдэл, төлөв"],
            ["FOLDER_MANIFEST", "Эх фолдер бүр (өмнө → дараа) ба шинээр үүсгэх фолдер бүр"],
            ["POST_MIGRATION", "Гүйцэтгэлийн үйлдэл бүр. Бодит шилжүүлгийн дараа шинэ ID, огноо, баталгаажуулалт бөглөгдөнө"
                               f" (одоо гүйцэтгэгдсэн: {executed})."], ["", ""], ["Үйлдэл", "Файл"]]
    info += [[k, v] for k, v in by_act.most_common()]
    info += [["", ""], ["Шалгалт", "Үр дүн"]] + [[k, str(v)] for k, v in checks.items()]
    for r in info:
        ws.append(r)
    for row in (1, 8, 13):
        ws.cell(row=row, column=1).font = Font(bold=True)
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 110
    head = PatternFill("solid", fgColor="DDE7F0")
    for title, cols, rows in (("FILE_MANIFEST", FILE_COLS, m["files"]), ("FOLDER_MANIFEST", FOLDER_COLS, m["folders"]),
                              ("POST_MIGRATION", POST_COLS, m["post"])):
        sh = wb.create_sheet(title)
        sh.append(cols)
        for r in rows:
            sh.append([sanitize_cell("" if r.get(c) is None else r.get(c)) for c in cols])
        for c in sh[1]:
            c.font, c.fill = Font(bold=True), head
        sh.freeze_panes = "A2"
        sh.auto_filter.ref = sh.dimensions
        for i, c in enumerate(cols, 1):
            w = 60 if "path" in c or c in ("reason", "blockers") else 34 if c in ("file_name", "action_mn", "note") else 18
            sh.column_dimensions[sh.cell(row=1, column=i).column_letter].width = w
    wb.save(path)
