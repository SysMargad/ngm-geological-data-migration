"""Project area model: WHOLE_AREA or MULTI_AREA (configured in PROJECT_CONFIG.json, never hard-coded).

WHOLE_AREA  – the project has no designated subareas. [AREA_FOLDER] resolves to the approved
              whole-area folder component (e.g. "Whole Area") ONLY where a master template
              requires [AREA_FOLDER]. No artificial AREA_CODE (e.g. "WA") is ever assigned and
              existing entity IDs are never rewritten. Where a template/naming rule requires
              [AREA_CODE] or [AREA_ID] (= PROJECT_CODE-AREA_CODE, master §03), a project-wide
              naming adapter must be APPROVED before such names/paths can resolve.
MULTI_AREA  – approved subarea rows (area_uid, area_code, area_folder, …); per-item area tokens
              resolve only from an explicit AREA_UID hint backed by the approved register.

Master v1.1 §03: "area_folder is EXACT approved component from 0.2 … Approved Whole Area is an
area_scope, not invented work area."
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

AREA_MODES = ("WHOLE_AREA", "MULTI_AREA", "UNRESOLVED_SCOPE")
AREA_TOKENS = ("AREA_FOLDER", "AREA_CODE", "AREA_ID")
# segment patterns removed by an approved OMIT_AREA_CODE adapter (token plus its joining separator)
_OMIT_PATTERNS = (re.compile(r"[-_]\[AREA_CODE\]"), re.compile(r"\[AREA_CODE\][-_]"))


class AreaConfigError(ValueError):
    pass


def _v(obj: Any) -> tuple[Any, str]:
    if obj is None:
        return None, "MISSING"
    if isinstance(obj, dict) and "value" in obj:
        if obj["value"] in (None, ""):
            return None, "MISSING"
        return obj["value"], "APPROVED" if obj.get("approval_status") == "APPROVED" else "CANDIDATE"
    return obj, "APPROVED"


@dataclass
class AreaModel:
    mode: str | None
    mode_basis: str
    has_subareas: bool | None
    whole_area_approved: bool
    whole_area_folder: tuple[Any, str]
    subarea_register_status: str | None
    areas: list[dict[str, Any]]
    adapters: list[dict[str, Any]] = field(default_factory=list)

    # ------------------------------------------------------------------------------------------
    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> "AreaModel":
        am = cfg.get("area_model") or {}
        mode, mode_basis = _v(am.get("area_mode"))
        has_sub, _ = _v(am.get("project_has_subareas"))
        camps = cfg.get("campaigns") or []
        # project-level subareas (PROJECT_LIST contract) or legacy per-campaign area rows
        areas = list(am.get("subareas") or []) or [a for c in camps for a in (c.get("areas") or [])]
        m = cls(mode=mode, mode_basis=mode_basis, has_subareas=has_sub,
                whole_area_approved=bool(am.get("whole_area_approved") if "whole_area_approved" in am else cfg.get("whole_area_approved")),
                whole_area_folder=_v(am.get("whole_area_folder")), subarea_register_status=am.get("subarea_register_status"),
                areas=areas, adapters=list(cfg.get("naming_adapters") or []))
        m.validate()
        return m

    def validate(self) -> None:
        if self.mode is None:
            return  # legacy config without an area model: everything area-dependent stays unresolved
        if self.mode not in AREA_MODES:
            raise AreaConfigError(f"Unknown area_mode {self.mode!r}; expected one of {AREA_MODES}")
        if self.mode == "WHOLE_AREA":
            if self.has_subareas:
                raise AreaConfigError("area_mode WHOLE_AREA contradicts project_has_subareas=true")
            if self.areas:
                raise AreaConfigError("area_mode WHOLE_AREA requires an empty subarea list (campaigns[].areas); "
                                      "do not create artificial subareas")
            if self.subarea_register_status not in (None, "CONFIRMED_EMPTY"):
                raise AreaConfigError("WHOLE_AREA requires subarea_register_status CONFIRMED_EMPTY")
            folder = self.whole_area_folder[0]
            if folder is not None and ("/" in str(folder) or str(folder) != str(folder).strip() or "[" in str(folder)):
                raise AreaConfigError(f"whole_area_folder {folder!r} is not a valid single path component")
        if self.mode == "MULTI_AREA" and self.has_subareas is False:
            raise AreaConfigError("area_mode MULTI_AREA contradicts project_has_subareas=false")
        if self.mode == "MULTI_AREA":
            codes = [str(_v(a.get("area_code"))[0]).casefold() for a in self.areas if _v(a.get("area_code"))[0]]
            folders = [str(_v(a.get("area_folder"))[0]).casefold() for a in self.areas if _v(a.get("area_folder"))[0]]
            if len(codes) != len(set(codes)) or len(folders) != len(set(folders)):
                raise AreaConfigError("MULTI_AREA: duplicate subarea code or folder")

    # ------------------------------------------------------------------------------------------
    @property
    def is_whole_area(self) -> bool:
        return self.mode == "WHOLE_AREA"

    def approved_adapter(self, token: str) -> dict[str, Any] | None:
        for a in self.adapters:
            if a.get("token") == token and a.get("applies_when_area_mode") == self.mode and a.get("approval_status") == "APPROVED":
                return a
        return None

    def pending_adapter(self, token: str) -> dict[str, Any] | None:
        for a in self.adapters:
            if a.get("token") == token and a.get("applies_when_area_mode") == self.mode and a.get("approval_status") != "APPROVED":
                return a
        return None

    def lookup(self, token: str, hints: dict[str, str] | None = None) -> tuple[Any, str, str]:
        """Return (value, basis, note) for an area token. basis ∈ APPROVED/CANDIDATE/MISSING."""
        hints = hints or {}
        if self.mode is None:
            return None, "MISSING", "AREA_MODEL_NOT_CONFIGURED"
        if self.mode == "UNRESOLVED_SCOPE":
            return None, "MISSING", "SPATIAL_SCOPE_UNRESOLVED_DISCOVERY_REQUIRED"
        if self.is_whole_area:
            if token == "AREA_FOLDER":
                v, b = self.whole_area_folder
                if v is None:
                    return None, "MISSING", "WHOLE_AREA_FOLDER_NOT_SET"
                basis = "APPROVED" if (b == "APPROVED" and self.whole_area_approved and self.mode_basis == "APPROVED") else "CANDIDATE"
                return v, basis, "WHOLE_AREA_SCOPE"
            # AREA_CODE / AREA_ID: never invent an area code; needs an approved naming adapter
            if self.approved_adapter(token):
                return None, "ADAPTED", self.approved_adapter(token)["adapter_id"]
            pend = self.pending_adapter(token)
            return None, "MISSING", f"WHOLE_AREA_ADAPTER_PENDING:{pend['adapter_id']}" if pend else "WHOLE_AREA_NO_AREA_CODE"
        # MULTI_AREA
        want = hints.get("AREA_UID")
        if not want:
            return None, "MISSING", "AREA_UID_NOT_ASSIGNED"
        for a in self.areas:
            if a.get("area_uid") == want:
                key = {"AREA_FOLDER": "area_folder", "AREA_CODE": "area_code", "AREA_ID": "area_id"}[token]
                v, b = _v(a.get(key))
                return v, b, f"AREA_UID:{want}"
        return None, "MISSING", f"AREA_UID_UNKNOWN:{want}"

    def adapt_template(self, template: str) -> tuple[str, list[str]]:
        """Apply APPROVED whole-area naming adapters to a template (folder or filename pattern).

        OMIT_AREA_CODE  – drop [AREA_CODE] with its joining separator.
        AREA_ID_TO_PROJECT_CODE – [AREA_ID] (= PROJECT_CODE-AREA_CODE) becomes [PROJECT_CODE].
        Pending adapters change nothing (tokens stay unresolved -> review).
        """
        applied: list[str] = []
        if not self.is_whole_area:
            return template, applied
        out = template
        a = self.approved_adapter("AREA_CODE")
        if a and "[AREA_CODE]" in out:
            for rx in _OMIT_PATTERNS:
                out = rx.sub("", out)
            out = out.replace("[AREA_CODE]", "")
            applied.append(a["adapter_id"])
        b = self.approved_adapter("AREA_ID")
        if b and "[AREA_ID]" in out:
            out = out.replace("[AREA_ID]", "[PROJECT_CODE]")
            applied.append(b["adapter_id"])
        return out, applied

    # ------------------------------------------------------------------------------------------
    def register_rows(self, project_key: str, year: Any) -> list[dict[str, Any]]:
        """Rows for AREA_REGISTER.csv (actual configured scope only; nothing invented)."""
        if self.is_whole_area:
            v, b = self.whole_area_folder
            return [{"area_uid": f"{project_key}::WHOLE_AREA", "area_code": None, "area_name": v, "area_folder": v, "year": year,
                     "kind": "WHOLE_AREA_SCOPE", "status": "APPROVED" if b == "APPROVED" and self.whole_area_approved else "CANDIDATE_NOT_APPROVED",
                     "source_ref": "PROJECT_CONFIG.area_model", "note": "Project-wide spatial scope (master §03); not a geological subarea; no area code assigned."}]
        return [{"area_uid": a.get("area_uid"), "area_code": _v(a.get("area_code"))[0], "area_name": _v(a.get("area_name"))[0],
                 "area_folder": _v(a.get("area_folder"))[0], "year": year, "kind": "SUBAREA",
                 "status": "APPROVED" if _v(a.get("area_folder"))[1] == "APPROVED" else "CANDIDATE_NOT_APPROVED",
                 "source_ref": a.get("source_ref") or a.get("evidence_ref"), "note": a.get("note", "")} for a in self.areas]

    def summary(self) -> dict[str, Any]:
        return {"area_mode": self.mode, "area_mode_basis": self.mode_basis, "project_has_subareas": self.has_subareas,
                "whole_area_approved": self.whole_area_approved, "whole_area_folder": self.whole_area_folder[0],
                "whole_area_folder_basis": self.whole_area_folder[1], "subarea_register_status": self.subarea_register_status,
                "subarea_count": len(self.areas),
                "adapters": [{k: a.get(k) for k in ("adapter_id", "token", "approval_status")} for a in self.adapters]}
