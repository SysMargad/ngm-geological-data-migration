# NGM Geological Data Migration System (v2.0)

This system migrates geological exploration data in Google Drive into the **Geological Data Acquisition Master Folder Standard v1.1** (GDA v1.1). It covers the whole path:
- read-only inventory;
- deterministic classification;
- bundle, duplicate and naming checks;
- an **Archive + Copy** migration plan, with a hashed plan, validation and a mock dry run;
- a guarded executor for later approved execution.

> **Safety model.** Every command is read-only for Google Drive by default.
> Drive mutation (`archive`, `create-folders`, `execute`, `resume`, `rollback`) is refused unless **all** of the following hold:
> 1. The execution policy file has `mode = APPROVED_EXECUTION` (or `ROLLBACK`) and `allow_production_write = true`.
> 2. An approved, immutable plan snapshot is supplied.
> 3. The operator types the snapshot's plan hash.
>
> Delete and overwrite are never possible. AI is never used during execution.

## Install

```
python -m pip install -r requirements.txt
python tools/run_tests.py            # runs pytest, writes docs/TEST_REPORT.md + data/test_results.json
```

## Repository layout

| path | contents |
|---|---|
| `main.py` | CLI (see below) |
| `src/` | Core modules, project-agnostic (no project IDs are hard-coded) |
| `config/` | `migration_config.json`, `project_config.json` (BuduunKhad), `exclusion_rules.json`, `execution_policy.json` (MIGRATION_PLAN, write=false) |
| `standards/` | The master text plus machine-readable specs parsed from it: `MASTER_SPEC.json`, `folder_manifest.json`, `file_catalog.json`, `naming_rules.json`, `bundle_rules.json`, `classification_rules.json` |
| `schemas/` | JSON Schemas for project config, plan row, action, rule, policy and PROJECT_LIST |
| `templates/` | `PROJECT_LIST_TEMPLATE.txt` and `PROJECT_LIST_README.md` |
| `projects/<Project>/01…08_*` | Per-project working outputs |
| `projects/<Project>/<Package>/` (+ `.zip`) | The planning package |
| `data/migration.db` | SQLite: inventory, classification, plan, actions, checkpoints |
| `tests/` | Automated tests (synthetic mock Drive only) |

## Single-project workflow (BuduunKhad)

```
python main.py parse-master                 # master text -> standards/*.json
python main.py scan                         # read-only inventory (connector captures)
python main.py scan --source drive-api --credentials <file>   # read-only Drive API v3 alternative
python main.py resolve-entities
python main.py classify
python main.py export-review-queue          # 03_Classification/AI_REVIEW_QUEUE.csv
python main.py import-review-decisions --file <decisions.csv>  # stored, never auto-approved
python main.py import-review-decisions --workbook <reviewed .xlsx>
python main.py plan                         # FILE_MIGRATION_PLAN.csv, MIGRATION_ACTIONS.jsonl, plan hash
python main.py validate-plan                # V01-V25 + readiness gates -> MIGRATION_PLAN_QA_REPORT.txt, READINESS_STATUS.json
python main.py generate-skeleton            # local staging ZIP (master §11 layout), no Drive write
python main.py dry-run                      # mock execution with live terminal progress
python main.py report                       # Excel (21 sheets), dashboard, owner decision register v02, plan change report, package + ZIP
python main.py manifest                     # 09_Manifest/: file, folder and post-migration manifests (CSV + xlsx + SHA-256)
python main.py audit
python main.py run-all                      # resolve -> plan -> validate -> skeleton -> dry-run -> report
```

### How decisions are made

- **Classification order:** project rules → generic rules → approved review decisions. Anything ambiguous or unmatched goes to `NEEDS_REVIEW`.
- **AI suggestions:** stored as `AI_PROPOSED_NOT_APPROVED`. They never change the plan.
- **Unresolved inputs:** a missing or unapproved project token (for example SURVEY_ID, DATE, LAB_FOLDER) leaves the file in review. It is never invented.
- **Evidence-backed per-item values** (`src/token_assignments.py`, all in `PROJECT_CONFIG`):
  - `token_assignments` fill a missing token for matching files (`path_prefix`, `path_regex` with `value_template`, or `file_ids`). They never override a value supplied by the rule.
  - `path_component_aliases` replace an unportable source folder name (for example `BM 12/01 ` → `BM 12-01`) inside a preserved subpath.
  - `name_overrides` give a portable physical name to a file whose original name is unportable (for example contains `/`). The original name stays in the manifest.
  - A `PROPOSED` entry shows the concrete destination but keeps the copy blocked (`CANDIDATE_CONFIG_TOKENS`). Only `APPROVED` entries make it executable.
- **Area model:** set in `PROJECT_CONFIG.area_model`.
  - `WHOLE_AREA` resolves `[AREA_FOLDER]` to the configured whole-area folder, and only where the master requires it.
  - `[AREA_CODE]` / `[AREA_ID]` stay unresolved until naming adapters `NA-WA-01` / `NA-WA-02` are approved.
  - `MULTI_AREA` uses the project's own subarea register.

### File naming audit (master §04A)

`src/naming_audit.py` gives every planned active copy exactly one category:

| category | meaning | action |
|---|---|---|
| A | existing name already matches the rule pattern | keep |
| B | standalone file; a controlled name can be built from evidence | `COPY_RENAME` (original stays in the archive) |
| C | protected source (validated profile P01–P08, linked bundle/package) | physical name kept; controlled **logical** name recorded |
| D | a required token / profile justification is missing | copy blocked (`NAMING_HOLD`) |
| X | active non-GDA copy (domains 2–7) | outside §04A; names preserved |

