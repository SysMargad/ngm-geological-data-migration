"""Evidence-backed token assignments, path-component aliases and name overrides (project configuration).

PROPOSED values must give the reviewer a concrete destination while keeping the copy blocked;
only APPROVED values make a copy executable. Assignments never override a rule-supplied value.
"""
from __future__ import annotations

import copy

import pytest

from src.drive_client import MockDriveClient
from src.token_assignments import TokenAssignments
from tests.conftest import _d, _f, make_workspace, mock_records


def _file(rel, fid="F1"):
    return {"file_id": fid, "relative_path": rel, "name": rel.rsplit("/", 1)[-1]}


# 11. Unknown entity handling (per-item assignments) ------------------------------------------
def test_11c_token_assignment_values_and_approval():
    cfg = {"token_assignments": [
        {"assignment_id": "TA-D1", "token": "DATE", "match": {"path_regex": r"/Return/(\d{4})[. ](\d{2})[. ](\d{2})(/|$)"},
         "value_template": "{1}-{2}-{3}", "approval_status": "PROPOSED"},
        {"assignment_id": "TA-D2", "token": "DATE", "match": {"path_prefix": ["A/Return/"]}, "value": "1999-01-01", "approval_status": "APPROVED"},
        {"assignment_id": "TA-S1", "token": "SUBMISSION_ID", "match": {"file_ids": ["F9"]}, "value": "381519", "approval_status": "APPROVED"},
    ]}
    ta = TokenAssignments(cfg)
    hints, used = ta.apply(_file("A/Return/2026.05.25/GEO-001/x.gpkg"), {})
    assert hints["DATE"] == "2026-05-25" and "DATE__approved" not in hints and used == ["TA-D1"]   # first match wins, PROPOSED stays candidate
    hints, used = ta.apply(_file("A/Return/2026 05 29/x.zip"), {})
    assert hints["DATE"] == "2026-05-29"
    hints, used = ta.apply(_file("A/Return/misc/x.zip"), {})
    assert hints["DATE"] == "1999-01-01" and hints["DATE__approved"] == "true" and used == ["TA-D2"]
    hints, used = ta.apply(_file("A/Return/2026.05.25/x.zip"), {"DATE": "2026-01-01"})
    assert hints["DATE"] == "2026-01-01" and used == []                                              # never overrides the rule value
    hints, used = ta.apply(_file("B/UB1.CSV", "F9"), {})
    assert hints == {"SUBMISSION_ID": "381519", "SUBMISSION_ID__approved": "true"} and used == ["TA-S1"]
    assert ta.apply(_file("B/UB1.CSV", "F8"), {}) == ({}, [])                                         # no evidence -> nothing invented


def test_11d_alias_components():
    ta = TokenAssignments({"path_component_aliases": [
        {"alias_id": "PA-1", "source": "BM 12/01 ", "target": "BM 12-01", "approval_status": "PROPOSED"},
        {"alias_id": "PA-2", "source": "PE 11/30", "target": "PE 11-30", "approval_status": "APPROVED"}]})
    assert ta.alias_components(["BM 12/01 ", "Output"]) == (["BM 12-01", "Output"], ["PA-1"])
    assert ta.alias_components(["PE 11/30", "x"]) == (["PE 11-30", "x"], [])
    assert ta.alias_components(["other"]) == (["other"], [])


