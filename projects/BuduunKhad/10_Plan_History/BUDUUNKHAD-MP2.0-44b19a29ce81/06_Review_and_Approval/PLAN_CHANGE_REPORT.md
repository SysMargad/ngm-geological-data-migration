# PLAN CHANGE REPORT

Previous plan (kept as history): `BUDUUNKHAD-MP2.0-34162afafb0e`  hash `34162afafb0eab11eb03f8d8d70a1f11724ec20833352a3109536766280b35b4`
Current plan: `BUDUUNKHAD-MP2.0-01e1fe118cc1`  hash `01e1fe118cc162bf1b2b7875b92057586a5d22f3546fcc303699ebfda927ab1b`

Both plans are NOT APPROVED. PRODUCTION_EXECUTION = NOT_AUTHORIZED.

## Totals

| metric | previous | current |
|---|---|---|
| atomic actions | 4349 | 3799 |
| executable actions | 0 | 0 |
| target folders | 826 | 754 |
| migration_action: ARCHIVE_ONLY | 255 | 255 |
| migration_action: COPY_BUNDLE | 1804 | 1700 |
| migration_action: COPY_KEEP_ORIGINAL | 1599 | 1237 |
| migration_action: COPY_RENAME | 17 | 0 |
| migration_action: NEEDS_REVIEW | 51 | 534 |
| review_status: NEEDS_REVIEW | 51 | 534 |
| review_status: PENDING_INPUT_APPROVAL | 3495 | 3012 |
| review_status: PENDING_PLAN_APPROVAL | 180 | 180 |
| naming_disposition: NOT_APPLICABLE_NO_ACTIVE_COPY | 255 | 255 |
| naming_disposition: NOT_APPLICABLE_OUT_OF_GDA_SCOPE | 59 | 59 |
| naming_disposition: REVIEW | 3412 | 3412 |

## Naming categories (current plan)

- C: 2512
- D: 366
- NOT_APPLICABLE: 789
- X: 59

## Per-file changes: 483 files

- migration_action: 483
- target_folder_path: 483
- proposed_physical_filename: 483
- controlled_logical_filename: 483
- review_status: 483

## Action transitions (previous -> current)

- COPY_KEEP_ORIGINAL -> NEEDS_REVIEW: 362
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

## Artifact hashes (SHA-256)

| artifact | previous | current |
|---|---|---|
| ARCHIVE_PLAN.csv | 32dd5a73a411455ef71618a1507d73a8ffd38ac8e879b1ecb2d7e71d32bbefce | 32dd5a73a411455ef71618a1507d73a8ffd38ac8e879b1ecb2d7e71d32bbefce |
| EXECUTION_BATCH_PLAN.csv | 5b9db26b7c4d584b89e95659e8d00c8070235709d0126181873bb60e18090361 | d63c5e1712b56b1fe87ea4acca6a6f4a556cd13176d3bb73082787755eec34da |
| FILE_MIGRATION_PLAN.csv | cc69f46cee2355230c6a37daee6ee1137055eceb1842876a395d62c0a5574ddf | 41f05323730c598f24b6be7d6bf637d8d2e61d09ecafc851324aa040edfea5b3 |
| MIGRATION_ACTIONS.jsonl | 1f157fbe3dbb61f5621ffd705db31a43f1ee903b90223c56add7b36d1b7ee621 | 1fdc768653db16de065b64dc2c65879a77240b2e136ce638673c03956c965cba |
| MIGRATION_PLAN_HASH.json | 799b556469dc490d34603794c913e1d4fb47fc5d012c8cd3d5dcc8e91e7b7011 | cc67a5f23b96076d1686db1b46a20510835215f123a8636d903262083108fa9d |
| NEEDS_REVIEW.csv | db661421004e6525a5bfb9388d35d2bcc672d02bf8bf27073052868ba0899ec6 | 8d6fb64ee9aac4ebae8395334c52f027245b1151a5904f3686ba1080d721e4aa |
| ROLLBACK_PLAN.csv | 8305a65f2a6aaa818468951c4ab2e58dff64050f0f6d4441b2ec99db370f886e | 28378a0cea54740498d4c5f4f1e7b1a19ac6ba328feb63f5e2dea3a517c4085f |
| SOURCE_PRECONDITIONS.json | 6b3289d2e7a7048a60a655131481a7aa1dd74a93a2ffcaa4559a4c53106db638 | e012ebcd7606d3d72591061d60ae4c8fe8b4fcacf2582f4a0e22b0a4a5bc1346 |
