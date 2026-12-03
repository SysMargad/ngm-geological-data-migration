"""Deterministic JSON rule engine.

Precedence: lower tier wins (1 safety … 8 human review); within a tier lower priority number wins.
If the two best matching rules share tier AND priority but disagree on outcome, the item becomes a
CONFLICT -> NEEDS_REVIEW (never chosen arbitrarily). Approved AI/human decisions are injected as
tier-4 file-specific rules. Regexes are compiled once.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .common import read_json, utc_now

VALID_ACTIONS = {"COPY_RENAME", "COPY_KEEP_ORIGINAL", "COPY_BUNDLE", "REFERENCE_ONLY", "ARCHIVE_ONLY", "EXCLUDE", "NEEDS_REVIEW"}


@dataclass
class CompiledRule:
    raw: dict[str, Any]
    path_prefix: tuple[str, ...]
    path_regex: re.Pattern | None
    name_regex: re.Pattern | None
    ext_in: frozenset[str] | None
    mime_in_any: frozenset[str] | None
    file_ids: frozenset[str] | None

    @property
    def id(self) -> str:
        return self.raw["rule_id"]

    @property
    def key(self) -> tuple[int, int]:
        return (int(self.raw["tier"]), int(self.raw["priority"]))

    def outcome(self) -> tuple[Any, ...]:
        t = self.raw.get("target") or {}
        return (self.raw["action"], t.get("folder_template"), t.get("preserve_subpath_from"))

    def matches(self, f: dict[str, Any]) -> bool:
        c = self.raw.get("conditions") or {}
        rel = f["relative_path"]
        if self.file_ids is not None and f["file_id"] not in self.file_ids:
            return False
        if self.path_prefix and not any(rel.startswith(p) for p in self.path_prefix):
            return False
        if self.path_regex is not None and not self.path_regex.search(rel):
            return False
        if self.name_regex is not None and not self.name_regex.search(f["name"]):
            return False
        # ext_in and mime_in_any are OR-ed when both are present
        if self.ext_in is not None or self.mime_in_any is not None:
            ok = (self.ext_in is not None and (f.get("extension") or "").lower() in self.ext_in) or \
                 (self.mime_in_any is not None and f.get("mime_type") in self.mime_in_any)
            if not ok:
                return False
        if "is_shortcut" in c and bool(f.get("is_shortcut")) != bool(c["is_shortcut"]):
            return False
        if "is_native" in c and bool(f.get("is_native")) != bool(c["is_native"]):
            return False
        if "depth_eq" in c and int(f.get("depth") or rel.count("/") + 1) != int(c["depth_eq"]):
            return False
        if "mime_prefix" in c and not any((f.get("mime_type") or "").startswith(p) for p in c["mime_prefix"]):
            return False
        return True


def compile_rule(r: dict[str, Any]) -> CompiledRule:
    if r.get("action") not in VALID_ACTIONS:
        raise ValueError(f"Rule {r.get('rule_id')}: invalid action {r.get('action')}")
    for k in ("rule_id", "version", "tier", "priority", "conditions", "action", "approval_status"):
        if k not in r:
            raise ValueError(f"Rule {r.get('rule_id')}: missing {k}")
    c = r.get("conditions") or {}
    pp = c.get("path_prefix") or []
    return CompiledRule(
        raw=r, path_prefix=tuple(pp if isinstance(pp, list) else [pp]),
        path_regex=re.compile(c["path_regex"]) if c.get("path_regex") else None,
        name_regex=re.compile(c["name_regex"]) if c.get("name_regex") else None,
        ext_in=frozenset(e.lower() for e in c["ext_in"]) if c.get("ext_in") else None,
        mime_in_any=frozenset(c["mime_in_any"]) if c.get("mime_in_any") else None,
        file_ids=frozenset(c["file_id_in"]) if c.get("file_id_in") else None,
    )


class ClassificationEngine:
    def __init__(self, rules: list[dict[str, Any]]):
        ids = [r["rule_id"] for r in rules]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            raise ValueError(f"Duplicate rule ids: {sorted(dup)}")
        self.rules = sorted((compile_rule(r) for r in rules), key=lambda cr: cr.key)

    @classmethod
    def from_files(cls, *paths: Path, decision_rules: list[dict[str, Any]] | None = None) -> "ClassificationEngine":
        rules: list[dict[str, Any]] = []
        for p in paths:
            if p and Path(p).exists():
                rules.extend(read_json(p)["rules"])
        rules.extend(decision_rules or [])
        return cls(rules)

    def classify(self, f: dict[str, Any]) -> dict[str, Any]:
        matched = [r for r in self.rules if r.matches(f)]
        if not matched:
            return self._result(f, None, "NO_RULE", [], "No rule matched (no fallback configured).")
        best = matched[0]
        ties = [r for r in matched if r.key == best.key and r.outcome() != best.outcome()]
        if ties:
            return self._result(f, best, "CONFLICT", [best.id] + [t.id for t in ties],
                                "Conflicting rules at equal precedence: " + ", ".join([best.id] + [t.id for t in ties]))
        method = {7: "AI_ASSISTED_APPROVED", 8: "HUMAN_REVIEW_REQUIRED"}.get(best.key[0], "DETERMINISTIC_RULE")
        if best.raw["rule_id"].startswith("DECISION-"):
            method = "APPROVED_DECISION"
        return self._result(f, best, method, [r.id for r in matched[1:4]], best.raw.get("review_reason"))

    @staticmethod
    def _result(f: dict[str, Any], r: CompiledRule | None, method: str, others: list[str], reason: str | None) -> dict[str, Any]:
        t = (r.raw.get("target") or {}) if r else {}
        action = "NEEDS_REVIEW" if method in ("CONFLICT", "NO_RULE") or r is None else r.raw["action"]
        status = r.raw.get("approval_status") if r else None
        if status == "APPROVED" and r.raw.get("approved_file_ids") is not None and f["file_id"] not in r.raw["approved_file_ids"]:
            status = "APPROVED_SCOPE_EXCLUDES_FILE"          # an approval limited to named files never extends to other matches
        return {
            "file_id": f["file_id"], "rule_id": r.id if r else None, "method": method, "tier": r.key[0] if r else None,
            "target_domain": r.raw.get("domain") if r else None, "target_lifecycle": t.get("lifecycle"),
            "target_folder_template": t.get("folder_template"), "preserve_subpath_from": t.get("preserve_subpath_from"),
            "naming_rule_id": t.get("naming_rule_id"), "token_hints": dict(t.get("token_hints") or {}), "catalog_id": t.get("catalog_id"), "source_profile": t.get("source_profile"),
            "proposed_action": action, "rule_approval_status": status,
            "required_entities": (r.raw.get("required_entities") if r else []) or [],
            "confidence": "RULE_MATCH" if method == "DETERMINISTIC_RULE" else method,
            "conflict_rule_ids": ",".join(others) if method == "CONFLICT" else "", "shadowed_rule_ids": ",".join(others) if method != "CONFLICT" else "",
            "evidence_ref": f"rule:{r.id}" if r else "", "review_reason": reason or "", "classified_at": utc_now(),
        }

    def coverage(self, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        for res in results:
            counts[res["rule_id"] or "NONE"] = counts.get(res["rule_id"] or "NONE", 0) + 1
        rows = []
        for r in self.rules:
            t = r.raw.get("target") or {}
            rows.append({"rule_id": r.id, "tier": r.key[0], "priority": r.key[1], "domain": r.raw.get("domain"), "action": r.raw["action"],
                         "folder_template": t.get("folder_template") or "", "approval_status": r.raw.get("approval_status"),
                         "files_matched_as_winner": counts.get(r.id, 0), "description": r.raw.get("description", "")})
        return rows
