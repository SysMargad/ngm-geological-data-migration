"""Generate evidence-backed PROPOSED token assignments, path aliases and rule changes for the
BuduunKhad NEEDS_REVIEW set. Nothing here is approved; every entry is approval_status=PROPOSED.
Writes: config/project_config.json (BK-CFG-0.4, history copy), project rules (BK-1.1, history copy),
projects/BuduunKhad/02_Project_Configuration/REVIEW_RESOLUTION_EVIDENCE.csv
"""
import copy
import csv
import json
import os
import re
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(r"c:\Users\margad.p\Desktop\Folder Migration\NGM_Geological_Data_Migration_System")
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
from src.token_assignments import TokenAssignments  # noqa: E402

TODAY = "2026-12-02"
REF = "REVIEW_RESOLUTION_2026-12-02"
CFG_P = Path("config/project_config.json")
RULES_P = Path("projects/BuduunKhad/02_Project_Configuration/classification_rules.project.json")
EVID_P = Path("projects/BuduunKhad/02_Project_Configuration/REVIEW_RESOLUTION_EVIDENCE.csv")

manifest = {f["template_path"] for f in (lambda s: s if isinstance(s, list) else s.get("folders", s))(
    json.load(open("standards/folder_manifest.json", encoding="utf-8")))}


def pick(*cands):
    for c in cands:
        if c in manifest:
            return c
    raise SystemExit(f"NO TEMPLATE IN MANIFEST: {cands}")


GDA = "1. Geological Data Acquisition/"
GDA_RE = r"^1\. Geological Data Acquisition/"
MS = GDA + "1. Mapping & Sampling/"
F3 = "3. Field Geology & Surface Sampling/01. Raw Data Collection/[YEAR]"
T_FIELD_PLANS = pick(F3 + "/01. QField Source Packages/01. Field Plans")
T_FIELD_OPS = pick(F3 + "/00. Field Operations, Reporting & Camp Records")
T_MSR = pick(F3 + "/03. Master Sample Register & Chain of Custody")
T_CUSTODY = pick(F3 + "/03. Master Sample Register & Chain of Custody/Supporting Custody Documents")
T_PHOTO = pick(F3 + "/04. Sample Photo Library")
T_WORK_GEO = pick(F3 + "/06. Field-Team Working Products/01. Working Geological Maps")
T_PXRF_WORK = pick(F3 + "/06. Field-Team Working Products/03. Sampling & pXRF Working Analysis")
T_PIT_SHARED_QF = pick("8. Pitting/01. Field Data Acquisition/[YEAR]/00. Shared Field Data/03. Shared QField Returns/[PROJECT_CODE]_QField")
T_PIT_LINE = pick("8. Pitting/01. Field Data Acquisition/[YEAR]/[AREA_FOLDER]/[LINE_ID]")
T_PIT_AREA_REG = pick("8. Pitting/02. Processing & QA／QC/[YEAR]/[AREA_FOLDER]/00. Area Registers")
T_PIT_PROC = pick("8. Pitting/02. Processing & QA／QC/[YEAR]/[AREA_FOLDER]")
L42 = "4. Geochemistry/4.2 Laboratory Geochemistry"
T_LAB_ORIG = pick(L42 + "/01. Inputs & Submissions/03. Original Laboratory Results & Certificates/[LAB_FOLDER]/[YEAR]/[SUBMISSION_ID]")
T_LAB_PLAN = pick(L42 + "/01. Inputs & Submissions/01. Assay Selection & Submission Planning/[YEAR]")
T_LAB_QAQC = pick(L42 + "/02. Processing, QA／QC & Validation/[LAB_FOLDER]/02. QA／QC Review — CRM, Blank & Duplicate/[YEAR]")
T_LAB_PROC = pick(L42 + "/02. Processing, QA／QC & Validation/[LAB_FOLDER]/03. Analytical Data Processing/[YEAR]")
T_LAB_VWS = pick(L42 + "/02. Processing, QA／QC & Validation/[LAB_FOLDER]/04. Validation Workspace/[YEAR]")
RS = "2. Remote Sensing/2.1 Satellite Imagery/"
RAWSEG = "/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]"
PRCSEG = "/02. Processing & QA／QC/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]"
T_ASTER_RAW = pick(RS + "2.1.1 ASTER" + RAWSEG + "/01. Source Scenes & Metadata")
T_ASTER_PROC = pick(RS + "2.1.1 ASTER" + PRCSEG + "/02. Corrections & Processing")
T_ASTER_QA = pick(RS + "2.1.1 ASTER" + PRCSEG + "/04. QA-QC & Review")
T_S2_RAW = pick(RS + "2.1.2 Sentinel-2" + RAWSEG + "/01. Source Scenes & Metadata")
T_S2_DERIVED = pick(RS + "2.1.2 Sentinel-2" + PRCSEG + "/03. Derived Products")
T_ALOS_RAW = pick(RS + "2.1.3 ALOS PALSAR" + RAWSEG + "/01. Source Scenes & Metadata")
T_ALOS_DERIVED = pick(RS + "2.1.3 ALOS PALSAR" + PRCSEG + "/03. Derived Products")
T_GOOGLE_RAW = pick(RS + "2.1.4 Google Earth Reference Imagery" + RAWSEG + "/01. Source Scenes & Metadata")
T_OTHER_RAW = pick(RS + "2.1.9 Other Imagery" + RAWSEG + "/01. Source Scenes & Metadata")
T_OTHER_DERIVED = pick(RS + "2.1.9 Other Imagery" + PRCSEG + "/03. Derived Products")
IP = "5. Geophysics/5.2 IP & Resistivity/[INSTRUMENT_FOLDER]"
T_IP_PLAN = pick(IP + "/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]/01. Survey Plan & Readiness")
T_IP_FIELD = pick(IP + "/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]/03. Positioning & Field Logs")
T_IP_INTERP = pick(IP + "/02. Processing & QA／QC/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]/03. Gridding & Interpretation")
MAG = "5. Geophysics/5.1 Magnetics/5.1.1 MagArrow II/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]"
T_MAG_PLAN = pick(MAG + "/01. Survey Plan & Readiness", MAG + "/01. Flight Plan & Readiness", MAG)
GOV = "0. Data Governance & Control"
T_README = pick(GOV + "/0.1 README & Folder Structure")
T_INVENTORY = pick(GOV + "/0.3 Dataset Manifest & Inventory")
T_SOP_APPROVED = pick(GOV + "/0.6 SOPs & Controlled Templates/01. Approved SOPs")
T_SOP_DRAFT = pick(GOV + "/0.6 SOPs & Controlled Templates/02. Draft SOPs")
T_SOP_TEMPLATE = pick(GOV + "/0.6 SOPs & Controlled Templates/03. Controlled Templates")

