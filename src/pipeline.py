"""Workflow steps behind every CLI command (read-only by default).

Each step reads the project workspace (config + SQLite) and writes its outputs into the
project folder `projects/<KEY>/0X_*`. Nothing here mutates Google Drive except
`step_execute` / `step_rollback`, which refuse to run unless an APPROVED_EXECUTION (or ROLLBACK)
policy, an approved immutable snapshot and the operator-supplied plan hash all verify.
"""
from __future__ import annotations

import hashlib
import csv
import json
import shutil
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

from .common import read_json, stable_id, utc_now, write_csv, write_json
from .database import Database
from .master_parser import load_spec

ROOT = Path(__file__).resolve().parents[1]


class NotAuthorized(PermissionError):
    pass


def _secret_file(p: Path | None, what: str, must_exist: bool = True) -> Path:
    """Credential/token files live in a protected local folder OUTSIDE the repository (never committed, zipped or uploaded)."""
    if not p:
        raise NotAuthorized(f"{what} is required.")
    p = Path(p).resolve()
    if p == ROOT or ROOT in p.parents:
        raise NotAuthorized(f"{what} must be stored outside the repository (e.g. C:\\NGM_Secrets), not under {ROOT.name}.")
    if must_exist and not p.exists():
        raise NotAuthorized(f"{what} not found: {p}")
    return p


def drive_client_for(ws: "Workspace", credentials: Path | None, token: Path | None = None, guard: Any = None,
                     require_identity: bool = False) -> Any:
    """GoogleDriveApiClient for a service-account key or an OAuth Desktop client + stored user token. When an executing
    identity is approved (migration_config.executor_identity) the authenticated account is verified with about.get."""
    from .drive_client import GoogleDriveApiClient, IdentityMismatch, verify_identity
    cred = _secret_file(credentials, "--credentials")
    tok = _secret_file(token, "--token") if token else None
    client = GoogleDriveApiClient(cred, guard=guard, token_path=tok)
    exp = ws.mc.get("executor_identity") or {}
    if exp.get("account_sha256") or require_identity:
        try:
            client.identity = verify_identity(client, exp)
        except IdentityMismatch as e:
            raise NotAuthorized(str(e)) from e
    return client


def _cell(v: Any) -> Any:
    if isinstance(v, (list, dict, tuple, set)):
        return json.dumps(sorted(v) if isinstance(v, set) else v, ensure_ascii=False, default=str)
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    return v


def write_dicts(path: Path, rows: list[dict[str, Any]], header: list[str] | None = None) -> int:
    if header is None:
        header = []
        for r in rows:
            for k in r:
                if k not in header and not k.startswith("_"):
                    header.append(k)
    return write_csv(path, header, [[_cell(r.get(h)) for h in header] for r in rows])


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------------------------------------
@dataclass
class Workspace:
    root: Path
    mc: dict[str, Any]
    pc: dict[str, Any]
    pc_path: Path
    project_dir: Path
    db_path: Path
    exclusion_path: Path | None = None
    _cache: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path = ROOT, migration_config: Path | None = None, project_config: Path | None = None,
             project_dir: Path | None = None, db_path: Path | None = None, exclusion_rules: Path | None = None) -> "Workspace":
        mc = read_json(migration_config or root / "config" / "migration_config.json")
        pcp = Path(project_config or root / "config" / "project_config.json")
        return cls(root=root, mc=mc, pc=read_json(pcp), pc_path=pcp, project_dir=Path(project_dir or root / mc["project_dir"]),
                   db_path=Path(db_path or root / mc["database"]),
                   exclusion_path=Path(exclusion_rules) if exclusion_rules else root / "config" / "exclusion_rules.json")

    def d(self, sub: str) -> Path:
        p = self.project_dir / sub
        p.mkdir(parents=True, exist_ok=True)
        return p

    def r(self, rel: str) -> Path:
        return self.root / rel

    @property
    def pk(self) -> str:
        return (self.pc.get("project_key") or {}).get("value") or "UNKNOWN"

    @property
    def root_id(self) -> str | None:
        return (self.pc.get("source") or {}).get("source_root_id")

    @property
    def label(self) -> str:
        s = self.pc.get("source") or {}
        return (s.get("source_root_name_expected") or (s.get("source_root_name_observed") or "").strip() or "SOURCE_ROOT")

    @property
    def excluded_ids(self) -> set[str]:
        ids = set((self.pc.get("source") or {}).get("excluded_folder_ids") or [])
        if self.exclusion_path and self.exclusion_path.exists():
            ids |= {x["folder_id"] for x in read_json(self.exclusion_path).get("excluded_roots", [])}
        return ids

    @cached_property
    def db(self) -> Database:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return Database(self.db_path)

    @cached_property
    def spec(self) -> dict[str, Any]:
        return load_spec(self.r(self.mc["standards_dir"]))

    @cached_property
    def policy(self):
        from .policy import ExecutionPolicy
        return ExecutionPolicy.load(self.r("config/execution_policy.json"))

    @property
    def state_path(self) -> Path:
        return self.d("05_Migration_Plan") / "_PLAN_STATE.json"

    def load_plan(self) -> dict[str, Any]:
        if not self.state_path.exists():
            raise FileNotFoundError("No plan state found - run `plan` first.")
        return read_json(self.state_path)

    def save_plan(self, plan: dict[str, Any]) -> None:
        self.state_path.write_text(json.dumps(plan, ensure_ascii=False, default=str), encoding="utf-8")

    def latest_scan(self) -> dict[str, Any]:
        rows = self.db.query("SELECT * FROM inventory_scans WHERE project_key=? ORDER BY finished_at DESC", [self.pk])
        return rows[0] if rows else {"scan_id": None, "status": "NOT_RUN", "coverage_status": "NOT_RUN", "source_kind": None, "failed_pages": None}


# ================================================================================================
def owner_approval_rows(ws: Workspace, g27: list[str]) -> list[dict[str, Any]]:
    """Owner decisions recorded in the configuration (never inferred): the canonical-master approval and each decision group of
    PROJECT_CONFIG.owner_decisions_log. Plan approval is not here - it is the approved snapshot bound to the plan hash."""
    out: list[dict[str, Any]] = []
    m = ws.mc.get("master_canonical_approval") or {}
    if m.get("status") == "APPROVED":
        out.append({"approval_type": "MASTER_CANONICAL", "subject": "GDA master " + m.get("drive_file_id", ""), "version": m.get("sha256", ""),
                    "decision": "APPROVED (" + m.get("scope", "") + "; " + m.get("defect_treatment", "") + ")", "ref": m.get("approval_ref", ""),
                    "at": m.get("approved_at", ""), "evidence": "migration_config.master_canonical_approval"})
    for g in ws.pc.get("owner_decisions_log") or []:
        for item in g.get("approved") or []:
            out.append({"approval_type": "OWNER_DECISION", "subject": item, "version": ws.pc.get("config_version", ""), "decision": "APPROVED",
                        "ref": g["approval_ref"], "at": g["date"], "evidence": f"PROJECT_CONFIG.owner_decisions_log group {g['group']}"})
        for item in g.get("held") or []:
            out.append({"approval_type": "OWNER_DECISION", "subject": item, "version": ws.pc.get("config_version", ""), "decision": "HOLD",
                        "ref": g["approval_ref"], "at": g["date"], "evidence": f"PROJECT_CONFIG.owner_decisions_log group {g['group']}"})
        for item in g.get("rejected") or []:
            out.append({"approval_type": "OWNER_DECISION", "subject": item, "version": ws.pc.get("config_version", ""), "decision": "REJECTED",
                        "ref": g["approval_ref"], "at": g["date"], "evidence": f"PROJECT_CONFIG.owner_decisions_log group {g['group']}"})
    rows = []
    for i, o in enumerate(out, 1):
        aid = f"{o['ref']}#{i:03d}"
        if g27 and "subject_id" in g27:      # GDA_v1.2 (variant A) G27 schema
            rows.append({"approval_id": aid, "approval_type": o["approval_type"], "subject_id": o["subject"], "subject_version": o["version"],
                         "plan_sha256": "", "reviewer_id": "", "approver_id": "PROJECT_OWNER", "approved_at": o["at"], "decision": o["decision"],
                         "evidence_ref": o["evidence"]})
        else:
            rows.append({"approval_id": aid, "scope": o["approval_type"], "item": o["subject"], "plan_version": o["version"], "plan_hash": "",
                         "decision": o["decision"], "approved_by_role": "PROJECT_OWNER", "approval_ref": o["ref"], "approved_at": o["at"],
                         "conditions": "", "status": "RECORDED"})
    return rows


def step_parse_master(ws: Workspace) -> dict[str, Any]:
    from .master_parser import parse_master, write_outputs
    spec = parse_master(ws.r(ws.mc["master_file"]), known_defects=ws.mc.get("master_known_defects") or [])
    sd = ws.r(ws.mc["standards_dir"])
    write_outputs(spec, sd, sd / "MASTER_PARSE_REPORT.txt", drive_url=ws.mc.get("master_drive_url"))
    ws.__dict__.pop("spec", None)
    ms = read_json(sd / "MASTER_SPEC.json")
    return ms["counts"] | {"master_version": ms["master_version"], "parse_issue_counts": ms["parse_issue_counts"]}


# ------------------------------------------------------------------------------------------------
def step_scan(ws: Workspace, source: str = "connector", credentials: Path | None = None, scan_id: str | None = None,
              client: Any = None, token: Path | None = None) -> dict[str, Any]:
    from .inventory_scanner import InventoryScanner, connector_listing_coverage
    from .report_generator import render_source_tree
    if not ws.root_id:
        return {"status": "DISCOVERY_NOT_RUN_NO_SOURCE_ROOT"}
    coverage = None
    if client is not None:
        pass  # injected read-only client (tests / mock fixtures)
    elif source == "connector":
        from .drive_client import ConnectorExportClient
        globs = [str(ws.r(g)) for g in ws.mc.get("connector_pages", [])]
        client = ConnectorExportClient(globs)
        if not client.records:
            return {"status": "DISCOVERY_NOT_RUN_NO_SOURCE_ACCESS", "reason": "No connector pages captured for this project."}
        coverage = connector_listing_coverage(str(ws.r(ws.mc["connector_pages_dir"])), ws.excluded_ids)
    elif source == "drive-api":
        if not credentials or not Path(credentials).exists():
            return {"status": "DISCOVERY_NOT_RUN_NO_SOURCE_ACCESS", "reason": "No credentials file supplied."}
        client = drive_client_for(ws, Path(credentials), token)  # read-only scope (no guard); identity verified when approved
    else:
        raise ValueError(f"Unknown source {source}")
    scan_id = scan_id or f"SCAN-{ws.pk}-{utc_now().replace(':', '').replace('-', '')[:15]}"
    res = InventoryScanner(ws.db, client, ws.pk, ws.root_id, ws.excluded_ids, ws.label).scan(scan_id)
    inv = ws.d("01_Inventory")
    files = ws.db.query("SELECT * FROM source_files WHERE project_key=? AND last_seen_scan=? ORDER BY relative_path", [ws.pk, scan_id])
    folders = ws.db.query("SELECT * FROM source_folders WHERE project_key=? AND last_seen_scan=? ORDER BY relative_path", [ws.pk, scan_id])
    excluded = ws.db.query("SELECT * FROM excluded_roots")
    write_dicts(inv / "SOURCE_FILE_INVENTORY.csv", files)
    write_dicts(inv / "SOURCE_FOLDER_INVENTORY.csv", folders)
    write_dicts(inv / "EXCLUSION_REGISTER.csv", excluded)
    (inv / "SOURCE_TREE.txt").write_text(render_source_tree(folders, files, excluded, ws.label), encoding="utf-8")
    cov = None
    if coverage is not None:
        cov = {"records": coverage["records"], "all_folder_ids": sorted(coverage["all_folder_ids"]),
               "complete_folders": {k: v for k, v in coverage["complete_folders"].items()} if isinstance(coverage["complete_folders"], dict)
               else sorted(coverage["complete_folders"]), "unverified_folders": sorted(coverage["unverified_folders"])}
    write_json(inv / "SOURCE_COVERAGE.json", {"scan_id": scan_id, "source_kind": client.provenance, "scan_coverage": res.coverage_status,
                                              "failed_folders": res.failed_folders, "connector_listing": cov, "generated_at": utc_now()})
    return {"status": "SCANNED", "scan_id": scan_id, "folders": res.folders, "files": res.files, "excluded_roots": res.excluded_roots,
            "shortcuts": res.shortcuts, "coverage": res.coverage_status,
            "unverified_listing_folders": len(cov["unverified_folders"]) if cov else None}


