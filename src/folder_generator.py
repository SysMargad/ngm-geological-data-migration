"""Local target skeleton + staging ZIP (master §05 FILE CREATION / SCHEMA CONTRACT, §11 ZIP contract).

* All folder paths are relative to the GDA root. Only resolvable folders are created; templates with
  unresolved tokens are NOT instantiated (no literal placeholders on disk).
* Mandatory (M) registers are header-only files at their resolved paths; one schema template per
  catalog ID (all 309) goes to _HANDOVER/TEMPLATES/[DOMAIN_CODE]/. No fake PDF/GIS/imagery/approval
  files, no data rows, no scripts or requirements in the deliverable.
* TREE.txt is rendered from the actual ZIP entry list and the ZIP is re-opened and verified.
* When project identity is not approved the ZIP is labelled PREVIEW_CANDIDATE (not a ready ZIP).
"""
from __future__ import annotations

import csv
import hashlib
import io
import zipfile
from pathlib import Path
from typing import Any

from .common import natural_key, sanitize_cell

STANDARD_TRAILING_FIELDS = [("source_ref", "s", True), ("source_locator", "s", True), ("updated_at", "dt", False),
                            ("updated_by", "s", True), ("note", "s", True)]
APPEND_DOMAINS = {"0", "1", "2", "3", "4", "5", "6"}
APPEND_EXTRA_IDS = {"PITX01", "PITX02"}
FG02_TABS = {
    "CUSTODY": [("event_id", "s", False), ("sample_uid", "s", False), ("event_at", "dt", True), ("event_type", "e", False), ("from_holder", "s", True),
                ("to_holder", "s", True), ("dispatch_id", "s", True), ("seal_no", "s", True), ("evidence_ref", "s", True), ("status", "e", False)],
    "QAQC": [("check_id", "s", False), ("sample_uid", "s", True), ("qc_parent_uid", "s", True), ("qc_type", "e", False),
             ("reference_material_id", "s", True), ("rule_ref", "s", True), ("qa_status", "e", False), ("evidence_ref", "s", True)],
    "REQUESTS": [("request_id", "s", False), ("sample_uid", "s", False), ("lab_uid", "s", True), ("requested_method", "s", True),
                 ("submission_id", "s", True), ("status", "e", False)],
}
TYPE_NAMES = {"s": "text", "i": "integer", "n": "decimal", "b": "boolean", "d": "ISO date", "dt": "ISO datetime with offset",
              "e": "controlled enum", "h": "sha256 (64 lowercase hex)"}


