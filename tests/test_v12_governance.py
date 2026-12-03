"""GDA Master v1.2 regression tests (EDMS governance layer). MOCK data only — no real Drive object is read or written.

Parser / governance / project-list / executor tests run under any config; plan-level tests need the active v1.2 config
(MIG-CFG-1.2) and are skipped when the suite is re-run on the v1.1 baseline (NGM_TEST_CONFIG=config/history/...1.1.json).
"""
from __future__ import annotations

import copy
import csv
import hashlib
import json

import pytest

from tests.conftest import IS_V12, ROOT, make_workspace, mock_records
from src.common import read_json
from src.drive_client import MockDriveClient

V12_CFG = read_json(ROOT / "config" / "migration_config.json")
V12_FILE = ROOT / V12_CFG["master_file"]
V11_FILE = ROOT / read_json(ROOT / "config" / "history" / "migration_config_MIG-CFG-1.1.json")["master_file"]
needs_v12 = pytest.mark.skipif(not IS_V12, reason="plan-level v1.2 test; suite running on the v1.1 baseline config")


@pytest.fixture(scope="module")
def parsed_v12():
    from src.master_parser import parse_master
    return parse_master(V12_FILE, V12_CFG.get("master_known_defects"))


# --- parser -------------------------------------------------------------------------------------------------------
def test_v12_01_master_sha_and_counts(parsed_v12):
    assert hashlib.sha256(V12_FILE.read_bytes()).hexdigest() == V12_CFG["master_sha256"]
    s = parsed_v12
    assert s.version == "GDA_v1.2"
    assert len(s.folders) == 882 and len(s.catalog) == 314 and len(s.naming_rules) == 86
    assert {c["catalog_id"] for c in s.catalog} >= {"G23", "G24", "G25", "G26", "G27"}
    assert not [i for i in s.issues if i.severity == "ERROR"]


def test_v12_02_known_defect_acknowledged_exactly(parsed_v12):
    from src.master_parser import parse_master
    assert [d["code"] for d in parsed_v12.acknowledged_defects] == ["COUNT_MISMATCH_CLASS_M"]
    # without the documented defect the same master stops parsing (ERROR) — nothing is silently tolerated
    raw = parse_master(V12_FILE)
    assert any(i.severity == "ERROR" and i.code == "COUNT_MISMATCH_CLASS_M" for i in raw.issues)
    # a defect record bound to another master hash is NOT applied
    wrong = [dict(d, master_sha256="0" * 64) for d in V12_CFG["master_known_defects"]]
    assert any(i.severity == "ERROR" for i in parse_master(V12_FILE, wrong).issues)


def test_v12_03_governance_layer_counts(parsed_v12):
    from src.governance_spec import EXPECTED_V12, governance_counts
    g = parsed_v12.governance
    assert g["present"] and g["master_version"] == "GDA_v1.2"
    c = governance_counts(g)
    for k, n in EXPECTED_V12.items():
        assert c[k] == n, k
    assert c["roles"] == 18 and c["statuses"] == 12 and c["gates"] == 5 and c["open_decisions"] == 10
    assert [p["principle_id"] for p in g["principles"]] == [f"Z{i}" for i in range(1, 11)]
    assert g["lifecycle_classes"] == ["RAW", "WORK", "VALID", "ARCH", "CONTROL", "EXTERNAL_REFERENCE"]
    assert g["hold_is_disposition"] is True
    assert all(i["status"] == "PROPOSED" for i in g["interfaces"])
    assert [t["test_id"] for t in g["edms_tests"]] == [f"E{i:02d}" for i in range(1, 17)]


def test_v12_04_v11_master_has_no_governance_layer():
    from src.master_parser import parse_master
    s = parse_master(V11_FILE)
    assert s.version == "GDA_v1.1" and not s.governance.get("present")
    assert len(s.catalog) == 309 and not [i for i in s.issues if i.severity == "ERROR"]


def test_v12_05_project_list_template_equals_engine_fields(parsed_v12):
    from src.project_list import FIELDS, SPATIAL_SCOPES
    tpl = parsed_v12.governance["project_list_template"]["projects"][0]
    assert tuple(tpl.keys()) == FIELDS or set(tpl.keys()) == set(FIELDS)
    assert set(parsed_v12.governance["spatial_scopes"]) == set(SPATIAL_SCOPES)


