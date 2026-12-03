"""EDMS governance layer of the master standard (GDA v1.2+).

Parses the governance sections that GDA_v1.2 added to the master into a machine-readable dict:
Z1–Z10 principles (02A), lifecycle classes, roles, permission codes, controlled statuses, gates,
transfer methods and U-rules (10A), EDMS acceptance tests E01–E16 (12A), the PROJECT_LIST
adapter (03A), seed interfaces (14.2) and open policy decisions (14.3).

Nothing is invented. A section that is absent (e.g. a v1.1 master) yields empty lists and
`present = False`. Every interface and decision keeps the status written in the master
(PROPOSED / OPEN); the parser never promotes a status.
"""
from __future__ import annotations

import json
import re
from typing import Any

LIFECYCLE_CLASSES = ("RAW", "WORK", "VALID", "ARCH", "CONTROL", "EXTERNAL_REFERENCE")
TRANSFER_METHODS = ("LINK", "SNAPSHOT", "PROMOTE", "REQUEST")


def _rows(lines: list[str], start_rx: str, stop_rx: str, ncols: int | None = None, first: str | None = None) -> list[list[str]]:
    """Pipe-table rows after the first line matching start_rx, up to the first line matching stop_rx."""
    out: list[list[str]] = []
    on = False
    srx, erx = re.compile(start_rx), re.compile(stop_rx)
    for ln in lines:
        if not on:
            if srx.search(ln):
                on = True
            continue
        if erx.search(ln):
            break
        if " | " not in ln:
            continue
        cells = [c.strip() for c in ln.split(" | ")]
        if first and not re.match(first, cells[0]):
            continue
        if ncols and len(cells) != ncols:
            continue
        out.append(cells)
    return out


def _section(lines: list[str], head_rx: str, end_rx: str) -> list[str]:
    s = next((i for i, ln in enumerate(lines) if re.match(head_rx, ln)), None)
    if s is None:
        return []
    e = next((i for i in range(s + 1, len(lines)) if re.match(end_rx, lines[i])), len(lines))
    return lines[s:e]


