"""Prompt §29 categories 5-8, 14-18, 30 (synthetic MOCK Drive only)."""
from __future__ import annotations

import zipfile

from src.bundle_detector import detect_bundles
from src.drive_client import ConnectorExportClient, MockDriveClient
from src.duplicate_detector import detect_duplicates
from src.folder_generator import StagingBuilder, build_skeleton, verify_zip
from tests.conftest import EXCL_ID, ROOT_ID, _d, _f, make_workspace, mock_records, scan_mock


# 5. Exclusion root handling ---------------------------------------------------------------
def test_05_excluded_root_is_opaque(fresh_ws):
    client = MockDriveClient(mock_records())
    scan_mock(fresh_ws, client)
    ex = fresh_ws.db.query("SELECT * FROM excluded_roots")
    assert [e["folder_id"] for e in ex] == [EXCL_ID] and ex[0]["descendants_inspected"] == 0
    assert not any(c[0] == "list" and c[1] in (EXCL_ID, "M-EXSUB") for c in client.calls)        # never listed
    ids = {r["file_id"] for r in fresh_ws.db.query("SELECT file_id FROM source_files")}
    assert not ids & {"M-SECRET", "M-SECRET2"}


def test_05b_excluded_root_moves_intact_and_is_never_copied(mock_project):
    plan = mock_project.load_plan()
    arch = [a for a in plan["archive"] if a["source_object_id"] == EXCL_ID]
    # strict preservation: the excluded folder travels inside the intact GDA move (same parent, never moved or inspected on its own)
    assert arch and arch[0]["action"] == "CARRIED_INTACT_IN_PARENT_MOVE_OPAQUE" and arch[0]["descendants_inspected"] == 0
    assert not any(a["operation"] == "move_file" and a["source_id"] == EXCL_ID for a in plan["actions"])
    assert not any(a["operation"] == "copy_file" and a["source_id"] in (EXCL_ID, "M-SECRET") for a in plan["actions"])


# 6. Exclusion bypass through shortcuts -----------------------------------------------------
def test_06_shortcut_into_excluded_not_followed(fresh_ws):
    client = MockDriveClient(mock_records())
    scan_mock(fresh_ws, client)
    sc = fresh_ws.db.query("SELECT * FROM source_files WHERE file_id='M-SC'")[0]
    assert sc["is_shortcut"] and sc["shortcut_target_id"] == EXCL_ID
    assert not any(c[0] == "get" and c[1] == EXCL_ID for c in client.calls)
    plan_row_action = None
    from src import pipeline as P
    P.step_resolve_entities(fresh_ws)
    P.step_plan(fresh_ws)
    plan_row_action = next(r for r in fresh_ws.load_plan()["plan_rows"] if r["source_file_id"] == "M-SC")["migration_action"]
    assert plan_row_action == "NEEDS_REVIEW"


# 7. Pagination ----------------------------------------------------------------------------------
def test_07_pagination_and_transient_retry(fresh_ws, tmp_path):
    client = MockDriveClient(mock_records())
    client.fail_list_once.add("M-MS")                          # 503 on first listing -> retried
    res = scan_mock(fresh_ws, client)                          # page_size=3 forces many pages
    assert res.files == 19 and res.coverage_status == "COMPLETE"
    assert sum(1 for c in client.calls if c[0] == "list" and c[1] == "M-MS" and c[2]) >= 1   # continuation tokens used
    import json
    pages = []
    recs = [r for r in mock_records() if r["id"] != ROOT_ID]
    for i in range(0, len(recs), 7):
        p = tmp_path / f"page_{i:03d}.json"
        p.write_text(json.dumps({"files": recs[i:i + 7], "nextPageToken": "x" if i + 7 < len(recs) else None}), encoding="utf-8")
        pages.append(p)
    cc = ConnectorExportClient([str(tmp_path / "page_*.json")])
    got, nxt = [], None
    while True:
        items, nxt = cc.list_children("M-B1", nxt, page_size=1)
        got += items
        if not nxt:
            break
    assert {g["id"] for g in got} == {"M-F001", "M-F002"}


