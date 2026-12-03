"""Duplicate candidate detection.

Evidence levels are kept separate and filename+size is NEVER treated as proof:
  SAME_DRIVE_ID              – same object reached twice (multi-parent) – not a duplicate
  CHECKSUM_MATCH             – identical available checksum (strong, still not provenance-equal)
  NAME_SIZE_MATCH_UNVERIFIED – same normalised name and byte size, no checksum available
  SAME_NAME_DIFFERENT_SIZE   – name collision with different bytes (version/conflict, not duplicate)
Originals are always retained in the archive; no automatic deletion or deduplication.
Identical sidecars in different bundles are flagged DIFFERENT_BUNDLE_CONTEXT (do not deduplicate).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .common import collision_key, stable_id


def detect_duplicates(files: list[dict[str, Any]], file_bundle: dict[str, str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_ck: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    by_ns: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in files:
        if f.get("is_shortcut") or f.get("is_native"):
            continue
        if f.get("checksum"):
            by_ck[(f["checksum_type"], f["checksum"])].append(f)
        if f.get("size_bytes"):
            by_ns[(collision_key(f["name"]), int(f["size_bytes"]))].append(f)
        by_name[collision_key(f["name"])].append(f)

    def emit(group: list[dict[str, Any]], basis: str, status: str) -> None:
        gid = stable_id("DUP", basis, *sorted(g["file_id"] for g in group))
        bundles = {file_bundle.get(g["file_id"]) for g in group}
        ctx = "DIFFERENT_BUNDLE_CONTEXT_DO_NOT_DEDUPLICATE" if len(bundles - {None}) > 1 else ""
        for g in group:
            rows.append({"group_id": gid, "file_id": g["file_id"], "match_basis": basis, "verification_status": status,
                         "same_bundle_context": 0 if ctx else 1, "recommendation":
                         "RETAIN_ALL_ORIGINALS_IN_ARCHIVE; " + (ctx or "authoritative active copy requires approval"),
                         "name": g["name"], "size_bytes": g.get("size_bytes"), "relative_path": g["relative_path"]})

    seen: set[frozenset[str]] = set()
    for (_, _), grp in by_ck.items():
        if len(grp) > 1:
            emit(grp, "CHECKSUM_MATCH", "CHECKSUM_VERIFIED_PROVENANCE_UNVERIFIED")
            seen.add(frozenset(g["file_id"] for g in grp))
    for (_, _), grp in by_ns.items():
        if len(grp) > 1 and frozenset(g["file_id"] for g in grp) not in seen:
            emit(grp, "NAME_SIZE_MATCH", "UNVERIFIED_NO_CHECKSUM")
    for _, grp in by_name.items():
        sizes = {g.get("size_bytes") for g in grp}
        if len(grp) > 1 and len(sizes) > 1:
            emit(grp, "SAME_NAME_DIFFERENT_SIZE", "NOT_DUPLICATE_VERSION_OR_CONFLICT")
    return rows


def duplicate_status_by_file(rows: list[dict[str, Any]]) -> dict[str, str]:
    rank = {"CHECKSUM_MATCH": 3, "NAME_SIZE_MATCH": 2, "SAME_NAME_DIFFERENT_SIZE": 1}
    out: dict[str, tuple[int, str]] = {}
    for r in rows:
        v = (rank[r["match_basis"]], f"{r['match_basis']}:{r['group_id']}")
        if r["file_id"] not in out or v > out[r["file_id"]]:
            out[r["file_id"]] = v
    return {k: v[1] for k, v in out.items()}
