"""Final pre-migration correction: evidence registers, logical-dataset equivalence, DR-01 checksum split, native objects in bundles.

MOCK FIXTURE NOTICE: synthetic file records, a synthetic evidence register and synthetic checksums only; no project inventory is read.
"""
from __future__ import annotations

import copy
import csv

import pytest

from src.bundle_detector import detect_bundles
from src.naming_audit import NamingAudit
from tests.test_naming_audit import COPY, GDA, FakeResolver, ev, f

REG = {"register_id": "EVR-T", "key_regex": r"^s[-_ ]?0*(\d+)((?:-\d+)*)[-_ ]?(?:x)?$", "key_template": "{1}{2}", "key_int_groups": [1],
       "status": "PROPOSED", "entries": {"7": {"sample_id": "S-007", "day": "20260606", "basis": "table A row 2"},
                                         "8": {"sample_id": "S-008", "day": None, "ambiguous": "days 20260606,20260607"}}}


def reg_cfg(**fam_extra):
    fam = {"family_id": "T-PH", "match": {"path_regex": r"Photos/"}, "category": "C", "profile": "P06", "logical_rule": "N028",
           "logical_pattern": "[SAMPLE_ID]_[VIEW_CODE]_[DAY]_[SEQ].ext", "approval_status": "PROPOSED",
           "token_sources": {"SAMPLE_ID": {"from": "stem", "regex": "^.+$", "register": "EVR-T", "register_field": "sample_id"},
                             "DAY": {"from": "stem", "regex": "^.+$", "register": "EVR-T", "register_field": "day"},
                             "VIEW_CODE": {"value": "SAMPLE"}}, **fam_extra}
    return {"naming_allocation_policy": {"SEQ": {"value": "001"}, "approval_status": "PROPOSED"}, "evidence_registers": [REG],
            "naming_families": [fam]}


def test_register_lookup_resolves_sample_and_day(spec):
    a = NamingAudit(reg_cfg(), spec["naming"], FakeResolver())
    out = ev(a, f("S07X.jpg", "Photos"))
    assert out["naming_category"] == "C" and out["controlled_logical_name"] == "S-007_SAMPLE_20260606_001.jpg"
    assert "register EVR-T[7]" in out["evidence"]


def test_register_missing_or_ambiguous_key_is_never_guessed(spec):
    a = NamingAudit(reg_cfg(), spec["naming"], FakeResolver())
    miss = ev(a, f("S09X.jpg", "Photos"))
    amb = ev(a, f("S08X.jpg", "Photos"))
    assert miss["naming_category"] == "D" and "not found in register" in miss["missing_tokens"]
    assert amb["naming_category"] == "D" and "ambiguous" in amb["missing_tokens"]


def test_withdrawn_register_is_not_used(spec):
    cfg = reg_cfg()
    cfg["evidence_registers"] = [{**REG, "status": "WITHDRAWN"}]
    out = ev(NamingAudit(cfg, spec["naming"], FakeResolver()), f("S07X.jpg", "Photos"))
    assert out["naming_category"] == "D"


def test_name_size_mtime_identity_shares_dataset_only_for_identical_copies(spec):
    a = NamingAudit(reg_cfg(logical_identity="NAME_SIZE_MTIME"), spec["naming"], FakeResolver())
    x = {**f("S07X.jpg", "Photos/a", fid="A"), "size_bytes": 10, "modified_time": "t1"}
    y = {**f("S07X.jpg", "Photos/b", fid="B"), "size_bytes": 10, "modified_time": "t1"}
    z = {**f("S07X.jpg", "Photos/c", fid="C"), "size_bytes": 11, "modified_time": "t1"}
    ids = [ev(a, r)["logical_dataset_id"] for r in (x, y, z)]
    assert ids[0] == ids[1] != ids[2]


def test_equivalence_key_links_zip_and_redelivery(spec):
    from tests.test_naming_audit import fam_cfg
    cfg = fam_cfg()
    for fam in cfg["naming_families"]:
        if fam["family_id"] == "T-QF":
            fam.update(equivalence_group="QR", equivalence_key="{AREA_ID}|{DAY}|{GEOLOGIST_CODE}|{BATCH_ID}")
    a = NamingAudit(cfg, spec["naming"], FakeResolver())
    p = ev(a, f("20260610AZ.zip", "Return/2026.06.10", fid="P"))
    q = ev(a, f("20260610AZ.zip", "Return/2026 06 10", fid="Q"))
    r = ev(a, f("20260611AZ.zip", "Return/2026.06.11", fid="R"))
    assert p["controlled_logical_name"] == q["controlled_logical_name"]
    assert p["logical_dataset_id"] == q["logical_dataset_id"] != r["logical_dataset_id"]


def test_native_google_object_is_not_a_byte_bundle_member():
    def rec(fid, name, native=False):
        return {"file_id": fid, "name": name, "relative_path": f"{GDA}Lab/{name}", "parent_id": "P", "extension": name.rsplit(".", 1)[-1],
                "is_native": 1 if native else 0}
    bundles, members = detect_bundles([rec("pdf", "UB1.PDF"), rec("csv", "UB1.CSV"), rec("gs", "UB1.CSV", native=True)])
    assert any(b["bundle_type"] == "LAB_CERTIFICATE_PAIR_CANDIDATE" for b in bundles)
    assert "gs" not in {m["file_id"] for m in members}
    assert {"pdf", "csv"} <= {m["file_id"] for m in members}


