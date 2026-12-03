# Development Status — 2026-12-03 (QA/QC naming correction)

**Final state:** `MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS`. **PRODUCTION_EXECUTION = NOT_AUTHORIZED.** AI_DURING_EXECUTION = FALSE.

No Google Drive object has been created, moved, renamed, copied or deleted, and no permission was changed. The only Drive calls in this
revision were read-only metadata reads (`get_file_metadata` on the source root and its ancestors).

## Current plan

| item | value |
|---|---|
| plan | `BUDUUNKHAD-MP2.0-72913705e195` — **NOT approved** |
| plan hash | `72913705e195eee34d3ef34409138fd4a8fb61cdd7beecec8f45410cdd6e60f7` |
| previous plan (history) | `BUDUUNKHAD-MP2.0-44ec05cc5194` → `projects/BuduunKhad/10_Plan_History/BUDUUNKHAD-MP2.0-44ec05cc5194/` (+ SHA256SUMS) |
| config | `BK-CFG-0.5` (previous `BK-CFG-0.4` in `config/history/`) — every new value PROPOSED |
| atomic actions | 4,392, executable 0 |
| target folders | 826 (484 dynamic templates unresolved, none invented) |
| change report | `06_Review_and_Approval/PLAN_CHANGE_REPORT.md` (+ detail CSV) |

**Files by disposition:** COPY_BUNDLE 1,839 · COPY_KEEP_ORIGINAL 1,599 · COPY_RENAME 17 · ARCHIVE_ONLY 259 · NEEDS_REVIEW 12 (was 384).

## Readiness gates (`05_Migration_Plan/READINESS_STATUS.json`)

| gate | status | why |
|---|---|---|
| PLAN_STRUCTURALLY_VALID | PASS | V01–V25 pass (V17 capability WARN) |
| NAMING_COMPLIANT | **FAIL** | GDA copies 3,396: A 0 · B 17 · C 2,451 · **D 928**; no A/B/C name approved yet; 0 consistency errors |
| CONFIGURATION_RESOLVED | **FAIL** | 60 unapproved config items; 3,436 copies use candidate tokens; classification rules unapproved |
| BUNDLE_VALIDATED | **FAIL** | structure checked; QGIS/QField openability NOT_TESTED; 3 UB123224 files in review |
| CAPABILITIES_VERIFIED | **FAIL** | no executor identity configured; connector identity reports canMove/canEdit = false (not executor evidence) |
| READY_FOR_APPROVAL | FALSE | |
| APPROVED_FOR_EXECUTION | FALSE | only the owner can approve (approve-snapshot) |

## What changed in this revision

1. **§04A naming audit** (`src/naming_audit.py`, project-agnostic): every planned active copy gets exactly one category: A existing compliant, B standardize (COPY_RENAME), C preserve under a *validated* source profile with a controlled logical name, D hold (NAMING_HOLD blocker), or X for non-GDA copies, which are outside §04A.
   - Rule profiles are validated against the file format.
   - Linked bundles are never renamed per member.
   - Source revision strings (v1.0, R3, FINAL) are never translated.
   - Logical names must be unique (otherwise D).
   - Registers: FILE_NAMING_AUDIT, FILE_RENAME_PLAN, SOURCE_EXCEPTION_REGISTER, CONTROLLED_LOGICAL_NAME_REGISTER, NAMING_RULE_COVERAGE.
2. **Naming families NF-01…NF-11** (PROJECT_CONFIG, PROPOSED). Each is evidence-backed and covers a homogeneous group:
   - QField return packages and ZIPs;
   - the shared pit QField archive;
   - the QField master package and the trench planning run packages (both carry their own manifests);
   - other QGIS packages;
   - SGS certificates;
   - Vanta pXRF exports;
   - daily field reports (B, superseding 17 name overrides).
3. **NEEDS_REVIEW 384 → 12.**
   - IP instrument: 252 files now carry the concrete `Elrec Pro` folder from TA-INST-IP-01 (PROPOSED). 6 of 26 .bin headers read "Elrec Pro".
   - DR-01 duplicate re-uploads: 104 files. 24 primaries are copied, each with an md5 group check and blocked until approved. 80 secondaries are archive-only and never deleted.
4. **D-ARCH-02 evidence reviewed.** The user approved *archiving* domains 2–7 and root files. Archive-only (no active copy) was never asked or approved.
   - New decision **D-ARCH-03 = RECREATE_ACTIVE_STRUCTURE (PROPOSED)**: the 59 non-GDA files are copied to identical relative paths and all non-GDA folders are re-created.
   - Only an APPROVED `ARCHIVE_ONLY_NO_ACTIVE` removes them.
5. **Path portability** (`PATH_PORTABILITY_REPORT.csv`). Of 3,455 active copies, measured from the Exploration Stage root:
   - 1,476 are longer than 260 characters, 283 are 241–260, and 1,696 are 240 or less.
   - 497 are already longer than 260 characters in the source today.
   - Drive for desktop adds the `G:\Shared drives\<name>\4. NGM\…\Buduun khad\` prefix: 3,297 exceed 260 at minimum.
   - Archived originals: 1,323 are longer than 260 characters from the root.
   - Remedies are environment-side (long paths, short mount, API-only) or an approved adapter. No master names are shortened.
6. **Owner decision register v02** (`BK26_OWNER_DECISION_REGISTER_v02.xlsx`): 63 decisions grouped by root cause. Only the yellow "User decision" column is read back.
7. **Validation V25** (naming consistency and logical-name uniqueness).
8. **Package additions:** MIGRATION_ACTION_SCHEMA, RULE_CANDIDATES.json, readiness status, and workbook sheets 19–21.
9. **Fixes found by tests:**
   - Rollback now quarantines objects created inside existing folders. A root-level copy previously blocked the restore.
   - An unapproved archive-only proposal no longer removes active domains.

## Test and dry-run results (actually run)

- `python tools/run_tests.py`: **78 passed, 0 failed**. 15 new tests: the naming audit, V25, rename plan, DR-01 end to end, readiness, and D-ARCH-03 variants.
- `python main.py run-all` → dry run on the mock built from the inventory:
  - Pass A (capabilities as inventoried): HOLD at the capability gate, 0 mutations.
  - Pass B (capabilities simulated): 4,392/4,392 actions, 0 originals missing, 0 names changed, count reconciliation PASS.
- Report: reconciliation PASS, manifest PASS, 21 workbook sheets.

## Open decisions (see the register)

- Project identity candidates.
- Token assignments: DATE, SURVEY_ID, HIST_SURVEY_ID, LINE_ID, SUBMISSION_ID, including 260717-4 vs 260617-4.
- Path aliases and laboratory codes.
- Naming families NF-01…11 and the v01/001 allocation policy.
- 33 D groups.
- DR-01.
- IP instrument.
- 5 remaining review groups.
- D-ARCH-03.
- 73 classification rules.
- Path portability.
- Executor identity and capabilities.
- Migration date.
- A source refresh: the root modifiedTime of 2026-12-03 is later than the scan.
- Plan hash.

## Known limitations

- No checksums via the connector. DR-01 and byte verification need the Drive API at execution time.
- QGIS/QField openability is not tested.
- The shared drive name is not readable by the connector, so Drive-for-desktop lengths are minimums.
- The master contains two `_HANDOVER` header sets. The §11 set is used.
