# MASTER v1.2 COMPATIBILITY REPORT — BUDUUNKHAD-MP2.0-0c4f6ef8eff6

Master: `Geological_Data_Acquisition_Master_Folder_Standard_v1.2.txt` · GDA_v1.2 · sha256 `92fb11f688d1f91365fa3cbca02ee49c617eb7dae8329fda771579917bb304a8`  
Source: https://drive.google.com/file/d/1JV4aQQNR0I4p3Gm6YIrV0-CUKAhY_BAU/view · status PROPOSED / DRAFT FOR INTERNAL ADOPTION (adoption PENDING_APPROVAL)  
Plan hash: `0c4f6ef8eff6cd54dd9ecc6dd9041469ef70dfd310a97a118c1b67107a9f7348` · PRODUCTION_EXECUTION = NOT_AUTHORIZED · AI_DURING_EXECUTION = FALSE · MIGRATION_POLICY = ARCHIVE_AND_COPY

## 1. Master v1.1 → v1.2 (parsed, not assumed)

| item | v1.1 | v1.2 | change |
|---|---|---|---|
| symbolic paths (§07) | 882 | 882 | added 0, removed 0 |
| catalog types (§08) | 309 | 314 | added G23, G24, G25, G26, G27; changed 0 |
| N-rules (§04A.5) | 86 | 86 | content changed: N031 (all others: version/status label only) |
| acceptance tests | A01–A35 | A01–A35 + E01–E16 | EDMS tests added |
| adapter rows (§10) | 37 | 37 | 2 rows changed |
| config template | GDA_v1.1 | GDA_v1.2 | version fields |
| governance layer | — | 02A, 03A, 10A, 11A, 12A, 14 | Z1–Z10, 18 roles, 8 permission codes, 12 statuses, 5 gates, 13 seed interfaces, 10 open decisions |

- adapter row 20: `Source raw planning/logs/working products` → `Source approved plans/logs`; target `Acquisition workspace`; decision `Immutable received source; controlled registers only; derived field products -> WORK`
- adapter row 36: `Cross-domain integrated interpretation` → `Cross-domain integrated interpretation and candidate planning`; target `Exploration Stage/3. Geological Interpretation & Modeling`; decision `derived dataset with parent links; approved operational program promoted to acquisition`

