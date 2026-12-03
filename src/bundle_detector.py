"""Linked file bundle detection (GDA_v1.1 §04A.4 P01–P08, N082).

Bundles are never split and members are never renamed individually. A file can belong to more
than one bundle (e.g. a shapefile inside a QGIS project folder); the outermost bundle governs the
copy unit. Integrity is reported honestly: QGIS/QField openability is NOT_TESTED (no project open
check is run), missing required members -> REVIEW.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .common import folder_of, split_ext, stable_id

SHP_REQUIRED = {"shp", "shx", "dbf"}
SHP_OPTIONAL = {"prj", "cpg", "sbn", "sbx", "qmd", "shp.xml", "qix", "fix", "atx", "qml", "sld", "aih", "ain"}
RASTER_ANCHOR = {"tif", "tiff", "img", "jp2", "ecw"}
RASTER_SIDE = {"tfw", "tifw", "wld", "prj", "tif.aux.xml", "aux.xml", "tif.ovr", "ovr", "tif.msk", "msk", "qml", "sld", "xml", "rrd"}
GPKG_SIDE = {"gpkg-wal", "gpkg-shm", "qml", "sld"}
SCENE_ANCHOR = {"hdf", "h5", "he5", "safe", "dim"}
SCENE_SIDE = {"xml", "met", "rpc", "eph", "txt", "json", "jpg"}
ARCHIVES = {"zip", "7z", "rar", "tar", "gz", "tar.gz"}
QGIS_PROJECT = {"qgs", "qgz"}


def _folder(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def detect_bundles(files: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (bundles, members). files need file_id, name, relative_path, parent_id, extension."""
    by_folder: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        by_folder[folder_of(f)].append(f)
    bundles: list[dict[str, Any]] = []
    members: list[dict[str, Any]] = []

    def add(btype: str, profile: str, folder: str, anchor: dict[str, Any] | None, mem: list[tuple[dict[str, Any], str, bool]],
            integrity: str, reason: str) -> None:
        bid = stable_id("BND", btype, folder, anchor["file_id"] if anchor else folder)
        bundles.append({"bundle_id": bid, "bundle_type": btype, "profile": profile, "anchor_file_id": anchor["file_id"] if anchor else None,
                        "folder_path": folder, "folder_id": anchor["parent_id"] if anchor else (mem[0][0]["parent_id"] if mem else None),
                        "member_count": len(mem), "integrity_status": integrity, "reason": reason})
        for f, role, req in mem:
            members.append({"bundle_id": bid, "file_id": f["file_id"], "component_role": role, "required": int(req)})

    # --- same-folder stem bundles ----------------------------------------------------------
    for folder, fl in by_folder.items():
        stems: dict[str, list[tuple[dict[str, Any], str]]] = defaultdict(list)
        for f in fl:
            if f.get("is_native") in (1, True, "1", "true", "True"):
                # a native Google object (Doc/Sheet) has no byte format: '.CSV'/'.PDF' in its title is not its format, so it
                # is never a member of a byte-format bundle (e.g. the Sheets conversion of a lab CSV next to the original)
                continue
            stem, ext = split_ext(f["name"])
            stems[stem.casefold()].append((f, ext.lower()))
        for stem, items in stems.items():
            exts = {e for _, e in items}
            if "shp" in exts or (exts & {"shx", "dbf"} and exts & {"prj", "cpg"}):
                anchor = next((f for f, e in items if e == "shp"), items[0][0])
                missing = SHP_REQUIRED - exts
                mem = [(f, f"SHAPEFILE_{e.upper()}", e in SHP_REQUIRED) for f, e in items if e in SHP_REQUIRED | SHP_OPTIONAL]
                add("SHAPEFILE", "P03", folder, anchor, mem, "REVIEW" if missing else "PASS_COMPONENTS_PRESENT",
                    f"Missing required components: {sorted(missing)}" if missing else "Required .shp/.shx/.dbf present; CRS (.prj) " + ("present" if "prj" in exts else "ABSENT"))
            anchors = [(f, e) for f, e in items if e in RASTER_ANCHOR]
            if anchors:
                sides = [(f, e) for f, e in items if e in RASTER_SIDE]
                if sides:
                    a = anchors[0][0]
                    add("RASTER_WORLDFILE", "P03", folder, a, [(a, "RASTER", True)] + [(f, f"SIDECAR_{e.upper()}", False) for f, e in sides],
                        "PASS_COMPONENTS_PRESENT", "Raster with companion files; georeference/CRS not verified (bytes not read)")
            gp = [(f, e) for f, e in items if e == "gpkg"]
            if gp:
                sides = [(f, e) for f, e in items if e in GPKG_SIDE]
                if sides:
                    has_wal = any(e in ("gpkg-wal", "gpkg-shm") for _, e in sides)
                    add("GEOPACKAGE", "P03", folder, gp[0][0], [(gp[0][0], "GEOPACKAGE", True)] + [(f, f"COMPANION_{e.upper()}", False) for f, e in sides],
                        "REVIEW" if has_wal else "PASS_COMPONENTS_PRESENT",
                        "WAL/SHM present: copy only a consistent closed snapshot" if has_wal else "GeoPackage with style companions")
            sc = [(f, e) for f, e in items if e in SCENE_ANCHOR]
            if sc:
                sides = [(f, e) for f, e in items if e in SCENE_SIDE]
                add("VENDOR_SCENE", "P01", folder, sc[0][0], [(sc[0][0], "SCENE", True)] + [(f, f"METADATA_{e.upper()}", False) for f, e in sides],
                    "NOT_TESTED", "Vendor scene; scene ID/date to be verified from provider metadata")
            pdfs = [f for f, e in items if e == "pdf"]
            tabs = [(f, e) for f, e in items if e in ("csv", "xls", "xlsx")]
            if pdfs and tabs and len(items) <= 4:
                add("LAB_CERTIFICATE_PAIR_CANDIDATE", "P05", folder, pdfs[0], [(pdfs[0], "CERTIFICATE_PDF", True)] + [(f, f"RESULT_{e.upper()}", True) for f, e in tabs],
                    "REVIEW", "Same-stem certificate/result pair candidate; certificate UID to be verified")
        # KOMPSAT / RPC-EPH style prefix bundles: files sharing a scene prefix with .rpc/.eph
        rpc = [f for f in fl if split_ext(f["name"])[1].lower() in ("rpc", "eph", "txt") and ("rpc" in f["name"].lower() or "eph" in f["name"].lower())]
        if rpc:
            prefix = min((split_ext(f["name"])[0].split("_")[0] for f in rpc), key=len)
            mem = [f for f in fl if f["name"].startswith(prefix)]
            if len(mem) > 1:
                add("VENDOR_SCENE_RPC_EPH", "P01", folder, mem[0], [(f, "SCENE_COMPONENT", True) for f in mem], "NOT_TESTED",
                    f"Scene package sharing prefix '{prefix}' with RPC/EPH metadata")
        for f in fl:
            if split_ext(f["name"])[1].lower() in ARCHIVES:
                add("SOURCE_ARCHIVE", "P08", folder, f, [(f, "ARCHIVE", True)], "MEMBER_NOT_INSPECTED",
                    "Archive members not listed (connector metadata only); archive copied as one object")

    # --- QGIS/QField project folder subtrees (outermost bundle) ---------------------------------
    project_folders = sorted({folder_of(f) for f in files if split_ext(f["name"])[1].lower() in QGIS_PROJECT}, key=len)
    claimed: set[str] = set()
    for pf in project_folders:
        if any(pf == c or pf.startswith(c + "/") for c in claimed):
            continue  # nested project inside an already-claimed project folder
        claimed.add(pf)
        mem = [f for f in files if folder_of(f) == pf or folder_of(f).startswith(pf + "/")]
        anchors = [f for f in mem if split_ext(f["name"])[1].lower() in QGIS_PROJECT and folder_of(f) == pf]
        if len(mem) > 2000:
            continue  # safety: a project file at a very high level is not a package boundary
        add("QGIS_QFIELD_PROJECT", "P02", pf, anchors[0] if anchors else mem[0],
            [(f, "PROJECT_FILE" if f in anchors else "PROJECT_DEPENDENCY_CANDIDATE", f in anchors) for f in mem], "NOT_TESTED",
            "QGIS/QField project folder kept intact; relative-link integrity and openability NOT_TESTED (no project file parsed/opened)")
    return bundles, members


def primary_bundle(members: list[dict[str, Any]], bundles: list[dict[str, Any]]) -> dict[str, str]:
    """file_id -> governing bundle_id (largest/outermost bundle wins)."""
    size = {b["bundle_id"]: b["member_count"] for b in bundles}
    out: dict[str, str] = {}
    for m in members:
        cur = out.get(m["file_id"])
        if cur is None or size[m["bundle_id"]] > size[cur]:
            out[m["file_id"]] = m["bundle_id"]
    return out