def test_v12_06_executor_unchanged():
    p = ROOT / "src" / "migration_executor.py"
    assert hashlib.sha256(p.read_bytes()).hexdigest() == V12_CFG["executor_sha256_baseline"]


# --- lifecycle classifier (unit) ----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def classifier(parsed_v12):
    from src.lifecycle import LifecycleClassifier
    ev = {"packages": [{"package_id": "PKG-W", "root_folder_id": "F-PKG", "role": "CANDIDATE_PLANNING", "observed_lifecycle": "WORK",
                        "evidence": [{"source_file_id": "F-README"}], "authoritative_home_proposed": "3. Geological Interpretation & Modeling",
                        "interface_id": "IF-ES3-07-01", "evidence_status": "OBSERVED"},
                       {"package_id": "PKG-X", "root_folder_id": "F-WD", "role": "X", "observed_lifecycle": "WORK", "evidence": [],
                        "evidence_status": "WITHDRAWN"}]}
    return LifecycleClassifier(ev, parsed_v12.governance)


def _c(tl, rule="R1"):
    return {"target_lifecycle": tl, "rule_id": rule}


def test_v12_07_lr01_evidence_package_mismatch_holds(classifier):
    out = classifier.classify({}, _c("RAW"), ["F-SUB", "F-PKG", "F-GDA"], [], "GDA", ["9. Trenching", "1. Planning", "Output"])
    assert out["lifecycle_rule_id"] == "LR-01" and out["lifecycle_class"] == "WORK" and out["target_lifecycle_v12"] == "RAW"
    assert out["lifecycle_hold"].startswith("LIFECYCLE_MISMATCH:PKG-W") and out["interface_id"] == "IF-ES3-07-01"
    assert out["lifecycle_evidence_ref"] == "F-README"
    same = classifier.classify({}, _c("PROCESSING"), ["F-PKG"], [], "GDA", [])
    assert same["lifecycle_rule_id"] == "LR-01" and not same["lifecycle_hold"]          # evidence agrees with target -> no hold
    arch = classifier.classify({}, _c("ARCHIVE"), ["F-PKG"], [], "GDA", [])
    assert arch["lifecycle_rule_id"] == "LR-01" and not arch["lifecycle_hold"]          # archive-only: no active copy, no conflict
    wd = classifier.classify({}, _c("RAW"), ["F-WD"], [], "GDA", ["x"])
    assert wd["lifecycle_rule_id"] == "LR-04"                                             # non-OBSERVED evidence is not used


def test_v12_08_lr02_processing_marker_in_raw_is_undetermined(classifier):
    for comp in (["Processed"], ["2. Output"], ["Final"], ["results"]):
        out = classifier.classify({}, _c("RAW"), ["F-1"], [], "GDA", ["9. Trenching"] + comp)
        assert out["lifecycle_rule_id"] == "LR-02" and out["lifecycle_class"] == "UNDETERMINED" and out["lifecycle_hold"]
    ok = classifier.classify({}, _c("RAW"), ["F-1"], [], "GDA", ["9. Trenching", "1. Raw data collection", "2026"])
    assert ok["lifecycle_rule_id"] == "LR-04" and ok["lifecycle_class"] == "RAW" and not ok["lifecycle_hold"]


def test_v12_09_lr03_lr04_lr05_lr06(classifier):
    v = classifier.classify({}, _c("VALIDATED"), ["F-1"], [], "GDA", [])
    assert v["lifecycle_rule_id"] == "LR-03" and v["lifecycle_hold"] == "VALID_WITHOUT_GATE_D_EVIDENCE"
    w = classifier.classify({}, _c("PROCESSING"), ["F-1"], [], "GDA", [])
    assert (w["lifecycle_rule_id"], w["lifecycle_class"], w["lifecycle_hold"]) == ("LR-04", "WORK", "")
    n = classifier.classify({}, _c("RAW"), ["F-1"], [], "NON_GDA", ["Output"])
    assert (n["lifecycle_rule_id"], n["lifecycle_class"]) == ("LR-05", "EXTERNAL_REFERENCE")
    a = classifier.classify({}, _c("ARCHIVE"), ["F-1"], [], "GDA", ["Output"])
    assert (a["lifecycle_rule_id"], a["lifecycle_class"]) == ("LR-06", "ARCH")
    u = classifier.classify({}, _c("SOMETHING_NEW"), ["F-1"], [], "GDA", [])
    assert u["lifecycle_class"] == "UNDETERMINED" and u["lifecycle_hold"].startswith("TARGET_LIFECYCLE_UNMAPPED")