cfg = json.load(open(CFG_P, encoding="utf-8"))
rules_doc = json.load(open(RULES_P, encoding="utf-8"))
assert cfg["config_version"] == "BK-CFG-0.3", cfg["config_version"]
assert rules_doc["rules_version"] == "BK-1.0", rules_doc["rules_version"]
rules = {r["rule_id"]: r for r in rules_doc["rules"]}

db = sqlite3.connect("data/migration.db")
db.row_factory = sqlite3.Row
FILES = [dict(r) for r in db.execute("select file_id,name,relative_path,mime_type,size_bytes,is_shortcut from source_files")]
BY_ID = {f["file_id"]: f for f in FILES}

evidence_rows = []


def ev(pid, kind, subject, value, evidence, refs="", question="", status="PROPOSED"):
    evidence_rows.append({"proposal_id": pid, "kind": kind, "subject": subject, "proposed_value_or_target": value,
                          "evidence": evidence, "evidence_file_ids": refs, "approval_status": status,
                          "question_for_owner": question})


# ----------------------------------------------------------------------------------- token assignments
TA = []


def ta(aid, token, match, evidence, value=None, template=None, refs="", question=""):
    a = {"assignment_id": aid, "token": token, "match": match, "evidence": evidence, "evidence_ref": refs,
         "approval_status": "PROPOSED", "proposed_on": TODAY, "proposal_ref": REF}
    if value is not None:
        a["value"] = value
    if template is not None:
        a["value_template"] = template
    TA.append(a)
    ev(aid, "TOKEN_ASSIGNMENT", token, value or f"template {template}", evidence, refs, question)


ta("TA-DATE-001", "DATE", {"path_regex": GDA_RE + r"1\. Mapping & Sampling/Daily_points_and_route/Return/(\d{4})[. ](\d{2})[. ](\d{2})(/|$)"},
   "Return day folders are named by field date (YYYY.MM.DD or 'YYYY MM DD'); value copied verbatim from the folder name, no date inferred from modified time.",
   template="{1}-{2}-{3}")
ta("TA-DATE-002", "DATE", {"path_regex": GDA_RE + r"1\. Mapping & Sampling/BK26_Qfield_Raw_data/(\d{4})(\d{2})(\d{2})_"},
   "BK26_Qfield_Raw_data folders are named by a field date range (e.g. 20260606_07). DATE = stated range start; the full range folder is preserved below the DATE folder.",
   template="{1}-{2}-{3}", question="Accept range-start date for multi-day QField folders (20260606_07, 20260608_09, 20260610_11, 20260612_13_14)?")

SGS = [("UB122895", "381519", ""), ("UB123223", "381619", ""), ("UB123224", "381619-1", ""), ("UB123225", "381619-2", ""),
       ("UB123240", "260613", ""), ("UB123241", "260613-1", ""), ("UB123242", "260613-2", ""), ("UB123243", "260613-3", ""),
       ("UB123381", "260617", ""), ("UB123382", "260617-1", ""), ("UB123383", "260617-2", ""), ("UB123384", "260617-3", ""),
       ("UB123388", "260717-4", "Client reference reads 260717-4 although received 17-Jun-26 (possible typo for 260617-4); kept verbatim.")]
for ub, sub, note in SGS:
    ta(f"TA-SUB-{ub}", "SUBMISSION_ID",
       {"path_regex": GDA_RE + r"3\. Geochemistry/1\. Raw_Data/SGS_Lab_result/" + ub + r"\.(CSV|PDF)$"},
       f"SGS certificate {ub} (CERT_ID) lists client reference {sub}; SUBMISSION_ID = client reference, CERT_ID kept as file name. {note}".strip(),
       value=sub, question=("Confirm 260717-4 (as written) or correct to 260617-4?" if note else ""))

ASTER_ID = "AST_L1B_00409052005043503"
S2_ID = "S2B_MSIL2A_20250528T043659_N0511_R033_T46TGS_20250528T065044"
K2_ID = "MSC_111127030410_28454"
ta("TA-SID-ASTER-01", "SURVEY_ID",
   {"path_regex": GDA_RE + r"(0\. Raw Data/09_Remote_Sensing_and_Satellite_Imagery/9\.1 Aster raw data/[^/]*00409052005043503|0\.1\. Processed data/ASTER_Project/)"},
   "ASTER L1B granule 00409052005043503 (acquired 2005-09-05) named in the raw HDF file names; ASTER_Project processing derives from this granule.",
   value=ASTER_ID)
ta("TA-SID-S2-01", "SURVEY_ID",
   {"path_regex": GDA_RE + r"0\. Raw Data/09_Remote_Sensing_and_Satellite_Imagery/9\.[12] [^/]+/[^/]*T46TGS"},
   "Sentinel-2 product name of the .SAFE.zip (tile T46TGS, 2025-05-28); the T46TGS raster filed under 9.1 Aster is the same tile/date.",
   value=S2_ID)
ta("TA-SID-K2-01", "SURVEY_ID",
   {"path_regex": GDA_RE + r"(0\. Raw Data|0\.1\. Processed data)/09_Remote_Sensing_and_Satellite_Imagery/9\.4\.? Kompsat2/"},
   "KOMPSAT-2 MSC scene id MSC_111127030410_28454 in every raw bundle file name; processed 9.4 rasters derive from this scene (data-room KOMPSAT2 register).",
   value=K2_ID)
ta("TA-SID-GOOGLE-01", "SURVEY_ID", {"path_regex": r"/9\.3 Google Maps Imagery/[^/]*GoogleMaps_BasemapImagery_RGB_2p4m"},
   "No provider scene id exists for Google basemap tiles; label copied from the file name (DERIVED_FROM_FILENAME).",
   value="GoogleMaps_RGB_2p4m", question="Accept file-name-derived SURVEY_ID labels for Google basemaps (no official scene id exists)?")
ta("TA-SID-GOOGLE-02", "SURVEY_ID", {"path_regex": r"/9\.3 Google Maps Imagery/[^/]*GoogleMaps_EPSG3857_0p15m"},
   "No provider scene id exists for Google basemap tiles; label copied from the file name (DERIVED_FROM_FILENAME).",
   value="GoogleMaps_RGB_0p15m", question="(same as TA-SID-GOOGLE-01)")
