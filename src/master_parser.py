"""Master standard parser.

Reads Geological_Data_Acquisition_Master_Folder_Standard_v1.x.txt (v1.1 and v1.2) and converts its normative
sections into machine-readable specifications. Nothing is silently repaired: every anomaly is
recorded in the parse report.

Outputs (via write_outputs):
  MASTER_SPEC.json, folder_manifest.json, file_catalog.json, naming_rules.json,
  bundle_rules.json, data_dictionary.json, MASTER_PARSE_REPORT.txt
"""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import FULLWIDTH_SLASH, collision_key, sha256_file, utc_now, write_json

TOKEN_RE = re.compile(r"\[([A-Z][A-Z0-9_]*)\]")
KNOWN_TOKENS = {
    "YEAR", "PROJECT_CODE", "AREA_FOLDER", "AREA_CODE", "AREA_ID", "TR_ID", "LINE_ID", "PIT_ID", "HOLE_ID",
    "SURVEY_ID", "SESSION_ID", "HIST_SURVEY_ID", "DATE", "GEOLOGIST_CODE", "LAB_FOLDER", "LAB_CODE",
    "SUBMISSION_ID", "INSTRUMENT_FOLDER", "NN", "PROJECT_KEY", "BATCH_ID", "RIG_CODE", "TARGET_ID",
    "ORIGINAL_PACKAGE_NAME", "WALL", "RNN",
}
CATALOG_LINE = re.compile(r"^([A-Z0-9][A-Z0-9_-]*) \| ([MSC]) \| ([A-Z_]+) \| (.+?) \| (.+?) \| (.+?) \| (PK=[^|]*?) \| (.+)$")
NRULE_LINE = re.compile(r"^(N\d{3}) \| ([^|]+) \| ([^|]+) \| ([^|]+) \| ([^|]+) \| (.+)$")
CAT_RULE_LINE = re.compile(r"^(CAT-[A-Z0-9_-]+) \| ([A-Z0-9_-]+) \| ([MSC]) \| ([A-Z_]+) \| (.+?) \| (.+?) \| (.+?) \| (.+)$")
FIELD_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*):([A-Za-z]+)([!?]?)")
PROFILE_RE = re.compile(r"^  (P0\d) (.+)$")
ACCEPT_RE = re.compile(r"^(A\d{2}) (.+)$")

GDA_ROOT = "1. Geological Data Acquisition"
DOMAIN_CODES = {
    "0": "0_GOVERNANCE", "1": "1_GEOSPATIAL", "2": "2_REMOTE_SENSING", "3": "3_FIELD_GEOLOGY", "4": "4_GEOCHEMISTRY",
    "5": "5_GEOPHYSICS", "6": "6_MINERALOGY", "7": "7_TRENCHING", "8": "8_PITTING", "9": "9_DRILLING",
}


@dataclass
class ParseIssue:
    severity: str  # INFO / WARNING / ERROR
    code: str
    detail: str


@dataclass
class MasterSpec:
    source_path: str
    source_sha256: str
    version: str
    header_lines: list[str]
    folders: list[dict[str, Any]] = field(default_factory=list)
    catalog: list[dict[str, Any]] = field(default_factory=list)
    naming_rules: list[dict[str, Any]] = field(default_factory=list)
    cat_rules: list[dict[str, Any]] = field(default_factory=list)
    source_profiles: list[dict[str, Any]] = field(default_factory=list)
    adapter: list[dict[str, Any]] = field(default_factory=list)
    acceptance_tests: list[dict[str, Any]] = field(default_factory=list)
    fixed_control_names: list[str] = field(default_factory=list)
    config_template: dict[str, Any] | None = None
    tree_folders: list[str] = field(default_factory=list)
    claimed_counts: dict[str, int] = field(default_factory=dict)
    issues: list[ParseIssue] = field(default_factory=list)
    governance: dict[str, Any] = field(default_factory=dict)
    acknowledged_defects: list[dict[str, Any]] = field(default_factory=list)


def _find(lines: list[str], pattern: str, start: int = 0, end: int | None = None) -> int:
    rx = re.compile(pattern)
    for i in range(start, end if end is not None else len(lines)):
        if rx.match(lines[i]):
            return i
    raise ValueError(f"Section header not found: {pattern}")


def _domain_of(path: str) -> str:
    m = re.match(r"^(\d)\. ", path)
    return m.group(1) if m else ""


