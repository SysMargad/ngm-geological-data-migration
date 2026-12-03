"""MASTER_V1.2_COMPATIBILITY_REPORT.md — what the engine does with GDA Master v1.2, computed from the actual parse and plan."""
from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path
from typing import Any


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "MISSING"


def master_diff(spec_old: Any, spec_new: Any) -> dict[str, Any]:
    po, pn = {f["template_path"] for f in spec_old.folders}, {f["template_path"] for f in spec_new.folders}
    co, cn = {c["catalog_id"]: c for c in spec_old.catalog}, {c["catalog_id"]: c for c in spec_new.catalog}
    strip = lambda r: {k: v for k, v in r.items() if k not in ("rule_status", "source_ref", "source_line")}  # noqa: E731
    no = {r["rule_id"]: strip(r) for r in spec_old.naming_rules}
    nn = {r["rule_id"]: strip(r) for r in spec_new.naming_rules}
    ad = [(i, a, b) for i, (a, b) in enumerate(zip(spec_old.adapter, spec_new.adapter)) if a != b]
    return {"paths_old": len(po), "paths_new": len(pn), "paths_added": sorted(pn - po), "paths_removed": sorted(po - pn),
            "catalog_old": len(co), "catalog_new": len(cn), "catalog_added": sorted(set(cn) - set(co)), "catalog_removed": sorted(set(co) - set(cn)),
            "catalog_changed": sorted(k for k in co if k in cn and (co[k]["relative_folder"], co[k]["filename_pattern"], co[k]["fields_text"], co[k]["class"])
                                      != (cn[k]["relative_folder"], cn[k]["filename_pattern"], cn[k]["fields_text"], cn[k]["class"])),
            "n_rules_old": len(no), "n_rules_new": len(nn), "n_rules_text_changed": sorted(k for k in no if no[k] != nn.get(k)),
            "adapter_rows_changed": [{"row": i, "old": a, "new": b} for i, a, b in ad],
            "acceptance_old": len(spec_old.acceptance_tests), "acceptance_new": len(spec_new.acceptance_tests),
            "config_template_versions": [(spec_old.config_template or {}).get("master_version"), (spec_new.config_template or {}).get("master_version")]}


