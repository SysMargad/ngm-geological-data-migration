# PLAN CHANGE REPORT

Previous plan (kept as history): `BUDUUNKHAD-MP2.0-72913705e195`  hash `72913705e195eee34d3ef34409138fd4a8fb61cdd7beecec8f45410cdd6e60f7`
Current plan: `BUDUUNKHAD-MP2.0-45946e968004`  hash `45946e9680047bc0c5d4df0eb2c10bbcc2d07bf8dc3435be7d7ae6603e5a88bc`

Both plans are NOT APPROVED. PRODUCTION_EXECUTION = NOT_AUTHORIZED.

## Totals

| metric | previous | current |
|---|---|---|
| atomic actions | 4392 | 4357 |
| executable actions | 0 | 0 |
| target folders | 826 | 826 |
| migration_action: ARCHIVE_ONLY | 259 | 255 |
| migration_action: COPY_BUNDLE | 1839 | 1804 |
| migration_action: COPY_KEEP_ORIGINAL | 1599 | 1599 |
| migration_action: COPY_RENAME | 17 | 17 |
| migration_action: NEEDS_REVIEW | 12 | 51 |
| review_status: NEEDS_REVIEW | 12 | 51 |
| review_status: PENDING_INPUT_APPROVAL | 3535 | 3495 |
| review_status: PENDING_PLAN_APPROVAL | 179 | 180 |
| naming_disposition: NOT_APPLICABLE_NO_ACTIVE_COPY | 259 | 255 |
| naming_disposition: NOT_APPLICABLE_OUT_OF_GDA_SCOPE | 59 | 59 |
| naming_disposition: REVIEW | 3408 | 3412 |

## Naming categories (current plan)

- B: 17
- C: 2978
- D: 366
- NOT_APPLICABLE: 306
- X: 59

## Per-file changes: 579 files

- controlled_logical_filename: 573
- migration_action: 45
- target_folder_path: 39
- proposed_physical_filename: 39
- review_status: 45
- naming_disposition: 6

## Action transitions (previous -> current)

- COPY_KEEP_ORIGINAL -> COPY_KEEP_ORIGINAL: 423
- COPY_BUNDLE -> COPY_BUNDLE: 111
- COPY_BUNDLE -> NEEDS_REVIEW: 37
- ARCHIVE_ONLY -> NEEDS_REVIEW: 5
- NEEDS_REVIEW -> COPY_BUNDLE: 2
- NEEDS_REVIEW -> ARCHIVE_ONLY: 1

## Why

- Final pre-migration correction 2026-12-03 (config BK-CFG-0.6, everything new is PROPOSED)
- Incremental source refresh SCAN-BUDUUNKHAD-20261203-INC01: 5 files changed after the 2026-12-02 scan (SOURCE_CHANGE_REGISTER.csv)
- Evidence register EVR-PXRF-RC-SAMPLE-DAY (Vanta reading tables) + families NF-12 IP lines, NF-13 RC photos, NF-14/15 satellite scenes
- NF-05/06 event equivalence: a QField return ZIP, its unzipped folder and same-name+size re-deliveries share one logical dataset
- DR-01 checksum register: 20 groups identical, Plan_test.gpkg (GEO-001) content differs -> not merged (GEO-001 bundle on hold), 3 groups >10 MB unverified
- Native Google conversions are no longer members of byte-format bundles (UB123224 Sheets conversion -> archive only, CSV+PDF pair copied)

## Artifact hashes (SHA-256)

| artifact | previous | current |
|---|---|---|
| ARCHIVE_PLAN.csv | — | b843d3645ed53c0c823d32a0383ddbf9d429c3070de10a4dc77c449bcf7a345c |
| EXECUTION_BATCH_PLAN.csv | — | f2df4d37c1b1ab5de14bca28cbd805b0c7d7ae1cef533cdea38407de3e868e06 |
| FILE_MIGRATION_PLAN.csv | 5b5e3ef1d4b2d93afb18bc5f6f502ebd55266583b824f455fbfa5641ce2c40e5 | cf4ada817419ce8497b844e1568d1780cba3f687fa62f92b63cd0e843f0da20e |
| MIGRATION_ACTIONS.jsonl | de085d0992733080c569f5be506df744f939819279791fccd371bd9a20e56448 | 9bb3ccfdb47ce1050dc8dcbf1024c1d49ab86d9da596dfad43c977e3633f19a0 |
| MIGRATION_PLAN_HASH.json | 53dece6011a2be0a32f6accb1046a9aaed310f665bef382d96cb499de99f5fc0 | d5b7b10877d6af27fa5b0ee42435297b468574180e8676f9f393ba862e6e8f5f |
| NEEDS_REVIEW.csv | 1f68e53ac5bbca27f8eb7487991fcdc6eef701f1656382dc2879a7353d5ac171 | d955baff7319078f97149bb4c452944234e30be1fbd5c25d4c609cba81c52ca8 |
| ROLLBACK_PLAN.csv | 4e121b9a19e7ab6ea61b15b1f8066c331e65ce6f239157f9872dc765149dd883 | 5df5012f25560631d85351d829ab05170f15924d2ad80fcb66b324ec1e577d20 |
| SOURCE_PRECONDITIONS.json | — | 33dfa701f6ac3df7254781b5f230eea90cc1d472e7520fa2b5eb70b6c3c650e2 |
