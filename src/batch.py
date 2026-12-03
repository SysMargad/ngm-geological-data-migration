"""Multi-project batch commands driven by PROJECT_LIST.txt (read-only; never writes to Drive).

Isolation: every enabled project gets its own workspace folder, PROJECT_CONFIG.json, exclusion
rules and SQLite database. Workspaces are taken from migration_config["project_workspaces"][KEY]
when present (e.g. an existing single-project workspace), otherwise
projects/_BATCH/<KEY>/ + data/projects/<KEY>/migration.db.
Global artifacts are written to projects/_GLOBAL/.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .common import read_json, utc_now, write_json
from .pipeline import ROOT, Workspace
from .project_list import (ProjectListValidator, build_project_config, config_hash, exclusion_rules_for, load_project_list,
                           write_global_artifacts)


class BatchEnv:
    def __init__(self, root: Path = ROOT, migration_config: dict[str, Any] | None = None, credentials: Path | None = None,
                 global_dir: Path | None = None):
        self.root = Path(root)
        self.mc = migration_config or read_json(self.root / "config" / "migration_config.json")
        self.credentials = credentials
        self.global_dir = Path(global_dir) if global_dir else self.root / "projects" / "_GLOBAL"

    def ws_paths(self, key: str) -> dict[str, Any]:
        w = (self.mc.get("project_workspaces") or {}).get(key) or {}
        return {"project_dir": self.root / w.get("project_dir", f"projects/_BATCH/{key}"),
                "database": self.root / w.get("database", f"data/projects/{key}/migration.db"),
                "base_config": (self.root / w["base_config"]) if w.get("base_config") else None,
                "connector_pages": w.get("connector_pages") or [], "connector_pages_dir": w.get("connector_pages_dir"),
                "project_classification_rules": w.get("project_classification_rules"), "entity_evidence": w.get("entity_evidence")}

    def config_path(self, key: str) -> Path:
        return self.ws_paths(key)["project_dir"] / "02_Project_Configuration" / "PROJECT_CONFIG.json"

    def workspace(self, key: str) -> Workspace:
        w = self.ws_paths(key)
        mc = copy.deepcopy(self.mc)
        mc["project_dir"] = str(w["project_dir"])
        mc["database"] = str(w["database"])
        mc["connector_pages"] = w["connector_pages"]
        mc["connector_pages_dir"] = w["connector_pages_dir"] or str(w["project_dir"] / "01_Inventory" / "raw_connector_pages")
        mc["project_classification_rules"] = w["project_classification_rules"] or str(w["project_dir"] / "02_Project_Configuration" / "classification_rules.project.json")
        mc["entity_evidence"] = w["entity_evidence"]
        mc["package_name"] = f"{key}_Migration_Planning_v2.0"
        cfgp = self.config_path(key)
        ws = Workspace(root=self.root, mc=mc, pc=read_json(cfgp), pc_path=cfgp, project_dir=w["project_dir"], db_path=w["database"],
                       exclusion_path=cfgp.parent / "EXCLUSION_RULES.json")
        return ws


def evidence_from_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Evidence-derived (non user-supplied) candidate values from an existing config."""
    if not cfg:
        return {}

    def ev(o: Any) -> Any:
        if isinstance(o, dict) and o.get("evidence_status") not in (None, "USER_SUPPLIED", "NOT_PROVIDED"):
            return o.get("value")
        return None
    camps = cfg.get("campaigns") or []
    return {k: v for k, v in {"project_codes": [ev(c.get("project_code")) for c in camps if ev(c.get("project_code")) is not None] or None,
                              "years": [ev(c.get("year")) for c in camps if ev(c.get("year")) is not None] or None,
                              "license_id": ev(cfg.get("license_id")), "project_abbr": ev(cfg.get("project_abbr")),
                              "root_name": ((cfg.get("source") or {}).get("source_root_name_observed"))}.items() if v not in (None, [])}


def _known_index(env: BatchEnv, keys: list[str]) -> dict[str, set[str]]:
    from .database import Database
    out = {}
    for k in keys:
        db = env.ws_paths(k)["database"]
        if Path(db).exists():
            d = Database(db)
            out[k] = {r["folder_id"] for r in d.query("SELECT folder_id FROM source_folders WHERE project_key=?", [k])}
            d.close()
    return out


