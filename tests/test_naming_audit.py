"""QA/QC §01 naming audit (A/B/C/D), V25 consistency, DR-01 and readiness gates.

MOCK FIXTURE NOTICE: synthetic file records and a synthetic naming-family config only; no project inventory is read.
"""
from __future__ import annotations

import copy

import pytest

from src.naming_audit import NamingAudit, consistency_errors, pattern_regex, rename_plan

COPY = ("COPY_KEEP_ORIGINAL", "COPY_RENAME", "COPY_BUNDLE")
GDA = "1. Geological Data Acquisition/"


class FakeResolver:
    def __init__(self, approved=("PROJECT_CODE",)):
        self.approved = approved

    def lookup(self, tok, hints):
        if tok == "PROJECT_CODE":
            return "XX26", "APPROVED" if tok in self.approved else "CANDIDATE"
        if tok in hints:
            return hints[tok], "CANDIDATE"
        return None, "MISSING"


def f(name, folder, fid="F1", native=False):
    rel = f"{GDA}{folder}/{name}"
    return {"file_id": fid, "name": name, "relative_path": rel, "folder_path": f"{GDA}{folder}", "folder_components": (GDA + folder).split("/"),
            "is_native": native}


def fam_cfg(**extra):
    cfg = {"naming_adapters": [{"adapter_id": "NA-WA-02", "token": "AREA_ID", "adapter_type": "AREA_ID_TO_PROJECT_CODE", "approval_status": "APPROVED"}],
           "naming_allocation_policy": {"VERSION": {"value": "v01"}, "SEQ": {"value": "001"}, "approval_status": "PROPOSED"},
           "naming_families": [
               {"family_id": "T-REP", "match": {"name_regex": r"^(\d{4})/(\d{2})/(\d{2}) Daily\.docx$"}, "category": "B", "profile": "",
                "logical_rule": "N029", "logical_pattern": "[PROJECT_CODE]_[PRODUCT_CODE]_[DATE]_v[NN].ext", "approval_status": "PROPOSED",
                "token_sources": {"PRODUCT_CODE": {"value": "DAILY-FIELD-REPORT"},
                                  "DATE": {"from": "name", "regex": r"^(\d{4})/(\d{2})/(\d{2}) ", "template": "{1}-{2}-{3}", "calendar": "DATE"}}},
               {"family_id": "T-QF", "match": {"path_regex": r"Return/[^/]+/[^/]+\.zip$"}, "category": "C", "profile": "P02", "logical_rule": "N025",
                "logical_pattern": "[AREA_ID]_QFIELD-RETURN_[DAY]_[GEOLOGIST_CODE]_[BATCH_ID]", "approval_status": "PROPOSED",
                "token_sources": {"DAY": {"from": "stem", "regex": r"^(\d{4})\.?(\d{2})\.?(\d{2})", "template": "{1}{2}{3}", "calendar": "DAY",
                                          "check_folder_date": True},
                                  "GEOLOGIST_CODE": {"from": "stem", "regex": r"(?<=[\d_.\-])([A-Za-z]{2})$", "upper": True, "map": {"AZ": "AZ"}},
                                  "BATCH_ID": {"from": "stem", "regex": r"^.+$", "portable": True}}},
           ]}
    cfg.update(extra)
    return cfg


@pytest.fixture()
def audit(spec):
    return NamingAudit(fam_cfg(), spec["naming"], FakeResolver())


def ev(audit, file, c=None, disp="COPY_KEEP_ORIGINAL", bundle=None, role="", scope="GDA"):
    return audit.evaluate(f=file, c=c or {"rule_id": "R1", "source_profile": "", "naming_rule_id": "N005"}, disp=disp, hints={},
                          bundle=bundle, bundle_role=role, scope=scope, copy_actions=COPY)


def test_b_standardize_standalone_document(audit):
    r = ev(audit, f("2026/05/27 Daily.docx", "1. Mapping & Sampling/Reports"))
    assert r["naming_category"] == "B"
    assert r["proposed_physical_name"] == "XX26_DAILY-FIELD-REPORT_2026-05-27_v01.docx"
    assert r["physical_name_changed"] and r["logical_status"] == "ALLOCATION_PROPOSED"      # v01 is a labelled allocation, not observed