ta("TA-SID-GDEM-01", "SURVEY_ID", {"path_regex": r"/10_DEM_Topography_and_Terrain/ASTER-GDEM-v3_N45E096_"},
   "ASTER GDEM v3 tile N45E096 (official granule naming ASTGTMV003_N45E096); sensor confirmed by data-room DEM register.",
   value="ASTGTMV003_N45E096")
ta("TA-SID-ALOS-01", "SURVEY_ID", {"path_regex": r"/10_DEM_Topography_and_Terrain/[^/]*ALOS-PALSAR_"},
   "ALOS PALSAR 12.5 m DEM and its hillshade/slope derivatives; no granule id in file names -> label copied from file name (DERIVED_FROM_FILENAME).",
   value="ALOS-PALSAR_DEM_12p5m", question="Provide the ALOS PALSAR granule id if known; otherwise accept file-name label?")
ta("TA-SID-IP-01", "SURVEY_ID",
   {"path_regex": GDA_RE + r"2\. Geophysics/(0\. Planning/IP planning/|1\. Raw_Data/IP/|2\. Processed_Data/|3\. Deliverables/IP_3D_viewer)"},
   "IP plan documents and GIS are named BH_BT1AB_IP_*; raw line folders BT-1A-01..05 / BT-1B-01..07 match the 200 m plan line count (5+7).",
   value="BH_BT1AB_IP")
ta("TA-SID-MAG-01", "SURVEY_ID", {"path_prefix": [GDA + "2. Geophysics/0. Planning/magarrow planning/"]},
   "MagArrow planning files are named XV023222_BKH-MAG_*; rationale v05 defines flight areas BKH-MAG-01..03.",
   value="BKH-MAG")
HIST = [("TA-HIST-4186", r"/(1987_MN_L47-XIX_|2013_MN_L47-XIX_GoldOccurrenceDescriptions_[^/]*4186)", "REPORT-4186",
         "1987 V/O Technoexport L-47-XIX 1:200 000 survey; report number 4186 printed on the legend sheet and in the gold-occurrence file name."),
        ("TA-HIST-7255", r"/(2013_MN_Namalzakh_|2011_MN_Namalzakh_|XV023222_Buduunkhad_Report7255_)", "REPORT-7255",
         "2013 Namalzakh L-47-74-A 1:50 000 survey; report number 7255 printed on maps/registers; 2011 field notebook belongs to the same survey."),
        ("TA-HIST-AMS2017", r"/Regional_MetallogenicMap_", "AMS-2017",
         "National 1:500 000 metallogenic map sheet L-47-B (Talshand), AMS-2017 project (2020 map, 2021 explanatory books)."),
        ("TA-HIST-MUGZ500", r"/MUGZ500_Geomed2013_", "MUGZ500-GEOMED2013", "MUGZ-500 explanatory text pages (Geomed 2013), per file names."),
        ("TA-HIST-TUM2017", r"/[^/]*Tumurtogoo_2017", "TUMURTOGOO-2017", "Tectonic subdivision map of Mongolia (Tumurtogoo 2017), per file name.")]
for aid, rx, val, evd in HIST:
    ta(aid, "HIST_SURVEY_ID", {"path_regex": GDA_RE + r"0\. Raw Data/[^/]+" + rx}, evd, value=val)

PIT_LINES = [("1zRrMPvFgOi2rSf_gdGnBriCMFOl4zQRJ", "BK26-A1-01"), ("10A0BCMdx_giyrChI7W7vCVrMXT_ZNUPR", "BK26-A1-02"),
             ("1-DyayfjiJV-Km_Cf-r7DTkQSSLYHqVDZ", "BK26-A1-03"), ("1RLSGu4GVq3bwXjX79Dg3L12UKICn_pk7", "BK26-A1-L5"),
             ("1zpNEzLAmYv3ozpMD7_0eAxrwdZHe8Bqu", "BK26-A1-L5"), ("1DiAdVbUGQw_jdRTAzOcmSE-FTBPzO3kF", "BK26-A1-L6"),
             ("1Kgl0l9eHiETtYgixHoK-lrBdZbl50snP", "BK26-A1-L7")]
for fid, line in PIT_LINES:
    ta(f"TA-LINE-{fid[:8]}", "LINE_ID", {"file_ids": [fid]},
       f"Scanned pit log sheet; pit ids on the sheet / coordinates match pit line {line} in the 'all sampling' pit journal (pit ids preserved verbatim).",
       value=line, refs=fid)

# ----------------------------------------------------------------------------------- path aliases
ALIASES = [
    {"alias_id": "PA-001", "source": "BM 12/01 ", "target": "BM 12-01", "approval_status": "PROPOSED", "proposal_ref": REF,
     "evidence": "Trench planning run folder: '/' is not portable and trailing space is unsafe. Date label kept, separator '-'."},
    {"alias_id": "PA-002", "source": "PE 11/30", "target": "PE 11-30", "approval_status": "PROPOSED", "proposal_ref": REF,
     "evidence": "Trench planning run folder: '/' is not portable. Label kept, separator '-'."},
]
for a in ALIASES:
    ev(a["alias_id"], "PATH_ALIAS", repr(a["source"]), a["target"], a["evidence"])

# ----------------------------------------------------------------------------------- name overrides
NAME_OVERRIDES = []
for f in FILES:
    if "/Daily_Weekly_Field_Reports/" in f["relative_path"] and "/" in f["name"]:
        new = f["name"].replace("/", "-").replace(" ", "_")
        oid = f"NO-{f['file_id'][:8]}"
        NAME_OVERRIDES.append({"override_id": oid, "file_id": f["file_id"], "original_name": f["name"], "name": new,
                               "approval_status": "PROPOSED", "proposal_ref": REF,
                               "evidence": "Original name contains '/', which is not a portable file name; date and title kept."})
        ev(oid, "NAME_OVERRIDE", f["name"], new, "Original name contains '/'; physical copy needs a portable name. Original name kept in manifest.",
           f["file_id"])
assert len(NAME_OVERRIDES) == 17, len(NAME_OVERRIDES)

# ----------------------------------------------------------------------------------- rules
NEW = []
CHANGED = []


