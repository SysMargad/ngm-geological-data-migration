"""EDMS lifecycle classifier (GDA Master v1.2 §02A, §04A.1, §10, §10A, §11A).

Deterministic, evidence-based. For every inventoried file it states the lifecycle class that the
EVIDENCE supports (RAW / WORK / VALID / ARCH / CONTROL / EXTERNAL_REFERENCE, or UNDETERMINED) and
compares it with the lifecycle of the planned target. A mismatch or an undetermined lifecycle never
falls back to a guess: the active copy is held (HOLD is a disposition, not a lifecycle).

Routing rules (first match wins; ids are stable and appear in every plan row):
  LR-01 LIFECYCLE_EVIDENCE package   – the file sits inside a package whose role was read from the
                                       package's own documents (PROJECT evidence register, OBSERVED).
  LR-02 PROCESSING_MARKER_IN_RAW     – target is RAW but the source folder chain carries a processing /
                                       output / release marker and no lifecycle evidence exists:
                                       legacy names never prove lifecycle (v1.2 §02A) -> UNDETERMINED.
  LR-03 VALID_WITHOUT_RELEASE        – target is VALID but no Gate D release evidence -> UNDETERMINED.
  LR-04 CLASSIFICATION_RULE          – lifecycle of the rule-validated target (existing classification).
  LR-05 OUT_OF_GDA_SCOPE             – non-GDA content: EXTERNAL_REFERENCE to the GDA lifecycle model.
  LR-06 ARCHIVE_TARGET               – ARCH (historical evidence, not an active authority).
  LR-07 REFERENCE_ONLY_TARGET_PATH   – target is RAW under a master path that the active master marks as legacy
                                       "evidence/reference only" (configured with its master rule reference): the
                                       lifecycle of the object is not proven -> UNDETERMINED, HOLD, G26 change request.

The module never changes a file, a name or a permission; it only returns a decision record.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

TARGET_LIFECYCLE_MAP = {"RAW": "RAW", "PROCESSING": "WORK", "WORK": "WORK", "VALIDATED": "VALID", "VALID": "VALID", "ARCHIVE": "ARCH",
                        "ARCH": "ARCH", "GOVERNANCE": "CONTROL", "CONTROL": "CONTROL", "NON_GDA_RETAIN_IN_PLACE": "EXTERNAL_REFERENCE"}
PROCESSING_MARKER = re.compile(r"^\s*(\d+[._ ]*)?(processed|processing|output|outputs|final|results?|scripts?|release[ _]?records?|"
                               r"interpretation|validated|deliverables?)\b", re.I)
RULES = {
    "LR-01": "LIFECYCLE_EVIDENCE_PACKAGE", "LR-02": "PROCESSING_MARKER_IN_RAW", "LR-03": "VALID_WITHOUT_RELEASE_EVIDENCE",
    "LR-04": "CLASSIFICATION_RULE_TARGET", "LR-05": "OUT_OF_GDA_SCOPE", "LR-06": "ARCHIVE_TARGET", "LR-07": "REFERENCE_ONLY_TARGET_PATH",
}


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def load_evidence(path: Path | None) -> dict[str, Any]:
    if not path or not Path(path).exists():
        return {"packages": []}
    return json.loads(Path(path).read_text(encoding="utf-8"))


class LifecycleClassifier:
    def __init__(self, evidence: dict[str, Any], governance: dict[str, Any], reference_only_paths: list[dict[str, Any]] | None = None):
        self.packages = [p for p in evidence.get("packages") or [] if p.get("evidence_status") in ("OBSERVED", "APPROVED")]
        self.withdrawn = [p for p in evidence.get("packages") or [] if p.get("evidence_status") not in ("OBSERVED", "APPROVED")]
        self.by_root = {p["root_folder_id"]: p for p in self.packages}
        self.interfaces = {i["interface_id"]: i for i in governance.get("interfaces") or []}
        self.lifecycle_classes = set(governance.get("lifecycle_classes") or [])
        self.reference_only = [x for x in reference_only_paths or [] if x.get("template_prefix")]

    def package_for(self, ancestors: list[str]) -> dict[str, Any] | None:
        """Innermost registered package among the ancestor folder ids (nearest first)."""
        for fid in ancestors:
            p = self.by_root.get(fid)
            if p:
                return p
        return None

    def classify(self, f: dict[str, Any], c: dict[str, Any], ancestors: list[str], folder_components: list[str], scope: str,
                 gda_components: list[str]) -> dict[str, Any]:
        tl_raw = (c.get("target_lifecycle") or "").upper()
        target = TARGET_LIFECYCLE_MAP.get(tl_raw, "UNMAPPED" if tl_raw else "NONE")
        out = {"target_lifecycle_v12": target, "lifecycle_class": None, "lifecycle_rule_id": None, "lifecycle_basis": "",
               "lifecycle_evidence_ref": "", "ssot_home": "", "transfer_method": "", "interface_id": "", "lifecycle_hold": "",
               "lifecycle_package_id": ""}
        pkg = self.package_for(ancestors)
        if pkg:
            iface = pkg.get("interface_id") or ""
            out.update(lifecycle_class=pkg["observed_lifecycle"], lifecycle_rule_id="LR-01", lifecycle_package_id=pkg["package_id"],
                       lifecycle_basis=f"{pkg['role']}: " + pkg.get("lifecycle_basis", ""),
                       lifecycle_evidence_ref=";".join(e["source_file_id"] for e in pkg.get("evidence", [])),
                       ssot_home=pkg.get("authoritative_home_proposed") or "", transfer_method=pkg.get("transfer_method") or "",
                       interface_id=iface)
            # an archive target makes no active copy (the original is preserved as evidence) -> never a lifecycle conflict
            if pkg["observed_lifecycle"] != target and target != "ARCH":
                out["lifecycle_hold"] = (f"LIFECYCLE_MISMATCH:{pkg['package_id']}:evidence={pkg['observed_lifecycle']} target={target}; "
                                         f"authoritative home {pkg.get('authoritative_home_proposed') or 'UNRESOLVED'}"
                                         + (f" ({pkg.get('home_leaf_status')})" if pkg.get("home_leaf_status") else "")
                                         + (f"; interface {iface} {self.interfaces.get(iface, {}).get('status', 'NOT_IN_REGISTER')}" if iface else ""))
            return out
        if scope != "GDA":
            out.update(lifecycle_class="EXTERNAL_REFERENCE", lifecycle_rule_id="LR-05",
                       lifecycle_basis="Outside the GDA lifecycle model (non-GDA domain of the exploration stage)")
            return out
        if target == "ARCH":
            out.update(lifecycle_class="ARCH", lifecycle_rule_id="LR-06", lifecycle_basis="Archive target: historical evidence, never an active authority")
            return out
        if target == "RAW":
            tpl = _nfc(c.get("target_folder_template") or "")
            ref = next((x for x in self.reference_only if tpl == _nfc(x["template_prefix"]) or tpl.startswith(_nfc(x["template_prefix"]) + "/")), None)
            if ref:
                out.update(lifecycle_class="UNDETERMINED", lifecycle_rule_id="LR-07",
                           lifecycle_basis=f"Target RAW under '{ref['template_prefix']}', which {ref.get('master_ref', 'the master')} marks as "
                                           f"{ref.get('master_text', 'evidence/reference only')}; lifecycle of the object not proven",
                           lifecycle_hold=f"TARGET_PATH_REFERENCE_ONLY:{ref.get('master_ref', '')}; authoritative home UNRESOLVED "
                                          f"(no arbitrary target leaf, §10A) -> {ref.get('conflict_ref', 'G26 change request')}")
                return out
            marks = [x for x in gda_components if PROCESSING_MARKER.match(_nfc(x))]
            if marks:
                out.update(lifecycle_class="UNDETERMINED", lifecycle_rule_id="LR-02",
                           lifecycle_basis="Target RAW, source folder chain carries processing/output marker(s) " + "|".join(marks)
                           + "; legacy names never prove lifecycle (v1.2 §02A) and no lifecycle evidence is registered",
                           lifecycle_hold="LIFECYCLE_UNDETERMINED:processing marker in a RAW-bound path; evidence required (Z10)")
                return out
        if target == "VALID":
            out.update(lifecycle_class="UNDETERMINED", lifecycle_rule_id="LR-03",
                       lifecycle_basis="VALID requires Gate D release evidence (RELEASE_RECORD, signed approval); none registered",
                       lifecycle_hold="VALID_WITHOUT_GATE_D_EVIDENCE")
            return out
        out.update(lifecycle_class=target if target in self.lifecycle_classes else "UNDETERMINED", lifecycle_rule_id="LR-04",
                   lifecycle_basis=f"Rule-validated target lifecycle ({c.get('rule_id') or 'no rule'})")
        if out["lifecycle_class"] == "UNDETERMINED":
            out["lifecycle_hold"] = f"TARGET_LIFECYCLE_UNMAPPED:{tl_raw or 'NONE'}"
        return out


def gda_relative_components(folder_components: list[str], gda_name: str) -> list[str]:
    """Folder components below the source GDA folder (empty if not inside it)."""
    for i, x in enumerate(folder_components):
        if _nfc(x.strip()) == _nfc(gda_name.strip()):
            return folder_components[i + 1:]
    return []
