"""Strict legacy-archive preservation: PRE/POST archive manifests and the ARCHIVE_INTEGRITY comparison.

The archive stage relocates every top-level object of the source root (folders and root files) intact into the
dated legacy archive. Nothing inside the moved trees is renamed, reorganised, deduplicated or modified; object IDs
are preserved because Drive moves keep the ID.

* ``pre_archive_rows``   - expected state, built from the inventory (planning) or a live walk (execution, with
                           API checksums). One row per original object; the excluded folder is ONE opaque row and
                           its descendants are never listed.
* ``walk_rows``          - observed state from a DriveReader walk below given top-level object IDs. Shortcuts are
                           recorded as objects and never followed; opaque (excluded) folders are never listed.
* ``compare``            - ARCHIVE_INTEGRITY = PASS only when every check passes. Anything that cannot be
                           established (missing baseline, missing permission data) is a FAIL.

Relative paths are relative to the source root before the archive move and relative to the dated archive folder
after it, so for a correct intact move they are identical.
"""
from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any, Iterable

from .common import FOLDER_MIME

DATE_FOLDER_REF = "<ARCHIVE_DATE_FOLDER>"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
NATIVE_PREFIX = "application/vnd.google-apps."

PRE_COLUMNS = ["object_id", "object_kind", "name", "mime_type", "parent_id", "relative_path", "depth", "size_bytes", "checksum_md5",
               "checksum_source", "is_native", "is_shortcut", "shortcut_target_id", "is_empty_folder", "child_folders", "child_files",
               "duplicate_group", "top_level_object_id", "carried_by_action", "archive_scope", "expected_parent_id",
               "expected_archive_relative_path", "descendants_inspected"]
POST_COLUMNS = ["object_id", "object_kind", "name", "relative_path", "expected_parent_id", "expected_archive_relative_path", "size_bytes",
                "checksum_md5", "observed_name", "observed_parent_id", "observed_relative_path", "observed_size_bytes", "observed_checksum_md5",
                "observed_child_folders", "observed_child_files", "verification_status", "record_kind"]
CHECKS = ("OBJECT_ID_SET", "NAME", "PARENT_CHILD", "RELATIVE_PATH", "KIND_MIME", "SIZE", "CHECKSUM", "EMPTY_FOLDERS", "CHILD_COUNTS",
          "DUPLICATES_PRESERVED", "NATIVE_AND_SHORTCUT_OBJECTS", "EXCLUDED_FOLDER_OPAQUE", "SOURCE_ROOT_CLEARED", "PERMISSIONS")


def kind_of(mime: str | None, opaque: bool = False) -> str:
    if opaque:
        return "EXCLUDED_FOLDER_OPAQUE"
    if mime == FOLDER_MIME:
        return "FOLDER"
    if mime == SHORTCUT_MIME:
        return "SHORTCUT"
    if (mime or "").startswith(NATIVE_PREFIX):
        return "NATIVE_GOOGLE_OBJECT"
    return "FILE"


