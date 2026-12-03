# BK26 — Geological Data Migration Planning Summary (v01)

**Final state:** `MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS` · **PRODUCTION_EXECUTION = NOT_AUTHORIZED** · **AI_DURING_EXECUTION = FALSE**

- Plan version `BUDUUNKHAD-MP2.0-0c4f6ef8eff6`; plan hash `0c4f6ef8eff6cd54dd9ecc6dd9041469ef70dfd310a97a118c1b67107a9f7348`.
- Plan validation: **PLAN_VALID** (FAIL 0, WARN 1). Approval state: NOT_APPROVED.
- Package file prefix: `BK26`. Approved campaign project code used for package filenames.

## Source inventory (read-only)
- Source root `1J7dSPgkwnTANiZugTwUvgk-s4djaqeqo` scanned via DRIVE_CONNECTOR_EXPORT (scan `SCAN-BUDUUNKHAD-20261203-INC01`, coverage COMPLETE).
- Accessible folders: **531**; accessible files: **3726**; known size **15.32 GiB**; unknown-size (native Google) objects: 1.
- Listing completeness: every non-excluded folder has a verified complete listing.
- Top-level folders scanned: 1. Geological Data Acquisition, 2. Geological Data Management, 3. Geological Interpretation & Modeling, 4. Resource Definition, 5. Metallurgy - Geotech - Hydro, 6. Exploration Reporting, 7. Project Management.
- Excluded roots: 1 (recorded by ID only; descendants not inspected; shortcuts recorded, never followed).

## Classification and review
- Deterministic coverage: **3726 / 3726 (100.0%)**.
- Methods: DETERMINISTIC_RULE 3726.
- AI-assisted: 0 approved; 20 AI proposals stored as AI_PROPOSED_NOT_APPROVED (they do not change the plan).
- Dispositions: COPY_BUNDLE 1700, COPY_KEEP_ORIGINAL 1207, NEEDS_REVIEW 564, ARCHIVE_ONLY 255.
- Human review workload: **564 files** (NEEDS_REVIEW). Main causes:
  - Rule review reason: LIFECYCLE_HOLD[LR-01]: 464
  - Rule review reason: LIFECYCLE_HOLD[LR-07]: 30
  - Rule review reason: DUPLICATE_PRIMARY: 20
  - Rule review reason: RAW_SOURCE_NAME_PRESERVED: 17
  - Bundle split risk (bundle kept together for review): 16
  - Rule review reason: DUPLICATE_CONTENT_DIFFERS: 6
  - Rule review reason: HRRG concentrate mineralogy: 5
  - Rule review reason: Source publication/author/year not stated in the image; HIST_SURVEY_ID: 2
  - Path length/portability exception pending: 2
  - Rule review reason: r_fused.tif: 1
  - Other rule-specific review reasons: 1

## Target structure, naming, storage
- Target folder records **754** = 1 existing anchors (not created) + **753** new (5 archive structure + 748 active skeleton, of which 52 re-create non-GDA folders). create_folder actions 754 = S4 748 + S1 6 (5 archive structure + 1 dated-archive containers).
- Dynamic templates left unresolved (not invented): 484.
- Mandatory (M) catalog types: **133** = 41 planned (pending plan approval) + 51 planned but blocked by candidate tokens + **41 not instantiated** (their path token has no source evidence and is not invented: SURVEY_ID 11, TR_ID 8, LINE_ID,PIT_ID 7, HOLE_ID 7, SESSION_ID 3, INSTRUMENT_FOLDER 2, INSTRUMENT_FOLDER,SURVEY_ID 2, LINE_ID 1).
- Naming of planned copies (§04A): A 0, B 0, C 2512, D 336, X 59. B = 0 files copied under a standardized name (COPY_RENAME; original kept in the archive); C = physical name preserved under a validated profile with a controlled logical name; D = NAMING_HOLD; X = non-GDA copies (outside §04A).
- Naming, files planned for copy: REVIEW 2848, NOT_APPLICABLE_OUT_OF_GDA_SCOPE 59 — reasons: [C] 2512, [D] 336, [X] 59. No name is approved yet; every controlled logical name stays PROPOSED until the owner approves tokens and families.
- New storage for copies: **14.12 GiB** (Archive + Copy keeps the originals intact; nothing is deleted).
- Bundles: 307; duplicate-candidate files: 1405.
- DR-01 duplicates: 23 primaries, 75 secondaries (archive only). md5 measured before planning (DUPLICATE_CHECKSUM_VERIFICATION.csv); unmeasured groups carry DUPLICATE_CHECKSUM_UNVERIFIED, content-differing groups are not merged (review).
- **Strict legacy archive preservation:** the 9 direct children of the source root (original GDA folder included) move intact into the dated archive; IDs, names, paths, parent-child links, empty folders, duplicates, native objects and the excluded folder are preserved. PRE_ARCHIVE_MANIFEST: 4258 objects. No active folder/register/copy action runs before ARCHIVE_INTEGRITY = PASS; any other result stops execution.

