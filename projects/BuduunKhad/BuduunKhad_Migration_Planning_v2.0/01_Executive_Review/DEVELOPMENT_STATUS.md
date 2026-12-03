# Development Status — 2026-12-03 (strict legacy archive preservation)

**Final state:** `MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS`. **PRODUCTION_EXECUTION = NOT_AUTHORIZED.** AI_DURING_EXECUTION = FALSE. MIGRATION_POLICY = ARCHIVE_AND_COPY.

No production Google Drive object was created, moved, renamed, copied or deleted, and no permission was changed.
Drive calls were read-only on the source: search, `get_file_metadata`, `download_file_content` (≤ 10 MB) and, in this revision, `get_file_permissions` on 10 objects.

## Current plan

| item | value |
|---|---|
| plan | `BUDUUNKHAD-MP2.0-34162afafb0e` — **NOT approved** |
| plan hash | `34162afafb0eab11eb03f8d8d70a1f11724ec20833352a3109536766280b35b4` |
| previous plans (history) | `45946e968004`, `72913705e195` (rebuilt from the uploaded copies, SHA-256 verified) and `44ec05cc5194`, both in `projects/BuduunKhad/10_Plan_History/` |
| config | project `BK-CFG-0.6`; migration `MIG-CFG-1.1` (`archive_scope = ROOT_CHILDREN_INTACT`; MIG-CFG-1.0 in `config/history/`). Every new value is PROPOSED. |
| scan | `SCAN-BUDUUNKHAD-20261203-INC01`: incremental refresh, 5 changed files, 3,726 files |
| atomic actions | 4,349, of which 0 executable |
| artifact version | `v02` for the workbook, dashboard, summaries and manifest workbook |

**Files by disposition:**

| disposition | files |
|---|---|
| COPY_BUNDLE | 1,804 |
| COPY_KEEP_ORIGINAL | 1,599 |
| COPY_RENAME | 17 |
| ARCHIVE_ONLY | 255 |
| NEEDS_REVIEW | 51 |

**Naming of copies:**

| category | before | now |
|---|---|---|
| A | 0 | 0 |
| B | 17 | 17 |
| C | 2,451 | 2,978 |
| D | 928 | **366** |
| X (non-GDA) | 59 | 59 |

**Folders:** 826 target-folder records = 1 existing anchor (source root, not created) + 825 new folders (5 archive structure + 820 active skeleton including the NEW active GDA folder; 52 re-create non-GDA folders).

**create_folder actions:** 826 = 820 in S4 + 6 in S1 (5 archive structure + 1 dated-archive container).

**Mandatory (M) catalog types:** 128 = 36 planned + 51 blocked by candidate tokens + 41 not instantiated. The 41 have a path token with no source evidence (SURVEY_ID 11, TR_ID 8, LINE_ID/PIT_ID 7, HOLE_ID 7, SESSION_ID 3, INSTRUMENT_FOLDER 4, LINE_ID 1), and these tokens are not invented.

## Strict legacy archive preservation (this revision)

- The 9 direct children of the source root (original GDA folder, domains 2–7, 2 root files) each move **intact** (one MOVE_INTACT action) into `99. Archive/01. Legacy Folder Structure/[ACTUAL_MIGRATION_DATE]/`. No archived GDA container is reconstructed; the excluded folder travels inside the GDA move (`CARRIED_INTACT_IN_PARENT_MOVE_OPAQUE`, never inspected).
- `PRE_ARCHIVE_MANIFEST.csv`: 4,258 objects (3,719 files, 531 folders, 6 native, 1 shortcut, 1 opaque excluded folder; 122 empty folders; 24 duplicate groups / 104 members). Baseline sha256 bound into both new gates, hence into the plan hash.
- New gates: S0 `PRE_ARCHIVE_SNAPSHOT` (live walk vs baseline, records PRE manifest + permission fingerprints) and S3 `ARCHIVE_INTEGRITY` (14 checks, `on_fail: STOP_EXECUTION`). S4–S7 depend on it; anything but PASS stops the run (`StopExecution`, status STOPPED).
- Permission baseline (read-only): root + 9 top-level objects all show the identical 31-principal set; the connector gives no inherited flag (UNVERIFIED; the executor re-captures with permissionDetails).
- Validator V26, readiness gate `ARCHIVE_PRESERVATION_PREPARED` = PASS. Dry run pass B: ARCHIVE_INTEGRITY PASS (4,258/4,258 MATCH, mock).
- Consequence: the active GDA becomes a NEW folder ID; bookmarks to the old GDA ID will point into the archive.
## What changed in the previous revision (45946e968004)

1. **Evidence registers:** `PROJECT_CONFIG.evidence_registers` and the `token_sources.<T>.register` lookup.
   - Keys are normalised. A key that is missing or ambiguous is never guessed.
   - `EVR-PXRF-RC-SAMPLE-DAY` has 162 keys and 0 ambiguous ones. It comes from 5 Vanta reading tables and is built by `tools/build_sample_day_register.py`.