def _finish(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Child counts, empty-folder flags and DR-01-style duplicate groups (name+size+parent) - computed, never acted on."""
    kids = Counter((r["parent_id"], r["object_kind"] in ("FOLDER", "EXCLUDED_FOLDER_OPAQUE")) for r in rows)
    dup = Counter((r["expected_parent_id"], r["name"], r["size_bytes"]) for r in rows if r["object_kind"] not in ("FOLDER", "EXCLUDED_FOLDER_OPAQUE"))
    for r in rows:
        if r["object_kind"] == "FOLDER":
            r["child_folders"] = kids.get((r["object_id"], True), 0)
            r["child_files"] = kids.get((r["object_id"], False), 0)
            r["is_empty_folder"] = int(r["child_folders"] == 0 and r["child_files"] == 0)
        else:
            r["child_folders"], r["child_files"], r["is_empty_folder"] = "", "", ""
        k = (r["expected_parent_id"], r["name"], r["size_bytes"])
        r["duplicate_group"] = ("DUP:" + hashlib.sha256(repr(k).encode()).hexdigest()[:12]) if r["object_kind"] not in ("FOLDER", "EXCLUDED_FOLDER_OPAQUE") and dup[k] > 1 else ""
    rows.sort(key=lambda r: (r["relative_path"], r["object_id"]))
    return rows


def pre_archive_rows(files: Iterable[dict[str, Any]], folders: Iterable[dict[str, Any]], excluded: Iterable[dict[str, Any]], root_id: str,
                     moves: dict[str, dict[str, Any]], checksums: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Expected archive content from the inventory.

    ``moves`` maps each top-level object id (direct child of the source root) to {action_id, archive_scope}. Only objects
    under a moved top-level object are listed; objects retained in place are not part of the archive manifest."""
    checksums = checksums or {}
    folders = list(folders)
    fmap = {f["folder_id"]: f for f in folders}
    ex = {e["folder_id"]: e for e in excluded}
    top_cache: dict[str, str | None] = {}

    def top(pid: str | None, oid: str) -> str | None:
        """Top-level ancestor (direct child of the root) of object ``oid`` whose parent is ``pid``."""
        if pid == root_id:
            return oid
        if pid not in top_cache:
            par = fmap.get(pid) or ex.get(pid)
            top_cache[pid] = top(par["parent_id"], pid) if par else None
        return top_cache[pid]

    def rel(pid: str | None, name: str) -> str:
        if pid == root_id:
            return name
        par = fmap.get(pid) or ex.get(pid)
        return f"{rel(par['parent_id'], par['name'])}/{name}" if par else name

    rows: list[dict[str, Any]] = []

    def add(oid: str, name: str, mime: str, pid: str, size: Any = None, md5: str | None = None, md5_src: str = "", native: Any = 0,
            shortcut: Any = 0, target: str | None = None, opaque: bool = False) -> None:
        t = top(pid, oid)
        if t not in moves:
            return
        r = rel(pid, name)
        rows.append({"object_id": oid, "object_kind": kind_of(mime, opaque), "name": name, "mime_type": mime, "parent_id": pid,
                     "relative_path": r, "depth": r.count("/") + 1, "size_bytes": size, "checksum_md5": md5 or "",
                     "checksum_source": md5_src if md5 else ("NOT_APPLICABLE" if mime == FOLDER_MIME or (mime or "").startswith(NATIVE_PREFIX)
                                                             else "NOT_AVAILABLE_FROM_INVENTORY"),
                     "is_native": int(bool(native)), "is_shortcut": int(bool(shortcut)), "shortcut_target_id": target or "",
                     "top_level_object_id": t, "carried_by_action": moves[t]["action_id"], "archive_scope": moves[t]["archive_scope"],
                     "expected_parent_id": DATE_FOLDER_REF if pid == root_id else pid, "expected_archive_relative_path": r,
                     "descendants_inspected": 0 if opaque else 1})

    for f in folders:
        add(f["folder_id"], f["name"], FOLDER_MIME, f["parent_id"])
    for e in ex.values():
        add(e["folder_id"], e["name"], FOLDER_MIME, e["parent_id"], opaque=True)
    for f in files:
        md5 = f.get("checksum") if f.get("checksum_type") == "MD5" else checksums.get(f["file_id"])
        src = "DRIVE_API" if f.get("checksum_type") == "MD5" and f.get("checksum") else ("DR01_CHECKSUM_REGISTER" if md5 else "")
        add(f["file_id"], f["name"], f["mime_type"], f["parent_id"], f.get("size_bytes"), md5, src, f.get("is_native"), f.get("is_shortcut"),
            f.get("shortcut_target_id"))
    return _finish(rows)


def walk_rows(client: Any, top_ids: Iterable[str], opaque_ids: set[str], base_parent: str, base_label: str,
              moves: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Observed state below the given top-level objects (location independent). ``base_parent`` is the folder whose
    children are the top-level objects (source root before the move, dated archive folder after it); it maps to the
    relative-path base and is recorded as ``base_label`` (the root id before the move, DATE_FOLDER_REF after). Opaque folders are recorded but never listed; shortcuts are never followed."""
    rows: list[dict[str, Any]] = []
    moves = moves or {}

    def rec(o: dict[str, Any], rel_path: str, top: str) -> None:
        opaque = o["id"] in opaque_ids
        pid = o["parents"][0] if o.get("parents") else None
        rows.append({"object_id": o["id"], "object_kind": kind_of(o["mime_type"], opaque), "name": o["name"], "mime_type": o["mime_type"],
                     "parent_id": base_label if pid == base_parent else pid, "relative_path": rel_path, "depth": rel_path.count("/") + 1,
                     "size_bytes": o.get("size_bytes"), "checksum_md5": o.get("checksum") if o.get("checksum_type") == "MD5" else "",
                     "checksum_source": "DRIVE_API" if o.get("checksum_type") == "MD5" else "", "is_native": int(bool(o.get("is_native"))),
                     "is_shortcut": int(bool(o.get("is_shortcut"))), "shortcut_target_id": o.get("shortcut_target_id") or "",
                     "top_level_object_id": top, "carried_by_action": (moves.get(top) or {}).get("action_id", ""),
                     "archive_scope": (moves.get(top) or {}).get("archive_scope", ""), "expected_parent_id": DATE_FOLDER_REF if pid == base_parent else pid,
                     "expected_archive_relative_path": rel_path,
                     "descendants_inspected": 0 if opaque else 1, "_parents": list(o.get("parents") or [])})
        if o["mime_type"] != FOLDER_MIME or opaque:
            return
        token = None
        while True:
            kids, token = client.list_children(o["id"], token)
            for k in kids:
                if not k.get("trashed"):
                    rec(k, f"{rel_path}/{k['name']}", top)
            if not token:
                break

    for t in top_ids:
        o = client.get(t)
        rec(o, o["name"], t)
    return _finish(rows)


BASELINE_KEYS = ("object_id", "object_kind", "name", "mime_type", "parent_id", "relative_path", "size_bytes", "top_level_object_id")


def baseline_digest(rows: list[dict[str, Any]]) -> str:
    """SHA-256 over the identity fields of the baseline; bound into the plan hash through the gate actions."""
    canon = "\n".join("\t".join("" if r.get(k) is None else str(r.get(k)) for k in BASELINE_KEYS) for r in sorted(rows, key=lambda r: r["object_id"]))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def baseline_drift(baseline: list[dict[str, Any]], live: list[dict[str, Any]], max_samples: int = 10) -> list[str]:
    """Differences between the approved baseline and a live pre-move walk (identity fields only; the baseline has no md5)."""
    B = {r["object_id"]: r for r in baseline}
    L = {r["object_id"]: r for r in live}
    out = [f"MISSING {k} {B[k]['relative_path']}" for k in sorted(set(B) - set(L))]
    out += [f"NEW {k} {L[k]['relative_path']}" for k in sorted(set(L) - set(B))]
    for k in sorted(set(B) & set(L)):
        for f in ("object_kind", "name", "parent_id", "relative_path", "size_bytes"):
            a, b = B[k].get(f), L[k].get(f)
            if f == "size_bytes" and (a in (None, "") or b in (None, "")):
                continue
            if str(a) != str(b):
                out.append(f"{k} {f}: {a!r} -> {b!r}")
    return out[:max_samples] + ([f"... {len(out) - max_samples} more"] if len(out) > max_samples else [])


def permission_fingerprint(perms: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Order-independent fingerprint of (permission id, role, type); direct (non-inherited) grants fingerprinted
    separately. ``inheritedFrom`` is deliberately ignored: it legitimately names the new ancestor after a move."""
    if perms is None:
        return {"available": False}
    allp = sorted(f"{p.get('id')}|{p.get('role')}|{p.get('type')}" for p in perms)
    direct = sorted(f"{p.get('id')}|{p.get('role')}|{p.get('type')}" for p in perms if p.get("inherited") is False)
    return {"available": True, "principals": len(allp), "roles": dict(sorted(Counter(p.get("role") for p in perms).items())),
            "fingerprint": hashlib.sha256("\n".join(allp).encode()).hexdigest(),
            "direct_fingerprint": hashlib.sha256("\n".join(direct).encode()).hexdigest(), "direct_grants": len(direct),
            "inherited_flag_available": any("inherited" in p for p in perms)}


def compare(pre: list[dict[str, Any]], post: list[dict[str, Any]], date_folder_id: str | None, root_children_after: list[dict[str, Any]] | None,
            original_top_ids: set[str], perm_pre: dict[str, dict[str, Any]] | None, perm_post: dict[str, dict[str, Any]] | None,
            max_samples: int = 25) -> dict[str, Any]:
    """ARCHIVE_INTEGRITY = PASS only if every check passes."""
    res: dict[str, dict[str, Any]] = {c: {"status": "PASS", "compared": 0, "mismatches": 0, "samples": []} for c in CHECKS}

    def bad(check: str, detail: str) -> None:
        res[check]["mismatches"] += 1
        res[check]["status"] = "FAIL"
        if len(res[check]["samples"]) < max_samples:
            res[check]["samples"].append(detail)

    if not pre:
        for c in CHECKS:
            res[c]["status"] = "FAIL"
        res["OBJECT_ID_SET"]["samples"].append("No pre-archive baseline: integrity cannot be established")
        return {"ARCHIVE_INTEGRITY": "FAIL", "checks": res, "pre_objects": 0, "post_objects": len(post)}
    P = {r["object_id"]: r for r in pre}
    Q = {r["object_id"]: r for r in post}
    res["OBJECT_ID_SET"]["compared"] = len(P)
    for oid in sorted(set(P) - set(Q)):
        bad("OBJECT_ID_SET", f"MISSING {oid} {P[oid]['relative_path']}")
    for oid in sorted(set(Q) - set(P)):
        bad("OBJECT_ID_SET", f"UNEXPECTED {oid} {Q[oid]['relative_path']}")
    for oid in sorted(set(P) & set(Q)):
        a, b = P[oid], Q[oid]
        for chk, ka in (("NAME", "name"), ("RELATIVE_PATH", "relative_path")):
            res[chk]["compared"] += 1
            if a[ka] != b[ka]:
                bad(chk, f"{oid}: {a[ka]!r} -> {b[ka]!r}")
        res["PARENT_CHILD"]["compared"] += 1
        want = a["expected_parent_id"]
        got = b["parent_id"]
        if want != got or len(b.get("_parents") or [None]) != 1:
            bad("PARENT_CHILD", f"{oid}: parent {want} -> {got} ({len(b.get('_parents') or [])} parents)")
        res["KIND_MIME"]["compared"] += 1
        if a["object_kind"] != b["object_kind"] or (a["mime_type"] or "") != (b["mime_type"] or ""):
            bad("KIND_MIME", f"{oid}: {a['object_kind']}/{a['mime_type']} -> {b['object_kind']}/{b['mime_type']}")
        if a["size_bytes"] not in (None, "") and b["size_bytes"] not in (None, ""):
            res["SIZE"]["compared"] += 1
            if int(a["size_bytes"]) != int(b["size_bytes"]):
                bad("SIZE", f"{oid}: {a['size_bytes']} -> {b['size_bytes']}")
        if a["checksum_md5"] and b["checksum_md5"]:
            res["CHECKSUM"]["compared"] += 1
            if a["checksum_md5"] != b["checksum_md5"]:
                bad("CHECKSUM", f"{oid}: md5 differs")
        if a["object_kind"] == "FOLDER":
            res["CHILD_COUNTS"]["compared"] += 1
            if (a["child_folders"], a["child_files"]) != (b["child_folders"], b["child_files"]):
                bad("CHILD_COUNTS", f"{oid}: {a['child_folders']}/{a['child_files']} -> {b['child_folders']}/{b['child_files']}")
            if a["is_empty_folder"] == 1:
                res["EMPTY_FOLDERS"]["compared"] += 1
                if b["is_empty_folder"] != 1:
                    bad("EMPTY_FOLDERS", f"{oid} {a['relative_path']} no longer empty")
        if a["object_kind"] in ("NATIVE_GOOGLE_OBJECT", "SHORTCUT"):
            res["NATIVE_AND_SHORTCUT_OBJECTS"]["compared"] += 1
            if a["shortcut_target_id"] != b["shortcut_target_id"]:
                bad("NATIVE_AND_SHORTCUT_OBJECTS", f"{oid}: shortcut target changed")
        if a["object_kind"] == "EXCLUDED_FOLDER_OPAQUE":
            res["EXCLUDED_FOLDER_OPAQUE"]["compared"] += 1
            if b["object_kind"] != "EXCLUDED_FOLDER_OPAQUE" or b["descendants_inspected"] != 0:
                bad("EXCLUDED_FOLDER_OPAQUE", f"{oid}: not preserved as an uninspected object")
    dpre = Counter(r["duplicate_group"] for r in pre if r["duplicate_group"])
    dpost = Counter(r["duplicate_group"] for r in post if r["duplicate_group"])
    res["DUPLICATES_PRESERVED"]["compared"] = sum(dpre.values())
    for g in sorted(set(dpre) | set(dpost)):
        if dpre.get(g) != dpost.get(g):
            bad("DUPLICATES_PRESERVED", f"{g}: {dpre.get(g, 0)} -> {dpost.get(g, 0)}")
    if not any(r["object_kind"] == "EXCLUDED_FOLDER_OPAQUE" for r in pre):
        res["EXCLUDED_FOLDER_OPAQUE"]["status"] = "NOT_APPLICABLE"
    # top-level objects must be under the dated archive folder and gone from the source root
    if root_children_after is None or not date_folder_id:
        bad("SOURCE_ROOT_CLEARED", "source root / dated archive folder not observed")
    else:
        left = [c["id"] for c in root_children_after if c["id"] in original_top_ids]
        res["SOURCE_ROOT_CLEARED"]["compared"] = len(original_top_ids)
        for oid in left:
            bad("SOURCE_ROOT_CLEARED", f"{oid} still directly under the source root")
    # permissions: every moved top-level object must keep its principal set and its direct grants
    if not perm_pre or not perm_post:
        bad("PERMISSIONS", "permission baseline or post-move permissions not captured")
    else:
        for oid, a in sorted(perm_pre.items()):
            b = perm_post.get(oid) or {"available": False}
            res["PERMISSIONS"]["compared"] += 1
            if not a.get("available") or not b.get("available"):
                bad("PERMISSIONS", f"{oid}: permissions not readable")
            elif a["fingerprint"] != b["fingerprint"] or a["direct_fingerprint"] != b["direct_fingerprint"]:
                bad("PERMISSIONS", f"{oid}: principals/roles or direct grants changed ({a['principals']} -> {b['principals']})")
    overall = "PASS" if all(v["status"] in ("PASS", "NOT_APPLICABLE") for v in res.values()) else "FAIL"
    return {"ARCHIVE_INTEGRITY": overall, "checks": res, "pre_objects": len(P), "post_objects": len(Q)}


def post_manifest_rows(pre: list[dict[str, Any]], post: list[dict[str, Any]] | None, record_kind: str) -> list[dict[str, Any]]:
    """POST_ARCHIVE_MANIFEST rows: the expected state with observed values (blank and PENDING_EXECUTION when ``post`` is None)."""
    Q = {r["object_id"]: r for r in post or []}
    out = []
    for a in pre:
        b = Q.get(a["object_id"])
        if post is None:
            st = "PENDING_EXECUTION"
        elif b is None:
            st = "MISSING"
        else:
            same = (a["name"] == b["name"] and a["relative_path"] == b["relative_path"] and a["expected_parent_id"] == b["parent_id"]
                    and (a["size_bytes"] in (None, "") or b["size_bytes"] in (None, "") or int(a["size_bytes"]) == int(b["size_bytes"]))
                    and (not a["checksum_md5"] or not b["checksum_md5"] or a["checksum_md5"] == b["checksum_md5"]))
            st = "MATCH" if same else "MISMATCH"
        out.append({"object_id": a["object_id"], "object_kind": a["object_kind"], "name": a["name"], "relative_path": a["relative_path"],
                    "expected_parent_id": a["expected_parent_id"], "expected_archive_relative_path": a["expected_archive_relative_path"],
                    "size_bytes": a["size_bytes"], "checksum_md5": a["checksum_md5"],
                    "observed_name": b["name"] if b else "", "observed_parent_id": b["parent_id"] if b else "",
                    "observed_relative_path": b["relative_path"] if b else "", "observed_size_bytes": b["size_bytes"] if b else "",
                    "observed_checksum_md5": b["checksum_md5"] if b else "", "observed_child_folders": b["child_folders"] if b else "",
                    "observed_child_files": b["child_files"] if b else "", "verification_status": st, "record_kind": record_kind})
    for oid in sorted(set(Q) - {r["object_id"] for r in pre}):
        b = Q[oid]
        out.append({"object_id": oid, "object_kind": b["object_kind"], "name": "", "relative_path": "", "expected_parent_id": "",
                    "expected_archive_relative_path": "", "size_bytes": "", "checksum_md5": "", "observed_name": b["name"],
                    "observed_parent_id": b["parent_id"], "observed_relative_path": b["relative_path"], "observed_size_bytes": b["size_bytes"],
                    "observed_checksum_md5": b["checksum_md5"], "observed_child_folders": b["child_folders"], "observed_child_files": b["child_files"],
                    "verification_status": "UNEXPECTED", "record_kind": record_kind})
    return out


def strict_archive_problems(plan: dict[str, Any]) -> tuple[list[str], int]:
    """Validator V26. Returns (problems, baseline object count)."""
    probs: list[str] = []
    base = plan.get("archive_baseline") or []
    acts = plan["actions"]
    by_id = {a["action_id"]: a for a in acts}
    tops = {r["top_level_object_id"] for r in base}
    moves = [a for a in acts if a["operation"] == "move_file"]
    if not base:
        probs.append("no archive baseline")
    moved = [a["source_id"] for a in moves]
    if sorted(moved) != sorted(tops):
        probs.append(f"moves {len(moved)} != top-level objects {len(tops)} (every top-level object moves exactly once, nothing else moves)")
    names = {r["object_id"]: r["name"] for r in base}
    for a in moves:
        if a["destination_name"] != names.get(a["source_id"], a["destination_name"]) or (a.get("expected_source") or {}).get("name") != a["destination_name"]:
            probs.append(f"{a['action_id']}: archive move renames the original")
    if len({a["destination_parent_ref"] for a in moves}) > 1:
        probs.append("top-level objects are not all relocated under the same dated archive folder (hierarchy reconstruction)")
    ex = {r["object_id"] for r in base if r["object_kind"] == "EXCLUDED_FOLDER_OPAQUE"}
    if any(a["source_id"] in ex and a["source_id"] not in tops for a in moves):
        probs.append("excluded folder moved separately from its parent tree")
    base_ids = {r["object_id"] for r in base}
    touch = [a for a in acts if a["operation"] in ("create_folder", "create_file") and a.get("source_id") in base_ids]
    if touch:
        probs.append(f"{len(touch)} create actions reference archived originals")
    if any(r["object_id"] in ex for r in base) and any(r["parent_id"] in ex for r in base):
        probs.append("descendants of the excluded folder are listed in the baseline")
    gates = {a.get("gate"): a for a in acts if a["operation"] == "verify_gate"}
    dig = baseline_digest(base) if base else None
    for g in ("PRE_ARCHIVE_SNAPSHOT", "ARCHIVE_INTEGRITY"):
        if g not in gates:
            probs.append(f"gate {g} missing")
        elif gates[g].get("baseline_sha256") != dig:
            probs.append(f"gate {g} not bound to the baseline digest")
    integ = gates.get("ARCHIVE_INTEGRITY")
    if integ and integ.get("on_fail") != "STOP_EXECUTION":
        probs.append("ARCHIVE_INTEGRITY does not stop execution on failure")
    pre = gates.get("PRE_ARCHIVE_SNAPSHOT")
    if pre and any(a["stage"] in ("S1_ARCHIVE_CREATE", "S2_ARCHIVE_MOVE") and a["seq"] < pre["seq"] for a in acts):
        probs.append("archive mutation ordered before the pre-archive snapshot")
    if integ:
        memo: dict[str, bool] = {}

        def reaches(aid: str) -> bool:
            if aid == integ["action_id"]:
                return True
            if aid not in memo:
                memo[aid] = False
                memo[aid] = any(reaches(d) for d in by_id[aid]["dependencies"] if d in by_id)
            return memo[aid]
        ungated = [a["action_id"] for a in acts if a["stage"] in ("S4_FOLDER_CREATE", "S5_REGISTER_CREATE", "S6_COPY") and not reaches(a["action_id"])]
        if ungated:
            probs.append(f"{len(ungated)} active-structure/copy actions not gated by ARCHIVE_INTEGRITY")
    return probs, len(base)