# 8. Inventory idempotency -----------------------------------------------------------------------
def test_08_inventory_idempotent(fresh_ws):
    scan_mock(fresh_ws, scan_id="S1")
    a = fresh_ws.db.query("SELECT file_id, relative_path, size_bytes FROM source_files ORDER BY file_id")
    scan_mock(fresh_ws, scan_id="S1")             # resume same scan
    scan_mock(fresh_ws, scan_id="S2")             # new scan
    b = fresh_ws.db.query("SELECT file_id, relative_path, size_bytes FROM source_files ORDER BY file_id")
    assert a == b and len(b) == 19
    assert fresh_ws.db.scalar("SELECT COUNT(*) FROM source_files WHERE inventory_status='NOT_SEEN_IN_LATEST_SCAN'") == 0


# 14. GIS sidecar preservation -------------------------------------------------------------
def test_14_shapefile_sidecars_one_bundle(mock_project):
    rows = {r["source_file_id"]: r for r in mock_project.load_plan()["plan_rows"]}
    shp = [rows[i] for i in ("M-SHP", "M-SHX", "M-DBF", "M-PRJ")]
    assert len({r["bundle_id"] for r in shp}) == 1 and shp[0]["bundle_id"]
    assert {r["migration_action"] for r in shp} == {"COPY_BUNDLE"}
    assert len({r["target_folder_path"] for r in shp}) == 1
    assert all(r["proposed_physical_filename"] == r["original_filename"] for r in shp)       # never renamed individually


def test_14b_missing_required_member_is_review():
    files = [{"file_id": "a", "name": "x.shp", "relative_path": "F/x.shp", "parent_id": "F", "extension": "shp"},
             {"file_id": "b", "name": "x.prj", "relative_path": "F/x.prj", "parent_id": "F", "extension": "prj"}]
    bundles, _ = detect_bundles(files)
    assert bundles[0]["bundle_type"] == "SHAPEFILE" and bundles[0]["integrity_status"] == "REVIEW"


# 15. QField / QGIS bundle preservation ------------------------------------------------------------
def test_15_qgis_project_bundle_and_package_structure(mock_project):
    rows = {r["source_file_id"]: r for r in mock_project.load_plan()["plan_rows"]}
    q = [rows["M-F009"], rows["M-F010"]]
    assert q[0]["bundle_id"] == q[1]["bundle_id"] and q[0]["bundle_type"] == "QGIS_QFIELD_PROJECT"
    assert q[0]["target_folder_path"] == q[1]["target_folder_path"]
    pkg = [rows["M-F006"], rows["M-F007"]]
    assert {r["migration_action"] for r in pkg} == {"COPY_BUNDLE"}
    assert all("XV023222_Buduunkhad_QField_Complete_AllOutputs_MasterPackage_20260610/00_Package_Metadata" in r["target_folder_path"] for r in pkg)


# 16. Duplicate checksum handling ---------------------------------------------------------------
def test_16_duplicates_checksum_vs_name_size():
    base = {"is_shortcut": 0, "is_native": 0, "checksum_type": "MD5"}
    files = [{**base, "file_id": "1", "name": "a.csv", "size_bytes": 10, "checksum": "abc", "relative_path": "X/a.csv"},
             {**base, "file_id": "2", "name": "b.csv", "size_bytes": 10, "checksum": "abc", "relative_path": "Y/b.csv"},
             {**base, "file_id": "3", "name": "c.csv", "size_bytes": 5, "checksum": None, "relative_path": "X/c.csv"},
             {**base, "file_id": "4", "name": "c.csv", "size_bytes": 5, "checksum": None, "relative_path": "Y/c.csv"},
             {**base, "file_id": "5", "name": "c.csv", "size_bytes": 6, "checksum": None, "relative_path": "Z/c.csv"}]
    rows = detect_duplicates(files, {"1": "B1", "2": "B2"})
    by = {}
    for r in rows:
        by.setdefault(r["match_basis"], set()).add(r["file_id"])
    assert by["CHECKSUM_MATCH"] == {"1", "2"} and by["NAME_SIZE_MATCH"] == {"3", "4"}
    assert "5" in by["SAME_NAME_DIFFERENT_SIZE"]
    assert all("RETAIN_ALL_ORIGINALS" in r["recommendation"] for r in rows)            # never auto-deleted
    assert any("DIFFERENT_BUNDLE_CONTEXT" in r["recommendation"] for r in rows if r["file_id"] == "1")


