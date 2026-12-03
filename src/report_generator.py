"""Planning package, master handover registers, Excel review workbook and HTML dashboard.

Everything is computed from the SQLite database / plan objects of the current run (no illustrative
data). CSV = UTF-8 BOM, CRLF, formula-injection sanitised. Handover CSVs use the exact master
headers (§04A.8 and §11 handover schemas). The HTML dashboard is read-only and escapes all text.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import shutil
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import canonical_json, natural_key, sanitize_cell, utc_now, write_csv, write_json
from .migration_planner import COPY_ACTIONS

PLAN_COLUMNS = ["migration_id", "source_file_id", "source_parent_id", "source_file_url", "original_path", "original_filename", "source_mime_type",
                "source_size_bytes", "source_checksum", "checksum_type", "checksum_status", "source_modified_time", "source_version", "project_code",
                "campaign_year", "area_code", "entity_id", "dataset_id", "target_domain", "target_lifecycle", "target_folder_path",
                "target_folder_plan_id", "proposed_physical_filename", "controlled_logical_filename", "catalog_id", "naming_rule_id",
                "source_profile", "classification_rule_id", "classification_method", "evidence_ref", "confidence", "bundle_id",
                "duplicate_status", "migration_action", "review_status", "approval_status", "approval_ref", "execution_batch_id",
                "dependency_ids", "idempotency_key", "reason"]
PLAN_EXTRA = ["area_folder", "target_folder_template", "target_folder_preview", "target_resolution_basis", "unresolved_tokens", "candidate_tokens",
              "naming_disposition", "naming_findings", "bundle_type", "bundle_role", "rule_proposed_action", "rule_approval_status", "action_id",
              "executable", "blockers", "ai_candidate", "is_native", "is_shortcut", "top_branch", "plan_version",
              "naming_category", "naming_family_id", "logical_status", "naming_profile", "scope", "duplicate_resolution",
              # GDA Master v1.2 EDMS lifecycle overlay (empty when the master has no governance layer)
              "lifecycle_class", "lifecycle_target_v12", "lifecycle_rule_id", "lifecycle_basis", "lifecycle_evidence_ref", "lifecycle_package_id",
              "ssot_home", "transfer_method", "interface_id", "governance_hold", "naming_v12_physical", "naming_v12_canonical",
              "naming_v12_logical", "raw_portable_name_label"]
H = {  # exact master handover headers
    "CREATE_PLAN.csv": "plan_id,relative_path,item_type,catalog_id,scope_uid,required_class,action,status,reason,source_ref",
    "CREATE_LOG.csv": "log_id,plan_id,relative_path,actual_action,event_at,result,verified,reason",
    "INPUT_ISSUES.csv": "issue_id,input_field,scope_uid,source_ref,severity,status,required_action",
    "FOLDER_MAPPING.csv": "map_id,source_domain,source_path,target_path,scope_uid,decision,source_ref,status,reason",
    "FILE_MAPPING.csv": "map_id,source_path,target_path,catalog_id,source_id,sha256,decision,status,reason",
    "ACTIVITY_WORKFLOW_MAPPING.csv": "activity_id,domain,stage,input_ref,owner,processing_step,output_path,qa_gate,decision_use",
    "CROSS_DOMAIN_ROUTING.csv": "rule_id,source_domain,data_type,source_path,target_domain,target_path,authority_role,decision,reason",
    "SOURCE_TRACEABILITY.csv": "source_id,source_ref,source_type,claim_or_rule,section_id,evidence_status,limitation",
    "NAMING_CONFLICTS.csv": "conflict_id,raw_name,canonical_name,context,decision,approval_ref,status",
    "COMPLIANCE_MATRIX.csv": "check_id,rule_ref,expected,actual,status,evidence_ref,limitation",
    "P0_P9_MAPPING.csv": "domain,stage,input,processing,output,qa_gate,owner,source_ref",
    "FILE_NAMING_RULES.csv": "rule_id,domain,scope,file_family,canonical_pattern,allowed_formats,source_profile,required_tokens,version_policy,target_context,rule_status,source_ref",
    "FILE_NAMING_VALIDATION.csv": "validation_id,record_kind,source_id,relative_path,original_name,actual_filename,controlled_filename,rule_id,catalog_id,domain,scope_uid,dataset_id,version,actual_mime,actual_format,source_profile,bundle_id,token_check,date_check,format_check,path_check,collision_check,hash_status,sha256,approval_ref,disposition,reason,checked_at",
    "FILE_RENAME_PLAN.csv": "rename_id,source_id,old_path,old_name,proposed_path,proposed_name,rule_id,bundle_id,sha256,hash_status,action,reason,approval_ref,rollback_path,status,verification_ref,naming_category,controlled_logical_name",
    "FILE_BUNDLE_MANIFEST.csv": "bundle_id,source_id,component_id,component_role,original_relative_path,proposed_relative_path,required,format,sha256,hash_status,dependency_ref,integrity_status,reason",
}
HEADERS = {k: v.split(",") for k, v in H.items()}


@dataclass
class ReportContext:
    plan: dict[str, Any]
    validation: dict[str, Any]
    dry_runs: list[dict[str, Any]]
    db: Any
    spec: dict[str, Any]
    project_config: dict[str, Any]
    migration_config: dict[str, Any]
    policy: dict[str, Any]
    coverage: dict[str, Any] | None
    scan: dict[str, Any]
    entities: dict[str, Any]
    ai_rows: list[dict[str, Any]]
    package_dir: Path
    project_dir: Path
    staging: dict[str, Any] = field(default_factory=dict)
    tests: dict[str, Any] = field(default_factory=dict)
    file_prefix: str = "PROJECT"
    prefix_note: str = ""
    root_label: str = "SOURCE_ROOT"
    readiness: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------------------------------------
def file_prefix(cfg: dict[str, Any]) -> tuple[str, str]:
    camps = cfg.get("campaigns") or []
    if len(camps) == 1 and (camps[0].get("project_code") or {}).get("approval_status") == "APPROVED":
        return camps[0]["project_code"]["value"], "Approved campaign project code used for package filenames."
    key = (cfg.get("project_key") or {}).get("value") or "PROJECT"
    code = (camps[0].get("project_code") or {}).get("value") if camps else None
    return key, (f"Campaign code {code!r} is NOT approved, so package filenames use the project key '{key}' "
                 f"(itself {'approved' if (cfg.get('project_key') or {}).get('approval_status') == 'APPROVED' else 'a candidate, not approved'}).")


def csv_bytes(header: list[str], rows: list[list[Any]]) -> bytes:
    import csv
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        w.writerow([sanitize_cell("" if v is None else v) for v in r])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _rows(dicts: list[dict[str, Any]], header: list[str]) -> list[list[Any]]:
    return [[d.get(h, "") for h in header] for d in dicts]


# ------------------------------------------------------------------------------------------------
def handover_tables(ctx: ReportContext) -> dict[str, tuple[list[str], list[list[Any]]]]:
    p, spec = ctx.plan, ctx.spec
    rows = p["plan_rows"]
    MV = spec["master"].get("master_version") or "GDA_v1.1"
    gda_prefix = f"{ctx.root_label}/{spec['master']['gda_root']}/"
    out: dict[str, tuple[list[str], list[list[Any]]]] = {}

    def rel(path: str | None) -> str:
        return (path or "")[len(gda_prefix):] if (path or "").startswith(gda_prefix) else (path or "")

    # CREATE_PLAN: folders + mandatory/template files
    cp = []
    for t in p["target_folders"]:
        if t["origin"] in ("EXISTING_ANCHOR",):
            continue
        cp.append({"plan_id": t["plan_id"], "relative_path": rel(t["target_path"]), "item_type": "FOLDER", "catalog_id": "", "scope_uid": t["domain"],
                   "required_class": "STATIC" if t["origin"] == "MASTER_STATIC" else t["origin"], "action": "CREATE_FOLDER",
                   "status": "PLANNED" if t["status"] == "PLANNED_PENDING_PLAN_APPROVAL" else "REVIEW", "reason": t["status"],
                   "source_ref": t["template_path"] or t["origin"]})
    for u in p["skeleton_unresolved"]:
        cp.append({"plan_id": "", "relative_path": u["template_path"], "item_type": "FOLDER_TEMPLATE", "catalog_id": "", "scope_uid": u["scope_hint"],
                   "required_class": "DYNAMIC", "action": "NOT_INSTANTIATED", "status": "SKIPPED", "reason": f"Unresolved tokens: {u['unresolved_tokens']}",
                   "source_ref": f"{MV} §07"})
    for e in p["catalog_plan"]:
        cp.append({"plan_id": e["plan_id"], "relative_path": (rel(e["target_path"]) + "/" + e["filename"]) if e["target_path"] and e["filename"] else e["folder_template"] + "/" + e["filename_pattern"],
                   "item_type": "FILE", "catalog_id": e["catalog_id"], "scope_uid": e["scope"], "required_class": e["class"], "action": e["action"],
                   "status": "PLANNED" if e["status"] == "PLANNED_PENDING_PLAN_APPROVAL" else ("REVIEW" if e["status"].startswith(("PLANNED", "BLOCKED")) else "SKIPPED"),
                   "reason": e["status"], "source_ref": f"{MV} §08 {e['catalog_id']}"})
    out["CREATE_PLAN.csv"] = (HEADERS["CREATE_PLAN.csv"], _rows(cp, HEADERS["CREATE_PLAN.csv"]))
    out["CREATE_LOG.csv"] = (HEADERS["CREATE_LOG.csv"], [])  # actual actions only: none executed
    ii = ctx.entities.get("issues", [])
    out["INPUT_ISSUES.csv"] = (HEADERS["INPUT_ISSUES.csv"], _rows(ii, HEADERS["INPUT_ISSUES.csv"]))
    # FOLDER_MAPPING: legacy source folder -> target(s)
    by_folder: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        rp, nm = r["relative_path"], r["original_filename"]
        by_folder[rp[: -len(nm) - 1] if rp.endswith("/" + nm) else ""].append(r)  # names may contain '/'; never rsplit
    fm = []
    for n, (folder, rs) in enumerate(sorted(by_folder.items(), key=lambda kv: natural_key(kv[0])), 1):
        targets = Counter(rel(r["target_folder_path"]) or rel(r["target_folder_preview"]) or "" for r in rs)
        disp = Counter(r["migration_action"] for r in rs)
        main_t = targets.most_common(1)[0][0]
        fm.append({"map_id": f"FM-{n:04d}", "source_domain": folder.split("/")[0] if folder else "(root)", "source_path": folder,
                   "target_path": main_t + (f" (+{len(targets) - 1} more)" if len(targets) > 1 else ""), "scope_uid": "",
                   "decision": ";".join(f"{k}={v}" for k, v in disp.most_common()), "source_ref": ";".join(sorted({r["classification_rule_id"] for r in rs})),
                   "status": "REVIEW" if disp.get("NEEDS_REVIEW") else "PLANNED", "reason": f"{len(rs)} files"})
    out["FOLDER_MAPPING.csv"] = (HEADERS["FOLDER_MAPPING.csv"], _rows(fm, HEADERS["FOLDER_MAPPING.csv"]))
    out["FILE_MAPPING.csv"] = (HEADERS["FILE_MAPPING.csv"], [[f"FMAP-{i + 1:05d}", r["original_path"], r["target_folder_path"] or r["target_folder_preview"],
                                                             r["catalog_id"], r["source_file_id"], "", r["migration_action"],
                                                             "PLANNED" if r["migration_action"] in COPY_ACTIONS else ("REVIEW" if r["migration_action"] == "NEEDS_REVIEW" else "NO_ACTION"),
                                                             r["reason"][:500]] for i, r in enumerate(rows)])
    # ACTIVITY_WORKFLOW_MAPPING / P0_P9_MAPPING derived from manifest stage folders + catalog owners
    owners: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for e in spec["catalog"]:
        parts = e["relative_folder"].split("/")
        owners[(parts[0], parts[1] if len(parts) > 1 else "")][e["owner"]] += 1
    stages = sorted({tuple(f["template_path"].split("/")[:2]) for f in spec["folders"] if f["depth"] >= 2}, key=lambda t: (natural_key(t[0]), natural_key(t[1])))
    aw, pm = [], []
    for n, (dom, st) in enumerate(stages, 1):
        own = owners.get((dom, st), Counter()).most_common(1)
        qa = "YES" if "QA" in st else ""
        aw.append({"activity_id": f"AW-{n:03d}", "domain": dom, "stage": st, "input_ref": f"{MV} §09 domain workflow", "owner": own[0][0] if own else "",
                   "processing_step": st, "output_path": f"{dom}/{st}", "qa_gate": qa, "decision_use": "Stage storage home (master manifest)"})
        pm.append({"domain": dom, "stage": st, "input": f"see {MV} §09", "processing": st, "output": f"{dom}/{st}", "qa_gate": qa,
                   "owner": own[0][0] if own else "", "source_ref": f"{MV} §07 manifest + §08 catalog owners"})
    out["ACTIVITY_WORKFLOW_MAPPING.csv"] = (HEADERS["ACTIVITY_WORKFLOW_MAPPING.csv"], _rows(aw, HEADERS["ACTIVITY_WORKFLOW_MAPPING.csv"]))
    out["P0_P9_MAPPING.csv"] = (HEADERS["P0_P9_MAPPING.csv"], _rows(pm, HEADERS["P0_P9_MAPPING.csv"]))
    # CROSS_DOMAIN_ROUTING: per rule, source top branch -> target domain
    cdr: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        src_dom = "/".join(r["relative_path"].split("/")[:2]) if r["relative_path"].count("/") >= 2 else r["top_branch"]
        cdr[(r["classification_rule_id"], src_dom, r["target_domain"])].append(r)
    cd = []
    for (rid, sd, td), rs in sorted(cdr.items()):
        t = Counter(r["target_folder_template"] for r in rs).most_common(1)[0][0]
        cd.append({"rule_id": rid, "source_domain": sd, "data_type": Counter(r["source_mime_type"].split("/")[-1][:40] for r in rs).most_common(1)[0][0],
                   "source_path": sd, "target_domain": td, "target_path": t, "authority_role": "Rule owner approval (PROPOSED rules)",
                   "decision": ";".join(f"{k}={v}" for k, v in Counter(r["migration_action"] for r in rs).most_common()), "reason": f"{len(rs)} files"})
    out["CROSS_DOMAIN_ROUTING.csv"] = (HEADERS["CROSS_DOMAIN_ROUTING.csv"], _rows(cd, HEADERS["CROSS_DOMAIN_ROUTING.csv"]))
    st = [{"source_id": r["source_file_id"], "source_ref": r["source_file_url"], "source_type": r["source_mime_type"],
           "claim_or_rule": f"{r['classification_rule_id']} -> {r['migration_action']} ({r['migration_id']}/{r['action_id'] or 'no-action'})",
           "section_id": f"{MV} §10/§11", "evidence_status": "METADATA_ONLY_CONNECTOR", "limitation": "No checksum from connector; bytes not read"} for r in rows]
    out["SOURCE_TRACEABILITY.csv"] = (HEADERS["SOURCE_TRACEABILITY.csv"], _rows(st, HEADERS["SOURCE_TRACEABILITY.csv"]))
    nc = []
    for a in ctx.entities.get("aliases", []):
        nc.append({"conflict_id": a["alias_id"], "raw_name": a["alias"], "canonical_name": a["canonical_candidate"], "context": a["entity_type"],
                   "decision": "REVIEW", "approval_ref": "", "status": a["status"]})
    for r in rows:
        if "DESTINATION_COLLISION" in r["reason"] or "UNSAFE_PHYSICAL_FILENAME" in r["reason"]:
            nc.append({"conflict_id": f"NC-{r['migration_id']}", "raw_name": r["original_filename"], "canonical_name": "", "context": r["original_path"],
                       "decision": "REVIEW", "approval_ref": "", "status": "CONFLICT" if "COLLISION" in r["reason"] else "REVIEW"})
    out["NAMING_CONFLICTS.csv"] = (HEADERS["NAMING_CONFLICTS.csv"], _rows(nc, HEADERS["NAMING_CONFLICTS.csv"]))
    # COMPLIANCE_MATRIX: plan validation checks + master acceptance tests (automatable ones evaluated)
    cm = [{"check_id": c["check_id"], "rule_ref": "Prompt §21", "expected": c["check"], "actual": c["detail"], "status": c["status"],
           "evidence_ref": "MIGRATION_PLAN_QA_REPORT.txt", "limitation": ""} for c in ctx.validation["checks"]]
    roots = {f["template_path"] for f in spec["folders"] if f["depth"] == 1}
    for t in spec["master"]["acceptance_tests"]:
        status, actual, lim = "NOT_RUN", "", "Requires approved inputs, real data or scientific review; not evaluated in MIGRATION_PLAN mode."
        if t["test_id"] == "A01":
            ok = len(roots) == 10 and all(any(r.startswith(f"{i}. ") for r in roots) for i in range(10))
            status, actual, lim = ("PASS" if ok else "FAIL"), f"{len(roots)} fixed roots in manifest/staging", ""
        cm.append({"check_id": t["test_id"], "rule_ref": f"{MV} §12", "expected": t["text"][:300], "actual": actual, "status": status,
                   "evidence_ref": "MASTER_SPEC.json", "limitation": lim})
    out["COMPLIANCE_MATRIX.csv"] = (HEADERS["COMPLIANCE_MATRIX.csv"], _rows(cm, HEADERS["COMPLIANCE_MATRIX.csv"]))
    # naming registers
    nr = []
    _mv = MV
    for r in spec["naming"]["cat_rules"]:
        pat = r.get("exact_filename_pattern", "")
        nr.append({"rule_id": r["rule_id"], "domain": r.get("relative_parent", "").split(".")[0], "scope": r.get("scope", ""),
                   "file_family": f"Catalog {r.get('catalog_id', '')} ({r.get('class', '')})", "canonical_pattern": pat,
                   "allowed_formats": pat.rsplit(".", 1)[-1] if "." in pat else "", "source_profile": "",
                   "required_tokens": r.get("required_filename_tokens", ""), "version_policy": r.get("version_policy", ""),
                   "target_context": r.get("relative_parent", ""), "rule_status": "PROPOSED_MASTER_" + _mv.replace("GDA_", ""),
                   "source_ref": f"{_mv} §04A.9 / §08"})
    for r in spec["naming"]["n_rules"]:
        nr.append({"rule_id": r["rule_id"], "domain": r["domain"], "scope": "", "file_family": r["file_family"], "canonical_pattern": r["canonical_pattern"],
                   "allowed_formats": ",".join(r["allowed_formats"]), "source_profile": ",".join(r["source_profiles"]), "required_tokens": ",".join(r["required_tokens"]),
                   "version_policy": r["version_policy"], "target_context": r["target_context"], "rule_status": r["rule_status"], "source_ref": r["source_ref"]})
    out["FILE_NAMING_RULES.csv"] = (HEADERS["FILE_NAMING_RULES.csv"], _rows(nr, HEADERS["FILE_NAMING_RULES.csv"]))
    row_by = {r["source_file_id"]: r for r in rows}
    nv = []
    for n in p["naming"]:
        r = row_by[n["source_id"]]
        nv.append({**n, "record_kind": "NATIVE" if r["is_native"] else "SOURCE", "actual_filename": "", "domain": r["target_domain"], "scope_uid": "",
                   "dataset_id": "", "version": "", "actual_mime": r["source_mime_type"], "actual_format": (r["original_filename"].rsplit(".", 1)[-1] if "." in r["original_filename"] else ""),
                   "source_profile": r["source_profile"], "bundle_id": r["bundle_id"], "hash_status": "NOT_COMPUTED", "sha256": "", "approval_ref": "",
                   "controlled_filename": n["controlled_filename"] or "", "relative_path": n["relative_path"], "original_name": n["original_name"],
                   "rule_id": n["rule_id"], "catalog_id": n["catalog_id"] or ""})
    out["FILE_NAMING_VALIDATION.csv"] = (HEADERS["FILE_NAMING_VALIDATION.csv"], _rows(nv, HEADERS["FILE_NAMING_VALIDATION.csv"]))
    from .naming_audit import rename_plan
    rp = rename_plan(rows)          # 04A.8 headers + naming category / controlled logical name (one row per planned active copy)
    for r in [] if rp else rows:
        act = {"COPY_RENAME": "CREATE_CONTROLLED_COPY", "COPY_KEEP_ORIGINAL": "KEEP_ORIGINAL", "COPY_BUNDLE": "KEEP_ORIGINAL"}.get(r["migration_action"],
              "REVIEW" if r["migration_action"] == "NEEDS_REVIEW" else "NO_ACTION")
        rp.append({"rename_id": f"RN-{r['migration_id']}", "source_id": r["source_file_id"], "old_path": r["original_path"], "old_name": r["original_filename"],
                   "proposed_path": r["target_folder_path"], "proposed_name": r["proposed_physical_filename"], "rule_id": r["naming_rule_id"],
                   "bundle_id": r["bundle_id"], "sha256": "", "hash_status": "NOT_COMPUTED", "action": act, "reason": r["reason"][:400], "approval_ref": "",
                   "rollback_path": r["original_path"], "status": "PLANNED" if act in ("KEEP_ORIGINAL", "CREATE_CONTROLLED_COPY") and r["naming_disposition"] != "REVIEW"
                   else ("REVIEW" if act != "NO_ACTION" else "NO_ACTION"), "verification_ref": ""})
    out["FILE_RENAME_PLAN.csv"] = (HEADERS["FILE_RENAME_PLAN.csv"], _rows(rp, HEADERS["FILE_RENAME_PLAN.csv"]))
    bmap = {b["bundle_id"]: b for b in p["bundles"]}
    bm = []
    for m in p["bundle_members"]:
        r = row_by.get(m["file_id"], {})
        b = bmap[m["bundle_id"]]
        bm.append({"bundle_id": m["bundle_id"], "source_id": m["file_id"], "component_id": f"{m['bundle_id']}:{m['file_id']}", "component_role": m["component_role"],
                   "original_relative_path": r.get("relative_path", ""), "proposed_relative_path": (r.get("target_folder_path") or "") + ("/" + r["proposed_physical_filename"] if r.get("proposed_physical_filename") else ""),
                   "required": "Y" if m["required"] else "N", "format": (r.get("original_filename", "").rsplit(".", 1)[-1] if "." in r.get("original_filename", "") else ""),
                   "sha256": "", "hash_status": "NOT_COMPUTED", "dependency_ref": b["anchor_file_id"] or "", "integrity_status": "REVIEW" if b["integrity_status"] == "REVIEW" else
                   ("NOT_TESTED" if b["integrity_status"] in ("NOT_TESTED", "MEMBER_NOT_INSPECTED") else "PASS"), "reason": f"{b['bundle_type']}: {b['reason']}"})
    out["FILE_BUNDLE_MANIFEST.csv"] = (HEADERS["FILE_BUNDLE_MANIFEST.csv"], _rows(bm, HEADERS["FILE_BUNDLE_MANIFEST.csv"]))
    return out


# ------------------------------------------------------------------------------------------------
def render_source_tree(folders: list[dict[str, Any]], files: list[dict[str, Any]], excluded: list[dict[str, Any]], root_label: str) -> str:
    kids: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
    for f in folders:
        kids[f["parent_id"]].append((f["name"], f["folder_id"], True))
    for e in excluded:
        kids[e["parent_id"]].append((e["name"] + "  [EXCLUDED – opaque, not inspected]", e["folder_id"], False))
    for f in files:
        kids[f["parent_id"]].append((f["name"], f["file_id"], False))
    root_id = next((f["parent_id"] for f in folders if f["depth"] == 1), None)
    lines = [root_label + "/"]

    def walk(pid: str, depth: int) -> None:
        for name, oid, is_dir in sorted(kids.get(pid, []), key=lambda t: (not t[2], natural_key(t[0]))):
            lines.append("    " * depth + name + ("/" if is_dir else ""))
            if is_dir:
                walk(oid, depth + 1)
    if root_id:
        walk(root_id, 1)
    return "\n".join(lines) + "\n"


def render_target_tree(target_folders: list[dict[str, Any]], catalog_plan: list[dict[str, Any]]) -> str:
    paths = sorted({t["target_path"] for t in target_folders}, key=lambda p: [natural_key(x) for x in p.split("/")])
    files = defaultdict(list)
    for e in catalog_plan:
        if e["status"].startswith("PLANNED") and e["target_path"]:
            files[e["target_path"]].append(f"{e['filename']}  [{e['catalog_id']} | {e['class']}]")
    lines = []
    for p in paths:
        d = p.count("/")
        lines.append("    " * d + p.rsplit("/", 1)[-1] + "/")
        for fn in sorted(files.get(p, [])):
            lines.append("    " * (d + 1) + fn)
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------
def coverage_report(ctx: ReportContext) -> str:
    s, c = ctx.scan, ctx.coverage or {}
    files = ctx.db.scalar("SELECT COUNT(*) FROM source_files WHERE inventory_status NOT LIKE 'NOT_SEEN%'")
    folders = ctx.db.scalar("SELECT COUNT(*) FROM source_folders WHERE inventory_status NOT LIKE 'NOT_SEEN%'")
    size = ctx.db.scalar("SELECT SUM(size_bytes) FROM source_files WHERE inventory_status NOT LIKE 'NOT_SEEN%'") or 0
    unk = ctx.db.scalar("SELECT COUNT(*) FROM source_files WHERE size_bytes IS NULL AND inventory_status NOT LIKE 'NOT_SEEN%'")
    by_top = ctx.db.query("SELECT top_branch, COUNT(*) n, SUM(size_bytes) b FROM source_files WHERE inventory_status NOT LIKE 'NOT_SEEN%' GROUP BY top_branch ORDER BY top_branch")
    ex = ctx.db.query("SELECT * FROM excluded_roots")
    lines = ["SOURCE COVERAGE REPORT", "=" * 72, f"Generated      : {utc_now()}", f"Source root ID : {ctx.project_config['source']['source_root_id']}",
             f"Root title     : '{ctx.project_config['source'].get('source_root_name_observed')}' (observed)",
             f"Access method  : {s.get('source_kind')} (read-only metadata; no file bytes downloaded; no Drive object changed)",
             f"Scan           : {s.get('scan_id')} status={s.get('status')} coverage={s.get('coverage_status')} failed_folders={s.get('failed_pages')}",
             "", f"Accessible folders (excl. excluded root) : {folders}", f"Accessible files                         : {files}",
             f"Known size                               : {size} bytes ({size / 2**30:.2f} GiB)", f"Files with unknown size (native Google)  : {unk}",
             f"Excluded roots                           : {len(ex)} (descendants inspected: {sum(e['descendants_inspected'] for e in ex)})", "",
             "Per top-level branch:"]
    for r in by_top:
        lines.append(f"  {r['top_branch']:<55} files={r['n']:>5}  bytes={r['b'] or 0}")
    lines += ["", "Completeness evidence (connector listing):",
              f"  connector records merged       : {c.get('records')}",
              f"  non-excluded folders           : {len(c.get('all_folder_ids', []))}",
              f"  folders with complete listing  : {len(c.get('complete_folders', {}))} (incl. root)",
              f"  folders without verified listing: {len(c.get('unverified_folders', []))}",
              "  Method: relevance-ordered multi-page search results were shown to skip/repeat items; every folder was therefore",
              "  re-listed with single-page (no next token) or deterministically ordered (orderBy modifiedTime) queries and the",
              "  results reconciled by Drive ID. Shortcuts recorded, never followed. Excluded folder recorded by ID only.", "",
              "Limitations:", "  * Connector exposes no md5/sha256 checksums -> duplicates are UNVERIFIED; byte verification needs Drive API.",
              "  * Capabilities reported for the connector session identity (canMoveItemWithinDrive/canEdit false) are not those of",
              "    a future executing identity; they must be re-verified before approval.",
              "  * Permissions/inherited access/active-editing risk were not inspected (no permission listing performed)."]
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------
def write_workbook(path: Path, ctx: ReportContext, tables: dict[str, tuple[list[str], list[list[Any]]]]) -> dict[str, int]:
    from openpyxl import Workbook
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    p, rows = ctx.plan, ctx.plan["plan_rows"]
    bold, hdr_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E78")
    edit_fill = PatternFill("solid", fgColor="FFF2CC")
    red, amber, green = PatternFill("solid", fgColor="F8CBAD"), PatternFill("solid", fgColor="FFE699"), PatternFill("solid", fgColor="C6EFCE")
    counts: dict[str, int] = {}

    def sheet(name: str, header: list[str], data: list[list[Any]], editable: list[str] | None = None, link_col: str | None = None,
              status_col: str | None = None, dropdowns: dict[str, list[str]] | None = None, first: bool = False):
        ws = wb.active if first else wb.create_sheet(name)
        ws.title = name
        cols = header + (editable or [])
        ws.append(cols)
        for i, c in enumerate(ws[1], 1):
            c.font, c.fill = bold, (edit_fill if editable and cols[i - 1] in editable else hdr_fill)
            if editable and cols[i - 1] in editable:
                c.font = Font(bold=True, color="7F6000")
        for r in data:
            ws.append([sanitize_cell(v) if isinstance(v, str) else v for v in r] + [""] * len(editable or []))
        n = len(data)
        counts[name] = n
        ws.freeze_panes = "B2"
        if n:
            ws.auto_filter.ref = ws.dimensions
        for i, c in enumerate(cols, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = min(60, max(10, len(c) + 2))
        if link_col and link_col in cols and n:
            li = cols.index(link_col) + 1
            for r in range(2, n + 2):
                cell = ws.cell(r, li)
                if cell.value and str(cell.value).startswith("https://"):
                    cell.hyperlink = str(cell.value)
                    cell.font = Font(color="0563C1", underline="single")
        if status_col and status_col in cols and n:
            L = ws.cell(1, cols.index(status_col) + 1).column_letter
            rng = f"{L}2:{L}{n + 1}"
            for val, fill in (("NEEDS_REVIEW", red), ("FAIL", red), ("HOLD", red), ("WARN", amber), ("PENDING_INPUT_APPROVAL", amber),
                              ("REVIEW", amber), ("PASS", green), ("COPY_KEEP_ORIGINAL", green), ("COPY_BUNDLE", green)):
                ws.conditional_formatting.add(rng, CellIsRule(operator="equal", formula=[f'"{val}"'], fill=fill))
        for col, options in (dropdowns or {}).items():
            if col in cols and n:
                L = ws.cell(1, cols.index(col) + 1).column_letter
                dv = DataValidation(type="list", formula1='"' + ",".join(options) + '"', allow_blank=True)
                ws.add_data_validation(dv)
                dv.add(f"{L}2:{L}{n + 1}")
        return ws

    m = p["meta"]
    disp = Counter(r["migration_action"] for r in rows)
    method = Counter(r["classification_method"] for r in rows)
    dash = [["Project key", (ctx.project_config.get("project_key") or {}).get("value"), "candidate" if (ctx.project_config.get("project_key") or {}).get("approval_status") != "APPROVED" else "approved"],
            ["Area mode", m["area_model"]["area_mode"], m["area_model"]["area_mode_basis"]],
            ["Plan version", m["plan_version"], ""], ["Plan hash", m["plan_hash"], ""], ["Validation", ctx.validation["validation_status"],
            f"FAIL={ctx.validation['fail_count']} WARN={ctx.validation['warn_count']}"], ["Approval state", "NOT_APPROVED", "user approval required"],
            ["PRODUCTION_EXECUTION", "NOT_AUTHORIZED", ""], ["", "", ""], ["RECONCILIATION", "value", "check"],
            ["Source files (SQLite)", ctx.db.scalar("SELECT COUNT(*) FROM source_files WHERE inventory_status NOT LIKE 'NOT_SEEN%'"), ""], ["Plan rows (FILE_MIGRATION_PLAN)", len(rows),
             "PASS" if len(rows) == ctx.db.scalar("SELECT COUNT(*) FROM source_files WHERE inventory_status NOT LIKE 'NOT_SEEN%'") else "FAIL"],
            ["Plan rows in DB (migration_actions)", ctx.db.scalar("SELECT COUNT(*) FROM migration_actions"), "PASS" if ctx.db.scalar("SELECT COUNT(*) FROM migration_actions") == len(rows) else "FAIL"],
            ["Atomic actions", len(p["actions"]), ""], ["Executable actions", sum(1 for a in p["actions"] if a["executable"]), "0 expected before approval"],
            ["Source folders", ctx.db.scalar("SELECT COUNT(*) FROM source_folders WHERE inventory_status NOT LIKE 'NOT_SEEN%'"), ""], ["Excluded roots", len(p["excluded"]), "opaque"], ["", "", ""],
            ["DISPOSITION", "files", ""]] + [[k, v, ""] for k, v in disp.most_common()] + [["", "", ""], ["CLASSIFICATION METHOD", "files", ""]] + \
           [[k, v, f"{v / len(rows) * 100:.1f}%"] for k, v in method.most_common()]
    ws = sheet("01_Dashboard", ["metric", "value", "note"], dash, first=True)
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width, ws.column_dimensions["C"].width = 38, 70, 40
    src = ctx.db.query("SELECT file_id,relative_path,name,mime_type,extension,size_bytes,modified_time,is_native,is_shortcut,checksum_status,top_branch,url FROM source_files WHERE inventory_status NOT LIKE 'NOT_SEEN%' ORDER BY relative_path")
    sh = ["file_id", "relative_path", "name", "mime_type", "extension", "size_bytes", "modified_time", "is_native", "is_shortcut", "checksum_status", "top_branch", "url"]
    sheet("02_Source_Inventory", sh, _rows(src, sh), link_col="url")
    exr = [[e["folder_id"], e["name"], e["full_path"], e["parent_id"], e["reason"], e["policy"], e["descendants_inspected"]] for e in p["excluded"]]
    sheet("03_Excluded_Data", ["folder_id", "name", "full_path", "parent_id", "reason", "policy", "descendants_inspected"], exr)
    ent = ctx.entities.get("entities", [])
    eh = ["entity_type", "entity_id", "status", "evidence_kind", "evidence_ref", "note"]
    areas = [["AREA_REGISTER", a["area_name"], a["status"], a["kind"], a["source_ref"], a["note"]] for a in ctx.entities.get("areas", [])]
    sheet("04_Project_Entities", eh, areas + _rows(ent, eh), status_col="status")
    for name, key, link, status, editable, dd in (("05_Folder_Mapping", "FOLDER_MAPPING.csv", None, "status", None, None),):
        hdr, data = tables[key]
        sheet(name, hdr, data, link_col=link, status_col=status)
    ph = PLAN_COLUMNS + PLAN_EXTRA
    review_opts = {"user_decision": ["ACCEPT_PROPOSAL", "REJECT", "CHANGE_DESTINATION", "ARCHIVE_ONLY", "KEEP_REVIEW"]}
    sheet("06_File_Migration_Plan", ph, _rows(rows, ph), editable=["user_decision", "user_destination_template", "user_comment"],
          link_col="source_file_url", status_col="migration_action", dropdowns=review_opts)
    hdr, data = tables["FILE_RENAME_PLAN.csv"]
    sheet("07_Rename_Plan", hdr, data, status_col="status")
    hdr, data = tables["FILE_BUNDLE_MANIFEST.csv"]
    sheet("08_File_Bundles", hdr, data, status_col="integrity_status")
    dh = ["group_id", "file_id", "match_basis", "verification_status", "same_bundle_context", "recommendation", "name", "size_bytes", "relative_path"]
    sheet("09_Duplicates", dh, _rows(p["duplicates"], dh))
    nr = [r for r in rows if r["migration_action"] == "NEEDS_REVIEW"]
    nh = ["migration_id", "source_file_id", "original_path", "original_filename", "classification_rule_id", "target_folder_template", "target_folder_preview",
          "unresolved_tokens", "reason", "ai_candidate", "source_file_url"]
    sheet("10_Needs_Review", nh, _rows(nr, nh), editable=["user_decision", "user_destination_template", "user_comment"], link_col="source_file_url",
          dropdowns=review_opts)
    fc = [a for a in p["actions"] if a["operation"] == "create_folder"]
    tfp = {t["plan_id"]: t for t in p["target_folders"]}
    sheet("11_Create_Folders", ["action_id", "stage", "folder_path", "folder_name", "origin", "resolution_basis", "blockers"],
          [[a["action_id"], a["stage"], (tfp.get(a.get("destination_folder_plan_id")) or {}).get("target_path", "(dated archive container)"), a["destination_name"],
            (tfp.get(a.get("destination_folder_plan_id")) or {}).get("origin", "ARCHIVE_STRUCTURE"), (tfp.get(a.get("destination_folder_plan_id")) or {}).get("resolution_basis", ""),
            ";".join(a["blockers"])] for a in fc])
    ch = ["catalog_id", "class", "scope", "target_path", "filename", "format", "action", "status", "candidate_tokens", "content_policy"]
    sheet("12_Create_Files", ch, _rows(p["catalog_plan"], ch), status_col="status")
    sh2 = ["category", "scope", "objects", "known_bytes", "known_gib", "unknown_size_objects", "note"]
    sheet("13_Storage", sh2, _rows(p["storage"], sh2))
    bh = ["batch_id", "seq", "stage", "action_count", "executable_actions", "bytes", "depends_on", "status"]
    sheet("14_Execution_Plan", bh, _rows(p["batches"], bh), status_col="status")
    qa = [[c["check_id"], c["check"], c["status"], c["detail"]] for c in ctx.validation["checks"]]
    for d in ctx.dry_runs:
        qa.append([f"DRY-{d['pass'][:1]}", f"Dry run {d['pass']}", "PASS" if (d["status"] == "COMPLETED" or d["pass"].startswith("A")) else "FAIL",
                   f"status={d['status']} done={d['done']}/{d['actions_total']} held={d['held'][:1]} audit={d.get('audit')}"])
    sheet("15_QAQC", ["check_id", "check", "status", "detail"], qa, status_col="status")
    pc = ctx.project_config or {}
    st = lambda o: (o or {}).get("approval_status", "") if isinstance(o, dict) else ""
    camp = (pc.get("campaigns") or [{}])[0]
    ads = {a.get("adapter_id"): a for a in pc.get("naming_adapters") or []}
    darch = ((pc.get("archive_decisions") or {}).get("D-ARCH-02") or {})
    appr = [["PROJECT_CONFIG", f"{k}", "Approve / correct candidate value", st(pc.get(k))] for k in ("project_key", "project_name", "project_abbr", "license_id")] + \
           [["PROJECT_CONFIG", "campaigns[0].year", "Approve campaign year", st(camp.get("year"))],
            ["PROJECT_CONFIG", "campaigns[0].project_code", "Approve project code", st(camp.get("project_code"))],
            ["PROJECT_CONFIG", "timezone", "Approve project timezone", st(pc.get("timezone")) or "MISSING"],
            ["NAMING_ADAPTER", "NA-WA-01", "Approve/reject OMIT_AREA_CODE adapter (WHOLE_AREA)", st(ads.get("NA-WA-01"))],
            ["NAMING_ADAPTER", "NA-WA-02", "Approve/reject AREA_ID->PROJECT_CODE adapter", st(ads.get("NA-WA-02"))],
            ["DECISION", "D-ARCH-02", "Relocate non-GDA domains 2–7 + root files into archive, or retain in place",
             f"{darch.get('approval_status', 'PENDING')}: {darch.get('value', '')}".rstrip(": ")],
            ["DECISION", "D-ARCH-03", "Non-GDA domains 2–7: re-create the active structure (default, original requirement) or archive only",
             (lambda d3: f"{d3.get('approval_status', 'DEFAULT_ORIGINAL_REQUIREMENT')}: {d3.get('value', 'RECREATE_ACTIVE_STRUCTURE')}")(
                 (pc.get("archive_decisions") or {}).get("D-ARCH-03") or {})],
            ["DECISION_REGISTER", "OWNER_DECISION_REGISTER_v02.xlsx", "Decisions grouped by root cause (naming families, D groups, DR-01, IP instrument, ...)", ""],
            ["RULES", "classification rules (PROPOSED)", "Approve rule set version", ""], ["ARCHIVE", "[ACTUAL_MIGRATION_DATE]", "Set migration date (YYYY-MM-DD) at approval", ""],
            ["CAPABILITY", "executing identity", "Confirm executing account can move/copy/create in the Shared Drive", ""],
            ["PLAN", m["plan_version"], f"Approve plan hash {m['plan_hash']}", ""]]
    sheet("16_Approval", ["scope", "item", "decision_required", "current_status"], appr, editable=["approval_decision", "approved_by_role", "approval_ref", "comment"],
          dropdowns={"approval_decision": ["APPROVE", "REJECT", "DEFER"]})
    cvh = ["rule_id", "tier", "priority", "domain", "action", "folder_template", "approval_status", "files_matched_as_winner", "description"]
    sheet("17_Rule_Coverage", cvh, _rows(p["coverage"], cvh))
    ah = ["decision_id", "file_id", "batch_id", "candidate_domain", "proposed_destination", "proposed_filename", "evidence_ref", "master_rule",
          "missing_information", "confidence", "review_status", "required_human_decision"]
    sheet("18_AI_Decisions", ah, _rows(ctx.ai_rows, ah), status_col="review_status")
    from .naming_audit import audit_rows, rule_coverage
    na = audit_rows(rows)
    if na:
        sheet("19_Naming_Audit", list(na[0].keys()), [list(x.values()) for x in na], status_col="naming_category")
        rc = rule_coverage(rows)
        sheet("20_Naming_Coverage", list(rc[0].keys()), [list(x.values()) for x in rc])
    if getattr(ctx, "readiness", None):
        sheet("21_Readiness_Gates", ["gate", "status", "detail"], [[g["gate"], g["status"], g["detail"]] for g in ctx.readiness["gates"]],
              status_col="status")
    lcr = [r for r in rows if r.get("lifecycle_rule_id")]
    if lcr:
        lh = ["source_file_id", "relative_path", "migration_action", "lifecycle_class", "lifecycle_target_v12", "lifecycle_rule_id",
              "lifecycle_package_id", "ssot_home", "transfer_method", "interface_id", "governance_hold", "naming_v12_physical",
              "naming_v12_canonical", "naming_v12_logical", "raw_portable_name_label"]
        sel = [r for r in lcr if r.get("lifecycle_rule_id") != "LR-04" or r.get("governance_hold") or r.get("raw_portable_name_label")
               or r.get("naming_category") == "D"]
        sheet("22_EDMS_v1.2", lh, [[r.get(h, "") for h in lh] for r in sel], status_col="lifecycle_class")
    for ws in wb.worksheets:
        for c in ws[1]:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(path)
    return counts


def read_review_edits(path: Path) -> list[dict[str, Any]]:
    """Import ONLY the controlled review fields (user_decision, user_destination_template, user_comment).
    Anything else edited in the workbook is ignored; results are proposals, never approvals."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True)
    out = []
    for name in ("06_File_Migration_Plan", "10_Needs_Review"):
        ws = wb[name]
        it = ws.iter_rows(values_only=True)
        hdr = list(next(it))
        ix = {h: i for i, h in enumerate(hdr)}
        for row in it:
            dec = row[ix["user_decision"]]
            if dec:
                out.append({"file_id": row[ix["source_file_id"]], "user_decision": dec, "proposed_destination": row[ix["user_destination_template"]] or "",
                            "comment": row[ix["user_comment"]] or "", "sheet": name, "review_status": "HUMAN_PROPOSED_NOT_APPROVED"})
    return out


