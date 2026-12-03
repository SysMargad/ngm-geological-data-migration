# BK26 — Геологийн өгөгдлийн шилжүүлгийн төлөвлөгөөний гүйцэтгэх хураангуй

**Эцсийн төлөв:** `MIGRATION_PLAN_PARTIAL_WITH_DOCUMENTED_BLOCKERS` · **PRODUCTION_EXECUTION = NOT_AUTHORIZED** (бодит шилжүүлэг хийгдээгүй)

## 1. Хэрэгжүүлсэн программ хангамж
Python систем `NGM_Geological_Data_Migration_System` бүрэн хэрэгжсэн. Үүнд дараах модулиуд багтана:
- Master стандарт задлагч, Drive-ийг зөвхөн уншиж бүртгэгч, entity тодорхойлогч.
- Детерминист ангилагч, нэршлийн engine, bundle болон давхардал илрүүлэгч.
- Төлөвлөгч, төлөвлөгөө шалгагч (V01–V26), гүйцэтгэгч (зөвхөн батлагдсан snapshot-оор), checkpoint/resume ба rollback.
- Тайлан гаргагч (Excel, HTML, CSV, ZIP) ба олон төслийн PROJECT_LIST.
- Шилжүүлэг явагдах үед terminal дээр явцыг харуулах progress модуль.

## 2. Тест
- `python tools/run_tests.py  (python -m pytest tests -q -p no:cacheprovider)` — нийт 116, амжилттай 116, амжилтгүй 0, алдаа 0, алгассан 0 (2026-12-03T07:18:09+00:00).

## 3. Эх сурвалжийн бүртгэл (зөвхөн уншсан)
- Эх фолдер: `1J7dSPgkwnTANiZugTwUvgk-s4djaqeqo`, бүртгэлийн арга: DRIVE_CONNECTOR_EXPORT, хамрах хүрээ: COMPLETE.
- Фолдер **531**, файл **3726**, мэдэгдэх хэмжээ **15.32 GiB**. Хэмжээ тодорхойгүй Google native объект: 1.
- Бүрэн жагсаалтаар баталгаажаагүй фолдер: 0.
- Скан хийсэн дээд түвшний фолдерууд: 1. Geological Data Acquisition, 2. Geological Data Management, 3. Geological Interpretation & Modeling, 4. Resource Definition, 5. Metallurgy - Geotech - Hydro, 6. Exploration Reporting, 7. Project Management.
- Хасагдсан root: 1. Тэдгээрийн доторхийг шалгаагүй, shortcut-ыг дагаагүй.

## 4. Ангилал ба хяналт
- Детерминист дүрмээр ангилсан: **3726 / 3726 (100.0%)**.
- AI-аар ангилсан (батлагдсан): 0. AI санал: 20, бүгд AI_PROPOSED_NOT_APPROVED. Эдгээр санал төлөвлөгөөг өөрчлөхгүй.
- Шийдвэрийн тархалт: COPY_BUNDLE 1700, COPY_KEEP_ORIGINAL 1207, NEEDS_REVIEW 564, ARCHIVE_ONLY 255.
- Хүний хяналт шаардлагатай: **564 файл**. Гол шалтгаанууд:
  - Rule review reason: LIFECYCLE_HOLD[LR-01]: 464
  - Rule review reason: LIFECYCLE_HOLD[LR-07]: 30
  - Rule review reason: DUPLICATE_PRIMARY: 20
  - Rule review reason: RAW_SOURCE_NAME_PRESERVED: 17
  - Bundle split risk (bundle kept together for review): 16
  - Rule review reason: DUPLICATE_CONTENT_DIFFERS: 6
  - Rule review reason: HRRG concentrate mineralogy: 5
  - Rule review reason: Source publication/author/year not stated in the image; HIST_SURVEY_ID: 2
  - Бусад дүрмийн хяналтын шалтгаан: 4

