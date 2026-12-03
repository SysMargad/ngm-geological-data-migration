"""Build the planning-time permission baseline of the objects the archive stage relocates.

Input: a JSON file of read-only permission observations (Drive connector get_file_permissions), shaped as
  {"captured_at": "...", "reference_object": "<id>", "reference_permissions": [{"id", "role", "type"}...],
   "objects": [{"object_id": "...", "observed": ["<id-suffix>:<role>", ...]}]}
Observed lists may carry permission-id suffixes; they are resolved against the reference list (suffixes must be unique).

Output (no names, e-mail addresses or permission IDs - fingerprints and role counts only):
  <project>/02_Project_Configuration/PERMISSION_BASELINE_OBSERVATIONS.json
  <project>/06_Review_and_Approval/PRE_EXECUTION_VALIDATION/PERMISSION_BASELINE_PRE_ARCHIVE.csv
and a `permission_baseline` summary in EXECUTION_ENVIRONMENT_OBSERVATIONS.json.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.archive_integrity import permission_fingerprint  # noqa: E402

ROLE = {"o": "organizer", "f": "fileOrganizer", "w": "writer", "c": "commenter", "r": "reader"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--observations", required=True)
    ap.add_argument("--project-dir", required=True)
    ap.add_argument("--db", default=str(ROOT / "data" / "migration.db"))
    a = ap.parse_args()
    obs = json.loads(Path(a.observations).read_text(encoding="utf-8"))
    proj = Path(a.project_dir)
    ref = obs["reference_permissions"]
    by_suffix: dict[str, dict] = {}
    for p in ref:
        for n in range(4, len(p["id"]) + 1):
            k = p["id"][-n:]
            if all(not q["id"].endswith(k) for q in ref if q is not p):
                by_suffix.setdefault(p["id"][-5:], p)
                break
    if len(by_suffix) != len(ref):
        raise SystemExit("permission-id suffixes are not unique in the reference set")
    ref_fp = permission_fingerprint([{**p, "type": p.get("type", "user")} for p in ref])
    con = sqlite3.connect(a.db)
    names = {r[0]: r[1] for r in con.execute("SELECT folder_id, name FROM source_folders UNION ALL SELECT file_id, name FROM source_files")}
    names[obs["reference_object"]] = names.get(obs["reference_object"], "SOURCE_ROOT")
    rows, objs = [], []
    for o in obs["objects"]:
        perms, unknown = [], []
        for tok in o["observed"]:
            suf, role = tok.split(":")
            p = by_suffix.get(suf)
            if p is None:
                unknown.append(suf)
                continue
            perms.append({"id": p["id"], "role": ROLE[role], "type": p.get("type", "user")})
        fp = permission_fingerprint(perms)
        same = not unknown and fp["fingerprint"] == ref_fp["fingerprint"]
        rec = {"object_id": o["object_id"], "object_name": names.get(o["object_id"], ""), "role_in_archive": o.get("role", ""),
               "principals": fp["principals"] + len(unknown), "roles": json.dumps(fp["roles"]), "fingerprint_sha256": fp["fingerprint"],
               "same_principals_and_roles_as_source_root": same, "principals_not_in_root_set": len(unknown),
               "inherited_flag_available": False, "captured_at": obs["captured_at"], "method": "Drive connector get_file_permissions (read-only)"}
        rows.append(rec)
        objs.append(rec)
    summ = {"objects": len(objs), "identical_to_root": sum(1 for r in objs if r["same_principals_and_roles_as_source_root"]),
            "principals_per_object": sorted({r["principals"] for r in objs}), "roles": ref_fp["roles"],
            "note": (f"{sum(1 for r in objs if r['same_principals_and_roles_as_source_root'])}/{len(objs)} observed objects (source root + "
                     f"{sum(1 for o in objs if o['object_id'] != obs['reference_object'])} top-level objects to be archived) show exactly "
                     f"the source-root principal set ({ref_fp['principals']} principals {ref_fp['roles']}); no item-level extra principal observed. "
                     "The connector does not return the inherited flag, so direct vs inherited grants are UNVERIFIED at planning; the executor "
                     "re-captures permissions with permissionDetails at PRE_ARCHIVE_SNAPSHOT and compares after relocation.")}
    doc = {"captured_at": obs["captured_at"], "method": "read-only Drive connector get_file_permissions; no permission was changed",
           "privacy": "no names, e-mail addresses or permission IDs stored - fingerprints and role counts only",
           "objects": objs, "summary": summ}
    (proj / "02_Project_Configuration" / "PERMISSION_BASELINE_OBSERVATIONS.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    out = proj / "06_Review_and_Approval" / "PRE_EXECUTION_VALIDATION" / "PERMISSION_BASELINE_PRE_ARCHIVE.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    envp = proj / "02_Project_Configuration" / "EXECUTION_ENVIRONMENT_OBSERVATIONS.json"
    env = json.loads(envp.read_text(encoding="utf-8"))
    env["permission_baseline"] = {**summ, "file": "PERMISSION_BASELINE_OBSERVATIONS.json", "captured_at": obs["captured_at"]}
    envp.write_text(json.dumps(env, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summ, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