def base_rule(rid, tier, prio, domain, desc, cond, action, template=None, preserve=None, naming=None, lifecycle="RAW",
              hints=None, review=None, profile=None):
    return {"rule_id": rid, "version": "1.1", "tier": tier, "priority": prio, "domain": domain, "description": desc,
            "conditions": cond, "required_metadata": [], "required_entities": [], "required_content_evidence": None,
            "target": {"lifecycle": lifecycle, "folder_template": template, "preserve_subpath_from": preserve,
                       "naming_rule_id": naming, "catalog_id": None, "source_profile": profile, "token_hints": hints or {}},
            "bundle_policy": "KEEP_BUNDLE_INTACT", "action": action,
            "exception_policy": "SOURCE_NAME_PRESERVED_PENDING_EXCEPTION_APPROVAL" if action.startswith("COPY") else "N/A",
            "review_reason": review, "approval_status": "PROPOSED", "source_reference": f"{REF}; content evidence register"}


def add(rule, evidence, refs="", question=""):
    assert rule["rule_id"] not in rules, rule["rule_id"]
    if rule["target"]["folder_template"]:
        assert rule["target"]["folder_template"] in manifest, rule["target"]["folder_template"]
    rules[rule["rule_id"]] = rule
    NEW.append(rule["rule_id"])
    ev(rule["rule_id"], "NEW_RULE", f"{rule['action']} {json.dumps(rule['conditions'], ensure_ascii=False)[:160]}",
       rule["target"]["folder_template"] or rule["action"], evidence, refs, question)


def change(rid, evidence, question="", **kw):
    r = rules[rid]
    prev = {"action": r["action"], "target": copy.deepcopy(r.get("target"))}
    t = r["target"]
    for k, v in kw.items():
        if k in ("action", "review_reason", "tier", "priority"):
            r[k] = v
        else:
            t[k] = v
    if t.get("folder_template"):
        assert t["folder_template"] in manifest, (rid, t["folder_template"])
    r["version"] = "1.1"
    r["approval_status"] = "PROPOSED"
    r.setdefault("change_history", []).append({"from_version": "1.0", "changed_on": TODAY, "change_ref": REF, "previous": prev,
                                               "reason": evidence})
    CHANGED.append(rid)
    ev(rid, "CHANGED_RULE", f"{prev['action']} -> {r['action']}", t.get("folder_template") or r["action"], evidence, "", question)


def ids(*names_or_ids):
    return list(names_or_ids)


# safety: delete-marked / superseded / shortcut items are preserved in the archive and not copied
add(base_rule("BK-SAFE-001", 1, 5, "ARCHIVE", "Legacy folders marked delete/deletw: preserve in archive, do not copy.",
              {"path_regex": r"(?i)(^|/)(delete|deletw)(/|$)"}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
              review="Owner marked the folder for deletion; archive keeps the original, no new copy."),
    "Folders named DELETE/delete/deletw hold older ZIP returns, prompts and a superseded sample-journal copy (content checked).")
add(base_rule("BK-SAFE-002", 1, 6, "ARCHIVE", "Files whose name carries a delete marker (delete / ustgah = 'to delete').",
              {"name_regex": r"(?i)(\bdelete\b|\.zip delete$|_ustgah\b|ustgah\.)"}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
              review="Owner-marked superseded file; archive keeps the original, no new copy."),
    "Delete-marked ZIPs are superseded daily packages; '_ustgah' pit GeoPackages are superseded duplicates of shurf_N.gpkg.")
add(base_rule("BK-SAFE-003", 1, 7, "ARCHIVE", "The RC_Photos Drive shortcut: archived as an object, target not followed.",
              {"is_shortcut": True, "file_id_in": ["1j8n_Wodp2XLq-PYfGMXWvfKJ0bgp1zQ7"]}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
              review="Shortcut target is not followed (exclusion rule); the shortcut object stays in the archive."),
    "Only one shortcut (RC_Photos inside Sample_Transport_Movement/06_Photos); its target is not inspected.")

# daily QField returns / pit QField returns
change("BK-MS-005", "Pit (shurf) QField returns and the 2026-06-08 archive package are shared pit field data (no per-pit split in the source).",
       action="COPY_KEEP_ORIGINAL", folder_template=T_PIT_SHARED_QF,
       preserve_subpath_from=GDA + "1. Mapping & Sampling/Daily_points_and_route/Return/20260607 shurfs/",
       review_reason=None)
rules["BK-MS-005"]["required_entities"] = []

# QGIS_QField is one detected bundle: every member goes to one base with the structure preserved
for rid in ("BK-QG-001", "BK-QG-002", "BK-QG-003", "BK-QG-004"):
    change(rid, "QGIS_QField is detected as one bundle (285 members); split targets caused BUNDLE_SPLIT_RISK. Whole folder kept together under Field Plans with its structure.",
           action="COPY_BUNDLE", folder_template=T_FIELD_PLANS, preserve_subpath_from=MS, lifecycle="RAW", naming_rule_id="N025",
           review_reason=None)
change("BK-MS-030", "Buduunhad folder = master QGIS/QField project for field mapping: planned routes GEO01-04, camp sites, licence boundary, KOMPSAT basemap.",
       action="COPY_KEEP_ORIGINAL", folder_template=T_FIELD_PLANS, preserve_subpath_from=MS, review_reason=None)

# daily reports, mapping root files
add(base_rule("BK-MS-013", 5, 223, "3", "Daily field team reports (2026/MM/DD).",
              {"path_regex": GDA_RE + r"1\. Mapping & Sampling/Daily_Weekly_Field_Reports/\d{4}/"}, "COPY_KEEP_ORIGINAL",
              T_FIELD_OPS, MS + "Daily_Weekly_Field_Reports/", "N029"),
    "17 'Quick Daily Report' documents 2026-05-27..06-12 (content read). Note: 06/03 report carries internal date 2026/06/02.",
    question="Report 2026/06/03 states date 2026/06/02 inside - keep under 06/03 folder as filed?")
add(base_rule("BK-MS-014", 4, 60, "3", "AI interpretation note of pXRF results (not raw instrument data).",
              {"file_id_in": ["1dga2CXd8IDDHUTudZOwbjOM5qEzCLHOv"]}, "COPY_KEEP_ORIGINAL", T_PXRF_WORK, None, "N033"),
    "chatgpt 001-040.docx: AI-generated interpretation of pXRF samples 001-040; working product, not an instrument export.",
    "1dga2CXd8IDDHUTudZOwbjOM5qEzCLHOv")