- Project knowledge comes only from `PROJECT_CONFIG.naming_families` (match rules, profile, justification, token sources) and `naming_allocation_policy`.
- Families and policies stay PROPOSED until the owner approves them; an unapproved family never yields an approved name.
- Outputs: `FILE_NAMING_AUDIT.csv`, `FILE_RENAME_PLAN.csv`, `SOURCE_EXCEPTION_REGISTER.csv`, `CONTROLLED_LOGICAL_NAME_REGISTER.csv`, `NAMING_RULE_COVERAGE.csv`.
- Other per-plan outputs: `PATH_PORTABILITY_REPORT.csv` (Windows / Drive for desktop / ZIP / GIS path limits) and `READINESS_STATUS.json` (separate gates; `READY_FOR_APPROVAL` only when all PASS).
- `PROJECT_CONFIG.duplicate_resolution` (DR-01) and `archive_decisions.D-ARCH-03` follow the same approval model.

## Multi-project workflow (PROJECT_LIST.txt)

```
python main.py batch-validate --projects PROJECT_LIST.txt
python main.py batch-discover --projects PROJECT_LIST.txt [--credentials <read-only creds>]
python main.py batch-plan     --projects PROJECT_LIST.txt
python main.py batch-report   --projects PROJECT_LIST.txt [--with-dry-run]
```

- See `templates/PROJECT_LIST_README.md` for the record contract.
- Each enabled project gets its own `PROJECT_CONFIG.json`, exclusion rules and SQLite database.
- Global registers are written to `projects/_GLOBAL/`.
- Every project's plan hash needs its own approval.

## Approval and execution (future; NOT authorised now)

1. **Review.** The approver works through the package: `16_Approval` and `10_Needs_Review` in the workbook, plus `APPROVAL_REGISTER.csv`. Candidate values, naming adapters and decision D-ARCH-02 are approved in `PROJECT_CONFIG`. Then re-run `plan` and `validate-plan`.
2. **Create the snapshot** (user only):
   ```
   python main.py approve-snapshot --approved-by <role> --approval-ref <ref> --plan-hash <hash> --migration-date YYYY-MM-DD [--clear-blocker CODE ...]
   ```
3. **Prepare a separate approved policy file.** It must have `mode: APPROVED_EXECUTION` and `allow_production_write: true`, and an executing identity whose Drive capabilities have been verified.
4. **Execute.**
   ```
   python main.py archive|create-folders|execute --policy <approved policy> --snapshot <snapshot> --plan-hash <hash> --credentials <file>
   ```
   - `archive` stops after stage S3 and `create-folders` after S5.
   - The executor runs these gates in order: approval/hash, source refresh, capabilities, archive preservation, post-verify.
   - It writes a checkpoint before and after every mutation and reconciles via `appProperties.ngm_action_id`.
   - It holds (never overwrites) on any conflict.
5. **Resume after a HOLD.** A reviewer first clears the specific hold:
   ```
   python main.py resume --run-id <id> --clear-hold <ACT-…> --reviewer-ref <ref> --clear-reason "<why>" …
   ```
6. **Roll back.** Rollback never deletes. It quarantines created objects and moves archived originals back. `rollback` without `--rollback-snapshot` only builds the proposal.

### Terminal progress during migration

`dry-run`, `execute`, `archive`, `create-folders` and `resume` show live progress in the terminal:
- overall and per-stage bars;
- ETA;
- bytes copied;
- the current action;
- a permanent line for each stage transition and each HOLD or failure.

When output is not a TTY, the same information is printed as one line every 50 actions.

**Монгол:** Шилжүүлэг (`execute`) эхлэхэд terminal дээр дараах мэдээлэл шууд харагдана:
- нийт болон шат тус бүрийн progress bar;
- үлдсэн хугацаа (ETA);
- хуулсан хэмжээ;
- одоо хийгдэж буй үйлдэл;
- HOLD/FAILED мэдээлэл.

## Manifests (`projects/<Project>/09_Manifest/`, also in the package under `06_Migration_Mapping/MANIFEST/`)

| file | contents |
|---|---|
| `FILE_MANIFEST.csv` | One row per source file: current path → archive path of the original → path of the new copy (if any), action, review status, blockers |
| `FOLDER_MANIFEST.csv` | Every source folder (before → after) and every target folder to create (action, stage) |
| `FOLDER_TREE_AFTER.txt` | Folder tree of the planned end state, incl. the dated archive |
| `POST_MIGRATION_MANIFEST.csv` | One row per Drive action. Execution columns (new ID, run, verified, time) are filled only from real execution records; before execution every row is `NOT_EXECUTED` |
| `<CODE>_MIGRATION_MANIFEST_v01.xlsx` | The same three manifests plus a README sheet |
| `MANIFEST_SUMMARY.json` | Counts, reconciliation checks, SHA-256 of every manifest file |

Re-run `python main.py manifest` after an execution run to fill the post-migration columns.

## Outputs that matter for review

- `01_Executive_Review/*_MIGRATION_MASTER_PLAN_v01.xlsx`: 18 sheets. Yellow `user_*` / `approval_*` columns are the only fields that are read back.
- `*_MIGRATION_DASHBOARD_v01.html`: read-only and escaped. It can be filtered by domain, lifecycle, action and review status.
- `08_Execution_Preparation/MIGRATION_PLAN_HASH.json`: the plan version and hash to approve.
- `09_Local_Staging/<CODE>_GDA_Ready_Package_*.zip`: the master §11 package (GDA root + `_HANDOVER`). Labelled PREVIEW_CANDIDATE while the project code is unapproved, APPROVED_CODE once it is approved (the plan itself still needs approval).