## Dry run (mock only, no Drive calls)
- A_CAPABILITIES_AS_INVENTORIED: status HOLD, 2/3769 actions, audit None.
- B_CAPABILITIES_SIMULATED_GRANTED: status COMPLETED, 3769/3769 actions, audit PASS.

## Tests
- `python tools/run_tests.py  (python -m pytest tests -q -p no:cacheprovider)` — 116 tests: 116 passed, 0 failed, 0 errors, 0 skipped (2026-12-03T07:18:09+00:00).

## Unresolved issues / approvals required
- [BLOCKER] project_key: Approve project_key (candidate 'BUDUUNKHAD', evidence PROPOSED_FROM_PROJECT_NAME).
- [BLOCKER] project_name: Approve project_name (candidate 'Buduun Khad (Бүдүүн хад)', evidence STATED_IN_DOCUMENT).
- [BLOCKER] project_abbr: Approve project_abbr (candidate 'BK', evidence STATED_IN_DOCUMENT_CONFLICTING_ALIASES_BKH_BH).
- [BLOCKER] license_id: Approve license_id (candidate 'XV-023222', evidence STATED_IN_DOCUMENT).
- [BLOCKER] campaigns[0].year: Approve campaign year (candidate '2026', evidence STATED_IN_DOCUMENT).
- [HIGH] historical_surveys: Register HIST_SURVEY_IDs for legacy maps/reports (SP07).
- [HIGH] remote_surveys: Register remote-sensing SURVEY_IDs (ASTER, Sentinel-2, Google imagery, KOMPSAT-2).
- [HIGH] geophysics_surveys: Register IP and MagArrow SURVEY_IDs and the IP INSTRUMENT_FOLDER.
- [HIGH] submissions: Register laboratory SUBMISSION_IDs (UB job numbers are lab IDs, not submission IDs).
- [HIGH] pit_register: Provide approved PIT_ID / LINE_ID register for shurf data (WHOLE_AREA: no subarea; existing pit IDs preserved, AREA_ID only via adapter NA-WA-02).
- [HIGH] trench_register: Trenches observed only as plans (not excavated); confirm authoritative plan and trench IDs.
- [HIGH] field_returns: Register QField return packages (date, operator code).
- [HIGH] laboratories[].lab_folder: Approve LAB_FOLDER/LAB_CODE for: SGS, HRRG.
- [HIGH] capabilities: Connector reports canMoveItemWithinDrive=false/canEdit=false for the session identity; archive relocation and copy capability must be verified with the executing identity before approval.
- Naming adapter NA-WA-01 (AREA_CODE → OMIT_AREA_CODE): APPROVED
- Naming adapter NA-WA-02 (AREA_ID → AREA_ID_TO_PROJECT_CODE): APPROVED
- Decision D-ARCH-02: APPROVED = ARCHIVE_INTACT (originals of non-GDA domains 2–7 and root files move intact into the dated archive). D-ARCH-03 = RECREATE_ACTIVE_STRUCTURE (PROPOSED): non-GDA files are copied to identical relative paths and non-GDA folders are re-created in the active structure; only an APPROVED ARCHIVE_ONLY_NO_ACTIVE removes them.
- Migration date, executing identity capabilities (move/copy/create in the Shared Drive) and plan-hash approval.

## Readiness
The plan is generated and validated, but it is **not approved**. All actions carry blockers, and 0 actions are executable.
No Google Drive object was created, moved, renamed, copied or deleted, and no permissions were changed.
Execution requires: an approved execution policy, an approved immutable snapshot, and the operator-supplied plan hash.
