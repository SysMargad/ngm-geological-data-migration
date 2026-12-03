"""QGIS/QField dependency + openability pre-execution check (read-only, project-agnostic).

Inputs
  --plan       FILE_MIGRATION_PLAN.csv (bundle_id / bundle_type / original_path / source_size_bytes / migration_action)
  --downloads  text file "<drive_file_id> <local_path>" for files fetched read-only from the source (connector download)
  --out        output folder (QGIS_DEPENDENCY_CHECK.csv, QGIS_OPENABILITY_TEST.csv, QGIS_CHECK_SUMMARY.json)
  --qgis-python  optional path to QGIS 'python-qgis.bat' / python for a live headless load test

Static check: every layer datasource of every .qgs/.qgz project (parsed from the downloaded project, or from a
downloaded representative with the same name+size) is resolved against the source inventory relative to the project
folder. Each dependency is classified:
  IN_BUNDLE          resolves to an inventoried file inside the same bundle (relative layout is preserved -> survives)
  OUTSIDE_BUNDLE     resolves to an inventoried file outside the bundle root (link breaks unless both keep their layout)
  MISSING_IN_SOURCE  relative path that does not resolve to any inventoried file (already broken in the source)
  ABSOLUTE_PATH      absolute local path (drive letter / UNC / '/home') - machine dependent, breaks on other machines
  REMOTE_OR_SERVICE  URL / database / WMS / XYZ service - not a Drive file
  MEMORY_OR_VIRTUAL  memory / virtual / embedded layers
Live test (optional): for bundles whose every member was downloaded, the members are mirrored into a scratch folder
with their original relative layout and the project is loaded headless with QgsProject.read(); invalid layers are counted.
Nothing is written to Google Drive.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

PROJ_EXT = (".qgs", ".qgz")


def norm(p: str) -> str:
    return posixpath.normpath(p.replace("\\", "/")).strip("/").lower()


def read_project_xml(path: Path) -> str | None:
    data = path.read_bytes()
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(path) as z:
                for n in z.namelist():
                    if n.lower().endswith(".qgs"):
                        return z.read(n).decode("utf-8", "replace")
        except zipfile.BadZipFile:
            return None
        return None
    return data.decode("utf-8", "replace")


def datasources(xml_text: str) -> list[tuple[str, str, str]]:
    """(layer_name, provider, datasource) for every map layer."""
    out = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return [("<parse-error>", "", "")]
    for ml in root.iter("maplayer"):
        ds = (ml.findtext("datasource") or "").strip()
        prov = ""
        pe = ml.find("provider")
        if pe is not None and pe.text:
            prov = pe.text.strip()
        name = (ml.findtext("layername") or ml.findtext("id") or "").strip()
        out.append((name, prov, ds))
    return out


def file_part(ds: str, provider: str) -> str | None:
    """Local file path inside a QGIS datasource string, or None for services/memory."""
    low = ds.lower()
    if provider in ("memory", "virtual", "postgres", "wms", "wfs", "arcgismapserver", "arcgisfeatureserver", "xyz", "vectortile", "mssql",
                    "oracle", "spatialite_virtual") or low.startswith(("memory?", "?query", "dbname=", "service=", "type=xyz", "url=",
                                                                          "crs=", "contextualwmslegend")):
        if provider == "spatialite" and "dbname=" in low:
            m = re.search(r"dbname='([^']+)'", ds)
            return m.group(1) if m else None
        return None
    if provider == "delimitedtext" or low.startswith("file:"):
        p = urllib.parse.urlparse(ds)
        return urllib.parse.unquote(p.path.lstrip("/") if re.match(r"^/[A-Za-z]:", p.path) else p.path) or None
    if re.match(r"^(https?|ftp)://", low):
        return None
    return ds.split("|")[0].strip()


def classify(fp: str, proj_dir: str, inv_index: dict[str, dict], bundle_root: str | None) -> tuple[str, str]:
    if re.match(r"^[A-Za-z]:[\\/]", fp) or fp.startswith(("\\\\", "/home/", "/Users/", "/storage/", "/sdcard/", "/data/")):
        return "ABSOLUTE_PATH", ""
    target = norm(posixpath.join(proj_dir, fp.replace("\\", "/")))
    hit = inv_index.get(target)
    if not hit:
        return "MISSING_IN_SOURCE", target
    if bundle_root and (target + "/").startswith(norm(bundle_root) + "/"):
        return "IN_BUNDLE", hit["original_path"]
    return "OUTSIDE_BUNDLE", hit["original_path"]


def after_migration(proj: dict, fp: str | None, resolved: str, st: str, inv_index: dict[str, dict]) -> str:
    """Does the relative link still resolve between the planned ACTIVE copies?"""
    if st not in ("IN_BUNDLE", "OUTSIDE_BUNDLE"):
        return {"MISSING_IN_SOURCE": "ALREADY_BROKEN_IN_SOURCE", "ABSOLUTE_PATH": "ALREADY_MACHINE_DEPENDENT"}.get(st, "NOT_A_DRIVE_FILE")
    dep = inv_index.get(norm(resolved))
    copy = ("COPY_BUNDLE", "COPY_KEEP_ORIGINAL", "COPY_RENAME")
    if proj["migration_action"] not in copy:
        return "PROJECT_NOT_COPIED(" + proj["migration_action"] + ")"
    if not dep or dep["migration_action"] not in copy:
        return "DEPENDENCY_NOT_COPIED(" + (dep or {}).get("migration_action", "?") + ")"
    pdir = proj["target_folder_path"]
    want = norm(posixpath.join(pdir, fp.replace("\\", "/")))
    have = norm(dep["target_folder_path"] + "/" + (dep.get("proposed_physical_filename") or dep["original_filename"]))
    return "PRESERVED" if want == have else "BROKEN_BY_MIGRATION"


def bundle_roots(rows: list[dict]) -> dict[str, str]:
    by = defaultdict(list)
    for r in rows:
        if r.get("bundle_id"):
            by[r["bundle_id"]].append(r["original_path"].rsplit("/", 1)[0])
    out = {}
    for b, dirs in by.items():
        out[b] = posixpath.commonpath(dirs) if dirs else ""
    return out


LIVE_SCRIPT = r'''
import sys, json, os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qgis.core import QgsApplication, QgsProject
app = QgsApplication([], False); app.initQgis()
res = []
for p in json.load(open(sys.argv[1], encoding="utf-8")):
    prj = QgsProject.instance(); prj.clear()
    ok = prj.read(p)
    layers = list(prj.mapLayers().values())
    bad = [l.name() for l in layers if not l.isValid()]
    res.append({"project": p, "read_ok": bool(ok), "layers": len(layers), "invalid_layers": len(bad), "invalid_names": bad[:20]})
json.dump(res, open(sys.argv[2], "w", encoding="utf-8"))
app.exitQgis()
'''


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", type=Path, required=True)
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--qgis-python", type=Path)
    ap.add_argument("--checked-at", default="")
    a = ap.parse_args()
    rows = list(csv.DictReader(a.plan.open(encoding="utf-8-sig")))
    byid = {r["source_file_id"]: r for r in rows}
    dl = {}
    for line in a.downloads.read_text(encoding="utf-8").splitlines():
        if line.strip():
            fid, p = line.split(" ", 1)
            if Path(p).exists():
                dl[fid] = Path(p)
    inv_index = {}
    for r in sorted(rows, key=lambda r: (r.get("duplicate_resolution", "").startswith("SECONDARY"), r["source_file_id"])):
        inv_index.setdefault(norm(r["original_path"]), r)
    roots = bundle_roots(rows)
    projects = [r for r in rows if r["original_filename"].lower().endswith(PROJ_EXT)]
    rep = {}
    for r in projects:
        if r["source_file_id"] in dl:
            rep.setdefault((r["original_filename"], r["source_size_bytes"]), r["source_file_id"])
    dep_rows, proj_summary = [], []
    for r in projects:
        fid = r["source_file_id"]
        basis = "DOWNLOADED"
        src = fid if fid in dl else rep.get((r["original_filename"], r["source_size_bytes"]))
        if src and src != fid:
            basis = f"REPRESENTATIVE_SAME_NAME_SIZE:{src}"
        proj_dir = r["original_path"].rsplit("/", 1)[0]
        if not src:
            proj_summary.append({"project_file_id": fid, "project_path": r["original_path"], "bundle_id": r.get("bundle_id", ""),
                                 "migration_action": r["migration_action"], "basis": "NOT_DOWNLOADED", "layers": "", "status": "NOT_CHECKED",
                                 "migration_effect": "NOT_CHECKED", "links_preserved": "", "links_broken_by_migration": "",
                                 **{k: "" for k in ("IN_BUNDLE", "OUTSIDE_BUNDLE", "MISSING_IN_SOURCE", "ABSOLUTE_PATH", "REMOTE_OR_SERVICE",
                                                    "MEMORY_OR_VIRTUAL")}})
            continue
        xml = read_project_xml(dl[src])
        ds = datasources(xml) if xml else [("<unreadable>", "", "")]
        cnt = Counter()
        for name, prov, d in ds:
            fp = file_part(d, prov)
            if not d:
                st, tgt = "MEMORY_OR_VIRTUAL", ""
            elif fp is None:
                st, tgt = ("MEMORY_OR_VIRTUAL" if prov in ("memory", "virtual") or d.lower().startswith(("memory", "?query")) else "REMOTE_OR_SERVICE"), ""
            else:
                st, tgt = classify(fp, proj_dir, inv_index, roots.get(r.get("bundle_id", "")))
            cnt[st] += 1
            after = after_migration(r, fp, tgt, st, inv_index)
            cnt["AFTER:" + after] += 1
            dep_rows.append({"project_file_id": fid, "project_path": r["original_path"], "bundle_id": r.get("bundle_id", ""), "basis": basis,
                             "layer_name": name, "provider": prov, "datasource": d[:400], "resolved_source_path": tgt, "dependency_status": st,
                             "after_migration": after})
        status = ("BROKEN_IN_SOURCE" if cnt["MISSING_IN_SOURCE"] or cnt["ABSOLUTE_PATH"] else
                  ("AT_RISK_OUTSIDE_BUNDLE" if cnt["OUTSIDE_BUNDLE"] else "DEPENDENCIES_RESOLVE"))
        mig = ("BROKEN_BY_MIGRATION" if cnt["AFTER:BROKEN_BY_MIGRATION"] else
               ("DEPENDENCY_NOT_COPIED" if any(k.startswith("AFTER:DEPENDENCY_NOT_COPIED") for k in cnt) else
                ("PROJECT_NOT_COPIED" if any(k.startswith("AFTER:PROJECT_NOT_COPIED") for k in cnt) else "NO_LINK_BROKEN_BY_MIGRATION")))
        proj_summary.append({"project_file_id": fid, "project_path": r["original_path"], "bundle_id": r.get("bundle_id", ""),
                             "migration_action": r["migration_action"], "basis": basis, "layers": len(ds), "status": status,
                             "migration_effect": mig, "links_preserved": cnt.get("AFTER:PRESERVED", 0),
                             "links_broken_by_migration": cnt.get("AFTER:BROKEN_BY_MIGRATION", 0),
                             **{k: cnt.get(k, 0) for k in ("IN_BUNDLE", "OUTSIDE_BUNDLE", "MISSING_IN_SOURCE", "ABSOLUTE_PATH",
                                                            "REMOTE_OR_SERVICE", "MEMORY_OR_VIRTUAL")}})
    # ---------------- live load test for fully downloaded bundles ----------------
    live = []
    members = defaultdict(list)
    for r in rows:
        if r.get("bundle_type") == "QGIS_QFIELD_PROJECT" and r.get("bundle_id"):
            members[r["bundle_id"]].append(r)
    if a.qgis_python:
        mirror = Path(tempfile.mkdtemp(prefix="qgis_mirror_"))
        todo = []
        for b, ms in members.items():
            prim = [m for m in ms if not m.get("duplicate_resolution", "").startswith("SECONDARY")]
            if not all(m["source_file_id"] in dl for m in prim):
                continue
            root = roots[b]
            for m in prim:
                rel = m["original_path"][len(root):].lstrip("/")
                dst = mirror / b / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dl[m["source_file_id"]], dst)
            for m in prim:
                if m["original_filename"].lower().endswith(PROJ_EXT):
                    todo.append((m, str(mirror / b / m["original_path"][len(root):].lstrip("/"))))
        if todo:
            spec = mirror / "_todo.json"
            spec.write_text(json.dumps([t[1] for t in todo]), encoding="utf-8")
            script = mirror / "_live.py"
            script.write_text(LIVE_SCRIPT, encoding="utf-8")
            outp = mirror / "_res.json"
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            proc = subprocess.run([str(a.qgis_python), str(script), str(spec), str(outp)], capture_output=True, text=True, env=env, timeout=900)
            res = json.loads(outp.read_text(encoding="utf-8")) if outp.exists() else []
            by = {x["project"]: x for x in res}
            for m, p in todo:
                x = by.get(p)
                live.append({"project_file_id": m["source_file_id"], "project_path": m["original_path"], "bundle_id": m["bundle_id"],
                             "qgis_read_ok": (x or {}).get("read_ok", ""), "layers": (x or {}).get("layers", ""),
                             "invalid_layers": (x or {}).get("invalid_layers", ""), "invalid_layer_names": ";".join((x or {}).get("invalid_names", [])),
                             "result": ("OPENABLE_ALL_LAYERS_VALID" if x and x["read_ok"] and not x["invalid_layers"] else
                                        ("OPENED_WITH_INVALID_LAYERS" if x and x["read_ok"] else "NOT_OPENABLE")) if x else
                                       f"QGIS_RUN_FAILED rc={proc.returncode}: {proc.stderr[-300:]}"})
        shutil.rmtree(mirror, ignore_errors=True)
    a.out.mkdir(parents=True, exist_ok=True)

    user_dir = re.compile(r"(?i)([a-z]:[/\\](?:users|documents and settings)[/\\])[^/\\]+")
    home = re.compile(r"(?i)(/(?:home|Users)/)[^/]+")

    def redact(v):
        # machine paths in project datasources can carry a personal account name: genericised in every output
        return home.sub(r"\1<USER>", user_dir.sub(r"\1<USER>", v)) if isinstance(v, str) else v

    def w(name, rs, cols):
        with (a.out / name).open("w", encoding="utf-8-sig", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=cols)
            wr.writeheader()
            wr.writerows({k: redact(v) for k, v in r.items()} for r in rs)
    w("QGIS_DEPENDENCY_CHECK.csv", dep_rows, ["project_file_id", "project_path", "bundle_id", "basis", "layer_name", "provider", "datasource",
                                               "resolved_source_path", "dependency_status", "after_migration"])
    w("QGIS_PROJECT_STATUS.csv", proj_summary, ["project_file_id", "project_path", "bundle_id", "migration_action", "basis", "layers", "status",
                                                 "migration_effect", "links_preserved", "links_broken_by_migration", "IN_BUNDLE", "OUTSIDE_BUNDLE", "MISSING_IN_SOURCE", "ABSOLUTE_PATH", "REMOTE_OR_SERVICE",
                                                 "MEMORY_OR_VIRTUAL"])
    w("QGIS_OPENABILITY_TEST.csv", live, ["project_file_id", "project_path", "bundle_id", "qgis_read_ok", "layers", "invalid_layers",
                                          "invalid_layer_names", "result"])
    summ = {"checked_at": a.checked_at, "projects_total": len(projects),
            "projects_by_status": dict(Counter(p["status"] for p in proj_summary)),
            "dependencies_by_status": dict(Counter(d["dependency_status"] for d in dep_rows)),
            "dependencies_after_migration": dict(Counter(d["after_migration"] for d in dep_rows)),
            "projects_by_migration_effect": dict(Counter(p["migration_effect"] for p in proj_summary)),
            "live_tests": len(live), "live_by_result": dict(Counter(x["result"].split(" ")[0] for x in live)),
            "qgis_python": str(a.qgis_python or ""), "method": "read-only connector downloads (<=10 MB each); static XML datasource resolution "
            "against the source inventory; headless QgsProject.read() on fully downloaded bundles; nothing written to Drive"}
    (a.out / "QGIS_CHECK_SUMMARY.json").write_text(json.dumps(summ, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summ, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
