"""Structured multi-project input contract (PROJECT_LIST.txt -> independent PROJECT_CONFIG.json per project).

PROJECT_LIST.txt is a UTF-8 text file containing ONE JSON document:
    {"schema_version": "PROJECT_LIST-1.0", "projects": [ {record}, ... ]}
(a bare JSON array of records is also accepted). Keys beginning with "_" are comments.

Rules
* User-supplied non-null values are explicit input: recorded with evidence_status USER_SUPPLIED and
  approval_status APPROVED, approval_ref PROJECT_LIST:<sha12>#<project_key>. They are never replaced;
  when source evidence disagrees, the value is kept, its approval_status becomes CONFLICT_REVIEW
  (not executable) and a GLOBAL_CONFIGURATION_ISSUES row is raised.
* null = unresolved / not provided (never inferred).
* WHOLE_AREA + []          -> confirmed absence of designated subareas.
* MULTI_AREA + [] or null   -> review (no area-dependent paths until subareas are supplied).
* UNRESOLVED_SCOPE / null   -> discovery and review required before entity-specific paths.
* Disabled records are validated for syntax only and are never scanned, planned or migrated.
* Each enabled project gets its own workspace and database (cross-project isolation).
"""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .common import canonical_json, sha256_text, utc_now, write_csv, write_json

SCHEMA_VERSION = "PROJECT_LIST-1.0"
FIELDS = ("enabled", "project_name", "project_key", "project_abbr", "campaigns", "source_url", "root_type", "license_id",
          "spatial_scope", "whole_area_folder", "subareas", "excluded_folder_urls", "notes")
CAMPAIGN_FIELDS = ("year", "project_code", "status")
SUBAREA_FIELDS = ("area_name", "area_code", "area_folder")
SPATIAL_SCOPES = ("WHOLE_AREA", "MULTI_AREA", "UNRESOLVED_SCOPE")
ROOT_TYPES = ("EXPLORATION_STAGE", "GEOLOGICAL_DATA_ACQUISITION", "PROJECT_ROOT", "SHARED_DRIVE_ROOT", "OTHER")
CAMPAIGN_STATUS = ("PLANNED", "ACTIVE", "COMPLETED", "HISTORICAL", "SUSPENDED")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,39}$")
ABBR_RE = re.compile(r"^[A-Z][A-Z0-9]{0,7}$")
CODE_RE = re.compile(r"^[A-Z][A-Z0-9-]{1,19}$")
AREA_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{0,15}$")
DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,128}$")
FOLDER_URL_RES = (re.compile(r"^https://drive\.google\.com/drive/(?:u/\d+/)?folders/([A-Za-z0-9_-]{10,128})(?:[/?#].*)?$"),
                  re.compile(r"^https://drive\.google\.com/open\?id=([A-Za-z0-9_-]{10,128})(?:&.*)?$"))
NOT_FOLDER_RES = (re.compile(r"^https://(?:drive|docs)\.google\.com/(?:file|document|spreadsheets|presentation)/d/"),)
UNSAFE_COMPONENT = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class ProjectListError(ValueError):
    pass


def parse_drive_folder_id(value: str | None) -> tuple[str | None, str | None]:
    """Return (folder_id, error). Accepts folder URLs, open?id= URLs or a bare folder ID."""
    if value is None or str(value).strip() == "":
        return None, "MISSING"
    v = str(value).strip()
    if any(r.match(v) for r in NOT_FOLDER_RES):
        return None, "NOT_A_FOLDER_URL"
    for r in FOLDER_URL_RES:
        m = r.match(v)
        if m:
            return m.group(1), None
    if DRIVE_ID_RE.match(v):
        return v, None
    return None, "INVALID_DRIVE_FOLDER_URL_OR_ID"


def load_project_list(path: Path) -> tuple[dict[str, Any], str]:
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ProjectListError(f"PROJECT_LIST is not valid UTF-8: {e}") from e
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as e:
        raise ProjectListError(f"INVALID_JSON line {e.lineno} column {e.colno}: {e.msg}") from e
    if isinstance(doc, list):
        doc = {"schema_version": SCHEMA_VERSION, "projects": doc}
    if not isinstance(doc, dict) or not isinstance(doc.get("projects"), list):
        raise ProjectListError("PROJECT_LIST must be a JSON object with a 'projects' array (or a bare array of project records)")
    return doc, sha256_text(text)