def test_b_never_invents_invalid_calendar_date(audit):
    r = ev(audit, f("2026/02/30 Daily.docx", "1. Mapping & Sampling/Reports"))
    assert r["naming_category"] == "D" and "not a calendar date" in r["missing_tokens"]


def test_c_protected_package_keeps_physical_name(audit):
    r = ev(audit, f("20260529AZ.zip", "1. Mapping & Sampling/Return/2026.05.29"), bundle={"bundle_type": "SOURCE_ARCHIVE", "bundle_id": "B1", "folder_path": ""})
    assert r["naming_category"] == "C" and r["proposed_physical_name"] == "20260529AZ.zip" and not r["physical_name_changed"]
    assert r["controlled_logical_name"] == "XX26_QFIELD-RETURN_20260529_AZ_20260529AZ"       # AREA_ID via approved NA-WA-02
    assert r["logical_status"] == "PROPOSED"                                                  # unapproved family never yields APPROVED


def test_d_name_date_conflicting_with_folder_is_not_corrected(audit):
    r = ev(audit, f("20250529AZ.zip", "1. Mapping & Sampling/Return/2026 05 29"))
    assert r["naming_category"] == "D" and "conflicts with folder date" in r["missing_tokens"]


def test_d_unmapped_operator_code(audit):
    r = ev(audit, f("20260529SS.zip", "1. Mapping & Sampling/Return/2026.05.29"))
    assert r["naming_category"] == "D" and "GEOLOGIST_CODE" in r["missing_tokens"]


def test_source_revision_strings_are_not_translated(spec):
    a = NamingAudit({"naming_allocation_policy": {"VERSION": {"value": "v01"}}}, spec["naming"], FakeResolver())
    for name in ("Procedure_v2.6.docx", "Report_FINAL.docx", "Report_R3.pdf"):
        r = ev(a, f(name, "6. HSE"), c={"rule_id": "R", "source_profile": "", "naming_rule_id": "N029"})
        assert r["naming_category"] == "D", name
        assert "not translated" in r["missing_tokens"] or "PRODUCT_CODE" in r["missing_tokens"], name


def test_profile_validated_against_format(spec):
    a = NamingAudit({}, spec["naming"], FakeResolver())
    r = ev(a, f("Fieldwork_Report_2026.docx", "Reports"), c={"rule_id": "R", "source_profile": "P07", "naming_rule_id": "N029"})
    assert r["profile"] == "" and "P07 rejected" in r["profile_rejections"] and r["naming_category"] == "D"
    r = ev(a, f("correlation_map.png", "Maps"), c={"rule_id": "R", "source_profile": "P06", "naming_rule_id": "N033"})
    assert "P06 rejected" in r["profile_rejections"]
    r = ev(a, f("IMG_20260614_105135.jpg", "Photos"), c={"rule_id": "R", "source_profile": "P06", "naming_rule_id": "N028"})
    assert r["profile"] == "P06" and r["profile_basis"].startswith("RULE_VALIDATED")


def test_linked_bundle_member_never_renamed(spec):
    a = NamingAudit({}, spec["naming"], FakeResolver())
    r = ev(a, f("layer.dbf", "GIS"), disp="COPY_BUNDLE", bundle={"bundle_type": "SHAPEFILE", "bundle_id": "B2", "folder_path": GDA + "GIS",
                                                                  "anchor_name": "layer.shp"}, role="COMPANION")
    assert r["protected"] and r["profile"] == "P03" and r["proposed_physical_name"] == "layer.dbf" and r["naming_category"] in ("C", "D")


def test_non_gda_copy_is_out_of_scope_x(audit):
    r = ev(audit, f("anything.docx", "x"), scope="NON_GDA")
    assert r["naming_category"] == "X" and r["proposed_physical_name"] == "anything.docx"


def test_pattern_regex_requires_resolved_values():
    rx = pattern_regex("[PROJECT_CODE]_[PRODUCT_CODE]_[DATE]_v[NN].ext", {"PROJECT_CODE": "XX26"})
    assert rx.match("XX26_DAILY-FIELD-REPORT_2026-05-27_v01.docx")
    assert not rx.match("YY26_DAILY-FIELD-REPORT_2026-05-27_v01.docx")


