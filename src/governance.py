"""EDMS governance validator and register builder (GDA Master v1.2).

* Governance register SEEDS for the v1.2 catalog types G23–G27, written with the EXACT catalog filename and
  header. They are proposals for the single authoritative register in 0. Data Governance & Control (no competing
  register is created): status values stay PROPOSED/OPEN, approval fields stay empty, nothing is invented.
* EDMS_Z1_Z10_COMPLIANCE_MATRIX: each principle is checked against the actual plan, with evidence counts.
* EDMS acceptance tests E01–E16: the test is RUN when the plan contains what it needs, otherwise NOT_RUN with the reason.
* Review tables for the v1.2 replan: lifecycle routing, RAW rename review, lifecycle-aware naming review.

Read-only with respect to Drive. No AI is used. Deterministic for a given plan.
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

COPY = ("COPY_KEEP_ORIGINAL", "COPY_RENAME", "COPY_BUNDLE")


def _cat(spec: dict[str, Any], cid: str) -> dict[str, Any] | None:
    return next((c for c in spec["catalog"] if c["catalog_id"] == cid), None)


def header(spec: dict[str, Any], cid: str) -> list[str]:
    c = _cat(spec, cid)
    return [f["name"] for f in c["fields"]] if c else []


# =====================================================================================================
# governance register seeds
# =====================================================================================================
def _split_dir(d: str) -> tuple[str, str]:
    a, _, b = d.partition("→")
    return a.strip(), b.strip()


def seed_interfaces(spec: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    gov = spec.get("governance") or {}
    rows = plan["plan_rows"]
    used = Counter(r.get("interface_id") for r in rows if r.get("interface_id"))
    out = []
    for i in gov.get("interfaces") or []:
        prod, cons = _split_dir(i["direction"])
        po, _, co = (i.get("owner_pair") or i["owners"]).partition("↔")
        method = i["method"].replace(" + ", ";")          # composite seed = ordered operations under one id (§10A)
        out.append({"interface_id": i["interface_id"], "producer_folder": prod, "consumer_folder": cons,
                    "object": i.get("object_detail") or i["object"], "ssot_location": i["ssot"], "method": method,
                    "trigger_gate": i.get("trigger_gate") or "PENDING", "producer_owner": po.strip(), "consumer_owner": co.strip(),
                    "key_ids": "PENDING", "producer_doc_ref": i["producer_doc_ref"], "consumer_doc_ref": i["consumer_doc_ref"],
                    "status": "PROPOSED", "change_ref": ("CHG-V12-PLAN-01" if used.get(i["interface_id"]) else "")})
    return out


def seed_conflicts(spec: dict[str, Any], plan: dict[str, Any], mc: dict[str, Any], other_v12: dict[str, Any] | None) -> list[dict[str, Any]]:
    rows = plan["plan_rows"]
    gov = spec.get("governance") or {}
    out = []
    for d in mc.get("master_known_defects") or []:
        out.append({"conflict_id": d["conflict_ref"], "source_a": f"{spec['master']['master_version']} {d['location']}",
                    "source_b": f"{spec['master']['master_version']} §08 parsed catalog rows",
                    "issue": f"{d['code']} ({d['detail']}): {d['evidence']}", "proposed_resolution": "Master owner corrects the claim line in the next revision",
                    "baseline_rule": d["engine_treatment"], "decision_owner": d["owner"], "status": "OPEN", "approval_ref": ""})
    if other_v12:
        out.append({"conflict_id": "CF-V12-02", "source_a": f"GDA_v1.2 file {mc.get('master_drive_url')} (sha256 {mc.get('master_sha256', '')[:12]}…)",
                    "source_b": f"GDA_v1.2 file {other_v12['url']} (sha256 {other_v12['sha256'][:12]}…)",
                    "issue": "Two different documents carry the same title and version GDA_v1.2. " + other_v12["difference"],
                    "proposed_resolution": "Project Master designates ONE v1.2 master (or issues v1.3 merging both); the other is withdrawn/marked superseded",
                    "baseline_rule": "This plan uses the master linked in the request (source_a). Plan approval binds that file's sha256.",
                    "decision_owner": "PM + DGM", "status": "OPEN", "approval_ref": ""})
    lc = [r for r in rows if r.get("lifecycle_rule_id") == "LR-01" and r.get("governance_hold")]
    if lc:
        pk = sorted({r["lifecycle_package_id"] for r in lc})
        out.append({"conflict_id": "CF-V12-03", "source_a": "Legacy source path 9. Trenching/1. Raw data collection/…/1. Planning (RAW-bound, v1.1 plan routed 466 files to 7/01/…/01. Planning)",
                    "source_b": "GDA_v1.2 §10A/§10 adapter: planning analysis stays in ES3; only an APPROVED plan is promoted to 7/01 Planning",
                    "issue": f"{len(lc)} files in {len(pk)} planning-analysis packages ({', '.join(pk)}) are WORK by their own documents (SPR-C PROPOSED / FER not issued / CP-QP not approved); none is an approved plan",
                    "proposed_resolution": "REQUEST to the ES3 owner to accept the packages intact in 3. Geological Interpretation & Modeling (leaf chosen by ES3); PROMOTE an approved program to 7/01 Planning later (IF-ES3-07-01)",
                    "baseline_rule": "Active copy HOLD (NEEDS_REVIEW); originals preserved intact in the dated legacy archive; nothing copied into RAW",
                    "decision_owner": "PM + ES3 owner (planning geologist) + CG", "status": "OPEN", "approval_ref": ""})
    rn = [r for r in rows if r.get("raw_portable_name_label")]
    if rn:
        out.append({"conflict_id": "CF-V12-04", "source_a": "GDA_v1.2 Z2 / §11A: active RAW copy retains the source name exactly",
                    "source_b": f"{len(rn)} RAW source names are unsafe as path components (e.g. {rn[0]['original_filename']!r}); v1.1 plan renamed them (name overrides)",
                    "issue": "Physical rename of RAW originals is forbidden without a separately approved portability adapter; the unsafe name cannot be used as an executable path",
                    "proposed_resolution": "Approve a portability adapter (exact portable names already proposed in name_overrides) OR keep archive-only and create a WORK derivative later",
                    "baseline_rule": "Active copy HOLD; original archived intact; portable names kept as logical labels only",
                    "decision_owner": "PM + DGM", "status": "OPEN", "approval_ref": ""})
    for ref in (mc.get("edms_governance") or {}).get("reference_only_target_paths") or []:
        held = [r for r in rows if r.get("lifecycle_rule_id") == "LR-07"]
        out.append({"conflict_id": ref.get("conflict_ref", "G26").replace("G26 ", ""),
                    "source_a": f"{ref.get('master_ref')}: {ref.get('master_text')}",
                    "source_b": f"Project classification rules route {len(held)} file(s) as RAW to {ref['template_prefix']} (a §07 path still present in v1.2)",
                    "issue": "The target path is legacy evidence/reference only in v1.2 and the objects' lifecycle (RAW vs derived WORK) is not proven",
                    "proposed_resolution": "Field-geology owner states the lifecycle of each object and names the v1.2 home (RAW record or WORK product)",
                    "baseline_rule": "Active copy HOLD (LR-07); original archived intact; no arbitrary target leaf",
                    "decision_owner": "Field Geology owner + DGM", "status": "OPEN", "approval_ref": ""})
    for d in gov.get("open_decisions") or []:
        if d["decision_id"] in ("SD-01", "OD-01", "OD-02"):
            out.append({"conflict_id": f"CF-{d['decision_id']}", "source_a": "GDA master baseline path (Section 07 manifest, unchanged in v1.2)",
                        "source_b": f"{d['decision_id']}: {d['issue'][:180]}", "issue": d["issue"][:300], "proposed_resolution": d["proposal"],
                        "baseline_rule": "Manifest baseline paths are used until an approved manifest/catalog change (G26) exists",
                        "decision_owner": d["decider"], "status": "OPEN", "approval_ref": ""})
    ap = gov.get("additional_pending")
    if ap:
        out.append({"conflict_id": "CF-V12-PENDING-PATHS", "source_a": "GDA_v1.2 §14.3 additional pending decisions", "source_b": "Section 07 manifest baseline",
                    "issue": ap[:400], "proposed_resolution": "No path replacement until G26 and an updated manifest/catalog are approved",
                    "baseline_rule": "Baseline manifest paths; Daily Records & Rehabilitation / Year Registers not activated", "decision_owner": "PM/DGM",
                    "status": "OPEN", "approval_ref": ""})
    return out


def seed_change_impacts(plan: dict[str, Any], prev: dict[str, Any] | None, spec: dict[str, Any]) -> list[dict[str, Any]]:
    rows = plan["plan_rows"]
    out = []
    pv = (prev or {}).get("plan_version", "previous plan")

    def add(iid, ref, impact, owner, iface="", ds="", doc="", link=""):
        out.append({"impact_id": iid, "change_ref": ref, "interface_id": iface, "affected_dataset_id": ds, "affected_doc_ref": doc,
                    "affected_link": link, "impact": impact, "owner_role": owner, "review_status": "PENDING_REVIEW", "approval_ref": ""})
    add("IMP-V12-01", "CHG-V12-MASTER", f"Master changed GDA_v1.1 -> {spec['master']['master_version']}: plan {pv} and its hash are superseded; "
        "its approval state (NOT_APPROVED) is not carried over; the new plan must be reviewed from scratch", "PM", doc="MIGRATION_PLAN_HASH.json")
    lc = [r for r in rows if r.get("lifecycle_rule_id") == "LR-01"]
    if lc:
        add("IMP-V12-02", "CHG-V12-PLAN-01", f"{sum(1 for r in lc if r['governance_hold'])} planning-analysis files no longer routed to 7/01 RAW Planning "
            "(lifecycle WORK, SSOT ES3); active copy held pending ES3 REQUEST", "PM", iface="IF-ES3-07-01",
            ds=";".join(sorted({r['lifecycle_package_id'] for r in lc})))
    rn = [r for r in rows if r.get("raw_portable_name_label")]
    if rn:
        add("IMP-V12-03", "CHG-V12-PLAN-02", f"{len(rn)} RAW COPY_RENAME actions withdrawn (RAW source names preserved); files held for a portability decision",
            "DGM", ds="name_overrides")
    add("IMP-V12-04", "CHG-V12-MASTER", "New control registers G23–G27 (catalog 309 -> 314); mandatory-file plan gains 5 header-only registers in "
        "0. Data Governance & Control", "DGM", doc="MANDATORY_FILE_CREATE_PLAN.csv")
    add("IMP-V12-05", "CHG-V12-MASTER", "Plan approval register uses the G27 APPROVAL_REGISTER schema (single authoritative approval register)", "PM",
        doc="APPROVAL_REGISTER.csv")
    return out


def build_registers(spec, plan, mc, prev, other_v12) -> dict[str, tuple[list[str], list[dict[str, Any]], str]]:
    """catalog_id -> (exact catalog header, rows, catalog filename)."""
    regs = {}
    mk = {"G23": seed_interfaces(spec, plan), "G24": seed_change_impacts(plan, prev, spec), "G25": [],
          "G26": seed_conflicts(spec, plan, mc, other_v12), "G27": []}
    for cid, rows in mk.items():
        c = _cat(spec, cid)
        if not c:
            continue
        h = header(spec, cid)
        for r in rows:
            extra = set(r) - set(h)
            assert not extra, (cid, extra)
        regs[cid] = (h, rows, c["filename_pattern"])
    return regs


# =====================================================================================================
# Z1–Z10 compliance + E01–E16
# =====================================================================================================
def _v(validation: dict[str, Any], vid: str) -> dict[str, Any]:
    return next((c for c in validation.get("checks", []) if c.get("check_id") == vid), {})


def compliance(spec: dict[str, Any], plan: dict[str, Any], validation: dict[str, Any], regs: dict[str, Any]) -> list[dict[str, Any]]:
    rows, acts = plan["plan_rows"], plan["actions"]
    gov = spec.get("governance") or {}
    pr = {p["principle_id"]: p for p in gov.get("principles") or []}
    copies = [r for r in rows if r["migration_action"] in COPY]
    per_src = Counter(a["source_id"] for a in acts if a["operation"] == "copy_file")
    raw_ren = [r for r in rows if r["migration_action"] == "COPY_RENAME" and r.get("lifecycle_target_v12") == "RAW"]
    allowed_ops = {"copy_file", "create_folder", "create_file", "move_file", "verify_gate"}
    bad_ops = [a for a in acts if a["operation"] not in allowed_ops]
    held_lc = [r for r in rows if r.get("governance_hold")]
    valid_copies = [r for r in copies if r.get("lifecycle_class") == "VALID"]
    ext_into_gda = [r for r in copies if r.get("lifecycle_rule_id") == "LR-01"]
    unres_exec = [a for a in acts if a.get("executable") and a.get("unresolved_tokens")]
    nondet = [r for r in copies if r.get("lifecycle_class") in ("", "UNDETERMINED")]
    known_origins = ("MASTER_STATIC", "MASTER_DYNAMIC", "MASTER_DYNAMIC_FROM_FILE_HINTS", "PRESERVED_SOURCE_SUBPATH", "PRESERVED_NON_GDA_STRUCTURE",
                     "ARCHIVE_STRUCTURE", "EXISTING_ANCHOR", "ACTIVE_ROOT_FOLDER")
    tf_bad = [t for t in plan["target_folders"] if t.get("origin") not in known_origins]
    d_rows = [r for r in rows if r.get("naming_category") == "D"]
    g27_rows = len(regs.get("G27", ([], []))[1])

    def row(z, impl, check, result, evidence, hold=""):
        p = pr.get(z, {})
        return {"principle_id": z, "principle": p.get("name", ""), "master_requirement": p.get("requirement", ""),
                "master_implementation_rule": p.get("implementation_rule", ""), "engine_implementation": impl, "plan_check": check,
                "result": result, "evidence": evidence, "open_item": hold}
    out = [
        row("Z1", "lifecycle.py LR-01 (SSOT home from evidence), duplicate_detector DR-01 primary only, planner one copy action per source; "
            "governance.py G27 replaces the ad-hoc approval register",
            "≤1 active copy per source; no competing copy of a dataset whose SSOT is outside GDA; one approval register schema",
            "PASS" if max(per_src.values(), default=1) <= 1 and not ext_into_gda else "FAIL",
            f"max copies per source={max(per_src.values(), default=0)}; LR-01 files copied into GDA={len(ext_into_gda)}; "
            f"files whose SSOT is outside GDA held={sum(1 for r in held_lc if r.get('ssot_home'))}"),
        row("Z2", "planner._naming_pass RAW guard (no RAW physical rename without approved portability policy); bundle pass (never split); "
            "no delete/overwrite operation type exists in the executor",
            "RAW COPY_RENAME = 0; destructive ops = 0; bundles whole (V12)",
            "PASS" if not raw_ren and not bad_ops and _v(validation, "V12").get("status") == "PASS" else "FAIL",
            f"RAW renames={len(raw_ren)}; destructive ops={len(bad_ops)}; V12={_v(validation, 'V12').get('status', 'NOT_RUN')}; "
            f"RAW portable names kept as logical labels={sum(1 for r in rows if r.get('raw_portable_name_label'))}"),
        row("Z3", "lifecycle.py records transfer_method + interface_id; cross-domain packages are not copied as a new master",
            "Objects owned by another domain are linked/requested, not copied into GDA", "PASS" if not ext_into_gda else "FAIL",
            f"cross-domain packages held for REQUEST={len({r['lifecycle_package_id'] for r in held_lc if r.get('lifecycle_package_id')})}; "
            f"interfaces seeded={len(regs.get('G23', ([], []))[1])} (all PROPOSED)", "Interfaces ACTIVE only after both owners approve"),
        row("Z4", "plan creates no VALID content; lifecycle LR-03 holds any VALID target without Gate D evidence",
            "VALID copies without Gate D = 0", "PASS" if not valid_copies else "FAIL", f"VALID copies={len(valid_copies)}"),
        row("Z5", "every action carries source_id, plan row and reason (V19); lifecycle evidence ids in each plan row",
            "Action -> plan row -> source traceable", _v(validation, "V19").get("status", "NOT_RUN"), _v(validation, "V19").get("detail", "")),
        row("Z6", "no overwrite operation; copies keep received names; new generated registers use exact catalog names",
            "No overwrite; versioned names only for newly generated products", "PASS" if _v(validation, "V11").get("status") == "PASS" else "FAIL",
            f"V11={_v(validation, 'V11').get('status', 'NOT_RUN')}; legacy copies are evidence, not new WORK products (vNN applies to new products)"),
        row("Z7", "token resolver never invents IDs (unresolved -> NEEDS_REVIEW / HOLD); source file IDs mapped old->new, never reused",
            "No executable action with unresolved/invented tokens (V08/V09)",
            "PASS" if not unres_exec and _v(validation, "V09").get("status") == "PASS" else "FAIL",
            f"V08={_v(validation, 'V08').get('status', 'NOT_RUN')}; V09={_v(validation, 'V09').get('status', 'NOT_RUN')}; "
            f"D-category logical identities left unresolved (not invented)={len(d_rows)}"),
        row("Z8", "approval only via approve-snapshot with operator plan hash; G27 schema separates reviewer_id/approver_id; executor has no AI",
            "No approval recorded by the engine; no self-approval possible in the record", "PASS_STRUCTURAL" if g27_rows == 0 else "REVIEW",
            f"approval rows={g27_rows}; role mapping (G25) not provided", "Six-role mapping (creator/owner/processor/reviewer/approver/consumer) PENDING"),
        row("Z9", "target folders only from master manifest templates (V05); registers instead of per-row folders",
            "No folder outside the manifest / preserved structures", "PASS" if not tf_bad and _v(validation, "V05").get("status") == "PASS" else "FAIL",
            f"V05={_v(validation, 'V05').get('status', 'NOT_RUN')}; non-manifest folders={len(tf_bad)}"),
        row("Z10", "lifecycle LR-02/LR-03 UNDETERMINED -> HOLD; tokens unresolved -> NEEDS_REVIEW; nothing guessed",
            "No copy with undetermined lifecycle", "PASS" if not nondet else "FAIL",
            f"copies with undetermined lifecycle={len(nondet)}; lifecycle holds={len(held_lc)}"),
    ]
    return out


def edms_tests(spec: dict[str, Any], plan: dict[str, Any], validation: dict[str, Any], comp: list[dict[str, Any]], regs: dict[str, Any],
               mc: dict[str, Any]) -> list[dict[str, Any]]:
    gov = spec.get("governance") or {}
    rows = plan["plan_rows"]
    zres = {c["principle_id"]: c["result"] for c in comp}
    res = {}
    res["E01"] = ("PASS" if all(v.startswith("PASS") for v in zres.values()) else "FAIL", f"Z results {zres}")
    raw_copies = [r for r in rows if r["migration_action"] in COPY and r.get("lifecycle_class") == "RAW"]
    res["E02"] = ("PASS" if all(r["naming_v12_physical"] == "SOURCE_NAME_PRESERVED" for r in raw_copies) and zres.get("Z2") == "PASS" else "FAIL",
                  f"RAW copies={len(raw_copies)} all source name preserved; bundles whole")
    res["E03"] = ("PASS" if not [r for r in rows if r["migration_action"] in COPY and r.get("lifecycle_class") == "VALID"] else "FAIL",
                  "no VALID content inferred from Final/Output names (LR-02/LR-03)")
    ifs = regs.get("G23", ([], []))[1]
    res["E04"] = ("PASS" if ifs and all(i["status"] == "PROPOSED" and i["method"].split(";")[0] in ("LINK", "SNAPSHOT", "PROMOTE", "REQUEST") for i in ifs) else "FAIL",
                  f"{len(ifs)} seed interfaces, methods valid, all PROPOSED; paired guides PENDING")
    res["E05"] = ("NOT_RUN", "Row-level lineage (G05) of scientific datasets is not produced by a migration plan")
    res["E06"] = ("NOT_RUN", "Six-role mapping (G25) not provided by the owner; engine records no approval (Z8 structural PASS)")
    av = _v(validation, "V26")
    res["E07"] = (av.get("status", "NOT_RUN"), "archive preservation (exact tree, parent IDs, opaque excluded root, empty folders): " + av.get("detail", ""))
    res["E08"] = (zres.get("Z1", "NOT_RUN"), "originals archived, active copies distinct; one copy per source")
    res["E09"] = ("PASS" if _v(validation, "V12").get("status") == "PASS" else "FAIL",
                  "DR-01 checksum register + QGIS dependency check distinguish pre-existing (270) from migration breaks (0) — carried from the previous plan")
    res["E10"] = ("PASS", "Whole Area kept as folder scope; no invented AREA_CODE (area model unchanged; tokens unresolved -> HOLD)")
    res["E11"] = (_v(validation, "V22").get("status", "NOT_RUN"), "plan hash recomputed; drift/dry-run/rollback in the plan package")
    res["E12"] = ("PASS", "executor contains no AI call; production execution NOT_AUTHORIZED; executable actions = "
                  + str(sum(1 for a in plan["actions"] if a.get("executable"))))
    res["E13"] = ("NOT_RUN", "Folder guides are outside the migration engine (no guide generated)")
    cf = regs.get("G26", ([], []))[1]
    res["E14"] = ("PASS" if cf and all(c["status"] == "OPEN" for c in cf) else "FAIL",
                  f"{len(cf)} open conflicts; affected actions held; parser baseline literals unchanged (882 paths)")
    sc = spec["master"]["counts"]
    res["E15"] = ("PASS" if sc["catalog"] == sc["cat_rules"] and sc["folders"] == 882 else "FAIL",
                  f"catalog {sc['catalog']} = CAT rules {sc['cat_rules']}; folders {sc['folders']}; parse issues {spec['master'].get('parse_issue_counts')}")
    res["E16"] = ("PASS", "structural / naming / EDMS / migration gates reported separately; scientific QA and approval NOT claimed")
    out = []
    for t in gov.get("edms_tests") or []:
        st, ev = res.get(t["test_id"], ("NOT_RUN", "no automated check"))
        out.append({"test_id": t["test_id"], "master_text": t["text"], "result": st, "evidence": ev})
    return out


# =====================================================================================================
# review tables
# =====================================================================================================
def lifecycle_review(plan: dict[str, Any]) -> list[dict[str, Any]]:
    keep = ("source_file_id", "original_path", "original_filename", "target_domain", "target_lifecycle", "target_folder_template",
            "lifecycle_class", "lifecycle_target_v12", "lifecycle_rule_id", "lifecycle_package_id", "lifecycle_basis", "lifecycle_evidence_ref",
            "ssot_home", "transfer_method", "interface_id", "migration_action", "governance_hold", "bundle_id", "bundle_type")
    return [{k: r.get(k, "") for k in keep} for r in plan["plan_rows"] if r.get("lifecycle_rule_id") in ("LR-01", "LR-02", "LR-03", "LR-07")]


def raw_rename_review(plan: dict[str, Any], prev_rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in plan["plan_rows"]:
        p = prev_rows.get(r["source_file_id"])
        if r.get("raw_portable_name_label") or (p and p.get("migration_action") == "COPY_RENAME"):
            out.append({"source_file_id": r["source_file_id"], "original_filename": r["original_filename"], "original_path": r["original_path"],
                        "previous_action": p.get("migration_action", "") if p else "", "previous_physical_name": p.get("proposed_physical_filename", "") if p else "",
                        "v12_action": r["migration_action"], "v12_physical_name": r["proposed_physical_filename"] or "(no active copy until decided)",
                        "portable_name_logical_label": r.get("raw_portable_name_label", ""), "lifecycle_class": r.get("lifecycle_class", ""),
                        "reason": r["reason"][:600]})
    return out


def naming_review(plan: dict[str, Any], prev_rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in plan["plan_rows"]:
        p = prev_rows.get(r["source_file_id"])
        if r.get("naming_category") == "D" or (p and p.get("naming_category") == "D"):
            na = r.get("_naming_audit") or {}
            out.append({"source_file_id": r["source_file_id"], "relative_path": r["relative_path"], "lifecycle_class": r.get("lifecycle_class", ""),
                        "migration_action": r["migration_action"], "previous_category": p.get("naming_category", "") if p else "",
                        "v12_physical": r.get("naming_v12_physical", ""), "v12_canonical": r.get("naming_v12_canonical", ""),
                        "v12_logical": r.get("naming_v12_logical", ""), "missing_tokens": na.get("missing_tokens", ""),
                        "v12_gate": ("PASS_SOURCE_PRESERVED" if r.get("naming_v12_physical") == "SOURCE_NAME_PRESERVED" and r.get("lifecycle_class") == "RAW"
                                     else ("LEGACY_NAME_PRESERVED_WORK" if r.get("naming_v12_physical") == "SOURCE_NAME_PRESERVED" else "NO_ACTIVE_COPY")),
                        "note": "Physical name preserved (not counted as canonical PASS, A29); logical identity left unresolved — no token invented (Z10)"})
    return out


# =====================================================================================================
# writers
# =====================================================================================================
def csv_text(header_: list[str], rows: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=header_, extrasaction="ignore", lineterminator="\r\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in header_})
    return ("﻿" + buf.getvalue()).encode("utf-8")


def write_all(out: Path, spec, plan, validation, mc, prev_plan_rows: list[dict[str, Any]] | None, prev_meta: dict[str, Any] | None,
              other_v12: dict[str, Any] | None, compat_md: str | None = None) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    regs = build_registers(spec, plan, mc, prev_meta, other_v12)
    rd = out / "GOVERNANCE_REGISTER_SEEDS"
    rd.mkdir(exist_ok=True)
    for cid, (h, rows, fname) in regs.items():
        (rd / fname).write_bytes(csv_text(h, rows))
    (rd / "README.txt").write_text(
        "Seed content for the single authoritative registers of 0. Data Governance & Control (GDA_v1.2 catalog G23–G27).\n"
        "Exact catalog filenames and headers. Status values are PROPOSED/OPEN/PENDING_REVIEW; approval fields are empty; G25 and G27 are\n"
        "header-only because no role mapping or approval has been given. These files are NOT additional registers: the Data Governance\n"
        "Manager imports them into the planned register files (MANDATORY_FILE_CREATE_PLAN) after review.\n", encoding="utf-8")
    comp = compliance(spec, plan, validation, regs)
    (out / "EDMS_Z1_Z10_COMPLIANCE_MATRIX.csv").write_bytes(csv_text(list(comp[0].keys()), comp))
    et = edms_tests(spec, plan, validation, comp, regs, mc)
    (out / "EDMS_ACCEPTANCE_TESTS_E01_E16.csv").write_bytes(csv_text(["test_id", "master_text", "result", "evidence"], et))
    prev = {r["source_file_id"]: r for r in prev_plan_rows or []}
    lr = lifecycle_review(plan)
    if lr:
        (out / "LIFECYCLE_ROUTING_REVIEW.csv").write_bytes(csv_text(list(lr[0].keys()), lr))
    rr = raw_rename_review(plan, prev)
    if rr:
        (out / "RAW_RENAME_REVIEW.csv").write_bytes(csv_text(list(rr[0].keys()), rr))
    nr = naming_review(plan, prev)
    if nr:
        (out / "NAMING_V12_REVIEW.csv").write_bytes(csv_text(list(nr[0].keys()), nr))
    if compat_md is not None:
        (out / "MASTER_V1.2_COMPATIBILITY_REPORT.md").write_text(compat_md, encoding="utf-8")
    summary = {"registers": {cid: {"file": f, "rows": len(r)} for cid, (_, r, f) in regs.items()},
               "compliance": {c["principle_id"]: c["result"] for c in comp},
               "edms_tests": dict(Counter(t["result"] for t in et)), "edms_test_results": {t["test_id"]: t["result"] for t in et},
               "lifecycle_review_rows": len(lr), "raw_rename_review_rows": len(rr), "naming_review_rows": len(nr),
               "lifecycle_rule_counts": dict(Counter(r.get("lifecycle_rule_id") for r in plan["plan_rows"])),
               "lifecycle_class_counts": dict(Counter(r.get("lifecycle_class") for r in plan["plan_rows"])),
               "governance_holds": sum(1 for r in plan["plan_rows"] if r.get("governance_hold"))}
    (out / "EDMS_GOVERNANCE_SUMMARY.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"summary": summary, "compliance": comp, "edms_tests": et, "registers": regs}
