"""File-naming audit — Master v1.1 §04A applied to every planned active file.

Each planned active copy gets exactly one naming category:

  A  EXISTING_COMPLIANT       the original physical name already matches the applicable rule pattern
                              (portable syntax + every token value consistent with resolved values).
  B  STANDARDIZE_PHYSICAL     not protected; a controlled name can be built from evidence-backed tokens
                              -> COPY_RENAME (the original stays untouched in the archive).
  C  PRESERVE_UNDER_PROFILE   physical name kept under a *justified* source profile (P01–P08); a compliant
                              controlled logical name is recorded (04A.4: "physical filename remains exact;
                              record standardized logical dataset/product label").
  D  INSUFFICIENT_EVIDENCE    hold for review (04A.1-7): a required token, product code or profile justification is
                              missing. The physical name is not changed; the copy action is blocked (NAMING_HOLD).
  X  OUT_OF_GDA_NAMING_SCOPE  active non-GDA domain copies (Exploration Stage domains 2–7): §04A governs GDA only.

Nothing is invented. Token values come from (in order): naming-family token sources with explicit evidence
(regex over the source name/path), approved/proposed PROJECT_CONFIG values, generic name evidence (a single
calendar-valid date token, an existing vNN/RNN token, a vendor certificate ID), and — only when a project
config `naming_allocation_policy` exists — an allocation proposal (initial VERSION v01 / SEQ 001) that is
*labelled* as an allocation and blocks execution until approved. Source revision strings that are not vNN/RNN
(v1.0, v2.6, R3, FINAL) are never translated.

Source profiles from classification rules are *validated* against the file format; a profile that does not fit
(e.g. P07 'scan' on an authored .docx, P06 'photo' on a processed map) is rejected and the file is evaluated as a
standalone document. Linked bundle members (QGIS/QField, shapefile, raster sidecars, vendor scenes) are always
protected: they are never renamed individually (04A.1-6, 04A.4).

The module is project-agnostic: all project knowledge comes from PROJECT_CONFIG.naming_families.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter, defaultdict
from typing import Any

from .common import path_component_issues, split_ext, stable_id

TOKEN_RE = re.compile(r"\[([A-Z][A-Z0-9_]*)\]")
CATEGORY_LABEL = {"A": "A_EXISTING_COMPLIANT", "B": "B_STANDARDIZE_PHYSICAL", "C": "C_PRESERVE_UNDER_PROFILE",
                  "D": "D_INSUFFICIENT_EVIDENCE", "X": "X_OUT_OF_GDA_NAMING_SCOPE"}

# formats each profile may legitimately protect (validation of rule-assigned profiles)
PROFILE_FORMATS: dict[str, set[str]] = {
    "P01": {"hdf", "h5", "he5", "tif", "tiff", "jp2", "xml", "json", "zip", "safe", "dim", "img", "dat", "eph", "rpc", "txt", "jgw", "tfw",
            "ovr", "aux.xml", "met", "til", "imd", "rpb", "pvl"},
    "P02": None,                       # QField/QGIS package members: any format, but only inside a package/bundle
    "P03": {"shp", "shx", "dbf", "prj", "cpg", "sbn", "sbx", "qml", "sld", "tfw", "tifw", "wld", "tif", "tiff", "ovr", "msk", "aux.xml",
            "gpkg", "gpkg-wal", "gpkg-shm", "qgz", "qgs", "kml", "kmz", "geojson", "las", "laz", "jpg", "jpeg", "png", "pdf", "jgw", "pgw"},
    "P04": {"csv", "txt", "dat", "bin", "xyz", "xls", "xlsx", "zip", "log", "xml", "spc", "asd", "sig", "pdz", "gdb", "inv"},
    "P05": {"pdf", "csv", "xls", "xlsx", "txt", "zip"},
    "P06": {"jpg", "jpeg", "png", "tif", "tiff", "cr2", "cr3", "dng", "heic", "mp4", "mov", "wav", "m4a", "mp3"},
    "P07": {"pdf", "jpg", "jpeg", "png", "tif", "tiff"},
    "P08": {"zip", "7z", "rar", "gz", "tar", "qgz", "qgs"},
}
CAMERA_NAME = re.compile(r"^(IMG|DSC|DSCN|DCIM|JPEG|PXL|VID|MVIMG|PANO|P\d{7}|\d{8}[_-]\d{6}|IMG-\d{8}|photo)", re.I)
LINKED_BUNDLE_PROFILE = {"QGIS_QFIELD_PROJECT": "P02", "SHAPEFILE": "P03", "RASTER_WORLDFILE": "P03", "VENDOR_SCENE": "P01",
                         "VENDOR_SCENE_RPC_EPH": "P01", "LAB_CERTIFICATE_PAIR_CANDIDATE": "P05", "SOURCE_ARCHIVE": "P08"}
PACKAGE_BUNDLES = {"QGIS_QFIELD_PROJECT"}
SIDECAR_BUNDLES = {"SHAPEFILE", "RASTER_WORLDFILE", "VENDOR_SCENE", "VENDOR_SCENE_RPC_EPH"}

TOKEN_VALUE_RE = {
    "VERSION": r"(?:v\d{2,}|R\d{2,})", "NN": r"\d{2,}", "DATE": r"\d{4}-\d{2}-\d{2}", "DAY": r"\d{8}", "TIME": r"\d{6}", "SEQ": r"\d{3,}",
    "YEAR": r"\d{4}",
}
GENERIC_TOKEN_RE = r"[A-Za-z0-9][A-Za-z0-9\-]*"
VERSION_IN_NAME = re.compile(r"(?:^|[_\-. ])(v\d{2,}|R\d{2,})(?=$|[_\-. ])")
FOREIGN_VERSION = re.compile(r"(?:^|[_\-. ])(v\d(?:\.\d+)*|v\d+\.\d+|R\d|ver\d+|final|FINAL|Final|REVISED|latest)(?=$|[_\-. ])")
DATE_IN_NAME = re.compile(r"(?<!\d)(20\d{2})([-_. /]?)(\d{2})\2(\d{2})(?!\d)")


def _ext_of(name: str) -> str:
    low = name.lower()
    for comp in ("tif.aux.xml", "aux.xml", "gpkg-wal", "gpkg-shm", "safe.zip"):
        if low.endswith("." + comp):
            return comp
    return split_ext(name)[1].lower()


def _calendar_dates(name: str) -> list[str]:
    out = []
    for y, _sep, m, d in DATE_IN_NAME.findall(name):
        try:
            out.append(dt.date(int(y), int(m), int(d)).isoformat())
        except ValueError:
            continue
    return list(dict.fromkeys(out))


def _folder_days(path: str) -> tuple[set[str], str]:
    """Calendar days stated by the nearest dated source folder: 'YYYY.MM.DD' / 'YYYY MM DD' or a range 'YYYYMMDD_DD[_DD]'."""
    comps = path.split("/")[:-1]
    for comp in reversed(comps):
        m = re.fullmatch(r"(\d{4})[. ](\d{2})[. ](\d{2})", comp)
        if m:
            return {"".join(m.groups())}, comp
        m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})((?:_\d{2})*)", comp)
        if m:
            y, mo, d, rest = m.groups()
            return {y + mo + d} | {y + mo + x for x in rest.split("_") if x}, comp
    return set(), ""


def pattern_regex(pattern: str, values: dict[str, str]) -> re.Pattern[str] | None:
    """Regex for an N-rule canonical pattern; resolved token values must appear verbatim."""
    if pattern.startswith(("NO_CANONICAL", "EXACT_")):
        return None
    out, pos = [], 0
    for m in TOKEN_RE.finditer(pattern):
        out.append(re.escape(pattern[pos:m.start()]))
        tok = m.group(1)
        if tok in values and values[tok]:
            out.append(re.escape(str(values[tok])))
        else:
            out.append(f"(?:{TOKEN_VALUE_RE.get(tok, GENERIC_TOKEN_RE)})")
        pos = m.end()
    tail = pattern[pos:]
    if tail.endswith(".ext"):
        tail_rx = re.escape(tail[:-4]) + r"\.[a-z0-9]+(?:\.[a-z0-9]+)?"
    else:                                   # logical wrapper patterns carry no extension; the physical file may
        tail_rx = re.escape(tail) + r"(?:\.[a-z0-9]+)?"
    return re.compile("^" + "".join(out) + tail_rx + "$")


class NamingAudit:
    """Evaluates planner rows; families come from PROJECT_CONFIG.naming_families."""

    def __init__(self, cfg: dict[str, Any], naming_spec: dict[str, Any], resolver: Any):
        self.cfg = cfg or {}
        self.n_rules = {r["rule_id"]: r for r in naming_spec["n_rules"]}
        self.resolver = resolver
        self.families = [f for f in (self.cfg.get("naming_families") or []) if f.get("status") != "WITHDRAWN"]
        self.alloc = self.cfg.get("naming_allocation_policy") or {}
        self.approved_profiles = set(self.cfg.get("approved_source_profiles") or [])
        self._pkg_cache: dict[str, dict[str, Any]] = {}
        # evidence registers (PROJECT_CONFIG.evidence_registers): source-derived lookup tables, e.g. sample label -> measurement day
        self.registers = {r["register_id"]: r for r in (self.cfg.get("evidence_registers") or []) if r.get("status") != "WITHDRAWN"}
        self._compiled: dict[str, list[tuple[str, re.Pattern[str]]]] = {}
        for fam in self.families:
            m = fam.get("match") or {}
            self._compiled[fam["family_id"]] = [(k, re.compile(v)) for k, v in m.items() if k.endswith("_regex")]

    # ---------------------------------------------------------------------------------------------
    def _family(self, f: dict[str, Any], c: dict[str, Any], bundle_type: str | None) -> dict[str, Any] | None:
        for fam in self.families:
            m = fam.get("match") or {}
            if m.get("classification_rule_in") and c.get("rule_id") not in m["classification_rule_in"]:
                continue
            if m.get("ext_in") and _ext_of(f["name"]) not in m["ext_in"]:
                continue
            if m.get("ext_not_in") and _ext_of(f["name"]) in m["ext_not_in"]:
                continue
            if m.get("bundle_type_in") and (bundle_type or "") not in m["bundle_type_in"]:
                continue
            if "is_bundle_member" in m and bool(bundle_type) != bool(m["is_bundle_member"]):
                continue
            ok = True
            for key, rx in self._compiled[fam["family_id"]]:
                target = {"path_regex": f["relative_path"], "name_regex": f["name"], "folder_regex": f.get("folder_path") or ""}[key]
                if not rx.search(target):
                    ok = False
                    break
            if ok:
                return fam
        return None

    def _profile(self, f: dict[str, Any], c: dict[str, Any], fam: dict[str, Any] | None, bundle_type: str | None) -> tuple[str, str, str]:
        """(profile, basis, rejection_note). Basis: LINKED_BUNDLE / FAMILY / RULE_VALIDATED / NATIVE / NONE."""
        if bundle_type in LINKED_BUNDLE_PROFILE:
            prof = LINKED_BUNDLE_PROFILE[bundle_type]
            return prof, f"LINKED_BUNDLE:{bundle_type}", ""
        if fam and fam.get("profile"):
            return fam["profile"], f"FAMILY:{fam['family_id']}", ""
        if f.get("is_native"):
            return "P08", "NATIVE_GOOGLE_OBJECT", ""
        ext = _ext_of(f["name"])
        notes = []
        for prof in re.findall(r"P0\d", c.get("source_profile") or ""):
            allowed = PROFILE_FORMATS.get(prof)
            if prof == "P02":
                notes.append("P02 rejected: not a member of a QField/QGIS package")
                continue
            if allowed is not None and ext not in allowed:
                notes.append(f"{prof} rejected: format .{ext} is not a {prof} format")
                continue
            if prof == "P06" and ext in ("png",) and not CAMERA_NAME.search(f["name"]):
                notes.append("P06 rejected: .png without camera/capture naming (likely a generated figure)")
                continue
            return prof, f"RULE_VALIDATED:{c.get('rule_id')}", ""
        return "", "NONE", "; ".join(notes)

    # ---------------------------------------------------------------------------------------------
    def _alloc_status(self) -> str:
        """VERSION/SEQ allocation for NEW controlled copies: APPROVED only when the owner approved the allocation policy
        (a migration-assigned logical label, never a historical source version)."""
        return "APPROVED" if self.alloc.get("approval_status") == "APPROVED" else "ALLOCATION_PROPOSED"

    def _token(self, tok: str, ctx: dict[str, Any], fam: dict[str, Any] | None, hints: dict[str, str]) -> tuple[str | None, str, str]:
        """(value, status, evidence); status APPROVED / PROPOSED / ALLOCATION_PROPOSED / MISSING."""
        src = ((fam or {}).get("token_sources") or {}).get(tok)
        if src:
            if "value" in src:
                return src["value"], src.get("status", "PROPOSED"), src.get("evidence", f"family {fam['family_id']}")
            text = {"name": ctx["name"], "stem": ctx["stem"], "path": ctx["path"], "package_name": ctx.get("package_name") or "",
                    "folder": ctx["folder"], "parent": ctx["parent"]}[src.get("from", "name")]
            m = re.search(src["regex"], text)
            if m:
                v = src.get("template", "{0}")
                groups = [m.group(0)] + [g or "" for g in m.groups()]
                v = v.format(*groups)
                if src.get("upper"):
                    v = v.upper()
                if src.get("register"):
                    v, why = self._register_lookup(src["register"], v, src.get("register_field", "value"))
                    if v is None:
                        return None, "MISSING", f"{tok}: {why}"
                    return v, src.get("status", "PROPOSED"), f"{src.get('from', 'name')}={text!r} -> {why}"
                if src.get("map"):
                    if v not in src["map"]:
                        return None, "MISSING", f"{tok}: value {v!r} not in the family's controlled map"
                    v = src["map"][v]
                if src.get("check_folder_date"):
                    allowed, label = _folder_days(ctx["path"])
                    if allowed and v.replace("-", "") not in allowed:
                        return None, "MISSING", f"{tok}: name date {v} conflicts with folder date {label} (not corrected)"
                if src.get("portable"):
                    v = re.sub(r"-{2,}", "-", re.sub(r"[^A-Za-z0-9\-]", "-", v)).strip("-")
                if src.get("calendar") == "DATE":
                    try:
                        dt.date.fromisoformat(v)
                    except ValueError:
                        return None, "MISSING", f"{text!r}: not a calendar date"
                if src.get("calendar") == "DAY":
                    try:
                        dt.date(int(v[:4]), int(v[4:6]), int(v[6:8]))
                    except (ValueError, IndexError):
                        return None, "MISSING", f"{text!r}: not a calendar day"
                return v, src.get("status", "PROPOSED"), f"{src.get('from', 'name')}={text!r}"
            if not src.get("fallback"):
                return None, "MISSING", f"{tok}: family pattern did not match"
        if tok == "AREA_ID":
            for ad in self.cfg.get("naming_adapters") or []:
                if ad.get("token") == "AREA_ID" and ad.get("adapter_type") == "AREA_ID_TO_PROJECT_CODE":
                    v, basis = self.resolver.lookup("PROJECT_CODE", hints)
                    if v is not None:
                        ok = ad.get("approval_status") == "APPROVED" and basis == "APPROVED"
                        return str(v), "APPROVED" if ok else "PROPOSED", f"naming adapter {ad.get('adapter_id')} ({ad.get('approval_status')}): AREA_ID -> PROJECT_CODE"
        if tok in ("PROJECT_CODE", "PROJECT_KEY", "YEAR", "AREA_ID", "AREA_CODE", "SURVEY_ID", "HIST_SURVEY_ID", "SUBMISSION_ID", "LAB_CODE",
                   "LINE_ID", "INSTRUMENT_FOLDER", "LAB_FOLDER"):
            v, basis = self.resolver.lookup(tok, hints)
            if v is not None:
                return str(v), "APPROVED" if basis == "APPROVED" else "PROPOSED", f"PROJECT_CONFIG {tok} ({basis})"
        if tok in ("DATE", "DAY"):
            dates = _calendar_dates(ctx["stem"])
            if len(dates) == 1:
                v = dates[0] if tok == "DATE" else dates[0].replace("-", "")
                return v, "PROPOSED", f"single calendar-valid date token in source name {ctx['name']!r}"
            return None, "MISSING", "no single calendar-valid date in source name" if not dates else f"ambiguous dates {dates}"
        if tok in ("VERSION", "NN"):
            m = VERSION_IN_NAME.search(ctx["stem"])
            if m:
                v = m.group(1)
                return (v[1:] if tok == "NN" else v), "PROPOSED", f"version token {v!r} present in source name"
            fm = FOREIGN_VERSION.search(ctx["stem"])
            if fm:
                return None, "MISSING", f"source revision string {fm.group(1)!r} is not vNN/RNN; not translated (04A.2)"
            pol = (self.alloc.get("VERSION") or {})
            if pol.get("value"):
                v = pol["value"]
                return (v[1:] if tok == "NN" else v), self._alloc_status(), pol.get("evidence", "initial version allocation (policy)")
            return None, "MISSING", "no version evidence"
        if tok == "SEQ":
            pol = (self.alloc.get("SEQ") or {})
            if pol.get("value") and ctx.get("single_member"):
                return pol["value"], self._alloc_status(), pol.get("evidence", "initial sequence allocation (policy)")
            return None, "MISSING", "no approved sequence"
        if tok == "CERT_ID":
            m = re.fullmatch(r"(UB\d{5,})", ctx["stem"], re.I)
            if m:
                # exact vendor ID read from the file name; approved only through the owner-approved naming family that governs the file
                return m.group(1).upper(), ("APPROVED" if (fam or {}).get("approval_status") == "APPROVED" else "PROPOSED"),                     f"exact vendor certificate ID in source name {ctx['name']!r}"
        if tok in hints and hints[tok]:
            return hints[tok], "APPROVED" if hints.get(f"{tok}__approved") == "true" else "PROPOSED", f"token hint {tok}"
        return None, "MISSING", f"{tok}: no evidence"

    def _register_lookup(self, reg_id: str, raw: str, field: str) -> tuple[str | None, str]:
        """Look a source-observed value up in an evidence register (normalised key); ambiguity or absence -> None."""
        reg = self.registers.get(reg_id)
        if not reg:
            return None, f"evidence register {reg_id} not configured"
        m = re.match(reg["key_regex"], raw.strip(), re.I)
        if not m:
            return None, f"{raw!r} does not match register {reg_id} key pattern"
        groups = [m.group(0)] + [g or "" for g in m.groups()]
        for i in reg.get("key_int_groups") or []:
            groups[i] = str(int(groups[i])) if groups[i] else groups[i]
        key = reg["key_template"].format(*groups).upper()
        e = (reg.get("entries") or {}).get(key)
        if not e:
            return None, f"{raw!r} (key {key}) not found in register {reg_id}"
        if e.get("ambiguous"):
            return None, f"key {key} is ambiguous in register {reg_id}: {e.get('ambiguous')}"
        val = e.get(field)
        if not val:
            return None, f"register {reg_id} entry {key} has no {field}"
        return str(val), f"register {reg_id}[{key}].{field}={val} ({e.get('basis', reg.get('evidence', ''))})"

    def _dataset_id(self, fam: dict[str, Any] | None, f: dict[str, Any], res: dict[str, Any], default: str) -> str:
        """Logical dataset identity. Families may declare that several physical objects represent ONE logical dataset:
        equivalence_key  (template over resolved token values, e.g. a QField return batch delivered as ZIP and unzipped)
        logical_identity NAME_SIZE_MTIME (byte-identical-candidate copies of the same source object in two folders)."""
        if fam and fam.get("equivalence_key") and res.get("name"):
            try:
                return stable_id("LDS", fam.get("equivalence_group", fam["family_id"]), fam["equivalence_key"].format(**res["values"]))
            except (KeyError, IndexError):
                return default
        if fam and fam.get("logical_identity") == "NAME_SIZE_MTIME":
            return stable_id("LDS", fam["family_id"], f["name"], str(f.get("size_bytes")), str(f.get("modified_time")))
        return default

    def _build(self, pattern: str, ctx: dict[str, Any], fam: dict[str, Any] | None, hints: dict[str, str]) -> dict[str, Any]:
        if pattern.startswith(("NO_CANONICAL", "EXACT_")):
            return {"name": None, "values": {}, "status": "MISSING", "missing": [pattern], "evidence": [], "statuses": {}}
        # whole-area adapters (NA-WA-01/02) are applied by the resolver's area model through AREA_ID lookup
        vals, stats, ev, missing = {}, {}, [], []
        for tok in dict.fromkeys(TOKEN_RE.findall(pattern)):
            v, st, e = self._token(tok, ctx, fam, hints)
            if v is None:
                missing.append(f"{tok}({e})")
                continue
            vals[tok], stats[tok] = v, st
            ev.append(f"{tok}={v} [{st}; {e}]")
        if missing:
            return {"name": None, "values": vals, "status": "MISSING", "missing": missing, "evidence": ev, "statuses": stats}
        out = pattern
        for tok, v in vals.items():
            out = out.replace(f"[{tok}]", str(v))
        ext = ctx["ext"]
        out = out.replace(".ext", f".{ext}" if ext else "")
        status = "APPROVED" if all(s == "APPROVED" for s in stats.values()) else (
            "ALLOCATION_PROPOSED" if "ALLOCATION_PROPOSED" in stats.values() else "PROPOSED")
        issues = path_component_issues(out)
        if issues:
            return {"name": None, "values": vals, "status": "MISSING", "missing": [f"UNPORTABLE_RESULT({';'.join(issues)})"], "evidence": ev, "statuses": stats}
        return {"name": out, "values": vals, "status": status, "missing": [], "evidence": ev, "statuses": stats}

    # ---------------------------------------------------------------------------------------------
    def _package(self, root: str, name: str, fam: dict[str, Any] | None, hints: dict[str, str], ctx_base: dict[str, Any]) -> dict[str, Any]:
        if root in self._pkg_cache:
            return self._pkg_cache[root]
        pkg_ctx = {**ctx_base, "package_name": name, "stem": split_ext(name)[0], "name": name, "ext": ""}
        patterns = (fam or {}).get("package_logical_patterns") or [{"rule_id": "N084", "pattern": self.n_rules["N084"]["canonical_pattern"]}]
        res, used = None, None
        for p in patterns:
            res = self._build(p["pattern"], pkg_ctx, {**(fam or {}), "token_sources": {**((fam or {}).get("token_sources") or {}), **(p.get("token_sources") or {})}}, hints)
            used = p
            if res["name"]:
                break
        out = {"dataset_id": stable_id("LDS", root), "root": root, "package_name": name, "rule_id": used["rule_id"], "res": res}
        self._pkg_cache[root] = out
        return out

    def evaluate(self, *, f: dict[str, Any], c: dict[str, Any], disp: str, hints: dict[str, str], bundle: dict[str, Any] | None,
                 bundle_role: str, scope: str, copy_actions: tuple[str, ...]) -> dict[str, Any]:
        name = f["name"]
        stem, _ = split_ext(name)
        ext = _ext_of(name)
        if ext in ("tif.aux.xml", "aux.xml"):
            stem = name[: -len("." + ext)]
        ctx = {"name": name, "stem": stem, "ext": ext, "path": f["relative_path"], "folder": f.get("folder_path") or "",
               "parent": (f.get("folder_components") or [""])[-1] if f.get("folder_components") else "", "single_member": True}
        base = {"naming_category": "", "naming_family_id": "", "naming_rule_applied": "", "profile": "", "profile_basis": "",
                "profile_rejections": "", "protected": False, "logical_scope": "", "logical_dataset_id": "", "controlled_logical_name": "",
                "logical_status": "", "proposed_physical_name": name, "physical_name_changed": False, "token_statuses": "",
                "missing_tokens": "", "evidence": "", "naming_reason": "", "decision_ref": ""}
        if disp not in copy_actions:
            return {**base, "naming_category": "NOT_APPLICABLE", "naming_reason": f"{disp}: no active copy", "proposed_physical_name": ""}
        if scope == "NON_GDA":
            return {**base, "naming_category": "X", "naming_rule_applied": "OUT_OF_SCOPE_04A", "logical_scope": "FILE",
                    "logical_status": "NOT_APPLICABLE", "naming_reason": "Active non-GDA domain copy: original structure and names preserved "
                    "(Master §04A governs the GDA branch only; original requirement: preserve domains 2–7).", "decision_ref": "D-ARCH-03"}
        btype = bundle["bundle_type"] if bundle else None
        fam = self._family(f, c, btype)
        prof, pbasis, rej = self._profile(f, c, fam, btype)
        protected = bool(prof) and (fam or {}).get("category") != "B"
        rule_id = (fam or {}).get("logical_rule") or c.get("naming_rule_id") or ("N083" if f.get("is_native") else "N005")
        out = {**base, "naming_family_id": (fam or {}).get("family_id", ""), "naming_rule_applied": rule_id, "profile": prof,
               "profile_basis": pbasis, "profile_rejections": rej, "protected": protected, "decision_ref": (fam or {}).get("decision_id", "")}
        # ---- logical name -----------------------------------------------------------------------
        pkg_root = None
        pkg_name = None
        if fam and fam.get("package_root_regex"):
            m = re.search(fam["package_root_regex"], f["relative_path"])
            if m:
                pkg_root = f["relative_path"][: m.end()].rstrip("/")
                pkg_name = m.groupdict().get("pkg")
        elif bundle and btype in PACKAGE_BUNDLES:
            pkg_root = bundle["folder_path"]
        if pkg_root:
            pkg_name = pkg_name or pkg_root.rsplit("/", 1)[-1]
            pk = self._package(pkg_root, pkg_name, fam, hints, ctx)
            res = pk["res"]
            out.update(logical_scope="PACKAGE", logical_dataset_id=self._dataset_id(fam, f, res, pk["dataset_id"]) if fam and fam.get("equivalence_key")
                       else pk["dataset_id"], naming_rule_applied=pk["rule_id"])
        elif bundle and btype in SIDECAR_BUNDLES:
            anchor = bundle.get("anchor_name") or name
            astem = split_ext(anchor)[0]
            actx = {**ctx, "name": anchor, "stem": astem, "ext": _ext_of(anchor)}
            pat = self.n_rules.get(rule_id, {}).get("canonical_pattern", "NO_CANONICAL")
            res = self._build(pat, actx, fam, hints)
            if res["name"] and bundle_role != "PRIMARY":
                # N082 companion: approved parent stem + exact compound extension
                pstem = res["name"][: -(len(actx["ext"]) + 1)] if actx["ext"] and res["name"].endswith("." + actx["ext"]) else res["name"]
                res = {**res, "name": f"{pstem}.{ext}"}
                out["naming_rule_applied"] = f"{rule_id}+N082"
            out.update(logical_scope="BUNDLE_STEM", logical_dataset_id=stable_id("LDS", bundle["bundle_id"]))
        else:
            pat = (fam or {}).get("logical_pattern") or self.n_rules.get(rule_id, {}).get("canonical_pattern", "NO_CANONICAL_NAME_UNTIL_REVIEW")
            res = self._build(pat, ctx, fam, hints)
            out.update(logical_scope="FILE", logical_dataset_id=self._dataset_id(fam, f, res, stable_id("LDS", f["file_id"])))
        if res["name"] and res["status"] == "APPROVED" and fam and fam.get("approval_status") != "APPROVED":
            res = {**res, "status": "PROPOSED"}          # an unapproved naming family never yields an approved name
        out.update(controlled_logical_name=res["name"] or "", logical_status=res["status"] if res["name"] else "UNRESOLVED",
                   token_statuses=";".join(f"{k}:{v}" for k, v in res["statuses"].items()), missing_tokens="; ".join(res["missing"]),
                   evidence=" | ".join(res["evidence"]))
        # ---- category ----------------------------------------------------------------------------
        fam_cat = (fam or {}).get("category")
        if protected:
            if res["name"]:
                out.update(naming_category="C", naming_reason=f"Physical name preserved under {prof} ({pbasis}); controlled logical name "
                           f"{'approved' if res['status'] == 'APPROVED' else 'proposed — pending approval'}.")
            else:
                out.update(naming_category="D", naming_reason=f"Protected ({prof}, {pbasis}) but the controlled logical name cannot be completed: "
                           f"{out['missing_tokens']}")
            return out
        # not protected: A / B / D
        rx = pattern_regex(self.n_rules.get(rule_id, {}).get("canonical_pattern", "NO_CANONICAL") if not (fam or {}).get("logical_pattern")
                           else fam["logical_pattern"], {k: v for k, v in res["values"].items() if res["statuses"].get(k) == "APPROVED"})
        if rx and rx.match(name) and not path_component_issues(name):
            out.update(naming_category="A", controlled_logical_name=name, logical_status=res["status"] if res["name"] else "SYNTAX_MATCH",
                       naming_reason="Existing physical name already matches the applicable rule pattern; no rename.")
            return out
        if res["name"] and fam_cat != "C_ONLY":
            if c.get("bundle_id") or bundle:
                out.update(naming_category="D", naming_reason="Rename would split a linked bundle; hold.")
                return out
            out.update(naming_category="B", proposed_physical_name=res["name"], physical_name_changed=res["name"] != name,
                       naming_reason=f"Standalone file: physical name standardized to {rule_id} "
                       f"({'approved tokens' if res['status'] == 'APPROVED' else 'proposed tokens — rename blocked until approval'}).")
            return out
        why = out["missing_tokens"] or "no applicable rule"
        out.update(naming_category="D", naming_reason=("Standalone file (no justified source profile" + (f"; {rej}" if rej else "") + f"): {why}"))
        return out


# -------------------------------------------------------------------------------------------------
# registers
def audit_rows(plan_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cols = ["source_file_id", "relative_path", "original_filename", "migration_action", "naming_category", "naming_category_label", "naming_family_id",
            "naming_rule_applied", "classification_rule_id", "source_profile_rule", "naming_profile", "profile_basis", "profile_rejections",
            "logical_scope", "logical_dataset_id", "controlled_logical_name", "logical_status", "proposed_physical_filename", "physical_name_changed",
            "token_statuses", "missing_tokens", "evidence", "naming_disposition", "consistency", "decision_ref", "naming_reason"]
    out = []
    for r in plan_rows:
        na = r.get("_naming_audit") or {}
        if not na or na.get("naming_category") == "NOT_APPLICABLE":
            continue
        out.append({"source_file_id": r["source_file_id"], "relative_path": r["relative_path"], "original_filename": r["original_filename"],
                    "migration_action": r["migration_action"], "naming_category": na["naming_category"],
                    "naming_category_label": CATEGORY_LABEL.get(na["naming_category"], na["naming_category"]),
                    "naming_family_id": na["naming_family_id"], "naming_rule_applied": na["naming_rule_applied"],
                    "classification_rule_id": r["classification_rule_id"], "source_profile_rule": r["source_profile"], "naming_profile": na["profile"],
                    "profile_basis": na["profile_basis"], "profile_rejections": na["profile_rejections"], "logical_scope": na["logical_scope"],
                    "logical_dataset_id": na["logical_dataset_id"], "controlled_logical_name": na["controlled_logical_name"],
                    "logical_status": na["logical_status"], "proposed_physical_filename": r["proposed_physical_filename"],
                    "physical_name_changed": "TRUE" if r["proposed_physical_filename"] and r["proposed_physical_filename"] != r["original_filename"] else "FALSE",
                    "token_statuses": na["token_statuses"], "missing_tokens": na["missing_tokens"], "evidence": na["evidence"],
                    "naming_disposition": r["naming_disposition"], "consistency": na.get("consistency", ""), "decision_ref": na["decision_ref"],
                    "naming_reason": na["naming_reason"]})
    return [{k: x.get(k, "") for k in cols} for x in out]


def consistency_errors(r: dict[str, Any]) -> list[str]:
    """Rule / physical name / logical name / profile / action must agree (validation V25)."""
    na = r.get("_naming_audit") or {}
    cat, act = na.get("naming_category"), r["migration_action"]
    changed = bool(r["proposed_physical_filename"]) and r["proposed_physical_filename"] != r["original_filename"]
    e = []
    if not cat or cat == "NOT_APPLICABLE":
        if act.startswith("COPY"):
            e.append("COPY_ACTION_WITHOUT_NAMING_CATEGORY")
        return e
    if changed != (act == "COPY_RENAME"):
        e.append(f"ACTION_LABEL_MISMATCH(action={act}, name_changed={changed})")
    if cat == "B" and act != "COPY_RENAME":
        e.append("CATEGORY_B_WITHOUT_COPY_RENAME")
    if cat in ("A", "C", "D", "X") and changed:
        e.append(f"CATEGORY_{cat}_BUT_PHYSICAL_NAME_CHANGED")
    if cat == "C" and (not na.get("profile") or not na.get("controlled_logical_name")):
        e.append("CATEGORY_C_WITHOUT_PROFILE_OR_LOGICAL_NAME")
    if cat == "D" and "NAMING_HOLD" not in (r.get("blockers") or "") and act.startswith("COPY")             and "LOGICAL_IDENTITY_UNRESOLVED: copied with the exact source name under owner policy" not in (r.get("reason") or ""):
        e.append("CATEGORY_D_NOT_HELD")                    # a D copy proceeds only under the owner-approved E15 policy (exact name kept)
    if cat in ("A", "B", "C", "D") and not na.get("naming_rule_applied"):
        e.append("NO_NAMING_RULE")
    if cat == "B" and not r["naming_rule_id"]:
        e.append("B_WITHOUT_RULE")
    return e


def rename_plan(plan_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in plan_rows:
        na = r.get("_naming_audit") or {}
        cat = na.get("naming_category")
        if not cat or cat == "NOT_APPLICABLE":
            continue
        if cat == "B":
            action, status = "CREATE_CONTROLLED_COPY", ("PLANNED" if na["logical_status"] == "APPROVED" else "REVIEW")
        elif cat in ("A", "C", "X"):
            action, status = "KEEP_ORIGINAL", "NO_ACTION" if cat in ("A", "X") else ("PLANNED" if na["logical_status"] == "APPROVED" else "REVIEW")
        else:
            action, status = "REVIEW", "REVIEW"
        out.append({"rename_id": stable_id("RN", r["source_file_id"]), "source_id": r["source_file_id"], "old_path": r["original_path"],
                    "old_name": r["original_filename"], "proposed_path": r["target_folder_path"], "proposed_name": r["proposed_physical_filename"],
                    "rule_id": na["naming_rule_applied"], "bundle_id": r["bundle_id"], "sha256": "", "hash_status": "NOT_COMPUTED",
                    "action": action, "reason": f"{CATEGORY_LABEL.get(cat, cat)}: {na['naming_reason']}"[:500],
                    "approval_ref": na.get("decision_ref", ""), "rollback_path": r["original_path"], "status": status, "verification_ref": "",
                    "naming_category": cat, "controlled_logical_name": na["controlled_logical_name"]})
    return out


def source_exception_register(plan_rows: list[dict[str, Any]], entries: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Naming source exceptions per plan row, plus owner-recorded source-value exceptions (PROJECT_CONFIG.source_exception_entries,
    e.g. a value kept verbatim although it may be a typo) matched by exact original file name."""
    import re
    out = []
    for e in entries or []:
        rx = re.compile(e["match_filename_regex"])
        for r in plan_rows:
            if rx.match(r["original_filename"]):
                out.append({"exception_id": f"{e['exception_id']}:{r['source_file_id']}", "source_id": r["source_file_id"],
                            "relative_path": r["relative_path"], "original_name": r["original_filename"], "profile": e["exception_type"],
                            "profile_basis": e["basis"], "naming_family_id": "", "logical_scope": "", "logical_dataset_id": "",
                            "controlled_logical_name": "", "logical_status": "", "naming_category": "",
                            "exception_status": e["status"], "approval_ref": e.get("approval_ref", ""),
                            "justification": f"{e['field']} '{e['value_as_printed']}' (possible: '{e.get('possible_intended_value', '')}'): {e['treatment']}"})
    for r in plan_rows:
        na = r.get("_naming_audit") or {}
        if na.get("naming_category") not in ("C", "D") or not na.get("profile"):
            continue
        out.append({"exception_id": stable_id("SX", r["source_file_id"]), "source_id": r["source_file_id"], "relative_path": r["relative_path"],
                    "original_name": r["original_filename"], "profile": na["profile"], "profile_basis": na["profile_basis"],
                    "naming_family_id": na["naming_family_id"], "logical_scope": na["logical_scope"], "logical_dataset_id": na["logical_dataset_id"],
                    "controlled_logical_name": na["controlled_logical_name"], "logical_status": na["logical_status"],
                    "naming_category": na["naming_category"], "exception_status": "ACCEPTED_SOURCE_EXCEPTION" if (
                        na["logical_status"] == "APPROVED" and na["naming_category"] == "C") else "SOURCE_EXCEPTION_PENDING_APPROVAL",
                    "approval_ref": na.get("decision_ref", ""), "justification": na["naming_reason"]})
    return out


