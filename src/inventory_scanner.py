"""Recursive, checkpointed, idempotent source inventory.

* Exclusion is applied by stable folder ID BEFORE descending: an excluded folder is recorded once
  as an opaque subtree; its children are never listed.
* Shortcuts are recorded but never followed (no boundary bypass).
* Every folder listing is checkpointed (inventory_checkpoints); a resumed scan skips DONE folders.
* Repeated scans upsert by Drive ID (idempotent); first_seen/last_seen scan ids are maintained.
* Coverage is COMPLETE only if every reachable folder was listed without failure.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .common import utc_now
from .database import Database
from .drive_client import DriveReader, PermanentDriveError, RetryPolicy, TransientDriveError, with_retry

log = logging.getLogger("ngm.inventory")


@dataclass
class ScanResult:
    scan_id: str
    folders: int = 0
    files: int = 0
    excluded_roots: list[str] = field(default_factory=list)
    shortcuts: int = 0
    failed_folders: list[tuple[str, str]] = field(default_factory=list)
    coverage_status: str = "NOT_RUN"


class InventoryScanner:
    def __init__(self, db: Database, client: DriveReader, project_key: str, source_root_id: str,
                 excluded_ids: set[str], root_path_label: str, retry: RetryPolicy | None = None, page_size: int = 1000):
        self.db = db
        self.client = client
        self.project_key = project_key
        self.root_id = source_root_id
        self.excluded = set(excluded_ids)
        self.root_label = root_path_label
        self.retry = retry or RetryPolicy(max_retries=5)
        self.page_size = page_size

    def scan(self, scan_id: str, resume: bool = True) -> ScanResult:
        res = ScanResult(scan_id=scan_id)
        db = self.db
        db.upsert_many("inventory_scans", [{"scan_id": scan_id, "project_key": self.project_key, "source_kind": self.client.provenance,
                                            "started_at": utc_now(), "finished_at": None, "status": "RUNNING", "coverage_status": None,
                                            "folders": None, "files": None, "failed_pages": None, "note": None}], ["scan_id"])
        if self.root_id in self.excluded:
            raise ValueError("Source root itself is excluded")
        done = {r["folder_id"] for r in db.query("SELECT folder_id FROM inventory_checkpoints WHERE scan_id=? AND status='DONE'", [scan_id])} if resume else set()
        # path context for every folder: rebuild from DB for resumed scans
        paths: dict[str, tuple[str, int, str]] = {self.root_id: ("", 0, "")}
        for r in db.query("SELECT folder_id, relative_path, depth FROM source_folders WHERE project_key=?", [self.project_key]):
            top = r["relative_path"].split("/")[0]
            paths[r["folder_id"]] = (r["relative_path"], r["depth"], top)
        queue: deque[str] = deque([self.root_id])
        seen: set[str] = set()
        while queue:
            fid = queue.popleft()
            if fid in seen:
                continue
            seen.add(fid)
            rel, depth, top = paths[fid]
            if fid in done:
                for r in db.query("SELECT folder_id, name FROM source_folders WHERE parent_id=? AND project_key=?", [fid, self.project_key]):
                    if r["folder_id"] not in self.excluded:
                        queue.append(r["folder_id"])
                continue
            try:
                children = self._list_all(fid, scan_id)
            except PermanentDriveError as e:
                res.failed_folders.append((fid, str(e)))
                self._checkpoint(scan_id, fid, "FAILED", error=str(e))
                continue
            folder_rows, file_rows, excluded_rows = [], [], []
            for c in children:
                child_rel = f"{rel}/{c['name']}" if rel else c["name"]
                child_top = top or c["name"]
                if c["is_folder"]:
                    if c["id"] in self.excluded:
                        excluded_rows.append({"folder_id": c["id"], "project_key": self.project_key, "name": c["name"],
                                              "full_path": self._full(child_rel), "parent_id": fid, "reason": "EXCLUDED_BY_STABLE_FOLDER_ID",
                                              "policy": "ARCHIVE_ONLY_PRESERVE_INTACT", "descendants_inspected": 0, "recorded_at": utc_now()})
                        res.excluded_roots.append(c["id"])
                        continue
                    paths[c["id"]] = (child_rel, depth + 1, child_top)
                    folder_rows.append(self._folder_row(c, fid, child_rel, depth + 1, scan_id))
                    queue.append(c["id"])
                else:
                    if c["is_shortcut"]:
                        res.shortcuts += 1
                    file_rows.append(self._file_row(c, fid, child_rel, child_top, scan_id))
            with db.transaction():
                db.upsert_many("source_folders", folder_rows, ["folder_id"])
                db.upsert_many("source_files", file_rows, ["file_id"])
                db.upsert_many("excluded_roots", excluded_rows, ["folder_id"])
                self._checkpoint(scan_id, fid, "DONE", children=len(children))
        # first_seen preservation (upsert overwrote first_seen_scan with current scan on new rows only)
        res.folders = db.scalar("SELECT COUNT(*) FROM source_folders WHERE project_key=? AND last_seen_scan=?", [self.project_key, scan_id])
        res.files = db.scalar("SELECT COUNT(*) FROM source_files WHERE project_key=? AND last_seen_scan=?", [self.project_key, scan_id])
        # mark objects not seen in this scan
        with db.transaction():
            db.conn.execute("UPDATE source_files SET inventory_status='NOT_SEEN_IN_LATEST_SCAN' WHERE project_key=? AND last_seen_scan<>?", [self.project_key, scan_id])
            db.conn.execute("UPDATE source_folders SET inventory_status='NOT_SEEN_IN_LATEST_SCAN' WHERE project_key=? AND last_seen_scan<>?", [self.project_key, scan_id])
        res.coverage_status = "COMPLETE" if not res.failed_folders else "PARTIAL"
        db.upsert_many("inventory_scans", [{"scan_id": scan_id, "project_key": self.project_key, "source_kind": self.client.provenance,
                                            "started_at": db.scalar("SELECT started_at FROM inventory_scans WHERE scan_id=?", [scan_id]),
                                            "finished_at": utc_now(), "status": "FINISHED", "coverage_status": res.coverage_status,
                                            "folders": res.folders, "files": res.files, "failed_pages": len(res.failed_folders),
                                            "note": f"excluded_roots={len(res.excluded_roots)} shortcuts={res.shortcuts}"}], ["scan_id"])
        return res

    # ------------------------------------------------------------------------------------------
    def _list_all(self, folder_id: str, scan_id: str) -> list[dict[str, Any]]:
        out, token, pages = [], None, 0
        while True:
            items, token = with_retry(lambda: self.client.list_children(folder_id, token, self.page_size), self.retry, f"list {folder_id}")
            pages += 1
            out.extend(items)
            self._checkpoint(scan_id, folder_id, "IN_PROGRESS", page_token=token, pages=pages, children=len(out))
            if not token:
                break
        # pagination may repeat items: dedupe by id, keep first
        uniq: dict[str, dict[str, Any]] = {}
        for i in out:
            uniq.setdefault(i["id"], i)
        return list(uniq.values())

    def _checkpoint(self, scan_id: str, folder_id: str, status: str, page_token: str | None = None, pages: int = 0,
                    children: int = 0, error: str | None = None) -> None:
        self.db.upsert_many("inventory_checkpoints", [{"scan_id": scan_id, "folder_id": folder_id, "status": status, "page_token": page_token,
                                                       "pages": pages, "children": children, "error": error, "updated_at": utc_now()}],
                            ["scan_id", "folder_id"])

    def _full(self, rel: str) -> str:
        return f"{self.root_label}/{rel}" if rel else self.root_label

    def _first_seen(self, table: str, key: str, oid: str, scan_id: str) -> str:
        v = self.db.scalar(f"SELECT first_seen_scan FROM {table} WHERE {key}=?", [oid])
        return v or scan_id

    def _folder_row(self, c: dict[str, Any], parent: str, rel: str, depth: int, scan_id: str) -> dict[str, Any]:
        return {"folder_id": c["id"], "project_key": self.project_key, "parent_id": parent, "name": c["name"], "full_path": self._full(rel),
                "relative_path": rel, "depth": depth, "created_time": c["created_time"], "modified_time": c["modified_time"], "url": c["url"],
                "can_add_children": _b(c.get("can_add_children")), "can_move": _b(c.get("can_move")), "can_edit": _b(c.get("can_edit")),
                "inventory_status": "INVENTORIED", "scan_id": scan_id,
                "first_seen_scan": self._first_seen("source_folders", "folder_id", c["id"], scan_id), "last_seen_scan": scan_id}

    def _file_row(self, c: dict[str, Any], parent: str, rel: str, top: str, scan_id: str) -> dict[str, Any]:
        return {"file_id": c["id"], "project_key": self.project_key, "parent_id": parent, "name": c["name"], "full_path": self._full(rel),
                "relative_path": rel, "url": c["url"], "mime_type": c["mime_type"], "extension": c["extension"], "size_bytes": c["size_bytes"],
                "created_time": c["created_time"], "modified_time": c["modified_time"], "checksum": c["checksum"], "checksum_type": c["checksum_type"],
                "checksum_status": c["checksum_status"], "is_native": int(bool(c["is_native"])), "is_shortcut": int(bool(c["is_shortcut"])),
                "shortcut_target_id": c["shortcut_target_id"], "shortcut_target_mime": c["shortcut_target_mime"],
                "can_edit": _b(c.get("can_edit")), "can_move": _b(c.get("can_move")), "can_trash": _b(c.get("can_trash")), "can_copy": _b(c.get("can_copy")),
                "download_restricted": int(bool(c.get("download_restricted"))), "etag": c.get("etag"), "source_version": c.get("version"),
                "inventory_status": "INVENTORIED_SHORTCUT_NOT_FOLLOWED" if c["is_shortcut"] else "INVENTORIED", "top_branch": top,
                "scan_id": scan_id, "first_seen_scan": self._first_seen("source_files", "file_id", c["id"], scan_id), "last_seen_scan": scan_id}


def _b(v: Any) -> int | None:
    return None if v is None else int(bool(v))


def detect_source_changes(expected: list[dict[str, Any]], client: DriveReader) -> list[dict[str, Any]]:
    """Compare planned source preconditions with live metadata. Returns change records (empty = unchanged)."""
    changes = []
    for e in expected:
        try:
            cur = client.get(e["source_id"])
        except PermanentDriveError as ex:
            changes.append({"source_id": e["source_id"], "change": "MISSING_OR_INACCESSIBLE", "detail": str(ex)})
            continue
        except TransientDriveError as ex:
            changes.append({"source_id": e["source_id"], "change": "UNVERIFIED_TRANSIENT", "detail": str(ex)})
            continue
        for k_exp, k_cur in (("name", "name"), ("parent_id", "parent_id"), ("size_bytes", "size_bytes"), ("modified_time", "modified_time"), ("checksum", "checksum")):
            if e.get(k_exp) is not None and cur.get(k_cur) is not None and str(e[k_exp]) != str(cur[k_cur]):
                changes.append({"source_id": e["source_id"], "change": f"{k_exp.upper()}_CHANGED", "detail": f"{e[k_exp]} -> {cur[k_cur]}"})
        if cur.get("trashed"):
            changes.append({"source_id": e["source_id"], "change": "TRASHED", "detail": ""})
    return changes


def connector_listing_coverage(pages_dir: str, excluded_ids: set[str]) -> dict[str, Any]:
    """Per-folder completeness evidence for connector-captured pages.

    A folder counts as COMPLETELY LISTED when it belongs to a query batch whose result set was
    returned without pagination (single page, no next token) or with deterministic ordering
    (orderBy modifiedTime) and was archived page-by-page. Relevance-ordered multi-page results
    (bulk ancestor scan, verify q00–q03) were shown to skip/repeat items and are supplementary only.
    """
    import glob
    import json
    from pathlib import Path

    d = Path(pages_dir)

    def pages(prefix: str) -> list[dict[str, Any]]:
        return [json.loads(Path(p).read_text(encoding="utf-8")) for p in sorted(glob.glob(str(d / f"{prefix}_page_*.json")))]

    complete_folders: dict[str, str] = {}
    vb = json.loads((d / "verify_batches.json").read_text(encoding="utf-8"))["batches"] if (d / "verify_batches.json").exists() else []
    for n, folders in enumerate(vb):
        pg = pages(f"verify_q{n:02d}")
        if len(pg) == 1 and not pg[0].get("nextPageToken"):
            for f in folders:
                complete_folders.setdefault(f, f"verify_q{n:02d}:SINGLE_PAGE")
    for name, prefix_fmt in (("recheck_batches.json", None), ("recheck2_batches.json", "recheck2_q{n:02d}")):
        if not (d / name).exists():
            continue
        groups = json.loads((d / name).read_text(encoding="utf-8"))["folders"]
        for n, folders in enumerate(groups):
            prefix = prefix_fmt.format(n=n) if prefix_fmt else ("recheck_photos" if n == 0 else f"recheck_b{n}")
            pg = pages(prefix)
            if pg and not pg[-1].get("nextPageToken"):
                for f in folders:
                    complete_folders[f] = f"{prefix}:{'ORDERED' if prefix_fmt or n == 0 else 'SINGLE_PAGE'}"
    all_records: dict[str, dict[str, Any]] = {}
    for p in sorted(glob.glob(str(d / "*_page_*.json"))):
        for x in json.loads(Path(p).read_text(encoding="utf-8")).get("files", []):
            all_records[x["id"]] = x
    folder_ids = {i for i, x in all_records.items() if x["mimeType"] == "application/vnd.google-apps.folder" and i not in excluded_ids}
    return {"complete_folders": complete_folders, "all_folder_ids": folder_ids, "records": len(all_records),
            "unverified_folders": sorted(f for f in folder_ids if f not in complete_folders)}