add(base_rule("BK-MS-032", 4, 61, "3", "Master sample journal and sample lists (mapping root).",
              {"file_id_in": ["1KXQZRj2d6K1dhsaPGtV67XUU5jds9_QVnV9twSHxGJA", "15z0-Mt2uDPSjmYN50rhAMl5Y1W_3Z8ro"]},
              "COPY_KEEP_ORIGINAL", T_MSR, None, "N030"),
    "'all sampling' = live master sample journal (JORC/NI 43-101 template incl. pit journal); штуф-шлих-протолочек.xlsx = sample list.",
    "1KXQZRj2d6K1dhsaPGtV67XUU5jds9_QVnV9twSHxGJA;15z0-Mt2uDPSjmYN50rhAMl5Y1W_3Z8ro")
add(base_rule("BK-MS-033", 4, 62, "3", "Sample handover acts and office receipt register (custody evidence).",
              {"file_id_in": ["1lKa4FWwzZ0UM2sGbcbhoVv_YOD3W40Jk", "1AtZdXuLPz4n5lIT2CBaWQ97T_vWyyZdi", "1YWmZsi_0PaKL3Y_RQX0XVuUninRH6gLV"]},
              "COPY_KEEP_ORIGINAL", T_CUSTODY, None, "N030"),
    "Handover act 2026-07-21 (38 shlich/concentrate samples; the extension-less file is a second copy of the same act) and photo of the office sample receipt register.",
    "1lKa4FWwzZ0UM2sGbcbhoVv_YOD3W40Jk;1AtZdXuLPz4n5lIT2CBaWQ97T_vWyyZdi;1YWmZsi_0PaKL3Y_RQX0XVuUninRH6gLV")
add(base_rule("BK-MS-034", 4, 63, "3", "Processed pXRF soil table joined with coordinates.",
              {"file_id_in": ["1o7w-D8BoNR1GYW9jRRU19_DCZlqT3GgV"]}, "COPY_KEEP_ORIGINAL", T_PXRF_WORK, None, "N033"),
    "2026-06-08-BK26-227-364.xlsx: Vanta Geochem 3-beam results for BK26-227..364 joined with sample coordinates (processed working table).",
    "1o7w-D8BoNR1GYW9jRRU19_DCZlqT3GgV")
add(base_rule("BK-MS-035", 4, 64, "3", "Phase I field progress report.",
              {"file_id_in": ["1BVNJQZP9GbfZlyCrNczxQ12dOkF2X6hY"]}, "COPY_KEEP_ORIGINAL", T_FIELD_OPS, None, "N029"),
    "Buduunkhad_2026_Phase_I_report.docx: Phase I field progress report (cover + TOC read).", "1BVNJQZP9GbfZlyCrNczxQ12dOkF2X6hY")
add(base_rule("BK-GOV-001", 4, 65, "0", "Legacy folder-structure readme notes.",
              {"file_id_in": ["1U77Iu9bqOUCwYgPaWSzWvJmNaC3EKkZH", "1x2YX4pSfo1LmN5XR4uM9aeCpXNlQxHsE"]}, "COPY_KEEP_ORIGINAL",
              T_README, None, "N002", lifecycle="GOVERNANCE"),
    "Folder_Structure_Readme.txt (0. Raw Data) and Folder structure.docx (processed RS) describe the legacy folder layout.",
    "1U77Iu9bqOUCwYgPaWSzWvJmNaC3EKkZH;1x2YX4pSfo1LmN5XR4uM9aeCpXNlQxHsE")

# historical / data room
change("BK-RAW-030", "Data-room package = registers, file-content explanations and methodology describing the 79 raw inputs (content read) -> dataset inventory.",
       action="COPY_KEEP_ORIGINAL", folder_template=T_INVENTORY, preserve_subpath_from=GDA + "0. Raw Data/", lifecycle="GOVERNANCE",
       review_reason=None)
rules["BK-RAW-030"]["required_entities"] = []
add(base_rule("BK-RAW-018", 4, 66, "3", "Company hand-interpreted 1:25 000 geology map scan (working product, not legacy survey).",
              {"file_id_in": ["13_x1nfD2WOUzmZCGm_RydfbXAnms5bGj"]}, "COPY_KEEP_ORIGINAL", T_WORK_GEO, None, "N031"),
    "XV023222_Buduunkhad_SAS_HandInterpreted_GeologyMap_1-25000: company interpretation (data-room naming description confirms).",
    "13_x1nfD2WOUzmZCGm_RydfbXAnms5bGj")
add(base_rule("BK-RAW-019", 4, 67, "1", "Tectonic reference images whose source publication is not identified.",
              {"file_id_in": ["1azJVLPqSCqlvGi76Ia68L4W-y81Zk3pC", "13l6q0KjZ49xbrw131eqUfp_ukSaZgIGO"]}, "NEEDS_REVIEW",
              review="Source publication/author/year not stated in the image; HIST_SURVEY_ID cannot be assigned without inventing it."),
    "Lake Terrane literature page and terrane map with project area: no publication reference visible.",
    "1azJVLPqSCqlvGi76Ia68L4W-y81Zk3pC;13l6q0KjZ49xbrw131eqUfp_ukSaZgIGO",
    question="Which publication are 'Geological and Tectonic Characteristics of the Lake Terrane' and 'Mongolia_Tectonic_Terrane_Map...' from?")

# remote sensing
change("BK-RS-001", "Raw scene files go to the SURVEY_ID source-scene subfolder.", folder_template=T_ASTER_RAW)
change("BK-PRC-001", "ASTER_Project is one detected bundle; its 01_raw granule copy and QA-QC report stay inside the project structure under processing.",
       folder_template=T_ASTER_PROC, preserve_subpath_from=GDA + "0.1. Processed data/ASTER_Project/", lifecycle="PROCESSING")
change("BK-RS-002", "Sentinel-2 SAFE product -> source scene subfolder.", folder_template=T_S2_RAW)
change("BK-RS-003", "Google basemap rasters -> source scene subfolder.", folder_template=T_GOOGLE_RAW)
change("BK-RS-004", "KOMPSAT-2 MSC L1G bundle -> source scene subfolder.", folder_template=T_OTHER_RAW)
change("BK-PRC-002", "ASTER_Project subfolders (bands, composites, indices, threshold, layouts, interpretation, QGIS package) preserved under the processing folder.",
       folder_template=T_ASTER_PROC)