# ---- DR-01 checksum register end to end ---------------------------------------------------------------
def _dr01(tmp_path, base_config, md5s):
    from src import pipeline as P
    from src.drive_client import MockDriveClient
    from tests.conftest import make_workspace, mock_records
    cfg = copy.deepcopy(base_config)
    cfg["duplicate_resolution"] = {"rule_id": "DR-01", "approval_status": "PROPOSED", "checksum_register": str(tmp_path / "DUP_CK.csv")}
    recs = mock_records()
    dup = dict(next(r for r in recs if r["id"] == "M-F001"))
    dup.update(id="M-F001B", createdTime="2026-06-11T00:00:00Z")
    recs.append(dup)
    ws = make_workspace(tmp_path, cfg)
    with (tmp_path / "DUP_CK.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["file_id", "md5", "file_status"])
        w.writeheader()
        for fid, m in zip(("M-F001", "M-F001B"), md5s):
            w.writerow({"file_id": fid, "md5": m or "", "file_status": "HASHED" if m else "NOT_DOWNLOADED"})
    P.step_scan(ws, scan_id="SCAN-DR", client=MockDriveClient(recs))
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    plan = ws.load_plan()
    return plan, {r["source_file_id"]: r for r in plan["plan_rows"]}


def _copy_blockers(plan, fid):
    return [b for x in plan["actions"] if x["operation"] == "copy_file" and x["source_id"] == fid for b in x["blockers"]]


def test_dr01_identical_checksums_merge_without_unverified_blocker(tmp_path, base_config):
    plan, rows = _dr01(tmp_path, base_config, ["aa", "aa"])
    prim = next(r for r in rows.values() if r["duplicate_resolution"] == "PRIMARY")
    assert rows["M-F001B" if prim["source_file_id"] == "M-F001" else "M-F001"]["migration_action"] == "ARCHIVE_ONLY"
    bl = _copy_blockers(plan, prim["source_file_id"])
    assert "DUPLICATE_CHECKSUM_UNVERIFIED" not in bl and any(b.startswith("DUPLICATE_RESOLUTION_NOT_APPROVED") for b in bl)


def test_dr01_different_checksums_are_never_merged(tmp_path, base_config):
    plan, rows = _dr01(tmp_path, base_config, ["aa", "bb"])
    for fid in ("M-F001", "M-F001B"):
        assert rows[fid]["migration_action"] == "NEEDS_REVIEW"                                 # held, not excluded
        assert "DUPLICATE_CONTENT_DIFFERS" in rows[fid]["reason"]


def test_dr01_unmeasured_member_keeps_unverified_blocker(tmp_path, base_config):
    plan, rows = _dr01(tmp_path, base_config, ["aa", None])
    prim = next(r for r in rows.values() if r["duplicate_resolution"] == "PRIMARY")
    assert "DUPLICATE_CHECKSUM_UNVERIFIED" in _copy_blockers(plan, prim["source_file_id"])


def test_previous_plan_is_snapshotted_before_overwrite(tmp_path, base_config):
    import json as _json
    from src.pipeline import snapshot_previous_plan
    from tests.conftest import make_workspace
    ws = make_workspace(tmp_path, copy.deepcopy(base_config))
    (ws.d("05_Migration_Plan") / "_PLAN_STATE.json").write_text(_json.dumps({"meta": {"plan_version": "P-OLD"}}), encoding="utf-8")
    (ws.d("05_Migration_Plan") / "FILE_MIGRATION_PLAN.csv").write_text("a\n1\n", encoding="utf-8")
    assert snapshot_previous_plan(ws, "P-OLD") is None                                      # same plan: nothing to preserve
    dest = snapshot_previous_plan(ws, "P-NEW")
    assert dest is not None and (dest / "05_Migration_Plan" / "FILE_MIGRATION_PLAN.csv").exists()
    assert "05_Migration_Plan/FILE_MIGRATION_PLAN.csv" in (dest / "SHA256SUMS.txt").read_text(encoding="utf-8")
    assert snapshot_previous_plan(ws, "P-NEW2") is None                                     # existing history is never overwritten


def test_bundle_gate_uses_link_check_and_never_passes_untested(tmp_path, base_config):
    from src import readiness as RD
    plan, _ = _dr01(tmp_path, base_config, ["aa", "aa"])
    val = {"validation_status": "PASS", "checks": []}
    ok = {"bundle_link_check": {"checked_at": "T", "projects_total": 3, "live_tests": 1,
                                "dependencies_after_migration": {"PRESERVED": 10, "ALREADY_BROKEN_IN_SOURCE": 2}}}
    bad = {"bundle_link_check": {**ok["bundle_link_check"], "dependencies_after_migration": {"PRESERVED": 9, "BROKEN_BY_MIGRATION": 1}}}
    g_ok = {g["gate"]: g for g in RD.evaluate(plan, val, base_config, ok)["gates"]}["BUNDLE_VALIDATED"]
    g_bad = {g["gate"]: g for g in RD.evaluate(plan, val, base_config, bad)["gates"]}["BUNDLE_VALIDATED"]
    assert g_ok["status"] in ("PARTIAL", "FAIL") and "links preserved=10" in g_ok["detail"]
    assert g_bad["status"] == "FAIL"
