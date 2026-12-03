"""Prompt §29 categories 19-29. All mutations run against the in-memory MockDriveClient only."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.archive_manager import apply_migration_date, archive_self_recursion, validate_migration_date
from src.database import Database
from src.drive_client import MockDriveClient
from src.folder_generator import register_bytes
from src.inventory_scanner import detect_source_changes
from src.migration_executor import MigrationExecutor
from src.migration_validator import mock_from_inventory, run_dry_run
from src.plan_validator import create_approved_snapshot
from src.policy import ApprovedPlan, ExecutionGuard, ExecutionPolicy, ProductionWriteBlocked, compute_plan_hash
from src.rollback_manager import RollbackExecutor, build_rollback_plan
from src.schema_check import validate as jvalidate
from tests.conftest import GDA_ID, ROOT, ROOT_ID


def _approved(ws, tmp_path: Path, grant: bool = True):
    plan = ws.load_plan()
    cleared = {b.split(":")[0] for a in plan["actions"] for b in a["blockers"]}
    sp = tmp_path / "APPROVED_SNAPSHOT.json"
    snap = create_approved_snapshot(plan, "TEST_ROLE", "TEST-APPROVAL-REF", sp, cleared, "2026-12-31")
    guard = ExecutionGuard(ExecutionPolicy(mode="APPROVED_EXECUTION", allow_production_write=True), ApprovedPlan(sp), snap["plan_hash"])
    mock = mock_from_inventory(ws.db, ws.pk, ROOT_ID, "1. Exploration Stage", grant)
    mock.dry_run, mock.guard = False, guard
    return plan, snap, guard, mock


def _executor(ws, mock, snap, guard, db, run_id="RUN-1"):
    cat = {e["catalog_id"]: e for e in ws.spec["catalog"]}
    tdir = Path(db.path).parent if hasattr(db, "path") else Path(".")

    def tpl(cid):
        p = tdir / f"{cid}.{cat[cid]['format']}"
        if not p.exists():
            p.write_bytes(register_bytes(cat[cid]))
        return p
    return MigrationExecutor(db, mock, snap, run_id, guard=guard, template_resolver=tpl)


def _marker_count(mock, aid):
    return sum(1 for o in mock.store.values() if (o.get("app_properties") or {}).get("ngm_action_id") == aid)


# 19. Plan schema validation -----------------------------------------------------------------
def test_19_plan_schema(mock_project):
    from src.pipeline import load_validation
    v = {c["check_id"]: c for c in load_validation(mock_project)["checks"]}
    assert v["V24"]["status"] == "PASS"
    schema = json.loads((ROOT / "schemas" / "migration_plan.schema.json").read_text(encoding="utf-8"))
    row = copy.deepcopy(mock_project.load_plan()["plan_rows"][0])
    row["migration_action"] = "DELETE"
    row.pop("idempotency_key")
    errs = jvalidate(row, schema)
    assert any("DELETE" in e for e in errs) and any("idempotency_key" in e for e in errs)


# 20. Plan hash verification -------------------------------------------------------------------
def test_20_plan_hash(mock_project, tmp_path):
    plan = mock_project.load_plan()
    h = compute_plan_hash(plan["actions"], plan["preconditions"], plan["meta"]["policy"])
    assert h == plan["meta"]["plan_hash"]
    assert compute_plan_hash(list(reversed(plan["actions"])), plan["preconditions"], plan["meta"]["policy"]) == h
    acts = copy.deepcopy(plan["actions"])
    acts[-1]["destination_name"] = "changed"
    assert compute_plan_hash(acts, plan["preconditions"], plan["meta"]["policy"]) != h
    _, snap, _, _ = _approved(mock_project, tmp_path)
    ap = ApprovedPlan(tmp_path / "APPROVED_SNAPSHOT.json")
    ap.verify(snap["plan_hash"])
    with pytest.raises(ProductionWriteBlocked):
        ap.verify("0" * 64)                                   # wrong operator hash
    ap.data["actions"][0]["destination_name"] = "tampered"
    with pytest.raises(ProductionWriteBlocked):
        ap.verify(snap["plan_hash"])                          # tampered snapshot


# 21. Production write protection -------------------------------------------------------------
def test_21_write_protection(mock_project, tmp_path, monkeypatch):
    m = MockDriveClient([{"id": "P", "name": "p", "mimeType": "application/vnd.google-apps.folder", "parents": []}],
                        guard=ExecutionGuard(ExecutionPolicy()))
    with pytest.raises(ProductionWriteBlocked):
        m.create_folder("x", "P", "ACT-1", {})
    with pytest.raises(ValueError):
        ExecutionPolicy(allow_production_delete=True).validate()
    with pytest.raises(ValueError):
        ExecutionPolicy(ai_during_execution=True).validate()
    _, _, guard, mock = _approved(mock_project, tmp_path)
    with pytest.raises(ProductionWriteBlocked):
        mock.delete_file(GDA_ID, "anything")                   # delete is never allowed, even when approved
    with pytest.raises(ProductionWriteBlocked):
        mock.create_folder("rogue", ROOT_ID, "ACT-NOT-IN-PLAN", {})
    with pytest.raises(ProductionWriteBlocked):                 # unapproved plan can never be snapshotted
        create_approved_snapshot({**mock_project.load_plan(), "meta": {**mock_project.load_plan()["meta"], "validation_status": "PLAN_INVALID"}},
                                 "r", "ref", tmp_path / "x.json")
    import main
    assert main.run(["execute", "--plan-hash", "abc"]) == 3       # default policy MIGRATION_PLAN -> blocked
    from src import drive_client as dc
    seen = {}
    monkeypatch.setattr(dc.GoogleDriveApiClient, "_build_service", staticmethod(lambda p, scopes, t: seen.setdefault("s", scopes)))
    dc.GoogleDriveApiClient(Path("unused.json"))
    assert seen["s"] == [dc.GoogleDriveApiClient.READ_SCOPE]


# 22. Archive self-recursion prevention ----------------------------------------------------------
def test_22_archive_self_recursion(mock_project):
    assert archive_self_recursion("1. Exploration Stage/99. Archive", ["1. Exploration Stage"]) == ["1. Exploration Stage"]
    assert archive_self_recursion("1. Exploration Stage/99. Archive", ["1. Exploration Stage/1. Geological Data Acquisition/x"]) == []
    from src.pipeline import load_validation
    assert {c["check_id"]: c["status"] for c in load_validation(mock_project)["checks"]}["V21"] == "PASS"
    plan = mock_project.load_plan()
    moved = [a for a in plan["archive"] if a["action"].startswith("MOVE_INTACT")]
    # strict legacy archive preservation: the root never moves; the original GDA folder moves intact as one object
    assert moved and all(a["source_object_id"] != ROOT_ID for a in moved)
    assert GDA_ID in {a["source_object_id"] for a in moved}
    assert validate_migration_date("2026-12-31") == "2026-12-31"
    with pytest.raises(ValueError):
        validate_migration_date("31/12/2026")
    acts = apply_migration_date(plan["actions"], "2026-12-31")
    assert not any(a["destination_name"] == "[ACTUAL_MIGRATION_DATE]" or "ARCHIVE_DATE_NOT_SET" in a["blockers"] for a in acts)


# 23-25. Copy retry idempotency, timeout reconciliation, checkpoint & resume ------------------------
def test_23_rerun_is_idempotent(mock_project, tmp_path):
    _, snap, guard, mock = _approved(mock_project, tmp_path)
    db = Database(tmp_path / "exec.db")
    rep = _executor(mock_project, mock, snap, guard, db).run()
    assert rep.status == "COMPLETED", (rep.held, rep.failed)
    n = len(mock.store)
    rep2 = _executor(mock_project, mock, snap, guard, db).run()                 # same run id: checkpoint skip
    assert len(mock.store) == n and len(rep2.skipped_done) == len(snap["actions"]) and not rep2.done
    # lost checkpoints but the archive evidence (pre-move manifest + permissions) kept -> reconciled by appProperties, nothing re-created
    fresh = Database(tmp_path / "fresh.db")
    fresh.replace_all("archive_integrity_records", db.query("SELECT * FROM archive_integrity_records"))
    rep3 = _executor(mock_project, mock, snap, guard, fresh, "RUN-2").run()
    assert len(mock.store) == n and rep3.status == "COMPLETED" and rep3.reused, (rep3.held, rep3.failed)
    # lost checkpoints AND lost archive evidence -> integrity cannot be established -> hard stop, nothing created
    rep4 = _executor(mock_project, mock, snap, guard, Database(tmp_path / "fresh2.db"), "RUN-3").run()
    assert len(mock.store) == n and rep4.status == "STOPPED" and "PRE_ARCHIVE_EVIDENCE_LOST" in rep4.stop_reason


def test_24_timeout_after_commit_reconciled(mock_project, tmp_path):
    _, snap, guard, mock = _approved(mock_project, tmp_path)
    copy_a = next(a for a in snap["actions"] if a["operation"] == "copy_file")
    mock.timeout_after_commit.add(copy_a["action_id"])
    rep = _executor(mock_project, mock, snap, guard, Database(tmp_path / "e.db")).run()
    assert rep.status == "COMPLETED"
    assert _marker_count(mock, copy_a["action_id"]) == 1                  # exactly one copy despite the timeout


def test_25_checkpoint_and_resume(mock_project, tmp_path):
    _, snap, guard, mock = _approved(mock_project, tmp_path)
    copies = [a for a in snap["actions"] if a["operation"] == "copy_file"]
    bad = copies[len(copies) // 2]["action_id"]
    mock.permanent_fail.add(bad)
    db = Database(tmp_path / "e.db")
    rep = _executor(mock_project, mock, snap, guard, db).run()
    assert rep.status == "HOLD" and rep.stopped and any(h[0] == bad for h in rep.held + rep.failed)
    mock.permanent_fail.discard(bad)
    rep_blocked = _executor(mock_project, mock, snap, guard, db).run()
    assert rep_blocked.status == "HOLD" and rep_blocked.held[0][1] == "previous HOLD not cleared"     # never auto-cleared
    from src.checkpoint_manager import CheckpointManager
    with pytest.raises(ValueError):
        CheckpointManager(db, "RUN-1").clear_hold(bad, "", "")
    CheckpointManager(db, "RUN-1").clear_hold(bad, "REVIEW-001", "403 resolved by Drive admin")
    rep2 = _executor(mock_project, mock, snap, guard, db).run()
    assert rep2.status == "COMPLETED" and rep2.skipped_done, (rep2.held, rep2.failed)
    assert all(_marker_count(mock, a["action_id"]) == 1 for a in copies)


# 26. Source changes after approval ------------------------------------------------------------
def test_26_source_change_blocks_execution(mock_project, tmp_path):
    plan, snap, guard, mock = _approved(mock_project, tmp_path)
    src = next(a for a in snap["actions"] if a["operation"] == "copy_file")["source_id"]
    mock.store[src]["name"] = "renamed_after_approval.csv"
    changes = detect_source_changes([p for p in snap["source_preconditions"] if p["source_id"] == src], mock)
    assert changes and changes[0]["change"] == "NAME_CHANGED"
    rep = _executor(mock_project, mock, snap, guard, Database(tmp_path / "e.db")).run()
    assert rep.status == "HOLD"
    assert not any(c[0] == "copy_file" for c in mock.calls)


# 27. Rollback safety -------------------------------------------------------------------------
def test_27_rollback_quarantines_and_restores_without_delete(mock_project, tmp_path):
    _, snap, guard, mock = _approved(mock_project, tmp_path)
    db = Database(tmp_path / "e.db")
    before_parents = {i: list(o["parents"]) for i, o in mock.store.items()}
    assert _executor(mock_project, mock, snap, guard, db).run().status == "COMPLETED"
    n_after = len(mock.store)
    rb = build_rollback_plan(db, snap, ROOT_ID, "T1")
    assert {a["operation"] for a in rb["actions"]} <= {"create_folder", "move_file"}
    s1 = {a["action_id"] for a in snap["actions"] if a["stage"] == "S1_ARCHIVE_CREATE"}
    assert not any(a.get("expected_marker") in s1 for a in rb["actions"])            # archive structure retained
    rb["approval"] = {"approved_by": "TEST_ROLE", "approval_ref": "RB-REF"}
    rp = tmp_path / "ROLLBACK.json"
    rp.write_text(json.dumps(rb), encoding="utf-8")
    mock.guard = ExecutionGuard(ExecutionPolicy(mode="ROLLBACK", allow_production_write=True), ApprovedPlan(rp), rb["plan_hash"])
    res = RollbackExecutor(mock, rb).run()
    assert res and not any(r["status"].startswith("HOLD") for r in res), [r for r in res if r["status"].startswith("HOLD")][:3]
    assert {r["status"] for r in res} <= {"DONE", "QUARANTINED", "RESTORED"}, {r["status"] for r in res}
    assert len(mock.store) == n_after + 1                                               # only the quarantine folder added, nothing deleted
    for oid, parents in before_parents.items():
        if oid in mock.store and oid not in (ROOT_ID,):
            assert mock.store[oid]["parents"] == parents, oid                          # originals back in place


# 22b. Decision D-ARCH-02 (non-GDA domains + root files): only an APPROVED decision changes the plan ---------------
@pytest.mark.parametrize("decision,status,d3", [(None, None, None), ("ARCHIVE_INTACT", "PROPOSED", None), ("ARCHIVE_INTACT", "APPROVED", None),
                                               ("ARCHIVE_INTACT", "APPROVED", ("ARCHIVE_ONLY_NO_ACTIVE", "APPROVED")),
                                               ("ARCHIVE_INTACT", "APPROVED", ("ARCHIVE_ONLY_NO_ACTIVE", "PROPOSED")),
                                               ("RETAIN_IN_PLACE", "APPROVED", None)])
def test_22b_d_arch_02_decision(tmp_path, base_config, spec, decision, status, d3):
    from src import pipeline as P
    from src.pipeline import load_validation
    from tests.conftest import make_workspace, mock_records
    cfg = copy.deepcopy(base_config)
    cfg.pop("archive_decisions", None)
    if decision:
        cfg["archive_decisions"] = {"D-ARCH-02": {"value": decision, "approval_status": status}}
        if d3:
            cfg["archive_decisions"]["D-ARCH-03"] = {"value": d3[0], "approval_status": d3[1]}
    ws = make_workspace(tmp_path, cfg)
    P.step_scan(ws, scan_id="SCAN-DARCH", client=MockDriveClient(mock_records()))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    P.step_validate_plan(ws)
    plan = ws.load_plan()
    non_gda = {a["source_object_id"]: a for a in plan["archive"] if a.get("archive_scope") == "NON_GDA"}
    assert set(non_gda) == {"M-GIM", "M-F013"}
    disp = {r["source_file_id"]: r["migration_action"] for r in plan["plan_rows"]}
    moves = {a["source_id"]: a for a in plan["actions"] if a["operation"] == "move_file"}
    assert {c["check_id"]: c["status"] for c in load_validation(ws)["checks"]}["V20"] == "PASS"
    if (decision, status) == ("ARCHIVE_INTACT", "APPROVED"):
        assert all(a["action"] == "MOVE_INTACT_TO_ARCHIVE" for a in non_gda.values())
        assert all("/1. Geological Data Acquisition/" not in a["archive_target_path"] and "[ACTUAL_MIGRATION_DATE]/" in a["archive_target_path"]
                   for a in non_gda.values())
        date_folder = next(a for a in plan["actions"] if a["operation"] == "create_folder" and a["destination_name"] == "[ACTUAL_MIGRATION_DATE]")
        assert moves["M-GIM"]["destination_parent_ref"] == date_folder["action_id"]          # mirrors original layout under the dated folder
        assert moves["M-F013"]["expected_source"]["parent_id"] == ROOT_ID
        assert moves["M-GIM"]["rollback"]["restore_parent_id"] == ROOT_ID                     # rollback restores, never deletes
        copies = {a["source_id"]: a for a in plan["actions"] if a["operation"] == "copy_file" and a["source_id"] in ("M-F012", "M-F013")}
        if d3 == ("ARCHIVE_ONLY_NO_ACTIVE", "APPROVED"):
            # only an explicitly APPROVED archive-only decision removes the active non-GDA domains
            assert disp["M-F012"] == disp["M-F013"] == "ARCHIVE_ONLY"
            assert not copies
        else:
            # default (original requirement: preserve domains 2-7): active copy at the identical relative path, original name kept,
            # blocked until D-ARCH-03 is approved — never silently omitted
            assert disp["M-F012"] == disp["M-F013"] == "COPY_KEEP_ORIGINAL"
            assert set(copies) == {"M-F012", "M-F013"}
            assert all(any(b.startswith("CANDIDATE_CONFIG_TOKENS") and "D-ARCH-03" in b for b in a["blockers"]) for a in copies.values())
            rows = {r["source_file_id"]: r for r in plan["plan_rows"]}
            assert rows["M-F013"]["target_folder_path"] == "1. Exploration Stage"                  # root file back at the root
            assert all(rows[x]["naming_category"] == "X" and rows[x]["proposed_physical_filename"] == rows[x]["original_filename"]
                       for x in ("M-F012", "M-F013"))
            assert {c["check_id"]: c["status"] for c in load_validation(ws)["checks"]}["V04"] == "PASS"
        b = run_dry_run(plan, ws.db, ws.pk, ROOT_ID, "1. Exploration Stage", spec, True)
        assert b["status"] == "COMPLETED" and b["audit"]["count_reconciliation"] == "PASS" and b["audit"]["originals_missing"] == 0
    else:                                                                                      # pending, unapproved or RETAIN
        assert not any(sid in moves for sid in non_gda)
        assert disp["M-F012"] == disp["M-F013"] == "REFERENCE_ONLY"
        want = "RETAIN_IN_PLACE" if status == "APPROVED" else "RETAIN_IN_PLACE_PENDING_D-ARCH-02"
        assert all(a["action"] == want for a in non_gda.values())


# 28. Count reconciliation --------------------------------------------------------------------
def test_28_count_reconciliation(mock_project, spec):
    plan = mock_project.load_plan()
    assert len(plan["plan_rows"]) == mock_project.db.scalar("SELECT COUNT(*) FROM source_files")
    a = run_dry_run(plan, mock_project.db, mock_project.pk, ROOT_ID, "1. Exploration Stage", spec, False)
    b = run_dry_run(plan, mock_project.db, mock_project.pk, ROOT_ID, "1. Exploration Stage", spec, True)
    assert a["status"] == "HOLD" and a["mutating_calls"].get("copy_file", 0) == 0 or a["status"] == "COMPLETED"
    assert b["status"] == "COMPLETED" and b["audit"]["count_reconciliation"] == "PASS"
    assert b["audit"]["originals_missing"] == 0 and b["objects_after"] - b["objects_before"] >= b["audit"]["copy_actions"]


# 29. Excel and CSV consistency (+ dashboard escaping, review import never approves) ------------------
SHEETS = ["01_Dashboard", "02_Source_Inventory", "03_Excluded_Data", "04_Project_Entities", "05_Folder_Mapping", "06_File_Migration_Plan",
          "07_Rename_Plan", "08_File_Bundles", "09_Duplicates", "10_Needs_Review", "11_Create_Folders", "12_Create_Files", "13_Storage",
          "14_Execution_Plan", "15_QAQC", "16_Approval", "17_Rule_Coverage", "18_AI_Decisions",
          "19_Naming_Audit", "20_Naming_Coverage", "21_Readiness_Gates"]


def test_29_excel_csv_consistency(mock_project):
    from openpyxl import load_workbook
    from src import pipeline as P
    P.step_dry_run(mock_project, show_progress=False)
    P.step_generate_skeleton(mock_project)
    out = P.step_report(mock_project)
    from tests.conftest import EXPECT
    assert out["reconciliation"] == "PASS" and out["workbook_sheets"] == 21 + len(EXPECT["sheets_extra"])
    pkg = Path(out["package"])
    wbp = next((pkg / "01_Executive_Review").glob("*_MIGRATION_MASTER_PLAN_v*.xlsx"))
    wb = load_workbook(wbp)
    assert wb.sheetnames == SHEETS + EXPECT["sheets_extra"]
    ws = wb["06_File_Migration_Plan"]
    hdr = [c.value for c in ws[1]]
    fid = ws.cell(2, hdr.index("source_file_id") + 1).value
    ws.cell(2, hdr.index("user_decision") + 1).value = "ARCHIVE_ONLY"
    ws.cell(2, hdr.index("migration_action") + 1).value = "COPY_RENAME"            # arbitrary edit of a plan cell
    wb.save(wbp)
    res = P.step_import_review_decisions(mock_project, workbook=wbp)
    assert res["workbook"]["imported"] == 1
    d = mock_project.db.query("SELECT * FROM ai_decisions WHERE file_id=?", [fid])[0]
    assert d["review_status"] == "HUMAN_PROPOSED_NOT_APPROVED" and d["approved_by"] is None
    plan2 = P.build_plan(mock_project)[1]
    assert next(r for r in plan2["plan_rows"] if r["source_file_id"] == fid)["migration_action"] != "COPY_RENAME"
    assert all(not a["executable"] for a in plan2["actions"])


def test_29b_dashboard_escapes_untrusted_names(tmp_path):
    from src.report_generator import write_dashboard
    evil = "</script><img src=x onerror=alert(1)>.csv"
    row = {c: "" for c in ["original_path", "target_domain", "target_lifecycle", "migration_action", "review_status", "naming_disposition",
                           "target_folder_path", "reason"]}
    row.update(original_filename=evil, original_path="A/" + evil, source_size_bytes=1)
    ctx = SimpleNamespace(plan={"plan_rows": [row]})
    counts = {k: 0 for k in ("plan_version", "plan_hash", "validation", "generated_at")}
    counts.update(plan_hash="x" * 64, domain_dist={}, disposition={})
    p = tmp_path / "d.html"
    write_dashboard(p, ctx, counts)
    html = p.read_text(encoding="utf-8")
    assert "</script><img" not in html and html.count("<script") == 2 and "innerHTML" not in html


# 28b. Manifests: reconcile with inventory; execution columns only from real execution records ---------------
def test_28b_manifests(mock_project, tmp_path):
    import csv
    from src.manifest import build_manifests
    from src.pipeline import step_manifest
    out = step_manifest(mock_project, tmp_path / "manifest")
    assert out["reconciliation"] == "PASS" and out["executed_rows"] == 0
    rows = list(csv.DictReader(open(tmp_path / "manifest" / "FILE_MANIFEST.csv", encoding="utf-8-sig")))
    assert len(rows) == mock_project.db.scalar("SELECT COUNT(*) FROM source_files")
    assert all(r["archive_path"].startswith("1. Exploration Stage/99. Archive/") for r in rows if r["migration_action"] != "REFERENCE_ONLY")
    assert not any("SECRET" in r["file_id"] for r in rows)                      # excluded subtree never listed
    for n in ("FOLDER_MANIFEST.csv", "POST_MIGRATION_MANIFEST.csv", "FOLDER_TREE_AFTER.txt", "MANIFEST_SUMMARY.json"):
        assert (tmp_path / "manifest" / n).exists()
    assert list((tmp_path / "manifest").glob("*_MIGRATION_MANIFEST_v*.xlsx"))
    plan = mock_project.load_plan()
    copy_act = next(a for a in plan["actions"] if a["operation"] == "copy_file")

    class FakeDb:                                                               # simulated real execution record
        def scalar(self, sql, params=None):
            return 1 if ("checkpoints" in sql or "copy_id_mapping" in sql) else 0

        def query(self, sql, params=None):
            if "FROM checkpoints" in sql:
                return [{"action_id": copy_act["action_id"], "run_id": "RUN-1", "state": "DONE_VERIFIED", "destination_id": "NEW-1",
                         "last_error": None, "updated_at": "2026-12-31T01:00:00Z"}]
            if "FROM copy_id_mapping" in sql:
                return [{"action_id": copy_act["action_id"], "destination_file_id": "NEW-1", "destination_parent_id": "PAR-1", "verified": 1,
                         "run_id": "RUN-1", "at": "2026-12-31T01:00:00Z"}]
            return mock_project.db.query(sql, params)
    m = build_manifests(plan, FakeDb(), mock_project.pk, "1. Exploration Stage")
    done = [p for p in m["post"] if p["execution_state"] != "NOT_EXECUTED"]
    assert len(done) == 1 and done[0]["result_object_id"] == "NEW-1" and done[0]["verified"] == "YES"