change("BK-PRC-003", "KOMPSAT-2 derived rasters (ferric index, redness index, pan-sharpened RGB).", folder_template=T_OTHER_DERIVED)
add(base_rule("BK-RS-005", 4, 70, "2", "Sentinel-2 T46TGS raster misfiled under 9.1 Aster raw data.",
              {"path_regex": r"/9\.1 Aster raw data/[^/]*T46TGS"}, "COPY_KEEP_ORIGINAL", T_S2_RAW, None, "N014", profile="P01"),
    "2025-05-28_MN_T46TGS_GeoreferencedSatelliteRaster: tile T46TGS and date match the Sentinel-2 SAFE product, not ASTER.",
    "1APp0j7uLBioGDcLOEE2lyXzOl5YAfNmP")
add(base_rule("BK-RS-006", 4, 71, "2", "Sentinel-2 derived interpretation rasters (received).",
              {"path_regex": r"/9\.2 Sentinal-2 data/[^/]*_(GeologicalInterpretation|LithologyIndex)_"}, "COPY_KEEP_ORIGINAL",
              T_S2_DERIVED, None, "N016", lifecycle="PROCESSING", profile="P01"),
    "RGB B12-B08-B03 interpretation composite and lithology index raster derived from the same T46TGS scene.")
add(base_rule("BK-RS-011", 4, 72, "2", "ASTER GDEM v3 tile (DEM sensor verified).",
              {"path_regex": r"/10_DEM_Topography_and_Terrain/ASTER-GDEM-v3_"}, "COPY_KEEP_ORIGINAL", T_ASTER_RAW, None, "N014", profile="P01"),
    "ASTER GDEM v3 N45E096 DEM and NumObservations layers; DEM register in data room confirms the source.")
add(base_rule("BK-RS-012", 4, 73, "2", "ALOS PALSAR 12.5 m DEM raw raster + sidecars.",
              {"path_regex": r"/10_DEM_Topography_and_Terrain/[^/]*ALOS-PALSAR_DEM_"}, "COPY_KEEP_ORIGINAL", T_ALOS_RAW, None, "N014", profile="P01"),
    "ALOS-PALSAR_DEM_12p5m raw raster with .tfw/.aux.xml/.ovr sidecars kept together.")
add(base_rule("BK-RS-013", 4, 74, "2", "ALOS PALSAR derived terrain products (hillshade, slope).",
              {"path_regex": r"/10_DEM_Topography_and_Terrain/[^/]*ALOS-PALSAR_(Hillshade|SlopeDeg)_"}, "COPY_KEEP_ORIGINAL",
              T_ALOS_DERIVED, None, "N016", lifecycle="PROCESSING", profile="P01"),
    "Hillshade and slope rasters are named 'Derived' and computed from the ALOS DEM.")
add(base_rule("BK-PRC-005", 4, 76, "2", "Fused raster with unknown source scenes.",
              {"file_id_in": ["16U3bxMvUcJADw52GOtdAr2kL_ctBPQYV"]}, "NEEDS_REVIEW",
              review="r_fused.tif: input sensors/scenes not documented; SURVEY_ID cannot be assigned."),
    "r_fused.tif has no metadata naming its input scenes.", "16U3bxMvUcJADw52GOtdAr2kL_ctBPQYV",
    question="Which scenes/sensors were fused into r_fused.tif?")

add(base_rule("BK-RAW-020", 4, 68, "1", "Exact duplicate of the 2013 metallogenic scheme scan (also filed under 05_Regional_Metallogeny).",
              {"file_id_in": ["11bL5dVjgULGZoNNaqe0JXdU01XaToaXR"]}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
              review="Same name and byte size (7 759 874) as the copy in 05_Regional_Metallogeny, which is copied."),
    "Both copies would land in REPORT-7255/01. Original Maps & Documents with the same name; content agent noted 'exact duplicate'.",
    "11bL5dVjgULGZoNNaqe0JXdU01XaToaXR")

# trench planning: shapefile components whose Drive MIME type is misdetected as executable (G-SAFE-004 false positive)
_tr = rules["BK-TR-001"]
add(base_rule("BK-TR-002", 1, 29, "7", "Shapefile components (.shp/.shx/.dbf) in trench planning runs whose Drive MIME looks executable.",
              {"path_prefix": _tr["conditions"]["path_prefix"], "ext_in": ["shp", "shx", "dbf"]}, "COPY_KEEP_ORIGINAL",
              _tr["target"]["folder_template"], _tr["target"]["preserve_subpath_from"], _tr["target"]["naming_rule_id"]),
    "8 .shp/.shx/.dbf files report MIME application/x-bytecode.python, x-android-dex or x-coff (Drive sniffing); they are shapefile parts of the same layers as the copied .prj/.cpg files.")

# geophysics
change("BK-GP-001", "IP survey plans, maps and planned-line GeoPackages -> survey plan & readiness.", folder_template=T_IP_PLAN)
change("BK-GP-003", "IP raw files are electrode topography/position tables per line (content read) -> positioning & field logs; line folders preserved.",
       folder_template=T_IP_FIELD)
change("BK-GP-004", "2. Processed_Data holds the geophysics planning QGIS project and planned lines v8 (planning, not processed data).",
       folder_template=T_IP_PLAN)
change("BK-GP-005", "IP 3D viewer outputs are interpretation products without an approved release -> processing/interpretation, not Validated.",
       action="COPY_KEEP_ORIGINAL", folder_template=T_IP_INTERP, preserve_subpath_from=GDA + "2. Geophysics/3. Deliverables/",
       lifecycle="PROCESSING", review_reason=None)
change("BK-GP-002", "MagArrow survey planning (report, flight area, flight plan, maps, archive) for BKH-MAG; subfolders preserved.",
       folder_template=T_MAG_PLAN, preserve_subpath_from=GDA + "2. Geophysics/0. Planning/magarrow planning/")
ev("Q-IP-INSTRUMENT", "OPEN_QUESTION", "INSTRUMENT_FOLDER (IP)", "-",
   "No IP instrument, receiver/transmitter model or contractor is named in any plan, raw table or deliverable read.",
   question="Which IP instrument/system (INSTRUMENT_FOLDER) was used for BH_BT1AB_IP?", status="OPEN")