Parse issues: {'INFO': 20, 'ACKNOWLEDGED_DEFECT': 1}. Acknowledged master defects (master text unchanged, conflict register):
- COUNT_MISMATCH_CLASS_M actual=133 claimed=128 — 314 catalog rows parsed = 133 M + 123 S + 58 C; 128+123+58 = 309 (the v1.1 split). G23–G27 are class M, so the claim line was not updated. (CF-V12-01, OPEN_DOCUMENT_DEFECT)
- **Second document with the same title/version** (https://drive.google.com/file/d/1j6EjVs_1r00voxYoPGKriI3YqE_KtnuG/view, sha256 `5dbed50bd7f16ebb…`): Other variant: 884 paths (adds 7/…/02. Trench Execution & Field Returns/07. Daily Records & Rehabilitation and /[TR_ID]), 87 N-rules, and different G24–G27 (G24 SSOT_OWNERSHIP_REGISTER @0.9, G25 STANDARD_CONFLICT_REGISTER @0.6, G26 OPEN_DECISION_REGISTER @0.6, G27 APPROVAL_REGISTER @0.10). This master: 882 paths, 86 N-rules, G24 CHANGE_IMPACT_LOG @0.10/01, G25 DATA_OWNERSHIP_REGISTER @0.8, G26 STANDARD_CONFLICT_REGISTER @0.10/01, G27 APPROVAL_REGISTER @0.7/03. G23 INTERFACE_REGISTER @0.9 is identical. — CF-V12-02, OPEN.

## 2. Software compatibility (module by module)

| area | module | v1.2 status | what changed |
|---|---|---|---|
| master parser | src/master_parser.py, src/governance_spec.py (new) | UPGRADED | version-agnostic labels; parses 02A/03A/10A/11A/12A/14 into governance.json; exact-match acknowledgement of documented master defects; per-version standards dir (standards/v1.2) |
| configuration schema | config/migration_config.json MIG-CFG-1.2 | UPGRADED | master_file/sha256/drive_url, master_known_defects, master_variants_observed, edms_governance (lifecycle evidence, RAW rename policy). MIG-CFG-1.1 kept in config/history. PROJECT_CONFIG BK-CFG-0.6 unchanged |
| multi-project input | src/project_list.py | COMPATIBLE | the 13 PROJECT_LIST fields of §03A are exactly the engine's FIELDS; WHOLE_AREA / MULTI_AREA / UNRESOLVED_SCOPE identical |
| lifecycle classifier | src/lifecycle.py (new) | NEW | LR-01…LR-06 evidence-based; HOLD is a disposition; evidence register LIFECYCLE_EVIDENCE.json (OBSERVED quotes) bound into the plan hash |
| naming engine | src/migration_planner.py `_naming_pass` | UPGRADED | RAW physical rename forbidden without an approved portability policy; three separate measures per row: physical / canonical / logical |
| governance validator | src/governance.py (new) | NEW | Z1–Z10 compliance matrix, E01–E16 checks, G23–G27 register seeds with exact catalog headers |
| migration planner | src/migration_planner.py | UPGRADED | lifecycle overlay (step 3b) after target mapping; 14 lifecycle/naming columns per plan row; policy carries edms_governance + evidence hash |
| report generator | src/pipeline.py, src/report_generator.py, src/decision_register.py | UPGRADED | package folder 10_EDMS_Governance_v1.2; G27-schema approval register; v1.2 owner decisions; workbook sheet + dashboard section |
| executor | src/migration_executor.py | UNCHANGED | sha256 `77f13b5af14be6647996e2259c405327621e1d5fb4b10ef230e7d1f64ff31789` (before this revision `77f13b5af14be6647996e2259c405327621e1d5fb4b10ef230e7d1f64ff31789`) |
| archive manager / integrity | src/archive_manager.py, src/archive_integrity.py | UNCHANGED | strict legacy archive preservation (ROOT_CHILDREN_INTACT), PRE/POST manifests, ARCHIVE_INTEGRITY gate retained |
| automated tests | tests/, tools/run_tests.py | EXTENDED | the existing 96 tests run on the active v1.2 config; 7 of them held v1.1 literals (catalog 309, version string, 21 workbook sheets, RAW rename) and were made version-aware (v1.1 assertions kept verbatim for the v1.1 branch); tests/test_v12_governance.py added; the full suite is re-run on the MIG-CFG-1.1 baseline |

## 3. Replan of the affected files

| disposition | previous plan | v1.2 plan |
|---|---|---|
| ARCHIVE_ONLY | 255 | 255 |
| COPY_BUNDLE | 1804 | 1700 |
| COPY_KEEP_ORIGINAL | 1599 | 1207 |
| COPY_RENAME | 17 | 0 |
| NEEDS_REVIEW | 51 | 564 |

- Trenching files routed to 7/…/01. Planning (RAW) in the previous plan: **466** → copies into RAW now **0**.
  The three planning-analysis packages hold 585 files; by their own documents they are lifecycle **WORK** (LR-01). 466 RAW-bound files are held (no active copy); 119 were already ARCHIVE_ONLY (unchanged). Authoritative home proposed `3. Geological Interpretation & Modeling` (adapter row 36, §10A), leaf decided by the ES3 owner; interface IF-ES3-07-01; originals archived intact.
- N031 (v1.2: field-team working path is evidence/reference only): 30 RAW-bound file(s) held by LR-07 (G26 CF-V12-05).
- RAW COPY_RENAME: previous 17 → **0**. 17 RAW files keep their exact names; their names are unsafe as path components, so they are held for a portability decision (portable names kept as logical labels).
- Naming category D: previous plan 366 rows → now 336 copies with the physical name preserved and the logical identity left unresolved (tokens not invented; not counted as canonical PASS); 30 former D rows are held by the v1.2 lifecycle rules.

## 4. Governance results

| principle | result |
|---|---|
| Z1 | PASS |
| Z2 | PASS |
| Z3 | PASS |
| Z4 | PASS |
| Z5 | PASS |
| Z6 | PASS |
| Z7 | PASS |
| Z8 | PASS_STRUCTURAL |
| Z9 | PASS |
| Z10 | PASS |

EDMS tests E01–E16: {'PASS': 13, 'NOT_RUN': 3}

## 5. Tests actually run

`python tools/run_tests.py  (python -m pytest tests -q -p no:cacheprovider)` → total 116, passed 116, failed 0, errors 0, skipped 0 (exit 0) (started 2026-12-03T07:17:35+00:00).
Baseline re-run of the same suite on `config/history/migration_config_MIG-CFG-1.1.json` → total 116, passed 107, failed 0, errors 0, skipped 9 (exit 0; skipped = plan-level v1.2 tests).

## 6. Not implemented / still open

- Folder guides (FDG-00…09), row-level lineage G05 and scientific QA are outside the migration engine (NOT_RUN).
- G25 ownership and G27 approval registers are header-only: no role mapping and no approval exist; nothing is invented.
- All 13 interfaces stay PROPOSED; SD-01/OD-01…OD-09 stay OPEN; Daily Records & Rehabilitation and Year Registers paths are not activated.
- Adoption of GDA_v1.2 itself is PENDING_APPROVAL; the plan hash binds the master sha256 recorded above.
