"""Owner decision register v02 — decisions grouped by ROOT CAUSE, so that identical rule-based cases need one decision
instead of thousands of per-file approvals. Counts are computed from the current plan; nothing is approved here.
Project-agnostic: project facts come from PROJECT_CONFIG and the plan."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

COLUMNS = ["Decision ID", "Issue category", "Proposed decision", "Supporting evidence", "Affected file count", "Affected folder count",
           "Alternative options", "Risk", "Required approval", "User decision"]
EXTRA = ["config_refs", "example_paths"]


def _folders(rows: list[dict[str, Any]]) -> int:
    return len({r["relative_path"].rsplit("/", 1)[0] if "/" in r["relative_path"] else "" for r in rows})


def _ex(rows: list[dict[str, Any]], n: int = 3) -> str:
    return " | ".join(r["relative_path"] for r in rows[:n])


def build(plan: dict[str, Any], cfg: dict[str, Any], portability: dict[str, Any], readiness: dict[str, Any],
          env_obs: dict[str, Any] | None, review_evidence: list[dict[str, Any]] | None = None,
          v12: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    rows = plan["plan_rows"]
    copies = [r for r in rows if r["migration_action"].startswith("COPY")]
    out: list[dict[str, Any]] = []

    def add(did, cat, prop, ev, rs, alt, risk, appr, refs="", folders=None):
        out.append({"Decision ID": did, "Issue category": cat, "Proposed decision": prop, "Supporting evidence": ev,
                    "Affected file count": len(rs), "Affected folder count": folders if folders is not None else _folders(rs),
                    "Alternative options": alt, "Risk": risk, "Required approval": appr, "User decision": "",
                    "config_refs": refs, "example_paths": _ex(rs)})

    def uses(ids: set[str]) -> list[dict[str, Any]]:
        """rows whose plan reason records one of the given config item ids (token assignments are logged as
        TOKEN_ASSIGNMENT_PROPOSED:<id>,<id> / TOKEN_ASSIGNMENT_APPROVED:...)"""
        rx = re.compile(r"(?<![\w-])(" + "|".join(re.escape(i) for i in sorted(ids, key=len, reverse=True)) + r")(?![\w-])")
        return [r for r in rows if rx.search(r.get("reason") or "")] if ids else []

    def cand(pattern: str) -> list[dict[str, Any]]:
        rx = re.compile(pattern)
        return [r for r in rows if rx.search(r["candidate_tokens"] or "")]

    # --- 1 project identity ------------------------------------------------------------------
    ident = []
    for k in ("project_key", "project_abbr", "license_id", "project_name"):
        v = cfg.get(k) or {}
        if v.get("approval_status") != "APPROVED":
            ident.append(f"{k}={v.get('value')!r} ({v.get('evidence_status')})")
    for c in cfg.get("campaigns") or []:
        if (c.get("year") or {}).get("approval_status") != "APPROVED":
            ident.append(f"campaign year={(c.get('year') or {}).get('value')!r}")
    if ident:
        rs = cand(r"PROJECT_KEY|PROJECT_ABBR|LICEN[CS]E|YEAR")
        add("DEC-ID-01", "Project identity", "Approve the identity candidates as stated: " + "; ".join(ident),
            "PROJECT_CONFIG evidence_status per value (entity evidence F014–F020); project_code BK26 already APPROVED",
            rs, "Correct any value (e.g. abbreviation BK vs BKH/BH aliases observed)", "Wrong identity propagates into folder and file names",
            "Project owner", "project_key, project_abbr, license_id, campaigns[].year")

    # --- 2 token assignments by token type -------------------------------------------------------
    by_tok: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in cfg.get("token_assignments") or []:
        if a.get("approval_status") != "APPROVED" and a["token"] != "INSTRUMENT_FOLDER":
            by_tok[a["token"]].append(a)
    for tok, items in sorted(by_tok.items()):
        ids = {a["assignment_id"] for a in items}
        rs = uses(ids)
        vals = ", ".join(sorted({str(a.get("value") or a.get("value_template")) for a in items}))[:400]
        add(f"DEC-TA-{tok}", f"Token assignment ({tok})", f"Approve {len(items)} evidence-backed {tok} assignments (values: {vals})",
            "Per-assignment evidence in REVIEW_RESOLUTION_EVIDENCE.csv / PROJECT_CONFIG.token_assignments[].evidence (file contents read)",
            rs, "Approve all / approve per assignment / reject (files return to NEEDS_REVIEW)", "Wrong folder/date/survey routing",
            "Project owner (data manager)", ",".join(sorted(ids))[:500])
    # 260717-4 question
    for e in review_evidence or []:
        if e.get("question_for_owner") and "260717-4" in e.get("question_for_owner", ""):
            rs = uses({e["proposal_id"]})
            add("DEC-SUB-01", "Submission ID typo check", "Keep SUBMISSION_ID 260717-4 verbatim as printed on certificate UB123388",
                e["evidence"], rs, "Correct to 260617-4 (received 17-Jun-26)", "Mis-linked submission", "Project owner / lab manager", e["proposal_id"])
    labs = [l for l in cfg.get("laboratories") or [] if (l.get("lab_code") or {}).get("approval_status") != "APPROVED"]
    if labs:
        rs = cand(r"LAB_FOLDER|LAB_CODE")
        add("DEC-LAB-01", "Laboratory codes / folders", "Approve laboratory codes: " + "; ".join(
            f"{(l.get('lab_code') or {}).get('value')} ({(l.get('lab_code') or {}).get('evidence_status')})" for l in labs),
            "Observed in folder names / certificate headers (ENTITY_EVIDENCE)", rs, "Correct code; LAB_FOLDER may differ from LAB_CODE",
            "Lab results routed to the wrong laboratory folder", "Project owner / lab manager", "laboratories")
    # --- 3 path aliases ------------------------------------------------------------------------
    al = [a for a in cfg.get("path_component_aliases") or [] if a.get("approval_status") != "APPROVED"]
    if al:
        rs = cand(r"PATH_ALIAS|PA-\d+")
        add("DEC-PA-01", "Path component aliases", "Approve portable aliases: " + "; ".join(f"{a['source']!r}->{a['target']!r}" for a in al),
            "Source folder names contain '/' (not portable); alias keeps meaning, original kept in archive/manifest",
            rs, "Other portable spelling", "Folder name differs from source", "Project owner", ",".join(a.get("alias_id", "") for a in al))
    # --- 4 naming families ----------------------------------------------------------------------
    fam_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in copies:
        na = r.get("_naming_audit") or {}
        if na.get("naming_family_id"):
            fam_rows[na["naming_family_id"]].append(r)
    by_dec: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in cfg.get("naming_families") or []:
        by_dec[f.get("decision_id", f["family_id"])].append(f)
    for did, fams in sorted(by_dec.items()):
        rs = [r for f in fams for r in fam_rows.get(f["family_id"], [])]
        cats = Counter((r["_naming_audit"] or {}).get("naming_category") for r in rs)
        prop = "; ".join(f"{f['family_id']} {f['title']} -> {f['category']}/{f.get('profile') or '-'} {f.get('logical_rule')}" for f in fams)
        add(did, "Naming family / source profile", "Approve: " + prop + f" (result: {dict(cats)})",
            " || ".join(f"{f['family_id']}: {f['justification']} Evidence: {f['evidence']}" for f in fams)[:1500], rs,
            "Reject -> files become D (hold); or approve with edited token sources", "Wrong logical label; protected packages renamed if rejected incorrectly",
            "Project owner + data manager (G09 naming)", ",".join(f["family_id"] for f in fams))
    pol = cfg.get("naming_allocation_policy")
    if pol and pol.get("approval_status") != "APPROVED":
        rs = [r for r in copies if "ALLOCATION_PROPOSED" in ((r.get("_naming_audit") or {}).get("token_statuses") or "")]
        add(pol.get("decision_id", "DEC-NAM-07"), "Version/sequence allocation", "Approve initial allocation VERSION v01 / SEQ 001 for NEW controlled copies only",
            "04A.2: version allocation recorded before file generation; source revision strings are never translated", rs,
            "Require explicit per-file versions", "Version history implies a v01 that did not exist in the source", "Data manager",
            "naming_allocation_policy")
    # --- 5 D groups by root cause --------------------------------------------------------------
    dgroups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in copies:
        na = r.get("_naming_audit") or {}
        if na.get("naming_category") != "D":
            continue
        if "not unique" in na.get("naming_reason", ""):
            key = ("LOGICAL_NAME_CONFLICT", na.get("naming_family_id") or na.get("naming_rule_applied"))
        elif "conflicts with folder date" in na.get("missing_tokens", ""):
            key = ("DATE_CONFLICT", na.get("naming_family_id") or na.get("naming_rule_applied"))
        else:
            toks = sorted(set(re.findall(r"([A-Z_]+)\(", na.get("missing_tokens") or ""))) or ["NO_RULE"]
            key = (na.get("naming_rule_applied") or "-", "+".join(toks))
        dgroups[key].append(r)
    for i, ((a, b), rs) in enumerate(sorted(dgroups.items(), key=lambda kv: -len(kv[1])), 1):
        na0 = rs[0]["_naming_audit"]
        if a == "LOGICAL_NAME_CONFLICT":
            prop = ("Decide which object is the authoritative source package (e.g. a QField ZIP and its extracted folder, or the same package "
                    "name in two return folders); the other stays archived only")
            alt, risk = "Keep both with an approved distinguishing BATCH_ID", "Two datasets with one logical name"
        elif a == "DATE_CONFLICT":
            prop = "Confirm the correct field day for packages whose name date contradicts the dated folder (no date is corrected automatically)"
            alt, risk = "Keep D (copy with original name, logical label pending)", "Wrong event date"
        else:
            prop = f"Provide/approve the missing tokens {b} for rule {a} (or approve a source-profile family for this group)"
            alt, risk = "Keep D: file is copied only after naming approval; original preserved in archive", "Non-compliant or invented name"
        add(f"DEC-NAMD-{i:02d}", "Naming hold (category D)", prop,
            f"Rule {na0.get('naming_rule_applied')}; profile {na0.get('profile') or '-'}; example reason: {na0.get('naming_reason', '')[:300]}",
            rs, alt, risk, "Data manager", f"{a}:{b}")
    # --- 6 duplicates -------------------------------------------------------------------------------
    dup = cfg.get("duplicate_resolution")
    if dup and dup.get("approval_status") != "APPROVED":
        rs = [r for r in rows if r.get("duplicate_resolution")]
        add(dup.get("decision_id", "DEC-DUP-01"), "Duplicate re-uploads (DR-01)", dup["rule"],
            f"{sum(1 for r in rs if r['duplicate_resolution'] == 'PRIMARY')} groups; equal name+size+parent; md5 not available via connector",
            rs, "Copy every member under its original name into separate review folders; or keep all in NEEDS_REVIEW",
            "Non-identical bytes merged if md5 is not verified (executor HOLDs on mismatch)", "Project owner", "duplicate_resolution")
    # --- 7 IP instrument -----------------------------------------------------------------------------
    ip = [a for a in cfg.get("token_assignments") or [] if a["token"] == "INSTRUMENT_FOLDER" and a.get("approval_status") != "APPROVED"]
    for a in ip:
        rs = uses({a["assignment_id"]})
        add(a.get("decision_id", "DEC-INS-01"), "IP survey instrument (consolidated question)",
            f"Confirm the instrument of every file matched by {a['assignment_id']}; if correct approve INSTRUMENT_FOLDER = {a['value']!r}",
            a["evidence"], rs, "Give the correct instrument / folder name from the approved instrument registry",
            "Instrument folder mis-labels the survey", "Project owner / geophysicist", a["assignment_id"])
    # --- 8 remaining NEEDS_REVIEW by cause ------------------------------------------------------------
    nr: dict[str, list[dict[str, Any]]] = defaultdict(list)
    # root cause, not symptom: every member of a bundle that holds same-name copies with DIFFERENT content is one decision
    # (the split-risk / duplicate-primary rows of that bundle are consequences of it). Otherwise the first stated reason
    # (for rule-based review this is the rule's own review_reason) is the key. No project identifiers are hard-coded here.
    differs: dict[str, str] = {}
    for r in rows:
        if r["migration_action"] == "NEEDS_REVIEW" and "DUPLICATE_CONTENT_DIFFERS" in (r["reason"] or "") and r.get("bundle_id"):
            differs[r["bundle_id"]] = r["original_filename"]
    for r in rows:
        if r["migration_action"] != "NEEDS_REVIEW":
            continue
        rs_ = r["reason"] or ""
        if v12 and any(t in rs_ for t in V12_HOLD_TAGS):
            continue                                   # v1.2 lifecycle / RAW-portability holds have their own decisions below
        if r.get("bundle_id") in differs:
            k = (f"Package bundle {r['bundle_id']}: {differs[r['bundle_id']]!r} exists as same-name/same-size copies with different content; "
                 "choose the authoritative copy (the whole package is held until then)")
        else:
            first = rs_.split(" | ")[0]
            k = first.split(";")[0][:160] or "Other"
        nr[k].append(r)
    for i, (k, rs) in enumerate(sorted(nr.items()), 1):
        add(f"DEC-REV-{i:02d}", "Remaining NEEDS_REVIEW", k, rs[0]["reason"][:600], rs, "Archive only (no active copy)",
            "Mis-routed or unverifiable data", "Project owner")
    # --- 9 archive / structure -------------------------------------------------------------------------
    d3 = (cfg.get("archive_decisions") or {}).get("D-ARCH-03") or {}
    if d3 and d3.get("approval_status") != "APPROVED":
        rs = [r for r in rows if r.get("scope") == "NON_GDA"]
        tf = [t for t in plan["target_folders"] if t["origin"] == "PRESERVED_NON_GDA_STRUCTURE"]
        add("DEC-ARC-03", "Non-GDA domains 2–7 active structure (D-ARCH-03)", f"Approve {d3['value']}. Effect: {d3['effect']}",
            d3.get("basis", "") + " D-ARCH-02 evidence: " + str(((cfg.get('archive_decisions') or {}).get('D-ARCH-02') or {}).get("evidence", ""))[:600],
            rs, "ARCHIVE_ONLY_NO_ACTIVE (domains 2–7 only in the dated archive)", "Silent loss of the active domains if archive-only is assumed",
            "Project owner", "archive_decisions.D-ARCH-03", folders=len(tf))
    # --- 10 rules not approved --------------------------------------------------------------------------
    rr = [r for r in copies if r["rule_approval_status"] != "APPROVED"]
    if rr:
        ids = Counter(r["classification_rule_id"] for r in rr)
        add("DEC-RULE-01", "Classification rules", f"Approve the {len(ids)} project classification rules used by copies (rules file version in PROJECT_CONFIG)",
            "Rule-by-rule evidence in 05_Deterministic_Rules/RULE_CANDIDATES.json", rr, "Approve per rule", "Mis-classified destination",
            "Data manager", ",".join(sorted(ids))[:500])
    # --- 11 path portability -----------------------------------------------------------------------------
    ac = (portability or {}).get("ACTIVE_COPY", {})
    ar = (portability or {}).get("ARCHIVED_ORIGINAL", {})
    pw = [r for r in copies if "PATH_LENGTH_OR_PORTABILITY_EXCEPTION_PENDING" in (r["blockers"] or "")]
    add("DEC-PATH-01", "Path length / portability", "Accept the long paths as an environment matter: Drive API execution is unaffected; desktop "
        "users enable Windows long paths or use a short mount. No master folder name is shortened and bundle-relative paths are kept.",
        f"Active copies from Exploration root: {ac.get('from_root')}; Drive-for-desktop (minimum): {ac.get('drive_desktop_min')}; "
        f"archived originals from root: {ar.get('from_root')}; max active len {ac.get('max_len_from_root')}; see PATH_PORTABILITY_REPORT.csv",
        pw, "Approve a path adapter (e.g. shorter archive container name) — requires a master change", "Desktop sync/GIS open failures",
        "Project owner + IT")
    # --- 12 execution prerequisites -----------------------------------------------------------------------
    env = env_obs or {}
    add("DEC-EXE-01", "Executing identity & capabilities", "Name the executing identity (service account/user) and verify canAddChildren, "
        "canMoveItemWithinDrive on every archived branch and canCopy on every file with that identity before execution. No permission is changed automatically.",
        "Connector identity (not the executor) reports canEdit=false, canMoveItemWithinDrive=false on the source root and GDA branch",
        [], "Run the executor capability gate in read-only mode first", "Execution stops at the capability gate", "Shared-drive manager",
        folders=len(env.get("capabilities") or []))
    add("DEC-EXE-02", "Archive / migration date", "Set ACTUAL_MIGRATION_DATE only inside the approved execution snapshot (approve-snapshot --migration-date)",
        "19 archive create/move records carry ARCHIVE_DATE_NOT_SET", [], "—", "Wrong dated archive folder", "Project owner", folders=0)
    add("DEC-EXE-03", "Source refresh", "Re-scan (read-only) immediately before snapshot approval; any change -> re-plan",
        (env.get("source_drift") or {}).get("note", ""), [], "—", "Plan executes against a changed source", "Data manager", folders=1)
    if v12:
        _v12_decisions(add, rows, v12)
    add("DEC-PLAN-01", "Plan approval", f"Approve plan {plan['meta']['plan_version']} (hash {plan['meta']['plan_hash']}) only after the decisions above",
        "READY_FOR_APPROVAL = " + next((g["status"] for g in readiness.get("gates", []) if g["gate"] == "READY_FOR_APPROVAL"), "FALSE"),
        [], "—", "Executing an unreviewed plan", "Project owner", folders=0)
    return out


V12_HOLD_TAGS = ("LIFECYCLE_HOLD[", "RAW_SOURCE_NAME_UNSAFE_PORTABILITY_ADAPTER_REQUIRED")


def _v12_decisions(add, rows: list[dict[str, Any]], v12: dict[str, Any]) -> None:
    """GDA Master v1.2 decisions (EDMS lifecycle, RAW portability, governance adoption). Proposals only."""
    nr = [r for r in rows if r["migration_action"] == "NEEDS_REVIEW"]
    by_pkg: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in nr:
        if "LIFECYCLE_HOLD[LR-01]" in (r["reason"] or ""):
            by_pkg[r.get("lifecycle_package_id") or "?"].append(r)
    if by_pkg:
        rs = [r for v in by_pkg.values() for r in v]
        add("DEC-V12-LC-01", "v1.2 lifecycle: trench planning-analysis packages",
            "Treat the packages " + ", ".join(f"{k} ({len(v)} files)" for k, v in sorted(by_pkg.items()))
            + " as WORK planning analysis (not RAW). The ES3 owner names the leaf under '3. Geological Interpretation & Modeling' "
              "(the master defines none: §10A 'no arbitrary target leaf' -> G26 change request) and accepts the packages by REQUEST "
              "(interface IF-ES3-07-01); an approved trench program is later PROMOTEd to 9. Trenching/…/1. Planning. Packages stay intact "
              "(QGIS relative paths). Until decided: originals preserved in the archive, no active copy.",
            "LIFECYCLE_EVIDENCE.json (OBSERVED quotes): SPR-C PROPOSED, IFC-E/FER HOLD, CP/QP not approved; evidence file ids "
            + "; ".join(sorted({r.get("lifecycle_evidence_ref", "") for r in rs}))[:500],
            rs, "Keep in 9. Trenching as RAW (contradicts the package's own status); or archive only",
            "AI planning analysis treated as raw field evidence / as an approved program", "ES3 owner + Trenching domain owner + Project owner",
            "LIFECYCLE_EVIDENCE.json; G23 IF-ES3-07-01; G26 CF-V12-03")
    ref = [r for r in nr if "LIFECYCLE_HOLD[LR-07]" in (r["reason"] or "")]
    if ref:
        add("DEC-V12-LC-03", "v1.2 lifecycle: reference-only target path (N031)",
            "Classify each product (received field record vs derived FIELD_WORKING product) and name its v1.2 home. GDA_v1.2 §02A keeps "
            "'…/01. Raw Data Collection/[YEAR]/06. Field-Team Working Products' only as a compatibility location for received evidence/references, "
            "sends derived field products to WORK and forbids new processing in RAW; §14.3: no path replacement until a G26 decision. "
            "Until decided: no active copy, original archived intact.",
            ref[0]["reason"][:600], ref, "Keep the v1.1 routing (RAW in 06. Field-Team Working Products)",
            "Interpreted products stored as immutable RAW", "Field Geology owner + Data Governance Manager", "G26 CF-V12-05")
    other = [r for r in nr if "LIFECYCLE_HOLD[" in (r["reason"] or "")
             and not any(f"LIFECYCLE_HOLD[{x}]" in (r["reason"] or "") for x in ("LR-01", "LR-07"))]
    if other:
        add("DEC-V12-LC-02", "v1.2 lifecycle undetermined", "Provide lifecycle evidence (Z10) for RAW/VALID-bound files whose source path carries "
            "processing/output markers or that lack Gate D release evidence; until then HOLD", other[0]["reason"][:600], other,
            "Archive only", "Processed data stored as RAW / unreleased data as VALID", "Domain owner")
    port = [r for r in nr if "RAW_SOURCE_NAME_UNSAFE_PORTABILITY_ADAPTER_REQUIRED" in (r["reason"] or "")]
    if port:
        add("DEC-V12-PORT-01", "v1.2 RAW filename portability",
            "Approve (or reject) a portability adapter for RAW files whose exact source names contain a path separator: §11A 'Active RAW copy "
            "retains source name exactly; unsafe names require separately approved adapter or WORK derivative, never silent rename'. "
            "Proposed adapter: Drive API copy keeps the exact name (no rename); the portable name is recorded only as a logical label "
            "(raw_portable_name_label). Until approved: no active copy, original archived intact.",
            "; ".join(f"{r['original_filename']!r}" for r in port[:5]), port,
            "Make WORK derivatives with portable names (RAW copy stays archived); or approve a controlled rename policy",
            "Desktop sync / GIS cannot open names with '/'; a rename would break RAW immutability", "Data Governance Manager + Project owner",
            "edms_governance.approved_portability_policy; G26 CF-V12-04")
    d = [r for r in rows if r.get("naming_category") == "D"]
    if d:
        add("DEC-V12-NAME-01", "v1.2 naming: logical identity unresolved",
            "Accept that these copies keep their source names (physical) and are NOT counted as canonical; supply entity identities "
            "(SAMPLE_ID, PIT_ID, SUBMISSION_ID, PRODUCT_CODE …) only from an owner register — the engine invents none (Z7/Z10)",
            "naming_v12_logical = LOGICAL_IDENTITY_UNRESOLVED:<missing tokens>; see NAMING_V12_REVIEW.csv", d,
            "Hold every D-category copy until identities exist", "Unidentified objects stay hard to find", "Domain owners", "NAMING_V12_REVIEW.csv")
    add("DEC-V12-ADOPT-01", "GDA Master v1.2 adoption",
        f"Adopt master {v12.get('master_version')} sha256 {v12.get('master_sha256')} ({v12.get('master_url')}) as the plan basis; "
        "it is PROPOSED/DRAFT. A second document with the same title/version exists " + (v12.get("other_variant") or "") + " — choose one (CF-V12-02).",
        "MASTER_V1.2_COMPATIBILITY_REPORT.md; G26 CF-V12-02", [], "Stay on GDA_v1.1 (plan 34162afafb0e kept in 10_Plan_History)",
        "Two divergent v1.2 texts in circulation", "Project owner + Data Governance Manager", "master_file, master_sha256", folders=0)
    if v12.get("known_defects"):
        add("DEC-V12-DEF-01", "GDA Master v1.2 document defect",
            "Correct the master text: " + "; ".join(f"{k['code']} {k['detail']} ({k.get('location', '')})" for k in v12["known_defects"])
            + ". The engine only acknowledges the exact defect; any other count mismatch still stops parsing.",
            "; ".join(str(k.get("evidence", "")) for k in v12["known_defects"]), [], "Keep as documented defect",
            "Count statements in the standard are wrong", "Master owner", "master_known_defects; G26 CF-V12-01", folders=0)
    add("DEC-V12-ROLE-01", "v1.2 roles & ownership (G25)",
        f"Map the {v12.get('roles', 0)} master roles to named accounts/groups (creator, owner, processor, reviewer, approver, consumer; "
        "reviewer ≠ processor, approver independent). G25 DATA_OWNERSHIP_REGISTER and G27 APPROVAL_REGISTER are header-only until then.",
        "§02A roles/permission codes; Z8", [], "—", "No independent review/approval possible", "Project owner", "G25, G27", folders=0)
    add("DEC-V12-IF-01", "v1.2 interfaces (G23)",
        f"Review the {v12.get('interfaces', 0)} seed interfaces (all PROPOSED); activate only with both owners' approval",
        "GOVERNANCE_REGISTER_SEEDS/G23 seed", [], "Keep PROPOSED", "Cross-domain copies become competing masters", "Domain owners", "G23", folders=0)
    if v12.get("open_decisions"):
        add("DEC-V12-OD-01", "v1.2 open policy decisions",
            "Decide the master's open decisions " + ", ".join(v12["open_decisions"]) + " (they stay OPEN; the plan applies none of them)",
            "§14 open decisions; G26 CF-SD-01 / CF-OD-*", [], "Keep OPEN", "Policy gaps", "Project owner + Data Governance Manager",
            "G26", folders=0)


def write_xlsx(path: Path, decisions: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Decisions"
    hdr = COLUMNS + EXTRA
    ws.append(hdr)
    for d in decisions:
        ws.append([d.get(h, "") for h in hdr])
    bold = Font(bold=True)
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for c in ws[1]:
        c.font = bold
    ucol = hdr.index("User decision") + 1
    for row in ws.iter_rows(min_row=2):
        row[ucol - 1].fill = yellow
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    widths = {"Decision ID": 14, "Issue category": 26, "Proposed decision": 60, "Supporting evidence": 60, "Affected file count": 10,
              "Affected folder count": 10, "Alternative options": 36, "Risk": 30, "Required approval": 20, "User decision": 24,
              "config_refs": 30, "example_paths": 60}
    for i, h in enumerate(hdr, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = widths.get(h, 20)
    ws.freeze_panes = "B2"
    ws2 = wb.create_sheet("README")
    for k, v in meta.items():
        ws2.append([k, str(v)])
    ws2.append(["note", "Decisions are grouped by root cause; one answer covers every affected file. Only the yellow 'User decision' "
                        "column is read back. Nothing in this register is approved by the system."])
    wb.save(path)
