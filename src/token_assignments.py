"""Evidence-backed per-item token assignments and path-component aliases (project configuration).

PROJECT_CONFIG.token_assignments: list of
    {"assignment_id": "TA-...", "token": "DATE",
     "match": {"path_prefix": [...]} | {"path_regex": "..."} | {"file_ids": [...]},   (against relative_path)
     "value": "2026-05-25"  or  "value_template": "{1}-{2}-{3}"  (regex groups of match.path_regex),
     "evidence": "...", "evidence_ref": "...", "approval_status": "PROPOSED" | "APPROVED"}

PROJECT_CONFIG.path_component_aliases: list of
    {"alias_id": "PA-...", "source": "BM 12/01 ", "target": "BM 12-01", "approval_status": ...}

PROJECT_CONFIG.name_overrides: list of
    {"override_id": "NO-...", "file_id": "...", "name": "<portable physical name>", "approval_status": ...}
    Used only when the original file name is not portable (e.g. contains '/'). The original name stays in
    the manifest/metadata; a non-APPROVED override keeps the copy blocked (CANDIDATE_CONFIG_TOKENS).

Only APPROVED entries make a value executable. PROPOSED entries resolve the target path as a candidate
(the copy action stays blocked by CANDIDATE_CONFIG_TOKENS) so the reviewer sees the concrete destination.
Assignments never override a value already supplied by the classification rule.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class _Assignment:
    aid: str
    token: str
    value: str | None
    template: str | None
    prefixes: tuple[str, ...]
    regex: re.Pattern | None
    file_ids: frozenset[str] | None
    approved: bool

    def value_for(self, f: dict[str, Any]) -> str | None:
        rel = f.get("relative_path") or ""
        if self.file_ids is not None and f.get("file_id") not in self.file_ids:
            return None
        if self.prefixes and not any(rel.startswith(p) for p in self.prefixes):
            return None
        m = None
        if self.regex is not None:
            m = self.regex.search(rel)
            if not m:
                return None
        if self.value is not None:
            return self.value
        if self.template and m:
            try:
                return self.template.format(*([m.group(0)] + list(m.groups())))
            except (IndexError, KeyError):
                return None
        return None


class TokenAssignments:
    def __init__(self, cfg: dict[str, Any]):
        self.items: list[_Assignment] = []
        for a in (cfg or {}).get("token_assignments") or []:
            m = a.get("match") or {}
            pp = m.get("path_prefix") or []
            self.items.append(_Assignment(
                aid=a["assignment_id"], token=a["token"], value=a.get("value"), template=a.get("value_template"),
                prefixes=tuple(pp if isinstance(pp, list) else [pp]), regex=re.compile(m["path_regex"]) if m.get("path_regex") else None,
                file_ids=frozenset(m["file_ids"]) if m.get("file_ids") else None, approved=a.get("approval_status") == "APPROVED"))
        self.aliases: dict[str, dict[str, Any]] = {a["source"]: a for a in (cfg or {}).get("path_component_aliases") or []}
        # SUPERSEDED / WITHDRAWN overrides are history only (e.g. replaced by an evidence-backed naming family)
        self.name_overrides: dict[str, dict[str, Any]] = {o["file_id"]: o for o in (cfg or {}).get("name_overrides") or []
                                                          if o.get("approval_status") not in ("SUPERSEDED", "WITHDRAWN")}

    def name_override(self, file_id: str) -> dict[str, Any] | None:
        return self.name_overrides.get(file_id)

    def apply(self, f: dict[str, Any], hints: dict[str, str]) -> tuple[dict[str, str], list[str]]:
        """Return (hints + assigned tokens, ids of the assignments used). First matching assignment per token wins."""
        out = dict(hints)
        used: list[str] = []
        for a in self.items:
            if a.token in out and out[a.token]:
                continue
            v = a.value_for(f)
            if v:
                out[a.token] = v
                if a.approved:
                    out[f"{a.token}__approved"] = "true"
                used.append(a.aid)
        return out, used

    def alias_components(self, comps: list[str]) -> tuple[list[str], list[str]]:
        """Replace unsafe source folder names with their configured alias. Returns (components, pending alias ids)."""
        out, pending = [], []
        for c in comps:
            a = self.aliases.get(c)
            if a:
                out.append(a["target"])
                if a.get("approval_status") != "APPROVED":
                    pending.append(a["alias_id"])
            else:
                out.append(c)
        return out, pending