# geochemistry / laboratory
add(base_rule("BK-GC-008", 4, 80, "4", "Google-native conversions of SGS certificate files (duplicates of PDF/CSV originals).",
              {"file_id_in": ["1FNYQAGC7EOR22iCd_WTlnaeAzzTMTYeJbPzy4zi6GWM", "1R91oGxmfH8zSwRQAWJubKz0hhijsYy2Khu8Sk6dmSkg"]},
              "ARCHIVE_ONLY", lifecycle="ARCHIVE", review="Native Google conversion of an original lab file; original PDF/CSV is copied."),
    "UB122895.PDF (Google Doc) and UB123224.CSV (Google Sheet) are conversions of the original PDF/CSV in the same folder.",
    "1FNYQAGC7EOR22iCd_WTlnaeAzzTMTYeJbPzy4zi6GWM;1R91oGxmfH8zSwRQAWJubKz0hhijsYy2Khu8Sk6dmSkg")
change("BK-LAB-001", "7. Laboratory/*/Lab results hold the same SGS files as 3. Geochemistry/1. Raw_Data/SGS_Lab_result (same names and byte sizes); UB123243 here is the older 26-Jun report without ore-grade Cu (superseded).",
       action="ARCHIVE_ONLY", folder_template=None, preserve_subpath_from=None, lifecycle="ARCHIVE",
       review_reason="Duplicate/superseded laboratory copy; authoritative copy comes from SGS_Lab_result.")
rules["BK-LAB-001"]["required_entities"] = []
add(base_rule("BK-GC-009", 4, 81, "3", "Digitised lithology polygons (working geological layer).",
              {"file_id_in": ["1qE0a8K32dtogCGFrkDiA9JDhqEOIKejo"]}, "COPY_KEEP_ORIGINAL", T_WORK_GEO, None, "N031"),
    "BH_Lithology_digitized.gpkg: 162 lithology polygons, EPSG:32647, 1:25 000 (TAS report).", "1qE0a8K32dtogCGFrkDiA9JDhqEOIKejo")
add(base_rule("BK-GC-010", 4, 82, "4", "Rock-chip lab selection/recommendation and rock sample list.",
              {"file_id_in": ["1_bTnRqLkfH_2twoSmI1iH_5i4yNQ2gxD", "1zOBJuC6twp1yZejX3c5XI1V1GHP4BibX"]}, "COPY_KEEP_ORIGINAL",
              T_LAB_PLAN, None, "N035"),
    "131 rock-chip lab recommendation and Rock_samples.xlsx (no results inside) = assay selection/planning inputs.",
    "1_bTnRqLkfH_2twoSmI1iH_5i4yNQ2gxD;1zOBJuC6twp1yZejX3c5XI1V1GHP4BibX")
add(base_rule("BK-GC-011", 4, 83, "3", "Representative rock sample photograph.",
              {"file_id_in": ["1A10bL1EtJ--Q89L-7RL6pSVbeMa7pSam"]}, "COPY_KEEP_ORIGINAL", T_PHOTO, None, "N028"),
    "Rock_sample_photo_IMG_20260614_121246.jpg: field photograph of rock samples.", "1A10bL1EtJ--Q89L-7RL6pSVbeMa7pSam")
change("BK-GC-003", "Processed rock geochemistry tables/GIS built from SGS results (UB123381 merge); subfolder kept to avoid same-name collisions of identical copies.",
       token_hints={"LAB_FOLDER": "SGS"}, preserve_subpath_from=GDA + "3. Geochemistry/2. Processed_Data/")
change("BK-GC-004", "Deliverables are SGS-based QA/QC reports, processed tables and maps without an approved release -> Validation Workspace (not Validated).",
       action="COPY_KEEP_ORIGINAL", token_hints={"LAB_FOLDER": "SGS"}, preserve_subpath_from=GDA + "3. Geochemistry/3. Deliverables/",
       lifecycle="PROCESSING", review_reason=None)
change("BK-GC-007", "BH_RockChip_QAQC_Samples_2026.xlsx = register of QA/QC insert samples (CRM/blank/duplicate) for the SGS rock-chip batches.",
       action="COPY_KEEP_ORIGINAL", folder_template=T_LAB_QAQC, token_hints={"LAB_FOLDER": "SGS"}, lifecycle="PROCESSING",
       naming_rule_id="N038", review_reason=None)
add(base_rule("BK-LAB-005", 4, 84, "4", "Duplicate copy of the 2026-08-17 heavy-mineral concentrate result.",
              {"file_id_in": ["19bW2gI2jAB1VKg5rDRXM9BT_V9xQHoPB"]}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
              review="Same name and byte size as the copy in 3.1 Mineralogy_Petrography/1. Lab_Reports."),
    "Same title and size (231 855 bytes) as 1LUFoXhYLJgWQPoQut45UtQ2N6RCMfK7d.", "19bW2gI2jAB1VKg5rDRXM9BT_V9xQHoPB")
for rid in ("BK-GC-006", "BK-LAB-003"):
    change(rid, "Heavy-mineral concentrate mineralogy (HRRG, MIN26-21 and 2026-08-17 results). No master branch fits an external concentrate lab and no submission id is stated.",
           question="Where should HRRG heavy-mineral concentrate results live (4.2 Original Laboratory Results with LAB_FOLDER=HRRG, or 8. Pitting .../07. Laboratory), and what is the HRRG submission id?",
           review_reason="HRRG concentrate mineralogy: home branch and SUBMISSION_ID need owner decision (certificate MIN26-21 is not a submission id).")

# HSE
add(base_rule("BK-HSE-002", 4, 85, "0", "Field HSE procedure v2.6 and field team roles SOP.",
              {"file_id_in": ["1RNwhfmv1z3pCGryPkXxd0MN0QUpVpsOf", "1oIU6QqtcR3558bAghA9xbn6ScASnGl7_"]}, "COPY_KEEP_ORIGINAL",
              T_SOP_APPROVED, None, "N002", lifecycle="GOVERNANCE"),
    "HSE-EXP-FIELD-001 v2.6 field HSE procedure and SOP-EXP-FIELD-001 field team roles v1 (issued versions).",
    "1RNwhfmv1z3pCGryPkXxd0MN0QUpVpsOf;1oIU6QqtcR3558bAghA9xbn6ScASnGl7_",
    question="Are HSE procedure v2.6 and roles SOP v1 approved/issued (Approved SOPs) or drafts?")
add(base_rule("BK-HSE-003", 4, 86, "0", "Camp HSE rules package v1.0.",
              {"file_id_in": ["1kkXndI6l6O2ImIFa9sunozaQIQsR3wbw"]}, "COPY_KEEP_ORIGINAL", T_SOP_DRAFT, None, "N002", lifecycle="GOVERNANCE"),
    "Camp HSE internal rules package v1.0 (fire, emergency, access, photo/video); no approval signature seen.",
    "1kkXndI6l6O2ImIFa9sunozaQIQsR3wbw")
