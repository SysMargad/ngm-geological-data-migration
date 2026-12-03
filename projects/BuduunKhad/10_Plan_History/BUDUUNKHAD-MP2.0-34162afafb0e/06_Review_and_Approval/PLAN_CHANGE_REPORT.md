# PLAN CHANGE REPORT

Previous plan (kept as history): `BUDUUNKHAD-MP2.0-45946e968004`  hash `45946e9680047bc0c5d4df0eb2c10bbcc2d07bf8dc3435be7d7ae6603e5a88bc`
Current plan: `BUDUUNKHAD-MP2.0-34162afafb0e`  hash `34162afafb0eab11eb03f8d8d70a1f11724ec20833352a3109536766280b35b4`

Both plans are NOT APPROVED. PRODUCTION_EXECUTION = NOT_AUTHORIZED.

## Totals

| metric | previous | current |
|---|---|---|
| atomic actions | 4357 | 4349 |
| executable actions | 0 | 0 |
| target folders | 826 | 826 |
| migration_action: ARCHIVE_ONLY | 255 | 255 |
| migration_action: COPY_BUNDLE | 1804 | 1804 |
| migration_action: COPY_KEEP_ORIGINAL | 1599 | 1599 |
| migration_action: COPY_RENAME | 17 | 17 |
| migration_action: NEEDS_REVIEW | 51 | 51 |
| review_status: NEEDS_REVIEW | 51 | 51 |
| review_status: PENDING_INPUT_APPROVAL | 3495 | 3495 |
| review_status: PENDING_PLAN_APPROVAL | 180 | 180 |
| naming_disposition: NOT_APPLICABLE_NO_ACTIVE_COPY | 255 | 255 |
| naming_disposition: NOT_APPLICABLE_OUT_OF_GDA_SCOPE | 59 | 59 |
| naming_disposition: REVIEW | 3412 | 3412 |

## Naming categories (current plan)

- B: 17
- C: 2978
- D: 366
- NOT_APPLICABLE: 306
- X: 59

## Per-file changes: 0 files


## Action transitions (previous -> current)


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

## Artifact hashes (SHA-256)

| artifact | previous | current |
|---|---|---|
| ARCHIVE_PLAN.csv | b843d3645ed53c0c823d32a0383ddbf9d429c3070de10a4dc77c449bcf7a345c | 32dd5a73a411455ef71618a1507d73a8ffd38ac8e879b1ecb2d7e71d32bbefce |
| EXECUTION_BATCH_PLAN.csv | f2df4d37c1b1ab5de14bca28cbd805b0c7d7ae1cef533cdea38407de3e868e06 | 5b9db26b7c4d584b89e95659e8d00c8070235709d0126181873bb60e18090361 |
| FILE_MIGRATION_PLAN.csv | cf4ada817419ce8497b844e1568d1780cba3f687fa62f92b63cd0e843f0da20e | cc69f46cee2355230c6a37daee6ee1137055eceb1842876a395d62c0a5574ddf |
| MIGRATION_ACTIONS.jsonl | 9bb3ccfdb47ce1050dc8dcbf1024c1d49ab86d9da596dfad43c977e3633f19a0 | 1f157fbe3dbb61f5621ffd705db31a43f1ee903b90223c56add7b36d1b7ee621 |
| MIGRATION_PLAN_HASH.json | d5b7b10877d6af27fa5b0ee42435297b468574180e8676f9f393ba862e6e8f5f | 799b556469dc490d34603794c913e1d4fb47fc5d012c8cd3d5dcc8e91e7b7011 |
| NEEDS_REVIEW.csv | d955baff7319078f97149bb4c452944234e30be1fbd5c25d4c609cba81c52ca8 | db661421004e6525a5bfb9388d35d2bcc672d02bf8bf27073052868ba0899ec6 |
| ROLLBACK_PLAN.csv | 5df5012f25560631d85351d829ab05170f15924d2ad80fcb66b324ec1e577d20 | 8305a65f2a6aaa818468951c4ab2e58dff64050f0f6d4441b2ec99db370f886e |
| SOURCE_PRECONDITIONS.json | 33dfa701f6ac3df7254781b5f230eea90cc1d472e7520fa2b5eb70b6c3c650e2 | 6b3289d2e7a7048a60a655131481a7aa1dd74a93a2ffcaa4559a4c53106db638 |