# ------------------------------------------------------------------------------------------------
class ProjectListValidator:
    def __init__(self, doc: dict[str, Any], list_hash: str, evidence: dict[str, dict[str, Any]] | None = None,
                 known_folder_index: dict[str, set[str]] | None = None):
        self.doc = doc
        self.hash = list_hash
        self.evidence = evidence or {}
        self.known = known_folder_index or {}
        self.rows: list[dict[str, Any]] = []      # PROJECT_LIST_VALIDATION.csv
        self.issues: list[dict[str, Any]] = []    # GLOBAL_CONFIGURATION_ISSUES.csv

    def _v(self, idx: int, key: str | None, check: str, status: str, severity: str, field: str, msg: str) -> None:
        self.rows.append({"record_index": idx, "project_key": key or "", "check": check, "status": status, "severity": severity,
                          "field": field, "message": msg})
        if status != "PASS":
            self.issues.append({"issue_id": f"GCI-{len(self.issues) + 1:04d}", "record_index": idx, "project_key": key or "",
                                "field": field, "severity": severity, "category": check, "message": msg,
                                "status": "OPEN", "resolution": "Correct PROJECT_LIST or confirm via review; value is never silently replaced."})

    def validate(self) -> dict[str, Any]:
        recs = self.doc["projects"]
        if self.doc.get("schema_version") not in (None, SCHEMA_VERSION):
            self._v(-1, None, "SCHEMA_VERSION", "WARN", "WARNING", "schema_version", f"Unexpected schema_version {self.doc.get('schema_version')!r}")
        roots: dict[str, list[int]] = defaultdict(list)
        keys: dict[str, list[int]] = defaultdict(list)
        excl_by: dict[int, set[str]] = {}
        parsed: list[dict[str, Any]] = []
        for i, r in enumerate(recs):
            parsed.append(self._record(i, r, roots, keys, excl_by))
        for rid, idxs in roots.items():
            if len(idxs) > 1:
                for i in idxs:
                    self._v(i, parsed[i]["key"], "DUPLICATE_PROJECT_ROOT", "FAIL", "ERROR", "source_url",
                            f"Source root {rid} is used by enabled records {idxs}")
                    parsed[i]["errors"] += 1
        for k, idxs in keys.items():
            if len(idxs) > 1:
                for i in idxs:
                    self._v(i, k, "DUPLICATE_PROJECT_KEY", "FAIL", "ERROR", "project_key", f"project_key {k} used by enabled records {idxs}")
                    parsed[i]["errors"] += 1
        # overlapping scopes: a project root found inside another project's inventoried tree, or excluded by another project
        for i, p in enumerate(parsed):
            if not p["enabled"] or not p["root_id"]:
                continue
            for j, q in enumerate(parsed):
                if i == j or not q["enabled"]:
                    continue
                if p["root_id"] in self.known.get(q["key"] or "", set()):
                    self._v(i, p["key"], "OVERLAPPING_PROJECT_SCOPE", "FAIL", "ERROR", "source_url",
                            f"Root of record {i} lies inside the inventoried scope of record {j} ({q['key']}); a source may belong to one project only")
                    p["errors"] += 1
                if p["root_id"] in excl_by.get(j, set()):
                    self._v(i, p["key"], "ROOT_EXCLUDED_BY_OTHER_PROJECT", "WARN", "INFO", "excluded_folder_urls",
                            f"Record {j} excludes this project's root (consistent isolation)")
        for i, p in enumerate(parsed):
            p["status"] = ("SKIPPED_DISABLED" if not p["enabled"] else ("INVALID" if p["errors"] else
                           ("VALID_WITH_REVIEW" if p["reviews"] else "VALID")))
        return {"records": parsed, "rows": self.rows, "issues": self.issues, "list_hash": self.hash}

    def _record(self, i: int, r: Any, roots, keys, excl_by) -> dict[str, Any]:
        out = {"index": i, "raw": r, "enabled": False, "key": None, "root_id": None, "errors": 0, "reviews": 0, "excluded_ids": []}
        if not isinstance(r, dict):
            self._v(i, None, "RECORD_TYPE", "FAIL", "ERROR", "", "Project record must be a JSON object")
            out["errors"] += 1
            return out
        key = r.get("project_key")
        out["key"] = key if isinstance(key, str) else None

        def err(check: str, field: str, msg: str) -> None:
            self._v(i, out["key"], check, "FAIL", "ERROR", field, msg)
            out["errors"] += 1

        def rev(check: str, field: str, msg: str, severity: str = "WARNING") -> None:
            self._v(i, out["key"], check, "REVIEW", severity, field, msg)
            out["reviews"] += 1

        unknown = [k for k in r if k not in FIELDS and not k.startswith("_")]
        if unknown:
            rev("UNKNOWN_FIELDS", ",".join(unknown), f"Unknown fields ignored: {unknown}", "INFO")
        en = r.get("enabled")
        if not isinstance(en, bool):
            err("ENABLED_TYPE", "enabled", "enabled must be true or false")
            return out
        out["enabled"] = en
        if not en:
            self._v(i, out["key"], "DISABLED_RECORD", "PASS", "INFO", "enabled", "Disabled record: not scanned, planned or migrated")
            return out
        # --- identity ---------------------------------------------------------------------
        for f, rx, name in (("project_key", KEY_RE, "UPPERCASE ASCII A-Z0-9_ (2-40)"), ("project_abbr", ABBR_RE, "UPPERCASE ASCII 1-8")):
            v = r.get(f)
            if v is None:
                (err if f == "project_key" else rev)(f"{f.upper()}_MISSING", f, f"{f} is null (unresolved)")
            elif not isinstance(v, str) or not rx.match(v):
                err(f"{f.upper()}_FORMAT", f, f"{f} {v!r} must be {name}")
        pn = r.get("project_name")
        if pn is not None and (not isinstance(pn, str) or not pn.strip()):
            err("PROJECT_NAME_TYPE", "project_name", "project_name must be a non-empty string or null")
        elif pn is None:
            rev("PROJECT_NAME_MISSING", "project_name", "project_name is null (unresolved)")
        if r.get("license_id") is not None and not isinstance(r.get("license_id"), str):
            err("LICENSE_TYPE", "license_id", "license_id must be a string or null")
        if r.get("root_type") is not None and r.get("root_type") not in ROOT_TYPES:
            err("ROOT_TYPE", "root_type", f"root_type must be one of {ROOT_TYPES} or null")
        # --- source + exclusions ----------------------------------------------------------
        rid, e = parse_drive_folder_id(r.get("source_url"))
        if e:
            err("SOURCE_URL", "source_url", f"source_url invalid: {e}")
        else:
            out["root_id"] = rid
            roots[rid].append(i)
            self._v(i, out["key"], "SOURCE_URL", "PASS", "INFO", "source_url", f"Drive folder ID {rid}")
        if isinstance(key, str):
            keys[key].append(i)
        ex = r.get("excluded_folder_urls")
        if ex is None:
            ex = []
        if not isinstance(ex, list):
            err("EXCLUSIONS_TYPE", "excluded_folder_urls", "excluded_folder_urls must be an array or null")
            ex = []
        ids = []
        for u in ex:
            xid, xe = parse_drive_folder_id(u)
            if xe:
                err("EXCLUSION_URL", "excluded_folder_urls", f"Excluded entry {u!r} invalid: {xe}")
            elif xid == rid:
                err("EXCLUSION_IS_ROOT", "excluded_folder_urls", "A project cannot exclude its own source root")
            else:
                ids.append(xid)
        if len(ids) != len(set(ids)):
            rev("DUPLICATE_EXCLUSION", "excluded_folder_urls", "Duplicate excluded folder entries", "INFO")
        out["excluded_ids"] = sorted(set(ids))
        excl_by[i] = set(ids)
        # --- campaigns --------------------------------------------------------------------
        camps = r.get("campaigns")
        if camps is None:
            rev("CAMPAIGNS_MISSING", "campaigns", "campaigns is null (unresolved): YEAR/PROJECT_CODE paths stay unresolved")
            camps = []
        elif not isinstance(camps, list):
            err("CAMPAIGNS_TYPE", "campaigns", "campaigns must be an array or null")
            camps = []
        years, codes = Counter(), Counter()
        abbr = r.get("project_abbr") if isinstance(r.get("project_abbr"), str) else None
        for n, c in enumerate(camps):
            if not isinstance(c, dict):
                err("CAMPAIGN_TYPE", f"campaigns[{n}]", "campaign must be an object")
                continue
            bad = [k for k in c if k not in CAMPAIGN_FIELDS and not k.startswith("_")]
            if bad:
                rev("CAMPAIGN_UNKNOWN_FIELDS", f"campaigns[{n}]", f"Unknown campaign fields {bad}", "INFO")
            y, code, st = c.get("year"), c.get("project_code"), c.get("status")
            if y is None:
                rev("CAMPAIGN_YEAR_MISSING", f"campaigns[{n}].year", "year is null (unresolved)")
            elif not isinstance(y, int) or isinstance(y, bool) or not 1900 <= y <= 2100:
                err("CAMPAIGN_YEAR", f"campaigns[{n}].year", f"year {y!r} must be a 4-digit integer")
            else:
                years[y] += 1
            if code is None:
                rev("PROJECT_CODE_MISSING", f"campaigns[{n}].project_code", "project_code is null (unresolved)")
            elif not isinstance(code, str) or not CODE_RE.match(code):
                err("PROJECT_CODE_FORMAT", f"campaigns[{n}].project_code", f"project_code {code!r} must be uppercase ASCII [A-Z][A-Z0-9-]")
            else:
                codes[code] += 1
                if abbr and isinstance(y, int) and code != f"{abbr}{y % 100:02d}":
                    rev("PROJECT_CODE_PATTERN", f"campaigns[{n}].project_code",
                        f"project_code {code} differs from master candidate pattern [ABBR][YY]={abbr}{y % 100:02d}; confirm (kept as supplied)", "INFO")
            if st is not None and st not in CAMPAIGN_STATUS:
                err("CAMPAIGN_STATUS", f"campaigns[{n}].status", f"status must be one of {CAMPAIGN_STATUS} or null")
        for y, k in years.items():
            if k > 1:
                err("DUPLICATE_CAMPAIGN_YEAR", "campaigns", f"Campaign year {y} listed {k} times")
        for cd, k in codes.items():
            if k > 1:
                err("DUPLICATE_PROJECT_CODE", "campaigns", f"project_code {cd} used by {k} campaigns")
        # --- spatial scope ----------------------------------------------------------------
        scope = r.get("spatial_scope")
        sub = r.get("subareas")
        if scope is None:
            scope = "UNRESOLVED_SCOPE"
            rev("SPATIAL_SCOPE_MISSING", "spatial_scope", "spatial_scope null -> UNRESOLVED_SCOPE (discovery and review required)")
        if scope not in SPATIAL_SCOPES:
            err("SPATIAL_SCOPE", "spatial_scope", f"spatial_scope must be one of {SPATIAL_SCOPES}")
        elif scope == "WHOLE_AREA":
            if sub:
                err("WHOLE_AREA_HAS_SUBAREAS", "subareas", "WHOLE_AREA projects must not contain subareas (no artificial subareas)")
            if sub is None:
                rev("WHOLE_AREA_SUBAREAS_NULL", "subareas", "Use [] to confirm absence of designated subareas", "INFO")
            wf = r.get("whole_area_folder")
            if wf is None:
                rev("WHOLE_AREA_FOLDER_MISSING", "whole_area_folder", "whole_area_folder null: [AREA_FOLDER] stays unresolved (no default is inferred)")
            elif not isinstance(wf, str) or wf != wf.strip() or not wf or UNSAFE_COMPONENT.search(wf) or "[" in wf:
                err("WHOLE_AREA_FOLDER", "whole_area_folder", f"whole_area_folder {wf!r} is not a safe single folder name")
        elif scope == "MULTI_AREA":
            if r.get("whole_area_folder") is not None:
                rev("MULTI_AREA_WHOLE_FOLDER", "whole_area_folder", "whole_area_folder ignored for MULTI_AREA (use an approved subarea row if a project-wide scope is needed)", "INFO")
            if not sub:
                rev("MULTI_AREA_NO_SUBAREAS", "subareas", "MULTI_AREA with empty/null subareas requires review; area-dependent paths unresolved")
            self._subareas(i, out, sub or [], err, rev)
        else:  # UNRESOLVED_SCOPE
            rev("UNRESOLVED_SCOPE", "spatial_scope", "Spatial scope unresolved: run discovery and review before entity-specific paths")
            if sub:
                rev("UNRESOLVED_SCOPE_SUBAREAS", "subareas", "Subareas supplied under UNRESOLVED_SCOPE are recorded as candidates only")
        out["scope"] = scope
        return out

    def _subareas(self, i, out, sub, err, rev) -> None:
        if not isinstance(sub, list):
            err("SUBAREAS_TYPE", "subareas", "subareas must be an array")
            return
        seen = {f: Counter() for f in SUBAREA_FIELDS}
        for n, a in enumerate(sub):
            if not isinstance(a, dict):
                err("SUBAREA_TYPE", f"subareas[{n}]", "subarea must be an object")
                continue
            for f in SUBAREA_FIELDS:
                v = a.get(f)
                if v is None:
                    rev("SUBAREA_FIELD_MISSING", f"subareas[{n}].{f}", f"{f} is null (unresolved); no code/folder is invented")
                    continue
                if not isinstance(v, str) or not v.strip():
                    err("SUBAREA_FIELD_TYPE", f"subareas[{n}].{f}", f"{f} must be a non-empty string")
                    continue
                seen[f][v.casefold()] += 1
            code = a.get("area_code")
            if isinstance(code, str) and not AREA_CODE_RE.match(code):
                err("AREA_CODE_FORMAT", f"subareas[{n}].area_code", f"area_code {code!r} must be uppercase ASCII [A-Z0-9-]")
            fol = a.get("area_folder")
            if isinstance(fol, str) and (fol != fol.strip() or UNSAFE_COMPONENT.search(fol) or "[" in fol):
                err("AREA_FOLDER_FORMAT", f"subareas[{n}].area_folder", f"area_folder {fol!r} is not a safe single folder name")
        for f, c in seen.items():
            for v, k in c.items():
                if k > 1:
                    err(f"DUPLICATE_SUBAREA_{f.upper()}", "subareas", f"Duplicate {f} {v!r} within project")