def template_fields(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Exact master field order; standard provenance fields appended for domains 0–6 and PITX01/02."""
    fields = [{"name": f["name"], "type": f["type"].lower(), "nullable": f["nullable"], "pk": f["name"] in (entry.get("pk") or []),
               "appended": False} for f in entry["fields"]]
    if str(entry.get("domain")) in APPEND_DOMAINS or entry["catalog_id"] in APPEND_EXTRA_IDS:
        have = {f["name"] for f in fields}
        for name, typ, nullable in STANDARD_TRAILING_FIELDS:
            if name not in have:
                fields.append({"name": name, "type": typ, "nullable": nullable, "pk": False, "appended": True})
    return fields


def csv_bytes(header: list[str], rows: list[list[Any]] | None = None) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows or []:
        w.writerow([sanitize_cell(v) for v in r])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def xlsx_bytes(entry: dict[str, Any], fields: list[dict[str, Any]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "DATA"
    tabs = [("DATA", fields)]
    if entry["catalog_id"] == "FG02":
        tabs += [(k, [{"name": n, "type": t, "nullable": nl, "pk": i == 0, "appended": False} for i, (n, t, nl) in enumerate(v)]) for k, v in FG02_TABS.items()]
    for i, (tab, flds) in enumerate(tabs):
        sh = ws if i == 0 else wb.create_sheet(tab)
        for c, f in enumerate(flds, 1):
            cell = sh.cell(row=1, column=c, value=f["name"])
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="DDEBF7")
            # ID / text fields formatted as text so leading zeros survive
            if f["type"] in ("s", "e", "h"):
                for r in range(2, 3):
                    sh.cell(row=r, column=c).number_format = "@"
            sh.column_dimensions[cell.column_letter].width = max(12, min(40, len(f["name"]) + 4))
        sh.freeze_panes = "A2"
        if flds:
            sh.auto_filter.ref = f"A1:{sh.cell(row=1, column=len(flds)).column_letter}1"
    d = wb.create_sheet("DICTIONARY")
    d.append(["tab", "position", "field_name", "type", "type_meaning", "required", "nullable", "primary_key", "appended_standard_field", "catalog_id"])
    for tab, flds in tabs:
        for n, f in enumerate(flds, 1):
            d.append([tab, n, f["name"], f["type"], TYPE_NAMES.get(f["type"], f["type"]), "N" if f["nullable"] else "Y", "Y" if f["nullable"] else "N",
                      "Y" if f["pk"] else "N", "Y" if f["appended"] else "N", entry["catalog_id"]])
    d.freeze_panes = "A2"
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def register_bytes(entry: dict[str, Any]) -> bytes:
    fields = template_fields(entry)
    if entry["format"] == "xlsx":
        return xlsx_bytes(entry, fields)
    return csv_bytes([f["name"] for f in fields])


def render_tree(root: str, entries: list[str]) -> str:
    """Indented tree from actual archive entry names ('dir/' entries end with '/')."""
    lines = [root + "/"]
    for e in sorted(entries, key=lambda p: [natural_key(x) for x in p.rstrip("/").split("/")]):
        parts = e.rstrip("/").split("/")
        if parts[0] != root or len(parts) == 1:
            continue
        lines.append("    " * (len(parts) - 1) + parts[-1] + ("/" if e.endswith("/") else ""))
    return "\n".join(lines) + "\n"


class StagingBuilder:
    """Assemble the staging package in memory, then write and verify the ZIP."""

    def __init__(self, gda_root: str, label: str):
        self.root = gda_root   # GDA root folder name; all entries are ZIP-relative (GDA root + _HANDOVER side by side)
        self.label = label
        self.dirs: set[str] = set()
        self.files: dict[str, bytes] = {}
        self.log: list[dict[str, Any]] = []

    def add_dir(self, rel: str) -> None:
        parts = [p for p in rel.split("/") if p]
        for i in range(1, len(parts) + 1):
            self.dirs.add("/".join(parts[:i]))

    def add_file(self, rel: str, data: bytes, origin: str) -> None:
        if rel in self.files:
            raise ValueError(f"Duplicate staging entry {rel}")
        if "[" in rel or "]" in rel:
            raise ValueError(f"Literal placeholder in staging path {rel}")
        if "/" in rel:
            self.add_dir(rel.rsplit("/", 1)[0])
        self.files[rel] = data
        self.log.append({"entry": rel, "origin": origin, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                         "status": "CREATED_LOCAL_STAGING"})

    def entry_names(self) -> list[str]:
        """Actual ZIP entry names (ZIP-relative; directories end with '/')."""
        return sorted([f"{d}/" for d in self.dirs] + list(self.files))

    def write_zip(self, zip_path: Path) -> dict[str, Any]:
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = zip_path.with_suffix(".zip.partial")
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for d in sorted(self.dirs):
                z.writestr(zipfile.ZipInfo(f"{d}/"), b"")
            for f in sorted(self.files):
                z.writestr(f, self.files[f])
        tmp.replace(zip_path)
        return verify_zip(zip_path, self)


def verify_zip(zip_path: Path, builder: StagingBuilder) -> dict[str, Any]:
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        names = set(z.namelist())
        expected = set(builder.entry_names())
        hash_mismatch = [f for f, data in builder.files.items() if hashlib.sha256(z.read(f)).digest() != hashlib.sha256(data).digest()]
        scripts = [n for n in names if n.lower().endswith((".py", ".ipynb", ".sh", ".bat", ".ps1", ".exe")) or n.lower().endswith("requirements.txt")]
        placeholders = [n for n in names if "[" in n or "]" in n]
    return {"zip": str(zip_path), "crc_ok": bad is None, "entries": len(names), "files": len(builder.files), "folders": len(builder.dirs),
            "missing": sorted(expected - names), "unexpected": sorted(names - expected), "hash_mismatch": hash_mismatch,
            "scripts_in_zip": scripts, "placeholder_entries": placeholders, "sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest(),
            "status": "PASS" if bad is None and expected == names and not hash_mismatch and not scripts and not placeholders else "FAIL"}


def build_skeleton(builder: StagingBuilder, plan: dict[str, Any], spec: dict[str, Any], gda_full_prefix: str) -> dict[str, int]:
    """Folders from the planned registry (GDA part only) + M registers + 309 catalog templates."""
    n_dirs = 0
    for t in plan["target_folders"]:
        p = t["target_path"]
        if p.startswith(gda_full_prefix + "/") and t["origin"] in ("MASTER_STATIC", "MASTER_DYNAMIC"):
            builder.add_dir(f"{builder.root}/{p[len(gda_full_prefix) + 1:]}")
            n_dirs += 1
    cat = {e["catalog_id"]: e for e in spec["catalog"]}
    n_reg = 0
    for e in plan["catalog_plan"]:
        if e["status"].startswith("PLANNED") and e["target_path"]:
            rel = e["target_path"][len(gda_full_prefix) + 1:]
            builder.add_file(f"{builder.root}/{rel}/{e['filename']}", register_bytes(cat[e["catalog_id"]]), f"MANDATORY_REGISTER:{e['catalog_id']}")
            n_reg += 1
    n_tpl = 0
    for e in spec["catalog"]:
        builder.add_file(f"_HANDOVER/TEMPLATES/{e['domain_code']}/{e['template_filename']}", register_bytes(e), f"SCHEMA_TEMPLATE:{e['catalog_id']}")
        n_tpl += 1
    return {"skeleton_folders": n_dirs, "mandatory_registers": n_reg, "schema_templates": n_tpl}


def write_local_tree(builder: StagingBuilder, out_dir: Path) -> None:
    """Optional expanded local copy (same content as the ZIP)."""
    base = out_dir
    for d in builder.dirs:
        (base / d).mkdir(parents=True, exist_ok=True)
    for f, data in builder.files.items():
        p = base / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