add(base_rule("BK-HSE-004", 4, 87, "0", "Blank visitor registration / induction form.",
              {"file_id_in": ["1FGaOIDLXMOStqeZR0Q-PxKa3RByKzY-H"]}, "COPY_KEEP_ORIGINAL", T_SOP_TEMPLATE, None, "N002", lifecycle="GOVERNANCE"),
    "Visitor registration sheet v1.0 is a blank controlled form.", "1FGaOIDLXMOStqeZR0Q-PxKa3RByKzY-H")

# pits
add(base_rule("BK-PIT-003", 4, 90, "8", "Scanned handwritten pit log sheets with identified pit line.",
              {"file_id_in": [f for f, _ in PIT_LINES]}, "COPY_KEEP_ORIGINAL", T_PIT_LINE, None, "N062"),
    "7 of 8 scans matched to pit lines via pit ids / coordinates in the 'all sampling' pit journal.",
    ";".join(f for f, _ in PIT_LINES))
change("BK-PIT-001", "Remaining scan img20260821_22353249.jpg is unreadable by OCR; pit line not confirmed (likely L4).",
       question="Is img20260821_22353249.jpg the pit line BK26-A1-L4 log?",
       review_reason="Pit line not legible on the scan; LINE_ID not assigned.")
add(base_rule("BK-PIT-004", 4, 91, "8", "Typed transcription of all pit logs.",
              {"file_id_in": ["1R-zPcK4KMzz1VO5RniMne572FdyjkzJp"]}, "COPY_KEEP_ORIGINAL", T_PIT_AREA_REG, None, "N065", lifecycle="PROCESSING"),
    "Бичиглэл.docx: from-to lithology descriptions for all 14 pits (area-level register).", "1R-zPcK4KMzz1VO5RniMne572FdyjkzJp")
change("BK-PIT-002", "Pit digitisation GeoPackages and section images use their own shurfN numbering (not mapped to pit ids) -> area-level processing folder, source subfolder preserved.",
       action="COPY_KEEP_ORIGINAL", folder_template=T_PIT_PROC, preserve_subpath_from=GDA + "8.Pit/Processed data/", review_reason=None)

ev("Q-RETURN-SAME-NAME", "OPEN_QUESTION", "Return/2026.05.25/GEO-001 and 3 daily ZIPs", "-",
   "120 files are Drive re-uploads: the same folder holds 2-6 files with identical name and byte size (QField re-sync 2026-05-26/27). "
   "Checksums are not available from the connector inventory, so identity is not proven and no copy is chosen automatically.",
   question="Re-scan with Drive API (md5) to confirm duplicates, or approve: copy one per name and archive the rest?", status="OPEN")
ev("Q-UB123224-NATIVE", "OPEN_QUESTION", "UB123224 certificate bundle", "-",
   "The Google Sheets conversion of UB123224.CSV sits in the CSV/PDF certificate bundle; archiving it (BK-GC-008) splits the bundle, copying it collides with the CSV name.",
   "1R91oGxmfH8zSwRQAWJubKz0hhijsYy2Khu8Sk6dmSkg", question="Approve archiving only the Google Sheets conversion of UB123224.CSV (bundle exception)?", status="OPEN")

# --------------------------------------------------------------------------------- integrity checks
for rid in NEW + CHANGED:
    for fid in (rules[rid]["conditions"].get("file_id_in") or []):
        assert fid in BY_ID, (rid, fid)
for a in TA:
    for fid in (a["match"].get("file_ids") or []):
        assert fid in BY_ID, (a["assignment_id"], fid)
for row in evidence_rows:
    for fid in filter(None, row["evidence_file_ids"].split(";")):
        assert fid in BY_ID, (row["proposal_id"], fid)

# --------------------------------------------------------------------------------- write outputs
hist_dir = Path("config/history")
hist_dir.mkdir(exist_ok=True)
shutil.copy2(CFG_P, hist_dir / "project_config_BK-CFG-0.3.json")
cfg["token_assignments"] = TA
cfg["path_component_aliases"] = ALIASES
cfg["name_overrides"] = NAME_OVERRIDES
cfg["config_version"] = "BK-CFG-0.4"
cfg["config_history"].append({"version": "BK-CFG-0.3", "copy": "config/history/project_config_BK-CFG-0.3.json", "replaced_on": TODAY,
                              "change": "Added PROPOSED token_assignments and path_component_aliases from content review of NEEDS_REVIEW files (not approved)."})
CFG_P.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

rh = RULES_P.parent / "history"
rh.mkdir(exist_ok=True)
shutil.copy2(RULES_P, rh / "classification_rules.project_BK-1.0.json")
order = [r["rule_id"] for r in rules_doc["rules"]]
rules_doc["rules"] = [rules[i] for i in order] + [rules[i] for i in NEW]
rules_doc["rules_version"] = "BK-1.1"
rules_doc.setdefault("rules_history", []).append({"version": "BK-1.0", "copy": "history/classification_rules.project_BK-1.0.json",
                                                  "replaced_on": TODAY, "change": f"{len(NEW)} new + {len(CHANGED)} changed rules (all PROPOSED) from NEEDS_REVIEW content review"})
RULES_P.write_text(json.dumps(rules_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

# affected-file counts for token assignments / aliases
tas = TokenAssignments(cfg)
cnt = {a.aid: 0 for a in tas.items}
for f in FILES:
    for a in tas.items:
        if a.value_for(f):
            cnt[a.aid] += 1
fold = {r[0]: r[1] for r in db.execute("select name, count(*) from source_folders where name in ('BM 12/01 ','PE 11/30') group by name")}
for row in evidence_rows:
    row["matched_files"] = cnt.get(row["proposal_id"], "")
with open(EVID_P, "w", encoding="utf-8-sig", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=["proposal_id", "kind", "subject", "proposed_value_or_target", "matched_files", "evidence",
                                       "evidence_file_ids", "approval_status", "question_for_owner"])
    w.writeheader()
    w.writerows(evidence_rows)
zero = [k for k, v in cnt.items() if v == 0]
print("TA:", len(TA), "aliases:", len(ALIASES), "new rules:", len(NEW), "changed:", len(CHANGED), "evidence rows:", len(evidence_rows))
print("alias folders found:", fold)
print("TA with zero matches:", zero)
print({k: v for k, v in cnt.items()})