def parse_governance(lines: list[str], version: str) -> dict[str, Any]:
    annex = next((i for i, ln in enumerate(lines) if ln.startswith("ANNEX A — ")), len(lines))
    body = lines[:annex]
    tail = lines[annex:]
    s14_at = next((i for i, ln in enumerate(tail) if re.match(r"^14\. EDMS DOCUMENTATION", ln)), None)
    s14 = tail[s14_at:] if s14_at is not None else []
    g: dict[str, Any] = {"master_version": version, "present": False, "source_sections": []}

    s02a = _section(body, r"^02A\. ", r"^03\. ")
    if s02a:
        g["present"] = True
        g["source_sections"].append("02A")
        g["principles"] = [{"principle_id": r[0], "name": r[1], "requirement": r[2]} for r in _rows(s02a, r"^№ \| ", r"^Implementation:", 3, r"^Z\d+$")]
        impl = {}
        for ln in s02a:
            m = re.match(r"^(Z\d+): (.+)$", ln)
            if m:
                impl[m.group(1)] = m.group(2).strip()
        for p in g["principles"]:
            p["implementation_rule"] = impl.get(p["principle_id"])
        lc = " ".join(ln.strip() for ln in s02a)
        m = re.search(r"Lifecycle: (.+?) HOLD is disposition, not lifecycle\.", lc)
        g["lifecycle_text"] = m.group(1) if m else None
        g["lifecycle_classes"] = [c for c in LIFECYCLE_CLASSES if g["lifecycle_text"] and re.search(rf"\b{c}\b", g["lifecycle_text"])]
        g["hold_is_disposition"] = "HOLD is disposition, not lifecycle" in lc
        g["roles"] = [{"role_code": r[0], "role": r[1], "responsibility": r[2], "readme_role": r[3]}
                      for r in _rows(s02a, r"^Roles \(", r"^Permission codes", 4, r"^[A-Z0-9 /]{2,9}$")]
        g["permission_codes"] = [{"code": r[0], "permission": r[1], "definition": r[2]}
                                 for r in _rows(s02a, r"^Permission codes", r"^Controlled gate status", 3, r"^[A-Z]$")]
        g["statuses"] = [{"status": r[0], "meaning": r[1]} for r in _rows(s02a, r"^Controlled gate status", r"^Keep legacy", 2, r"^[A-Z_ /]+$")
                         if r[0] != "Код"]
        g["gates"] = [{"gate": r[0], "meaning": r[1], "defines": r[2]} for r in _rows(s02a, r"^Gate definitions", r"^Existing G0", 3)
                      if r[0] != "Хаалга"]
        g["physical_state_separate"] = "Keep legacy physical-work state" in lc
        g["no_auto_approved_to_released"] = "do not auto-map APPROVED to RELEASED" in lc

    s03a = _section(body, r"^03A\. ", r"^04\. ")
    if s03a:
        g["source_sections"].append("03A")
        txt = " ".join(ln.strip() for ln in s03a)
        m = re.search(r"PROJECT_LIST\.txt is UTF-8 JSON: (\{.*?\}\]\})\.", txt)
        tpl = None
        if m:
            try:
                tpl = json.loads(m.group(1).replace('" ', '"'))
            except json.JSONDecodeError:
                tpl = None
        g["project_list_template"] = tpl
        g["spatial_scopes"] = [s for s in ("WHOLE_AREA", "MULTI_AREA", "UNRESOLVED_SCOPE") if s in txt]

    s10a = _section(body, r"^10A\. ", r"^11\. ")
    if s10a:
        g["source_sections"].append("10A")
        g["transfer_methods"] = [{"method": r[0], "meaning": r[1], "must_record": r[2]}
                                 for r in _rows(s10a, r"^Арга \| ", r"^№ \| ", 3, r"^(LINK|SNAPSHOT|PROMOTE|REQUEST)$")]
        g["interface_rules"] = [{"rule_id": r[0], "rule": r[1]} for r in _rows(s10a, r"^№ \| ", r"^For LINK", 2, r"^U\d$")]
        g["routing_text"] = " ".join(ln.strip() for ln in s10a if " | " not in ln)

    s11a = _section(body, r"^11A\. ", r"^12\. ")
    if s11a:
        g["source_sections"].append("11A")
        txt = " ".join(ln.strip() for ln in s11a)
        m = re.search(r"Archive manifest before/after: (.+?)\. Verify", txt)
        g["archive_manifest_columns"] = [c.strip() for c in m.group(1).split(",")] if m else []
        m = re.search(r"Required execution artifacts: (.+?)\. These are run snapshots", txt)
        g["required_execution_artifacts"] = [c.strip() for c in m.group(1).split(",")] if m else []
        m = re.search(r"Every action: (.+?)\. Freeze", txt)
        g["action_fields"] = [c.strip() for c in m.group(1).split(",")] if m else []
        g["migration_text"] = txt

    s12a = _section(body, r"^12A\. ", r"^13\. ")
    if s12a:
        g["source_sections"].append("12A")
        g["edms_tests"] = [{"test_id": m.group(1), "text": m.group(2).strip()} for ln in s12a for m in [re.match(r"^(E\d{2}) (.+)$", ln)] if m]

    if s14:
        g["source_sections"].append("14")
        seed = _rows(s14, r"^14\.2 Seed interface register", r"^Trigger and detailed routing", 7, r"^IF-")
        trig = {r[0]: r for r in _rows(s14, r"^Trigger and detailed routing", r"^14\.3 ", 7, r"^IF-")}
        ifs = []
        for r in seed:
            t = trig.get(r[0])
            prod_doc, _, cons_doc = r[6].partition(" / ")
            ifs.append({"interface_id": r[0], "direction": r[1], "object": r[2], "ssot": r[3], "method": r[4], "owners": r[5],
                        "producer_doc_ref": prod_doc.strip(), "consumer_doc_ref": cons_doc.strip(),
                        "object_detail": t[2] if t else None, "trigger_gate": t[5] if t else None, "owner_pair": t[6] if t else None,
                        "status": "PROPOSED", "source_ref": f"{version} §14.2"})
        g["interfaces"] = ifs
        g["open_decisions"] = [{"decision_id": r[0], "issue": r[1], "proposal": r[2], "decider": r[3], "status": "OPEN", "source_ref": f"{version} §14.3"}
                               for r in _rows(s14, r"^14\.3 Open policy decisions", r"^Additional pending decisions", 4, r"^OD-\d{2}$")]
        sd = next((ln for ln in s14 if ln.startswith("SD-01")), None)
        if sd:
            g["open_decisions"].insert(0, {"decision_id": "SD-01", "issue": sd, "proposal": "Keep baseline Field Data Acquisition and annual WORK/VALID path until approved.",
                                           "decider": "PM", "status": "OPEN", "source_ref": f"{version} §14.3", "alias_of": "OD-01"})
        add = " ".join(ln.strip() for ln in s14 if ln.startswith(("Additional pending decisions", "and Year Registers", "No approved path replacement")))
        g["additional_pending"] = add or None
        g["guide_criteria"] = [{"criterion_id": r[0], "criterion": r[1], "level": r[2]}
                               for r in _rows(s14, r"^Guide acceptance criteria", r"^Domain tailoring", 3, r"^(S\d|C\d|U-\d|Q\d)$")]
    return g


def governance_counts(g: dict[str, Any]) -> dict[str, int]:
    keys = ("principles", "roles", "permission_codes", "statuses", "gates", "transfer_methods", "interface_rules", "edms_tests",
            "interfaces", "open_decisions", "guide_criteria", "lifecycle_classes")
    return {k: len(g.get(k) or []) for k in keys}


EXPECTED_V12 = {"principles": 10, "transfer_methods": 4, "interface_rules": 6, "edms_tests": 16, "interfaces": 13, "permission_codes": 8,
                "lifecycle_classes": 6}


def governance_issues(g: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(severity, code, detail) for a master that declares the EDMS layer."""
    if not g.get("present"):
        return [("INFO", "GOVERNANCE_LAYER_ABSENT", f"{g.get('master_version')}: no 02A EDMS section (pre-v1.2 master)")]
    out = []
    c = governance_counts(g)
    for k, n in EXPECTED_V12.items():
        if c.get(k, 0) != n:
            out.append(("ERROR", f"GOVERNANCE_COUNT_{k.upper()}", f"parsed={c.get(k, 0)} expected={n}"))
        else:
            out.append(("INFO", f"GOVERNANCE_OK_{k.upper()}", str(n)))
    bad = [i["interface_id"] for i in g.get("interfaces", []) if i["method"].split(" + ")[0] not in TRANSFER_METHODS]
    if bad:
        out.append(("ERROR", "INTERFACE_METHOD_UNKNOWN", ",".join(bad)))
    return out
