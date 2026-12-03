"""Prompt §29 categories 1-4, 9-13 (+ WHOLE_AREA / MULTI_AREA area model)."""
from __future__ import annotations

import copy
import io

import pytest
from openpyxl import load_workbook

from tests.conftest import EXPECT, IS_V12, MIGRATION_CONFIG, ROOT
from src.area_model import AreaConfigError, AreaModel
from src.classification_engine import ClassificationEngine
from src.common import read_json
from src.folder_generator import register_bytes, template_fields
from src.folder_mapper import TokenResolver
from src.naming_engine import NEVER_AUTO_TOKENS, NamingEngine

FW = "QA／QC"


# 1. Master manifest parsing --------------------------------------------------------------------
def test_01_master_manifest_counts(spec):
    m = spec["master"]
    if IS_V12:
        assert m["master_version"] == "GDA_v1.2"
    else:
        assert m["master_version"].startswith("GDA_v1.1") or "1.1" in str(m["master_version"])
    assert len(spec["folders"]) == 882
    assert sum(1 for f in spec["folders"] if f["is_static"]) == 202
    roots = sorted(f["template_path"] for f in spec["folders"] if f["depth"] == 1)
    assert len(roots) == 10 and all(any(r.startswith(f"{i}. ") for r in roots) for i in range(10))
    assert len(spec["naming"]["n_rules"]) == 86 and len(spec["naming"]["cat_rules"]) == EXPECT["catalog"]
    assert len(m["acceptance_tests"]) == 35 and m["acceptance_tests"][0]["test_id"] == "A01"
    assert len(m["fixed_control_names"]) == 22


def test_01b_parser_is_deterministic(spec, tmp_path):
    from src.master_parser import parse_master, write_outputs
    mc = read_json(MIGRATION_CONFIG)
    s = parse_master(ROOT / mc["master_file"], mc.get("master_known_defects"))      # the active master (v1.1 file under the v1.1 config)
    write_outputs(s, tmp_path)
    again = read_json(tmp_path / "folder_manifest.json")["folders"]
    assert [f["template_path"] for f in again] == [f["template_path"] for f in spec["folders"]]
    assert read_json(tmp_path / "MASTER_SPEC.json")["counts"] == spec["master"]["counts"]


# 2. Catalog extraction and schema preservation ------------------------------------------------
def test_02_catalog_classes_and_schema(spec):
    cat = spec["catalog"]
    assert len(cat) == EXPECT["catalog"]
    cls = {c: sum(1 for e in cat if e["class"] == c) for c in "MSC"}
    assert cls == EXPECT["classes"]
    assert len({e["catalog_id"] for e in cat}) == EXPECT["catalog"]
    for e in cat:
        assert e["fields"], e["catalog_id"]
        names = [f["name"] for f in template_fields(e)]
        assert names[: len(e["fields"])] == [f["name"] for f in e["fields"]]     # exact master order kept
        assert len(names) == len(set(names))


def test_02b_register_bytes_csv_and_xlsx(spec):
    csv_e = next(e for e in spec["catalog"] if e["format"] == "csv")
    data = register_bytes(csv_e).decode("utf-8-sig")
    assert data.splitlines()[0].split(",") == [f["name"] for f in template_fields(csv_e)]
    assert len(data.splitlines()) == 1        # header only: no fabricated rows
    x_e = next(e for e in spec["catalog"] if e["format"] == "xlsx")
    wb = load_workbook(io.BytesIO(register_bytes(x_e)))
    assert wb.sheetnames[:2] == ["DATA", "DICTIONARY"]
    assert [c.value for c in wb["DATA"][1]] == [f["name"] for f in template_fields(x_e)]
    assert all(c.value is None for row in wb["DATA"].iter_rows(min_row=2) for c in row)   # header only


# 3. Fullwidth QA／QC -----------------------------------------------------------------------------
def test_03_fullwidth_qaqc_preserved(spec, mock_project):
    paths = [f["template_path"] for f in spec["folders"]]
    assert any(FW in p for p in paths)
    assert not any("QA/QC" in p for p in paths)          # never converted to a path separator
    plan = mock_project.load_plan()
    qa_targets = [r["target_folder_path"] for r in plan["plan_rows"] if FW in (r["target_folder_path"] or "")]
    assert qa_targets and all("QA/QC" not in t for t in qa_targets)
    assert not any("QA/QC" in t["target_path"] or t["target_path"].endswith("/QA") for t in plan["target_folders"])