## 5. Зорилтот бүтэц, нэршил, багтаамж
- Зорилтот фолдерын бичлэг **754** = одоо байгаа anchor 1 (үүсгэхгүй) + шинээр үүсгэх **753** (архивын бүтэц 5 + идэвхтэй бүтэц 748, үүнээс GDA-аас бусад домэйнд дахин үүсгэх 52). create_folder үйлдэл 754 = S4 748 + S1 6 (архивын бүтэц 5 + огноотой архивын сав 1).
- Токен нь тодорхойгүй тул үүсгээгүй динамик загвар: 484.
- Заавал байх (M) каталог: **133** = төлөвлөгөө батлагдахыг хүлээж буй 41 + нэр дэвшсэн токеноор хаагдсан 51 + **үүсгэх боломжгүй 41** (замын токен нь эх сурвалжид нотлогдоогүй тул зохиохгүй: SURVEY_ID 11, TR_ID 8, LINE_ID,PIT_ID 7, HOLE_ID 7, SESSION_ID 3, INSTRUMENT_FOLDER 2, INSTRUMENT_FOLDER,SURVEY_ID 2, LINE_ID 1).
- Хуулах файлын нэршлийн ангилал (§04A): A 0, B 0, C 2512, D 336, X 59. B = 0 файлыг стандарт нэрээр хуулна (COPY_RENAME, эх нэр архивт хадгалагдана); C = физик нэрийг профайлын дагуу хадгалж, хяналттай логик нэр өгнө; D = NAMING_HOLD; X = GDA-аас бусад домэйн (§04A хамаарахгүй).
- Ямар ч нэр батлагдаагүй; хяналттай логик нэр бүр токен ба нэршлийн бүлгийг эзэмшигч батлах хүртэл PROPOSED хэвээр.
- Хуулбарт шаардагдах шинэ багтаамж: **14.12 GiB**. Эх файлууд архивт бүрэн хадгалагдана, юу ч устгахгүй.
- Bundle: 307. Давхардал байж болзошгүй файл: 1405.
- DR-01 давхардал: үндсэн 23, хоёрдогч (зөвхөн архивт) 75. md5-ыг урьдчилан хэмжсэн (DUPLICATE_CHECKSUM_VERIFICATION.csv); хэмжээгүй бүлэг DUPLICATE_CHECKSUM_UNVERIFIED блоктой, агуулга зөрсөн бүлэг нэгтгэгдээгүй (хяналтад).
- **Архивыг бүрэн хадгалах (STRICT):** root-ын шууд доорх 9 объект (анхны GDA фолдер орно) огноотой архив руу бүтнээрээ шилжинэ; ID, нэр, зам, эх-хүүхдийн холбоо, хоосон фолдер, давхардал, native объект, хасагдсан фолдер өөрчлөгдөхгүй. PRE_ARCHIVE_MANIFEST 4258 объект. ARCHIVE_INTEGRITY = PASS болохоос өмнө идэвхтэй бүтэц үүсгэх, хуулах үйлдэл эхлэхгүй; PASS биш бол гүйцэтгэл зогсоно.

## 6. Хасалтын төлөв
- `0. BuduunKhad_Exploration_Work_Flow` нь ID-гаар хасагдсан; архивт бүтнээр нь шилжинэ (CARRIED_INTACT_IN_PARENT_MOVE_OPAQUE).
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
- [HIGH] laboratories[].lab_folder: Approve LAB_FOLDER/LAB_CODE for: SGS, HRRG.
- [HIGH] capabilities: Connector reports canMoveItemWithinDrive=false/canEdit=false for the session identity; archive relocation and copy capability must be verified with the executing identity before approval.
- Нэршлийн adapter NA-WA-01 (AREA_CODE): APPROVED
- Нэршлийн adapter NA-WA-02 (AREA_ID): APPROVED
- D-ARCH-02: БАТЛАГДСАН — 2–7 домэйн ба root файлын эх хувь огноотой архив руу бүтнээрээ шилжинэ. D-ARCH-03 = RECREATE_ACTIVE_STRUCTURE (PROPOSED): GDA-аас бусад файлыг ижил харьцангуй замаар хуулж, фолдеруудыг идэвхтэй бүтцэд дахин үүсгэнэ; зөвхөн БАТЛАГДСАН ARCHIVE_ONLY_NO_ACTIVE үүнийг болиулна.
- Шилжүүлгийн огноо, гүйцэтгэх эрхтэй акаунтын Drive эрх, төлөвлөгөөний hash-ийн батлалт.

## 8. Бэлэн байдал
- Төлөвлөгөө гарч, шалгагдсан (validation: PLAN_VALID), гэхдээ **БАТЛАГДААГҮЙ**. Гүйцэтгэх боломжтой үйлдэл: 0.
- Төлөвлөгөөний hash: `0c4f6ef8eff6cd54dd9ecc6dd9041469ef70dfd310a97a118c1b67107a9f7348`.
- Google Drive дээр ямар ч объект үүсгээгүй, зөөгөөгүй, нэр солиогүй, хуулаагүй, устгаагүй. Эрхийн тохиргоог өөрчлөөгүй.
- Гүйцэтгэлд гурван зүйл шаардлагатай: тусдаа батлагдсан execution policy, батлагдсан snapshot, оператор оруулах hash.
- Бодит шилжүүлэг эхлэхэд `python main.py execute ...` нь terminal дээр явцыг харуулна: нийт ба шат тус бүрийн progress bar, ETA, хуулсан хэмжээ, HOLD/FAILED мэдээлэл.