def load_coverage(ws: Workspace) -> dict[str, Any] | None:
    p = ws.d("01_Inventory") / "SOURCE_COVERAGE.json"
    return (read_json(p).get("connector_listing") if p.exists() else None)


# ------------------------------------------------------------------------------------------------
def step_resolve_entities(ws: Workspace) -> dict[str, Any]:
    from .entity_resolver import resolve_entities
    files = ws.db.query("SELECT * FROM source_files WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%'", [ws.pk])
    folders = ws.db.query("SELECT * FROM source_folders WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%'", [ws.pk])
    ev = ws.mc.get("entity_evidence")
    ent = resolve_entities(ws.pc, ws.r(ev) if ev else None, files, folders)
    out = ws.d("02_Project_Configuration")
    write_dicts(out / "ENTITY_ID_REGISTER.csv", ent["entities"])
    write_dicts(out / "ENTITY_ID_CROSSWALK.csv", ent["aliases"])
    write_dicts(out / "AREA_REGISTER.csv", ent["areas"])
    write_dicts(out / "INPUT_ISSUES.csv", ent["issues"])
    write_json(out / "ENTITY_RESOLUTION.json", ent)
    return {k: len(v) for k, v in ent.items()}


def load_entities(ws: Workspace) -> dict[str, Any]:
    p = ws.d("02_Project_Configuration") / "ENTITY_RESOLUTION.json"
    if not p.exists():
        step_resolve_entities(ws)
    return read_json(p)


# ------------------------------------------------------------------------------------------------
def build_plan(ws: Workspace):
    from .ai_review_importer import ai_decision_rows, decision_rules
    from .classification_engine import ClassificationEngine
    from .migration_planner import MigrationPlanner, PlanInputs
    eng = ClassificationEngine.from_files(ws.r(ws.mc["generic_classification_rules"]), ws.r(ws.mc["project_classification_rules"]),
                                          decision_rules=decision_rules(ws.db))
    pc = ws.pc
    reg = (pc.get("duplicate_resolution") or {}).get("checksum_register")
    if reg and ws.r(reg).exists():
        # pre-execution DR-01 evidence: per-member md5 measured read-only (never trusted at execution; re-verified there too)
        with ws.r(reg).open(encoding="utf-8-sig") as fh:
            ck = {r["file_id"]: r for r in csv.DictReader(fh) if r.get("file_status") == "HASHED"}
        pc = {**pc, "_dup_checksums": ck}
    ev = env_observations(ws).get("executor_access_verification") or {}
    # §4 evidence: executing identity verified (about.get) and every required capability read PASS (verify-access)
    pc = {**pc, "_executor_access_verified": ev.get("overall") == "PASS" and bool((ws.mc.get("executor_identity") or {}).get("account_sha256"))}
    planner = MigrationPlanner(PlanInputs(ws.db, ws.spec, pc, ws.mc, ws.policy, eng, ws.pk, ws.label, ai_decision_rows(ws.db)))
    return planner, planner.build()


def step_classify(ws: Workspace) -> dict[str, Any]:
    _, plan = build_plan(ws)
    out = ws.d("03_Classification")
    write_dicts(out / "CLASSIFICATION_RESULTS.csv", plan["classification"])
    write_dicts(out / "RULE_COVERAGE_REPORT.csv", plan["coverage"])
    return dict(Counter(c["method"] for c in plan["classification"]))


def step_export_review_queue(ws: Workspace, plan: dict[str, Any] | None = None) -> dict[str, Any]:
    from .ai_review_importer import review_queue
    if plan is None:
        _, plan = build_plan(ws)
    q = review_queue(plan["plan_rows"])
    write_dicts(ws.d("03_Classification") / "AI_REVIEW_QUEUE.csv", q)
    return {"queued_files": len(q), "batches": len({r["batch_id"] for r in q})}


WB_DECISION_MAP = {"ARCHIVE_ONLY": "ARCHIVE_ONLY", "CHANGE_DESTINATION": "COPY_KEEP_ORIGINAL", "REJECT": "NEEDS_REVIEW", "KEEP_REVIEW": "NEEDS_REVIEW"}


def step_import_review_decisions(ws: Workspace, csv_path: Path | None = None, workbook: Path | None = None) -> dict[str, Any]:
    """Import AI/human review proposals. Imported rows NEVER approve anything by themselves: only rows
    that already carry review_status=APPROVED + approved_by + approval_ref (recorded by the user) become rules."""
    from .ai_review_importer import import_decisions, import_decisions_csv
    from .report_generator import read_review_edits
    manifest = {f["template_path"] for f in ws.spec["folders"]}
    res: dict[str, Any] = {}
    if csv_path:
        r = import_decisions_csv(ws.db, Path(csv_path), manifest)
        res["csv"] = {k: (len(v) if isinstance(v, list) else v) for k, v in r.items()}
        if r["rejected"]:
            write_dicts(ws.d("03_Classification") / "AI_DECISIONS_REJECTED.csv", r["rejected"])
    if workbook:
        edits = read_review_edits(Path(workbook))
        rows = []
        for e in edits:
            act = WB_DECISION_MAP.get(e["user_decision"])
            if act is None:
                continue  # ACCEPT_PROPOSAL: nothing to change; plan approval happens separately
            rows.append({"file_id": e["file_id"], "proposed_action": act, "proposed_destination": e["proposed_destination"],
                         "evidence_ref": f"WORKBOOK:{Path(workbook).name}:{e['sheet']}", "missing_information": e["comment"],
                         "review_status": "HUMAN_PROPOSED_NOT_APPROVED", "batch_id": "WORKBOOK-REVIEW"})
        r = import_decisions(ws.db, rows, manifest, str(workbook))
        write_dicts(ws.d("06_Review_and_Approval") / "REVIEW_EDITS_IMPORTED.csv", edits)
        res["workbook"] = {"edits": len(edits), "imported": r["imported"], "rejected": len(r["rejected"])}
    return res