def test_16b_unverified_duplicates_are_still_copied(mock_project):
    rows = {r["source_file_id"]: r for r in mock_project.load_plan()["plan_rows"]}
    assert rows["M-F001"]["duplicate_status"].startswith("NAME_SIZE_MATCH")
    assert rows["M-F001"]["migration_action"] == rows["M-F003"]["migration_action"] == "COPY_KEEP_ORIGINAL"


# 17. Path collision detection ------------------------------------------------------------------
def test_17_destination_collision_goes_to_review(tmp_path):
    ws = make_workspace(tmp_path)
    recs = mock_records() + [_d("M-FGD2", "Field_Geological_Daily_Reports", "M-DR"),      # same-named sibling folder (legal in Drive)
                             _f("M-C1", "Report.docx", "M-FGD", "application/msword", 10),
                             _f("M-C2", "report.docx", "M-FGD2", "application/msword", 11)]  # case-insensitive clash at target
    scan_mock(ws, MockDriveClient(recs))
    from src import pipeline as P
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    rows = {r["source_file_id"]: r for r in ws.load_plan()["plan_rows"]}
    flagged = [rows[i] for i in ("M-C1", "M-C2") if rows[i]["migration_action"] == "NEEDS_REVIEW" and "COLLISION" in rows[i]["reason"]]
    assert len(flagged) == 2
    assert P.step_validate_plan(ws)["validation_status"] == "PLAN_VALID"                    # V10: no collision among copies


# 18. Mandatory template generation + 30. staging ZIP integrity --------------------------------------
def test_18_30_skeleton_zip(mock_project, spec, tmp_path):
    plan = mock_project.load_plan()
    b = StagingBuilder(spec["master"]["gda_root"], "TEST")
    counts = build_skeleton(b, plan, spec, f"{mock_project.label}/{spec['master']['gda_root']}")
    planned_m = sum(1 for e in plan["catalog_plan"] if e["status"].startswith("PLANNED") and e["target_path"])
    from tests.conftest import EXPECT
    assert counts["mandatory_registers"] == planned_m > 0 and counts["schema_templates"] == EXPECT["catalog"]
    tops = {d.split("/")[1] for d in b.dirs if d.count("/") >= 1 and d.startswith(spec["master"]["gda_root"] + "/")}
    assert len(tops) == 10
    assert all(f"_HANDOVER/TEMPLATES/{e['domain_code']}/{e['template_filename']}" in b.files for e in spec["catalog"])
    ver = b.write_zip(tmp_path / "pkg.zip")
    assert ver["status"] == "PASS" and ver["crc_ok"] and not ver["scripts_in_zip"] and not ver["placeholder_entries"]
    with zipfile.ZipFile(tmp_path / "pkg.zip") as z:
        assert sorted(z.namelist()) == sorted(b.entry_names())
    b.files[next(iter(b.files))] = b"tampered"
    assert verify_zip(tmp_path / "pkg.zip", b)["status"] == "FAIL"
    try:
        b.add_file("x/[YEAR]/a.csv", b"", "t")
        raise AssertionError("placeholder accepted")
    except ValueError:
        pass


def test_30b_generate_skeleton_step_tree_matches(mock_project):
    from src import pipeline as P
    out = P.step_generate_skeleton(mock_project)
    assert out["status"] == "PASS" and out["tree_matches_entries"] and out["crc_ok"]
