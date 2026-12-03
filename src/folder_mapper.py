"""Resolve master folder templates into concrete target paths using project configuration.

Every token value has a basis:
  APPROVED  – value approved by the user in project config (approval_status == APPROVED)
  CANDIDATE – evidence-backed value present in config but NOT approved
  MISSING   – no value; the path cannot be resolved (item stays in review)
A resolved path is *executable* only if every token is APPROVED. Literal placeholders are never
emitted as physical paths.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .area_model import AREA_TOKENS, AreaModel
from .common import collision_key, components_issues, folder_of, path_issues
from .token_assignments import TokenAssignments

TOKEN_RE = re.compile(r"\[([A-Z][A-Z0-9_]*)\]")


def _val(obj: Any) -> tuple[Any, str]:
    """Return (value, basis) for a config value object {value, approval_status} or a plain value."""
    if obj is None:
        return None, "MISSING"
    if isinstance(obj, dict) and "value" in obj:
        if obj["value"] in (None, ""):
            return None, "MISSING"
        return obj["value"], "APPROVED" if obj.get("approval_status") == "APPROVED" else "CANDIDATE"
    return obj, "APPROVED"


@dataclass
class Resolution:
    template: str
    path: str | None
    unresolved: list[str] = field(default_factory=list)
    candidate_tokens: list[str] = field(default_factory=list)
    values: dict[str, Any] = field(default_factory=dict)
    notes: dict[str, str] = field(default_factory=dict)
    adapters: list[str] = field(default_factory=list)

    @property
    def basis(self) -> str:
        if self.unresolved:
            return "UNRESOLVED"
        return "CANDIDATE_CONFIG" if self.candidate_tokens else "APPROVED_CONFIG"

    @property
    def executable(self) -> bool:
        return self.path is not None and not self.unresolved and not self.candidate_tokens


class TokenResolver:
    def __init__(self, config: dict[str, Any]):
        self.cfg = config
        camps = config.get("campaigns") or []
        self.campaign = camps[0] if len(camps) == 1 else None
        self.multi_campaign = len(camps) > 1
        self.area = AreaModel.from_config(config)
        self.notes: dict[str, str] = {}

    def lookup(self, token: str, hints: dict[str, str] | None = None) -> tuple[Any, str]:
        hints = hints or {}
        c = self.cfg
        if token == "PROJECT_KEY":
            return _val(c.get("project_key"))
        if token == "PROJECT_ABBR":
            return _val(c.get("project_abbr"))
        if token in ("YEAR", "PROJECT_CODE"):
            camp = self.campaign
            if self.multi_campaign:
                # multi-campaign project: the campaign must come from explicit per-item evidence (YEAR hint)
                want = hints.get("YEAR")
                camp = next((c for c in self.cfg.get("campaigns") or [] if str(_val(c.get("year"))[0]) == str(want)), None) if want else None
            if camp is None:
                return None, "MISSING"
            return _val(camp.get("year" if token == "YEAR" else "project_code"))
        if token in ("LAB_FOLDER", "LAB_CODE"):
            want = hints.get("LAB_FOLDER") or hints.get("LAB_CODE")
            if not want:
                return None, "MISSING"  # never infer the laboratory from a single configured lab
            for lab in c.get("laboratories") or []:
                code, _ = _val(lab.get("lab_code"))
                if code == want:
                    v, b = _val(lab.get("lab_folder" if token == "LAB_FOLDER" else "lab_code"))
                    return (v, b) if v is not None else (None, "MISSING")
            return None, "MISSING"
        if token in AREA_TOKENS:
            v, basis, note = self.area.lookup(token, hints)
            self.notes[token] = note
            return (v, basis) if basis in ("APPROVED", "CANDIDATE") else (None, "MISSING")
        # entity / event tokens resolve only from explicit per-item hints backed by approved registers
        if token in hints and hints[token]:
            return hints[token], "APPROVED" if hints.get(f"{token}__approved") == "true" else "CANDIDATE"
        return None, "MISSING"

    def resolve(self, template: str | None, hints: dict[str, str] | None = None) -> Resolution:
        if not template:
            return Resolution(template or "", None, unresolved=["NO_TEMPLATE"])
        adapted, applied = self.area.adapt_template(template)
        res = Resolution(template, None, adapters=applied)
        out = adapted
        for tok in dict.fromkeys(TOKEN_RE.findall(adapted)):
            self.notes.pop(tok, None)
            v, basis = self.lookup(tok, hints)
            if tok in self.notes:
                res.notes[tok] = self.notes[tok]
            if basis == "MISSING":
                res.unresolved.append(tok)
                continue
            res.values[tok] = v
            if basis == "CANDIDATE":
                res.candidate_tokens.append(tok)
            out = out.replace(f"[{tok}]", str(v))
        res.path = None if res.unresolved else out
        return res


class FolderMapper:
    """Builds full target paths (exploration root + GDA root + resolved template + preserved subpath)."""

    def __init__(self, resolver: TokenResolver, exploration_root_label: str, gda_root: str, manifest_paths: set[str]):
        self.resolver = resolver
        self.root = exploration_root_label
        self.gda = gda_root
        self.manifest = manifest_paths
        self.ta = TokenAssignments(resolver.cfg)

    def in_manifest(self, template: str) -> bool:
        return template in self.manifest

    def full(self, gda_relative: str) -> str:
        return f"{self.root}/{self.gda}/{gda_relative}" if gda_relative else f"{self.root}/{self.gda}"

    def target_for(self, classification: dict[str, Any], file_row: dict[str, Any], hints: dict[str, str] | None = None) -> dict[str, Any]:
        tmpl = classification.get("target_folder_template")
        out: dict[str, Any] = {"template": tmpl, "in_manifest": bool(tmpl) and self.in_manifest(tmpl)}
        if not tmpl:
            out.update(path=None, basis="NO_TARGET", unresolved=[], candidate_tokens=[], executable=False, subpath="", path_issues=[],
                       path_warnings=[], token_notes={}, adapters=[], token_values={}, resolved_template=None, candidate_path_preview=None,
                       subpath_components=[])
            return out
        r = self.resolver.resolve(tmpl, hints)
        sub_comps, alias_pending = self.ta.alias_components(self._subpath_components(classification.get("preserve_subpath_from"), file_row))
        sub = "/".join(sub_comps)
        path = None
        hard: list[str] = []
        soft: list[str] = []
        if r.path is not None:
            path = self.full(r.path + (f"/{sub}" if sub else ""))
            # portability is judged on the GDA-relative path built from explicit components (master §04A)
            gda_comps = [self.gda] + r.path.split("/") + sub_comps
            hard, soft = components_issues(gda_comps)
        cand = list(r.candidate_tokens) + [f"PATH_ALIAS:{a}" for a in alias_pending]
        out.update(path=path, basis="CANDIDATE_CONFIG" if (cand and not r.unresolved) else r.basis, unresolved=r.unresolved,
                   candidate_tokens=cand, token_notes=r.notes, adapters=r.adapters, token_values=r.values,
                   executable=r.executable and not alias_pending and out["in_manifest"] and not hard, subpath=sub, subpath_components=sub_comps,
                   resolved_template=r.path, candidate_path_preview=self.full(tmpl + (f"/{sub}" if sub else "")),
                   path_issues=hard, path_warnings=soft)
        return out

    @staticmethod
    def _subpath_components(pref: str | None, file_row: dict[str, Any]) -> list[str]:
        """Folder components below `pref`, matched component-by-component (Drive names may contain '/')."""
        if not pref:
            return []
        pref = pref.rstrip("/")
        comps = file_row.get("folder_components")
        if comps is None:
            folder_rel = folder_of(file_row)
            if folder_rel == pref or not folder_rel.startswith(pref + "/"):
                return []
            return folder_rel[len(pref) + 1:].split("/")
        acc = ""
        for i, c in enumerate(comps):
            acc = c if i == 0 else f"{acc}/{c}"
            if acc == pref:
                return list(comps[i + 1:])
            if not pref.startswith(acc + "/"):
                return []
        return []


def destination_key(folder_path: str, name: str) -> str:
    return collision_key(f"{folder_path}/{name}")
