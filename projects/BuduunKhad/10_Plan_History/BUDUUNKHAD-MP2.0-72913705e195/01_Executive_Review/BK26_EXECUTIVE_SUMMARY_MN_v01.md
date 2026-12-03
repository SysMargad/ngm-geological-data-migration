# BK26 — Геологийн өгөгдлийн шилжүүлгийн төлөвлөгөөний гүйцэтгэх хураангуй

**Эцсийн төлөв:** `MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS` · **PRODUCTION_EXECUTION = NOT_AUTHORIZED** (бодит шилжүүлэг хийгдээгүй)

## 1. Хэрэгжүүлсэн программ хангамж
Python систем `NGM_Geological_Data_Migration_System` бүрэн хэрэгжсэн. Үүнд дараах модулиуд багтана:
- Master стандарт задлагч, Drive-ийг зөвхөн уншиж бүртгэгч, entity тодорхойлогч.
- Детерминист ангилагч, нэршлийн engine, bundle болон давхардал илрүүлэгч.
- Төлөвлөгч, төлөвлөгөө шалгагч (V01–V24), гүйцэтгэгч (зөвхөн батлагдсан snapshot-оор), checkpoint/resume ба rollback.
- Тайлан гаргагч (Excel, HTML, CSV, ZIP) ба олон төслийн PROJECT_LIST.
- Шилжүүлэг явагдах үед terminal дээр явцыг харуулах progress модуль.

## 2. Тест
- `python tools/run_tests.py  (python -m pytest tests -q -p no:cacheprovider)` — нийт 78, амжилттай 78, амжилтгүй 0, алдаа 0, алгассан 0 (2026-12-03T03:40:04+00:00).

## 3. Эх сурвалжийн бүртгэл (зөвхөн уншсан)
- Эх фолдер: `1J7dSPgkwnTANiZugTwUvgk-s4djaqeqo`, бүртгэлийн арга: DRIVE_CONNECTOR_EXPORT, хамрах хүрээ: COMPLETE.
- Фолдер **531**, файл **3726**, мэдэгдэх хэмжээ **15.32 GiB**. Хэмжээ тодорхойгүй Google native объект: 1.
- Бүрэн жагсаалтаар баталгаажаагүй фолдер: 0.
- Скан хийсэн дээд түвшний фолдерууд: 1. Geological Data Acquisition, 2. Geological Data Management, 3. Geological Interpretation & Modeling, 4. Resource Definition, 5. Metallurgy - Geotech - Hydro, 6. Exploration Reporting, 7. Project Management.
- Хасагдсан root: 1. Тэдгээрийн доторхийг шалгаагүй, shortcut-ыг дагаагүй.

## 4. Ангилал ба хяналт
- Детерминист дүрмээр ангилсан: **3726 / 3726 (100.0%)**.
- AI-аар ангилсан (батлагдсан): 0. AI санал: 20, бүгд AI_PROPOSED_NOT_APPROVED. Эдгээр санал төлөвлөгөөг өөрчлөхгүй.
- Шийдвэрийн тархалт: COPY_BUNDLE 1839, COPY_KEEP_ORIGINAL 1599, ARCHIVE_ONLY 259, COPY_RENAME 17, NEEDS_REVIEW 12.
- Хүний хяналт шаардлагатай: **12 файл**. Гол шалтгаанууд:
  - Rule review reason: HRRG concentrate mineralogy: 5
  - Bundle split risk (bundle kept together for review): 3
  - Rule review reason: Source publication/author/year not stated in the image; HIST_SURVEY_ID: 2
  - Rule review reason: r_fused.tif: 1
  - Rule review reason: Pit line not legible on the scan; LINE_ID not assigned.: 1

## 5. Зорилтот бүтэц, нэршил, багтаамж
- Төлөвлөсөн зорилтот фолдер: **824**. Токен нь тодорхойгүй тул үүсгээгүй динамик загвар: 484.
- Заавал байх бүртгэл (M): 87/128 үүсгэх боломжтой.
- Хуулах файлуудын нэршил: REVIEW 3396, NOT_APPLICABLE_OUT_OF_GDA_SCOPE 59 (шалтгаан: [C] 2451, [D] 928, [X] 59, [B] 17). Эх файлын нэрийг хэвээр хадгална, нэр солих үйлдэл төлөвлөөгүй. Хяналттай логик нэр нь төслийн токен болон source-exception profile батлагдсаны дараа тодорхойлогдоно.
- Хуулбарт шаардагдах шинэ багтаамж: **14.39 GiB**. Эх файлууд архивт бүрэн хадгалагдана, юу ч устгахгүй.
- Bundle: 307. Давхардал байж болзошгүй файл: 1405. Connector checksum өгдөггүй тул эдгээр баталгаажаагүй.

## 6. Хасалтын төлөв
- `0. BuduunKhad_Exploration_Work_Flow` нь ID-гаар хасагдсан, зөвхөн архивт бүтнээр нь шилжинэ (MOVE_INTACT_TO_ARCHIVE_OPAQUE).
- Түүний доторхийг шалгаагүй, хуулахгүй.

## 7. Шийдэгдээгүй асуудал (батлах шаардлагатай)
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
- Нэршлийн adapter NA-WA-01 (AREA_CODE): APPROVED
- Нэршлийн adapter NA-WA-02 (AREA_ID): APPROVED
- D-ARCH-02: БАТЛАГДСАН — 2–7 домэйн ба root файлууд огноотой legacy архив руу бүтнээрээ шилжинэ (идэвхтэй хуулбар үүсэхгүй).
- Шилжүүлгийн огноо, гүйцэтгэх эрхтэй акаунтын Drive эрх, төлөвлөгөөний hash-ийн батлалт.

## 8. Бэлэн байдал
- Төлөвлөгөө гарч, шалгагдсан (validation: PLAN_VALID), гэхдээ **БАТЛАГДААГҮЙ**. Гүйцэтгэх боломжтой үйлдэл: 0.
- Төлөвлөгөөний hash: `72913705e195eee34d3ef34409138fd4a8fb61cdd7beecec8f45410cdd6e60f7`.
- Google Drive дээр ямар ч объект үүсгээгүй, зөөгөөгүй, нэр солиогүй, хуулаагүй, устгаагүй. Эрхийн тохиргоог өөрчлөөгүй.
- Гүйцэтгэлд гурван зүйл шаардлагатай: тусдаа батлагдсан execution policy, батлагдсан snapshot, оператор оруулах hash.
- Бодит шилжүүлэг эхлэхэд `python main.py execute ...` нь terminal дээр явцыг харуулна: нийт ба шат тус бүрийн progress bar, ETA, хуулсан хэмжээ, HOLD/FAILED мэдээлэл.