def test_v12_09b_lr07_reference_only_target_path(parsed_v12):
    from src.lifecycle import LifecycleClassifier
    ref = [{"template_prefix": "3. Field Geology & Surface Sampling/01. Raw Data Collection/[YEAR]/06. Field-Team Working Products",
            "master_ref": "GDA_v1.2 §04A.5 N031", "conflict_ref": "G26 CF-V12-05"}]
    lc = LifecycleClassifier({"packages": []}, parsed_v12.governance, ref)
    c = {"target_lifecycle": "RAW", "target_folder_template": ref[0]["template_prefix"] + "/01. Working Geological Maps"}
    out = lc.classify({}, c, ["F-1"], [], "GDA", [])
    assert out["lifecycle_rule_id"] == "LR-07" and out["lifecycle_hold"].startswith("TARGET_PATH_REFERENCE_ONLY")
    other = lc.classify({}, {"target_lifecycle": "RAW", "target_folder_template": "3. Field Geology & Surface Sampling/01. Raw Data Collection/[YEAR]/01. Field Notes"},
                        ["F-1"], [], "GDA", [])
    assert other["lifecycle_rule_id"] == "LR-04" and not other["lifecycle_hold"]
    w = lc.classify({}, {"target_lifecycle": "PROCESSING", "target_folder_template": c["target_folder_template"]}, ["F-1"], [], "GDA", [])
    assert w["lifecycle_rule_id"] == "LR-04"                                             # only RAW-bound objects are held


# --- plan level (mock) -------------------------------------------------------------------------------------------
@needs_v12
def test_v12_10_plan_rows_carry_lifecycle_and_three_naming_measures(mock_project):
    plan = mock_project.load_plan()
    rows = plan["plan_rows"]
    assert all(r["lifecycle_rule_id"] for r in rows)
    assert all(r["naming_v12_physical"] in ("SOURCE_NAME_PRESERVED", "NO_ACTIVE_COPY_ORIGINAL_ARCHIVED_INTACT", "CONTROLLED_RENAME_PROPOSED")
               for r in rows)
    for r in rows:
        if r["naming_category"] == "D":
            assert r["naming_v12_logical"].startswith("LOGICAL_IDENTITY_UNRESOLVED")    # identity never invented
            assert r["naming_v12_canonical"].startswith("NOT_CANONICAL")
        if r["migration_action"].startswith("COPY") and r["lifecycle_class"] == "RAW":
            assert r["naming_v12_physical"] == "SOURCE_NAME_PRESERVED" and r["proposed_physical_filename"] == r["original_filename"]
    pp = (mock_project.mc.get("edms_governance") or {}).get("approved_portability_policy") or {}
    approved = pp.get("approval_status") == "APPROVED"
    assert plan["meta"]["policy"]["edms_governance"]["raw_physical_rename"] == ("ALLOWED_BY_APPROVED_POLICY" if approved else "FORBIDDEN")
    allowed_ids = set(pp.get("file_ids") or []) if approved else set()
    for r in rows:                                                    # an approved exception never reaches other RAW files
        if r["lifecycle_class"] == "RAW" and r["source_file_id"] not in allowed_ids:
            assert r["naming_v12_physical"] != "CONTROLLED_RENAME_PROPOSED"


@needs_v12
def test_v12_11_only_non_destructive_operations(mock_project):
    ops = {a["operation"] for a in mock_project.load_plan()["actions"]}
    assert ops <= {"copy_file", "create_folder", "create_file", "move_file", "verify_gate"}
    assert not any(a["executable"] for a in mock_project.load_plan()["actions"])


