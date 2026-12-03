# PROJECT_LIST.txt — structured multi-project input

`PROJECT_LIST.txt` replaces the old URL-only `PROJECT_LINKS.txt`. It is **one UTF-8 text file containing one JSON document**:

```json
{"schema_version": "PROJECT_LIST-1.0", "projects": [ { ...record... }, { ...record... } ]}
```

A bare JSON array of records is also accepted. Keys beginning with `_` are comments and are ignored.
Start from `PROJECT_LIST_TEMPLATE.txt`. Its two example records are disabled (`"enabled": false`) and are never scanned.

## Record fields

| field | type | meaning |
|---|---|---|
| `enabled` | boolean, required | `false` = record is validated for syntax only; never scanned, planned or migrated |
| `project_name` | string / null | Unicode allowed (e.g. Mongolian Cyrillic) |
| `project_key` | `^[A-Z][A-Z0-9_]{1,39}$`, required when enabled | stable key across years |
| `project_abbr` | `^[A-Z][A-Z0-9]{0,7}$` / null | |
| `campaigns` | array / null | `{year, project_code, status}`; several years allowed |
| `source_url` | Drive folder URL or folder ID, required when enabled | file/document URLs are rejected |
| `root_type` | `EXPLORATION_STAGE`, `GEOLOGICAL_DATA_ACQUISITION`, `PROJECT_ROOT`, `SHARED_DRIVE_ROOT`, `OTHER` / null | |
| `license_id` | string / null | |
| `spatial_scope` | `WHOLE_AREA`, `MULTI_AREA`, `UNRESOLVED_SCOPE` / null | null = `UNRESOLVED_SCOPE` |
| `whole_area_folder` | string / null | WHOLE_AREA only; the exact `[AREA_FOLDER]` component |
| `subareas` | array / null | `{area_name, area_code, area_folder}`; MULTI_AREA only |
| `excluded_folder_urls` | array / null | project-specific exclusions (opaque, never inspected, shortcuts not followed) |
| `notes` | string / null | free text |

## Spatial scope rules

- **WHOLE_AREA**: the project has no designated subareas.
  - `subareas: []` confirms that absence.
  - `[AREA_FOLDER]` resolves to `whole_area_folder` only where the Master v1.1 template requires `[AREA_FOLDER]`.
  - No artificial area code (e.g. `WA`) is created, and existing sample/trench/pit/drillhole IDs are never rewritten.
  - Master names that need `[AREA_CODE]` or `[AREA_ID]` stay unresolved until the project-wide naming adapters (`NA-WA-01`, `NA-WA-02`) are approved.
- **MULTI_AREA**: each subarea must carry the project's own approved name, code and folder.
  - Empty or null `subareas` → review item, and area-dependent paths stay unresolved.
  - Duplicate codes, names or folders within a project are errors.
- **UNRESOLVED_SCOPE**: discovery and review are required before any entity-specific path is generated.

## How values are treated

- A non-null value you supply is **explicit input**. It is recorded as `USER_SUPPLIED` / `APPROVED` with the reference `PROJECT_LIST:<sha12>#<project_key>`.
- Supplied values are validated against source evidence. On a conflict the value is **kept**, marked `CONFLICT_REVIEW` (not executable), and listed in `GLOBAL_CONFIGURATION_ISSUES.csv`. It is never silently replaced.
- `null` means unresolved. Evidence-derived candidates may be shown, but they stay `NOT_APPROVED`.
- Approving `PROJECT_LIST` values does **not** approve a migration plan. Every project plan hash needs its own separate approval.

## Validation performed

The following are checked:
- schema and types;
- Drive folder URL/ID format;
- duplicate project roots and duplicate project keys;
- overlapping project scopes (a root inside another project's inventoried tree);
- duplicate subarea codes, names and folders;
- campaign year range, duplicate years and project-code format, plus an informational check against the master candidate pattern `[ABBR][YY]`;
- project-specific exclusions (a project may not exclude its own root);
- configuration hashing and versioning (`config_version = PL-<sha12>`);
- pre-execution revalidation: the config hash is unchanged and the root is still the same folder.

## Commands

```
python main.py batch-discover --projects PROJECT_LIST.txt
python main.py batch-plan     --projects PROJECT_LIST.txt
python main.py batch-validate --projects PROJECT_LIST.txt
python main.py batch-report   --projects PROJECT_LIST.txt
```

Outputs go to `projects/_GLOBAL/`:
- `PROJECT_LIST_VALIDATION.csv`
- `GLOBAL_PROJECT_REGISTER.xlsx`
- `GLOBAL_PROJECT_CONFIG_INDEX.json`
- `GLOBAL_CONFIGURATION_ISSUES.csv`

Each enabled project gets `projects/<PROJECT_KEY>/02_Project_Configuration/PROJECT_CONFIG.json` and its own database (cross-project isolation).
Future batch execution requires an independently approved plan hash per project. No batch command writes to Drive.

---

## Монгол товч тайлбар

- Нэг UTF-8 TXT файлд JSON хэлбэрээр олон төслийг бичнэ. `enabled: false` бичлэгийг огт скан хийхгүй.
- `null` нь “тодорхойгүй / өгөгдөөгүй” гэсэн утгатай. Систем утгыг таамаглаж нөхөхгүй.
- **WHOLE_AREA**: дэд талбайгүй төсөл.
  - `subareas: []` нь дэд талбай байхгүйг баталгаажуулна.
  - `[AREA_FOLDER]`-ийг зөвхөн Master шаардсан замд `whole_area_folder`-оор (жишээ нь “Whole Area”) орлуулна.
  - WA гэх мэт зохиомол код үүсгэхгүй, одоо байгаа ID-г өөрчлөхгүй.
- **MULTI_AREA**: тухайн төслийн өөрийн батлагдсан дэд талбайн нэр, код, фолдерыг ашиглана. Хоосон бол хяналтад гарна.
- **UNRESOLVED_SCOPE**: тодорхойлох (discovery) ба хяналт хийгдэх хүртэл entity-тэй холбоотой зам үүсгэхгүй.
- Таны өгсөн утга эх сурвалжийн нотолгоотой зөрвөл утгыг өөрчлөхгүй. Харин `CONFLICT_REVIEW` болгож асуудлын бүртгэлд оруулна.