# ------------------------------------------------------------------------------------------------
def _val(v: Any, approval_ref: str, conflict: bool = False, note: str = "") -> dict[str, Any]:
    if v is None:
        return {"value": None, "evidence_status": "NOT_PROVIDED", "approval_status": "UNRESOLVED", "evidence_ref": []}
    return {"value": v, "evidence_status": "USER_SUPPLIED", "approval_status": "CONFLICT_REVIEW" if conflict else "APPROVED",
            "approval_ref": approval_ref, "evidence_ref": [approval_ref], **({"note": note} if note else {})}


def build_project_config(rec: dict[str, Any], list_hash: str, evidence: dict[str, Any] | None = None,
                         base_config: dict[str, Any] | None = None, master_version: str = "GDA_v1.1") -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """PROJECT_CONFIG.json for one enabled record. `evidence` = values observed in the source
    (e.g. {'project_code': 'BK26', 'years': [2026], 'license_id': ..., 'root_name': ...}).
    `base_config` = an existing evidence-derived config whose NOT_APPROVED candidates fill nulls."""
    r = rec["raw"]
    key = r["project_key"]
    ref = f"PROJECT_LIST:{list_hash[:12]}#{key}"
    ev = evidence or {}
    conflicts: list[dict[str, Any]] = []

    def conflict(field: str, supplied: Any, observed: Any) -> bool:
        if supplied is None or observed in (None, [], "") or str(supplied) == str(observed):
            return False
        if isinstance(observed, list) and supplied in observed:
            return False
        conflicts.append({"project_key": key, "field": field, "supplied": supplied, "observed": observed, "severity": "HIGH",
                          "message": f"Supplied {field}={supplied!r} differs from source evidence {observed!r}; supplied value kept, "
                                     "marked CONFLICT_REVIEW (not executable) until confirmed."})
        return True

    def from_base(field: str) -> dict[str, Any] | None:
        b = (base_config or {}).get(field)
        if isinstance(b, dict) and b.get("value") is not None:
            return {**b, "approval_status": "NOT_APPROVED", "note": "Evidence candidate (PROJECT_LIST value null)"}
        return None

    cfg: dict[str, Any] = {"config_version": None, "master_version": master_version,
                           "naming_standard_version": master_version.replace("GDA_v", "GDA_NAMES_v"),
                           "mode": "MIGRATION_PLAN", "allow_production_write": False,
                           "input_provenance": {"source": "PROJECT_LIST", "list_sha256": list_hash, "record_index": rec["index"],
                                                "generated_at": utc_now(), "notes": r.get("notes")}}
    for f in ("project_key", "project_name", "project_abbr", "license_id"):
        v = r.get(f)
        cfg[f] = _val(v, ref, conflict(f, v, ev.get(f))) if v is not None else (from_base(f) or _val(None, ref))
    camps = []
    base_camps = (base_config or {}).get("campaigns") or []
    for n, c in enumerate(r.get("campaigns") or []):
        y, code = c.get("year"), c.get("project_code")
        cy = _val(y, ref, conflict(f"campaigns[{n}].year", y, ev.get("years")))
        cc = _val(code, ref, conflict(f"campaigns[{n}].project_code", code, ev.get("project_codes")))
        if code is None and len(r.get("campaigns") or []) == 1 and base_camps:
            cc = {**(base_camps[0].get("project_code") or {}), "approval_status": "NOT_APPROVED"} if (base_camps[0].get("project_code") or {}).get("value") else cc
        camps.append({"year": cy, "project_code": cc, "status": c.get("status"), "areas": []})
    cfg["campaigns"] = camps
    scope = rec.get("scope") or "UNRESOLVED_SCOPE"
    sub_rows = []
    for a in (r.get("subareas") or []) if scope == "MULTI_AREA" else []:
        code = a.get("area_code")
        sub_rows.append({"area_uid": f"{key}::AREA::{code}" if code else None, "area_name": _val(a.get("area_name"), ref),
                         "area_code": _val(code, ref), "area_folder": _val(a.get("area_folder"), ref), "source_ref": ref})
    wf = r.get("whole_area_folder") if scope == "WHOLE_AREA" else None
    cfg["area_model"] = {
        "area_mode": _val(scope, ref) if r.get("spatial_scope") else {"value": "UNRESOLVED_SCOPE", "evidence_status": "NOT_PROVIDED", "approval_status": "UNRESOLVED"},
        "project_has_subareas": _val(False, ref) if scope == "WHOLE_AREA" else (_val(True, ref) if scope == "MULTI_AREA" else _val(None, ref)),
        "whole_area_approved": scope == "WHOLE_AREA" and wf is not None,
        "whole_area_folder": _val(wf, ref),
        "whole_area_code": {"value": None, "approval_status": "NOT_APPLICABLE", "note": "No artificial area code is assigned."},
        "subarea_register_status": "CONFIRMED_EMPTY" if scope == "WHOLE_AREA" and r.get("subareas") == [] else
                                   ("PROVIDED" if sub_rows else ("NOT_PROVIDED" if scope != "WHOLE_AREA" else None)),
        "subareas": sub_rows,
    }
    cfg["naming_adapters"] = ([a for a in (base_config or {}).get("naming_adapters") or [] if a.get("applies_when_area_mode") == "WHOLE_AREA"]
                              or default_whole_area_adapters()) if scope == "WHOLE_AREA" else []
    for k in ("observed_spatial_labels", "crs_refs", "laboratories", "instrument_candidates", "historical_surveys", "remote_surveys",
              "field_returns", "geophysics_surveys", "instrument_sessions", "submissions", "trench_register", "pit_register",
              "pit_line_register", "drillhole_register", "rig_register", "crew_register", "target_register", "approved_instruments",
              "approved_id_aliases", "approved_sop_refs", "approved_source_profiles", "approved_naming_exceptions", "approved_product_codes",
              "approved_name_overrides"):
        cfg[k] = (base_config or {}).get(k, [] if k != "qa_thresholds" else {})
    cfg["timezone"] = (base_config or {}).get("timezone")
    cfg["naming_policy"] = (base_config or {}).get("naming_policy", "PRESERVE_ORIGINALS")
    base_src = (base_config or {}).get("source") or {}
    cfg["source"] = {"source_url": r.get("source_url"), "source_root_id": rec["root_id"], "root_type": r.get("root_type"),
                     "excluded_folder_ids": rec["excluded_ids"],
                     "source_root_name_observed": ev.get("root_name") or base_src.get("source_root_name_observed"),
                     "gda_branch_name": base_src.get("gda_branch_name", "1. Geological Data Acquisition"),
                     "gda_branch_id": base_src.get("gda_branch_id") if base_src.get("source_root_id") == rec["root_id"] else None,
                     "shared_drive_id": base_src.get("shared_drive_id") if base_src.get("source_root_id") == rec["root_id"] else None,
                     "non_gda_branch_names": base_src.get("non_gda_branch_names", [])}
    cfg["approved_by"] = None
    cfg["approval_ref"] = ref
    h = config_hash(cfg)
    cfg["config_version"] = f"PL-{h[:12]}"
    cfg["config_sha256"] = h
    return cfg, conflicts


