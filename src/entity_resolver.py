"""Entity resolution: build candidate entity registers, alias crosswalk and input issues.

Sources: project config (user-approved or candidate values), ENTITY_EVIDENCE.json (facts read from
actual project documents with verbatim quotes) and deterministic identifier patterns observed in
inventory names. Nothing is approved here: observed identifiers are OBSERVED_*; aliases that may
denote a common identity go to the crosswalk with status REVIEW. No IDs are invented.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .area_model import AreaModel
from .common import read_json, stable_id

# deterministic identifier patterns (configurable per project via config["id_patterns"])
DEFAULT_PATTERNS = {
    "sample_id": r"(?i)\bBK[-_ ]?(?:26|2026)?[-_ ]?\d{1,3}(?:[-_]\d{1,2})?(?:SS|SP|RC|CR|STR|S|SA)?\b",
    "ip_line": r"\bBT-1[AB]-\d{2}\b",
    "lab_job": r"\bUB\d{6}\b",
    "pxrf_serial": r"(?<=chemistry-)\d{5,7}(?=-)",
    "qfield_return": r"^(?:20\d{6}|20\d{2}\.\d{2}\.\d{2})[-_ ]?[0-9]?([A-Za-z]{2})\b",
    "planned_trench": r"\bBKT-\d{2}R\d-\d{2}\b",
}


def _norm_sample(s: str) -> str:
    """Normalisation used only for alias grouping (never to replace the original label)."""
    t = re.sub(r"[\s_]", "-", s.upper())
    t = re.sub(r"^BK-?(26|2026)?-?", "BK26-", t)
    return re.sub(r"-+", "-", t)


def resolve_entities(config: dict[str, Any], evidence_path: Path | None, files: list[dict[str, Any]],
                     folders: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    pk = (config.get("project_key") or {}).get("value") or "UNKNOWN"
    ev = read_json(evidence_path) if evidence_path and Path(evidence_path).exists() else {"facts": [], "aliases": [], "open_questions": []}
    entities: list[dict[str, Any]] = []
    aliases: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    areas: list[dict[str, Any]] = []

    def ent(etype: str, eid: str, status: str, kind: str, ref: str, note: str = "", year: Any = None) -> None:
        entities.append({"entity_uid": f"{pk}::{etype}::{eid}", "project_key": pk, "entity_type": etype, "entity_id": eid, "year": year,
                         "area_uid": None, "status": status, "evidence_kind": kind, "evidence_ref": ref, "note": note})

    whole_area = AreaModel.from_config(config).is_whole_area
    for f in ev.get("facts", []):
        etype, status, note = f["entity_type"], "CANDIDATE_NOT_APPROVED", f.get("note", "")
        if whole_area and etype in ("area", "area_code"):
            # WHOLE_AREA project: spatial labels in documents are not subareas and never become area codes
            etype, status = "observed_spatial_label", "OBSERVED_LABEL_NOT_A_SUBAREA"
            note = (note + " " if note else "") + "Project configured WHOLE_AREA: label retained as evidence only."
        ent(etype, f["value"][:200], status, f["status"], f"{f['fact_id']}|{f.get('evidence_file_id', '')}", note)
    for a in ev.get("aliases", []):
        aliases.append({"alias_id": stable_id("ALS", a.get("entity_type"), a.get("alias"), a.get("canonical_candidate")),
                        "entity_type": a.get("entity_type"), "alias": a.get("alias"), "canonical_candidate": a.get("canonical_candidate"),
                        "status": "REVIEW", "evidence_ref": a.get("evidence_file_id", ""), "note": a.get("note", "")})

    pats = {k: re.compile(v) for k, v in {**DEFAULT_PATTERNS, **(config.get("id_patterns") or {})}.items()}
    observed: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for obj in [*files, *folders]:
        name = obj["name"]
        for etype, rx in pats.items():
            for m in rx.finditer(name):
                val = m.group(1) if etype == "qfield_return" and m.groups() else m.group(0)
                observed[etype][val].append(obj.get("file_id") or obj.get("folder_id"))
    for etype, vals in observed.items():
        for v, refs in sorted(vals.items()):
            ent(f"observed_{etype}", v, "OBSERVED_IN_NAME_NOT_APPROVED", "OBSERVED_IN_FILENAME_OR_FOLDER", f"{len(refs)} objects e.g. {refs[0]}",
                "Pattern match only; not proof of identity (master §04)")
    # sample-ID alias groups (case / hyphen / prefix variants)
    groups: dict[str, set[str]] = defaultdict(set)
    for v in observed.get("sample_id", {}):
        groups[_norm_sample(v)].add(v)
    for canon, variants in sorted(groups.items()):
        if len(variants) > 1:
            for v in sorted(variants):
                aliases.append({"alias_id": stable_id("ALS", "sample_id", v, canon), "entity_type": "sample_id", "alias": v,
                                "canonical_candidate": canon, "status": "REVIEW", "evidence_ref": "inventory name pattern",
                                "note": "Spelling variant grouping only; original labels are never replaced"})

    camp = (config.get("campaigns") or [{}])[0]
    area_model = AreaModel.from_config(config)
    areas.extend(area_model.register_rows(pk, (camp.get("year") or {}).get("value")))
    # observed spatial labels (prospects, blocks, zones …) are evidence only, never subareas/paths/IDs
    for a in config.get("observed_spatial_labels") or config.get("area_candidates") or []:
        ent("observed_spatial_label", a["label"], "OBSERVED_LABEL_NOT_A_SUBAREA", a.get("kind") or "LABEL", a.get("evidence_ref") or "",
            a.get("note", ""))

    def issue(field: str, severity: str, action: str, ref: str = "", scope: str = "PROJECT") -> None:
        issues.append({"issue_id": f"II-{len(issues) + 1:03d}", "input_field": field, "scope_uid": scope, "source_ref": ref,
                       "severity": severity, "status": "OPEN", "required_action": action})

    for key in ("project_key", "project_name", "project_abbr", "license_id"):
        v = config.get(key) or {}
        if v.get("approval_status") != "APPROVED":
            issue(key, "BLOCKER", f"Approve {key} (candidate '{v.get('value')}', evidence {v.get('evidence_status')}).", ";".join(v.get("evidence_ref", [])))
    for fld in ("year", "project_code"):
        v = camp.get(fld) or {}
        if v.get("approval_status") != "APPROVED":
            issue(f"campaigns[0].{fld}", "BLOCKER", f"Approve campaign {fld} (candidate '{v.get('value')}', evidence {v.get('evidence_status')}).",
                  ";".join(v.get("evidence_ref", [])))
    am = area_model.summary()
    if am["area_mode"] is None:
        issue("area_model.area_mode", "BLOCKER", "Configure area_mode WHOLE_AREA (no designated subareas) or MULTI_AREA (approved subarea register).")
    elif area_model.is_whole_area:
        if am["area_mode_basis"] != "APPROVED" or not am["whole_area_approved"] or am["whole_area_folder_basis"] != "APPROVED":
            issue("area_model.whole_area", "BLOCKER", "Approve WHOLE_AREA mode and the whole-area folder component.")
        else:
            issue("area_model", "INFO", f"WHOLE_AREA mode approved: [AREA_FOLDER] resolves to '{am['whole_area_folder']}' only where the master "
                  "template requires it; subarea register CONFIRMED_EMPTY; no artificial area code assigned; existing entity IDs preserved.",
                  "PROJECT_CONFIG.area_model")
        for ad in config.get("naming_adapters") or []:
            if ad.get("applies_when_area_mode") == "WHOLE_AREA" and ad.get("approval_status") != "APPROVED":
                issue(f"naming_adapters.{ad['adapter_id']}", "HIGH", f"Approve or reject project-wide naming adapter {ad['adapter_id']} "
                      f"({ad.get('adapter_type')} for [{ad.get('token')}]); until approved, master items requiring [{ad.get('token')}] stay unresolved: "
                      + ", ".join(ad.get("affected_master_items") or []), "PROJECT_CONFIG.naming_adapters")
    elif not area_model.areas:
        issue("campaigns[].areas", "BLOCKER", "MULTI_AREA mode: provide approved area rows (area_uid, area_code, area_folder, boundary).")
    for fld, msg in (("historical_surveys", "Register HIST_SURVEY_IDs for legacy maps/reports (SP07)."),
                     ("remote_surveys", "Register remote-sensing SURVEY_IDs (ASTER, Sentinel-2, Google imagery, KOMPSAT-2)."),
                     ("geophysics_surveys", "Register IP and MagArrow SURVEY_IDs and the IP INSTRUMENT_FOLDER."),
                     ("submissions", "Register laboratory SUBMISSION_IDs (UB job numbers are lab IDs, not submission IDs)."),
                     ("pit_register", "Provide approved PIT_ID / LINE_ID register for shurf data" + (
                         " (WHOLE_AREA: no subarea; existing pit IDs preserved, AREA_ID only via adapter NA-WA-02)." if whole_area
                         else " incl. AREA_ID.")),
                     ("trench_register", "Trenches observed only as plans (not excavated); confirm authoritative plan and trench IDs."),
                     ("field_returns", "Register QField return packages (date, operator code" + (")." if whole_area else ", area).")),
                     ("timezone", "Approve project timezone (needed for timestamps).")):
        if not config.get(fld):
            issue(fld, "HIGH", msg)
    labs = config.get("laboratories") or []
    if any((lab.get("lab_folder") or {}).get("approval_status") != "APPROVED" for lab in labs if lab.get("lab_folder")):
        def _v(x):
            return x.get("value") if isinstance(x, dict) else x
        pend = [str(_v(lab.get("lab_code")) or _v(lab.get("lab_folder")) or "?") for lab in labs
                if any(isinstance(lab.get(k), dict) and lab[k].get("approval_status") != "APPROVED" for k in ("lab_code", "lab_folder"))]
        issue("laboratories[].lab_folder", "HIGH", "Approve LAB_FOLDER/LAB_CODE for: " + ", ".join(pend) + ".")
    src = config.get("source") or {}
    if src.get("source_root_name_observed") != src.get("source_root_name_expected"):
        issue("source.source_root_name", "INFO", f"Drive root title is '{src.get('source_root_name_observed')}' (trailing space) vs expected "
              f"'{src.get('source_root_name_expected')}'. Not renamed (no production change authorised); executor resolves root by ID.")
    d_arch = ((config.get("archive_decisions") or {}).get("D-ARCH-02") or {})
    if d_arch.get("approval_status") != "APPROVED":
        issue("archive_scope (D-ARCH-02)", "HIGH", "Decide whether Exploration Stage domains 2–7 and root files are also relocated into 99. Archive (current plan: retained in place).")
    issue("checksums", "MEDIUM", "Drive connector metadata exposes no md5/sha256; duplicates are UNVERIFIED and post-copy byte verification needs Drive API md5Checksum.")
    issue("capabilities", "HIGH", "Connector reports canMoveItemWithinDrive=false/canEdit=false for the session identity; archive relocation and copy capability must be verified with the executing identity before approval.")
    for q in ev.get("open_questions", []):
        issue("open_question", "MEDIUM", q, "ENTITY_EVIDENCE.json")
    return {"entities": entities, "aliases": aliases, "areas": areas, "issues": issues}
