"""Build generic + BuduunKhad classification rule JSON files.

Every folder_template is validated against standards/folder_manifest.json; the build fails if a
template does not exist verbatim in the master manifest (no invented destinations).
Rules are emitted with approval_status=PROPOSED: they require user approval before execution.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = {f["template_path"] for f in json.loads((ROOT / "standards/folder_manifest.json").read_text(encoding="utf-8"))["folders"]}
QA = "QA／QC"
G = "1. Geological Data Acquisition/"
FG = "3. Field Geology & Surface Sampling"
RAW3 = f"{FG}/01. Raw Data Collection/[YEAR]"


def rule(rid, tier, prio, domain, desc, cond, action, lifecycle=None, template=None, naming=None, profile=None, catalog=None,
         preserve=None, required_tokens_note=None, reason=None, ref="GDA_v1.1 §10/§13 legacy routing; user prompt §13", hints=None):
    if template and template not in MANIFEST:
        sys.exit(f"Template not in master manifest: {template!r} (rule {rid})")
    return {
        "rule_id": rid, "version": "1.0", "tier": tier, "priority": prio, "domain": domain, "description": desc,
        "conditions": cond, "required_metadata": [], "required_entities": required_tokens_note or [],
        "required_content_evidence": None,
        "target": {"lifecycle": lifecycle, "folder_template": template, "preserve_subpath_from": preserve,
                   "naming_rule_id": naming, "catalog_id": catalog, "source_profile": profile, "token_hints": hints or {}},
        "bundle_policy": "KEEP_BUNDLE_INTACT", "action": action,
        "exception_policy": "SOURCE_NAME_PRESERVED_PENDING_EXCEPTION_APPROVAL" if action.startswith("COPY") else "N/A",
        "review_reason": reason, "approval_status": "PROPOSED", "source_reference": ref,
    }


generic = [
    rule("G-SAFE-001", 1, 10, "*", "Shortcut objects are recorded, never followed (exclusion-bypass protection).",
         {"is_shortcut": True}, "NEEDS_REVIEW", reason="Shortcut target not followed/verified; decide reference handling.", ref="Prompt §02.3/§10; master §04A.3"),
    rule("G-SAFE-002", 1, 20, "*", "Legacy deletion/staging markers require a human decision.",
         {"path_regex": r"(?i)(^|/)(delete|deletw)(/|$)"}, "NEEDS_REVIEW", reason="Item is inside a legacy folder marked delete/deletw.", ref="Prompt §06 no automatic deletion"),
    rule("G-SAFE-003", 1, 21, "*", "Filename carries a legacy delete marker.",
         {"name_regex": r"(?i)(\bdelete\b|\.zip delete$)"}, "NEEDS_REVIEW", reason="Filename contains a delete marker.", ref="Prompt §06"),
    rule("G-SAFE-004", 1, 30, "*", "Compiled/executable binaries are preserved in the archive only.",
         {"ext_in": ["pyc", "dex", "exe", "dll", "bat", "cmd", "ps1", "so"], "mime_in_any": ["application/x-coff", "application/x-android-dex", "application/x-bytecode.python"]},
         "ARCHIVE_ONLY", lifecycle="ARCHIVE", reason="Executable/compiled artefact; never copied to the active geological structure.", ref="Master §04A.3, §11"),
    rule("G-SAFE-005", 1, 31, "*", "Source scripts are registered as evidence and preserved in the archive (not executed, not copied).",
         {"ext_in": ["py", "ipynb", "r", "sh", "js", "vbs"]}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
         reason="Pre-existing script retained as source evidence only (master §04A.3); owner may request separate review.", ref="Master §04A.3, §10"),
    rule("G-SAFE-006", 1, 32, "*", "Office/application lock files.", {"name_regex": r"^(~\$|\.~lock)"}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
         reason="Temporary lock file; preserved in archive only."),
    rule("G-FALLBACK", 8, 999, "*", "No deterministic rule matched.", {}, "NEEDS_REVIEW", reason="No deterministic rule matched; AI-assisted/human review required.",
         ref="Prompt §12 precedence 7–8"),
]

P = []
# ---- scope: non-GDA branches and root files are retained in place --------------------------------
P.append(rule("BK-SCOPE-001", 1, 40, "NON_GDA", "Exploration Stage domains 2–7 keep their existing structure (not forced into GDA).",
              {"path_regex": r"^(2\. Geological Data Management|3\. Geological Interpretation & Modeling|4\. Resource Definition|5\. Metallurgy - Geotech - Hydro|6\. Exploration Reporting|7\. Project Management)/"},
              "REFERENCE_ONLY", lifecycle="NON_GDA_RETAIN_IN_PLACE", reason="Retained in place in its non-GDA domain; decision D-ARCH-02 on archive snapshot pending.", ref="Prompt §05"))
P.append(rule("BK-SCOPE-002", 1, 41, "NON_GDA", "Loose files at the Exploration Stage root.", {"depth_eq": 1}, "REFERENCE_ONLY", lifecycle="NON_GDA_RETAIN_IN_PLACE",
              reason="Root-level project document retained in place; owner decision required.", ref="Prompt §05"))

# ---- 0. Raw Data ---------------------------------------------------------------------------------------
RD = G + "0. Raw Data/"
P.append(rule("BK-RAW-001", 5, 100, "1", "Licence boundary source.", {"path_prefix": [RD + "01_License_boundary/"]}, "COPY_KEEP_ORIGINAL",
              "RAW", "1. Geospatial Framework & Historical Data/1.1 Project Spatial Reference/Licence & Project Boundaries", "N006", "P07/P03"))
hist = "1. Geospatial Framework & Historical Data/1.4 Historical & Legacy Data/01. Source Materials/[HIST_SURVEY_ID]/01. Original Maps & Documents"
for i, sub in enumerate(["02_Regional_Geology_1_200K/", "03_Detialed_Geology_1_50K/", "04_Mineral_Occurrences_and_Resources/", "05_Regional_Metallogeny/",
                         "06_Geochemistry_and_Heavy_Mineral_Sampling/", "07_Metallogeny_and_Prospectivity/", "08_Field_Observation_and_Routes/", "11_Tectonic_and_Terrane_Framework/"]):
    P.append(rule(f"BK-RAW-0{10 + i}", 5, 110, "1", f"Historical/legacy source materials ({sub.rstrip('/')}).", {"path_prefix": [RD + sub]}, "COPY_KEEP_ORIGINAL",
                  "RAW", hist, "N012", "P03/P07", required_tokens_note=["HIST_SURVEY_ID"],
                  reason="Requires approved HIST_SURVEY_ID register entry (SP07) per historical source."))
RS = RD + "09_Remote_Sensing_and_Satellite_Imagery/"
for rid, sub, tmpl, prof in [
    ("BK-RS-001", "9.1 Aster raw data/", "2. Remote Sensing/2.1 Satellite Imagery/2.1.1 ASTER/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "P01"),
    ("BK-RS-002", "9.2 Sentinal-2 data/", "2. Remote Sensing/2.1 Satellite Imagery/2.1.2 Sentinel-2/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "P01"),
    ("BK-RS-003", "9.3 Google Maps Imagery/", "2. Remote Sensing/2.1 Satellite Imagery/2.1.4 Google Earth Reference Imagery/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "P01"),
    ("BK-RS-004", "9.4 Kompsat2/", "2. Remote Sensing/2.1 Satellite Imagery/2.1.9 Other Imagery/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "P01"),
]:
    P.append(rule(rid, 5, 120, "2", f"Satellite source scenes ({sub.rstrip('/')}).", {"path_prefix": [RS + sub]}, "COPY_KEEP_ORIGINAL", "RAW", tmpl, "N014", prof,
                  required_tokens_note=["AREA_FOLDER", "SURVEY_ID"], reason="Requires approved remote-sensing SURVEY_ID and area scope; vendor names preserved (P01)."))
P.append(rule("BK-RS-010", 5, 125, "2", "DEM/topography products – sensor not verified.", {"path_prefix": [RD + "10_DEM_Topography_and_Terrain/"]}, "NEEDS_REVIEW",
              "RAW", "2. Remote Sensing/2.1 Satellite Imagery/2.1.1 ASTER/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "N016", "P01",
              required_tokens_note=["SENSOR_VERIFICATION", "SURVEY_ID"], reason="Prompt §13: DEM routes only to a verified sensor-specific branch or approved geospatial reference home."))
P.append(rule("BK-RAW-030", 5, 130, "1", "Licence data-room package (mixed content).", {"path_prefix": [RD + "XV023222_L23222_Buduunkhad_Exploration_DataRoom_v01/"]}, "NEEDS_REVIEW",
              "RAW", "1. Geospatial Framework & Historical Data/1.4 Historical & Legacy Data/01. Source Materials/[HIST_SURVEY_ID]/02. Original Digital Data", "N084", "P08",
              reason="Mixed data-room package: inspect content to split by authoritative domain."))

# ---- 0.1 Processed data ---------------------------------------------------------------------------------
PD = G + "0.1. Processed data/"
P.append(rule("BK-PRC-001", 5, 140, "2", "ASTER project raw copy inside processing project.", {"path_prefix": [PD + "ASTER_Project/01_raw/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              "2. Remote Sensing/2.1 Satellite Imagery/2.1.1 ASTER/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "N014", "P01",
              required_tokens_note=["AREA_FOLDER", "SURVEY_ID"], reason="Possible duplicate of 0. Raw Data/9.1; requires survey ID and duplicate review."))
P.append(rule("BK-PRC-002", 5, 141, "2", "ASTER processing products.", {"path_prefix": [PD + "ASTER_Project/"]}, "COPY_KEEP_ORIGINAL", "PROCESSING",
              f"2. Remote Sensing/2.1 Satellite Imagery/2.1.1 ASTER/02. Processing & {QA}/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "N016", "P03",
              preserve=PD + "ASTER_Project/", required_tokens_note=["AREA_FOLDER", "SURVEY_ID"], reason="Requires approved ASTER SURVEY_ID and area scope."))
P.append(rule("BK-PRC-003", 5, 142, "2", "KOMPSAT-2 processed products.", {"path_prefix": [PD + "09_Remote_Sensing_and_Satellite_Imagery/"]}, "COPY_KEEP_ORIGINAL", "PROCESSING",
              f"2. Remote Sensing/2.1 Satellite Imagery/2.1.9 Other Imagery/02. Processing & {QA}/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "N016", "P03",
              required_tokens_note=["AREA_FOLDER", "SURVEY_ID"], reason="Requires approved SURVEY_ID and area scope."))

# ---- 1. Mapping & Sampling ---------------------------------------------------------------------------------
MS = G + "1. Mapping & Sampling/"
P.append(rule("BK-MS-001", 5, 200, "3", "QField raw return packages (BK26_Qfield_Raw_data).", {"path_prefix": [MS + "BK26_Qfield_Raw_data/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/01. QField Source Packages/02. Field Returns/[AREA_FOLDER]/[DATE]", "N025", "P02", preserve=MS + "BK26_Qfield_Raw_data/",
              required_tokens_note=["AREA_FOLDER", "DATE"], reason="Field returns are stored per approved AREA_FOLDER/DATE (master §07)."))
P.append(rule("BK-MS-002", 5, 201, "3", "Daily route/point plans (QField deployment).", {"path_prefix": [MS + "Daily_points_and_route/Plan/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/01. QField Source Packages/01. Field Plans", "N024", "P02", preserve=MS + "Daily_points_and_route/Plan/"))
P.append(rule("BK-MS-003", 5, 210, "3", "Daily route/point QField returns.", {"path_prefix": [MS + "Daily_points_and_route/Return/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/01. QField Source Packages/02. Field Returns/[AREA_FOLDER]/[DATE]", "N025", "P02", preserve=MS + "Daily_points_and_route/Return/",
              required_tokens_note=["AREA_FOLDER", "DATE"], reason="Field returns are stored per approved AREA_FOLDER/DATE (master §07)."))
P.append(rule("BK-MS-004", 4, 205, "3", "Consolidated QField QA master package (derived processing outputs).",
              {"path_regex": r"/XV023222_Buduunkhad_QField_Complete_AllOutputs_MasterPackage_\d{8}/"}, "COPY_BUNDLE", "PROCESSING",
              f"{FG}/02. Processing & {QA}/01. QField Data Intake & {QA}/[YEAR]", "N031", "P02",
              preserve=MS + "Daily_points_and_route/Return/2026.06.09/"))
P.append(rule("BK-MS-005", 4, 206, "8", "Pit (shurf) QField returns and pit field-data archive package.",
              {"path_prefix": [MS + "Daily_points_and_route/Return/20260607 shurfs/"]}, "NEEDS_REVIEW", "RAW",
              "8. Pitting/01. Field Data Acquisition/[YEAR]/00. Shared Field Data/03. Shared QField Returns", "N060", "P02",
              required_tokens_note=["PROJECT_CODE", "BATCH_ID", "PIT_ID"], reason="Pit QField: choose shared vs area home and approve BATCH_ID; pit IDs not approved (master §11 dynamic paths)."))
P.append(rule("BK-MS-006", 4, 207, "3", "AI/report prompt text files (tooling, not geological data).",
              {"path_regex": r"(?i)/(Promt|10_Prompts_Used)/"}, "ARCHIVE_ONLY", lifecycle="ARCHIVE",
              reason="Prompt/tooling text: preserved in archive; not a geological dataset (master §04A.6 example)."))
P.append(rule("BK-MS-010", 5, 220, "3", "Field geological daily reports.", {"path_prefix": [MS + "Daily_Weekly_Field_Reports/Field_Geological_Daily_Reports/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/00. Field Operations, Reporting & Camp Records", "N029", "P07"))
P.append(rule("BK-MS-011", 5, 221, "3", "Field pXRF and AI processing maps (field-team working products).",
              {"path_prefix": [MS + "Daily_Weekly_Field_Reports/Field_VanTa_XRF_&_AI_proccessing_maps/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/06. Field-Team Working Products/03. Sampling & pXRF Working Analysis", "N033", "P06"))
P.append(rule("BK-MS-012", 5, 222, "3", "Daily/weekly field reports (folder root).", {"path_regex": r"^1\. Geological Data Acquisition/1\. Mapping & Sampling/Daily_Weekly_Field_Reports/[^/]+$"},
              "COPY_KEEP_ORIGINAL", "RAW", f"{RAW3}/00. Field Operations, Reporting & Camp Records", "N029", "P07"))
P.append(rule("BK-MS-020", 5, 230, "3", "Sample transport/custody evidence.", {"path_prefix": [MS + "Sampling/XV023222_Buduunkhad_Sample_Transport_Movement/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/03. Master Sample Register & Chain of Custody/Supporting Custody Documents", "N030", "P07",
              preserve=MS + "Sampling/XV023222_Buduunkhad_Sample_Transport_Movement/"))
P.append(rule("BK-MS-021", 5, 231, "3", "Sampling folder root files.", {"path_regex": r"^1\. Geological Data Acquisition/1\. Mapping & Sampling/Sampling/[^/]+$"}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/03. Master Sample Register & Chain of Custody", "N030", "P07"))
PX = MS + "pXRF_FieldReadings/"
P.append(rule("BK-PX-001", 5, 240, "3", "Vanta pXRF instrument CSV exports (chemistry-<serial>-<datetime>.csv).",
              {"path_prefix": [PX + "RawData_Bk26_vantaXRF/"], "name_regex": r"^chemistry-\d+-\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}\.csv$"}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/05. Field pXRF Data/01. Instrument Exports", "N032", "P04", preserve=PX + "RawData_Bk26_vantaXRF/"))
P.append(rule("BK-PX-002", 5, 241, "3", "pXRF CRM QA/QC workbooks.", {"path_prefix": [PX + "RawData_Bk26_vantaXRF/Olympus Vanta M portable X-ray_QA_QC/"]}, "COPY_KEEP_ORIGINAL", "PROCESSING",
              f"{FG}/02. Processing & {QA}/05. pXRF {QA} & Validation/[YEAR]", "N033", "P04"))
P.append(rule("BK-PX-003", 5, 242, "3", "Sample/RC photos taken with pXRF readings.", {"path_regex": r"^1\. Geological Data Acquisition/1\. Mapping & Sampling/pXRF_FieldReadings/.*/(Photo|RC_Photo)/", "ext_in": ["jpg", "jpeg", "png", "heic"]},
              "COPY_KEEP_ORIGINAL", "RAW", f"{RAW3}/04. Sample Photo Library", "N028", "P06", preserve=PX))
P.append(rule("BK-PX-004", 5, 243, "3", "pXRF compiled measurement logs (xlsx).", {"path_prefix": [PX], "ext_in": ["xlsx", "xls", "csv"]}, "COPY_KEEP_ORIGINAL", "RAW",
              f"{RAW3}/05. Field pXRF Data/02. Measurement Log", "N033", "P04", preserve=PX))
P.append(rule("BK-QG-001", 5, 250, "3", "QGIS/QField brief package (deployment).", {"path_prefix": [MS + "QGIS_QField/QGIS brief package/"]}, "COPY_BUNDLE", "RAW",
              f"{RAW3}/01. QField Source Packages/01. Field Plans", "N025", "P02", preserve=MS + "QGIS_QField/"))
P.append(rule("BK-QG-002", 5, 251, "0", "QField form templates (controlled templates).", {"path_regex": r"^1\. Geological Data Acquisition/1\. Mapping & Sampling/QGIS_QField/(Field_generic_template|Qfield_new_template_v2|Qfield_template_v\d+)/"},
              "COPY_BUNDLE", "GOVERNANCE", "0. Data Governance & Control/0.6 SOPs & Controlled Templates/03. Controlled Templates", "N002", "P02", preserve=MS + "QGIS_QField/"))
P.append(rule("BK-QG-003", 5, 252, "8", "Pit (shurf) QField template.", {"path_prefix": [MS + "QGIS_QField/Qfield_shurf_template/"]}, "COPY_BUNDLE", "GOVERNANCE",
              "8. Pitting/02. Processing & QA／QC/00. SOP, Methodology & Templates/04. Templates", "N002", "P02", preserve=MS + "QGIS_QField/"))
P.append(rule("BK-QG-004", 5, 253, "3", "QGIS_QField folder root files.", {"path_regex": r"^1\. Geological Data Acquisition/1\. Mapping & Sampling/QGIS_QField/[^/]+$"}, "NEEDS_REVIEW", "RAW",
              f"{RAW3}/01. QField Source Packages/01. Field Plans", "N025", "P02", reason="Loose project files at QGIS_QField root: confirm whether deployment package or working product."))
P.append(rule("BK-MS-030", 5, 260, "3", "'Buduunhad' folder – unknown content family.", {"path_prefix": [MS + "Buduunhad/"]}, "NEEDS_REVIEW", "RAW",
              f"{RAW3}/06. Field-Team Working Products/04. Other Field Working Products", "N031", None, reason="Content family unknown; inspect GIS layer names/metadata."))
P.append(rule("BK-MS-031", 5, 261, "3", "Mapping & Sampling root files.", {"path_regex": r"^1\. Geological Data Acquisition/1\. Mapping & Sampling/[^/]+$"}, "NEEDS_REVIEW", "RAW",
              None, None, None, reason="Mixed root files: classify individually by content."))

# ---- 2. Geophysics ----------------------------------------------------------------------------------------------
GP = G + "2. Geophysics/"
ipraw = "5. Geophysics/5.2 IP & Resistivity/[INSTRUMENT_FOLDER]/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]"
P.append(rule("BK-GP-001", 5, 300, "5", "IP survey planning.", {"path_prefix": [GP + "0. Planning/IP planning/"]}, "COPY_KEEP_ORIGINAL", "RAW", ipraw, "N040", "P04",
              required_tokens_note=["INSTRUMENT_FOLDER", "AREA_FOLDER", "SURVEY_ID"], reason="IP instrument folder, area scope and survey ID not approved."))
P.append(rule("BK-GP-002", 5, 301, "5", "MagArrow survey planning.", {"path_prefix": [GP + "0. Planning/magarrow planning/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              "5. Geophysics/5.1 Magnetics/5.1.1 MagArrow II/01. Raw Data Collection/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "N040", "P04",
              required_tokens_note=["AREA_FOLDER", "SURVEY_ID"], reason="MagArrow survey IDs (BKH-MAG-01..03 planned, draft) not approved."))
P.append(rule("BK-GP-003", 5, 302, "5", "IP raw line data (BT-1A/BT-1B).", {"path_prefix": [GP + "1. Raw_Data/IP/"]}, "COPY_KEEP_ORIGINAL", "RAW", ipraw, "N041", "P04",
              preserve=GP + "1. Raw_Data/IP/", required_tokens_note=["INSTRUMENT_FOLDER", "AREA_FOLDER", "SURVEY_ID"], reason="IP instrument folder, area scope and survey ID not approved."))
P.append(rule("BK-GP-004", 5, 303, "5", "IP processed data.", {"path_prefix": [GP + "2. Processed_Data/"]}, "COPY_KEEP_ORIGINAL", "PROCESSING",
              f"5. Geophysics/5.2 IP & Resistivity/[INSTRUMENT_FOLDER]/02. Processing & {QA}/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "N044", "P03",
              required_tokens_note=["INSTRUMENT_FOLDER", "AREA_FOLDER", "SURVEY_ID"], reason="IP instrument folder, area scope and survey ID not approved."))
P.append(rule("BK-GP-005", 5, 304, "5", "Geophysics deliverables (3D viewers) – release not approved.", {"path_prefix": [GP + "3. Deliverables/"]}, "NEEDS_REVIEW", "VALIDATED",
              "5. Geophysics/5.2 IP & Resistivity/[INSTRUMENT_FOLDER]/03. Validated Data & Deliverables/[YEAR]/[AREA_FOLDER]/[SURVEY_ID]", "N044", None,
              reason="Validated placement requires an approved release (master A11/A18)."))

# ---- 3. Geochemistry ------------------------------------------------------------------------------------------------
GC = G + "3. Geochemistry/"
LABRES = "4. Geochemistry/4.2 Laboratory Geochemistry/01. Inputs & Submissions/03. Original Laboratory Results & Certificates/[LAB_FOLDER]/[YEAR]/[SUBMISSION_ID]"
P.append(rule("BK-GC-001", 5, 400, "4", "SGS laboratory results/certificates.", {"path_prefix": [GC + "1. Raw_Data/SGS_Lab_result/"]}, "COPY_KEEP_ORIGINAL", "RAW", LABRES, "N037", "P05",
              required_tokens_note=["LAB_FOLDER", "SUBMISSION_ID"], reason="Certificates require approved LAB_FOLDER and SUBMISSION_ID (UB job no. is not a submission ID).", hints={"LAB_FOLDER": "SGS"}))
P.append(rule("BK-GC-002", 5, 401, "4", "Rock geochemistry raw data – lab/source unverified.", {"path_prefix": [GC + "1. Raw_Data/Rock geochemistry/"]}, "NEEDS_REVIEW", "RAW", LABRES, "N037", "P05",
              reason="Laboratory and submission not identified."))
P.append(rule("BK-GC-003", 5, 402, "4", "Geochemistry processed data.", {"path_prefix": [GC + "2. Processed_Data/"]}, "COPY_KEEP_ORIGINAL", "PROCESSING",
              f"4. Geochemistry/4.2 Laboratory Geochemistry/02. Processing, {QA} & Validation/[LAB_FOLDER]/03. Analytical Data Processing/[YEAR]", "N038", None,
              required_tokens_note=["LAB_FOLDER"]))
P.append(rule("BK-GC-004", 5, 403, "4", "Geochemistry deliverables – release not approved.", {"path_prefix": [GC + "3. Deliverables/"]}, "NEEDS_REVIEW", "VALIDATED",
              f"4. Geochemistry/4.2 Laboratory Geochemistry/02. Processing, {QA} & Validation/[LAB_FOLDER]/04. Validation Workspace/[YEAR]", "N039", None,
              reason="Deliverables cannot be placed in Validated without approved release; confirm working vs released status."))
P.append(rule("BK-GC-005", 5, 404, "4", "Laboratory recommendations (assay selection & submission planning).", {"path_regex": r"^1\. Geological Data Acquisition/3\. Geochemistry/(Rock_chip|Soil)/Lab Recommendation/"},
              "COPY_KEEP_ORIGINAL", "RAW", "4. Geochemistry/4.2 Laboratory Geochemistry/01. Inputs & Submissions/01. Assay Selection & Submission Planning/[YEAR]", "N035", None,
              preserve=GC))
P.append(rule("BK-GC-006", 5, 405, "6", "External mineralogy/petrography lab reports.", {"path_prefix": [GC + "3.1 Mineralogy_Petrography/"]}, "NEEDS_REVIEW", "RAW", None, "N050", "P05",
              reason="Domain 6 branches are fixed instruments (OreXpress/Nikon/TM4000); external lab (HRRG) mineralogy home needs an approved routing rule."))
P.append(rule("BK-GC-007", 5, 406, "4", "Geochemistry root files.", {"path_regex": r"^1\. Geological Data Acquisition/3\. Geochemistry/1\. Raw_Data/[^/]+$"}, "NEEDS_REVIEW", "RAW", LABRES, None, None,
              reason="Loose raw geochemistry file: identify laboratory/submission."))

# ---- 6. HSE ---------------------------------------------------------------------------------------------------------------
P.append(rule("BK-HSE-001", 5, 500, "NON_GDA", "HSE & ESG operations records.", {"path_prefix": [G + "6. HSE & ESG Operations/"]}, "NEEDS_REVIEW", None, None, None, None,
              reason="No GDA/HSE production branch exists; ownership decision required (prompt §13: do not invent a branch)."))

# ---- 7. Laboratory ---------------------------------------------------------------------------------------------------------
LB = G + "7. Laboratory/"
P.append(rule("BK-LAB-001", 5, 600, "4", "Laboratory result files (rock chip / soil).", {"path_regex": r"^1\. Geological Data Acquisition/7\. Laboratory/(Rock chip samples|Soil geochemistry)/Lab results/"},
              "COPY_KEEP_ORIGINAL", "RAW", LABRES, "N037", "P05", required_tokens_note=["LAB_FOLDER", "SUBMISSION_ID"],
              reason="Certificates require approved LAB_FOLDER and SUBMISSION_ID.", hints={"LAB_FOLDER": "SGS"}))
P.append(rule("BK-LAB-002", 5, 601, "4", "Laboratory submission records.", {"path_regex": r"^1\. Geological Data Acquisition/7\. Laboratory/(Rock chip samples|Soil geochemistry)/[^/]+$"},
              "COPY_KEEP_ORIGINAL", "RAW", "4. Geochemistry/4.2 Laboratory Geochemistry/01. Inputs & Submissions/02. Laboratory Submission Packages/[LAB_FOLDER]/[YEAR]", "N036", "P07",
              required_tokens_note=["LAB_FOLDER"], hints={"LAB_FOLDER": "SGS"}, reason="Lab results folder evidence: SGS UB job numbers (ENTITY_EVIDENCE F041)."))
P.append(rule("BK-LAB-003", 5, 602, "6", "Mineralogy laboratory files.", {"path_prefix": [LB + "Mineralogy/"]}, "NEEDS_REVIEW", "RAW", None, "N050", "P05",
              reason="External mineralogy lab; domain 6 home requires approved routing rule."))

# ---- 8. Pit ----------------------------------------------------------------------------------------------------------------------
PT = G + "8.Pit/"
P.append(rule("BK-PIT-001", 5, 700, "8", "Pit field photos/data – pit IDs not approved.", {"path_prefix": [PT + "Field data/"]}, "NEEDS_REVIEW", "RAW",
              "8. Pitting/01. Field Data Acquisition/[YEAR]/00. Shared Field Data/99. Needs Review", "N062", "P06",
              reason="PIT_ID/AREA/LINE register not approved (master A06)."))
P.append(rule("BK-PIT-002", 5, 701, "8", "Pit processed data – pit IDs not approved.", {"path_prefix": [PT + "Processed data/"]}, "NEEDS_REVIEW", "PROCESSING",
              "8. Pitting/02. Processing & QA／QC/[YEAR]/[AREA_FOLDER]", "N065", "P03", reason="PIT_ID/AREA register not approved."))

# ---- 9. Trenching ------------------------------------------------------------------------------------------------------------------
P.append(rule("BK-TR-001", 5, 800, "7", "Trench planning runs (planned, not excavated).", {"path_prefix": [G + "9. Trenching/1. Raw data collection/2026/Whole area/1. Planning/"]}, "COPY_KEEP_ORIGINAL", "RAW",
              "7. Trenching/01. Field Data Acquisition/[YEAR]/[AREA_FOLDER]/01. Planning", "N053", None, preserve=G + "9. Trenching/1. Raw data collection/2026/Whole area/1. Planning/",
              required_tokens_note=["AREA_FOLDER"], reason="'Whole area' is a legacy label; approved AREA_FOLDER/area_scope required (master §03)."))

out_g = {"rules_version": "GENERIC-1.0", "scope": "generic (all projects)", "precedence_tiers": {
    "1": "Exclusion and safety rules", "2": "Protected bundle and source profiles", "3": "Exact approved catalog matches",
    "4": "Verified entity-specific rules", "5": "Verified domain and lifecycle rules", "6": "Approved general product naming rules",
    "7": "AI-assisted review (approved decisions only)", "8": "Human review"}, "rules": generic}
out_p = {"rules_version": "BK-1.0", "scope": "project:BuduunKhad", "rules": P}
(ROOT / "standards/classification_rules.json").write_text(json.dumps(out_g, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
pp = ROOT / "projects/BuduunKhad/02_Project_Configuration/classification_rules.project.json"
pp.write_text(json.dumps(out_p, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(len(generic), "generic rules;", len(P), "project rules; all templates verified against master manifest")