def parse_fields(text: str) -> list[dict[str, Any]]:
    out = []
    for name, typ, flag in FIELD_RE.findall(text):
        out.append({"name": name, "type": typ, "required": flag != "?", "nullable": flag == "?", "flag": flag})
    return out


def parse_master(path: Path, known_defects: list[dict[str, Any]] | None = None) -> MasterSpec:
    """known_defects: documented master defects acknowledged in the migration config. An ERROR whose code, actual and
    claimed values match an entry exactly is re-labelled ACKNOWLEDGED_DEFECT (kept in the report, never hidden)."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    spec = MasterSpec(source_path=path.name, source_sha256=sha256_file(path), version="", header_lines=lines[:5])
    m = re.search(r"Version (v[\d.]+)", "\n".join(lines[:6]))
    spec.version = f"GDA_{m.group(1)}" if m else "UNKNOWN"
    annex_a = _find(lines, r"^ANNEX A — TRENCHING")
    issues = spec.issues

    # ---- Section 03 config template -------------------------------------------------------
    s03 = _find(lines, r"^03\. INPUT CONTRACT", 0, annex_a)
    s04 = _find(lines, r"^04\. NAMING, IDENTITY", s03, annex_a)
    block = "\n".join(lines[s03:s04])
    jm = re.search(r"\{.*?\n\}", block, re.S)
    if jm:
        try:
            spec.config_template = json.loads(jm.group(0))
        except json.JSONDecodeError as e:  # recorded, not repaired
            issues.append(ParseIssue("ERROR", "CONFIG_TEMPLATE_JSON", str(e)))

    # ---- 04A.3 fixed control names ---------------------------------------------------------
    s04a3 = _find(lines, r"^04A\.3 ", s04, annex_a)
    s04a4 = _find(lines, r"^04A\.4 ", s04a3, annex_a)
    seg = " ".join(lines[s04a3:s04a4])
    fm = re.search(r"Fixed operational/control support names:(.*?)These are intentional fixed names", seg, re.S)
    if fm:
        spec.fixed_control_names = [n.strip() for n in re.split(r",\s*", fm.group(1).replace("\n", " ")) if n.strip()]
        spec.fixed_control_names = [re.sub(r"\s+", "", n).rstrip(".") for n in spec.fixed_control_names]

    # ---- 04A.4 source profiles -------------------------------------------------------------
    s04a5 = _find(lines, r"^04A\.5 ", s04a4, annex_a)
    cur = None
    for ln in lines[s04a4:s04a5]:
        pm = PROFILE_RE.match(ln)
        if pm:
            name, _, desc = pm.group(2).partition(":")
            cur = {"profile_id": pm.group(1), "name": name.strip(), "text": desc.strip()}
            spec.source_profiles.append(cur)
        elif cur and ln.startswith("      "):
            cur["text"] += " " + ln.strip()
        elif ln.startswith("  Unknown"):
            cur = None

    # ---- 04A.5 N-rules ----------------------------------------------------------------------
    s04a6 = _find(lines, r"^04A\.6 ", s04a5, annex_a)
    for ln in lines[s04a5:s04a6]:
        nm = NRULE_LINE.match(ln)
        if nm:
            rid, dom, fam, pat, fmts, ctx = (g.strip() for g in nm.groups())
            spec.naming_rules.append({
                "rule_id": rid, "domain": dom, "file_family": fam, "canonical_pattern": pat,
                "allowed_formats": [f.strip() for f in fmts.split(",")], "target_context": ctx,
                "source_profiles": sorted(set(re.findall(r"P0\d", ctx))),
                "required_tokens": sorted(set(TOKEN_RE.findall(pat))),
                "version_policy": "RELEASE_RNN" if "R[NN]" in pat else ("WORKING_vNN" if "v[NN]" in pat else ("VERSION_TOKEN" if "[VERSION]" in pat else "NONE")),
                "rule_status": f"PROPOSED_MASTER_{spec.version.removeprefix('GDA_')}", "source_ref": f"{spec.version} §04A.5",
            })

    # ---- 04A.9 CAT rules -----------------------------------------------------------------------
    s04a9 = _find(lines, r"^04A\.9 ", s04a6, annex_a)
    s05 = _find(lines, r"^05\. FILE CREATION", s04a9, annex_a)
    for ln in lines[s04a9:s05]:
        cm = CAT_RULE_LINE.match(ln)
        if cm:
            g = [x.strip() for x in cm.groups()]
            spec.cat_rules.append({"rule_id": g[0], "catalog_id": g[1], "class": g[2], "scope": g[3], "exact_filename_pattern": g[4],
                                   "required_filename_tokens": g[5], "version_policy": g[6], "relative_parent": g[7]})
    tm = re.search(r"(\d+) exact catalog rules \+ (\d+) general.*?(\d+) base rule entries", " ".join(lines[s04a9:s05]))
    if tm:
        spec.claimed_counts.update({"cat_rules": int(tm.group(1)), "n_rules": int(tm.group(2)), "base_rules": int(tm.group(3))})

    # ---- Section 06 tree (reconciliation only) ------------------------------------------------
    s06 = _find(lines, r"^06\. MASTER TREE", s05, annex_a)
    s07 = _find(lines, r"^07\. FOLDER MANIFEST", s06, annex_a)
    stack: list[str] = []
    for ln in lines[s06:s07]:
        if ln.rstrip() == f"{GDA_ROOT}/":
            stack = []
            continue
        tmatch = re.match(r"^([│ ]*)(├── |└── )(.+)$", ln)
        if not tmatch:
            continue
        depth = len(tmatch.group(1)) // 4
        name = tmatch.group(3).rstrip()
        if not name.endswith("/"):
            continue
        name = name[:-1]
        stack = stack[:depth] + [name]
        spec.tree_folders.append("/".join(stack))

    # ---- Section 07 manifest --------------------------------------------------------------------
    s08 = _find(lines, r"^08\. FILE CATALOG", s07, annex_a)
    for ln_no in range(s07, s08):
        ln = lines[ln_no]
        parts = [p.strip() for p in ln.split(" | ")]
        if len(parts) == 3 and not ln.startswith("Relative path"):
            p, scope, evidence = parts
            spec.folders.append({
                "manifest_row": len(spec.folders) + 1, "template_path": p, "scope_hint": scope, "evidence_level": evidence,
                "domain": _domain_of(p), "depth": p.count("/") + 1, "tokens": TOKEN_RE.findall(p),
                "is_static": not TOKEN_RE.search(p), "source_line": ln_no + 1,
            })

    # ---- Section 08 catalog ---------------------------------------------------------------------
    s09 = _find(lines, r"^09\. DOMAIN WORKFLOW", s08, annex_a)
    cur = None
    cur_key = None
    for ln_no in range(s08, s09):
        ln = lines[ln_no]
        cm = CATALOG_LINE.match(ln)
        if cm:
            g = [x.strip() for x in cm.groups()]
            cur = {"catalog_id": g[0], "class": g[1], "scope": g[2], "relative_folder": g[3], "filename_pattern": g[4],
                   "owner": g[5], "pk": [k.strip() for k in re.split(r"[,+]", g[6][3:]) if k.strip()], "pk_raw": g[6][3:], "evidence_source": g[7],
                   "domain": _domain_of(g[3]), "purpose": "", "fields_text": "", "qa": "", "extra": {}, "source_line": ln_no + 1}
            spec.catalog.append(cur)
            cur_key = None
            continue
        if cur is None:
            continue
        km = re.match(r"^  ([A-Za-z][A-Za-z /]*?):\s?(.*)$", ln)
        if km:
            key = km.group(1).strip().lower()
            cur_key = {"purpose": "purpose", "fields": "fields_text", "qa": "qa"}.get(key, key)
            if cur_key in ("purpose", "fields_text", "qa"):
                cur[cur_key] = (cur[cur_key] + " " + km.group(2)).strip()
            else:
                cur["extra"][cur_key] = km.group(2).strip()
        elif ln.startswith("    ") and cur_key:
            if cur_key in ("purpose", "fields_text", "qa"):
                cur[cur_key] += " " + ln.strip()
            else:
                cur["extra"][cur_key] = (cur["extra"].get(cur_key, "") + " " + ln.strip()).strip()
        elif not ln.strip():
            cur_key = None
    for c in spec.catalog:
        c["fields"] = parse_fields(c["fields_text"])
        c["filename_tokens"] = TOKEN_RE.findall(c["filename_pattern"])
        c["folder_tokens"] = TOKEN_RE.findall(c["relative_folder"])
        c["format"] = c["filename_pattern"].rsplit(".", 1)[-1].lower() if "." in c["filename_pattern"] else ""
    cc = re.search(r"Catalog types=(\d+); M=(\d+), S=(\d+), C=(\d+); symbolic directory rows=(\d+)", "\n".join(lines[s08:s09]))
    if cc:
        spec.claimed_counts.update({"catalog": int(cc.group(1)), "M": int(cc.group(2)), "S": int(cc.group(3)), "C": int(cc.group(4)), "folders": int(cc.group(5))})

    # ---- Section 10 adapter ---------------------------------------------------------------------
    s10 = _find(lines, r"^10\. INTEGRATION ADAPTER", s09, annex_a)
    s11 = _find(lines, r"^11\. AI GENERATION", s10, annex_a)
    table = None
    for ln in lines[s10:s11]:
        if ln.startswith("Source pattern |"):
            table = "PATH_ADAPTER"; continue
        if ln.startswith("Authority register"):
            table = "AUTHORITY"; continue
        parts = [p.strip() for p in ln.split(" | ")]
        if table and len(parts) == 3:
            spec.adapter.append({"table": table, "source": parts[0], "target": parts[1], "decision": parts[2]})
        elif not ln.strip():
            table = None if table == "AUTHORITY" else table

    # ---- Section 12 acceptance --------------------------------------------------------------------
    s12 = _find(lines, r"^12\. ACCEPTANCE TESTS", s11, annex_a)
    s13 = _find(lines, r"^13\. EMBEDDED", s12, annex_a)
    for ln in lines[s12:s13]:
        am = ACCEPT_RE.match(ln)
        if am:
            spec.acceptance_tests.append({"test_id": am.group(1), "text": am.group(2).strip()})

    _validate(spec)
    # ---- EDMS governance layer (v1.2+) --------------------------------------------------------
    from .governance_spec import governance_issues, parse_governance
    spec.governance = parse_governance(lines, spec.version)
    for sev, code, detail in governance_issues(spec.governance):
        issues.append(ParseIssue(sev, code, detail))
    _acknowledge(spec, known_defects or [])
    return spec


def _acknowledge(spec: MasterSpec, known: list[dict[str, Any]]) -> None:
    """Exact-match acknowledgement of documented master defects (does not repair the master)."""
    for i in spec.issues:
        if i.severity != "ERROR":
            continue
        for k in known:
            if k.get("code") == i.code and k.get("master_sha256") in (None, spec.source_sha256) and k.get("detail") == i.detail:
                i.severity = "ACKNOWLEDGED_DEFECT"
                spec.acknowledged_defects.append({**k, "matched_detail": i.detail})
                break


def _validate(spec: MasterSpec) -> None:
    iss = spec.issues
    cc = spec.claimed_counts
    paths = [f["template_path"] for f in spec.folders]
    # counts
    def chk(name: str, actual: int, claimed: int | None):
        if claimed is None:
            iss.append(ParseIssue("WARNING", f"COUNT_CLAIM_MISSING_{name}", f"actual={actual}"))
        elif actual != claimed:
            iss.append(ParseIssue("ERROR", f"COUNT_MISMATCH_{name}", f"actual={actual} claimed={claimed}"))
        else:
            iss.append(ParseIssue("INFO", f"COUNT_OK_{name}", f"{actual}"))
    chk("FOLDERS", len(paths), cc.get("folders"))
    chk("CATALOG", len(spec.catalog), cc.get("catalog"))
    cls = Counter(c["class"] for c in spec.catalog)
    for k in "MSC":
        chk(f"CLASS_{k}", cls.get(k, 0), cc.get(k))
    chk("CAT_RULES", len(spec.cat_rules), cc.get("cat_rules"))
    chk("N_RULES", len(spec.naming_rules), cc.get("n_rules"))
    chk("BASE_RULES", len(spec.cat_rules) + len(spec.naming_rules), cc.get("base_rules"))
    chk("ACCEPTANCE_TESTS", len(spec.acceptance_tests), 35)
    chk("SOURCE_PROFILES", len(spec.source_profiles), 8)
    # duplicates & collisions
    keys = Counter(collision_key(p) for p in paths)
    for k, n in keys.items():
        if n > 1:
            iss.append(ParseIssue("ERROR", "DUPLICATE_FOLDER_PATH", k))
    ids = Counter(c["catalog_id"] for c in spec.catalog)
    for k, n in ids.items():
        if n > 1:
            iss.append(ParseIssue("ERROR", "DUPLICATE_CATALOG_ID", k))
    fp = Counter(collision_key(c["relative_folder"] + "/" + c["filename_pattern"]) for c in spec.catalog)
    for k, n in fp.items():
        if n > 1:
            iss.append(ParseIssue("ERROR", "DUPLICATE_CATALOG_FILE_PATH", k))
    pset = set(paths)
    for p in paths:
        if "/" in p and p.rsplit("/", 1)[0] not in pset:
            iss.append(ParseIssue("WARNING", "PARENT_NOT_IN_MANIFEST", p))
        for t in TOKEN_RE.findall(p):
            if t not in KNOWN_TOKENS:
                iss.append(ParseIssue("ERROR", "UNKNOWN_TOKEN", f"{t} in {p}"))
        comps = p.split("/")
        if any(c in ("QA", "QC") for c in comps) or "QA/QC" in p:
            iss.append(ParseIssue("ERROR", "ASCII_SLASH_QAQC_SPLIT", p))
    fw = sum(1 for p in paths if FULLWIDTH_SLASH in p)
    iss.append(ParseIssue("INFO", "FULLWIDTH_QAQC_PATHS", f"{fw} manifest paths contain U+FF0F"))
    for c in spec.catalog:
        if "+" in c.get("pk_raw", ""):
            iss.append(ParseIssue("INFO", "PK_SEPARATOR_PLUS", f"{c['catalog_id']}: PK={c['pk_raw']} interpreted as composite key"))
        if c["relative_folder"] not in pset:
            iss.append(ParseIssue("ERROR", "CATALOG_FOLDER_NOT_IN_MANIFEST", f"{c['catalog_id']}: {c['relative_folder']}"))
        if not c["fields"]:
            iss.append(ParseIssue("ERROR", "CATALOG_NO_FIELDS", c["catalog_id"]))
        names = {f["name"] for f in c["fields"]}
        for k in c["pk"]:
            if k not in names:
                iss.append(ParseIssue("WARNING", "PK_NOT_IN_FIELDS", f"{c['catalog_id']}: {k}"))
        for t in c["filename_tokens"] + c["folder_tokens"]:
            if t not in KNOWN_TOKENS:
                iss.append(ParseIssue("ERROR", "UNKNOWN_TOKEN", f"{t} in {c['catalog_id']}"))
    # CAT rule ↔ catalog reconciliation
    cat_by_id = {c["catalog_id"]: c for c in spec.catalog}
    for r in spec.cat_rules:
        c = cat_by_id.get(r["catalog_id"])
        if not c:
            iss.append(ParseIssue("ERROR", "CAT_RULE_WITHOUT_CATALOG", r["rule_id"]))
            continue
        if r["exact_filename_pattern"] != c["filename_pattern"] or r["relative_parent"] != c["relative_folder"] or r["class"] != c["class"]:
            iss.append(ParseIssue("ERROR", "CAT_RULE_CATALOG_MISMATCH", r["rule_id"]))
    missing = set(cat_by_id) - {r["catalog_id"] for r in spec.cat_rules}
    for m in sorted(missing):
        iss.append(ParseIssue("ERROR", "CATALOG_WITHOUT_CAT_RULE", m))
    # tree reconciliation
    tset = set(spec.tree_folders)
    only_tree = sorted(t for t in tset if t not in pset and not TOKEN_RE.search(t))
    only_manifest_static = sorted(p for p in pset if p not in tset and not TOKEN_RE.search(p))
    iss.append(ParseIssue("INFO", "TREE_FOLDER_LINES", f"{len(spec.tree_folders)} folder lines in Section 06 tree (visual)"))
    for t in only_tree[:50]:
        iss.append(ParseIssue("WARNING", "TREE_STATIC_FOLDER_NOT_IN_MANIFEST", t))
    if only_manifest_static:
        iss.append(ParseIssue("INFO", "MANIFEST_STATIC_NOT_IN_TREE_COUNT", str(len(only_manifest_static))))
    # bracket tokens inside N rules
    for r in spec.naming_rules:
        if not r["canonical_pattern"]:
            iss.append(ParseIssue("ERROR", "N_RULE_EMPTY_PATTERN", r["rule_id"]))


def derive_template_name(c: dict[str, Any]) -> str:
    """[CATALOG_ID]_[PRODUCT]_TEMPLATE.ext per §04A.3.

    Deterministic: bracket tokens are atomic; whole components that are scope/version tokens
    ([TOKEN], v[NN], R[NN], literal vNN/RNN) are removed; a token embedded inside a component is
    ambiguous -> [CATALOG_ID]_SCHEMA_TEMPLATE.ext.
    """
    fn = c["filename_pattern"]
    stem, _, ext = fn.rpartition(".")
    toks: list[str] = []

    def _protect(m: re.Match) -> str:
        toks.append(m.group(0))
        return f"§{len(toks) - 1}§"

    protected = TOKEN_RE.sub(_protect, stem)
    kept = []
    for comp in protected.split("_"):
        if re.fullmatch(r"[vR]?§\d+§(-§\d+§)*", comp) or re.fullmatch(r"[vR]\d{2,}", comp):
            continue
        if "§" in comp:
            return f"{c['catalog_id']}_SCHEMA_TEMPLATE.{ext}"
        kept.append(comp)
    product = "_".join(kept)
    return f"{c['catalog_id']}_{product}_TEMPLATE.{ext}" if product else f"{c['catalog_id']}_SCHEMA_TEMPLATE.{ext}"


def build_bundle_rules(spec: MasterSpec) -> dict[str, Any]:
    profiles = {p["profile_id"]: p for p in spec.source_profiles}
    return {
        "source_ref": f"{spec.version} §04A.4 P01–P08, N082",
        "profiles": spec.source_profiles,
        "bundle_types": [
            {"bundle_type": "SHAPEFILE", "profile": "P03", "anchor_ext": ["shp"], "required": ["shp", "shx", "dbf"],
             "optional": ["prj", "cpg", "sbn", "sbx", "qmd", "shp.xml", "qix", "fix", "atx", "qml", "sld"], "match": "SAME_STEM_SAME_FOLDER"},
            {"bundle_type": "RASTER_WORLDFILE", "profile": "P03", "anchor_ext": ["tif", "tiff", "jpg", "png", "img", "jp2"], "required": [],
             "optional": ["tfw", "tifw", "wld", "jgw", "pgw", "prj", "tif.aux.xml", "aux.xml", "tif.ovr", "ovr", "tif.msk", "msk", "xml", "qml", "sld"],
             "match": "SAME_STEM_SAME_FOLDER", "min_members": 2},
            {"bundle_type": "GEOPACKAGE", "profile": "P03", "anchor_ext": ["gpkg"], "required": [], "optional": ["gpkg-wal", "gpkg-shm", "qml", "sld"],
             "match": "SAME_STEM_SAME_FOLDER", "min_members": 2},
            {"bundle_type": "QGIS_QFIELD_PROJECT", "profile": "P02", "anchor_ext": ["qgs", "qgz"], "required": [], "optional": ["*"],
             "match": "PROJECT_FOLDER_SUBTREE", "note": "All files in the project folder subtree travel together; relative links must be preserved."},
            {"bundle_type": "VENDOR_SCENE", "profile": "P01", "anchor_ext": ["hdf", "h5", "jp2", "safe", "dim"], "required": [], "optional": ["xml", "met", "rpc", "eph", "txt", "json"],
             "match": "SAME_STEM_PREFIX_SAME_FOLDER"},
            {"bundle_type": "LAB_CERTIFICATE_PAIR", "profile": "P05", "anchor_ext": ["pdf"], "required": [], "optional": ["csv", "xls", "xlsx"],
             "match": "SAME_STEM_SAME_FOLDER", "min_members": 2},
            {"bundle_type": "SOURCE_ARCHIVE", "profile": "P08", "anchor_ext": ["zip", "7z", "rar", "tar", "gz", "tar.gz"], "required": [], "optional": [],
             "match": "SINGLE_OBJECT", "note": "Members not inspected (MEMBER_NOT_INSPECTED) unless archive listing is available."},
        ],
        "companion_rule": next((r for r in spec.naming_rules if r["rule_id"] == "N082"), None),
        "policies": {
            "never_split": True, "never_rename_member_individually": True,
            "never_deduplicate_identical_sidecars_across_bundles": True,
            "missing_required_member": "REVIEW",
            "absolute_or_external_link": "REVIEW",
            "qgis_openability_check": "NOT_TESTED unless an actual QGIS/QField open check ran",
        },
        "profile_text": {k: v["text"] for k, v in profiles.items()},
    }


def build_data_dictionary(spec: MasterSpec) -> list[dict[str, Any]]:
    rows = []
    for c in spec.catalog:
        for pos, f in enumerate(c["fields"], 1):
            rows.append({"schema_id": c["catalog_id"], "position": pos, "field_name": f["name"], "type": f["type"],
                         "nullable": f["nullable"], "required_flag": f["flag"], "pk": f["name"] in c["pk"],
                         "catalog_class": c["class"], "domain": c["domain"], "source_ref": f"{spec.version} §08 line {c['source_line']}"})
    return rows


def write_outputs(spec: MasterSpec, out_dir: Path, report_path: Path | None = None, drive_url: str | None = None) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    V = spec.version
    names_v = ((spec.config_template or {}).get("naming_standard_version") or ("GDA_NAMES_" + V.removeprefix("GDA_")))
    for c in spec.catalog:
        c["template_filename"] = derive_template_name(c)
        c["domain_code"] = DOMAIN_CODES.get(c["domain"], "UNKNOWN")
    naming = {
        "source_ref": f"{V} §04A", "naming_precedence": [
            "Section 08 exact catalog (CAT-*)", "Annex explicit derived profile (ANN-*)", "04A.5 family rule (N001–N086)",
            "N081 approved new profile", "N005 REVIEW"],
        "cat_rules": spec.cat_rules, "n_rules": spec.naming_rules, "fixed_control_names": spec.fixed_control_names,
        "source_exception_profiles": spec.source_profiles,
        "dispositions": ["PASS_CANONICAL", "PASS_FIXED_CONTROL", "PASS_NATIVE_TITLE", "ACCEPTED_SOURCE_EXCEPTION", "REVIEW", "FAIL_NAME", "CONFLICT", "NOT_INSPECTED"],
        "counts": {"cat_rules": len(spec.cat_rules), "n_rules": len(spec.naming_rules), "base_rules": len(spec.cat_rules) + len(spec.naming_rules)},
    }
    folder_manifest = {"source_ref": f"{V} §07", "gda_root": GDA_ROOT, "count": len(spec.folders), "folders": spec.folders}
    catalog = {"source_ref": f"{V} §08", "count": len(spec.catalog), "entries": spec.catalog}
    dd = build_data_dictionary(spec)
    bundle = build_bundle_rules(spec)
    master_spec = {
        "spec_version": "MASTER_SPEC_1.1", "master_version": spec.version, "naming_standard_version": names_v,
        "source_refs": [{"file": spec.source_path, "sha256": spec.source_sha256,
                         "drive_url": drive_url or ("https://drive.google.com/file/d/1kdazSa5bstQ2xz1jQk5461DclM8AryEL/view"
                                                    if spec.version == "GDA_v1.1" else None)}],
        "generated_at": utc_now(), "gda_root": GDA_ROOT, "domain_codes": DOMAIN_CODES,
        "counts": {"folders": len(spec.folders), "static_folders": sum(f["is_static"] for f in spec.folders),
                   "catalog": len(spec.catalog), **{f"class_{k}": v for k, v in Counter(c["class"] for c in spec.catalog).items()},
                   "cat_rules": len(spec.cat_rules), "n_rules": len(spec.naming_rules), "acceptance_tests": len(spec.acceptance_tests)},
        "claimed_counts": spec.claimed_counts,
        "path_manifest": "folder_manifest.json", "catalog": "file_catalog.json", "naming_rules": "naming_rules.json",
        "data_dictionary": "data_dictionary.json", "bundle_rules": "bundle_rules.json",
        "mappings": spec.adapter, "acceptance_tests": spec.acceptance_tests, "config_template": spec.config_template,
        "fixed_control_names": spec.fixed_control_names, "source_exception_profiles": spec.source_profiles,
        "naming_precedence": naming["naming_precedence"],
        "naming_qa_contract": f"{V} §04A.7 N0–N7; dispositions " + ", ".join(naming["dispositions"]),
        "parse_issue_counts": dict(Counter(i.severity for i in spec.issues)),
        "acknowledged_defects": spec.acknowledged_defects,
        "governance": "governance.json" if spec.governance.get("present") else None,
    }
    paths = {
        "MASTER_SPEC": write_json(out_dir / "MASTER_SPEC.json", master_spec),
        "folder_manifest": write_json(out_dir / "folder_manifest.json", folder_manifest),
        "file_catalog": write_json(out_dir / "file_catalog.json", catalog),
        "naming_rules": write_json(out_dir / "naming_rules.json", naming),
        "bundle_rules": write_json(out_dir / "bundle_rules.json", bundle),
        "data_dictionary": write_json(out_dir / "data_dictionary.json", {"source_ref": f"{V} §05/§08", "rows": dd}),
        "governance": write_json(out_dir / "governance.json", spec.governance),
    }
    rp = Path(report_path) if report_path else out_dir / "MASTER_PARSE_REPORT.txt"
    rp.write_text(render_parse_report(spec), encoding="utf-8")
    paths["report"] = rp
    return paths


def render_parse_report(spec: MasterSpec) -> str:
    cls = Counter(c["class"] for c in spec.catalog)
    sev = Counter(i.severity for i in spec.issues)
    lines = [
        "MASTER PARSE REPORT", "=" * 70,
        f"Source file     : {spec.source_path}", f"SHA256          : {spec.source_sha256}", f"Master version  : {spec.version}",
        f"Generated at    : {utc_now()}", "",
        "COUNTS (actual parsed vs claimed in master)",
        f"  Folder manifest rows (§07)   : {len(spec.folders)} (claimed {spec.claimed_counts.get('folders')})",
        f"    static (no placeholder)    : {sum(f['is_static'] for f in spec.folders)}",
        f"    dynamic (placeholder)      : {sum(not f['is_static'] for f in spec.folders)}",
        f"  Catalog entries (§08)        : {len(spec.catalog)} (claimed {spec.claimed_counts.get('catalog')})",
        f"    M/S/C                      : {cls.get('M',0)}/{cls.get('S',0)}/{cls.get('C',0)} (claimed {spec.claimed_counts.get('M')}/{spec.claimed_counts.get('S')}/{spec.claimed_counts.get('C')})",
        f"  CAT exact naming rules       : {len(spec.cat_rules)} (claimed {spec.claimed_counts.get('cat_rules')})",
        f"  N-rules (N001–N086)          : {len(spec.naming_rules)} (claimed {spec.claimed_counts.get('n_rules')})",
        f"  Base naming rule entries     : {len(spec.cat_rules) + len(spec.naming_rules)} (claimed {spec.claimed_counts.get('base_rules')})",
        f"  Source profiles P01–P08      : {len(spec.source_profiles)}",
        f"  Adapter rows (§10)           : {len(spec.adapter)}",
        f"  Acceptance tests A01–A35     : {len(spec.acceptance_tests)}",
        f"  Fixed control filenames      : {len(spec.fixed_control_names)}",
        f"  Section 06 tree folder lines : {len(spec.tree_folders)} (visual tree; manifest §07 is normative)",
        f"  Data dictionary field rows   : {sum(len(c['fields']) for c in spec.catalog)}",
    ]
    if spec.governance.get("present"):
        from .governance_spec import governance_counts
        gc = governance_counts(spec.governance)
        lines += ["", "EDMS GOVERNANCE LAYER (" + ", ".join(spec.governance.get("source_sections", [])) + ")",
                  *[f"  {k:<28} : {v}" for k, v in gc.items()]]
    lines += [
        "", f"ISSUES: ERROR={sev.get('ERROR',0)} ACKNOWLEDGED_DEFECT={sev.get('ACKNOWLEDGED_DEFECT',0)} WARNING={sev.get('WARNING',0)} INFO={sev.get('INFO',0)}",
        "Ambiguities are recorded, never silently repaired. ACKNOWLEDGED_DEFECT = an exact, documented master defect listed in the",
        "migration config (master_known_defects); the master text is unchanged and the defect stays open for the master owner.", "-" * 70,
    ]
    for i in sorted(spec.issues, key=lambda x: ({"ERROR": 0, "ACKNOWLEDGED_DEFECT": 1, "WARNING": 2, "INFO": 3}[x.severity], x.code)):
        lines.append(f"[{i.severity}] {i.code}: {i.detail}")
    return "\n".join(lines) + "\n"


def load_spec(standards_dir: Path) -> dict[str, Any]:
    """Load the generated machine-readable specs (folder manifest, catalog, naming, bundles)."""
    d = Path(standards_dir)
    return {
        "master": json.loads((d / "MASTER_SPEC.json").read_text(encoding="utf-8")),
        "folders": json.loads((d / "folder_manifest.json").read_text(encoding="utf-8"))["folders"],
        "catalog": json.loads((d / "file_catalog.json").read_text(encoding="utf-8"))["entries"],
        "naming": json.loads((d / "naming_rules.json").read_text(encoding="utf-8")),
        "bundles": json.loads((d / "bundle_rules.json").read_text(encoding="utf-8")),
        "governance": json.loads((d / "governance.json").read_text(encoding="utf-8")) if (d / "governance.json").exists() else {"present": False},
    }