# ------------------------------------------------------------------------------------------------
def snapshot_previous_plan(ws: Workspace, new_version: str) -> Path | None:
    """Before a different plan overwrites the working folders, copy the current plan's artifacts to 10_Plan_History/<plan_version>/
    (+ SHA256SUMS). Never overwrites an existing history folder. Local files only."""
    mp = ws.d("05_Migration_Plan")
    st = mp / "_PLAN_STATE.json"
    if not st.exists():
        return None
    old = (read_json(st).get("meta") or {}).get("plan_version")
    if not old or old == new_version:
        return None
    dest = ws.d("10_Plan_History") / old
    if dest.exists():
        return None
    for sub in ("05_Migration_Plan", "06_Review_and_Approval", "09_Manifest"):
        if ws.d(sub).exists():
            shutil.copytree(ws.d(sub), dest / sub)
    for z in ws.project_dir.glob("*_Migration_Planning_*.zip"):
        shutil.copy2(z, dest / z.name)
    # the matching PROJECT_CONFIG version is kept in config/history (copied whenever the config changes)
    sums = [f"{_sha(x)}  {x.relative_to(dest).as_posix()}" for x in sorted(dest.rglob("*")) if x.is_file()]
    (dest / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")
    return dest


def write_archive_preservation(ws: Workspace, plan: dict[str, Any], dry_run_post: list[dict[str, Any]] | None = None,
                               dry_run_result: dict[str, Any] | None = None) -> dict[str, Any]:
    """PRE_ARCHIVE_MANIFEST.csv (expected archive content), POST_ARCHIVE_MANIFEST.csv (PENDING_EXECUTION until a real run) and
    ARCHIVE_INTEGRITY_STATUS.json. With dry-run data, the mock comparison is written separately and labelled DRY_RUN_MOCK."""
    from collections import Counter
    from .archive_integrity import POST_COLUMNS, PRE_COLUMNS, post_manifest_rows
    mp = ws.d("05_Migration_Plan")
    base = plan.get("archive_baseline") or []
    ap = plan["meta"].get("archive_preservation") or {}
    if dry_run_post is not None:
        write_dicts(mp / "POST_ARCHIVE_MANIFEST_DRYRUN_MOCK.csv", post_manifest_rows(base, dry_run_post, "DRY_RUN_MOCK"), POST_COLUMNS)
        st = read_json(mp / "ARCHIVE_INTEGRITY_STATUS.json") if (mp / "ARCHIVE_INTEGRITY_STATUS.json").exists() else {}
        st["dry_run_mock"] = {"ARCHIVE_INTEGRITY": (dry_run_result or {}).get("ARCHIVE_INTEGRITY", "NOT_RUN"),
                              "checks": {k: {kk: v[kk] for kk in ("status", "compared", "mismatches")} for k, v in ((dry_run_result or {}).get("checks") or {}).items()},
                              "note": "Mock Drive built from inventoried metadata (no md5 in the inventory: CHECKSUM compared only where DR-01 md5 exists). "
                                      "Proves the comparison logic and the stop rule; it is not production evidence."}
        write_json(mp / "ARCHIVE_INTEGRITY_STATUS.json", st)
        return st
    write_dicts(mp / "PRE_ARCHIVE_MANIFEST.csv", [{**r, "plan_version": plan["meta"]["plan_version"]} for r in base], PRE_COLUMNS + ["plan_version"])
    write_dicts(mp / "POST_ARCHIVE_MANIFEST.csv", post_manifest_rows(base, None, "EXPECTED_STATE_PENDING_EXECUTION"), POST_COLUMNS)
    kinds = Counter(r["object_kind"] for r in base)
    dup = Counter(r["duplicate_group"] for r in base if r["duplicate_group"])
    moves = [a for a in plan["archive"] if a["action"].startswith("MOVE_INTACT")]
    integ = next((a for a in plan["actions"] if a.get("gate") == "ARCHIVE_INTEGRITY"), None)
    reach: set[str] = {integ["action_id"]} if integ else set()
    for a in sorted(plan["actions"], key=lambda x: x["seq"]):            # dependencies always precede dependants (V14)
        if integ and any(d in reach for d in a["dependencies"]):
            reach.add(a["action_id"])
    gated = [a for a in plan["actions"] if integ and a["action_id"] in reach and a["action_id"] != integ["action_id"]]
    perm_obs = ws.project_dir / "02_Project_Configuration" / "PERMISSION_BASELINE_OBSERVATIONS.json"
    st = {"plan_version": plan["meta"]["plan_version"], "plan_hash": plan["meta"]["plan_hash"], **ap,
          "ARCHIVE_INTEGRITY": "NOT_EVALUATED_PRE_EXECUTION" if base else "NOT_APPLICABLE_LEGACY_LAYOUT",
          "requirement": "ARCHIVE_INTEGRITY = PASS is required before any active-structure folder creation, register creation or copy; "
                         "any other result stops execution (on_fail = STOP_EXECUTION).",
          "top_level_moves": [{"object_id": a["source_object_id"], "name": a["object_name"], "kind": a["object_kind"], "scope": a["archive_scope"],
                               "files_in_subtree": a["files_in_subtree"], "archive_target_path": a["archive_target_path"]} for a in moves],
          "carried_intact": [{"object_id": a["source_object_id"], "name": a["object_name"], "action": a["action"]} for a in plan["archive"]
                             if a["action"].startswith("CARRIED_INTACT")],
          "baseline": {"objects": len(base), "by_kind": dict(sorted(kinds.items())), "empty_folders": sum(1 for r in base if r["is_empty_folder"] == 1),
                       "duplicate_groups": len(dup), "duplicate_members": sum(dup.values()),
                       "checksum_md5_known_at_planning": sum(1 for r in base if r["checksum_md5"]),
                       "checksum_note": "Inventory came through the connector (no md5). The executor records Drive API md5 for every binary file "
                                        "in the live PRE_ARCHIVE_MANIFEST at S0 and compares it after the move."},
          "gated_by_archive_integrity": dict(Counter(a["stage"] for a in gated)),
          "checks": ["OBJECT_ID_SET", "NAME", "PARENT_CHILD", "RELATIVE_PATH", "KIND_MIME", "SIZE", "CHECKSUM", "EMPTY_FOLDERS", "CHILD_COUNTS",
                     "DUPLICATES_PRESERVED", "NATIVE_AND_SHORTCUT_OBJECTS", "EXCLUDED_FOLDER_OPAQUE", "SOURCE_ROOT_CLEARED", "PERMISSIONS"],
          "permission_baseline_planning": read_json(perm_obs).get("summary") if perm_obs.exists() else "NOT_CAPTURED",
          "production_execution": "NOT_AUTHORIZED"}
    write_json(mp / "ARCHIVE_INTEGRITY_STATUS.json", st)
    return st


def step_plan(ws: Workspace) -> dict[str, Any]:
    from .report_generator import PLAN_COLUMNS, PLAN_EXTRA
    planner, plan = build_plan(ws)
    snapshot_previous_plan(ws, plan["meta"]["plan_version"])
    planner.persist(plan)
    mp, ts, rv = ws.d("05_Migration_Plan"), ws.d("04_Target_Structure"), ws.d("06_Review_and_Approval")
    rows = plan["plan_rows"]
    write_dicts(mp / "FILE_MIGRATION_PLAN.csv", rows, PLAN_COLUMNS + PLAN_EXTRA)
    with (mp / "MIGRATION_ACTIONS.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for a in plan["actions"]:
            fh.write(json.dumps(a, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    write_json(mp / "SOURCE_PRECONDITIONS.json", plan["preconditions"])
    write_dicts(mp / "ARCHIVE_PLAN.csv", plan["archive"])
    write_dicts(mp / "EXECUTION_BATCH_PLAN.csv", plan["batches"])
    write_dicts(mp / "STORAGE_ESTIMATION.csv", plan["storage"])
    write_dicts(mp / "ROLLBACK_PLAN.csv", plan["rollback"])
    write_archive_preservation(ws, plan)
    write_dicts(mp / "NEEDS_REVIEW.csv", [r for r in rows if r["migration_action"] == "NEEDS_REVIEW"], PLAN_COLUMNS + PLAN_EXTRA)
    write_dicts(mp / "DUPLICATE_CANDIDATES.csv", plan["duplicates"])
    write_dicts(ts / "TARGET_FOLDER_MANIFEST.csv", plan["target_folders"])
    write_dicts(ts / "TARGET_FILE_CATALOG.csv", plan["catalog_plan"])
    write_dicts(ts / "SKELETON_UNRESOLVED_TEMPLATES.csv", plan["skeleton_unresolved"])
    fc = [a for a in plan["actions"] if a["operation"] == "create_folder"]
    write_dicts(ts / "FOLDER_CREATE_PLAN.csv", fc, ["action_id", "seq", "stage", "destination_folder_plan_id", "destination_parent_ref",
                                                   "destination_name", "dependencies", "idempotency_key", "executable", "blockers"])
    write_dicts(ts / "MANDATORY_FILE_CREATE_PLAN.csv", [e for e in plan["catalog_plan"] if e["class"] == "M"])
    hash_doc = {"plan_version": plan["meta"]["plan_version"], "plan_hash": plan["meta"]["plan_hash"], "hash_algorithm": "SHA-256",
                "hash_scope": "canonical JSON of {actions sorted by action_id, source_preconditions sorted by source_id, policy}",
                "policy_hash": plan["meta"]["policy_hash"], "actions": len(plan["actions"]),
                "executable_actions": plan["meta"]["counts"]["executable_actions"], "approval_state": "NOT_APPROVED",
                "production_execution": "NOT_AUTHORIZED", "artifact_sha256": {"MIGRATION_ACTIONS.jsonl": _sha(mp / "MIGRATION_ACTIONS.jsonl"),
                                                                              "FILE_MIGRATION_PLAN.csv": _sha(mp / "FILE_MIGRATION_PLAN.csv"),
                                                                              **({"PRE_ARCHIVE_MANIFEST.csv": _sha(mp / "PRE_ARCHIVE_MANIFEST.csv")}
                                                                                 if (mp / "PRE_ARCHIVE_MANIFEST.csv").exists() else {})},
                "archive_preservation": plan["meta"].get("archive_preservation"),
                "generated_at": utc_now()}
    write_json(mp / "MIGRATION_PLAN_HASH.json", hash_doc)
    from .governance import header as _gov_header
    g27 = _gov_header(ws.spec, "G27") if (ws.spec.get("governance") or {}).get("present") else []
    # v1.2 Z1/Z8: one authoritative approval register — the G27 catalog schema when the master defines it
    write_dicts(rv / "APPROVAL_REGISTER.csv", owner_approval_rows(ws, g27), g27 or ["approval_id", "scope", "item", "plan_version", "plan_hash",
                                                         "decision", "approved_by_role", "approval_ref", "approved_at", "conditions", "status"])
    # naming audit registers (QA/QC §01) and path portability (§05)
    from . import naming_audit as NA
    from .path_portability import portability_rows, summary as pp_summary
    write_dicts(mp / "FILE_NAMING_AUDIT.csv", NA.audit_rows(rows))
    write_dicts(mp / "FILE_RENAME_PLAN.csv", NA.rename_plan(rows))
    # owner-approved RAW portability exception (E14): one row per renamed active copy, original kept in the archive
    pp = (ws.mc.get("edms_governance") or {}).get("approved_portability_policy") or {}
    ppids = set(pp.get("file_ids") or []) if pp.get("approval_status") == "APPROVED" else set()
    write_dicts(mp / "RAW_PORTABILITY_EXCEPTIONS.csv", [
        {"original_id": r["source_file_id"], "original_filename": r["original_filename"], "active_filename": r["proposed_physical_filename"],
         "original_relative_path": r["relative_path"], "active_target_folder": r["target_folder_path"],
         "rename_reason": "Original RAW name contains a character unusable as a Drive path component ('/'); portable NF-11 name for the ACTIVE "
                          "copy only (v01 = migration-assigned name, not a historical version); original object, name, ID and content unchanged in the archive",
         "policy_id": pp.get("policy_id", ""), "approval_reference": pp.get("approval_ref", "")}
        for r in rows if r["source_file_id"] in ppids and r["migration_action"] == "COPY_RENAME"],
        ["original_id", "original_filename", "active_filename", "original_relative_path", "active_target_folder", "rename_reason", "policy_id",
         "approval_reference"])
    write_dicts(mp / "SOURCE_EXCEPTION_REGISTER.csv", NA.source_exception_register(rows, ws.pc.get("source_exception_entries")))
    write_dicts(mp / "CONTROLLED_LOGICAL_NAME_REGISTER.csv", NA.logical_name_register(rows))
    write_dicts(mp / "NAMING_RULE_COVERAGE.csv", NA.rule_coverage(rows))
    env = env_observations(ws)
    dp = (env.get("drive_path") or {})
    prefix = None
    if dp.get("ancestors_top_down"):
        prefix = "G:\\Shared drives\\" + (dp.get("shared_drive_name") or "") + "\\" + "".join(a + "\\" for a in dp["ancestors_top_down"][:-1])
    arch = ws.mc.get("archive_layout", {})
    legacy = f"{ws.label}/{arch.get('archive_root', '99. Archive')}/{arch.get('legacy', '01. Legacy Folder Structure')}"
    pr = portability_rows(plan, ws.label, legacy, ws.spec["master"]["gda_root"], prefix, bool(dp.get("shared_drive_name")))
    write_dicts(mp / "PATH_PORTABILITY_REPORT.csv", pr)
    from .path_portability import PATH_EXCEPTION_COLUMNS, path_exception_register
    write_dicts(mp / "PATH_EXCEPTION_REGISTER.csv", path_exception_register(plan, pr, ws.pc.get("path_exception_policy")), PATH_EXCEPTION_COLUMNS)
    write_json(mp / "PATH_PORTABILITY_SUMMARY.json", pp_summary(pr))
    step_export_review_queue(ws, plan)
    ws.save_plan(plan)
    return plan["meta"]["counts"] | {"plan_version": plan["meta"]["plan_version"], "plan_hash": plan["meta"]["plan_hash"]}


def env_observations(ws: Workspace) -> dict[str, Any]:
    """Read-only connector observations (capabilities, ancestors, drift) recorded for the project, if any."""
    p = ws.d("02_Project_Configuration") / "EXECUTION_ENVIRONMENT_OBSERVATIONS.json"
    return read_json(p) if p.exists() else {}


# ------------------------------------------------------------------------------------------------
def step_validate_plan(ws: Workspace) -> dict[str, Any]:
    from .plan_validator import PlanValidator, render_qa_report
    from .schema_check import validate as jvalidate
    plan = ws.load_plan()
    files = ws.db.query("SELECT * FROM source_files WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%'", [ws.pk])
    folders = ws.db.query("SELECT * FROM source_folders WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%'", [ws.pk])
    arch = ws.mc.get("archive_layout", {}).get("archive_root", "99. Archive")
    res = PlanValidator(plan, files, folders, ws.spec, ws.latest_scan(), load_coverage(ws), ws.label, ws.spec["master"]["gda_root"], arch).run()
    # V24: JSON-Schema conformance of every plan row and every action
    ps = read_json(ws.r("schemas/migration_plan.schema.json"))
    acs = read_json(ws.r("schemas/migration_action.schema.json"))
    errs = []
    for r in plan["plan_rows"]:
        errs += [f"{r['migration_id']}: {e}" for e in jvalidate({k: _cell(v) if isinstance(v, bool) else v for k, v in r.items()}, ps)]
    for a in plan["actions"]:
        errs += [f"{a['action_id']}: {e}" for e in jvalidate(a, acs)]
    res["checks"].append({"check_id": "V24", "check": "JSON-Schema conformance (plan rows + actions)", "status": "PASS" if not errs else "FAIL",
                          "detail": f"{len(plan['plan_rows'])} rows, {len(plan['actions'])} actions, {len(errs)} schema errors" + (f"; first: {errs[0]}" if errs else "")})
    if errs:
        res["fail_count"] += 1
        res["validation_status"] = "PLAN_INVALID"
    # V25: naming consistency — rule / physical name / logical name / profile / action agree; logical names unique
    from collections import Counter as _C
    from .naming_audit import consistency_errors
    nerr = [f"{r['migration_id']}: {e}" for r in plan["plan_rows"] for e in consistency_errors(r)]
    ln = _C((r.get("_naming_audit") or {}).get("controlled_logical_name", "").casefold() for r in plan["plan_rows"]
            if (r.get("_naming_audit") or {}).get("naming_category") in ("B", "C") and r["migration_action"].startswith("COPY"))
    lds = {}
    for r in plan["plan_rows"]:
        na = r.get("_naming_audit") or {}
        if na.get("naming_category") in ("B", "C") and r["migration_action"].startswith("COPY"):
            lds.setdefault(na["controlled_logical_name"].casefold(), set()).add(na["logical_dataset_id"])
    dupl = [k for k, v in lds.items() if len(v) > 1]
    res["checks"].append({"check_id": "V25", "check": "Naming consistency (category/action/physical/logical/profile) + logical-name uniqueness",
                          "status": "PASS" if not nerr and not dupl else "FAIL",
                          "detail": f"{len(nerr)} consistency errors, {len(dupl)} non-unique logical names over {sum(ln.values())} B/C copies"
                                    + (f"; first: {(nerr or dupl)[0]}" if nerr or dupl else "")})
    if nerr or dupl:
        res["fail_count"] += 1
        res["validation_status"] = "PLAN_INVALID"
    # V26: strict legacy archive preservation
    from .archive_integrity import strict_archive_problems
    if (plan["meta"].get("archive_preservation") or {}).get("policy") == "STRICT_LEGACY_ARCHIVE_PRESERVATION":
        probs, n = strict_archive_problems(plan)
        res["checks"].append({"check_id": "V26", "check": "Strict legacy archive preservation (intact top-level moves, no rename/reorganise/dedupe in "
                              "the archive, excluded folder opaque, baseline bound, ARCHIVE_INTEGRITY gates every active operation)",
                              "status": "PASS" if not probs else "FAIL",
                              "detail": f"{n} baseline objects; {len(probs)} problems" + (f"; first: {probs[0]}" if probs else "")})
        if probs:
            res["fail_count"] += 1
            res["validation_status"] = "PLAN_INVALID"
    plan["meta"]["validation_status"] = res["validation_status"]
    ws.save_plan(plan)
    mp = ws.d("05_Migration_Plan")
    from . import readiness as RD
    rd = RD.evaluate(plan, res, ws.pc, env_observations(ws), mcfg=ws.mc)
    write_json(mp / "READINESS_STATUS.json", rd)
    (mp / "MIGRATION_PLAN_QA_REPORT.txt").write_text(render_qa_report(res, plan["meta"]) + "\n" + RD.render(rd), encoding="utf-8")
    write_json(mp / "PLAN_VALIDATION.json", res)
    return {"validation_status": res["validation_status"], "fail": res["fail_count"], "warn": res["warn_count"],
            "readiness": {g["gate"]: g["status"] for g in rd["gates"]}}


def load_validation(ws: Workspace) -> dict[str, Any]:
    p = ws.d("05_Migration_Plan") / "PLAN_VALIDATION.json"
    return read_json(p) if p.exists() else {"validation_status": "NOT_VALIDATED", "checks": [], "fail_count": 0, "warn_count": 0}


# ------------------------------------------------------------------------------------------------
def make_context(ws: Workspace, plan: dict[str, Any] | None = None):
    from .ai_review_importer import ai_decision_rows
    from .report_generator import ReportContext, file_prefix
    plan = plan or ws.load_plan()
    dr = ws.d("05_Migration_Plan") / "DRY_RUN_RESULTS.json"
    tr = ws.r("data/test_results.json")
    prefix, note = file_prefix(ws.pc)
    return ReportContext(plan=plan, validation=load_validation(ws), dry_runs=read_json(dr) if dr.exists() else [], db=ws.db, spec=ws.spec,
                         project_config=ws.pc, migration_config=ws.mc, policy=ws.policy.as_dict(), coverage=load_coverage(ws),
                         scan=ws.latest_scan(), entities=load_entities(ws), ai_rows=ai_decision_rows(ws.db),
                         package_dir=ws.project_dir / ws.mc.get("package_name", f"{ws.pk}_Migration_Planning"), project_dir=ws.project_dir,
                         tests=read_json(tr) if tr.exists() else {}, file_prefix=prefix, prefix_note=note, root_label=ws.label,
                         readiness=read_json(rdp) if (rdp := ws.d("05_Migration_Plan") / "READINESS_STATUS.json").exists() else {})


def step_generate_skeleton(ws: Workspace) -> dict[str, Any]:
    """Local staging ZIP only (master §11 layout). No Drive write."""
    from .folder_generator import StagingBuilder, build_skeleton
    from .report_generator import csv_bytes, handover_tables
    ctx = make_context(ws)
    plan, spec = ctx.plan, ws.spec
    gda = spec["master"]["gda_root"]
    label = "PREVIEW_CANDIDATE" if "NOT approved" in ctx.prefix_note or "candidate" in ctx.prefix_note else "APPROVED_CODE"
    b = StagingBuilder(gda, label)
    counts = build_skeleton(b, plan, spec, f"{ws.label}/{gda}")
    tables = handover_tables(ctx)
    H = "_HANDOVER"
    b.add_file(f"{H}/PROJECT_CONFIG.json", json.dumps(ws.pc, ensure_ascii=False, indent=2).encode("utf-8"), "PROJECT_CONFIG")
    b.add_file(f"{H}/MASTER_SPEC.json", ws.r(f"{ws.mc['standards_dir']}/MASTER_SPEC.json").read_bytes(), "MASTER_SPEC")
    for name, (hdr, rows) in tables.items():
        if name == "FILE_NAMING_VALIDATION.csv":
            continue
        b.add_file(f"{H}/{name}", csv_bytes(hdr, rows), f"HANDOVER:{name}")
    issues = ctx.entities.get("issues", [])
    req = [i for i in issues if i.get("severity") in ("BLOCKER", "HIGH")]
    unresolved = sorted({u["unresolved_tokens"] for u in plan["skeleton_unresolved"]})
    lines = ["INPUT_REQUIRED – information needed before dynamic folders/registers can be instantiated", "=" * 72, ""]
    lines += [f"- [{i['severity']}] {i['input_field']} ({i['scope_uid']}): {i['required_action']}" for i in req]
    lines += ["", f"Unresolved token groups blocking {len(plan['skeleton_unresolved'])} dynamic folder templates:"] + [f"- {u}" for u in unresolved]
    lines += ["", "Nothing was invented: unresolved scopes are NOT represented by placeholder folders in this package."]
    b.add_file(f"{H}/INPUT_REQUIRED.txt", ("\n".join(lines) + "\n").encode("utf-8"), "INPUT_REQUIRED")
    static_manifest = sum(1 for f in spec["folders"] if f["is_static"])
    gda_dirs = sum(1 for d in b.dirs if d.startswith(gda + "/") or d == gda)
    m_planned = sum(1 for e in plan["catalog_plan"] if e["class"] == "M" and e["status"].startswith("PLANNED"))
    m_total = sum(1 for e in plan["catalog_plan"] if e["class"] == "M")
    tpl = sum(1 for f in b.files if f.startswith(f"{H}/TEMPLATES/"))
    qa = ["QA_REPORT – staging package structure (PASS_STRUCTURE is not PASS_SCIENTIFIC_VALIDATION)", "=" * 72,
          f"Generated: {utc_now()}   Package status: {label}   Mode: MIGRATION_PLAN (local only, no Drive write)", "",
          "check | expected | observed | status | limitation",
          f"Fixed GDA roots 0-9 | 10 | {sum(1 for d in b.dirs if d.count('/') == 1 and d.startswith(gda + '/'))} | "
          f"{'PASS' if sum(1 for d in b.dirs if d.count('/') == 1 and d.startswith(gda + '/')) == 10 else 'FAIL'} | ",
          f"Static manifest folders | {static_manifest} | {sum(1 for t in plan['target_folders'] if t['origin'] == 'MASTER_STATIC')} planned | INFO | static set includes token-free paths only",
          f"GDA folders in ZIP (static+resolved dynamic) | n/a | {gda_dirs} | INFO | dynamic templates with unresolved tokens are omitted ({len(plan['skeleton_unresolved'])})",
          f"Mandatory (M) registers instantiated | {m_total} | {m_planned} | {'PASS' if m_planned == m_total else 'PARTIAL'} | remainder blocked by unresolved/unapproved tokens",
          f"Schema templates (one per catalog ID) | {len(spec['catalog'])} | {tpl} | {'PASS' if tpl == len(spec['catalog']) else 'FAIL'} | ",
          "Scripts / executables in ZIP | 0 | verified after write (STAGING_ZIP_VERIFICATION.json) | see file | ",
          "TREE.txt equals actual ZIP entries | equal | verified after write | see file | ",
          "Literal placeholders in entry names | 0 | rejected at insertion | PASS | ", "",
          "Acceptance tests A01-A35: see COMPLIANCE_MATRIX.csv (most NOT_RUN in planning mode; no release assertion).",
          f"Input issues: {len(issues)} (BLOCKER/HIGH: {len(req)}) – see INPUT_ISSUES.csv / INPUT_REQUIRED.txt."]
    b.add_file(f"{H}/QA_REPORT.txt", ("\n".join(qa) + "\n").encode("utf-8"), "QA_REPORT")
    readme = ["README_HANDOVER", "=" * 72, f"Package: {ctx.file_prefix}_GDA_Ready_Package ({label})", "",
              "Unzip anywhere; the folder '1. Geological Data Acquisition' is the canonical GDA root and _HANDOVER holds the control records.",
              f"Project scope: {ctx.file_prefix}; area mode {plan['meta']['area_model']['area_mode']} "
              "(approved whole-area scope; '[AREA_FOLDER]' resolves to the configured whole-area folder only where the master requires it).",
              "Register ownership: see owner column of MASTER_SPEC.json catalog / ACTIVITY_WORKFLOW_MAPPING.csv.",
              "Empty folders are intentional standard storage homes (explicit ZIP directory entries, no .keep files).",
              "Registers are header-only (exact master schema); no rows were fabricated.",
              "Unresolved data: INPUT_REQUIRED.txt and INPUT_ISSUES.csv. Candidate (unapproved) values are labelled as such.",
              "This package contains no scripts, executables or dependency files.",
              "PRODUCTION_EXECUTION = NOT_AUTHORIZED. This package does not change Google Drive."]
    b.add_file(f"{H}/README_HANDOVER.txt", ("\n".join(readme) + "\n").encode("utf-8"), "README_HANDOVER")
    # FILE_NAMING_VALIDATION: source rows + one row per generated ZIP file + self row; TREE.txt last.
    hdr, src_rows = tables["FILE_NAMING_VALIDATION.csv"]
    fnv_name, tree_name = f"{H}/FILE_NAMING_VALIDATION.csv", f"{H}/TREE.txt"
    final_entries = sorted(b.entry_names() + [fnv_name, tree_name])
    tree_bytes = ("\n".join(final_entries) + "\n").encode("utf-8")
    gen_rows = []
    ix = {h: i for i, h in enumerate(hdr)}
    now = utc_now()

    def grow(path: str, data: bytes | None) -> list[Any]:
        row = [""] * len(hdr)
        vals = {"validation_id": stable_id("NVG", path), "record_kind": "GENERATED_ZIP_FILE", "relative_path": path, "original_name": "",
                "actual_filename": path.rsplit("/", 1)[-1], "controlled_filename": path.rsplit("/", 1)[-1], "rule_id": "GENERATED_FIXED_OR_CATALOG",
                "actual_format": path.rsplit(".", 1)[-1], "token_check": "PASS", "date_check": "N/A", "format_check": "PASS", "path_check": "PASS",
                "collision_check": "PASS", "hash_status": "SELF_REFERENTIAL" if data is None else "COMPUTED",
                "sha256": "" if data is None else hashlib.sha256(data).hexdigest(), "disposition": "GENERATED", "reason": "local staging package",
                "checked_at": now}
        for k, v in vals.items():
            row[ix[k]] = v
        return row
    for f in sorted(b.files):
        gen_rows.append(grow(f, b.files[f]))
    gen_rows.append(grow(tree_name, tree_bytes))
    gen_rows.append(grow(fnv_name, None))
    b.add_file(fnv_name, csv_bytes(hdr, src_rows + gen_rows), "HANDOVER:FILE_NAMING_VALIDATION.csv")
    b.add_file(tree_name, tree_bytes, "TREE")
    ts = ws.d("04_Target_Structure")
    zp = ts / f"{ctx.file_prefix}_GDA_Ready_Package_{label}.zip"
    ver = b.write_zip(zp)
    ver["tree_matches_entries"] = sorted(__import__("zipfile").ZipFile(zp).namelist()) == final_entries
    ver.update(counts)
    ver["label"] = label
    ver["zip"] = zp.name                      # relative name only (no local user paths in outputs)
    write_json(ts / "STAGING_ZIP_VERIFICATION.json", ver)
    write_dicts(ts / "STAGING_BUILD_LOG.csv", b.log)
    (ts / "TARGET_TREE.txt").write_text(__import__("src.report_generator", fromlist=["x"]).render_target_tree(plan["target_folders"], plan["catalog_plan"]),
                                        encoding="utf-8")
    return {k: ver[k] for k in ("status", "entries", "files", "folders", "crc_ok", "tree_matches_entries")} | counts | {"zip": zp.name}


# ------------------------------------------------------------------------------------------------
def step_dry_run(ws: Workspace, show_progress: bool = True) -> dict[str, Any]:
    from .migration_validator import render_dry_run_report, run_dry_run, write_future_outputs
    from .progress import NullProgress, TerminalProgress
    plan = ws.load_plan()
    src = ws.pc["source"]
    results = []
    for grant in (False, True):
        prog = TerminalProgress() if show_progress else NullProgress()
        r = run_dry_run(plan, ws.db, ws.pk, src["source_root_id"], src.get("source_root_name_observed") or ws.label, ws.spec, grant, progress=prog)
        r.pop("_db", None)
        r.pop("_mock", None)
        results.append(json.loads(json.dumps(r, default=str)))
    mp = ws.d("05_Migration_Plan")
    if plan.get("archive_baseline"):
        b = next((r for r in results if r["pass"].startswith("B_")), None)
        if b is not None:
            write_archive_preservation(ws, plan, b.get("archive_post_rows") or [], b.get("archive_integrity_result"))
    for r in results:
        r.pop("archive_post_rows", None)
    (mp / "DRY_RUN_REPORT.txt").write_text(render_dry_run_report(results, plan["meta"]), encoding="utf-8")
    write_json(mp / "DRY_RUN_RESULTS.json", results)
    write_future_outputs(ws.d("07_Execution"), None, "NOT_EXECUTED", plan["plan_rows"])
    return {r["pass"]: {"status": r["status"], "done": r["done"], "total": r["actions_total"],
                        "audit": (r.get("audit") or {}).get("count_reconciliation")} for r in results}


# ------------------------------------------------------------------------------------------------
def step_create_approved_snapshot(ws: Workspace, approved_by: str, approval_ref: str, plan_hash: str, migration_date: str,
                                  cleared_blockers: list[str], out: Path | None = None) -> dict[str, Any]:
    """USER-INVOKED ONLY (never run by the planning workflow)."""
    from .plan_validator import create_approved_snapshot
    plan = ws.load_plan()
    if plan_hash != plan["meta"]["plan_hash"]:
        raise NotAuthorized("Supplied plan hash does not match the current validated plan.")
    out = out or ws.d("06_Review_and_Approval") / f"APPROVED_SNAPSHOT_{plan['meta']['plan_version']}.json"
    snap = create_approved_snapshot(plan, approved_by, approval_ref, out, set(cleared_blockers), migration_date)
    return {"snapshot": str(out), "snapshot_hash": snap["plan_hash"], "actions_included": len(snap["actions"]),
            "actions_total": len(plan["actions"])}


STAGE_LIMIT = {"archive": "S3_ARCHIVE_VERIFY", "create-folders": "S5_REGISTER_CREATE", "execute": "S7_POST_VERIFY", "resume": "S7_POST_VERIFY"}
STAGES = ["S0_PRECHECK", "S1_ARCHIVE_CREATE", "S2_ARCHIVE_MOVE", "S3_ARCHIVE_VERIFY", "S4_FOLDER_CREATE", "S5_REGISTER_CREATE", "S6_COPY", "S7_POST_VERIFY"]


def _authorize(policy_path: Path, snapshot: Path | None, plan_hash: str | None, modes: tuple[str, ...]):
    from .policy import ExecutionPolicy, load_guard
    pol = ExecutionPolicy.load(policy_path)
    if pol.mode not in modes or not pol.allow_production_write:
        raise NotAuthorized(f"PRODUCTION_EXECUTION = NOT_AUTHORIZED (policy mode={pol.mode}, allow_production_write={pol.allow_production_write}). "
                            "A separately approved execution policy is required.")
    if not snapshot or not Path(snapshot).exists():
        raise NotAuthorized("An approved immutable plan snapshot (--snapshot) is required.")
    if not plan_hash:
        raise NotAuthorized("The operator must supply the approved plan hash (--plan-hash).")
    guard = load_guard(policy_path, Path(snapshot), plan_hash)
    guard.approved_plan.verify(plan_hash)
    return guard


def step_execute(ws: Workspace, command: str, policy_path: Path, snapshot: Path | None, plan_hash: str | None,
                 credentials: Path | None, run_id: str | None, clear_holds: list[str] | None = None,
                 reviewer_ref: str | None = None, clear_reason: str | None = None, token: Path | None = None) -> dict[str, Any]:
    from .folder_generator import register_bytes
    from .migration_executor import MigrationExecutor
    from .migration_validator import write_future_outputs
    from .progress import TerminalProgress
    guard = _authorize(policy_path, snapshot, plan_hash, ("APPROVED_EXECUTION",))
    if not credentials or not Path(credentials).exists():
        raise NotAuthorized("Credentials for the approved executing identity are required (--credentials).")
    client = drive_client_for(ws, Path(credentials), token, guard=guard)
    if getattr(client, "auth_method", "") == "OAUTH_DESKTOP_APP" or (ws.mc.get("executor_identity") or {}).get("account_sha256"):
        pre = access_checks(ws, client)              # capability preflight with the executing token itself (read-only calls)
        if pre["overall"] != "PASS":
            raise NotAuthorized("Executing identity capability preflight FAILED: "
                                + "; ".join(f"{c['object']}.{c['capability']}={c['value']}" for c in pre["checks"] if c["status"] != "PASS"))
    if ws.pc.get("config_sha256"):
        from .project_list import revalidate_before_execution
        live = client.get(ws.root_id)
        probs = revalidate_before_execution(ws.pc_path, ws.pc["config_sha256"], live)
        if probs:
            raise NotAuthorized("Pre-execution configuration revalidation failed: " + "; ".join(probs))
    snap = guard.approved_plan.data
    limit = STAGES.index(STAGE_LIMIT[command])
    snap = {**snap, "actions": [a for a in snap["actions"] if STAGES.index(a["stage"]) <= limit]}
    if command == "resume" and not run_id:
        raise NotAuthorized("resume requires --run-id of the interrupted run.")
    run_id = run_id or f"RUN-{snap['plan_version']}-{utc_now().replace(':', '').replace('-', '')[:15]}"
    if clear_holds:
        if command != "resume":
            raise NotAuthorized("--clear-hold is only accepted together with resume.")
        from .checkpoint_manager import CheckpointManager
        for aid in clear_holds:
            CheckpointManager(ws.db, run_id).clear_hold(aid, reviewer_ref or "", clear_reason or "")
    cat = {e["catalog_id"]: e for e in ws.spec["catalog"]}
    tdir = ws.d("07_Execution") / "_register_templates"
    tdir.mkdir(exist_ok=True)

    def tpl(cid: str) -> Path:
        p = tdir / f"{cid}.{cat[cid]['format']}"
        if not p.exists():
            p.write_bytes(register_bytes(cat[cid]))
        return p
    rep = MigrationExecutor(ws.db, client, snap, run_id, guard=guard, template_resolver=tpl, progress=TerminalProgress()).run()
    write_future_outputs(ws.d("07_Execution"), ws.db, f"EXECUTED:{run_id}", ws.load_plan()["plan_rows"])
    return {"run_id": run_id, "status": rep.status, "done": len(rep.done), "reused": len(rep.reused), "held": rep.held[:5], "failed": rep.failed[:5]}


def step_rollback(ws: Workspace, policy_path: Path, snapshot: Path | None, plan_hash: str | None, credentials: Path | None,
                  quarantine_parent_id: str | None, rollback_snapshot: Path | None, token: Path | None = None) -> dict[str, Any]:
    """Two-phase: without --rollback-snapshot it only BUILDS the rollback plan (read-only);
    executing it requires a ROLLBACK policy + approved snapshot + hash."""
    from .rollback_manager import RollbackExecutor, build_rollback_plan
    if rollback_snapshot is None:
        if not snapshot or not Path(snapshot).exists():
            raise NotAuthorized("Rollback planning needs the approved snapshot that was executed (--snapshot).")
        if not quarantine_parent_id:
            raise NotAuthorized("--quarantine-parent-id is required (rollback never deletes; objects are quarantined).")
        rb = build_rollback_plan(ws.db, read_json(Path(snapshot)), quarantine_parent_id, f"ROLLBACK-{utc_now()[:10]}")
        out = ws.d("07_Execution") / "ROLLBACK_PROPOSAL.json"
        write_json(out, rb)
        return {"status": "ROLLBACK_PLAN_BUILT_NOT_EXECUTED", "file": str(out), "actions": len(rb.get("actions", []))}
    guard = _authorize(policy_path, rollback_snapshot, plan_hash, ("ROLLBACK",))
    client = drive_client_for(ws, Path(credentials) if credentials else None, token, guard=guard)
    res = RollbackExecutor(client, guard.approved_plan.data).run()
    write_dicts(ws.d("07_Execution") / "ROLLBACK_LOG.csv", res)
    return {"status": "ROLLBACK_RUN", "records": len(res)}


REQUIRED_CAPS = {"source_root": ("canListChildren", "canAddChildren", "canMoveChildrenWithinDrive"),
                 "archive_folder": ("canListChildren", "canMoveItemWithinDrive"),
                 "archive_file": ("canCopy", "canMoveItemWithinDrive")}


def access_checks(ws: Workspace, client: Any) -> dict[str, Any]:
    """Read-only capability verification of the authenticated identity on the shared drive, the source root and every object
    the archive stage moves. Each capability is read from Drive (files.get / drives.get with Shared Drive parameters); a role
    claim alone never produces PASS."""
    from .common import FOLDER_MIME
    drive_id = ((ws.pc.get("source") or {}).get("shared_drive_id")) or ""
    checks: list[dict[str, Any]] = []
    out: dict[str, Any] = {"checked_at": utc_now(), "auth_method": getattr(client, "auth_method", ""),
                           "identity": {k: v for k, v in (getattr(client, "identity", None) or {}).items()}, "shared_drive": {}, "checks": checks}
    try:
        d = client.get_drive(drive_id) if drive_id else {}
        out["shared_drive"] = {"id": d.get("id"), "capabilities": d.get("capabilities") or {}, "restrictions": d.get("restrictions") or {}}
    except Exception as e:  # noqa: BLE001 - recorded, not fatal: object-level capabilities decide
        out["shared_drive"] = {"id": drive_id, "error": str(e)[:200]}

    def add(obj: str, oid: str, cap: str, value: Any) -> None:
        checks.append({"object": obj, "id": oid, "capability": cap, "value": value,
                       "status": "PASS" if value is True else ("FAIL" if value is False else "NOT_REPORTED")})
    r = client.get_capabilities(ws.root_id)
    add("source_root", ws.root_id, "driveId", r.get("driveId") == drive_id if drive_id else None)
    for cap in REQUIRED_CAPS["source_root"]:
        add("source_root", ws.root_id, cap, (r.get("capabilities") or {}).get(cap))
    plan = ws.load_plan() if ws.state_path.exists() else {"actions": []}
    moved = [a["source_id"] for a in plan["actions"] if a.get("operation") == "move_file" and a.get("stage", "").startswith("S2")]
    for oid in moved:
        o = client.get_capabilities(oid)
        kind = "archive_folder" if o.get("mimeType") == FOLDER_MIME else "archive_file"
        add(kind, oid, "driveId", o.get("driveId") == drive_id if drive_id else None)
        for cap in REQUIRED_CAPS[kind]:
            add(kind, oid, cap, (o.get("capabilities") or {}).get(cap))
    out["archive_objects"] = len(moved)
    out["overall"] = "PASS" if checks and all(c["status"] == "PASS" for c in checks) else "FAIL"
    return out


def step_auth(ws: Workspace, client_secrets: Path, token: Path, access: str = "readonly", policy_path: Path | None = None,
              snapshot: Path | None = None, plan_hash: str | None = None) -> dict[str, Any]:
    """Browser-based OAuth consent (Desktop app). The read-only token is obtained for verification and scanning; the write
    token only inside the final approval (approved execution policy + snapshot + plan hash). The account is verified with
    about.get against the approved executing identity; a token of any other account is discarded. No secret is printed."""
    from .drive_client import IdentityMismatch, oauth_authorize, verify_identity
    write = access == "write"
    if write:
        _authorize(policy_path or ROOT / "config" / "execution_policy.json", snapshot, plan_hash, ("APPROVED_EXECUTION", "ROLLBACK"))
    cs = _secret_file(client_secrets, "--client-secrets")
    tok = _secret_file(token, "--token", must_exist=False)
    if tok == cs:
        raise NotAuthorized("--token must be a different file from the OAuth client file.")
    oauth_authorize(cs, tok, write)
    from .drive_client import GoogleDriveApiClient
    client = _write_probe_client(cs, tok) if write else GoogleDriveApiClient(cs, token_path=tok)
    try:
        ident = verify_identity(client, ws.mc.get("executor_identity"))
    except IdentityMismatch as e:
        tok.unlink(missing_ok=True)                 # never keep a token of a non-approved account
        raise NotAuthorized(str(e) + " The token file was removed.") from e
    return {"status": "AUTHORIZED", "access": "WRITE" if write else "READ_ONLY", "token_file": str(tok), "identity_match": True,
            "account_domain": ident["account_domain"], "account_sha256_prefix": ident["account_sha256"][:12],
            "note": "Secrets are not displayed. Token stored outside the repository."}


def _write_probe_client(cs: Path, tok: Path) -> Any:
    """A client built on the write token for read-only identity/capability calls (no guard: mutations stay blocked)."""
    from .drive_client import GoogleDriveApiClient, load_oauth_token
    from googleapiclient.discovery import build
    from .drive_client import RetryPolicy
    c = GoogleDriveApiClient.__new__(GoogleDriveApiClient)
    c.guard, c.retry, c.auth_method = None, RetryPolicy(), "OAUTH_DESKTOP_APP"
    c.service = build("drive", "v3", credentials=load_oauth_token(tok, GoogleDriveApiClient.WRITE_SCOPE), cache_discovery=False)
    return c


def step_verify_access(ws: Workspace, credentials: Path, token: Path | None = None) -> dict[str, Any]:
    """§4 read-only verification of the executing identity: account (about.get), shared drive, source root and the archive
    objects. Writes 02_Project_Configuration/EXECUTOR_ACCESS_VERIFICATION.json and records the result in the execution
    environment observations. Nothing is written to Drive."""
    client = drive_client_for(ws, Path(credentials), token, require_identity=True)
    res = access_checks(ws, client)
    res["token_scope"] = "drive.readonly" if token else "service_account(drive.readonly)"
    res["note"] = ("Capabilities read under the read-only token; the write-scoped token is re-checked by the same preflight "
                   "immediately before execution. A role claim (e.g. Content manager) is never treated as PASS.")
    p = ws.d("02_Project_Configuration")
    write_json(p / "EXECUTOR_ACCESS_VERIFICATION.json", res)
    envp = p / "EXECUTION_ENVIRONMENT_OBSERVATIONS.json"
    env = read_json(envp) if envp.exists() else {}
    env["executor_identity_configured"] = res["overall"] == "PASS"
    env["executor_identity_note"] = (f"{res['auth_method']} executing identity verified by about.get (sha256 match); capability checks "
                                     f"{res['overall']} at {res['checked_at']} (EXECUTOR_ACCESS_VERIFICATION.json)")
    env["executor_access_verification"] = {"checked_at": res["checked_at"], "overall": res["overall"], "auth_method": res["auth_method"],
                                           "checks_failed": [f"{c['object']}:{c['capability']}={c['value']}" for c in res["checks"]
                                                             if c["status"] != "PASS"][:50]}
    write_json(envp, env)
    fails = [c for c in res["checks"] if c["status"] != "PASS"]
    return {"status": res["overall"], "identity_match": True, "checks": len(res["checks"]), "failed": len(fails),
            "failed_detail": [f"{c['object']} {c['id']}: {c['capability']}={c['value']}" for c in fails][:20],
            "file": str(p / "EXECUTOR_ACCESS_VERIFICATION.json")}


def step_audit(ws: Workspace) -> dict[str, Any]:
    """Post-migration audit. Before any approved execution there is nothing to audit: the step
    records NOT_EXECUTED and re-checks that no execution checkpoint exists (read-only)."""
    runs = ws.db.query("SELECT COUNT(*) n FROM checkpoints")[0]["n"] if "checkpoints" in ws.db.tables() else 0
    out = ws.d("08_Final_Audit")
    status = "NOT_EXECUTED_NOTHING_TO_AUDIT" if runs == 0 else "EXECUTION_RECORDS_PRESENT_RUN_POST_SCAN"
    write_json(out / "POST_MIGRATION_AUDIT_STATUS.json", {"status": status, "checkpoint_rows": runs, "generated_at": utc_now(),
                                                          "note": "After approved execution: run `scan` against the live source with a new scan id, "
                                                                  "then `audit` compares copy_id_mapping, archive moves and counts."})
    return {"status": status, "checkpoint_rows": runs}


# ================================================================================================
def step_manifest(ws: Workspace, out_dir: Path | None = None) -> dict[str, Any]:
    """File / folder / post-migration manifests from the current plan (local files only; no Drive access)."""
    from .manifest import write_manifests
    from .report_generator import file_prefix
    plan = ws.load_plan()
    n_files = ws.db.scalar("SELECT COUNT(*) FROM source_files WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%'", [ws.pk])
    out = out_dir or ws.d("09_Manifest")
    s = write_manifests(out, plan, ws.db, ws.pk, ws.label, file_prefix(ws.pc)[0], n_files, (ws.pc.get("source") or {}).get("gda_branch_id"),
                        version=ws.mc.get("artifact_version", "v01"))
    return {"dir": out.name, "plan_version": s["plan_version"], "files": s["files"]["rows"], "folders": s["folders"],
            "post_migration_rows": s["post_migration"]["rows"], "executed_rows": s["post_migration"]["executed_rows"],
            "reconciliation": s["reconciliation"]["status"]}


def step_report(ws: Workspace) -> dict[str, Any]:
    from . import report_generator as rg
    ctx = make_context(ws)
    plan = ctx.plan
    pkg = ctx.package_dir
    if pkg.exists():
        # remove every previous output file; an empty folder held open by another process (Windows Explorer) is reused
        for p in sorted(pkg.rglob("*"), key=lambda x: -len(x.parts)):
            if p.is_file():
                p.unlink()
            else:
                try:
                    p.rmdir()
                except OSError:
                    pass
        assert not any(p.is_file() for p in pkg.rglob("*")), "previous package files could not be removed"
    sub = {k: pkg / k for k in ("01_Executive_Review", "02_Source_Inventory", "03_Project_Configuration", "04_Target_Structure",
                                "05_Deterministic_Rules", "06_Migration_Mapping", "07_Exceptions_and_QAQC", "08_Execution_Preparation",
                                "09_Local_Staging")}
    for p in sub.values():
        p.mkdir(parents=True, exist_ok=True)
    P = ctx.file_prefix
    V = ws.mc.get("artifact_version", "v01")          # one artifact version for every deliverable of this snapshot
    tables = rg.handover_tables(ctx)
    # 01 executive
    wb_counts = rg.write_workbook(sub["01_Executive_Review"] / f"{P}_MIGRATION_MASTER_PLAN_{V}.xlsx", ctx, tables)
    dc = rg.dashboard_counts(ctx, wb_counts)
    rg.write_dashboard(sub["01_Executive_Review"] / f"{P}_MIGRATION_DASHBOARD_{V}.html", ctx, dc)
    from .summaries import summary_en, summary_mn
    (sub["01_Executive_Review"] / f"{P}_MIGRATION_SUMMARY_{V}.md").write_text(summary_en(ctx, dc), encoding="utf-8")
    (sub["01_Executive_Review"] / f"{P}_EXECUTIVE_SUMMARY_MN_{V}.md").write_text(summary_mn(ctx, dc), encoding="utf-8")
    from .summaries import reconcile as report_counts
    rec = {"plan_version": ctx.plan["meta"]["plan_version"], "plan_hash": ctx.plan["meta"]["plan_hash"], "artifact_version": V,
           "generated_at": utc_now(), **report_counts(ctx.plan, ctx.project_config)}
    write_json(sub["01_Executive_Review"] / "REPORT_RECONCILIATION.json", rec)
    write_json(ws.d("05_Migration_Plan") / "REPORT_RECONCILIATION.json", rec)
    inv, cfgd, ts, mp, cls, rv = (ws.d(x) for x in ("01_Inventory", "02_Project_Configuration", "04_Target_Structure", "05_Migration_Plan",
                                                     "03_Classification", "06_Review_and_Approval"))
    # 02 inventory
    for n in ("SOURCE_FOLDER_INVENTORY.csv", "SOURCE_FILE_INVENTORY.csv", "SOURCE_TREE.txt", "EXCLUSION_REGISTER.csv"):
        rg.copy_file(inv / n, sub["02_Source_Inventory"] / n)
    (sub["02_Source_Inventory"] / "SOURCE_COVERAGE_REPORT.txt").write_text(rg.coverage_report(ctx), encoding="utf-8")
    # 03 config
    rg.copy_file(ws.pc_path, sub["03_Project_Configuration"] / "PROJECT_CONFIG.json")
    rg.copy_file(ws.r(f"{ws.mc['standards_dir']}/MASTER_SPEC.json"), sub["03_Project_Configuration"] / "MASTER_SPEC.json")
    for n in ("AREA_REGISTER.csv", "ENTITY_ID_REGISTER.csv", "ENTITY_ID_CROSSWALK.csv", "INPUT_ISSUES.csv"):
        rg.copy_file(cfgd / n, sub["03_Project_Configuration"] / n)
    # 04 target
    for n in ("TARGET_TREE.txt", "TARGET_FOLDER_MANIFEST.csv", "TARGET_FILE_CATALOG.csv", "FOLDER_CREATE_PLAN.csv", "MANDATORY_FILE_CREATE_PLAN.csv"):
        rg.copy_file(ts / n, sub["04_Target_Structure"] / n)
    # 05 rules
    rules = {"generic": read_json(ws.r(ws.mc["generic_classification_rules"])), "project": read_json(ws.r(ws.mc["project_classification_rules"]))}
    write_json(sub["05_Deterministic_Rules"] / "CLASSIFICATION_RULES.json", rules)
    rg.copy_file(ws.r(f"{ws.mc['standards_dir']}/naming_rules.json"), sub["05_Deterministic_Rules"] / "NAMING_RULES.json")
    rg.copy_file(ws.r(f"{ws.mc['standards_dir']}/bundle_rules.json"), sub["05_Deterministic_Rules"] / "BUNDLE_RULES.json")
    rg.copy_file(ws.exclusion_path, sub["05_Deterministic_Rules"] / "EXCLUSION_RULES.json")
    rg.copy_file(ws.r("config/execution_policy.json"), sub["05_Deterministic_Rules"] / "EXECUTION_POLICY.json")
    rg.copy_file(ws.r("schemas/migration_plan.schema.json"), sub["05_Deterministic_Rules"] / "MIGRATION_PLAN_SCHEMA.json")
    rg.copy_file(ws.r("schemas/migration_action.schema.json"), sub["05_Deterministic_Rules"] / "MIGRATION_ACTION_SCHEMA.json")
    pcfg = ws.pc
    write_json(sub["05_Deterministic_Rules"] / "RULE_CANDIDATES.json", {
        "_comment": "Every rule / naming family / token proposal / policy used by this plan with its approval status. Nothing here is approved "
                    "unless approval_status == APPROVED.",
        "config_version": pcfg.get("config_version"), "project_classification_rules": rules["project"],
        "naming_families": pcfg.get("naming_families") or [], "naming_allocation_policy": pcfg.get("naming_allocation_policy"),
        "duplicate_resolution": pcfg.get("duplicate_resolution"), "token_assignments": pcfg.get("token_assignments") or [],
        "path_component_aliases": pcfg.get("path_component_aliases") or [], "name_overrides": pcfg.get("name_overrides") or [],
        "archive_decisions": pcfg.get("archive_decisions") or {}, "naming_adapters": pcfg.get("naming_adapters") or []})
    write_dicts(sub["05_Deterministic_Rules"] / "RULE_COVERAGE_REPORT.csv", plan["coverage"])
    # 06 mapping
    rg.copy_file(mp / "FILE_MIGRATION_PLAN.csv", sub["06_Migration_Mapping"] / "FILE_MIGRATION_PLAN.csv")
    rg.copy_file(mp / "MIGRATION_ACTIONS.jsonl", sub["06_Migration_Mapping"] / "MIGRATION_ACTIONS.jsonl")
    for n in ("FOLDER_MAPPING.csv", "FILE_RENAME_PLAN.csv", "FILE_NAMING_RULES.csv", "FILE_NAMING_VALIDATION.csv", "FILE_BUNDLE_MANIFEST.csv",
              "CROSS_DOMAIN_ROUTING.csv", "SOURCE_TRACEABILITY.csv"):
        hdr, rows = tables[n]
        (sub["06_Migration_Mapping"] / n).write_bytes(rg.csv_bytes(hdr, rows))
    for n in ("FILE_NAMING_AUDIT.csv", "SOURCE_EXCEPTION_REGISTER.csv", "CONTROLLED_LOGICAL_NAME_REGISTER.csv", "NAMING_RULE_COVERAGE.csv"):
        rg.copy_file(mp / n, sub["06_Migration_Mapping"] / n)
    man = step_manifest(ws)
    for p in sorted(ws.d("09_Manifest").glob("*")):
        if p.is_file():
            rg.copy_file(p, sub["06_Migration_Mapping"] / "MANIFEST" / p.name)
    # 07 exceptions
    ex = sub["07_Exceptions_and_QAQC"]
    rg.copy_file(cls / "AI_REVIEW_QUEUE.csv", ex / "AI_REVIEW_QUEUE.csv")
    write_dicts(ex / "AI_CLASSIFICATION_DECISIONS.csv", ctx.ai_rows)
    rg.copy_file(mp / "NEEDS_REVIEW.csv", ex / "NEEDS_REVIEW.csv")
    rg.copy_file(mp / "DUPLICATE_CANDIDATES.csv", ex / "DUPLICATE_CANDIDATES.csv")
    for n in ("NAMING_CONFLICTS.csv", "COMPLIANCE_MATRIX.csv"):
        hdr, rows = tables[n]
        (ex / n).write_bytes(rg.csv_bytes(hdr, rows))
    rg.copy_file(ws.r(f"{ws.mc['standards_dir']}/MASTER_PARSE_REPORT.txt"), ex / "MASTER_PARSE_REPORT.txt")
    rg.copy_file(mp / "MIGRATION_PLAN_QA_REPORT.txt", ex / "MIGRATION_PLAN_QA_REPORT.txt")
    for n in ("PATH_PORTABILITY_REPORT.csv", "PATH_PORTABILITY_SUMMARY.json", "READINESS_STATUS.json"):
        if (mp / n).exists():
            rg.copy_file(mp / n, ex / n)
    if (mp / "DRY_RUN_REPORT.txt").exists():
        rg.copy_file(mp / "DRY_RUN_REPORT.txt", ex / "DRY_RUN_REPORT.txt")
    if ws.r("docs/TEST_REPORT.md").exists():
        rg.copy_file(ws.r("docs/TEST_REPORT.md"), ex / "AUTOMATED_TEST_REPORT.md")
    if ws.r("DEVELOPMENT_STATUS.md").exists() and ws.project_dir.is_relative_to(ws.root):
        rg.copy_file(ws.r("DEVELOPMENT_STATUS.md"), sub["01_Executive_Review"] / "DEVELOPMENT_STATUS.md")
    # 08 execution prep
    ep = sub["08_Execution_Preparation"]
    rg.copy_file(mp / "ARCHIVE_PLAN.csv", ep / "ARCHIVE_PLAN.csv")
    rg.copy_file(mp / "EXECUTION_BATCH_PLAN.csv", ep / "EXECUTION_BATCH_PLAN.csv")
    rg.copy_file(mp / "STORAGE_ESTIMATION.csv", ep / "STORAGE_ESTIMATION.csv")
    rg.copy_file(mp / "ROLLBACK_PLAN.csv", ep / "ROLLBACK_PLAN.csv")
    rg.copy_file(rv / "APPROVAL_REGISTER.csv", ep / "APPROVAL_REGISTER.csv")
    rg.copy_file(mp / "MIGRATION_PLAN_HASH.json", ep / "MIGRATION_PLAN_HASH.json")
    # owner decision register v02 (grouped by root cause) + plan change report vs the previous plan
    from . import decision_register as DR, plan_change as PCH
    from .common import read_csv
    ev_p = cfgd / "REVIEW_RESOLUTION_EVIDENCE.csv"
    pps = read_json(mp / "PATH_PORTABILITY_SUMMARY.json") if (mp / "PATH_PORTABILITY_SUMMARY.json").exists() else {}
    rd = read_json(mp / "READINESS_STATUS.json") if (mp / "READINESS_STATUS.json").exists() else {"gates": []}
    gov = ws.spec.get("governance") or {}
    v12 = None
    if gov.get("present") and (ws.mc.get("edms_governance") or {}).get("enabled"):
        ov = (ws.mc.get("master_variants_observed") or [{}])[0]
        v12 = {"master_version": ws.spec["master"].get("master_version"), "master_sha256": ws.mc.get("master_sha256"),
               "master_url": ws.mc.get("master_drive_url"), "known_defects": ws.mc.get("master_known_defects") or [],
               "other_variant": f"({ov.get('url')}, sha256 {str(ov.get('sha256', ''))[:16]}…)" if ov else "",
               "roles": len(gov.get("roles") or []), "interfaces": len(gov.get("interfaces") or []),
               "open_decisions": [d.get("decision_id") for d in gov.get("open_decisions") or []]}
    decisions = DR.build(plan, ws.pc, pps, rd, env_observations(ws), read_csv(ev_p) if ev_p.exists() else [], v12)
    dr_name = f"{P}_OWNER_DECISION_REGISTER_v02.xlsx"
    DR.write_xlsx(rv / dr_name, decisions, {"plan_version": plan["meta"]["plan_version"], "plan_hash": plan["meta"]["plan_hash"],
                                            "config_version": ws.pc.get("config_version"), "decisions": len(decisions),
                                            "production_execution": "NOT_AUTHORIZED"})
    write_dicts(rv / "OWNER_DECISION_REGISTER_v02.csv", decisions, DR.COLUMNS + DR.EXTRA)
    rg.copy_file(rv / dr_name, sub["01_Executive_Review"] / dr_name)
    rg.copy_file(rv / dr_name, ep / dr_name)
    # short owner register (Mongolian) from the project triage rules — every full decision mapped, nothing approved
    tri = cfgd / "DECISION_TRIAGE_RULES.json"
    if tri.exists() and ws.r("tools/build_owner_register_mn.py").exists():
        import subprocess
        import sys
        mn = f"{P}_OWNER_DECISION_REGISTER_{ws.mc.get('owner_register_mn_version', 'v03')}_MN.xlsx"
        cp = subprocess.run([sys.executable, str(ws.r("tools/build_owner_register_mn.py")), "--register", str(rv / "OWNER_DECISION_REGISTER_v02.csv"),
                             "--rules", str(tri), "--plan-hash", str(mp / "MIGRATION_PLAN_HASH.json"), "--out-xlsx", str(rv / mn),
                             "--out-csv", str(rv / "DECISION_TRIAGE.csv")], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
        if cp.returncode != 0:
            raise RuntimeError("owner register triage failed: " + (cp.stderr or cp.stdout)[-500:])
        for d in (sub["01_Executive_Review"], ep):
            rg.copy_file(rv / mn, d / mn)
        rg.copy_file(rv / "DECISION_TRIAGE.csv", ep / "DECISION_TRIAGE.csv")
    hist = _history_states(ws, plan["meta"]["plan_version"])    # most recent previous plan last
    if hist:
        old_dir = hist[-1].parent
        detail, summ = PCH.compare(PCH.load(hist[-1]), plan)
        arts = ["MIGRATION_ACTIONS.jsonl", "FILE_MIGRATION_PLAN.csv", "ARCHIVE_PLAN.csv", "ROLLBACK_PLAN.csv", "MIGRATION_PLAN_HASH.json",
                "SOURCE_PRECONDITIONS.json", "EXECUTION_BATCH_PLAN.csv", "NEEDS_REVIEW.csv"]
        notes = list(ws.mc.get("plan_change_notes") or ["(no change notes recorded in migration_config.plan_change_notes)"])
        (rv / "PLAN_CHANGE_REPORT.md").write_text(PCH.render(summ, PCH.file_hashes(old_dir, arts), PCH.file_hashes(mp, arts), notes), encoding="utf-8")
        write_dicts(rv / "PLAN_CHANGE_DETAIL.csv", detail)
        write_json(rv / "PLAN_CHANGE_SUMMARY.json", summ)
        for n in ("PLAN_CHANGE_REPORT.md", "PLAN_CHANGE_DETAIL.csv", "PLAN_CHANGE_SUMMARY.json"):
            rg.copy_file(rv / n, ep / n)
    # 10 EDMS governance (GDA Master v1.2)
    edms = write_edms_v12(ws, ctx, pkg / "10_EDMS_Governance_v1.2")
    if edms is not None:
        write_json(rv / "EDMS_GOVERNANCE_SUMMARY.json", edms)
        for p in sorted((pkg / "10_EDMS_Governance_v1.2").rglob("*")):
            if p.is_file():
                rg.copy_file(p, rv / "EDMS_V12" / p.relative_to(pkg / "10_EDMS_Governance_v1.2"))
    fut = ep / "FUTURE_EXECUTION_OUTPUTS_NOT_EXECUTED"
    for p in sorted(ws.d("07_Execution").glob("*")):
        if p.is_file():
            rg.copy_file(p, fut / p.name)
    # 09 staging
    for p in ts.glob("*_GDA_Ready_Package_*.zip"):
        rg.copy_file(p, sub["09_Local_Staging"] / p.name)
    for n in ("STAGING_ZIP_VERIFICATION.json", "STAGING_BUILD_LOG.csv"):
        if (ts / n).exists():
            rg.copy_file(ts / n, sub["09_Local_Staging"] / n)
    # reconciliation of written CSV vs SQLite vs workbook
    recon = reconcile(ws, ctx, pkg, wb_counts)
    write_json(ex / "OUTPUT_RECONCILIATION.json", recon)
    write_json(pkg / "PACKAGE_MANIFEST.json", {"package": pkg.name, "generated_at": utc_now(), "file_prefix": P, "file_prefix_note": ctx.prefix_note,
                                               "plan_version": plan["meta"]["plan_version"], "plan_hash": plan["meta"]["plan_hash"],
                                               "validation": ctx.validation["validation_status"], "approval_state": "NOT_APPROVED",
                                               "production_execution": "NOT_AUTHORIZED", "final_state": final_state(ctx),
                                               "files": sorted(p.relative_to(pkg).as_posix() for p in pkg.rglob("*") if p.is_file())})
    z = rg.zip_dir(pkg, pkg.parent / f"{pkg.name}.zip")
    z["zip"] = Path(z["zip"]).name
    return {"package": str(pkg), "zip": z, "workbook_sheets": len(wb_counts), "reconciliation": recon["status"], "manifest": man["reconciliation"],
            "final_state": final_state(ctx)}


def _history_states(ws: Workspace, current: str) -> list[Path]:
    """Previous plan states, oldest first; the configured comparison baseline (migration_config.plan_change_baseline) is last."""
    hist = sorted((p for p in ws.d("10_Plan_History").glob("*/05_Migration_Plan/_PLAN_STATE.json") if current not in str(p)),
                  key=lambda p: p.stat().st_mtime)
    base = ws.mc.get("plan_change_baseline")
    if base:
        hist = [p for p in hist if p.parts[-3] != base] + [p for p in hist if p.parts[-3] == base]
    return hist


def write_edms_v12(ws: Workspace, ctx, out: Path) -> dict[str, Any] | None:
    """GDA Master v1.2 governance outputs (registers seeds, Z1–Z10, E01–E16, lifecycle/RAW/naming reviews, compatibility report)."""
    if not (ws.spec.get("governance") or {}).get("present"):
        return None
    from . import governance as GOV, v12_compat as VC
    from .master_parser import parse_master
    plan = ctx.plan
    hist = _history_states(ws, plan["meta"]["plan_version"])
    prev = read_json(hist[-1]) if hist else None
    prev_rows = (prev or {}).get("plan_rows") or []
    prev_meta = (prev or {}).get("meta")
    other = (ws.mc.get("master_variants_observed") or [None])[0]
    res = GOV.write_all(out, ws.spec, plan, ctx.validation, ws.mc, prev_rows, prev_meta, other, None)
    old_cfg = ws.r("config/history/migration_config_MIG-CFG-1.1.json")
    old_master = ws.r(read_json(old_cfg)["master_file"]) if old_cfg.exists() else None
    diff = VC.master_diff(parse_master(old_master), parse_master(ws.r(ws.mc["master_file"]), ws.mc.get("master_known_defects")))         if old_master and old_master.exists() else {}
    tr = ws.r("data/test_results.json")
    tests = read_json(tr) if tr.exists() else None
    if tests:
        b = tests.get("baseline_run") or {}
        tests = {"command": tests.get("command"), "started_at": tests.get("started_at"),
                 "summary": f"total {tests.get('total')}, passed {tests.get('passed')}, failed {tests.get('failed')}, errors {tests.get('errors')}, "
                            f"skipped {tests.get('skipped')} (exit {tests.get('exit_code')})",
                 "baseline": b.get("config"),
                 "baseline_summary": (f"total {b.get('total')}, passed {b.get('passed')}, failed {b.get('failed')}, errors {b.get('error')}, "
                                      f"skipped {b.get('skipped')} (exit {b.get('exit_code')}; skipped = plan-level v1.2 tests)") if b else None}
    prev_counts = {"dispositions": dict(Counter(r["migration_action"] for r in prev_rows)),
                   "naming_d": sum(1 for r in prev_rows if r.get("naming_category") == "D"),
                   "naming_d_ids": [r["source_file_id"] for r in prev_rows if r.get("naming_category") == "D"]} if prev_rows else None
    md = VC.render(ws.spec, diff, plan, prev_counts, res["summary"], ws.mc, ws.root, tests, ws.mc.get("executor_sha256_baseline"))
    (out / "MASTER_V1.2_COMPATIBILITY_REPORT.md").write_text(md, encoding="utf-8")
    return res["summary"] | {"previous_plan": (prev_meta or {}).get("plan_version"), "master_diff": {k: v for k, v in diff.items() if k != "adapter_rows_changed"}}


def final_state(ctx) -> str:
    rows = ctx.plan["plan_rows"]
    if ctx.validation.get("validation_status") != "PLAN_VALID":
        return "MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS"
    blockers = sum(1 for r in rows if r["migration_action"] == "NEEDS_REVIEW")
    return "MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS" if blockers else "MIGRATION_PLAN_GENERATED"


def reconcile(ws: Workspace, ctx, pkg: Path, wb_counts: dict[str, int]) -> dict[str, Any]:
    from .common import read_csv
    rows = ctx.plan["plan_rows"]
    checks = []

    def chk(name: str, a: Any, b: Any) -> None:
        checks.append({"check": name, "left": a, "right": b, "status": "PASS" if a == b else "FAIL"})
    n_src = ws.db.scalar("SELECT COUNT(*) FROM source_files WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%'", [ws.pk])
    csv_plan = read_csv(pkg / "06_Migration_Mapping" / "FILE_MIGRATION_PLAN.csv")
    chk("SQLite source_files == plan rows", n_src, len(rows))
    chk("plan rows == FILE_MIGRATION_PLAN.csv rows", len(rows), len(csv_plan))
    chk("plan rows == SQLite migration_actions", len(rows), ws.db.scalar("SELECT COUNT(*) FROM migration_actions"))
    chk("plan rows == workbook 06_File_Migration_Plan rows", len(rows), wb_counts.get("06_File_Migration_Plan"))
    chk("source inventory CSV == SQLite", len(read_csv(pkg / "02_Source_Inventory" / "SOURCE_FILE_INVENTORY.csv")), n_src)
    chk("workbook 02_Source_Inventory == SQLite", wb_counts.get("02_Source_Inventory"), n_src)
    jl = (pkg / "06_Migration_Mapping" / "MIGRATION_ACTIONS.jsonl").read_text(encoding="utf-8").splitlines()
    chk("MIGRATION_ACTIONS.jsonl == plan actions", len(jl), len(ctx.plan["actions"]))
    chk("SQLite plan_actions == plan actions", ws.db.scalar("SELECT COUNT(*) FROM plan_actions"), len(ctx.plan["actions"]))
    disp_csv = Counter(r["migration_action"] for r in csv_plan)
    chk("disposition counts CSV == plan", dict(sorted(disp_csv.items())), dict(sorted(Counter(r["migration_action"] for r in rows).items())))
    chk("NEEDS_REVIEW CSV == workbook 10_Needs_Review", len(read_csv(pkg / "07_Exceptions_and_QAQC" / "NEEDS_REVIEW.csv")), wb_counts.get("10_Needs_Review"))
    chk("executable actions == 0 (unapproved)", sum(1 for a in ctx.plan["actions"] if a["executable"]), 0)
    return {"status": "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL", "checks": checks}