2. **Logical-dataset identity:**
   - `equivalence_key`/`equivalence_group` treats a QField return ZIP, its unzipped folder and same-name+size re-deliveries as one event.
   - `logical_identity: NAME_SIZE_MTIME` treats byte-identical-candidate copies in two folders as one dataset.
3. **New PROPOSED naming families:**
   - NF-12: IP line packages (N041, 239 files).
   - NF-13: RC sample photos (N028, 258 files).
   - NF-14/15: Kompsat-2 scene and single scenes (N014, 31 files).
   - NF-05/06 equivalence: N025, 34 files.
   - **D: 928 → 366.** Each remaining D has a stated reason in `06_Review_and_Approval/NAMING_REDUCTION/NAMING_D_RESIDUAL_REGISTER.csv`.
4. **DR-01 checksums.** `DUPLICATE_CHECKSUM_VERIFICATION.csv` covers 24 groups and 104 members, 97 of them hashed with md5+sha256.
   - 20 groups are identical.
   - 1 group (Plan_test.gpkg, GEO-001) has **different content**. It is never merged: the GEO-001 package is held, which is why NEEDS_REVIEW rose 12 → 51.
   - 3 groups (> 10 MB) are not verified, so their primary carries the `DUPLICATE_CHECKSUM_UNVERIFIED` blocker.
5. **Native Google objects are no longer members of byte-format bundles.**
   - The UB123224 Sheets conversion matched the original CSV in all 108/108 rows.
   - That conversion is now archive-only, and the CSV+PDF pair is copied.
6. **QGIS/QField check** (`tools/qgis_dependency_check.py`, headless QGIS 4.2):
   - 100 projects; 2,022 links preserved; **0 broken by the migration**.
   - 270 links are already broken in the source and 35 are machine paths.
   - 6 live open tests ran.
   - User-profile path components are redacted to `<USER>`.
   - The results feed the `BUNDLE_VALIDATED` gate.
7. **Report reconciliation:**
   - `summaries.reconcile()` computes every count once, and every report uses it (`REPORT_RECONCILIATION.json`).
   - Folder, catalog, naming, DR-01 and D-ARCH-03 lines are now correct.
   - The stale texts "no renames planned", "no active copy" and "connector exposes no checksums" were removed.
8. **Owner workload:** 64 detailed decisions → **12 essential decisions** (`BK26_OWNER_DECISION_REGISTER_v03_MN.xlsx`, `DECISION_TRIAGE.csv`).

   | class | decisions |
   |---|---|
   | evidence-resolved (one batch) | 21 |
   | owner authorization | 5 |
   | owner information | 35 |
   | procedural | 3 |

9. **Safety:**
   - `step_plan` now snapshots the previous plan to `10_Plan_History/<plan>/` (with SHA256SUMS) before a different plan overwrites it.
   - The project identifiers that were hard-coded in core modules were removed.

## Readiness gates

| gate | status |
|---|---|
| PLAN_STRUCTURALLY_VALID | PASS (V17 WARN) |
| ARCHIVE_PRESERVATION_PREPARED | PASS |
| NAMING_COMPLIANT | FAIL: D 366 and no name approved |
| CONFIGURATION_RESOLVED | FAIL: 64 unapproved items |
| BUNDLE_VALIDATED | FAIL: GEO-001 hold (36 structural problems); 94 projects checked statically only |
| CAPABILITIES_VERIFIED | FAIL: no executor identity; the connector identity has canMove = canEdit = false |
| READY_FOR_APPROVAL | FALSE |
| APPROVED_FOR_EXECUTION | FALSE |

## Tests and dry run (actually run)

- `python tools/run_tests.py`: see `AUTOMATED_TEST_REPORT.md`. Run on 2026-12-03 after the strict-archive revision: all tests passed (7 new archive-preservation tests in `tests/test_archive_preservation.py`).
  - 11 new tests cover: the register lookup, ambiguous or missing register keys, a withdrawn register, NAME_SIZE_MTIME identity, event equivalence, the native object in a bundle, the DR-01 identical/different/unmeasured cases, the plan-history snapshot, and the link-check gate.
- Dry run (mock):
  - Pass A: HOLD at the capability gate, 0 mutations.
  - Pass B (capabilities simulated): 4,349/4,349, audit PASS, ARCHIVE_INTEGRITY PASS.
- Report reconciliation: PASS. Manifest: PASS.

## Known limitations

- 3 DR-01 groups (> 10 MB) cannot be hashed through the connector. The executor must verify their md5 or HOLD.
- The incremental refresh cannot detect deletions or moves out of the tree. A full re-scan is required before snapshot approval.
- No executing identity is configured, so executor capabilities are unverified.
- Live QGIS opening was run for 6 of 100 projects. The rest were checked statically.
- The local planning ZIP of plan 72913705 was overwritten. Its key artifacts are preserved in history and on Drive.