# 17. Path collision / portability: aliases and name overrides in the planner -------------------
def _records():
    R = mock_records()
    R += [_d("M-TR", "9. Trenching", "M-GDA"), _d("M-TR1", "1. Raw data collection", "M-TR"), _d("M-TR2", "2026", "M-TR1"),
          _d("M-TR3", "Whole area", "M-TR2"), _d("M-TR4", "1. Planning", "M-TR3"), _d("M-TRB", "BM 12/01 ", "M-TR4"),
          _f("M-TRF", "trench_plan.csv", "M-TRB", size=321),
          _f("M-DRF", "2026/05/27 Field_Team_Daily_Report.docx", "M-DR",
             "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 4321)]
    return R


@pytest.mark.parametrize("status", ["PROPOSED", "APPROVED"])
def test_17b_alias_and_name_override_in_plan(tmp_path, base_config, status):
    from src import pipeline as P
    cfg = copy.deepcopy(base_config)
    cfg["path_component_aliases"] = [{"alias_id": "PA-T", "source": "BM 12/01 ", "target": "BM 12-01", "approval_status": status}]
    cfg["name_overrides"] = [{"override_id": "NO-T", "file_id": "M-DRF", "name": "2026-05-27_Field_Team_Daily_Report.docx",
                              "approval_status": status}]
    ws = make_workspace(tmp_path, cfg)
    P.step_scan(ws, scan_id="SCAN-TA", client=MockDriveClient(_records()))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    plan = ws.load_plan()
    rows = {r["source_file_id"]: r for r in plan["plan_rows"]}
    tr, dr = rows["M-TRF"], rows["M-DRF"]
    # unsafe source folder name never reaches a target path; the alias does
    assert tr["migration_action"] in ("COPY_KEEP_ORIGINAL", "COPY_BUNDLE"), tr["reason"]
    assert "/BM 12-01" in tr["target_folder_path"] and "BM 12/01" not in tr["target_folder_path"]
    from tests.conftest import IS_V12
    if IS_V12:
        # GDA_v1.2 Z2 / §11A: an active RAW copy keeps the exact source name; an override (even APPROVED under v1.1) is not a
        # portability policy -> no rename, no active copy until a portability adapter is approved; the portable name is a label only
        assert dr["migration_action"] == "NEEDS_REVIEW", dr["reason"]
        assert "RAW_SOURCE_NAME_UNSAFE_PORTABILITY_ADAPTER_REQUIRED" in dr["reason"]
        assert dr["raw_portable_name_label"] == "2026-05-27_Field_Team_Daily_Report.docx"
        assert dr["original_filename"] == "2026/05/27 Field_Team_Daily_Report.docx"
        assert "M-DRF" not in {a["source_id"] for a in plan["actions"] if a["operation"] == "copy_file"}
        assert not any(r["migration_action"] == "COPY_RENAME" and r["lifecycle_target_v12"] == "RAW" for r in plan["plan_rows"])
        return
    # the unportable name is replaced only by the configured override; original kept as metadata.
    # A changed physical name is always labelled COPY_RENAME (QA/QC: action labels reconcile with actual name changes)
    assert dr["migration_action"] == "COPY_RENAME", dr["reason"]
    assert dr["naming_category"] == "B"
    assert dr["original_filename"] == "2026/05/27 Field_Team_Daily_Report.docx"
    copies = {a["source_id"]: a for a in plan["actions"] if a["operation"] == "copy_file"}
    assert copies["M-DRF"]["destination_name"] == "2026-05-27_Field_Team_Daily_Report.docx"
    tr_bl = " ".join(copies["M-TRF"]["blockers"])
    dr_bl = " ".join(copies["M-DRF"]["blockers"])
    if status == "PROPOSED":
        assert "PATH_ALIAS:PA-T" in tr_bl and "NAME_OVERRIDE:NO-T" in dr_bl     # concrete path shown, copy still blocked
    else:
        assert "PATH_ALIAS" not in tr_bl and "NAME_OVERRIDE" not in dr_bl


def test_17c_unportable_name_without_override_needs_review(tmp_path, base_config):
    from src import pipeline as P
    cfg = copy.deepcopy(base_config)
    cfg["name_overrides"] = []
    cfg["naming_families"] = []          # no controlled name from any source -> the unsafe original cannot be used
    ws = make_workspace(tmp_path, cfg)
    P.step_scan(ws, scan_id="SCAN-TA2", client=MockDriveClient(_records()))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    row = next(r for r in ws.load_plan()["plan_rows"] if r["source_file_id"] == "M-DRF")
    assert row["migration_action"] == "NEEDS_REVIEW" and "UNSAFE_PHYSICAL_FILENAME" in row["reason"]