def config_hash(cfg: dict[str, Any]) -> str:
    """Hash of the configuration content (provenance timestamp and self-referencing fields excluded)."""
    return sha256_text(canonical_json({k: v for k, v in cfg.items() if k not in ("input_provenance", "config_version", "config_sha256")}))


def default_whole_area_adapters() -> list[dict[str, Any]]:
    return [{"adapter_id": "NA-WA-01", "token": "AREA_CODE", "applies_when_area_mode": "WHOLE_AREA", "adapter_type": "OMIT_AREA_CODE",
             "proposal": "Omit the [AREA_CODE] segment and its joining separator in master names/paths for projects without subareas.",
             "approval_status": "PROPOSED", "approved_by": None, "approval_ref": None},
            {"adapter_id": "NA-WA-02", "token": "AREA_ID", "applies_when_area_mode": "WHOLE_AREA", "adapter_type": "AREA_ID_TO_PROJECT_CODE",
             "proposal": "[AREA_ID] (= PROJECT_CODE-AREA_CODE) resolves to [PROJECT_CODE] for projects without subareas; existing IDs are not rewritten.",
             "approval_status": "PROPOSED", "approved_by": None, "approval_ref": None}]


def exclusion_rules_for(cfg: dict[str, Any]) -> dict[str, Any]:
    return {"rules_version": "EXCL-1.0", "project_key": cfg["project_key"]["value"],
            "excluded_roots": [{"folder_id": x, "policy": "ARCHIVE_ONLY_PRESERVE_INTACT", "inspect_descendants": False,
                                "shortcut_policy": "RECORD_NEVER_FOLLOW", "source_ref": cfg["approval_ref"]} for x in cfg["source"]["excluded_folder_ids"]]}


