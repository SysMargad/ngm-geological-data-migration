"""Shared fixtures.

MOCK FIXTURE NOTICE: every Drive object used by the tests below is SYNTHETIC (IDs such as
"M-ROOT", "M-F001"). Folder names mirror the layout patterns the project rules expect so the
real rule set can be exercised, but no test reads or writes real project inventory or Drive.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common import read_json  # noqa: E402
from src.database import Database  # noqa: E402
from src.drive_client import MockDriveClient  # noqa: E402
from src.master_parser import load_spec  # noqa: E402
from src.pipeline import Workspace  # noqa: E402

FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
CAPS_F = {"canAddChildren": True, "canEdit": True, "canMoveItemWithinDrive": True}
CAPS_D = {"canCopy": True, "canEdit": True, "canMoveItemWithinDrive": True}
ROOT_ID, GDA_ID, EXCL_ID = "M-ROOT", "M-GDA", "M-EXCL"


def _f(i, name, parent, mime="text/csv", size=100, **kw):
    r = {"id": i, "name": name, "mimeType": mime, "parents": [parent], "size": size, "modifiedTime": "2026-06-10T00:00:00Z", "capabilities": CAPS_D}
    r.update(kw)
    return r


def _d(i, name, parent):
    return {"id": i, "name": name, "mimeType": FOLDER, "parents": [parent], "capabilities": CAPS_F}


def mock_records() -> list[dict]:
    """Synthetic source tree (MOCK)."""
    R = [{"id": ROOT_ID, "name": "1. Exploration Stage", "mimeType": FOLDER, "parents": [], "capabilities": CAPS_F},
         _d(GDA_ID, "1. Geological Data Acquisition", ROOT_ID),
         _d(EXCL_ID, "0. MOCK_Exploration_Work_Flow", GDA_ID),
         _f("M-SECRET", "inside_excluded.docx", EXCL_ID, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
         _d("M-EXSUB", "sub", EXCL_ID), _f("M-SECRET2", "deep.csv", "M-EXSUB"),
         _d("M-MS", "1. Mapping & Sampling", GDA_ID),
         _d("M-PX", "pXRF_FieldReadings", "M-MS"), _d("M-RV", "RawData_Bk26_vantaXRF", "M-PX"), _d("M-B1", "BK26-131-184", "M-RV"),
         _f("M-F001", "chemistry-840502-2026-06-03-09-37-45.csv", "M-B1", size=1234),
         _f("M-F002", "chemistry-840502-2026-06-03-10-00-00.csv", "M-B1", size=2222),
         _d("M-B2", "BK26-185-200", "M-RV"),
         _f("M-F003", "chemistry-840502-2026-06-03-09-37-45.csv", "M-B2", size=1234),   # same name+size as M-F001 (duplicate candidate)
         _d("M-DR", "Daily_Weekly_Field_Reports", "M-MS"), _d("M-FGD", "Field_Geological_Daily_Reports", "M-DR"),
         _f("M-F004", "2026_05_24_XV-023222_Field_survey_info.docx", "M-FGD",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 5000),
         _f("M-NAT", "Field notes 2026", "M-FGD", "application/vnd.google-apps.document", None),
         _d("M-DPR", "Daily_points_and_route", "M-MS"), _d("M-PLAN", "Plan", "M-DPR"),
         _f("M-F005", "05.31.zip", "M-PLAN", "application/zip", 9000),
         _d("M-RET", "Return", "M-DPR"), _d("M-R0609", "2026.06.09", "M-RET"),
         _d("M-PKG", "XV023222_Buduunkhad_QField_Complete_AllOutputs_MasterPackage_20260610", "M-R0609"),
         _d("M-META", "00_Package_Metadata", "M-PKG"),
         _f("M-F006", "INPUT_RAW_ZIP_MANIFEST.csv", "M-META", size=300), _f("M-F007", "PACKAGE_README.txt", "M-META", "text/plain", 50),
         _d("M-SAMP", "Sampling", "M-MS"), _d("M-TRN", "XV023222_Buduunkhad_Sample_Transport_Movement", "M-SAMP"),
         _f("M-F008", "XV023222_Buduunkhad_Protolochek_ugaalgiin_journal.xlsx", "M-TRN",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", 7000),
         _d("M-QG", "QGIS_QField", "M-MS"), _d("M-QB", "QGIS brief package", "M-QG"),
         _f("M-F009", "brief_qfield.qgs", "M-QB", "application/octet-stream", 800), _f("M-F010", "brief.gpkg", "M-QB", "application/octet-stream", 900),
         _d("M-RAW", "0. Raw Data", GDA_ID), _f("M-F011", "Folder_Structure_Readme.txt", "M-RAW", "text/plain", 10),
         _d("M-LB", "01_License_boundary", "M-RAW"),
         _f("M-SHP", "boundary.shp", "M-LB", "application/octet-stream", 400), _f("M-SHX", "boundary.shx", "M-LB", "application/octet-stream", 40),
         _f("M-DBF", "boundary.dbf", "M-LB", "application/octet-stream", 60), _f("M-PRJ", "boundary.prj", "M-LB", "text/plain", 5),
         {"id": "M-SC", "name": "link_to_workflow", "mimeType": SHORTCUT, "parents": ["M-MS"],
          "shortcutDetails": {"targetId": EXCL_ID, "targetMimeType": FOLDER}, "capabilities": CAPS_D},
         _d("M-GIM", "3. Geological Interpretation & Modeling", ROOT_ID), _d("M-TGT", "1. Targeting", "M-GIM"),
         _f("M-F012", "rank.png", "M-TGT", "image/png", 3000),
         _f("M-F013", "Folder Structure (3).docx", ROOT_ID, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 100)]
    return R


# The suite runs against the ACTIVE migration config (GDA_v1.2, MIG-CFG-1.2). Set NGM_TEST_CONFIG to another config file
# (e.g. config/history/migration_config_MIG-CFG-1.1.json) to re-run the identical suite on that baseline.
import os  # noqa: E402

MIGRATION_CONFIG = ROOT / os.environ.get("NGM_TEST_CONFIG", "config/migration_config.json")
MASTER_VERSION = read_json(MIGRATION_CONFIG).get("master_version_expected") or "GDA_v1.1"
IS_V12 = MASTER_VERSION == "GDA_v1.2"
# master content per version (parsed counts; v1.1 values are the original literals of this suite)
EXPECT = {"GDA_v1.1": {"catalog": 309, "classes": {"M": 128, "S": 123, "C": 58}, "sheets_extra": []},
          "GDA_v1.2": {"catalog": 314, "classes": {"M": 133, "S": 123, "C": 58}, "sheets_extra": ["22_EDMS_v1.2"]}}[MASTER_VERSION]


@pytest.fixture(scope="session")
def spec():
    return load_spec(ROOT / read_json(MIGRATION_CONFIG)["standards_dir"])


@pytest.fixture(scope="session")
def base_config():
    return read_json(ROOT / "config" / "project_config.json")


def make_workspace(tmp: Path, cfg: dict | None = None) -> Workspace:
    mc = read_json(MIGRATION_CONFIG)
    for k in ("standards_dir", "master_file", "generic_classification_rules", "project_classification_rules", "entity_evidence"):
        mc[k] = str(ROOT / mc[k])
    mc["connector_pages"] = []
    mc["package_name"] = "MOCK_Migration_Planning"
    pc = copy.deepcopy(cfg or read_json(ROOT / "config" / "project_config.json"))
    pc["source"].update({"source_root_id": ROOT_ID, "gda_branch_id": GDA_ID, "shared_drive_id": None,
                         "source_root_name_observed": "1. Exploration Stage", "source_root_name_expected": "1. Exploration Stage"})
    pcp = tmp / "PROJECT_CONFIG.json"
    pcp.write_text(json.dumps(pc, ensure_ascii=False), encoding="utf-8")
    ex = tmp / "EXCLUSION_RULES.json"
    ex.write_text(json.dumps({"excluded_roots": [{"folder_id": EXCL_ID}]}), encoding="utf-8")
    return Workspace(root=ROOT, mc=mc, pc=pc, pc_path=pcp, project_dir=tmp / "project", db_path=tmp / "mock.db", exclusion_path=ex)


def scan_mock(ws: Workspace, client: MockDriveClient | None = None, scan_id: str = "SCAN-MOCK-1"):
    from src.inventory_scanner import InventoryScanner
    client = client or MockDriveClient(mock_records())
    return InventoryScanner(ws.db, client, ws.pk, ROOT_ID, ws.excluded_ids, ws.label, page_size=3).scan(scan_id)


@pytest.fixture(scope="session")
def mock_project(tmp_path_factory):
    """Scanned + planned + validated synthetic project (shared, read-only for tests)."""
    from src import pipeline as P
    tmp = tmp_path_factory.mktemp("mockproj")
    ws = make_workspace(tmp)
    assert P.step_scan(ws, scan_id="SCAN-MOCK-1", client=MockDriveClient(mock_records()))["status"] == "SCANNED"
    P.step_resolve_entities(ws)
    P.step_plan(ws)
    P.step_validate_plan(ws)
    return ws


@pytest.fixture()
def fresh_ws(tmp_path):
    return make_workspace(tmp_path)


@pytest.fixture()
def db(tmp_path):
    return Database(tmp_path / "t.db")
