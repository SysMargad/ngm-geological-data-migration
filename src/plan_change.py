"""PLAN_CHANGE_REPORT: previous plan (history snapshot) vs current plan, per source file and in aggregate."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

FIELDS = ("migration_action", "target_folder_path", "proposed_physical_filename", "controlled_logical_filename", "naming_disposition", "review_status")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def compare(old: dict[str, Any], new: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    o = {r["source_file_id"]: r for r in old["plan_rows"]}
    n = {r["source_file_id"]: r for r in new["plan_rows"]}
    detail, kinds = [], Counter()
    trans = Counter()
    for fid in sorted(set(o) | set(n)):
        a, b = o.get(fid), n.get(fid)
        if not a or not b:
            kinds["ADDED" if b else "REMOVED"] += 1
            detail.append({"source_file_id": fid, "relative_path": (b or a)["relative_path"], "change": "ADDED" if b else "REMOVED"})
            continue
        ch = [f for f in FIELDS if (a.get(f) or "") != (b.get(f) or "")]
        if ch:
            for f in ch:
                kinds[f] += 1
            trans[(a["migration_action"], b["migration_action"])] += 1
            d = {"source_file_id": fid, "relative_path": b["relative_path"], "change": ",".join(ch),
                 "naming_category_new": b.get("naming_category", ""), "naming_family_new": b.get("naming_family_id", "")}
            for f in FIELDS:
                d[f"old_{f}"], d[f"new_{f}"] = a.get(f, ""), b.get(f, "")
            detail.append(d)
    def cnt(p: dict[str, Any], key: str) -> dict[str, int]:
        return dict(sorted(Counter(r.get(key, "") for r in p["plan_rows"]).items()))
    summ = {"old": {"plan_version": old["meta"]["plan_version"], "plan_hash": old["meta"]["plan_hash"], "actions": len(old["actions"]),
                    "executable_actions": sum(1 for x in old["actions"] if x["executable"]), "target_folders": len(old["target_folders"]),
                    "migration_action": cnt(old, "migration_action"), "review_status": cnt(old, "review_status"),
                    "naming_disposition": cnt(old, "naming_disposition")},
            "new": {"plan_version": new["meta"]["plan_version"], "plan_hash": new["meta"]["plan_hash"], "actions": len(new["actions"]),
                    "executable_actions": sum(1 for x in new["actions"] if x["executable"]), "target_folders": len(new["target_folders"]),
                    "migration_action": cnt(new, "migration_action"), "review_status": cnt(new, "review_status"),
                    "naming_disposition": cnt(new, "naming_disposition"), "naming_category": cnt(new, "naming_category")},
            "files_changed": sum(1 for d in detail if d["change"] not in ("ADDED", "REMOVED")), "field_changes": dict(kinds),
            "action_transitions": {f"{a} -> {b}": v for (a, b), v in trans.most_common()}}
    return detail, summ


def render(summ: dict[str, Any], old_hashes: dict[str, str], new_hashes: dict[str, str], notes: list[str]) -> str:
    o, n = summ["old"], summ["new"]
    L = ["# PLAN CHANGE REPORT", "", f"Previous plan (kept as history): `{o['plan_version']}`  hash `{o['plan_hash']}`",
         f"Current plan: `{n['plan_version']}`  hash `{n['plan_hash']}`", "", "Both plans are NOT APPROVED. PRODUCTION_EXECUTION = NOT_AUTHORIZED.", "",
         "## Totals", "", "| metric | previous | current |", "|---|---|---|",
         f"| atomic actions | {o['actions']} | {n['actions']} |", f"| executable actions | {o['executable_actions']} | {n['executable_actions']} |",
         f"| target folders | {o['target_folders']} | {n['target_folders']} |"]
    for key in ("migration_action", "review_status", "naming_disposition"):
        for k in sorted(set(o[key]) | set(n[key])):
            L.append(f"| {key}: {k or '(blank)'} | {o[key].get(k, 0)} | {n[key].get(k, 0)} |")
    L += ["", "## Naming categories (current plan)", ""] + [f"- {k or '(none)'}: {v}" for k, v in n["naming_category"].items()]
    L += ["", f"## Per-file changes: {summ['files_changed']} files", ""] + [f"- {k}: {v}" for k, v in summ["field_changes"].items()]
    L += ["", "## Action transitions (previous -> current)", ""] + [f"- {k}: {v}" for k, v in summ["action_transitions"].items()]
    L += ["", "## Why", ""] + [f"- {x}" for x in notes]
    L += ["", "## Artifact hashes (SHA-256)", "", "| artifact | previous | current |", "|---|---|---|"]
    for k in sorted(set(old_hashes) | set(new_hashes)):
        L.append(f"| {k} | {old_hashes.get(k, '—')} | {new_hashes.get(k, '—')} |")
    return "\n".join(L) + "\n"


def file_hashes(base: Path, names: list[str]) -> dict[str, str]:
    return {nm: _sha(base / nm) for nm in names if (base / nm).exists()}


def load(p: Path) -> dict[str, Any]:
    return json.loads(p.read_text(encoding="utf-8"))
