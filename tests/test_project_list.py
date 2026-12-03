"""PROJECT_LIST.txt multi-project contract (13 required categories + hashing/versioning + isolated batch run).
All Drive IDs are synthetic (MOCK)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.area_model import AreaModel
from src.batch import BatchEnv, batch_plan, batch_validate, validate_list
from src.common import read_json
from src.drive_client import MockDriveClient
from src.project_list import (ProjectListError, ProjectListValidator, build_project_config, config_hash, exclusion_rules_for,
                              load_project_list, revalidate_before_execution)
from tests.conftest import ROOT, mock_records

A_ROOT, B_ROOT = "MOCKPROJA0-ROOT", "MOCKPROJB0-ROOT"
URL = "https://drive.google.com/drive/folders/{}"


def rec(key="PROJA", root=A_ROOT, **kw):
    r = {"enabled": True, "project_name": "Project A", "project_key": key, "project_abbr": key[:2], "campaigns": [{"year": 2026, "project_code": f"{key[:2]}26", "status": "ACTIVE"}],
         "source_url": URL.format(root), "root_type": "EXPLORATION_STAGE", "license_id": "XV-000001", "spatial_scope": "WHOLE_AREA",
         "whole_area_folder": "Whole Area", "subareas": [], "excluded_folder_urls": [], "notes": None}
    r.update(kw)
    return r


def write_list(tmp: Path, records, name="PROJECT_LIST.txt") -> Path:
    p = tmp / name
    p.write_text(json.dumps({"schema_version": "PROJECT_LIST-1.0", "projects": records}, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def validate(tmp, records, known=None, evidence=None):
    doc, sha = load_project_list(write_list(tmp, records))
    return ProjectListValidator(doc, sha, evidence or {}, known or {}).validate(), sha


def checks(res, i):
    return {r["check"]: r["status"] for r in res["rows"] if r["record_index"] == i}


# --- categories ---------------------------------------------------------------------------------
def test_pl01_multiple_independent_projects(tmp_path):
    res, _ = validate(tmp_path, [rec(), rec("PROJB", B_ROOT, project_name="Project B")])
    assert [r["status"] for r in res["records"]] == ["VALID", "VALID"]
    assert {r["root_id"] for r in res["records"]} == {A_ROOT, B_ROOT}


def test_pl02_disabled_records_not_processed(tmp_path):
    env = BatchEnv(ROOT, _mc(tmp_path), global_dir=tmp_path / "_GLOBAL")
    lp = write_list(tmp_path, [rec(enabled=False, source_url="not a url at all")])
    result, configs, _ = validate_list(env, lp)
    assert result["records"][0]["status"] == "SKIPPED_DISABLED" and configs == {}
    assert not env.config_path("PROJA").exists()


def test_pl03_whole_area(tmp_path):
    res, sha = validate(tmp_path, [rec()])
    cfg, conf = build_project_config(res["records"][0], sha)
    am = cfg["area_model"]
    assert am["area_mode"]["value"] == "WHOLE_AREA" and am["area_mode"]["approval_status"] == "APPROVED"
    assert am["subarea_register_status"] == "CONFIRMED_EMPTY" and am["subareas"] == [] and am["whole_area_code"]["value"] is None
    assert {a["adapter_id"]: a["approval_status"] for a in cfg["naming_adapters"]} == {"NA-WA-01": "PROPOSED", "NA-WA-02": "PROPOSED"}
    model = AreaModel.from_config(cfg)
    assert model.lookup("AREA_FOLDER")[:2] == ("Whole Area", "APPROVED")
    res2, _ = validate(tmp_path, [rec(subareas=[{"area_name": "x", "area_code": "WA", "area_folder": "x"}])])
    assert checks(res2, 0).get("WHOLE_AREA_HAS_SUBAREAS") in ("FAIL", "REVIEW")


def test_pl04_multi_area(tmp_path):
    subs = [{"area_name": "North", "area_code": "N1", "area_folder": "01. North"}, {"area_name": "South", "area_code": "S1", "area_folder": "02. South"}]
    res, sha = validate(tmp_path, [rec(spatial_scope="MULTI_AREA", whole_area_folder=None, subareas=subs)])
    assert res["records"][0]["status"] == "VALID"
    cfg, _ = build_project_config(res["records"][0], sha)
    assert cfg["naming_adapters"] == [] and len(cfg["area_model"]["subareas"]) == 2
    m = AreaModel.from_config(cfg)
    assert m.lookup("AREA_FOLDER", {"AREA_UID": "PROJA::AREA::S1"})[:2] == ("02. South", "APPROVED")
    dup, _ = validate(tmp_path, [rec(spatial_scope="MULTI_AREA", whole_area_folder=None, subareas=subs + [dict(subs[0], area_folder="03. X")])])
    assert dup["records"][0]["status"] == "INVALID" and checks(dup, 0).get("DUPLICATE_SUBAREA_AREA_CODE") == "FAIL"
    empty, _ = validate(tmp_path, [rec(spatial_scope="MULTI_AREA", whole_area_folder=None, subareas=[])])
    assert empty["records"][0]["status"] == "VALID_WITH_REVIEW" and checks(empty, 0).get("MULTI_AREA_NO_SUBAREAS") == "REVIEW"


def test_pl05_unresolved_scope(tmp_path):
    res, sha = validate(tmp_path, [rec(spatial_scope=None, whole_area_folder=None)])
    assert res["records"][0]["status"] == "VALID_WITH_REVIEW"
    cfg, _ = build_project_config(res["records"][0], sha)
    assert AreaModel.from_config(cfg).lookup("AREA_FOLDER")[1] == "MISSING"


def test_pl06_multiple_campaign_years(tmp_path):
    camps = [{"year": 2025, "project_code": "PR25", "status": "COMPLETED"}, {"year": 2026, "project_code": "PR26", "status": "ACTIVE"}]
    res, sha = validate(tmp_path, [rec(campaigns=camps)])
    cfg, _ = build_project_config(res["records"][0], sha)
    assert [c["year"]["value"] for c in cfg["campaigns"]] == [2025, 2026]
    bad, _ = validate(tmp_path, [rec(campaigns=camps + [{"year": 2026, "project_code": "PR26", "status": "ACTIVE"}])])
    assert bad["records"][0]["status"] == "INVALID" and checks(bad, 0).get("DUPLICATE_CAMPAIGN_YEAR") == "FAIL"
    yr, _ = validate(tmp_path, [rec(campaigns=[{"year": 1850, "project_code": "PR50", "status": "ACTIVE"}])])
    assert checks(yr, 0).get("CAMPAIGN_YEAR") == "FAIL"


def test_pl07_missing_optional_fields(tmp_path):
    res, sha = validate(tmp_path, [{"enabled": True, "project_key": "MINIMAL", "source_url": URL.format(A_ROOT)}])
    assert res["records"][0]["status"] == "VALID_WITH_REVIEW"
    cfg, _ = build_project_config(res["records"][0], sha)
    assert cfg["project_name"]["approval_status"] == "UNRESOLVED" and cfg["license_id"]["value"] is None
    assert cfg["campaigns"] == []


def test_pl08_duplicate_urls(tmp_path):
    res, _ = validate(tmp_path, [rec(), rec("PROJB", source_url=A_ROOT)])        # bare ID and URL of the same folder
    assert all(r["status"] == "INVALID" for r in res["records"])
    assert checks(res, 0)["DUPLICATE_PROJECT_ROOT"] == "FAIL"


def test_pl09_overlapping_roots(tmp_path):
    res, _ = validate(tmp_path, [rec(), rec("PROJB", B_ROOT)], known={"PROJA": {B_ROOT, "OTHERFOLDER1"}})
    assert res["records"][1]["status"] == "INVALID" and checks(res, 1)["OVERLAPPING_PROJECT_SCOPE"] == "FAIL"


def test_pl10_invalid_json(tmp_path):
    p = tmp_path / "PROJECT_LIST.txt"
    p.write_text('{"projects": [ {"enabled": true,, } ]}', encoding="utf-8")
    with pytest.raises(ProjectListError, match="INVALID_JSON line 1"):
        load_project_list(p)
    p.write_text('{"projects": {}}', encoding="utf-8")
    with pytest.raises(ProjectListError):
        load_project_list(p)


def test_pl11_config_conflicts_never_silently_replaced(tmp_path):
    res, sha = validate(tmp_path, [rec(license_id="XV-999999")])
    cfg, conflicts = build_project_config(res["records"][0], sha, {"license_id": "XV-000001", "project_codes": ["XX26"], "years": [2026]})
    assert cfg["license_id"]["value"] == "XV-999999" and cfg["license_id"]["approval_status"] == "CONFLICT_REVIEW"
    assert {c["field"] for c in conflicts} == {"license_id", "campaigns[0].project_code"}            # year 2026 agrees -> no conflict
    pc = cfg["campaigns"][0]["project_code"]
    assert pc["value"] == "PR26" and pc["approval_status"] == "CONFLICT_REVIEW"                       # supplied value kept, not replaced
    assert cfg["campaigns"][0]["year"]["approval_status"] == "APPROVED"


def test_pl12_project_specific_exclusions(tmp_path):
    res, sha = validate(tmp_path, [rec(excluded_folder_urls=[URL.format("MOCKPROJA0-EXCL")]), rec("PROJB", B_ROOT)])
    a, b = res["records"]
    assert a["excluded_ids"] == ["MOCKPROJA0-EXCL"] and b["excluded_ids"] == []
    cfg, _ = build_project_config(a, sha)
    ex = exclusion_rules_for(cfg)
    assert [e["folder_id"] for e in ex["excluded_roots"]] == ["MOCKPROJA0-EXCL"] and ex["excluded_roots"][0]["inspect_descendants"] is False
    own, _ = validate(tmp_path, [rec(excluded_folder_urls=[URL.format(A_ROOT)])])
    assert checks(own, 0)["EXCLUSION_IS_ROOT"] == "FAIL"


def test_pl13_unicode_mongolian_names(tmp_path):
    name = "Бүдүүн хад — Өмнөговь (Жишээ)"
    res, sha = validate(tmp_path, [rec(project_name=name, notes="Монгол тэмдэглэл")])
    cfg, _ = build_project_config(res["records"][0], sha)
    assert cfg["project_name"]["value"] == name
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    assert read_json(p)["project_name"]["value"] == name
    (tmp_path / "bom.txt").write_bytes("﻿".encode("utf-8") + write_list(tmp_path, [rec(project_name=name)]).read_bytes())
    assert load_project_list(tmp_path / "bom.txt")[0]["projects"][0]["project_name"] == name


def test_pl14_config_hash_versioning_and_revalidation(tmp_path):
    env = BatchEnv(ROOT, _mc(tmp_path), global_dir=tmp_path / "_GLOBAL")
    lp = write_list(tmp_path, [rec()])
    _, configs, _ = validate_list(env, lp)
    cfg = configs["PROJA"]
    assert config_hash(cfg) == cfg["config_sha256"] and cfg["config_version"] == f"PL-{cfg['config_sha256'][:12]}"
    p = env.config_path("PROJA")
    assert revalidate_before_execution(p, cfg["config_sha256"], {"id": A_ROOT}) == []
    assert revalidate_before_execution(p, cfg["config_sha256"], {"id": "SOMEOTHERID1"})
    lp2 = write_list(tmp_path, [rec(license_id="XV-000002")])
    _, configs2, _ = validate_list(env, lp2)
    assert configs2["PROJA"]["config_sha256"] != cfg["config_sha256"]
    assert (p.parent / "config_history" / f"PROJECT_CONFIG_{cfg['config_version']}.json").exists()
    assert revalidate_before_execution(p, cfg["config_sha256"], {"id": A_ROOT})        # old approved hash no longer matches


# --- isolated end-to-end batch run over two synthetic projects ------------------------------------------
def _mc(tmp):
    mc = read_json(ROOT / "config" / "migration_config.json")
    mc["project_workspaces"] = {k: {"project_dir": str(tmp / "ws" / k), "database": str(tmp / "db" / f"{k}.db"),
                                    "project_classification_rules": mc["project_classification_rules"]} for k in ("PROJA", "PROJB")}
    return mc


def _records_for(px: str):
    return json.loads(json.dumps(mock_records()).replace('"M-', f'"{px}-'))


def test_pl15_batch_isolated_projects(tmp_path):
    env = BatchEnv(ROOT, _mc(tmp_path), global_dir=tmp_path / "_GLOBAL")
    subs = [{"area_name": "North", "area_code": "N1", "area_folder": "01. North"}]
    lp = write_list(tmp_path, [rec(excluded_folder_urls=[URL.format("MOCKPROJA0-EXCL")]),
                               rec("PROJB", B_ROOT, project_name="Төсөл Б", spatial_scope="MULTI_AREA", whole_area_folder=None, subareas=subs,
                                   excluded_folder_urls=[URL.format("MOCKPROJB0-EXCL")]),
                               rec("PROJC", "MOCKPROJC0-ROOT", enabled=False)])
    v = batch_validate(env, lp)
    assert [r["status"] for r in v["records"]] == ["VALID", "VALID", "SKIPPED_DISABLED"]
    from src import pipeline as P
    for key, px in (("PROJA", "MOCKPROJA0"), ("PROJB", "MOCKPROJB0")):
        ws = env.workspace(key)
        ws.pc["source"]["source_root_name_expected"] = "1. Exploration Stage"
        ws.pc_path.write_text(json.dumps(ws.pc, ensure_ascii=False), encoding="utf-8")
        assert P.step_scan(ws, scan_id=f"SCAN-{key}", client=MockDriveClient(_records_for(px)))["status"] == "SCANNED"
    out = batch_plan(env, lp)
    assert out["PROJA"]["status"] == out["PROJB"]["status"] == "PLAN_GENERATED"
    assert out["PROJA"]["plan_hash"] != out["PROJB"]["plan_hash"]
    pa, pb = env.workspace("PROJA").load_plan(), env.workspace("PROJB").load_plan()
    assert all(r["source_file_id"].startswith("MOCKPROJA0-") for r in pa["plan_rows"])     # cross-project isolation
    assert all(r["source_file_id"].startswith("MOCKPROJB0-") for r in pb["plan_rows"])
    assert env.ws_paths("PROJA")["database"] != env.ws_paths("PROJB")["database"]
    assert pa["meta"]["area_model"]["area_mode"] == "WHOLE_AREA" and pb["meta"]["area_model"]["area_mode"] == "MULTI_AREA"
    assert all(not a["executable"] for a in pa["actions"] + pb["actions"])
    g = tmp_path / "_GLOBAL"
    for n in ("PROJECT_LIST_VALIDATION.csv", "GLOBAL_PROJECT_REGISTER.xlsx", "GLOBAL_PROJECT_CONFIG_INDEX.json", "GLOBAL_CONFIGURATION_ISSUES.csv"):
        assert (g / n).exists(), n
    idx = read_json(g / "GLOBAL_PROJECT_CONFIG_INDEX.json")
    assert {p["project_key"]: p.get("plan") for p in idx["projects"]}["PROJA"] == "PLAN_GENERATED"