# 4. Dynamic scope resolution (WHOLE_AREA / MULTI_AREA / UNRESOLVED) ------------------------------
def test_04_whole_area_resolution(base_config):
    pending = copy.deepcopy(base_config)
    for a in pending["naming_adapters"]:
        a["approval_status"] = "PROPOSED"
    tr = TokenResolver(pending)
    r = tr.resolve("7. Trenching/01. Field Data Acquisition/[YEAR]/[AREA_FOLDER]/01. Planning")
    assert "Whole Area" in r.path and "AREA_FOLDER" not in r.unresolved
    qf = "8. Pitting/01. Field Data Acquisition/[YEAR]/[AREA_FOLDER]/03. QField Returns/[AREA_ID]_QField"
    assert "AREA_ID" in tr.resolve(qf).unresolved          # adapter NA-WA-02 PROPOSED -> stays unresolved
    v, basis, note = AreaModel.from_config(pending).lookup("AREA_CODE")
    assert v is None and basis == "MISSING" and note.startswith("WHOLE_AREA_ADAPTER_PENDING")
    assert "Whole Area" not in tr.resolve("0. Data Governance & Control/0.2 Project & Subarea Register").path
    # approved adapters: AREA_ID -> PROJECT_CODE, no artificial area code is ever inserted
    approved = copy.deepcopy(pending)
    for a in approved["naming_adapters"]:
        a["approval_status"] = "APPROVED"
    r3 = TokenResolver(approved).resolve(qf)
    assert "AREA_ID" not in r3.unresolved and "NA-WA-02" in r3.adapters
    code = approved["campaigns"][0]["project_code"]["value"]
    assert r3.template.endswith("[AREA_ID]_QField") and (r3.values.get("PROJECT_CODE") in (None, code))
    assert "-WA" not in (r3.path or "") and "_WA_" not in (r3.path or "")
    v, basis, note = AreaModel.from_config(approved).lookup("AREA_CODE")
    assert v is None and basis == "ADAPTED" and note == "NA-WA-01"


def test_04b_multi_area_and_unresolved(base_config):
    cfg = copy.deepcopy(base_config)
    ok = {"approval_status": "APPROVED", "evidence_status": "USER_SUPPLIED", "value": None}
    cfg["area_model"] = {"area_mode": {**ok, "value": "MULTI_AREA"}, "project_has_subareas": {**ok, "value": True},
                         "subarea_register_status": "PROVIDED",
                         "subareas": [{"area_uid": "X::AREA::N1", "area_code": {**ok, "value": "N1"}, "area_name": {**ok, "value": "North"},
                                       "area_folder": {**ok, "value": "North Block"}}]}
    cfg["naming_adapters"] = []
    am = AreaModel.from_config(cfg)
    assert am.lookup("AREA_FOLDER", {"AREA_UID": "X::AREA::N1"})[:2] == ("North Block", "APPROVED")
    assert am.lookup("AREA_FOLDER")[1] == "MISSING"        # no hint -> never guessed
    cfg2 = copy.deepcopy(cfg)
    cfg2["area_model"]["subareas"].append(copy.deepcopy(cfg["area_model"]["subareas"][0]))
    with pytest.raises(AreaConfigError):
        AreaModel.from_config(cfg2)
    cfg3 = copy.deepcopy(cfg)
    cfg3["area_model"] = {"area_mode": {**ok, "value": "UNRESOLVED_SCOPE"}}
    assert AreaModel.from_config(cfg3).lookup("AREA_FOLDER")[1] == "MISSING"
    bad = copy.deepcopy(base_config)
    bad["area_model"]["subareas"] = [{"area_code": {"value": "WA"}}]
    with pytest.raises(AreaConfigError):                  # WHOLE_AREA must not carry artificial subareas
        AreaModel.from_config(bad)


def test_04c_approved_adapter_only_changes_area_tokens(base_config):
    cfg = copy.deepcopy(base_config)
    for a in cfg["naming_adapters"]:
        a["approval_status"] = "APPROVED"
    am = AreaModel.from_config(cfg)
    out, applied = am.adapt_template("[AREA_ID]_SUBAREA-BOUNDARY_v[NN].ext")
    assert out == "[PROJECT_CODE]_SUBAREA-BOUNDARY_v[NN].ext" and applied
    out2, _ = am.adapt_template("[PROJECT_CODE]-[AREA_CODE]-TR001_[DATE].csv")
    assert "[AREA_CODE]" not in out2 and "WA" not in out2


# 9/10. Classification precedence & conflicts -------------------------------------------------
def _rule(rid, tier, prio, action, tmpl, **cond):
    return {"rule_id": rid, "version": "1", "tier": tier, "priority": prio, "conditions": cond, "action": action,
            "approval_status": "PROPOSED", "target": {"folder_template": tmpl}}


F = {"file_id": "x", "name": "a.csv", "relative_path": "A/B/a.csv", "extension": "csv", "mime_type": "text/csv"}


