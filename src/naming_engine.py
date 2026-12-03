"""File naming engine – Master v1.1 Section 04A.

Distinguishes original_filename, controlled_logical_filename, proposed_physical_filename and
actual_destination_filename (the latter only exists after execution).

Policy (naming_policy=PRESERVE_ORIGINALS): source originals keep their physical names; a logical
controlled name is produced only when every token of the applicable rule is resolved from APPROVED
values. Dates, versions, sequences and release numbers are never invented.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .area_model import AREA_TOKENS, AreaModel
from .common import REPEATED_EXT, VAGUE_TOKENS, path_component_issues, split_ext

TOKEN_RE = re.compile(r"\[([A-Z][A-Z0-9_]*)\]")
NEVER_AUTO_TOKENS = {"VERSION", "SEQ", "DATE", "DAY", "TIME", "NN", "RNN", "BATCH_ID", "SOURCE_SEQ", "QUALIFIER", "PRODUCT_CODE",
                     "VIEW_CODE", "WALL", "CERT_ID", "DEPTH_FROM", "DEPTH_TO", "BOX_FROM", "BOX_TO", "OPERATOR_CODE", "GEOLOGIST_CODE",
                     "SENSOR_CODE", "METHOD_CODE", "CHANNEL_CODE", "INSTRUMENT_CODE", "DOC_CODE", "FORM_CODE", "DATASET_ID", "DECISION_ID",
                     "AUDIT_ID", "SHIFT_CODE", "RIG_CODE", "APPROVED_PRODUCT_CODE", "SCOPE_ID", "EXACT_CONTROLLED_BASENAME",
                     "APPROVED_PARENT_STEM", "COMPOUND_EXT", "RAW_FROM", "RAW_TO", "WASH_ID"}
PROTECTED_PROFILES = {"P01", "P02", "P03", "P04", "P05", "P06", "P07", "P08"}
MIME_EXT = {
    "application/pdf": {"pdf"}, "image/jpeg": {"jpg", "jpeg"}, "image/png": {"png"}, "image/tiff": {"tif", "tiff"},
    "text/csv": {"csv"}, "application/zip": {"zip"}, "application/x-zip-compressed": {"zip"},
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {"xlsx"},
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {"docx"},
    "application/vnd.ms-excel": {"xls", "csv"}, "application/geopackage+sqlite3": {"gpkg"},
}
DATE_TOKENS = re.compile(r"(?<!\d)(20\d{2})[-_. ]?(\d{2})[-_. ]?(\d{2})(?!\d)")


def check_dates(name: str) -> tuple[str, list[str]]:
    """Calendar-validate date-like tokens in a filename (no interpretation as event date)."""
    bad = []
    seen = False
    for y, m, d in DATE_TOKENS.findall(name):
        seen = True
        try:
            dt.date(int(y), int(m), int(d))
        except ValueError:
            bad.append(f"{y}{m}{d}")
    if bad:
        return "FAIL", bad
    return ("PASS" if seen else "NOT_APPLICABLE"), []


def original_name_findings(name: str, mime: str, ext: str) -> list[str]:
    f = []
    for i in path_component_issues(name):
        f.append(i)
    if VAGUE_TOKENS.search(name):
        f.append("VAGUE_OR_LEGACY_REVISION_TOKEN")
    if REPEATED_EXT.search(name):
        f.append("REPEATED_EXTENSION")
    if " " in name:
        f.append("CONTAINS_SPACE")
    if ext and ext != ext.lower():
        f.append("UPPERCASE_EXTENSION")
    exp = MIME_EXT.get(mime)
    if exp and ext and ext.lower() not in exp:
        f.append(f"EXTENSION_MIME_MISMATCH({ext}/{mime})")
    if not ext and not mime.startswith("application/vnd.google-apps."):
        f.append("NO_EXTENSION")
    st, bad = check_dates(name)
    if st == "FAIL":
        f.append("INVALID_CALENDAR_DATE_TOKEN:" + ",".join(bad))
    return f


class NamingEngine:
    def __init__(self, naming_spec: dict[str, Any], config: dict[str, Any]):
        self.n_rules = {r["rule_id"]: r for r in naming_spec["n_rules"]}
        self.cat_rules = {r["rule_id"]: r for r in naming_spec["cat_rules"]}
        self.fixed = set(naming_spec.get("fixed_control_names", []))
        self.approved_profiles = set(config.get("approved_source_profiles") or [])
        self.approved_exceptions = {e.get("source_id") for e in (config.get("approved_naming_exceptions") or []) if isinstance(e, dict)}
        self.area = AreaModel.from_config(config)

    def rule_exists(self, rule_id: str | None) -> bool:
        return bool(rule_id) and (rule_id in self.n_rules or rule_id in self.cat_rules)

    def controlled_name(self, rule_id: str | None, token_values: dict[str, tuple[Any, str]], ext: str) -> tuple[str | None, list[str]]:
        """Build a controlled logical filename if every token is APPROVED; return (name|None, missing)."""
        if not rule_id or rule_id not in self.n_rules:
            return None, ["NO_APPLICABLE_RULE"]
        pat = self.n_rules[rule_id]["canonical_pattern"]
        if pat.startswith("NO_CANONICAL") or pat.startswith("EXACT_"):
            return None, [pat]
        # whole-area projects: only APPROVED project-wide adapters may remove/replace area tokens
        pat, _applied = self.area.adapt_template(pat)
        missing = []
        out = pat
        for tok in dict.fromkeys(TOKEN_RE.findall(pat)):
            if tok in NEVER_AUTO_TOKENS:
                missing.append(tok)
                continue
            if tok in AREA_TOKENS and tok not in token_values:
                v, basis, note = self.area.lookup(tok)
                token_values = {**token_values, tok: (v, basis)}
                if basis not in ("APPROVED", "CANDIDATE"):
                    missing.append(f"{tok}({note})")
                    continue
            v, basis = token_values.get(tok, (None, "MISSING"))
            if basis != "APPROVED":
                missing.append(tok if basis == "MISSING" else f"{tok}(CANDIDATE)")
                continue
            out = out.replace(f"[{tok}]", str(v))
        if missing:
            return None, missing
        out = out.replace(".ext", f".{ext}" if ext else "")
        return out, []

    def evaluate_source(self, f: dict[str, Any], cls: dict[str, Any], token_values: dict[str, tuple[Any, str]], action: str) -> dict[str, Any]:
        name, mime, ext = f["name"], f["mime_type"], (f.get("extension") or "")
        rule_id = cls.get("naming_rule_id")
        profiles = set(re.findall(r"P0\d", cls.get("source_profile") or ""))
        findings = original_name_findings(name, mime, ext)
        ctrl, missing = self.controlled_name(rule_id, token_values, split_ext(name)[1])
        date_check, _ = check_dates(name)
        row: dict[str, Any] = {
            "original_filename": name, "controlled_logical_filename": ctrl or "", "proposed_physical_filename": "",
            "naming_rule_id": rule_id or ("N083" if f.get("is_native") else "N005"),
            "token_check": "PASS" if ctrl else ("NOT_TESTED" if not rule_id else "FAIL_UNRESOLVED:" + ";".join(missing)),
            "date_check": date_check, "format_check": "FAIL" if any(x.startswith("EXTENSION_MIME") or x == "REPEATED_EXTENSION" for x in findings) else "PASS",
            "path_check": "FAIL" if any(x in ("UNSAFE_CHARACTER", "WINDOWS_RESERVED_NAME", "LEADING_OR_TRAILING_SPACE", "TRAILING_DOT") for x in findings) else "PASS",
            "findings": ";".join(findings), "disposition": "REVIEW", "reason": "",
        }
        if action in ("ARCHIVE_ONLY", "EXCLUDE", "REFERENCE_ONLY"):
            row.update(disposition="NOT_APPLICABLE_NO_ACTIVE_COPY", reason=f"{action}: original name preserved; no new active copy.")
            return row
        if action == "NEEDS_REVIEW":
            row.update(disposition="REVIEW", reason="Classification unresolved; no controlled name assigned (04A.1-7).")
            return row
        if f.get("is_native"):
            row["proposed_physical_filename"] = name
            row["naming_rule_id"] = "N083"
            row.update(disposition="REVIEW", reason="Native Google object: existing title kept as source exception pending approval (N083/P08); no extension appended.")
            return row
        protected = bool(profiles & PROTECTED_PROFILES) or action == "COPY_BUNDLE"
        if ctrl and not protected and action == "COPY_RENAME":
            row["proposed_physical_filename"] = ctrl
            row.update(disposition="PASS_CANONICAL", reason="Controlled name built from approved tokens.")
            return row
        row["proposed_physical_filename"] = name
        if f["file_id"] in self.approved_exceptions or (profiles and profiles <= self.approved_profiles):
            row.update(disposition="ACCEPTED_SOURCE_EXCEPTION", reason=f"Approved source profile {','.join(sorted(profiles))}: physical name preserved.")
        else:
            prof = ",".join(sorted(profiles)) or "none"
            row.update(disposition="REVIEW", reason=f"SOURCE_EXCEPTION_PENDING_APPROVAL (profile {prof}); physical name preserved"
                                                       + ("" if ctrl else f"; controlled logical name unresolved: {';'.join(missing)}"))
        return row

    def evaluate_generated(self, name: str, kind: str, catalog_id: str | None = None, expected: str | None = None) -> dict[str, Any]:
        issues = path_component_issues(name)
        if issues:
            return {"disposition": "FAIL_NAME", "rule_id": "N086", "reason": ";".join(issues)}
        if "[" in name or "]" in name:
            return {"disposition": "FAIL_NAME", "rule_id": "N086", "reason": "LITERAL_PLACEHOLDER"}
        if kind == "CONTROL":
            return {"disposition": "PASS_FIXED_CONTROL" if name in self.fixed or expected == name else "FAIL_NAME", "rule_id": "N086",
                    "reason": "Fixed control filename" if name in self.fixed or expected == name else "Not a registered fixed name"}
        if kind == "TEMPLATE":
            ok = expected is not None and name == expected
            return {"disposition": "PASS_FIXED_CONTROL" if ok else "FAIL_NAME", "rule_id": f"CAT-{catalog_id}" if catalog_id else "N086",
                    "reason": "Catalog template name per §04A.3" if ok else f"Expected {expected}"}
        if kind == "CATALOG":
            ok = expected is not None and name == expected
            return {"disposition": "PASS_CANONICAL" if ok else "FAIL_NAME", "rule_id": f"CAT-{catalog_id}", "reason": "Exact catalog filename" if ok else f"Expected {expected}"}
        return {"disposition": "REVIEW", "rule_id": "N005", "reason": "Unregistered generated file"}