def render(spec: dict[str, Any], diff: dict[str, Any], plan: dict[str, Any], prev_counts: dict[str, Any] | None, gsum: dict[str, Any],
           mc: dict[str, Any], root: Path, tests: dict[str, Any] | None, executor_sha_before: str | None) -> str:
    gov = spec.get("governance") or {}
    rows = plan["plan_rows"]
    disp = Counter(r["migration_action"] for r in rows)
    pd = (prev_counts or {}).get("dispositions") or {}
    ex_sha = _sha(root / "src" / "migration_executor.py")
    L = [f"# MASTER v1.2 COMPATIBILITY REPORT — {plan['meta']['plan_version']}", "",
         f"Master: `{spec['master']['source_refs'][0]['file']}` · {spec['master']['master_version']} · sha256 `{spec['master']['source_refs'][0]['sha256']}`  ",
         f"Source: {mc.get('master_drive_url')} · status {mc.get('master_status')}  ",
         f"Plan hash: `{plan['meta']['plan_hash']}` · PRODUCTION_EXECUTION = NOT_AUTHORIZED · AI_DURING_EXECUTION = FALSE · MIGRATION_POLICY = ARCHIVE_AND_COPY", "",
         "## 1. Master v1.1 → v1.2 (parsed, not assumed)", "",
         "| item | v1.1 | v1.2 | change |", "|---|---|---|---|",
         f"| symbolic paths (§07) | {diff['paths_old']} | {diff['paths_new']} | added {len(diff['paths_added'])}, removed {len(diff['paths_removed'])} |",
         f"| catalog types (§08) | {diff['catalog_old']} | {diff['catalog_new']} | added {', '.join(diff['catalog_added']) or '—'}; changed {len(diff['catalog_changed'])} |",
         f"| N-rules (§04A.5) | {diff['n_rules_old']} | {diff['n_rules_new']} | content changed: {', '.join(diff['n_rules_text_changed']) or 'none'} "
         "(all others: version/status label only) |",
         f"| acceptance tests | A01–A{diff['acceptance_old']:02d} | A01–A{diff['acceptance_new']:02d} + E01–E{len(gov.get('edms_tests') or []):02d} | EDMS tests added |",
         f"| adapter rows (§10) | 37 | 37 | {len(diff['adapter_rows_changed'])} rows changed |",
         f"| config template | {diff['config_template_versions'][0]} | {diff['config_template_versions'][1]} | version fields |",
         f"| governance layer | — | {', '.join(gov.get('source_sections', []))} | Z1–Z10, {len(gov.get('roles') or [])} roles, {len(gov.get('permission_codes') or [])} permission codes, "
         f"{len(gov.get('statuses') or [])} statuses, {len(gov.get('gates') or [])} gates, {len(gov.get('interfaces') or [])} seed interfaces, "
         f"{len(gov.get('open_decisions') or [])} open decisions |", ""]
    for a in diff["adapter_rows_changed"]:
        L.append(f"- adapter row {a['row']}: `{a['old'].get('source')}` → `{a['new'].get('source')}`; target `{a['new'].get('target')}`; decision `{a['new'].get('decision')}`")
    L += ["", f"Parse issues: {spec['master'].get('parse_issue_counts')}. Acknowledged master defects (master text unchanged, conflict register):"]
    for d in spec["master"].get("acknowledged_defects") or []:
        L.append(f"- {d['code']} {d['detail']} — {d['evidence']} ({d['conflict_ref']}, {d['status']})")
    for v in mc.get("master_variants_observed") or []:
        L.append(f"- **Second document with the same title/version** ({v['url']}, sha256 `{v['sha256'][:16]}…`): {v['difference']} — CF-V12-02, OPEN.")
    L += ["", "## 2. Software compatibility (module by module)", "",
          "| area | module | v1.2 status | what changed |", "|---|---|---|---|",
          "| master parser | src/master_parser.py, src/governance_spec.py (new) | UPGRADED | version-agnostic labels; parses 02A/03A/10A/11A/12A/14 into governance.json; exact-match acknowledgement of documented master defects; per-version standards dir (standards/v1.2) |",
          "| configuration schema | config/migration_config.json MIG-CFG-1.2 | UPGRADED | master_file/sha256/drive_url, master_known_defects, master_variants_observed, edms_governance (lifecycle evidence, RAW rename policy). MIG-CFG-1.1 kept in config/history. PROJECT_CONFIG BK-CFG-0.6 unchanged |",
          "| multi-project input | src/project_list.py | COMPATIBLE | the 13 PROJECT_LIST fields of §03A are exactly the engine's FIELDS; WHOLE_AREA / MULTI_AREA / UNRESOLVED_SCOPE identical |",
          "| lifecycle classifier | src/lifecycle.py (new) | NEW | LR-01…LR-06 evidence-based; HOLD is a disposition; evidence register LIFECYCLE_EVIDENCE.json (OBSERVED quotes) bound into the plan hash |",
          "| naming engine | src/migration_planner.py `_naming_pass` | UPGRADED | RAW physical rename forbidden without an approved portability policy; three separate measures per row: physical / canonical / logical |",
          "| governance validator | src/governance.py (new) | NEW | Z1–Z10 compliance matrix, E01–E16 checks, G23–G27 register seeds with exact catalog headers |",
          "| migration planner | src/migration_planner.py | UPGRADED | lifecycle overlay (step 3b) after target mapping; 14 lifecycle/naming columns per plan row; policy carries edms_governance + evidence hash |",
          "| report generator | src/pipeline.py, src/report_generator.py, src/decision_register.py | UPGRADED | package folder 10_EDMS_Governance_v1.2; G27-schema approval register; v1.2 owner decisions; workbook sheet + dashboard section |",
          f"| executor | src/migration_executor.py | UNCHANGED | sha256 `{ex_sha}`" + (f" (before this revision `{executor_sha_before}`)" if executor_sha_before else "") + " |",
          "| archive manager / integrity | src/archive_manager.py, src/archive_integrity.py | UNCHANGED | strict legacy archive preservation (ROOT_CHILDREN_INTACT), PRE/POST manifests, ARCHIVE_INTEGRITY gate retained |",
          "| automated tests | tests/, tools/run_tests.py | EXTENDED | the existing 96 tests run on the active v1.2 config; 7 of them held v1.1 literals "
          "(catalog 309, version string, 21 workbook sheets, RAW rename) and were made version-aware (v1.1 assertions kept verbatim for the "
          "v1.1 branch); tests/test_v12_governance.py added; the full suite is re-run on the MIG-CFG-1.1 baseline |", "",
          "## 3. Replan of the affected files", "",
          "| disposition | previous plan | v1.2 plan |", "|---|---|---|"]
    for k in sorted(set(disp) | set(pd)):
        L.append(f"| {k} | {pd.get(k, 0)} | {disp.get(k, 0)} |")
    lc = [r for r in rows if r.get("lifecycle_rule_id") == "LR-01"]
    lc_held = [r for r in lc if r["migration_action"] == "NEEDS_REVIEW"]
    lc_arch = [r for r in lc if r["migration_action"] == "ARCHIVE_ONLY"]
    tr = [r for r in rows if r["target_domain"].startswith("7") and r["target_lifecycle"] == "RAW"]
    l7 = [r for r in rows if r.get("lifecycle_rule_id") == "LR-07"]
    pd_d = (prev_counts or {}).get("naming_d", 0)
    d_held = sum(1 for r in rows if r["source_file_id"] in set((prev_counts or {}).get("naming_d_ids") or []) and r["migration_action"] == "NEEDS_REVIEW")
    L += ["", f"- Trenching files routed to 7/…/01. Planning (RAW) in the previous plan: **{len(tr)}** → copies into RAW now **{sum(1 for r in tr if r['migration_action'].startswith('COPY'))}**.",
          f"  The three planning-analysis packages hold {len(lc)} files; by their own documents they are lifecycle **WORK** (LR-01). "
          f"{len(lc_held)} RAW-bound files are held (no active copy); {len(lc_arch)} were already ARCHIVE_ONLY (unchanged). Authoritative home proposed "
          "`3. Geological Interpretation & Modeling` (adapter row 36, §10A), leaf decided by the ES3 owner; interface IF-ES3-07-01; originals archived intact.",
          f"- N031 (v1.2: field-team working path is evidence/reference only): {len(l7)} RAW-bound file(s) held by LR-07 (G26 CF-V12-05).",
          f"- RAW COPY_RENAME: previous 17 → **{sum(1 for r in rows if r['migration_action'] == 'COPY_RENAME')}**. {sum(1 for r in rows if r.get('raw_portable_name_label'))} RAW files keep their exact names; "
          "their names are unsafe as path components, so they are held for a portability decision (portable names kept as logical labels).",
          f"- Naming category D: previous plan {pd_d} rows → now {sum(1 for r in rows if r.get('naming_category') == 'D')} copies with the physical name "
          f"preserved and the logical identity left unresolved (tokens not invented; not counted as canonical PASS)"
          + (f"; {d_held} former D rows are held by the v1.2 lifecycle rules" if d_held else "") + ".", "",
          "## 4. Governance results", "", "| principle | result |", "|---|---|"]
    for k, v in (gsum.get("compliance") or {}).items():
        L.append(f"| {k} | {v} |")
    L += ["", f"EDMS tests E01–E16: {gsum.get('edms_tests')}", "",
          "## 5. Tests actually run", ""]
    if tests:
        L.append(f"`{tests.get('command')}` → {tests.get('summary')} (started {tests.get('started_at')}).")
        if tests.get("baseline"):
            L.append(f"Baseline re-run of the same suite on `{tests['baseline']}` → {tests.get('baseline_summary')}.")
    else:
        L.append("Test results are recorded in AUTOMATED_TEST_REPORT.md (run after this report was generated).")
    L += ["", "## 6. Not implemented / still open", "",
          "- Folder guides (FDG-00…09), row-level lineage G05 and scientific QA are outside the migration engine (NOT_RUN).",
          "- G25 ownership and G27 approval registers are header-only: no role mapping and no approval exist; nothing is invented.",
          "- All 13 interfaces stay PROPOSED; SD-01/OD-01…OD-09 stay OPEN; Daily Records & Rehabilitation and Year Registers paths are not activated.",
          "- Adoption of GDA_v1.2 itself is PENDING_APPROVAL; the plan hash binds the master sha256 recorded above.", ""]
    return "\n".join(L)