def test_09_precedence_lower_tier_wins():
    eng = ClassificationEngine([_rule("G-1", 6, 10, "COPY_KEEP_ORIGINAL", "T/generic", path_prefix="A/"),
                                _rule("P-1", 2, 50, "COPY_KEEP_ORIGINAL", "T/project", path_prefix="A/B/")])
    r = eng.classify(F)
    assert r["rule_id"] == "P-1" and r["method"] == "DETERMINISTIC_RULE" and "G-1" in r["shadowed_rule_ids"]


def test_10_conflicting_rules_go_to_review():
    eng = ClassificationEngine([_rule("P-1", 2, 50, "COPY_KEEP_ORIGINAL", "T/one", path_prefix="A/"),
                                _rule("P-2", 2, 50, "COPY_KEEP_ORIGINAL", "T/two", ext_in=["csv"])])
    r = eng.classify(F)
    assert r["method"] == "CONFLICT" and r["proposed_action"] == "NEEDS_REVIEW" and set(r["conflict_rule_ids"].split(",")) == {"P-1", "P-2"}
    assert ClassificationEngine([]).classify(F)["proposed_action"] == "NEEDS_REVIEW"
    with pytest.raises(ValueError):
        ClassificationEngine([_rule("D", 1, 1, "DELETE", "x")])


# 11. Unknown entity handling ---------------------------------------------------------------
def test_11_unknown_entities_never_invented(base_config, mock_project):
    tr = TokenResolver(base_config)
    r = tr.resolve("5. Geophysics/5.2 IP & Resistivity/[INSTRUMENT_FOLDER]/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]")
    assert {"SURVEY_ID", "INSTRUMENT_FOLDER"} <= set(r.unresolved) and not r.executable
    ents = read_json(mock_project.d("02_Project_Configuration") / "ENTITY_RESOLUTION.json")
    assert len(ents["areas"]) == 1 and ents["areas"][0]["area_code"] is None      # no artificial area code
    plan = mock_project.load_plan()
    for row in plan["plan_rows"]:
        assert "[" not in (row["target_folder_path"] or "")        # executable paths never contain placeholders


# 12. Naming rule matching ------------------------------------------------------------------
def test_12_naming_rule_matching(spec, base_config):
    ne = NamingEngine(spec["naming"], base_config)
    name, missing = ne.controlled_name("N006", {"PROJECT_KEY": ("BUDUUNKHAD", "CANDIDATE")}, "kmz")
    assert name is None and "PROJECT_KEY(CANDIDATE)" in missing and "NN" in missing
    # every non-auto token APPROVED -> only never-auto tokens (VERSION/SEQ/DATE/NN...) can remain missing
    for rule in spec["naming"]["n_rules"]:
        if rule["canonical_pattern"].startswith(("NO_CANONICAL", "EXACT_")) or set(rule["required_tokens"]) & {"AREA_ID", "AREA_CODE", "AREA_FOLDER"}:
            continue
        vals = {t: (f"V{t[:3]}", "APPROVED") for t in rule["required_tokens"] if t not in NEVER_AUTO_TOKENS}
        name, missing = ne.controlled_name(rule["rule_id"], vals, "csv")
        never = set(rule["required_tokens"]) & NEVER_AUTO_TOKENS
        if never:
            assert name is None and set(missing) <= never, rule["rule_id"]
        else:
            assert missing == [] and "[" not in name, rule["rule_id"]
    pending = copy.deepcopy(base_config)
    for a in pending["naming_adapters"]:
        a["approval_status"] = "PROPOSED"
    n, miss = NamingEngine(spec["naming"], pending).controlled_name("N007", {"NN": ("01", "APPROVED")}, "kml")
    assert n is None and any(m.startswith("AREA_ID(WHOLE_AREA_ADAPTER_PENDING") for m in miss)
    approved = copy.deepcopy(pending)
    for a in approved["naming_adapters"]:
        a["approval_status"] = "APPROVED"
    n, miss = NamingEngine(spec["naming"], approved).controlled_name("N007", {"NN": ("01", "APPROVED")}, "kml")
    assert not any(m.startswith("AREA_ID") for m in miss)      # NA-WA-02 approved: AREA_ID no longer blocks


# 13. Native Google object titles -------------------------------------------------------------
def test_13_native_titles_kept(mock_project):
    plan = mock_project.load_plan()
    nat = next(r for r in plan["plan_rows"] if r["source_file_id"] == "M-NAT")
    assert nat["is_native"] in (True, 1, "TRUE")
    assert nat["proposed_physical_filename"] == "Field notes 2026"       # no extension appended, no rename
    assert nat["source_size_bytes"] in (None, "")
