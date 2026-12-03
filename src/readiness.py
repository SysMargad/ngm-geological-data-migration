"""Separate readiness gates (QA/QC §07). Each gate is evaluated on its own evidence; none is inferred from another.

PLAN_STRUCTURALLY_VALID  validator checks V01–V26 (structure, schema, naming consistency) all PASS
NAMING_COMPLIANT         every planned active GDA copy is A/B/C with an APPROVED logical/physical name; no D; no consistency error.
                         Syntactically safe names are NOT enough.
CONFIGURATION_RESOLVED   no PROPOSED / NOT_APPROVED configuration value is used by the plan
BUNDLE_VALIDATED         structural integrity PASS *and* openability tested; structure alone -> PARTIAL
CAPABILITIES_VERIFIED    a configured executor identity with verified capabilities; connector observations do not count
ARCHIVE_PRESERVATION_PREPARED  strict legacy archive: intact top-level moves, bound PRE_ARCHIVE baseline, ARCHIVE_INTEGRITY stop gate
                         before every active operation (V26). ARCHIVE_INTEGRITY itself is only evaluated by the executor.
READY_FOR_APPROVAL       all of the above PASS
APPROVED_FOR_EXECUTION   an approved immutable snapshot with matching hash exists (never set by this system)
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .naming_audit import consistency_errors


def _proposed_config(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    out = []

    def add(kind: str, item: str, status: str) -> None:
        if status != "APPROVED":
            out.append({"kind": kind, "item": item, "status": status or "UNSET"})
    for k in ("project_key", "project_name", "project_abbr", "license_id"):
        v = cfg.get(k) or {}
        add("PROJECT_IDENTITY", k, v.get("approval_status", "UNSET"))
    for c in cfg.get("campaigns") or []:
        add("PROJECT_IDENTITY", "campaign.year", (c.get("year") or {}).get("approval_status", "UNSET"))
    for a in cfg.get("token_assignments") or []:
        add(f"TOKEN_ASSIGNMENT:{a['token']}", a["assignment_id"], a.get("approval_status"))
    for a in cfg.get("path_component_aliases") or []:
        add("PATH_ALIAS", a.get("alias_id", a.get("source")), a.get("approval_status"))
    for o in cfg.get("name_overrides") or []:
        if o.get("approval_status") not in ("SUPERSEDED", "WITHDRAWN"):
            add("NAME_OVERRIDE", o["override_id"], o.get("approval_status"))
    for f in cfg.get("naming_families") or []:
        if f.get("status") != "WITHDRAWN":
            add("NAMING_FAMILY", f["family_id"], f.get("approval_status"))
    for k in ("naming_allocation_policy", "duplicate_resolution"):
        if cfg.get(k):
            add("POLICY", k, cfg[k].get("approval_status"))
    for k, d in (cfg.get("archive_decisions") or {}).items():
        add("ARCHIVE_DECISION", k, d.get("approval_status"))
    for lab in cfg.get("laboratories") or []:
        add("LABORATORY", (lab.get("lab_code") or {}).get("value", "?"), (lab.get("lab_code") or {}).get("approval_status"))
    return out


def evaluate(plan: dict[str, Any], validation: dict[str, Any], cfg: dict[str, Any], env_obs: dict[str, Any] | None,
             snapshot_path: Path | None = None, mcfg: dict[str, Any] | None = None) -> dict[str, Any]:
    rows = plan["plan_rows"]
    copies = [r for r in rows if r["migration_action"].startswith("COPY")]
    # An APPROVED partial-migration scope (owner) puts every NEEDS_REVIEW row out of the active scope as a recorded HOLD (original
    # archived intact, migratable later). Gates then evaluate the active scope; no gate is disabled and every count stays visible.
    scope = (mcfg or {}).get("partial_migration") or {}
    scope_ok = scope.get("approval_status") == "APPROVED"
    accepted_partial = set(scope.get("owner_accepted_partial_gates") or []) if scope_ok else set()
    reason = lambda r: r.get("reason") or ""  # noqa: E731
    gates: list[dict[str, Any]] = []

    def gate(name: str, status: str, detail: str, evidence: dict[str, Any] | None = None) -> None:
        gates.append({"gate": name, "status": status, "detail": detail, "evidence": evidence or {}})

    # 1 structure
    fails = [c["check_id"] for c in validation.get("checks", []) if c["status"] == "FAIL"]
    vs = validation.get("validation_status", "NOT_VALIDATED")
    gate("PLAN_STRUCTURALLY_VALID", "PASS" if vs == "PLAN_VALID" and not fails else "FAIL",
         f"validation_status={vs}; failing checks={fails or 'none'}; warnings={validation.get('warn_count', 0)}")
    # 2 naming
    cat = Counter((r.get("_naming_audit") or {}).get("naming_category", "") for r in copies)
    lst = Counter((r.get("_naming_audit") or {}).get("logical_status", "") for r in copies
                  if (r.get("_naming_audit") or {}).get("naming_category") in ("A", "B", "C"))
    cons = sum(1 for r in rows if consistency_errors(r))
    approved_abc = sum(1 for r in copies if (r.get("_naming_audit") or {}).get("naming_category") in ("A", "B", "C")
                       and r["naming_disposition"] in ("PASS_CANONICAL", "ACCEPTED_SOURCE_EXCEPTION"))
    gda_copies = sum(1 for r in copies if r.get("scope") != "NON_GDA")
    d_owner = sum(1 for r in copies if (r.get("_naming_audit") or {}).get("naming_category") == "D" and "LOGICAL_IDENTITY_UNRESOLVED: copied with the exact source name under owner policy" in reason(r))
    deferred = sum(1 for r in copies if (r.get("_naming_audit") or {}).get("naming_category") in ("A", "B", "C")
                   and r["naming_disposition"] not in ("PASS_CANONICAL", "ACCEPTED_SOURCE_EXCEPTION") and "LOGICAL_NAME_DEFERRED[" in reason(r))
    ok = cat.get("D", 0) == d_owner and cons == 0 and approved_abc + d_owner + deferred == gda_copies
    gate("NAMING_COMPLIANT", "PASS" if ok else "FAIL",
         f"GDA copies={gda_copies}: A={cat.get('A', 0)} B={cat.get('B', 0)} C={cat.get('C', 0)} D={cat.get('D', 0)}; "
         f"X(non-GDA, out of 04A scope)={cat.get('X', 0)}; approved A/B/C={approved_abc}; logical status of A/B/C={dict(lst)}; "
         f"consistency errors={cons}; owner-approved: D copied under E15 (exact name, LOGICAL_IDENTITY_UNRESOLVED)={d_owner}, "
         f"logical name deferred (physical name kept)={deferred}. Syntactic safety alone is not compliance.",
         {"categories": dict(cat), "logical_status": dict(lst), "consistency_errors": cons})
    # 3 configuration
    pend_all = _proposed_config(cfg)
    cand_rows = sum(1 for r in copies if r["candidate_tokens"])
    held_ids = {a["assignment_id"] for a in cfg.get("token_assignments") or [] if a.get("hold")}
    owner_held = [p for p in pend_all if p["kind"].startswith("TOKEN_ASSIGNMENT") and p["item"] in held_ids and cand_rows == 0]
    pend = [p for p in pend_all if p not in owner_held]
    dest_rows = sum(1 for r in copies if r["rule_approval_status"] != "APPROVED" and "LIFECYCLE_DESTINATION[" in reason(r))
    rule_rows = sum(1 for r in copies if r["rule_approval_status"] != "APPROVED") - dest_rows
    gate("CONFIGURATION_RESOLVED", "PASS" if not pend and not cand_rows and not rule_rows else "FAIL",
         f"{len(pend)} unapproved configuration items ({dict(Counter(p['kind'].split(':')[0] for p in pend))}); "
         f"{cand_rows} copies depend on candidate tokens; {rule_rows} copies use unapproved classification rules; "
         f"owner HOLD items with no dependent copy={len(owner_held)} ({', '.join(p['item'] for p in owner_held) or 'none'}); "
         f"copies placed by an owner-approved lifecycle destination (rule target superseded)={dest_rows}",
         {"unapproved_items": pend[:400], "owner_held_items": owner_held})
    # 4 bundles
    bad = [r for r in rows if any(x in (r.get("reason") or "") for x in ("BUNDLE_SPLIT_RISK", "BUNDLE_STRUCTURE_NOT_PRESERVED", "BUNDLE_INTEGRITY_REVIEW"))]
    copied_bundles = {r["bundle_id"] for r in copies if r["bundle_id"]}
    held_whole = [r for r in bad if scope_ok and r["migration_action"] == "NEEDS_REVIEW" and r["bundle_id"] not in copied_bundles]
    probs = len(bad) - len(held_whole)
    nb = len({r["bundle_id"] for r in copies if r["bundle_id"]})
    lc = (env_obs or {}).get("bundle_link_check") or {}
    if lc:
        aft = lc.get("dependencies_after_migration") or {}
        broken = int(aft.get("BROKEN_BY_MIGRATION", 0)) + int(aft.get("DEPENDENCY_NOT_COPIED", 0))
        untested = int(lc.get("projects_total", 0)) - int(lc.get("live_tests", 0))
        st = "FAIL" if probs or broken else "PARTIAL"
        detail = (f"{nb} bundles copied whole; structural problems={probs}; project link check {lc.get('checked_at')}: "
                  f"{lc.get('projects_total')} QGIS/QField projects, links preserved={aft.get('PRESERVED', 0)}, broken by migration={broken}, "
                  f"already broken in source={aft.get('ALREADY_BROKEN_IN_SOURCE', 0)}, machine-dependent={aft.get('ALREADY_MACHINE_DEPENDENT', 0)}; "
                  f"live open tests={lc.get('live_tests', 0)} ({lc.get('live_by_result')}); {untested} projects checked statically only"
                  + (" -> cannot PASS while projects remain untested live or already broken in source" if st == "PARTIAL" else ""))
    else:
        st = "FAIL" if probs else "PARTIAL"
        detail = (f"{nb} bundles copied whole; structural problems={probs}; QGIS/QField openability and relative-link resolution NOT_TESTED "
                  "(needs the executor or a local copy) -> cannot PASS")
    if held_whole:
        detail += f"; bundle findings on whole bundles held out of the approved scope (no member copied)={len(held_whole)}"
    gate("BUNDLE_VALIDATED", st, detail, {"bundle_link_check": lc} if lc else None)
    # 5 capabilities
    env = env_obs or {}
    unver = sum(1 for a in plan["actions"] if any(b.startswith("CAPABILITY_UNVERIFIED") for b in a["blockers"]))
    caps = env.get("capabilities") or []
    conn = "; ".join(f"{c['object']}: canAddChildren={c.get('canAddChildren')} canMoveItemWithinDrive={c.get('canMoveItemWithinDrive')} "
                     f"canEdit={c.get('canEdit')} canCopy={c.get('canCopy')}" for c in caps)
    gate("CAPABILITIES_VERIFIED", "PASS" if env.get("executor_identity_configured") and not unver else "FAIL",
         f"executor identity configured={bool(env.get('executor_identity_configured'))}; {unver} actions carry CAPABILITY_UNVERIFIED; "
         f"connector observation (not executor): {conn or 'none'}; source drift: {(env.get('source_drift') or {}).get('note', 'not recorded')}")
    # 6 strict legacy archive preservation (prepared at planning; ARCHIVE_INTEGRITY itself is evaluated by the executor after the moves)
    ap = plan["meta"].get("archive_preservation") or {}
    if ap.get("policy") == "STRICT_LEGACY_ARCHIVE_PRESERVATION":
        from .archive_integrity import strict_archive_problems
        aprobs, nb = strict_archive_problems(plan)
        pb = (env.get("permission_baseline") or {})
        gate("ARCHIVE_PRESERVATION_PREPARED", "PASS" if not aprobs else "FAIL",
             f"PRE_ARCHIVE_MANIFEST baseline {nb} objects bound by sha256 {str(ap.get('baseline_sha256'))[:16]}…; problems={aprobs or 'none'}; "
             "ARCHIVE_INTEGRITY = NOT_EVALUATED until execution (PASS required before S4/S5/S6, otherwise STOP); "
             f"planning permission baseline: {pb.get('note', 'not recorded')}",
             {"baseline_objects": nb, "permission_baseline": pb} if pb else {"baseline_objects": nb})
    # 7 GDA Master v1.2 EDMS lifecycle (only when the lifecycle overlay ran)
    if any(r.get("lifecycle_rule_id") for r in rows):
        held = [r for r in rows if r.get("governance_hold")]
        undet = [r for r in copies if r.get("lifecycle_class") in ("", "UNDETERMINED", None)]
        by = Counter((r.get("lifecycle_rule_id") or "?") for r in held)
        held_in_scope = [r for r in held if not (scope_ok and r["migration_action"] == "NEEDS_REVIEW" and reason(r))]
        gate("EDMS_LIFECYCLE_RESOLVED", "PASS" if not held_in_scope and not undet else "FAIL",
             f"lifecycle holds={len(held)} by rule {dict(sorted(by.items()))}; copies with undetermined lifecycle={len(undet)}; "
             "held files have no active copy until the owner decision (originals preserved in the archive)"
             + (f"; all {len(held)} held rows are recorded HOLDs outside the approved partial scope" if held and not held_in_scope else ""))
        raw_port = [r for r in rows if r.get("raw_portable_name_label")]
        pp = ((mcfg or {}).get("edms_governance") or {}).get("approved_portability_policy") or {}
        pp_ids = set(pp.get("file_ids") or []) if pp.get("approval_status") == "APPROVED" else set()
        raw_ren = [r for r in rows if r["migration_action"] == "COPY_RENAME" and r.get("lifecycle_target_v12") == "RAW"]
        raw_bad = [r for r in raw_ren if r["source_file_id"] not in pp_ids]
        gate("EDMS_RAW_IMMUTABILITY", "PASS" if not raw_bad and not raw_port else ("PARTIAL" if raw_port and not raw_bad else "FAIL"),
             f"RAW COPY_RENAME={sum(1 for r in rows if r['migration_action'] == 'COPY_RENAME' and r.get('lifecycle_target_v12') == 'RAW')}; "
             f"RAW files held for a portability adapter decision={len(raw_port)}; of the renames, owner-approved active-copy exceptions "
             f"({pp.get('policy_id', '-')}, originals unchanged in the archive)={len(raw_ren) - len(raw_bad)}, not approved={len(raw_bad)}")
    accepted = [g["gate"] for g in gates if g["status"] == "PARTIAL" and g["gate"] in accepted_partial]
    ready = all(g["status"] == "PASS" or g["gate"] in accepted for g in gates)
    gate("READY_FOR_APPROVAL", "TRUE" if ready else "FALSE",
         ("All gates PASS" + (f" except owner-accepted PARTIAL: {', '.join(accepted)} ({scope.get('approval_ref', '')})" if accepted else ""))
         if ready else "Not ready: " + ", ".join(g["gate"] for g in gates if g["status"] != "PASS" and g["gate"] not in accepted))
    snap = bool(snapshot_path and snapshot_path.exists())
    gate("APPROVED_FOR_EXECUTION", "FALSE", "No approved execution snapshot exists; approval is given only by the project owner "
         "(approve-snapshot), never by this system." if not snap else "A snapshot file exists but approval is verified only by the executor gate.")
    return {"plan_version": plan["meta"]["plan_version"], "plan_hash": plan["meta"]["plan_hash"], "gates": gates,
            "partial_scope": {"approval_status": scope.get("approval_status") or scope.get("status"), "approval_ref": scope.get("approval_ref"),
                              "owner_accepted_partial_gates": sorted(accepted_partial)},
            "production_execution": "NOT_AUTHORIZED", "ai_during_execution": False}


def render(res: dict[str, Any]) -> str:
    L = [f"READINESS GATES — {res['plan_version']}", f"plan_hash {res['plan_hash']}", ""]
    for g in res["gates"]:
        L.append(f"{g['gate']:<26} {g['status']:<8} {g['detail']}")
    L += ["", "PRODUCTION_EXECUTION = NOT_AUTHORIZED   AI_DURING_EXECUTION = FALSE"]
    return "\n".join(L) + "\n"
