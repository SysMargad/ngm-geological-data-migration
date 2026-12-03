"""AI-assisted / human review queue export and controlled decision import.

* Only items deterministic rules could not classify (no rule / fallback / conflict) go to the AI
  review queue, grouped into batches by source folder - never one LLM call per file.
* AI output is stored as AI_PROPOSED_NOT_APPROVED in ai_decisions; it NEVER changes the plan.
* Only decisions carrying review_status=APPROVED, approved_by and approval_ref become tier-4
  DECISION-* rules (file_id_in condition). Validation rejects unknown files, templates outside the
  master manifest and invalid actions. Untrusted text is never executed or interpreted as code.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .common import read_csv, stable_id, utc_now
from .database import Database

VALID_ACTIONS = {"COPY_RENAME", "COPY_KEEP_ORIGINAL", "COPY_BUNDLE", "REFERENCE_ONLY", "ARCHIVE_ONLY", "EXCLUDE", "NEEDS_REVIEW"}
QUEUE_METHODS = {"HUMAN_REVIEW_REQUIRED", "NO_RULE", "CONFLICT"}
DECISION_COLUMNS = ["decision_id", "file_id", "batch_id", "candidate_domain", "proposed_action", "proposed_destination", "proposed_filename",
                    "evidence_ref", "master_rule", "missing_information", "confidence", "review_status", "required_human_decision",
                    "approved_by", "approval_ref"]


def review_queue(plan_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    q = [r for r in plan_rows if r["classification_method"] in QUEUE_METHODS]
    batches: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in q:  # batch by parent folder ID (Drive names may contain '/', so never split paths)
        batches[r["source_parent_id"]].append(r)

    def folder_label(r: dict[str, Any]) -> str:
        rel, name = r["relative_path"], r["original_filename"]
        return rel[: -len(name) - 1] if rel.endswith("/" + name) else ""
    out = []
    for n, (_, rows) in enumerate(sorted(batches.items(), key=lambda kv: folder_label(kv[1][0])), 1):
        folder = folder_label(rows[0])
        for r in rows:
            out.append({"batch_id": f"AIQ-{n:03d}", "batch_folder": folder, "file_id": r["source_file_id"], "original_path": r["original_path"],
                        "original_filename": r["original_filename"], "mime_type": r["source_mime_type"], "size_bytes": r["source_size_bytes"],
                        "classification_method": r["classification_method"], "rule_id": r["classification_rule_id"], "reason": r["reason"],
                        "source_file_url": r["source_file_url"]})
    return out


def validate_decision(d: dict[str, Any], file_ids: set[str], manifest: set[str]) -> list[str]:
    errs = []
    if d.get("file_id") not in file_ids:
        errs.append("UNKNOWN_FILE_ID")
    if (d.get("proposed_action") or "NEEDS_REVIEW") not in VALID_ACTIONS:
        errs.append("INVALID_ACTION")
    dest = (d.get("proposed_destination") or "").strip()
    if dest and dest not in manifest:
        errs.append("DESTINATION_NOT_IN_MASTER_MANIFEST")
    if (d.get("proposed_action") or "").startswith("COPY") and not dest:
        errs.append("COPY_WITHOUT_DESTINATION")
    if d.get("review_status") == "APPROVED" and not (d.get("approved_by") and d.get("approval_ref")):
        errs.append("APPROVAL_WITHOUT_APPROVER_OR_REFERENCE")
    return errs


def import_decisions(db: Database, rows: list[dict[str, Any]], manifest: set[str], source: str) -> dict[str, Any]:
    file_ids = {r["file_id"] for r in db.query("SELECT file_id FROM source_files")}
    ok, rejected = [], []
    for d in rows:
        errs = validate_decision(d, file_ids, manifest)
        if errs:
            rejected.append({**d, "errors": ";".join(errs)})
            continue
        status = d.get("review_status") or "AI_PROPOSED_NOT_APPROVED"
        if status not in ("APPROVED", "REJECTED", "AI_PROPOSED_NOT_APPROVED", "HUMAN_PROPOSED_NOT_APPROVED"):
            status = "AI_PROPOSED_NOT_APPROVED"
        ok.append({"decision_id": d.get("decision_id") or stable_id("AID", d["file_id"], d.get("proposed_destination"), d.get("proposed_action")),
                   "file_id": d["file_id"], "batch_id": d.get("batch_id"), "candidate_domain": d.get("candidate_domain"),
                   "proposed_destination": (d.get("proposed_destination") or "") + ("|" + d["proposed_action"] if d.get("proposed_action") else ""),
                   "proposed_filename": d.get("proposed_filename"), "evidence_ref": d.get("evidence_ref"), "master_rule": d.get("master_rule"),
                   "missing_information": d.get("missing_information"), "confidence": d.get("confidence"), "review_status": status,
                   "required_human_decision": d.get("required_human_decision"), "approved_by": d.get("approved_by") if status == "APPROVED" else None,
                   "approval_ref": d.get("approval_ref") if status == "APPROVED" else None, "imported_at": utc_now()})
    db.upsert_many("ai_decisions", ok, ["decision_id"])
    return {"imported": len(ok), "rejected": rejected, "approved": sum(1 for o in ok if o["review_status"] == "APPROVED"), "source": source}


def import_decisions_csv(db: Database, path: Path, manifest: set[str]) -> dict[str, Any]:
    return import_decisions(db, read_csv(path), manifest, str(path))


def decision_rules(db: Database) -> list[dict[str, Any]]:
    """Tier-4 file-specific rules from APPROVED decisions only."""
    rules = []
    for d in db.query("SELECT * FROM ai_decisions WHERE review_status='APPROVED' AND approved_by IS NOT NULL AND approval_ref IS NOT NULL"):
        dest, _, action = (d["proposed_destination"] or "").partition("|")
        rules.append({"rule_id": f"DECISION-{d['decision_id']}", "version": "1.0", "tier": 4, "priority": 1, "domain": d["candidate_domain"],
                      "description": f"Approved review decision {d['decision_id']}", "conditions": {"file_id_in": [d["file_id"]]},
                      "target": {"lifecycle": None, "folder_template": dest or None, "preserve_subpath_from": None, "naming_rule_id": d["master_rule"],
                                 "catalog_id": None, "source_profile": None, "token_hints": {}},
                      "action": action or ("COPY_KEEP_ORIGINAL" if dest else "NEEDS_REVIEW"), "approval_status": "APPROVED",
                      "source_reference": d["approval_ref"], "review_reason": None})
    return rules


def ai_decision_rows(db: Database) -> list[dict[str, Any]]:
    return db.query("SELECT * FROM ai_decisions ORDER BY decision_id")