# ------------------------------------------------------------------------------------------------
def write_dashboard(path: Path, ctx: ReportContext, counts: dict[str, Any]) -> None:
    rows = ctx.plan["plan_rows"]
    cols = ["original_path", "original_filename", "source_size_bytes", "target_domain", "target_lifecycle", "migration_action", "review_status",
            "naming_disposition", "target_folder_path", "reason"]
    if any(r.get("lifecycle_rule_id") for r in rows):
        cols = cols[:5] + ["lifecycle_class", "lifecycle_rule_id"] + cols[5:]
    data = [[r.get(c) for c in cols] for r in rows]
    payload = json.dumps({"cols": cols, "rows": data, "counts": counts}, ensure_ascii=False).replace("</", "<\\/")
    doc = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Migration Dashboard</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>
:root{--bg:#f6f7f9;--fg:#1d2330;--muted:#5b6475;--card:#fff;--line:#d9dde5;--accent:#1f4e78;--bad:#b42318;--warn:#b54708;--ok:#067647}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#11151c;--fg:#e6e9ef;--muted:#9aa3b2;--card:#1a2029;--line:#2c3440;--accent:#7cb3e8;--bad:#f97066;--warn:#fdb022;--ok:#47cd89}}
:root[data-theme="dark"]{--bg:#11151c;--fg:#e6e9ef;--muted:#9aa3b2;--card:#1a2029;--line:#2c3440;--accent:#7cb3e8;--bad:#f97066;--warn:#fdb022;--ok:#47cd89}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:1400px;margin:0 auto;padding:16px}
h1{font-size:20px;margin:4px 0}h2{font-size:15px;margin:20px 0 8px;color:var(--accent)}
.banner{border:1px solid var(--bad);color:var(--bad);border-radius:8px;padding:8px 12px;margin:8px 0;font-weight:600}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px}
.card b{display:block;font-size:20px}.card span{color:var(--muted);font-size:12px}
.bars div{display:flex;align-items:center;gap:8px;margin:3px 0}.bars i{display:block;height:10px;background:var(--accent);border-radius:3px}
.bars em{font-style:normal;color:var(--muted);min-width:260px;font-size:12px;overflow-wrap:anywhere}
.filters{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}select,input{background:var(--card);color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:8px;background:var(--card)}
table{border-collapse:collapse;width:100%;font-size:12px}th,td{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{position:sticky;top:0;background:var(--card)}td.NEEDS_REVIEW{color:var(--bad)}td.COPY_KEEP_ORIGINAL,td.COPY_BUNDLE{color:var(--ok)}
.muted{color:var(--muted)}
</style></head><body><main>
<h1>Geological Data Migration – Planning Dashboard</h1>
<div class="banner">PRODUCTION_EXECUTION = NOT_AUTHORIZED · plan NOT_APPROVED · read-only report (no Drive operations from this page)</div>
<div id="meta" class="muted"></div>
<div class="grid" id="cards"></div>
<h2>Target domain distribution (files)</h2><div class="bars" id="domains"></div>
<h2>EDMS lifecycle (GDA Master v1.2)</h2><div class="bars" id="lifecycle"></div><div class="bars" id="lcrule"></div>
<h2>Dispositions</h2><div class="bars" id="disp"></div>
<h2>File migration plan</h2>
<div class="filters"><input id="q" placeholder="Search path / name / reason" size="40">
<select id="f_domain"></select><select id="f_life"></select><select id="f_action"></select><select id="f_review"></select>
<span id="shown" class="muted"></span></div>
<div class="tw"><table><thead id="th"></thead><tbody id="tb"></tbody></table></div>
<p class="muted">Rows shown are capped at 500 per view; use filters or the CSV/Excel package for the full plan.</p>
</main>
<script id="data" type="application/json">""" + payload + """</script>
<script>
(function(){
const D=JSON.parse(document.getElementById('data').textContent);const C=D.counts;
const el=(t,txt,cls)=>{const e=document.createElement(t);if(txt!==undefined)e.textContent=String(txt);if(cls)e.className=cls;return e};
document.getElementById('meta').textContent='Plan '+C.plan_version+' · hash '+C.plan_hash.slice(0,16)+'… · validation '+C.validation+' · generated '+C.generated_at;
const cards=[['Accessible source files',C.files],['Accessible folders',C.folders],['Excluded roots',C.excluded_roots],['Excluded descendants counted','not inspected'],
['Known source storage',C.size_gib+' GiB'],['Unknown-size objects',C.unknown_size],['Deterministically classified',C.deterministic],['AI-assisted (approved)',C.ai_approved],
['AI suggestions (unapproved)',C.ai_suggestions],['Human review required',C.needs_review],['Classification coverage',C.coverage_pct+'%'],['Naming: source exceptions pending',C.naming_review],
['Duplicate candidates (files)',C.duplicates],['New target folders (excl. existing anchors)',C.planned_folders],['Mandatory files planned',C.mandatory_planned],['Bundles',C.bundles],
['New copy storage',C.copy_gib+' GiB'],['Executable actions',C.executable]];
const cg=document.getElementById('cards');cards.forEach(([k,v])=>{const c=el('div',undefined,'card');c.appendChild(el('b',v));c.appendChild(el('span',k));cg.appendChild(c)});
function bars(id,obj){const host=document.getElementById(id);const max=Math.max(1,...Object.values(obj));Object.entries(obj).sort((a,b)=>b[1]-a[1]).forEach(([k,v])=>{const d=el('div');d.appendChild(el('em',(k||'(none)')+' — '+v));const i=el('i');i.style.width=(v/max*400)+'px';d.appendChild(i);host.appendChild(d)})}
bars('domains',C.domain_dist);bars('disp',C.disposition);if(C.lifecycle_class){bars('lifecycle',C.lifecycle_class);bars('lcrule',C.lifecycle_rule)}
const cols=D.cols,idx=n=>cols.indexOf(n);const th=document.getElementById('th');const tr=el('tr');cols.forEach(c=>tr.appendChild(el('th',c)));th.appendChild(tr);
function opts(id,col,label){const s=document.getElementById(id);s.appendChild(el('option','All '+label));[...new Set(D.rows.map(r=>r[idx(col)]||''))].sort().forEach(v=>{const o=el('option',v||'(blank)');o.value=v;s.appendChild(o)});s.options[0].value='*'}
opts('f_domain','target_domain','domains');opts('f_life','target_lifecycle','lifecycles');opts('f_action','migration_action','actions');opts('f_review','review_status','review states');
function render(){const q=document.getElementById('q').value.toLowerCase();const f=[['f_domain','target_domain'],['f_life','target_lifecycle'],['f_action','migration_action'],['f_review','review_status']].map(([i,c])=>[document.getElementById(i).value,idx(c)]);
const tb=document.getElementById('tb');tb.textContent='';let n=0,m=0;for(const r of D.rows){if(f.some(([v,i])=>v!=='*'&&(r[i]||'')!==v))continue;if(q&&!(String(r[0])+' '+String(r[idx('reason')])).toLowerCase().includes(q))continue;m++;if(n>=500)continue;n++;
const t=el('tr');r.forEach((v,i)=>{const td=el('td',v===null?'':v);if(i===idx('migration_action'))td.className=String(v);t.appendChild(td)});tb.appendChild(t)}
document.getElementById('shown').textContent=m+' matching rows ('+n+' shown)'}
['q','f_domain','f_life','f_action','f_review'].forEach(i=>document.getElementById(i).addEventListener('input',render));render();
})();
</script></body></html>"""
    path.write_text(doc, encoding="utf-8")


def dashboard_counts(ctx: ReportContext, wb_counts: dict[str, int]) -> dict[str, Any]:
    rows, p = ctx.plan["plan_rows"], ctx.plan
    size = ctx.db.scalar("SELECT SUM(size_bytes) FROM source_files WHERE inventory_status NOT LIKE 'NOT_SEEN%'") or 0
    method = Counter(r["classification_method"] for r in rows)
    det = method.get("DETERMINISTIC_RULE", 0) + method.get("APPROVED_DECISION", 0)
    copy_b = next((s["known_bytes"] for s in p["storage"] if s["scope"] == "ALL"), 0)
    return {"plan_version": p["meta"]["plan_version"], "plan_hash": p["meta"]["plan_hash"], "validation": ctx.validation["validation_status"],
            "generated_at": utc_now(), "files": len(rows), "folders": ctx.db.scalar("SELECT COUNT(*) FROM source_folders WHERE inventory_status NOT LIKE 'NOT_SEEN%'"),
            "excluded_roots": len(p["excluded"]), "size_gib": round(size / 2**30, 2), "unknown_size": sum(1 for r in rows if r["source_size_bytes"] is None),
            "deterministic": det, "ai_approved": method.get("AI_ASSISTED_APPROVED", 0), "ai_suggestions": len(ctx.ai_rows),
            "needs_review": sum(1 for r in rows if r["migration_action"] == "NEEDS_REVIEW"), "coverage_pct": round(det / len(rows) * 100, 1) if rows else 0,
            "naming_review": sum(1 for r in rows if r["naming_disposition"] == "REVIEW" and r["migration_action"] in COPY_ACTIONS),
            "duplicates": len({d["file_id"] for d in p["duplicates"] if d["match_basis"] != "SAME_NAME_DIFFERENT_SIZE"}),
            "planned_folders": sum(1 for t in p["target_folders"] if t["origin"] != "EXISTING_ANCHOR"),
            "mandatory_planned": sum(1 for e in p["catalog_plan"] if e["status"].startswith("PLANNED")), "bundles": len(p["bundles"]),
            "copy_gib": round(copy_b / 2**30, 2), "executable": sum(1 for a in p["actions"] if a["executable"]),
            "domain_dist": dict(Counter(r["target_domain"] or "(none)" for r in rows)), "disposition": dict(Counter(r["migration_action"] for r in rows)),
            **({"lifecycle_class": {"class " + k: v for k, v in Counter(r.get("lifecycle_class") or "(none)" for r in rows).items()},
                "lifecycle_rule": {(k or "?") + " " + LC_RULE_NAMES.get(k or "", ""): v for k, v in Counter(r.get("lifecycle_rule_id") for r in rows).items()}}
               if any(r.get("lifecycle_rule_id") for r in rows) else {})}


LC_RULE_NAMES = {"LR-01": "lifecycle evidence package (HOLD if mismatched)", "LR-02": "processing marker in RAW path", "LR-03": "VALID without Gate D",
                 "LR-04": "classification rule target", "LR-05": "outside GDA (external reference)", "LR-06": "archive target",
                 "LR-07": "RAW target on a reference-only master path"}


# ------------------------------------------------------------------------------------------------
def zip_dir(src: Path, zip_path: Path) -> dict[str, Any]:
    tmp = zip_path.with_suffix(".zip.partial")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(src.rglob("*")):
            arc = f"{src.name}/{p.relative_to(src).as_posix()}"
            if p.is_dir():
                z.writestr(zipfile.ZipInfo(arc + "/"), b"")
            else:
                z.write(p, arc)
    tmp.replace(zip_path)
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        n = len(z.namelist())
    return {"zip": str(zip_path), "entries": n, "crc_ok": bad is None, "sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest()}


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def canonical_hash(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()