@needs_v12
def test_v12_12_approval_register_uses_g27_schema(mock_project):
    from src.governance import header
    with (mock_project.d("06_Review_and_Approval") / "APPROVAL_REGISTER.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == header(mock_project.spec, "G27")
    # only owner decisions recorded in the configuration appear; nothing is inferred and no plan approval exists yet
    pc, mc = mock_project.pc, mock_project.mc
    refs = {g["approval_ref"] for g in pc.get("owner_decisions_log") or []} | {(mc.get("master_canonical_approval") or {}).get("approval_ref")}
    expected = sum(len(g.get(k) or []) for g in pc.get("owner_decisions_log") or [] for k in ("approved", "held", "rejected"))         + (1 if (mc.get("master_canonical_approval") or {}).get("status") == "APPROVED" else 0)
    data = [dict(zip(rows[0], r)) for r in rows[1:]]
    assert len(data) == expected
    for d in data:
        assert d["approval_id"].split("#")[0] in refs and d["approver_id"] == "PROJECT_OWNER" and d["plan_sha256"] == ""


@needs_v12
def test_v12_13_register_seeds_match_catalog_exactly(mock_project):
    from src import governance as G
    spec, plan = mock_project.spec, mock_project.load_plan()
    regs = G.build_registers(spec, plan, mock_project.mc, plan["meta"], (mock_project.mc.get("master_variants_observed") or [None])[0])
    cat = {c["catalog_id"]: c for c in spec["catalog"]}
    assert set(regs) == {"G23", "G24", "G25", "G26", "G27"}
    for cid, (h, rows, fname) in regs.items():
        assert h == [f["name"] for f in cat[cid]["fields"]] and fname == cat[cid]["filename_pattern"]
        assert all(set(r) <= set(h) for r in rows)
    assert regs["G25"][1] == [] and regs["G27"][1] == []                               # no invented ownership / approval
    assert len(regs["G23"][1]) == 13 and all(r["status"] == "PROPOSED" for r in regs["G23"][1])
    assert regs["G26"][1] and all(r["status"] == "OPEN" for r in regs["G26"][1])


@needs_v12
def test_v12_14_compliance_matrix_and_edms_tests(mock_project, tmp_path):
    from src import governance as G
    from src.pipeline import load_validation
    plan = mock_project.load_plan()
    res = G.write_all(tmp_path, mock_project.spec, plan, load_validation(mock_project), mock_project.mc, plan["plan_rows"], plan["meta"],
                      None, None)
    comp = {c["principle_id"]: c for c in res["compliance"]}
    assert list(comp) == [f"Z{i}" for i in range(1, 11)]
    assert all(c["result"] in ("PASS", "PASS_STRUCTURAL", "FAIL", "REVIEW", "NOT_RUN") for c in comp.values())
    assert comp["Z2"]["result"] == "PASS" and comp["Z4"]["result"] == "PASS" and comp["Z10"]["result"] == "PASS"
    assert [t["test_id"] for t in res["edms_tests"]] == [f"E{i:02d}" for i in range(1, 17)]
    for n in ("EDMS_Z1_Z10_COMPLIANCE_MATRIX.csv", "EDMS_ACCEPTANCE_TESTS_E01_E16.csv", "EDMS_GOVERNANCE_SUMMARY.json"):
        assert (tmp_path / n).exists(), n
    assert len(list((tmp_path / "GOVERNANCE_REGISTER_SEEDS").glob("*.csv"))) == 5


def _records_with_raw_unsafe_and_planning_package():
    """MOCK trench tree matching the project rule BK-TR-001 (target RAW): a registered planning package (M-TRP), a
    'Processed' folder without evidence (LR-02) and a plain planning file (LR-04)."""
    F = "application/vnd.google-apps.folder"
    R = mock_records()
    chain = [("M-TR", "9. Trenching", "M-GDA"), ("M-TR1", "1. Raw data collection", "M-TR"), ("M-TR2", "2026", "M-TR1"),
             ("M-TR3", "Whole area", "M-TR2"), ("M-TR4", "1. Planning", "M-TR3"), ("M-TRP", "PE 11-30", "M-TR4"),
             ("M-TRO", "Output", "M-TRP"), ("M-TRQ", "Processed", "M-TR4")]
    R += [{"id": i, "name": n, "mimeType": F, "parents": [par]} for i, n, par in chain]
    R += [{"id": "M-TRX", "name": "plan.csv", "mimeType": "text/csv", "parents": ["M-TRO"], "size": 10},
          {"id": "M-TRR", "name": "README.md", "mimeType": "text/markdown", "parents": ["M-TRP"], "size": 5},
          {"id": "M-TRZ", "name": "run.csv", "mimeType": "text/csv", "parents": ["M-TRQ"], "size": 7},
          {"id": "M-TRK", "name": "lines.csv", "mimeType": "text/csv", "parents": ["M-TR4"], "size": 9}]
    for r in R:
        r.setdefault("modifiedTime", "2026-06-10T00:00:00Z")
        r.setdefault("capabilities", {"canAddChildren": True, "canEdit": True, "canMoveItemWithinDrive": True, "canCopy": True})
    return R


def _plan_with_evidence(tmp_path, evidence):
    from src import pipeline as P
    tmp_path.mkdir(parents=True, exist_ok=True)
    ws = make_workspace(tmp_path)
    ev = tmp_path / "LIFECYCLE_EVIDENCE.json"
    ev.write_text(json.dumps(evidence), encoding="utf-8")
    ws.mc["edms_governance"] = dict(ws.mc["edms_governance"], lifecycle_evidence=str(ev))
    P.step_scan(ws, scan_id="SCAN-LC", client=MockDriveClient(_records_with_raw_unsafe_and_planning_package()))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    return ws, ws.load_plan()


@needs_v12
def test_v12_15_evidence_package_is_held_and_bound_into_plan_hash(tmp_path):
    ev = {"packages": [{"package_id": "LCE-MOCK", "root_folder_id": "M-TRP", "role": "CANDIDATE_TRENCH_PLANNING_ANALYSIS",
                        "observed_lifecycle": "WORK", "evidence": [{"source_file_id": "M-TRR"}],
                        "authoritative_home_proposed": "3. Geological Interpretation & Modeling", "interface_id": "IF-ES3-07-01",
                        "evidence_status": "OBSERVED"}]}
    ws1, p1 = _plan_with_evidence(tmp_path / "a", ev)
    ws0, p0 = _plan_with_evidence(tmp_path / "b", {"packages": []})
    rows = {r["source_file_id"]: r for r in p1["plan_rows"]}
    rows0 = {r["source_file_id"]: r for r in p0["plan_rows"]}
    copied = {a["source_id"] for a in p1["actions"] if a["operation"] == "copy_file"}
    for fid in ("M-TRX", "M-TRR"):
        r = rows[fid]
        assert r["classification_rule_id"].startswith("BK-TR") and r["target_lifecycle"] == "RAW", r["reason"]
        assert r["lifecycle_rule_id"] == "LR-01" and r["lifecycle_class"] == "WORK" and r["lifecycle_package_id"] == "LCE-MOCK"
        assert r["migration_action"] == "NEEDS_REVIEW" and "LIFECYCLE_HOLD[LR-01]" in r["reason"]
        assert r["interface_id"] == "IF-ES3-07-01" and r["governance_hold"].startswith("LIFECYCLE_MISMATCH:LCE-MOCK")
        assert fid not in copied
    # without evidence: the package README is RAW-bound (no marker) and the Output file is held by the marker rule LR-02
    assert rows0["M-TRX"]["lifecycle_rule_id"] == "LR-02" and rows0["M-TRX"]["migration_action"] == "NEEDS_REVIEW"
    assert rows0["M-TRR"]["lifecycle_rule_id"] == "LR-04" and rows0["M-TRR"]["lifecycle_class"] == "RAW"
    # 'Processed' with no evidence -> LR-02 hold; a plain planning file -> LR-04 RAW, copied with its exact name
    assert rows["M-TRZ"]["lifecycle_rule_id"] == "LR-02" and rows["M-TRZ"]["migration_action"] == "NEEDS_REVIEW"
    k = rows["M-TRK"]
    assert k["lifecycle_rule_id"] == "LR-04" and k["lifecycle_class"] == "RAW" and k["governance_hold"] == ""
    assert "LIFECYCLE_HOLD" not in k["reason"]
    assert p1["meta"]["plan_hash"] != p0["meta"]["plan_hash"]                         # evidence is part of the immutable plan
    # the original is still archived intact (strict archive preservation is unchanged)
    assert any(a["operation"] == "move_file" for a in p1["actions"])


@needs_v12
@pytest.mark.parametrize("policy", [None, "APPROVED", "APPROVED_OTHER_FILES"])
def test_v12_16_raw_rename_guard_and_approved_portability_policy(tmp_path, base_config, policy):
    from src import pipeline as P
    from tests.test_token_assignments import _records
    cfg = copy.deepcopy(base_config)
    cfg["path_component_aliases"] = [{"alias_id": "PA-T", "source": "BM 12/01 ", "target": "BM 12-01", "approval_status": "APPROVED"}]
    cfg["name_overrides"] = [{"override_id": "NO-T", "file_id": "M-DRF", "name": "2026-05-27_Field_Team_Daily_Report.docx",
                              "approval_status": "APPROVED"}]
    ws = make_workspace(tmp_path, cfg)
    eg = {k: v for k, v in ws.mc["edms_governance"].items() if k != "approved_portability_policy"}   # guard tested without the active policy
    if policy:
        eg["approved_portability_policy"] = {"policy_id": "TEST-PORT", "approval_status": "APPROVED", "rule": "synthetic test policy",
                                             **({"file_ids": ["SOME-OTHER-ID"]} if policy == "APPROVED_OTHER_FILES" else {})}
    ws.mc["edms_governance"] = eg
    P.step_scan(ws, scan_id="SCAN-RG", client=MockDriveClient(_records()))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    plan = ws.load_plan()
    dr = {r["source_file_id"]: r for r in plan["plan_rows"]}["M-DRF"]
    if policy is None:
        assert dr["migration_action"] == "NEEDS_REVIEW" and dr["raw_portable_name_label"]
        assert plan["meta"]["policy"]["edms_governance"]["raw_physical_rename"] == "FORBIDDEN"
    elif policy == "APPROVED_OTHER_FILES":                              # an approved per-file exception does not extend to this file
        assert dr["migration_action"] == "NEEDS_REVIEW" and dr["naming_v12_physical"] != "CONTROLLED_RENAME_PROPOSED"
    else:
        assert dr["migration_action"] == "COPY_RENAME" and dr["proposed_physical_filename"] == "2026-05-27_Field_Team_Daily_Report.docx"
        assert dr["naming_v12_physical"] == "CONTROLLED_RENAME_PROPOSED"


@needs_v12
def test_v12_17_report_package_has_edms_folder_and_gates(mock_project):
    from src import pipeline as P
    P.step_dry_run(mock_project, show_progress=False)
    P.step_generate_skeleton(mock_project)
    out = P.step_report(mock_project)
    from pathlib import Path
    pkg = Path(out["package"]) / "10_EDMS_Governance_v1.2"
    for n in ("EDMS_Z1_Z10_COMPLIANCE_MATRIX.csv", "EDMS_ACCEPTANCE_TESTS_E01_E16.csv", "MASTER_V1.2_COMPATIBILITY_REPORT.md",
              "EDMS_GOVERNANCE_SUMMARY.json"):
        assert (pkg / n).exists(), n
    md = (pkg / "MASTER_V1.2_COMPATIBILITY_REPORT.md").read_text(encoding="utf-8")
    assert "UNCHANGED" in md and V12_CFG["master_sha256"] in md
    rd = read_json(mock_project.d("05_Migration_Plan") / "READINESS_STATUS.json")
    gates = {g["gate"]: g["status"] for g in rd["gates"]}
    assert "EDMS_LIFECYCLE_RESOLVED" in gates and "EDMS_RAW_IMMUTABILITY" in gates
    assert gates["APPROVED_FOR_EXECUTION"] == "FALSE"


def test_v12_18_multi_project_config_carries_active_master(tmp_path):
    from tests.test_project_list import rec, validate
    from src.project_list import build_project_config
    res, sha = validate(tmp_path, [rec()])
    cfg, _ = build_project_config(res["records"][0], sha, master_version="GDA_v1.2")
    assert cfg["master_version"] == "GDA_v1.2" and cfg["naming_standard_version"] == "GDA_NAMES_v1.2"
    old, _ = build_project_config(res["records"][0], sha)
    assert old["master_version"] == "GDA_v1.1"                                         # default unchanged (v1.1 callers)
