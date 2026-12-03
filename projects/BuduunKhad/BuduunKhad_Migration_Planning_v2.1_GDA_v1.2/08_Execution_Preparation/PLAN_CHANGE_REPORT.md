# PLAN CHANGE REPORT

Previous plan (kept as history): `BUDUUNKHAD-MP2.0-34162afafb0e`  hash `34162afafb0eab11eb03f8d8d70a1f11724ec20833352a3109536766280b35b4`
Current plan: `BUDUUNKHAD-MP2.0-0c4f6ef8eff6`  hash `0c4f6ef8eff6cd54dd9ecc6dd9041469ef70dfd310a97a118c1b67107a9f7348`

Both plans are NOT APPROVED. PRODUCTION_EXECUTION = NOT_AUTHORIZED.

## Totals

| metric | previous | current |
|---|---|---|
| atomic actions | 4349 | 3769 |
| executable actions | 0 | 0 |
| target folders | 826 | 754 |
| migration_action: ARCHIVE_ONLY | 255 | 255 |
| migration_action: COPY_BUNDLE | 1804 | 1700 |
| migration_action: COPY_KEEP_ORIGINAL | 1599 | 1207 |
| migration_action: COPY_RENAME | 17 | 0 |
| migration_action: NEEDS_REVIEW | 51 | 564 |
| review_status: NEEDS_REVIEW | 51 | 564 |
| review_status: PENDING_INPUT_APPROVAL | 3495 | 2982 |
| review_status: PENDING_PLAN_APPROVAL | 180 | 180 |
| naming_disposition: NOT_APPLICABLE_NO_ACTIVE_COPY | 255 | 255 |
| naming_disposition: NOT_APPLICABLE_OUT_OF_GDA_SCOPE | 59 | 59 |
| naming_disposition: REVIEW | 3412 | 3412 |

## Naming categories (current plan)

- C: 2512
- D: 336
- NOT_APPLICABLE: 819
- X: 59

## Per-file changes: 513 files

- migration_action: 513
- target_folder_path: 513
- proposed_physical_filename: 513
- controlled_logical_filename: 483
- review_status: 513

## Action transitions (previous -> current)

- COPY_KEEP_ORIGINAL -> NEEDS_REVIEW: 392
- COPY_BUNDLE -> NEEDS_REVIEW: 104
- COPY_RENAME -> NEEDS_REVIEW: 17

## Why

- Final pre-migration correction 2026-12-03 (config BK-CFG-0.6, everything new is PROPOSED)
- Incremental source refresh SCAN-BUDUUNKHAD-20261203-INC01: 5 files changed after the 2026-12-02 scan (SOURCE_CHANGE_REGISTER.csv)
- Evidence register EVR-PXRF-RC-SAMPLE-DAY (Vanta reading tables) + families NF-12 IP lines, NF-13 RC photos, NF-14/15 satellite scenes
- NF-05/06 event equivalence: a QField return ZIP, its unzipped folder and same-name+size re-deliveries share one logical dataset
- DR-01 checksum register: 20 groups identical, Plan_test.gpkg (GEO-001) content differs -> not merged (GEO-001 bundle on hold), 3 groups >10 MB unverified
- Native Google conversions are no longer members of byte-format bundles (UB123224 Sheets conversion -> archive only, CSV+PDF pair copied)
- Strict legacy archive preservation: the original GDA folder now moves intact (folder ID kept); the archive no longer re-creates a GDA container.
- New gates PRE_ARCHIVE_SNAPSHOT (S0) and ARCHIVE_INTEGRITY (S3, STOP on failure); every active folder/register/copy action depends on it.
- PRE_ARCHIVE_MANIFEST.csv, POST_ARCHIVE_MANIFEST.csv and ARCHIVE_INTEGRITY_STATUS.json added; validator check V26.
- GDA Master v1.2 compatibility replan 2026-12-03 (MIG-CFG-1.2): master GDA_v1.2 (1JV4a…, sha256 92fb11f6…), EDMS lifecycle overlay, RAW physical names preserved, governance registers G23–G27; MIG-CFG-1.1 kept in config/history
- GDA_v1.2 §02A/N031/§14.3: RAW targets under 3/01. Raw Data Collection/[YEAR]/06. Field-Team Working Products (legacy field-working branch, evidence/reference only in v1.2) are held by LR-07; each product must be classified and active derivatives routed to WORK after a G26 decision (CF-V12-05).

## Artifact hashes (SHA-256)

| artifact | previous | current |
|---|---|---|
| ARCHIVE_PLAN.csv | 32dd5a73a411455ef71618a1507d73a8ffd38ac8e879b1ecb2d7e71d32bbefce | 32dd5a73a411455ef71618a1507d73a8ffd38ac8e879b1ecb2d7e71d32bbefce |
| EXECUTION_BATCH_PLAN.csv | 5b9db26b7c4d584b89e95659e8d00c8070235709d0126181873bb60e18090361 | f14471b90903fc87befd37e8209f8aefe3fb54fe0f1aaf7c0040aa0d538abc63 |
| FILE_MIGRATION_PLAN.csv | cc69f46cee2355230c6a37daee6ee1137055eceb1842876a395d62c0a5574ddf | a6fccdd0234a9dbb2e2465bce2caeb5a87fd40817116ebb019adc007845f839a |
| MIGRATION_ACTIONS.jsonl | 1f157fbe3dbb61f5621ffd705db31a43f1ee903b90223c56add7b36d1b7ee621 | 97517a0d6ce087d452288a841a22f09cde92a92e54c853a4de607e7d4cb138de |
| MIGRATION_PLAN_HASH.json | 799b556469dc490d34603794c913e1d4fb47fc5d012c8cd3d5dcc8e91e7b7011 | 1de8130b352236e88df373cd338cecea00d49113adea9e5e0527a5bb1b2b6660 |
| NEEDS_REVIEW.csv | db661421004e6525a5bfb9388d35d2bcc672d02bf8bf27073052868ba0899ec6 | 62242451d4221db640024e2898fa1e86a24a49991ebe9a3902621e43db88f324 |
| ROLLBACK_PLAN.csv | 8305a65f2a6aaa818468951c4ab2e58dff64050f0f6d4441b2ec99db370f886e | d83eda3e27bcb232cb931f4986f12730ff3ea5ecbf224c5ffd72d64ff5509389 |
| SOURCE_PRECONDITIONS.json | 6b3289d2e7a7048a60a655131481a7aa1dd74a93a2ffcaa4559a4c53106db638 | bc2fcfffa0936923426a26f54875b2955cefc6ffabef6b70521ffe6939fbb6a3 |