def revalidate_before_execution(cfg_path: Path, expected_sha256: str, live_root: dict[str, Any] | None) -> list[str]:
    """Pre-execution source configuration revalidation: config unchanged + root still the same folder."""
    from .common import read_json
    cfg = read_json(cfg_path)
    problems = []
    h = config_hash(cfg)
    if cfg.get("config_sha256") != expected_sha256 or h != expected_sha256:
        problems.append("PROJECT_CONFIG changed since plan approval")
    if live_root is None:
        problems.append("Source root not readable")
    elif live_root.get("trashed") or live_root.get("id") != cfg["source"]["source_root_id"]:
        problems.append("Source root missing, trashed or different")
    return problems


def write_global_artifacts(out_dir: Path, result: dict[str, Any], configs: dict[str, dict[str, Any]], conflicts: list[dict[str, Any]],
                           statuses: dict[str, dict[str, Any]] | None = None) -> list[Path]:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    out_dir.mkdir(parents=True, exist_ok=True)
    statuses = statuses or {}
    v = out_dir / "PROJECT_LIST_VALIDATION.csv"
    write_csv(v, ["record_index", "project_key", "check", "status", "severity", "field", "message"],
              [[r[k] for k in ("record_index", "project_key", "check", "status", "severity", "field", "message")] for r in result["rows"]])
    issues = list(result["issues"])
    for c in conflicts:
        issues.append({"issue_id": f"GCI-{len(issues) + 1:04d}", "record_index": "", "project_key": c["project_key"], "field": c["field"],
                       "severity": c["severity"], "category": "SOURCE_EVIDENCE_CONFLICT", "message": c["message"], "status": "OPEN",
                       "resolution": "Confirm supplied value or correct PROJECT_LIST; never silently replaced."})
    gi = out_dir / "GLOBAL_CONFIGURATION_ISSUES.csv"
    write_csv(gi, ["issue_id", "record_index", "project_key", "field", "severity", "category", "message", "status", "resolution"],
              [[i[k] for k in ("issue_id", "record_index", "project_key", "field", "severity", "category", "message", "status", "resolution")] for i in issues])
    index = {"generated_at": utc_now(), "project_list_sha256": result["list_hash"], "projects": []}
    for rec in result["records"]:
        key = rec["key"]
        cfg = configs.get(key or "")
        index["projects"].append({"record_index": rec["index"], "project_key": key, "enabled": rec["enabled"], "status": rec.get("status"),
                                  "source_root_id": rec["root_id"], "spatial_scope": rec.get("scope"),
                                  "config_version": cfg["config_version"] if cfg else None, "config_sha256": cfg["config_sha256"] if cfg else None,
                                  **statuses.get(key or "", {})})
    ix = write_json(out_dir / "GLOBAL_PROJECT_CONFIG_INDEX.json", index)
    wb = Workbook()
    ws = wb.active
    ws.title = "PROJECTS"
    hdr = ["record_index", "enabled", "status", "project_key", "project_name", "project_abbr", "campaigns", "spatial_scope", "whole_area_folder",
           "subareas", "source_root_id", "excluded_folders", "license_id", "config_version", "discovery", "plan", "plan_hash", "validation", "open_issues"]
    ws.append(hdr)
    for c in ws[1]:
        c.font = Font(bold=True)
    open_by = Counter(i["project_key"] for i in issues)
    for rec in result["records"]:
        r = rec["raw"] if isinstance(rec["raw"], dict) else {}
        key = rec["key"] or ""
        st = statuses.get(key, {})
        ws.append([rec["index"], rec["enabled"], rec.get("status"), key, r.get("project_name"), r.get("project_abbr"),
                   "; ".join(f"{c.get('year')}:{c.get('project_code')}:{c.get('status')}" for c in (r.get("campaigns") or []) if isinstance(c, dict)),
                   rec.get("scope"), r.get("whole_area_folder"),
                   "; ".join(f"{a.get('area_code')}={a.get('area_folder')}" for a in (r.get("subareas") or []) if isinstance(a, dict)),
                   rec["root_id"], len(rec["excluded_ids"]), r.get("license_id"), (configs.get(key) or {}).get("config_version"),
                   st.get("discovery"), st.get("plan"), st.get("plan_hash"), st.get("validation"), open_by.get(key, 0)])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    w2 = wb.create_sheet("ISSUES")
    w2.append(["issue_id", "project_key", "field", "severity", "category", "message", "status"])
    for i in issues:
        w2.append([i["issue_id"], i["project_key"], i["field"], i["severity"], i["category"], i["message"], i["status"]])
    w2.freeze_panes = "A2"
    w2.auto_filter.ref = w2.dimensions
    reg = out_dir / "GLOBAL_PROJECT_REGISTER.xlsx"
    wb.save(reg)
    return [v, gi, ix, reg]