def _row(cat, action, orig, prop, blockers="", rule="N029", profile="", logical="L"):
    return {"source_file_id": "S", "migration_action": action, "original_filename": orig, "proposed_physical_filename": prop, "blockers": blockers,
            "naming_rule_id": rule, "original_path": "a/" + orig, "target_folder_path": "t", "bundle_id": "",
            "_naming_audit": {"naming_category": cat, "profile": profile, "controlled_logical_name": logical, "naming_rule_applied": rule,
                              "logical_status": "PROPOSED", "naming_reason": "r", "decision_ref": ""}}


def test_v25_consistency_errors():
    assert consistency_errors(_row("B", "COPY_RENAME", "a.docx", "b.docx")) == []
    assert "CATEGORY_B_WITHOUT_COPY_RENAME" in consistency_errors(_row("B", "COPY_KEEP_ORIGINAL", "a.docx", "a.docx"))
    assert any(e.startswith("ACTION_LABEL_MISMATCH") for e in consistency_errors(_row("C", "COPY_RENAME", "a.zip", "a.zip", profile="P02")))
    assert "CATEGORY_C_BUT_PHYSICAL_NAME_CHANGED" in consistency_errors(_row("C", "COPY_KEEP_ORIGINAL", "a.zip", "b.zip", profile="P02"))
    assert "CATEGORY_D_NOT_HELD" in consistency_errors(_row("D", "COPY_KEEP_ORIGINAL", "a.x", "a.x"))
    assert consistency_errors(_row("D", "COPY_KEEP_ORIGINAL", "a.x", "a.x", blockers="NAMING_HOLD:INSUFFICIENT_EVIDENCE")) == []


def test_rename_plan_actions_match_categories():
    rp = rename_plan([_row("B", "COPY_RENAME", "a.docx", "b.docx"), _row("C", "COPY_BUNDLE", "a.zip", "a.zip", profile="P02"),
                      _row("D", "COPY_KEEP_ORIGINAL", "x", "x", blockers="NAMING_HOLD")])
    assert [r["action"] for r in rp] == ["CREATE_CONTROLLED_COPY", "KEEP_ORIGINAL", "REVIEW"]
    assert all(r["status"] != "PLANNED" for r in rp)                                          # nothing approved -> nothing PLANNED


# ---- end-to-end on the synthetic project -------------------------------------------------------------
def test_e2e_dr01_duplicates_and_readiness(tmp_path, base_config):
    from src import pipeline as P
    from src.drive_client import MockDriveClient
    from src.pipeline import load_validation
    from tests.conftest import make_workspace, mock_records
    cfg = copy.deepcopy(base_config)
    cfg["duplicate_resolution"] = {"rule_id": "DR-01", "approval_status": "PROPOSED"}
    recs = mock_records()
    dup = dict(next(r for r in recs if r["id"] == "M-F001"))
    dup.update(id="M-F001B", createdTime="2026-06-11T00:00:00Z")                              # same name, size and parent: re-upload
    recs.append(dup)
    ws = make_workspace(tmp_path, cfg)
    P.step_scan(ws, scan_id="SCAN-DR", client=MockDriveClient(recs))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    out = P.step_validate_plan(ws)
    plan = ws.load_plan()
    rows = {r["source_file_id"]: r for r in plan["plan_rows"]}
    a, b = rows["M-F001"], rows["M-F001B"]
    assert {a["duplicate_resolution"].split(":")[0], b["duplicate_resolution"].split(":")[0]} == {"PRIMARY", "SECONDARY_OF"}
    prim, sec = (a, b) if a["duplicate_resolution"] == "PRIMARY" else (b, a)
    assert sec["migration_action"] == "ARCHIVE_ONLY"                                           # never deleted, preserved in archive
    act = next(x for x in plan["actions"] if x["operation"] == "copy_file" and x["source_id"] == prim["source_file_id"])
    assert any(bl.startswith("DUPLICATE_RESOLUTION_NOT_APPROVED") for bl in act["blockers"])
    assert any("md5Checksum of every member equal" in v for v in act["verification"])
    checks = {c["check_id"]: c["status"] for c in load_validation(ws)["checks"]}
    assert checks["V25"] == "PASS"
    rd = out["readiness"]
    assert rd["READY_FOR_APPROVAL"] == "FALSE" and rd["APPROVED_FOR_EXECUTION"] == "FALSE"
    assert rd["CAPABILITIES_VERIFIED"] == "FAIL"                                               # no executor identity configured
    assert rd["BUNDLE_VALIDATED"] in ("PARTIAL", "FAIL")                                       # openability never assumed
    assert not any(x["executable"] for x in plan["actions"])
