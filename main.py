"""NGM Geological Data Migration System - command line interface.

Default behaviour is READ-ONLY for production Google Drive. Commands that would mutate Drive
(archive, create-folders, execute, resume, rollback) refuse to run unless ALL of these are given
and verify: an execution policy file with mode APPROVED_EXECUTION (or ROLLBACK) and
allow_production_write=true, an approved immutable plan snapshot, and the operator-typed plan hash.

    python main.py <command> [options]          (python main.py -h for the list)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

if os.name == "nt":  # Mongolian / fullwidth characters on Windows consoles
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass

from src import pipeline as P  # noqa: E402

READ_ONLY = ["parse-master", "scan", "resolve-entities", "classify", "export-review-queue", "import-review-decisions", "plan",
             "validate-plan", "generate-skeleton", "report", "manifest", "dry-run", "audit", "run-all", "approve-snapshot",
             "auth", "verify-access"]
MUTATING = ["archive", "create-folders", "execute", "resume", "rollback"]
BATCH = ["batch-discover", "batch-plan", "batch-validate", "batch-report"]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="main.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--migration-config", type=Path, help="config/migration_config.json (default)")
    ap.add_argument("--project-config", type=Path, help="PROJECT_CONFIG.json (default config/project_config.json)")
    sub = ap.add_subparsers(dest="command", required=True)
    for c in READ_ONLY + MUTATING + BATCH:
        sp = sub.add_parser(c)
        if c == "scan":
            sp.add_argument("--source", choices=["connector", "drive-api"], default="connector",
                            help="connector = replay read-only connector captures; drive-api = Drive API v3 read-only scope")
            sp.add_argument("--credentials", type=Path, help="service-account key or OAuth Desktop client JSON (outside the repository)")
            sp.add_argument("--token", type=Path, help="OAuth read-only token file (from `auth --access readonly`)")
            sp.add_argument("--scan-id")
        if c == "import-review-decisions":
            sp.add_argument("--file", type=Path, help="AI/human decision CSV (DECISION_COLUMNS)")
            sp.add_argument("--workbook", type=Path, help="Reviewed *_MIGRATION_MASTER_PLAN_v01.xlsx (only user_* fields are read)")
        if c == "dry-run":
            sp.add_argument("--no-progress", action="store_true")
        if c == "approve-snapshot":
            sp.add_argument("--approved-by", required=True, help="role/person recording the approval (stored in snapshot only)")
            sp.add_argument("--approval-ref", required=True)
            sp.add_argument("--plan-hash", required=True)
            sp.add_argument("--migration-date", required=True, help="YYYY-MM-DD actual migration date for the archive folder")
            sp.add_argument("--clear-blocker", action="append", default=[], help="blocker code explicitly cleared by the approval (repeatable)")
        if c in MUTATING:
            sp.add_argument("--policy", type=Path, default=ROOT / "config" / "execution_policy.json")
            sp.add_argument("--snapshot", type=Path)
            sp.add_argument("--plan-hash")
            sp.add_argument("--credentials", type=Path)
            sp.add_argument("--token", type=Path, help="OAuth write token file (from `auth --access write`, inside the final approval)")
            sp.add_argument("--run-id")
            if c == "resume":
                sp.add_argument("--clear-hold", action="append", default=[], help="action id whose HOLD a reviewer has resolved (repeatable)")
                sp.add_argument("--reviewer-ref", help="review/ticket reference recorded with the clearance")
                sp.add_argument("--clear-reason")
            if c == "rollback":
                sp.add_argument("--quarantine-parent-id")
                sp.add_argument("--rollback-snapshot", type=Path)
        if c in BATCH:
            sp.add_argument("--projects", type=Path, required=True, help="PROJECT_LIST.txt (UTF-8 JSON)")
            sp.add_argument("--credentials", type=Path, help="read-only Drive credentials for discovery")
            if c == "batch-report":
                sp.add_argument("--with-dry-run", action="store_true")
        if c == "auth":
            sp.add_argument("--client-secrets", type=Path, required=True, help="OAuth Desktop app client JSON (outside the repository)")
            sp.add_argument("--token", type=Path, required=True, help="token file to create (read-only and write tokens are separate files)")
            sp.add_argument("--access", choices=["readonly", "write"], default="readonly")
            sp.add_argument("--policy", type=Path, default=ROOT / "config" / "execution_policy.json")
            sp.add_argument("--snapshot", type=Path)
            sp.add_argument("--plan-hash")
        if c == "verify-access":
            sp.add_argument("--credentials", type=Path, required=True)
            sp.add_argument("--token", type=Path, help="OAuth read-only token file")
    return ap


def run(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    c = a.command
    if c in BATCH:
        from src import batch as B
        env = B.BatchEnv(ROOT, credentials=getattr(a, "credentials", None))
        fn = {"batch-discover": B.batch_discover, "batch-plan": B.batch_plan, "batch-validate": B.batch_validate,
              "batch-report": lambda e, p: B.batch_report(e, p, a.with_dry_run)}[c]
        out = fn(env, a.projects)
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return 0
    ws = P.Workspace.load(ROOT, a.migration_config, a.project_config)
    try:
        if c == "parse-master":
            out = P.step_parse_master(ws)
        elif c == "scan":
            out = P.step_scan(ws, a.source, a.credentials, a.scan_id, token=a.token)
        elif c == "resolve-entities":
            out = P.step_resolve_entities(ws)
        elif c == "classify":
            out = P.step_classify(ws)
        elif c == "export-review-queue":
            out = P.step_export_review_queue(ws)
        elif c == "import-review-decisions":
            out = P.step_import_review_decisions(ws, a.file, a.workbook)
        elif c == "plan":
            out = P.step_plan(ws)
        elif c == "validate-plan":
            out = P.step_validate_plan(ws)
        elif c == "generate-skeleton":
            out = P.step_generate_skeleton(ws)
        elif c == "dry-run":
            out = P.step_dry_run(ws, not a.no_progress)
        elif c == "report":
            out = P.step_report(ws)
        elif c == "manifest":
            out = P.step_manifest(ws)
        elif c == "audit":
            out = P.step_audit(ws)
        elif c == "run-all":
            out = {}
            for name, fn in (("resolve-entities", P.step_resolve_entities), ("plan", P.step_plan), ("validate-plan", P.step_validate_plan),
                             ("generate-skeleton", P.step_generate_skeleton), ("dry-run", lambda w: P.step_dry_run(w, True)),
                             ("report", P.step_report)):
                print(f"== {name}", flush=True)
                out[name] = fn(ws)
        elif c == "auth":
            out = P.step_auth(ws, a.client_secrets, a.token, a.access, a.policy, a.snapshot, a.plan_hash)
        elif c == "verify-access":
            out = P.step_verify_access(ws, a.credentials, a.token)
        elif c == "approve-snapshot":
            out = P.step_create_approved_snapshot(ws, a.approved_by, a.approval_ref, a.plan_hash, a.migration_date, a.clear_blocker)
        elif c == "rollback":
            out = P.step_rollback(ws, a.policy, a.snapshot, a.plan_hash, a.credentials, a.quarantine_parent_id, a.rollback_snapshot,
                                  token=a.token)
        else:  # archive / create-folders / execute / resume
            out = P.step_execute(ws, c, a.policy, a.snapshot, a.plan_hash, a.credentials, a.run_id,
                                 getattr(a, "clear_hold", None), getattr(a, "reviewer_ref", None), getattr(a, "clear_reason", None),
                                 token=a.token)
    except PermissionError as e:  # NotAuthorized + ProductionWriteBlocked
        print(f"BLOCKED: {e}", file=sys.stderr)
        return 3
    print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(run())