def validate_list(env: BatchEnv, list_path: Path, write_configs: bool = True) -> tuple[dict[str, Any], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    doc, sha = load_project_list(Path(list_path))
    keys = [r.get("project_key") for r in doc["projects"] if isinstance(r, dict) and r.get("enabled") is True and r.get("project_key")]
    evidence: dict[str, dict[str, Any]] = {}
    bases: dict[str, dict[str, Any] | None] = {}
    for k in keys:
        bp = env.ws_paths(k)["base_config"]
        bases[k] = read_json(bp) if bp and bp.exists() else None
        evidence[k] = evidence_from_config(bases[k])
    result = ProjectListValidator(doc, sha, evidence, _known_index(env, keys)).validate()
    configs: dict[str, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []
    for rec in result["records"]:
        if rec.get("status") not in ("VALID", "VALID_WITH_REVIEW"):
            continue
        cfg, conf = build_project_config(rec, sha, evidence.get(rec["key"]), bases.get(rec["key"]),
                                         env.mc.get("master_version_expected") or "GDA_v1.1")
        configs[rec["key"]] = cfg
        conflicts += conf
        if write_configs:
            p = env.config_path(rec["key"])
            p.parent.mkdir(parents=True, exist_ok=True)
            old = read_json(p) if p.exists() else None
            if old and old.get("config_sha256") != cfg["config_sha256"]:
                hist = p.parent / "config_history"
                hist.mkdir(exist_ok=True)
                write_json(hist / f"PROJECT_CONFIG_{old.get('config_version')}.json", old)   # versioned, never silently lost
            write_json(p, cfg)
            write_json(p.parent / "EXCLUSION_RULES.json", exclusion_rules_for(cfg))
    return result, configs, conflicts


def _status_for(env: BatchEnv, key: str) -> dict[str, Any]:
    st = {"discovery": "NOT_RUN", "plan": "NOT_RUN", "plan_hash": None, "validation": None}
    sp = env.ws_paths(key)["project_dir"] / "05_Migration_Plan" / "_PLAN_STATE.json"
    db = env.ws_paths(key)["database"]
    if Path(db).exists():
        from .database import Database
        d = Database(db)
        r = d.query("SELECT * FROM inventory_scans WHERE project_key=? ORDER BY finished_at DESC", [key])
        d.close()
        if r:
            st["discovery"] = f"{r[0]['status']}:{r[0]['coverage_status']}:{r[0]['files']} files"
    if sp.exists():
        meta = read_json(sp)["meta"]
        st.update(plan="PLAN_GENERATED", plan_hash=meta["plan_hash"], validation=meta.get("validation_status"))
    return st


def _write_global(env: BatchEnv, result, configs, conflicts, extra: dict[str, dict[str, Any]] | None = None) -> list[Path]:
    statuses = {k: {**_status_for(env, k), **((extra or {}).get(k) or {})} for k in configs}
    return write_global_artifacts(env.global_dir, result, configs, conflicts, statuses)


# ------------------------------------------------------------------------------------------------
def batch_validate(env: BatchEnv, list_path: Path) -> dict[str, Any]:
    result, configs, conflicts = validate_list(env, list_path)
    extra = {}
    for k, cfg in configs.items():   # config versioning / hash re-check
        p = env.config_path(k)
        disk = read_json(p)
        extra[k] = {"config_hash_check": "PASS" if config_hash(disk) == disk.get("config_sha256") == cfg["config_sha256"] else "FAIL"}
    _write_global(env, result, configs, conflicts, extra)
    return {"list_hash": result["list_hash"], "records": [{"index": r["index"], "key": r["key"], "status": r["status"]} for r in result["records"]],
            "issues": len(result["issues"]) + len(conflicts), "configs": {k: c["config_version"] for k, c in configs.items()}, "checks": extra}


def batch_discover(env: BatchEnv, list_path: Path) -> dict[str, Any]:
    from .pipeline import step_scan
    result, configs, conflicts = validate_list(env, list_path)
    out = {}
    for k in configs:
        ws = env.workspace(k)
        if ws.mc.get("connector_pages"):
            out[k] = step_scan(ws, "connector")
        elif env.credentials:
            out[k] = step_scan(ws, "drive-api", env.credentials)
        else:
            out[k] = {"status": "DISCOVERY_NOT_RUN_NO_SOURCE_ACCESS", "reason": "No captured connector pages or credentials for this project."}
    _write_global(env, result, configs, conflicts, {k: {"discovery": v["status"]} for k, v in out.items() if v["status"] != "SCANNED"})
    return {"projects": out, "skipped": [r["index"] for r in result["records"] if r["status"] not in ("VALID", "VALID_WITH_REVIEW")]}


def batch_plan(env: BatchEnv, list_path: Path) -> dict[str, Any]:
    from .pipeline import step_plan, step_resolve_entities, step_validate_plan
    result, configs, conflicts = validate_list(env, list_path)
    out = {}
    for k in configs:
        ws = env.workspace(k)
        if not ws.db_path.exists() or not ws.db.scalar("SELECT COUNT(*) FROM inventory_scans WHERE project_key=?", [k]):
            out[k] = {"status": "PLAN_NOT_RUN_NO_INVENTORY"}
            continue
        step_resolve_entities(ws)
        from .migration_planner import PlanInputError
        try:
            meta = step_plan(ws)
        except PlanInputError as e:
            out[k] = {"status": "PLAN_NOT_RUN_INPUT_BLOCKER", "reason": str(e)}
            continue
        v = step_validate_plan(ws)
        out[k] = {"status": "PLAN_GENERATED", "plan_hash": meta["plan_hash"], "validation": v["validation_status"],
                  "approval": "NOT_APPROVED (each project hash needs its own approval)"}
    _write_global(env, result, configs, conflicts)
    return out


def batch_report(env: BatchEnv, list_path: Path, with_dry_run: bool = False) -> dict[str, Any]:
    from .pipeline import step_dry_run, step_generate_skeleton, step_report
    result, configs, conflicts = validate_list(env, list_path)
    out = {}
    for k in configs:
        ws = env.workspace(k)
        if not ws.state_path.exists():
            out[k] = {"status": "REPORT_NOT_RUN_NO_PLAN"}
            continue
        if with_dry_run:
            step_dry_run(ws, show_progress=False)
        step_generate_skeleton(ws)
        r = step_report(ws)
        out[k] = {"status": "REPORTED", "package": r["package"], "final_state": r["final_state"]}
    paths = _write_global(env, result, configs, conflicts)
    return {"projects": out, "global_artifacts": [p.name for p in paths], "generated_at": utc_now()}
