"""Path portability report (Windows MAX_PATH, Drive for desktop, ZIP extraction, GIS tools).

Every planned active copy and every archived original is measured. Nothing is shortened here: the master folder names
are normative and bundle-relative paths must be preserved, so remedies are environment-side (long-path support, a short
mount, API-only access) or an *approved* path adapter. Project-agnostic: the Drive-for-desktop prefix comes from an
observation file (ancestors of the source root) supplied by the caller.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

WIN_MAX_PATH = 260           # classic Win32 MAX_PATH incl. drive letter and terminating NUL (259 usable chars)
WARN_AT = 240
COMPONENT_MAX_BYTES = 180    # master 04A: newly generated component default <= 180 UTF-8 bytes
ZIP_EXTRACT_BASE = len("C:\\Users\\<user>\\Downloads\\")   # typical Explorer extraction base used for the ZIP estimate
GIS_EXT = {"shp", "shx", "dbf", "prj", "cpg", "qgs", "qgz", "gpkg", "gpkg-wal", "gpkg-shm", "tif", "tiff", "vrt", "qml", "sld", "las", "laz",
           "kml", "kmz", "geojson", "tfw", "aux.xml"}
DATE_TOKEN_LEN = len("YYYY-MM-DD")


def _ext(name: str) -> str:
    low = name.lower()
    for comp in ("tif.aux.xml", "aux.xml", "gpkg-wal", "gpkg-shm"):
        if low.endswith("." + comp):
            return comp
    return low.rsplit(".", 1)[-1] if "." in low else ""


def _cat(n: int) -> str:
    return "OK_LE_240" if n <= WARN_AT else ("WARN_241_260" if n <= WIN_MAX_PATH else "FAIL_GT_260")


def _remedy(cat_root: str, cat_dd: str, comp_bad: bool, gis: bool, bundle: bool) -> str:
    out = []
    if cat_root == "FAIL_GT_260" or cat_dd == "FAIL_GT_260":
        out.append("Windows/Drive-for-desktop users: enable LongPathsEnabled (Win10 1607+) and use long-path aware tools, or open via a short "
                   "mount (mapped drive / subst at the Exploration Stage level), or API-only access; an approved path adapter is required "
                   "before any normative master folder name is shortened (not done here)")
    elif cat_root == "WARN_241_260" or cat_dd == "WARN_241_260":
        out.append("Near the Windows limit: prefer a short mount for desktop work; no rename")
    if comp_bad:
        out.append("Component > 180 UTF-8 bytes: keep the source name in the archive; a controlled copy name needs approval")
    if gis and (cat_root != "OK_LE_240" or cat_dd != "OK_LE_240"):
        out.append("GIS: QGIS/GDAL on Windows without long-path support may fail to open; test openability from the planned mount")
    if bundle:
        out.append("Bundle-relative paths preserved (never shortened member-by-member)")
    return "; ".join(out) or "None required"


def portability_rows(plan: dict[str, Any], root_label: str, archive_legacy_path: str, gda_name: str,
                     drive_prefix: str | None = None, drive_name_known: bool = False) -> list[dict[str, Any]]:
    """drive_prefix: Windows prefix up to (excluding) the Exploration Stage root, e.g. 'G:\\Shared drives\\<name>\\…\\'."""
    out = []
    pre = drive_prefix or ""
    for r in plan["plan_rows"]:
        recs = []
        if r["migration_action"].startswith("COPY") and r["target_folder_path"]:
            recs.append(("ACTIVE_COPY", f"{r['target_folder_path']}/{r['proposed_physical_filename']}", r["proposed_physical_filename"]))
        # every original is relocated intact into the dated archive (archive moves keep IDs; path grows by the archive prefix)
        # GDA branches go to <date>/<GDA>/..., non-GDA domains and root files to <date>/... — both equal <date>/<relative_path>
        rel = r["relative_path"]
        recs.append(("ARCHIVED_ORIGINAL", f"{archive_legacy_path}/{'X' * DATE_TOKEN_LEN}/{rel}", r["original_filename"]))
        src_len = len(f"{root_label}/{rel}")
        for kind, path, name in recs:
            n_root = len(path)
            n_dd = len(pre) + len(path.replace("/", "\\"))
            comps = path.split("/")
            comp_max = max(len(c.encode("utf-8")) for c in comps)
            gda_rel = path.split(f"{gda_name}/", 1)[1] if f"/{gda_name}/" in path else path
            n_zip = ZIP_EXTRACT_BASE + len(gda_name) + 1 + len(gda_rel)
            cr, cd = _cat(n_root), _cat(n_dd)
            gis = _ext(name) in GIS_EXT
            out.append({
                "record_kind": kind, "source_file_id": r["source_file_id"], "migration_action": r["migration_action"],
                "bundle_id": r["bundle_id"], "path_from_exploration_root": path, "len_from_exploration_root": n_root,
                "category_from_root": cr, "source_len_from_root": src_len, "pre_existing_gt_260": "TRUE" if src_len > WIN_MAX_PATH else "FALSE",
                "drive_desktop_len_estimate": n_dd, "drive_desktop_estimate_basis": ("EXACT_PREFIX" if drive_name_known else
                                                                                      "MINIMUM (+len(shared drive name) unknown)"),
                "category_drive_desktop": cd, "zip_extract_len_estimate": n_zip if kind == "ACTIVE_COPY" else "",
                "category_zip": _cat(n_zip) if kind == "ACTIVE_COPY" else "", "max_component_bytes": comp_max,
                "component_gt_180": "TRUE" if comp_max > COMPONENT_MAX_BYTES else "FALSE", "gis_format": "TRUE" if gis else "FALSE",
                "planner_path_warning": "TRUE" if kind == "ACTIVE_COPY" and ("PATH_LENGTH_OR_PORTABILITY_EXCEPTION_PENDING" in (r.get("blockers") or "")
                                                                         or "PATH_EXCEPTION_APPROVED[" in (r.get("reason") or "")) else "FALSE",
                "remedy": _remedy(cr, cd, comp_max > COMPONENT_MAX_BYTES, gis, bool(r["bundle_id"])),
            })
    return out


PATH_EXCEPTION_COLUMNS = ["source_file_id", "original_relative_path", "original_path_length", "new_path", "new_path_length", "added_characters",
                          "new_longer_than_source", "source_already_over_240", "bundle_id", "gis_format", "drive_desktop_len_estimate",
                          "windows_portability_risk", "qgis_qfield_openability", "exception_status", "policy_id", "approval_ref"]


def path_exception_register(plan: dict[str, Any], portability: list[dict[str, Any]], policy: dict[str, Any] | None) -> list[dict[str, Any]]:
    """DEC-PATH-01 register: one row per active copy whose path exceeds the portable limit. Approved rows are exactly the
    file IDs named by the approved policy; any other over-limit copy stays PENDING (blocked)."""
    pol = policy or {}
    ok = set(pol.get("file_ids") or []) if pol.get("approval_status") == "APPROVED" else set()
    rows = {r["source_file_id"]: r for r in plan["plan_rows"]}
    out = []
    for p in portability:
        if p["record_kind"] != "ACTIVE_COPY" or p["planner_path_warning"] != "TRUE":
            continue
        r = rows[p["source_file_id"]]
        n_new, n_src = int(p["len_from_exploration_root"]), int(p["source_len_from_root"])
        risk = ("HIGH: > 260 incl. the Drive-for-desktop prefix - needs long-path aware tools/short mount (Office apps unsupported)"
                if p["category_drive_desktop"] == "FAIL_GT_260" else "MEDIUM: near the Windows limit")
        appr = p["source_file_id"] in ok
        out.append({"source_file_id": p["source_file_id"], "original_relative_path": r["relative_path"], "original_path_length": n_src,
                    "new_path": p["path_from_exploration_root"], "new_path_length": n_new, "added_characters": n_new - n_src,
                    "new_longer_than_source": "YES" if n_new > n_src else "NO", "source_already_over_240": "YES" if n_src > WARN_AT else "NO",
                    "bundle_id": r.get("bundle_id") or "", "gis_format": p["gis_format"], "drive_desktop_len_estimate": p["drive_desktop_len_estimate"],
                    "windows_portability_risk": risk,
                    "qgis_qfield_openability": "NOT_TESTED - not implied by this exception (test after migration)",
                    "exception_status": "APPROVED" if appr else "PENDING", "policy_id": pol.get("policy_id", "") if appr else "",
                    "approval_ref": pol.get("approval_ref", "") if appr else ""})
    return out


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    s: dict[str, Any] = {}
    for kind in ("ACTIVE_COPY", "ARCHIVED_ORIGINAL"):
        rs = [r for r in rows if r["record_kind"] == kind]
        s[kind] = {"rows": len(rs), "from_root": dict(Counter(r["category_from_root"] for r in rs)),
                   "drive_desktop_min": dict(Counter(r["category_drive_desktop"] for r in rs)),
                   "zip": dict(Counter(r["category_zip"] for r in rs if r["category_zip"])),
                   "component_gt_180": sum(r["component_gt_180"] == "TRUE" for r in rs),
                   "pre_existing_gt_260": sum(r["pre_existing_gt_260"] == "TRUE" for r in rs),
                   "gis_over_240_from_root": sum(r["gis_format"] == "TRUE" and r["category_from_root"] != "OK_LE_240" for r in rs),
                   "planner_path_warning": sum(r["planner_path_warning"] == "TRUE" for r in rs),
                   "max_len_from_root": max((r["len_from_exploration_root"] for r in rs), default=0),
                   "max_drive_desktop_len_min": max((r["drive_desktop_len_estimate"] for r in rs), default=0)}
    return s
