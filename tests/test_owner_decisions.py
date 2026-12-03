"""Owner decision conditions recorded in the configuration (BK26 final approval, 2026-12-03)."""
from __future__ import annotations

import copy

from tests.test_final_precheck import _copy_blockers, _dr01


def test_od01_dr01_unverified_group_is_not_assumed_duplicate(tmp_path, base_config):
    import csv
    from src import pipeline as P
    from src.drive_client import MockDriveClient
    from tests.conftest import make_workspace, mock_records
    c2 = copy.deepcopy(base_config)
    c2["duplicate_resolution"] = {"rule_id": "DR-01", "approval_status": "APPROVED", "require_verified_checksum": True,
                                  "checksum_register": str(tmp_path / "CK2.csv")}
    recs = mock_records()
    dup = dict(next(r for r in recs if r["id"] == "M-F001"))
    dup.update(id="M-F001B", createdTime="2026-06-11T00:00:00Z")
    for r in (dup, next(r for r in recs if r["id"] == "M-F001")):
        r.pop("md5Checksum", None)
    recs.append(dup)
    ws = make_workspace(tmp_path, c2)
    with (tmp_path / "CK2.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["file_id", "md5", "file_status"])
        w.writeheader()
        w.writerow({"file_id": "M-F001", "md5": "aa", "file_status": "HASHED"})
        w.writerow({"file_id": "M-F001B", "md5": "", "file_status": "NOT_DOWNLOADED"})
    P.step_scan(ws, scan_id="SCAN-OD", client=MockDriveClient(recs))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    p2 = ws.load_plan()
    r2 = {r["source_file_id"]: r for r in p2["plan_rows"]}
    for fid in ("M-F001", "M-F001B"):
        assert r2[fid]["duplicate_resolution"] == ""                                   # not grouped as duplicates
        assert r2[fid]["migration_action"] != "ARCHIVE_ONLY"                           # nothing silently excluded
        assert "DUPLICATE_NOT_ASSUMED" in r2[fid]["reason"]
        assert "DUPLICATE_CHECKSUM_UNVERIFIED" not in _copy_blockers(p2, fid)


def test_od02_dr01_verified_group_still_merges(tmp_path, base_config):
    plan, rows = _dr01(tmp_path, base_config, ["aa", "aa"])
    assert sorted(r["duplicate_resolution"].split(":")[0] for r in rows.values() if r["duplicate_resolution"]) == ["PRIMARY", "SECONDARY_OF"]


def test_od03_source_exception_entry_is_registered_verbatim():
    from src.naming_audit import source_exception_register
    rows = [{"source_file_id": "X1", "relative_path": "a/UB123388.PDF", "original_filename": "UB123388.PDF"},
            {"source_file_id": "X2", "relative_path": "a/UB000001.PDF", "original_filename": "UB000001.PDF"}]
    e = {"exception_id": "SX-1", "match_filename_regex": r"^UB123388\.(PDF|CSV)$", "exception_type": "POSSIBLE_SOURCE_TYPO_PRESERVED_VERBATIM",
         "field": "SUBMISSION_ID", "value_as_printed": "260717-4", "possible_intended_value": "260617-4", "basis": "b",
         "treatment": "kept verbatim", "status": "OPEN_LAB_CONFIRMATION", "approval_ref": "REF-1"}
    out = source_exception_register(rows, [e])
    assert [o["source_id"] for o in out] == ["X1"]
    assert "260717-4" in out[0]["justification"] and out[0]["exception_status"] == "OPEN_LAB_CONFIRMATION"


def test_od04_approval_rows_only_from_recorded_decisions(tmp_path, base_config):
    from src.pipeline import owner_approval_rows
    from tests.conftest import make_workspace
    cfg = copy.deepcopy(base_config)
    cfg["owner_decisions_log"] = [{"group": 9, "approval_ref": "REF-9", "date": "2026-12-03", "approved": ["DEC-A"], "held": ["DEC-B"]}]
    ws = make_workspace(tmp_path, cfg)
    ws.mc = {**ws.mc, "master_canonical_approval": {}}
    hdr = ["approval_id", "approval_type", "subject_id", "subject_version", "plan_sha256", "reviewer_id", "approver_id", "approved_at", "decision", "evidence_ref"]
    rows = owner_approval_rows(ws, hdr)
    assert [(r["subject_id"], r["decision"]) for r in rows] == [("DEC-A", "APPROVED"), ("DEC-B", "HOLD")]
    assert all(r["approval_id"].startswith("REF-9#") and r["plan_sha256"] == "" for r in rows)


# ---- group 3 (BK26-APR-20261203-003) --------------------------------------------------------------------------
def _dest_plan(tmp_path, d_arch_03_approved, extra=None, rename=None, keep_subpath=True, return_ws=False):
    import json
    from types import SimpleNamespace  # noqa: F401
    from src import pipeline as P
    from src.drive_client import MockDriveClient
    from tests.conftest import make_workspace
    from tests.test_v12_governance import _records_with_raw_unsafe_and_planning_package
    tmp_path.mkdir(parents=True, exist_ok=True)
    recs = _records_with_raw_unsafe_and_planning_package()
    for r in recs:
        if r["id"] == "M-TRP":
            r["name"] = "PE 11/30"                                   # unsafe folder name, approved alias PA-002 -> 'PE 11-30'
        if rename and r["id"] in rename:
            r["name"] = rename[r["id"]]
    recs += list(extra or [])
    ws = make_workspace(tmp_path)
    ev = tmp_path / "LIFECYCLE_EVIDENCE.json"
    ev.write_text(json.dumps({"packages": [{"package_id": "LCE-MOCK", "root_folder_id": "M-TRP", "role": "CANDIDATE_TRENCH_PLANNING_ANALYSIS",
                                            "observed_lifecycle": "WORK", "evidence": [{"source_file_id": "M-TRR"}],
                                            "authoritative_home_proposed": "3. Geological Interpretation & Modeling", "interface_id": "IF-ES3-07-01",
                                            "evidence_status": "OBSERVED"}]}), encoding="utf-8")
    ws.mc["edms_governance"] = dict(ws.mc["edms_governance"], lifecycle_evidence=str(ev))
    ws.pc["lifecycle_destinations"] = [{
        "destination_id": "LD-T-01", "applies_to_rules": ["LR-01"], "match": {"lifecycle_package_ids": ["LCE-MOCK"]},
        "target_scope": "EXPLORATION_STAGE", "target_components": ["3. Geological Interpretation & Modeling", "1. Targeting"],
        **({"preserve_subpath_after": "1. Planning"} if keep_subpath else {}), "approval_status": "APPROVED", "approval_ref": "REF-T"}]
    for a in ws.pc.get("path_component_aliases") or []:
        a["approval_status"] = "APPROVED"
    ws.pc["archive_decisions"]["D-ARCH-03"]["approval_status"] = "APPROVED" if d_arch_03_approved else "PROPOSED"
    P.step_scan(ws, scan_id="SCAN-LD", client=MockDriveClient(recs))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    plan = ws.load_plan()
    if return_ws:
        return ws, plan, {r["source_file_id"]: r for r in plan["plan_rows"]}
    return plan, {r["source_file_id"]: r for r in plan["plan_rows"]}


def test_od05_lifecycle_destination_es3_preserves_package_and_names(tmp_path):
    from tests.conftest import IS_V12
    if not IS_V12:
        return
    plan, rows = _dest_plan(tmp_path, d_arch_03_approved=False)
    x, readme = rows["M-TRX"], rows["M-TRR"]
    for r in (x, readme):
        assert r["migration_action"].startswith("COPY") and r["lifecycle_class"] == "WORK" and r["lifecycle_target_v12"] == "WORK"
        assert "LIFECYCLE_DESTINATION[LD-T-01]" in r["reason"] and r["proposed_physical_filename"] == r["original_filename"]
        assert r["target_folder_path"].startswith("1. Exploration Stage/3. Geological Interpretation & Modeling/1. Targeting/PE 11-30")
    assert x["target_folder_path"].endswith("/1. Targeting/PE 11-30/Output")             # package structure preserved
    bl = [b for a in plan["actions"] if a["operation"] == "copy_file" and a["source_id"] == "M-TRX" for b in a["blockers"]]
    assert "CANDIDATE_CONFIG_TOKENS:D-ARCH-03" in bl                                     # ES3 active structure needs D-ARCH-03
    # 'Processed' without evidence package is not matched by the destination and stays held (LR-02)
    assert rows["M-TRZ"]["migration_action"] == "NEEDS_REVIEW" and rows["M-TRZ"]["lifecycle_rule_id"] == "LR-02"


def test_od06_lifecycle_destination_released_by_d_arch_03(tmp_path):
    from tests.conftest import IS_V12
    if not IS_V12:
        return
    plan, rows = _dest_plan(tmp_path, d_arch_03_approved=True)
    bl = [b for a in plan["actions"] if a["operation"] == "copy_file" and a["source_id"] == "M-TRX" for b in a["blockers"]]
    assert not any(b.startswith(("CANDIDATE_CONFIG_TOKENS", "RULE_NOT_APPROVED")) for b in bl)


def test_od07_raw_portability_exception_limited_to_named_files():
    from types import SimpleNamespace
    from src.migration_planner import MigrationPlanner
    ok = MigrationPlanner._raw_rename_ok
    assert ok(SimpleNamespace(raw_rename_allowed=True, raw_rename_file_ids={"A"}), "A")
    assert not ok(SimpleNamespace(raw_rename_allowed=True, raw_rename_file_ids={"A"}), "B")      # never applied to other RAW files
    assert not ok(SimpleNamespace(raw_rename_allowed=False, raw_rename_file_ids=set()), "A")


def test_od08_unresolved_identity_policy_conditions():
    from types import SimpleNamespace
    from src.migration_planner import MigrationPlanner
    f = MigrationPlanner._unresolved_identity_copy_ok

    def row(path="1. Exploration Stage/1. Geological Data Acquisition/3. X/01. Raw Data Collection/2026", rule="APPROVED", lc="RAW", reasons=None,
            dest=None):
        return {"t": {"path": path, "unresolved": [], "in_manifest": True}, "c": {"rule_id": "R1", "rule_approval_status": rule},
                "lc": {"lifecycle_class": lc, "target_lifecycle_v12": lc, **({"lifecycle_destination_id": dest} if dest else {})},
                "reasons": list(reasons or [])}
    on, off = SimpleNamespace(accept_unresolved_identity=True), SimpleNamespace(accept_unresolved_identity=False)
    r = row()
    assert f(on, r) == (True, "") and any(x.startswith("LOGICAL_IDENTITY_UNRESOLVED") for x in r["reasons"])
    assert f(off, row())[0] is False
    assert f(on, row(rule="PROPOSED")) == (False, "DATA_TYPE_NOT_APPROVED")
    assert f(on, row(rule="PROPOSED", dest="LD-1"))[0] is True                           # owner-approved destination defines the type
    assert f(on, row(lc="UNDETERMINED")) == (False, "LIFECYCLE_NOT_DETERMINED")
    assert f(on, row(lc="VALID")) == (False, "VALIDATED_TARGET_REQUIRES_IDENTITY")
    assert f(on, row(path="x/03. Validated Data & Deliverables/y"))[1] == "VALIDATED_TARGET_REQUIRES_IDENTITY"
    assert f(on, row(reasons=["BUNDLE_SPLIT_RISK: x"])) == (False, "BUNDLE_INTEGRITY")


# ---- group 4 (BK26-APR-20261203-004) --------------------------------------------------------------------------
def test_od09_destination_package_root_existing_in_source_structure_is_held(tmp_path):
    from tests.conftest import IS_V12
    if not IS_V12:
        return
    F = "application/vnd.google-apps.folder"
    extra = [{"id": "M-TGP", "name": "PE 11-30", "mimeType": F, "parents": ["M-TGT"]}]       # ES3 already has 'Targeting/PE 11-30'
    plan, rows = _dest_plan(tmp_path, d_arch_03_approved=True, extra=extra)
    for fid in ("M-TRX", "M-TRR"):
        assert rows[fid]["migration_action"] == "NEEDS_REVIEW" and "DESTINATION_PATH_COLLISION" in rows[fid]["reason"]
    assert rows["M-F012"]["migration_action"].startswith("COPY")                         # existing ES3 data is kept


def test_od10_destination_name_collision_holds_insert_keeps_existing(tmp_path):
    from tests.conftest import IS_V12
    if not IS_V12:
        return
    plan, rows = _dest_plan(tmp_path, d_arch_03_approved=True, rename={"M-TRR": "rank.png"}, keep_subpath=False)
    assert rows["M-TRR"]["migration_action"] == "NEEDS_REVIEW" and "DESTINATION_COLLISION" in rows["M-TRR"]["reason"]
    assert rows["M-F012"]["migration_action"].startswith("COPY")                         # never merged or overwritten
    assert rows["M-TRX"]["migration_action"].startswith("COPY")                         # a non-colliding member is not affected


def test_od11_rule_approval_limited_to_named_files():
    from types import SimpleNamespace
    from src.classification_engine import ClassificationEngine
    rule = SimpleNamespace(id="R1", key=(5,), raw={"rule_id": "R1", "action": "COPY_KEEP_ORIGINAL", "approval_status": "APPROVED",
                                                    "approved_file_ids": ["A"], "target": {}})
    res = ClassificationEngine._result
    assert res({"file_id": "A"}, rule, "DETERMINISTIC_RULE", [], None)["rule_approval_status"] == "APPROVED"
    assert res({"file_id": "B"}, rule, "DETERMINISTIC_RULE", [], None)["rule_approval_status"] == "APPROVED_SCOPE_EXCLUDES_FILE"
    rule.raw.pop("approved_file_ids")
    assert res({"file_id": "B"}, rule, "DETERMINISTIC_RULE", [], None)["rule_approval_status"] == "APPROVED"


def test_od12_logical_name_deferred_copy_only_named_file_and_exact_name(tmp_path):
    from src import pipeline as P
    from src.drive_client import MockDriveClient
    from tests.conftest import make_workspace, mock_records
    ws = make_workspace(tmp_path)
    ws.pc["logical_name_deferred_copies"] = [{"entry_id": "LND-T", "file_id": "M-SHP", "approval_status": "APPROVED", "approval_ref": "REF-T"}]
    P.step_scan(ws, scan_id="SCAN-LND", client=MockDriveClient(mock_records()))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    plan = ws.load_plan()
    rows = {r["source_file_id"]: r for r in plan["plan_rows"]}
    bl = {a["source_id"]: a["blockers"] for a in plan["actions"] if a["operation"] == "copy_file"}
    assert not any(b.startswith("NAMING_APPROVAL_PENDING") for b in bl["M-SHP"])
    assert "LOGICAL_NAME_DEFERRED[LND-T]" in rows["M-SHP"]["reason"]
    assert rows["M-SHP"]["proposed_physical_filename"] == rows["M-SHP"]["original_filename"]       # exact physical name
    assert rows["M-SHP"]["naming_disposition"] == "REVIEW"                                       # naming decision itself is not approved
    assert any(b.startswith("NAMING_APPROVAL_PENDING") for b in bl["M-SHX"])                     # never extended to other files


def test_od13_owner_token_hold_becomes_explicit_hold_row():
    import re
    from types import SimpleNamespace
    from src.migration_planner import MigrationPlanner
    a = {"assignment_id": "TA-X", "token": "INSTRUMENT_FOLDER", "value": "Dev", "decision_id": "DEC-X", "approval_status": "PROPOSED",
         "match": {"path_regex": "^IP/"}, "hold": {"status": "HOLD_PENDING", "ref": "REF-H"}}
    me = SimpleNamespace(held_assignments=[(a, re.compile(a["match"]["path_regex"]))])

    def row(path, cand):
        return {"disp": "COPY_KEEP_ORIGINAL", "t": {"candidate_tokens": cand}, "f": {"relative_path": path}, "reasons": []}
    rows = {"1": row("IP/a.bin", ["INSTRUMENT_FOLDER"]), "2": row("MAG/b.bin", ["INSTRUMENT_FOLDER"]), "3": row("IP/c.bin", [])}
    MigrationPlanner._owner_token_hold_pass(me, rows)
    assert rows["1"]["disp"] == "NEEDS_REVIEW" and rows["1"]["reasons"][0].startswith("OWNER_HOLD[DEC-X]:REF-H")
    assert rows["2"]["disp"] == "COPY_KEEP_ORIGINAL"          # path outside the held assignment: unchanged (still blocked by its token)
    assert rows["3"]["disp"] == "COPY_KEEP_ORIGINAL"          # no dependency on the held token


def test_od14_partial_scope_readiness_keeps_gates_and_counts(tmp_path):
    from tests.conftest import IS_V12
    if not IS_V12:
        return
    from src import pipeline as P
    from src import readiness as RD
    plan, rows = _dest_plan(tmp_path, d_arch_03_approved=True)
    assert rows["M-TRZ"]["migration_action"] == "NEEDS_REVIEW"                              # LR-02 lifecycle hold
    ws_mc = {"partial_migration": {"status": "OWNER_ACCEPTED_PRELIMINARY"}}
    val = {"validation_status": "PLAN_VALID", "checks": []}
    g = lambda res: {x["gate"]: x for x in res["gates"]}                                    # noqa: E731
    before = g(RD.evaluate(plan, val, {}, {}, mcfg=ws_mc))
    assert before["EDMS_LIFECYCLE_RESOLVED"]["status"] == "FAIL"                           # no approved scope: hold blocks readiness
    ws_mc = {"partial_migration": {"approval_status": "APPROVED", "approval_ref": "REF-S", "owner_accepted_partial_gates": ["BUNDLE_VALIDATED"]}}
    after = g(RD.evaluate(plan, val, {}, {}, mcfg=ws_mc))
    assert after["EDMS_LIFECYCLE_RESOLVED"]["status"] == "PASS" and "recorded HOLDs" in after["EDMS_LIFECYCLE_RESOLVED"]["detail"]
    assert after["BUNDLE_VALIDATED"]["status"] != "PASS"                                   # live openability never turned into PASS
    assert after["CAPABILITIES_VERIFIED"]["status"] == "FAIL"                               # other gates still evaluated independently
    assert after["READY_FOR_APPROVAL"]["status"] == "FALSE"
    assert P is not None


def test_od15_validator_accepts_only_owner_approved_destinations(tmp_path):
    from tests.conftest import IS_V12
    if not IS_V12:
        return
    from src import pipeline as P
    ws, plan, rows = _dest_plan(tmp_path, d_arch_03_approved=True, return_ws=True)
    assert rows["M-TRX"]["target_folder_template"].startswith("LIFECYCLE_DESTINATION:")
    P.step_validate_plan(ws)
    chk = {c["check_id"]: c for c in __import__("json").loads((ws.d("05_Migration_Plan") / "PLAN_VALIDATION.json").read_text(encoding="utf-8"))["checks"]}
    assert chk["V04"]["status"] == "PASS" and "owner-approved lifecycle destinations=2" in chk["V04"]["detail"]
    assert chk["V05"]["status"] == "PASS"
    # a destination-looking template without the approved-destination evidence is still out of scope
    for r in plan["plan_rows"]:
        if r["source_file_id"] == "M-TRX":
            r["reason"] = r["reason"].replace("LIFECYCLE_DESTINATION[", "X[")
    ws.save_plan(plan)
    P.step_validate_plan(ws)
    chk = {c["check_id"]: c for c in __import__("json").loads((ws.d("05_Migration_Plan") / "PLAN_VALIDATION.json").read_text(encoding="utf-8"))["checks"]}
    assert chk["V04"]["status"] == "FAIL" and chk["V05"]["status"] == "FAIL"
