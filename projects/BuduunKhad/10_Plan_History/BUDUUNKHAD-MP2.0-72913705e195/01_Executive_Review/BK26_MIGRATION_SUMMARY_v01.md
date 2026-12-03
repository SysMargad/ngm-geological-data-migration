# BK26 — Geological Data Migration Planning Summary (v01)

**Final state:** `MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS` · **PRODUCTION_EXECUTION = NOT_AUTHORIZED** · **AI_DURING_EXECUTION = FALSE**

- Plan version `BUDUUNKHAD-MP2.0-72913705e195`; plan hash `72913705e195eee34d3ef34409138fd4a8fb61cdd7beecec8f45410cdd6e60f7`.
- Plan validation: **PLAN_VALID** (FAIL 0, WARN 1). Approval state: NOT_APPROVED.
- Package file prefix: `BK26`. Approved campaign project code used for package filenames.

## Source inventory (read-only)
- Source root `1J7dSPgkwnTANiZugTwUvgk-s4djaqeqo` scanned via DRIVE_CONNECTOR_EXPORT (scan `SCAN-BUDUUNKHAD-20261202-01`, coverage COMPLETE).
- Accessible folders: **531**; accessible files: **3726**; known size **15.32 GiB**; unknown-size (native Google) objects: 1.
- Listing completeness: every non-excluded folder has a verified complete listing.
- Top-level folders scanned: 1. Geological Data Acquisition, 2. Geological Data Management, 3. Geological Interpretation & Modeling, 4. Resource Definition, 5. Metallurgy - Geotech - Hydro, 6. Exploration Reporting, 7. Project Management.
- Excluded roots: 1 (recorded by ID only; descendants not inspected; shortcuts recorded, never followed).

## Classification and review
- Deterministic coverage: **3726 / 3726 (100.0%)**.
- Methods: DETERMINISTIC_RULE 3726.
- AI-assisted: 0 approved; 20 AI proposals stored as AI_PROPOSED_NOT_APPROVED (they do not change the plan).
- Dispositions: COPY_BUNDLE 1839, COPY_KEEP_ORIGINAL 1599, ARCHIVE_ONLY 259, COPY_RENAME 17, NEEDS_REVIEW 12.
- Human review workload: **12 files** (NEEDS_REVIEW). Main causes:
  - Rule review reason: HRRG concentrate mineralogy: 5
  - Bundle split risk (bundle kept together for review): 3
  - Rule review reason: Source publication/author/year not stated in the image; HIST_SURVEY_ID: 2
  - Rule review reason: r_fused.tif: 1
  - Rule review reason: Pit line not legible on the scan; LINE_ID not assigned.: 1

## Target structure, naming, storage
- Planned target folders: **824**; dynamic templates left unresolved (not invented): 484.
- Mandatory registers: 87 of 128 instantiable; the remainder is blocked by unresolved or unapproved tokens.
- Naming, files planned for copy: REVIEW 3396, NOT_APPLICABLE_OUT_OF_GDA_SCOPE 59 — reasons: [C] 2451, [D] 928, [X] 59, [B] 17. Physical names are preserved (no renames planned); controlled logical names stay unresolved until project tokens and source-exception profiles are approved. Hard naming failures: 0.
- New storage for copies: **14.39 GiB** (Archive + Copy keeps the originals intact; nothing is deleted).
- Bundles: 307; duplicate-candidate files: 1405 (UNVERIFIED: the connector exposes no checksums).

## Dry run (mock only, no Drive calls)
- A_CAPABILITIES_AS_INVENTORIED: status HOLD, 2/4392 actions, audit None.
- B_CAPABILITIES_SIMULATED_GRANTED: status COMPLETED, 4392/4392 actions, audit PASS.

## Tests
- `python tools/run_tests.py  (python -m pytest tests -q -p no:cacheprovider)` — 78 tests: 78 passed, 0 failed, 0 errors, 0 skipped (2026-12-03T03:40:04+00:00).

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
- [HIGH] laboratories[].lab_folder: Approve LAB_FOLDER/LAB_CODE for SGS (observed) and the mineralogy laboratory (HRRG).
- [HIGH] capabilities: Connector reports canMoveItemWithinDrive=false/canEdit=false for the session identity; archive relocation and copy capability must be verified with the executing identity before approval.
- Naming adapter NA-WA-01 (AREA_CODE → OMIT_AREA_CODE): APPROVED
- Naming adapter NA-WA-02 (AREA_ID → AREA_ID_TO_PROJECT_CODE): APPROVED
- Decision D-ARCH-02: APPROVED = ARCHIVE_INTACT. Non-GDA domains 2–7 and root files move intact into the dated legacy archive (no active copy).
- Migration date, executing identity capabilities (move/copy/create in the Shared Drive) and plan-hash approval.

## Readiness
The plan is generated and validated, but it is **not approved**. All actions carry blockers, and 0 actions are executable.
No Google Drive object was created, moved, renamed, copied or deleted, and no permissions were changed.
Execution requires: an approved execution policy, an approved immutable snapshot, and the operator-supplied plan hash.