def logical_name_register(plan_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in plan_rows:
        na = r.get("_naming_audit") or {}
        if na.get("naming_category") in ("A", "B", "C", "D") and na.get("logical_dataset_id"):
            groups[na["logical_dataset_id"]].append(r)
    out = []
    for dsid, rs in groups.items():
        na = rs[0]["_naming_audit"]
        root = "/".join(rs[0]["relative_path"].split("/")[:-1])
        out.append({"logical_dataset_id": dsid, "logical_scope": na["logical_scope"], "controlled_logical_name": na["controlled_logical_name"],
                    "logical_status": na["logical_status"], "rule_id": na["naming_rule_applied"], "naming_family_id": na["naming_family_id"],
                    "naming_categories": ",".join(sorted({x["_naming_audit"]["naming_category"] for x in rs})), "member_files": len(rs),
                    "token_statuses": na["token_statuses"], "missing_tokens": na["missing_tokens"], "evidence": na["evidence"][:600],
                    "example_member": rs[0]["relative_path"], "source_scope_path": root if na["logical_scope"] != "FILE" else rs[0]["relative_path"],
                    "approval_ref": na.get("decision_ref", "")})
    return sorted(out, key=lambda x: (x["logical_scope"], x["controlled_logical_name"] or "~", x["logical_dataset_id"]))


def rule_coverage(plan_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    g: dict[tuple[str, str], Counter] = defaultdict(Counter)
    miss: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for r in plan_rows:
        na = r.get("_naming_audit") or {}
        cat = na.get("naming_category")
        if not cat or cat == "NOT_APPLICABLE":
            continue
        k = (na["naming_rule_applied"], na["naming_family_id"] or "-")
        g[k][cat] += 1
        g[k]["files"] += 1
        for m in re.findall(r"([A-Z_]+)\(", na.get("missing_tokens") or ""):
            miss[k][m] += 1
    out = []
    for (rule, fam), c in sorted(g.items()):
        out.append({"naming_rule": rule, "naming_family_id": fam, "files": c["files"], "A_existing_compliant": c["A"], "B_standardize": c["B"],
                    "C_preserve_profile": c["C"], "D_hold_review": c["D"], "X_out_of_scope": c["X"],
                    "top_missing_tokens": ", ".join(f"{t}:{n}" for t, n in miss[(rule, fam)].most_common(5))})
    return out
