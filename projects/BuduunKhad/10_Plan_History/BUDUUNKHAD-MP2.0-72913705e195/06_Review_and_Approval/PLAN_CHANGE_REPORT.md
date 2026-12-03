# PLAN CHANGE REPORT

Previous plan (kept as history): `BUDUUNKHAD-MP2.0-44ec05cc5194`  hash `44ec05cc5194f4019a2dce98aca8ad3c6f67b89d513f60ab9b0770eb4aacb477`
Current plan: `BUDUUNKHAD-MP2.0-72913705e195`  hash `72913705e195eee34d3ef34409138fd4a8fb61cdd7beecec8f45410cdd6e60f7`

Both plans are NOT APPROVED. PRODUCTION_EXECUTION = NOT_AUTHORIZED.

## Totals

| metric | previous | current |
|---|---|---|
| atomic actions | 3945 | 4392 |
| executable actions | 0 | 0 |
| target folders | 730 | 826 |
| migration_action: ARCHIVE_ONLY | 238 | 259 |
| migration_action: COPY_BUNDLE | 1711 | 1839 |
| migration_action: COPY_KEEP_ORIGINAL | 1393 | 1599 |
| migration_action: COPY_RENAME | 0 | 17 |
| migration_action: NEEDS_REVIEW | 384 | 12 |
| review_status: NEEDS_REVIEW | 384 | 12 |
| review_status: PENDING_INPUT_APPROVAL | 3104 | 3535 |
| review_status: PENDING_PLAN_APPROVAL | 238 | 179 |
| naming_disposition: NOT_APPLICABLE_NO_ACTIVE_COPY | 238 | 259 |
| naming_disposition: NOT_APPLICABLE_OUT_OF_GDA_SCOPE | 0 | 59 |
| naming_disposition: REVIEW | 3488 | 3408 |

## Naming categories (current plan)

- B: 17
- C: 2451
- D: 928
- NOT_APPLICABLE: 271
- X: 59

## Per-file changes: 2893 files

- controlled_logical_filename: 2502
- migration_action: 448
- target_folder_path: 351
- proposed_physical_filename: 368
- review_status: 431
- naming_disposition: 139

## Action transitions (previous -> current)

- COPY_BUNDLE -> COPY_BUNDLE: 1676
- COPY_KEEP_ORIGINAL -> COPY_KEEP_ORIGINAL: 769
- NEEDS_REVIEW -> COPY_KEEP_ORIGINAL: 169
- NEEDS_REVIEW -> COPY_BUNDLE: 123
- NEEDS_REVIEW -> ARCHIVE_ONLY: 80
- ARCHIVE_ONLY -> COPY_KEEP_ORIGINAL: 54
- COPY_KEEP_ORIGINAL -> COPY_RENAME: 17
- ARCHIVE_ONLY -> COPY_BUNDLE: 5

## Why

- QA/QC correction 2026-12-03: §04A naming audit (A/B/C/D), evidence-backed naming families NF-01..NF-11 (PROPOSED)
- DR-01 duplicate re-upload resolution (PROPOSED): one primary copied, others archive-only (never deleted)
- TA-INST-IP-01 INSTRUMENT_FOLDER 'Elrec Pro' (PROPOSED) from IP .bin headers
- D-ARCH-03 (PROPOSED): non-GDA domains 2–7 active structure re-created instead of silently omitted
- Logical-name uniqueness and naming-consistency validation (V25); readiness gates

## Artifact hashes (SHA-256)

| artifact | previous | current |
|---|---|---|
| ARCHIVE_PLAN.csv | 2ca9921fa14694642e6145bba44fe7d38e651a17c8db76565f1641d959125787 | 2ca9921fa14694642e6145bba44fe7d38e651a17c8db76565f1641d959125787 |
| EXECUTION_BATCH_PLAN.csv | e1b0581b72f2226b486887c762bd0f59bd30803942cf4de763667d66dd3e0094 | 4ce38c6741909848d0efd94cb333560055b3df2147ac1546e0e18c7367f0489e |
| FILE_MIGRATION_PLAN.csv | 0edb5bd9d947ad87b56cbdd87fb795802c89f80499fe321e8d2861f7078db72a | 5b5e3ef1d4b2d93afb18bc5f6f502ebd55266583b824f455fbfa5641ce2c40e5 |
| MIGRATION_ACTIONS.jsonl | 2afdfe1c28ff4d6bb9545eeb70e3bf129bdaf68eef3cba9c953c9fa4841c3944 | de085d0992733080c569f5be506df744f939819279791fccd371bd9a20e56448 |
| MIGRATION_PLAN_HASH.json | 68ad5f16dbcae145be8b0634728a526b8d15c9c119a696f7e40ec782495ad3a6 | 53dece6011a2be0a32f6accb1046a9aaed310f665bef382d96cb499de99f5fc0 |
| NEEDS_REVIEW.csv | 3285db02e7f42ae615023c0fb03694c45b5e0c83ebdf4a921400fc26b5c4cb8f | 1f68e53ac5bbca27f8eb7487991fcdc6eef701f1656382dc2879a7353d5ac171 |
| ROLLBACK_PLAN.csv | fa96510e419240482180117f20bbb89e52238d775f095b8ac1d73cb017545ac1 | 4e121b9a19e7ab6ea61b15b1f8066c331e65ce6f239157f9872dc765149dd883 |
| SOURCE_PRECONDITIONS.json | ba91d40981993d01432d0cf12252258358492403970bd8feb0f6b48a18f823d8 | 779178fbafc80f8462e50ee3368219733ed5ee7de3ec002f9846a49a7cd04763 |
