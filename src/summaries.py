"""English and Mongolian executive summaries - every number is computed from the current run."""
from __future__ import annotations

from collections import Counter
from typing import Any

from .migration_planner import COPY_ACTIONS


def facts(ctx, dc: dict[str, Any]) -> dict[str, Any]:
    p, rows = ctx.plan, ctx.plan["plan_rows"]
    reasons: Counter = Counter()      # primary (first-listed) cause per NEEDS_REVIEW file -> categories sum to the total
    for r in rows:
        if r["migration_action"] != "NEEDS_REVIEW":
            continue
        first = next((x for x in (r["reason"] or "").split(" | ") if x), "UNSPECIFIED")
        if first.startswith("UNRESOLVED_TOKENS"):
            reasons["Unresolved tokens: " + first.split(":", 1)[1].split("(")[0][:60]] += 1
        elif first.startswith(("TARGET_PATH_UNSAFE", "UNSAFE_PHYSICAL")):
            reasons["Unsafe source path/filename component"] += 1
        elif first.startswith("BUNDLE_SPLIT_RISK"):
            reasons["Bundle split risk (bundle kept together for review)"] += 1
        elif first.startswith("PATH_EXCEPTION_PENDING"):
            reasons["Path length/portability exception pending"] += 1
        else:
            reasons["Rule review reason: " + first.split(":")[0][:70]] += 1
    top_levels = ctx.db.query("SELECT name FROM source_folders WHERE project_key=? AND depth=1 ORDER BY name", [p["meta"]["project_key"]])
    copy_ids = {r["source_file_id"] for r in rows if r["migration_action"] in COPY_ACTIONS}
    naming = Counter(n["disposition"] for n in p["naming"] if n["source_id"] in copy_ids)
    naming_reason = Counter(("SOURCE_EXCEPTION_PENDING_APPROVAL" if (n.get("reason") or "").startswith("SOURCE_EXCEPTION_PENDING") else
                             (n.get("reason") or "").split(" ")[0] or "OTHER") for n in p["naming"] if n["source_id"] in copy_ids)
    t = ctx.tests or {}
    dr = {d["pass"]: d for d in ctx.dry_runs}
    adapters = [a for a in (ctx.project_config.get("naming_adapters") or [])]
    m_total = sum(1 for e in p["catalog_plan"] if e["class"] == "M")
    m_planned = sum(1 for e in p["catalog_plan"] if e["class"] == "M" and e["status"].startswith("PLANNED"))
    st = {s["category"] + ":" + s["scope"]: s for s in p["storage"]}
    return {"rows": rows, "reasons": reasons, "top": [x["name"] for x in top_levels], "naming": naming, "naming_reason": naming_reason, "tests": t, "dr": dr,
            "adapters": adapters, "m_total": m_total, "m_planned": m_planned, "storage": st, "disp": Counter(r["migration_action"] for r in rows),
            "method": Counter(r["classification_method"] for r in rows), "issues": ctx.entities.get("issues", []),
            "excluded": p["excluded"], "unverified": len((ctx.coverage or {}).get("unverified_folders", [])) if ctx.coverage else None}


def _tests_line(t: dict[str, Any], mn: bool = False) -> str:
    if not t:
        return "Тест ажиллуулсан бүртгэл олдсонгүй (NOT_RUN)." if mn else "No recorded test run (NOT_RUN)."
    if mn:
        return f"`{t.get('command')}` — нийт {t.get('total')}, амжилттай {t.get('passed')}, амжилтгүй {t.get('failed')}, алдаа {t.get('errors')}, алгассан {t.get('skipped')} ({t.get('finished_at')})."
    return f"`{t.get('command')}` — {t.get('total')} tests: {t.get('passed')} passed, {t.get('failed')} failed, {t.get('errors')} errors, {t.get('skipped')} skipped ({t.get('finished_at')})."


def _completeness(unverified: int | None) -> str:
    if unverified is None:
        return "n/a (no connector listing evidence)"
    return "every non-excluded folder has a verified complete listing" if unverified == 0 else f"{unverified} folders without verified complete listing"


def summary_en(ctx, dc: dict[str, Any]) -> str:
    from .pipeline import final_state
    f = facts(ctx, dc)
    rc = reconcile(ctx.plan, ctx.project_config)
    m = ctx.plan["meta"]
    L = [f"# {ctx.file_prefix} — Geological Data Migration Planning Summary (v01)", "",
         f"**Final state:** `{final_state(ctx)}` · **PRODUCTION_EXECUTION = NOT_AUTHORIZED** · **AI_DURING_EXECUTION = FALSE**", "",
         f"- Plan version `{m['plan_version']}`; plan hash `{m['plan_hash']}`.",
         f"- Plan validation: **{ctx.validation['validation_status']}** (FAIL {ctx.validation['fail_count']}, WARN {ctx.validation['warn_count']}). Approval state: NOT_APPROVED.",
         f"- Package file prefix: `{ctx.file_prefix}`. {ctx.prefix_note}", "",
         "## Source inventory (read-only)",
         f"- Source root `{ctx.project_config['source']['source_root_id']}` scanned via {ctx.scan.get('source_kind')} (scan `{ctx.scan.get('scan_id')}`, coverage {ctx.scan.get('coverage_status')}).",
         f"- Accessible folders: **{dc['folders']}**; accessible files: **{dc['files']}**; known size **{dc['size_gib']} GiB**; unknown-size (native Google) objects: {dc['unknown_size']}.",
         f"- Listing completeness: {_completeness(f['unverified'])}.",
         f"- Top-level folders scanned: {', '.join(f['top'])}.",
         f"- Excluded roots: {len(f['excluded'])} (recorded by ID only; descendants not inspected; shortcuts recorded, never followed).", "",
         "## Classification and review",
         f"- Deterministic coverage: **{dc['deterministic']} / {dc['files']} ({dc['coverage_pct']}%)**.",
         f"- Methods: " + ", ".join(f"{k} {v}" for k, v in f["method"].most_common()) + ".",
         f"- AI-assisted: {dc['ai_approved']} approved; {dc['ai_suggestions']} AI proposals stored as AI_PROPOSED_NOT_APPROVED (they do not change the plan).",
         f"- Dispositions: " + ", ".join(f"{k} {v}" for k, v in f["disp"].most_common()) + ".",
         f"- Human review workload: **{dc['needs_review']} files** (NEEDS_REVIEW). Main causes:"]
    L += [f"  - {k}: {v}" for k, v in f["reasons"].most_common(10)]
    rest = sum(f["reasons"].values()) - sum(v for _, v in f["reasons"].most_common(10))
    if rest:
        L.append(f"  - Other rule-specific review reasons: {rest}")
    L += ["", "## Target structure, naming, storage",
          _folder_line(rc), f"- Dynamic templates left unresolved (not invented): {m['counts']['skeleton_unresolved_templates']}.",
          _catalog_line(rc), _naming_line(rc),
          f"- Naming, files planned for copy: " + ", ".join(f"{k} {v}" for k, v in f["naming"].most_common()) + " — reasons: "
          + ", ".join(f"{k} {v}" for k, v in f["naming_reason"].most_common()) + ". No name is approved yet; every controlled logical name stays PROPOSED until the owner approves tokens and families.",
          f"- New storage for copies: **{dc['copy_gib']} GiB** (Archive + Copy keeps the originals intact; nothing is deleted).",
          f"- Bundles: {dc['bundles']}; duplicate-candidate files: {dc['duplicates']}.", _dup_line(rc), _archive_line(ctx.plan), "",
          "## Dry run (mock only, no Drive calls)"]
    for k, d in f["dr"].items():
        L.append(f"- {k}: status {d['status']}, {d['done']}/{d['actions_total']} actions, audit {(d.get('audit') or {}).get('count_reconciliation')}.")
    L += ["", "## Tests", f"- {_tests_line(f['tests'])}", "", "## Unresolved issues / approvals required"]
    L += [f"- [{i['severity']}] {i['input_field']}: {i['required_action']}" for i in f["issues"] if i["severity"] in ("BLOCKER", "HIGH")]
    L += [f"- Naming adapter {a['adapter_id']} ({a.get('token')} → {a.get('adapter_type')}): {a.get('approval_status')}" for a in f["adapters"]]
    L += [_darch_en(ctx.project_config),
          "- Migration date, executing identity capabilities (move/copy/create in the Shared Drive) and plan-hash approval.", "",
          "## Readiness",
          "The plan is generated and validated, but it is **not approved**. All actions carry blockers, and 0 actions are executable.",
          "No Google Drive object was created, moved, renamed, copied or deleted, and no permissions were changed.",
          "Execution requires: an approved execution policy, an approved immutable snapshot, and the operator-supplied plan hash.", ""]
    return "\n".join(L)


def summary_mn(ctx, dc: dict[str, Any]) -> str:
    from .pipeline import final_state
    f = facts(ctx, dc)
    rc = reconcile(ctx.plan, ctx.project_config)
    m = ctx.plan["meta"]
    L = [f"# {ctx.file_prefix} — Геологийн өгөгдлийн шилжүүлгийн төлөвлөгөөний гүйцэтгэх хураангуй", "",
         f"**Эцсийн төлөв:** `{final_state(ctx)}` · **PRODUCTION_EXECUTION = NOT_AUTHORIZED** (бодит шилжүүлэг хийгдээгүй)", "",
         "## 1. Хэрэгжүүлсэн программ хангамж",
         "Python систем `NGM_Geological_Data_Migration_System` бүрэн хэрэгжсэн. Үүнд дараах модулиуд багтана:",
         "- Master стандарт задлагч, Drive-ийг зөвхөн уншиж бүртгэгч, entity тодорхойлогч.",
         "- Детерминист ангилагч, нэршлийн engine, bundle болон давхардал илрүүлэгч.",
         "- Төлөвлөгч, төлөвлөгөө шалгагч (V01–V26), гүйцэтгэгч (зөвхөн батлагдсан snapshot-оор), checkpoint/resume ба rollback.",
         "- Тайлан гаргагч (Excel, HTML, CSV, ZIP) ба олон төслийн PROJECT_LIST.",
         "- Шилжүүлэг явагдах үед terminal дээр явцыг харуулах progress модуль.", "",
         "## 2. Тест", f"- {_tests_line(f['tests'], True)}", "",
         "## 3. Эх сурвалжийн бүртгэл (зөвхөн уншсан)",
         f"- Эх фолдер: `{ctx.project_config['source']['source_root_id']}`, бүртгэлийн арга: {ctx.scan.get('source_kind')}, хамрах хүрээ: {ctx.scan.get('coverage_status')}.",
         f"- Фолдер **{dc['folders']}**, файл **{dc['files']}**, мэдэгдэх хэмжээ **{dc['size_gib']} GiB**. Хэмжээ тодорхойгүй Google native объект: {dc['unknown_size']}.",
         f"- Бүрэн жагсаалтаар баталгаажаагүй фолдер: {f['unverified'] if f['unverified'] is not None else 'тодорхойгүй'}.",
         f"- Скан хийсэн дээд түвшний фолдерууд: {', '.join(f['top'])}.",
         f"- Хасагдсан root: {len(f['excluded'])}. Тэдгээрийн доторхийг шалгаагүй, shortcut-ыг дагаагүй.", "",
         "## 4. Ангилал ба хяналт",
         f"- Детерминист дүрмээр ангилсан: **{dc['deterministic']} / {dc['files']} ({dc['coverage_pct']}%)**.",
         f"- AI-аар ангилсан (батлагдсан): {dc['ai_approved']}. AI санал: {dc['ai_suggestions']}, бүгд AI_PROPOSED_NOT_APPROVED. Эдгээр санал төлөвлөгөөг өөрчлөхгүй.",
         f"- Шийдвэрийн тархалт: " + ", ".join(f"{k} {v}" for k, v in f["disp"].most_common()) + ".",
         f"- Хүний хяналт шаардлагатай: **{dc['needs_review']} файл**. Гол шалтгаанууд:"]
    L += [f"  - {k}: {v}" for k, v in f["reasons"].most_common(8)]
    rest = sum(f["reasons"].values()) - sum(v for _, v in f["reasons"].most_common(8))
    if rest:
        L.append(f"  - Бусад дүрмийн хяналтын шалтгаан: {rest}")
    L += ["", "## 5. Зорилтот бүтэц, нэршил, багтаамж",
          _folder_line(rc, True), f"- Токен нь тодорхойгүй тул үүсгээгүй динамик загвар: {m['counts']['skeleton_unresolved_templates']}.",
          _catalog_line(rc, True), _naming_line(rc, True),
          "- Ямар ч нэр батлагдаагүй; хяналттай логик нэр бүр токен ба нэршлийн бүлгийг эзэмшигч батлах хүртэл PROPOSED хэвээр.",
          f"- Хуулбарт шаардагдах шинэ багтаамж: **{dc['copy_gib']} GiB**. Эх файлууд архивт бүрэн хадгалагдана, юу ч устгахгүй.",
          f"- Bundle: {dc['bundles']}. Давхардал байж болзошгүй файл: {dc['duplicates']}.", _dup_line(rc, True), _archive_line(ctx.plan, True), "",
          "## 6. Хасалтын төлөв",
          *[f"- `{a['object_name']}` нь ID-гаар хасагдсан; архивт бүтнээр нь шилжинэ ({a['action']})." for a in ctx.plan["archive"]
            if a["object_kind"] == "EXCLUDED_FOLDER"],
          "- Түүний доторхийг шалгаагүй, хуулахгүй.", "",
          "## 7. Шийдэгдээгүй асуудал (батлах шаардлагатай)"]
    L += [f"- [{i['severity']}] {i['input_field']}: {i['required_action']}" for i in f["issues"] if i["severity"] in ("BLOCKER", "HIGH")]
    L += [f"- Нэршлийн adapter {a['adapter_id']} ({a.get('token')}): {a.get('approval_status')}" for a in f["adapters"]]
    L += [_darch_mn(ctx.project_config),
          "- Шилжүүлгийн огноо, гүйцэтгэх эрхтэй акаунтын Drive эрх, төлөвлөгөөний hash-ийн батлалт.", "",
          "## 8. Бэлэн байдал",
          f"- Төлөвлөгөө гарч, шалгагдсан (validation: {ctx.validation['validation_status']}), гэхдээ **БАТЛАГДААГҮЙ**. Гүйцэтгэх боломжтой үйлдэл: 0.",
          f"- Төлөвлөгөөний hash: `{m['plan_hash']}`.",
          "- Google Drive дээр ямар ч объект үүсгээгүй, зөөгөөгүй, нэр солиогүй, хуулаагүй, устгаагүй. Эрхийн тохиргоог өөрчлөөгүй.",
          "- Гүйцэтгэлд гурван зүйл шаардлагатай: тусдаа батлагдсан execution policy, батлагдсан snapshot, оператор оруулах hash.",
          "- Бодит шилжүүлэг эхлэхэд `python main.py execute ...` нь terminal дээр явцыг харуулна: нийт ба шат тус бүрийн progress bar, ETA, хуулсан хэмжээ, HOLD/FAILED мэдээлэл.", ""]
    return "\n".join(L)


def _darch(cfg):
    d = ((cfg or {}).get("archive_decisions") or {}).get("D-ARCH-02") or {}
    return d.get("value") if d.get("approval_status") == "APPROVED" else None


def _darch_en(cfg) -> str:
    v = _darch(cfg)
    if v == "ARCHIVE_INTACT":
        return ("- Decision D-ARCH-02: APPROVED = ARCHIVE_INTACT (originals of non-GDA domains 2–7 and root files move intact into the dated archive). "
                + _darch3_en(cfg))
    if v == "RETAIN_IN_PLACE":
        return "- Decision D-ARCH-02: APPROVED = RETAIN_IN_PLACE. Non-GDA domains 2–7 and root files are not touched."
    return "- Decision D-ARCH-02 (non-GDA domains 2–7 and root files): currently RETAIN_IN_PLACE pending decision."


def _darch_mn(cfg) -> str:
    v = _darch(cfg)
    if v == "ARCHIVE_INTACT":
        return ("- D-ARCH-02: БАТЛАГДСАН — 2–7 домэйн ба root файлын эх хувь огноотой архив руу бүтнээрээ шилжинэ. " + _darch3_mn(cfg))
    if v == "RETAIN_IN_PLACE":
        return "- D-ARCH-02: БАТЛАГДСАН — 2–7 домэйн ба root файлыг хөндөхгүй."
    return "- D-ARCH-02: GDA-аас бусад 2–7 домэйн ба root файлыг архивлах эсэх (одоогоор байранд нь үлдээнэ)."


def reconcile(plan: dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """One set of reconciled counts, computed from the plan snapshot, used by every report (no hand-written numbers)."""
    tf, acts, rows = plan["target_folders"], plan["actions"], plan["plan_rows"]
    org = Counter(t["origin"] for t in tf)
    cf = [a for a in acts if a["operation"] == "create_folder"]
    tf_ids = {t["plan_id"] for t in tf}
    s1 = [a for a in cf if a["stage"] == "S1_ARCHIVE_CREATE"]
    folders = {"target_folder_records": len(tf), "existing_anchors_not_created": org.get("EXISTING_ANCHOR", 0),
               "new_target_folders": len(tf) - org.get("EXISTING_ANCHOR", 0), "archive_structure_folders": org.get("ARCHIVE_STRUCTURE", 0),
               "active_skeleton_folders": len(tf) - org.get("EXISTING_ANCHOR", 0) - org.get("ARCHIVE_STRUCTURE", 0),
               "non_gda_recreated_folders": org.get("PRESERVED_NON_GDA_STRUCTURE", 0),
               "create_folder_actions": len(cf), "create_folder_actions_S1_archive": len(s1),
               "create_folder_actions_S4_skeleton": sum(1 for a in cf if a["stage"] == "S4_FOLDER_CREATE"),
               "dated_archive_containers_outside_target_list": sum(1 for a in s1 if a["destination_folder_plan_id"] not in tf_ids)}
    copy = [r for r in rows if r["migration_action"] in COPY_ACTIONS]
    naming = Counter(r.get("naming_category") or "" for r in copy)
    m = [e for e in plan["catalog_plan"] if e["class"] == "M"]
    blocked = Counter(e["status"].split(":", 1)[1] if ":" in e["status"] else "" for e in m if e["status"].startswith("BLOCKED"))
    dup = Counter((r.get("duplicate_resolution") or "").split(":")[0] for r in rows if r.get("duplicate_resolution"))
    d3 = (((cfg or {}).get("archive_decisions") or {}).get("D-ARCH-03") or {})
    return {"folders": folders,
            "actions": dict(Counter(a["operation"] for a in acts)), "actions_total": len(acts), "executable_actions": sum(1 for a in acts if a["executable"]),
            "dispositions": dict(Counter(r["migration_action"] for r in rows)),
            "copy_rename_files": sum(1 for r in rows if r["migration_action"] == "COPY_RENAME"),
            "naming_categories_of_copies": dict(naming),
            "non_gda_active_copies": sum(1 for r in copy if r.get("naming_category") == "X"),
            "d_arch_03": {"value": d3.get("value"), "approval_status": d3.get("approval_status")},
            "catalog": {"total": len(plan["catalog_plan"]), "by_class": dict(Counter(e["class"] for e in plan["catalog_plan"])),
                        "mandatory_total": len(m), "mandatory_planned_pending_approval": sum(1 for e in m if e["status"] == "PLANNED_PENDING_PLAN_APPROVAL"),
                        "mandatory_planned_blocked_candidate_tokens": sum(1 for e in m if e["status"] == "PLANNED_BLOCKED_CANDIDATE_TOKENS"),
                        "mandatory_not_instantiated": sum(blocked.values()), "not_instantiated_by_missing_token": dict(blocked)},
            "duplicate_resolution": dict(dup)}


def _folder_line(rc: dict[str, Any], mn: bool = False) -> str:
    f = rc["folders"]
    if mn:
        return (f"- Зорилтот фолдерын бичлэг **{f['target_folder_records']}** = одоо байгаа anchor {f['existing_anchors_not_created']} (үүсгэхгүй) + "
                f"шинээр үүсгэх **{f['new_target_folders']}** (архивын бүтэц {f['archive_structure_folders']} + идэвхтэй бүтэц {f['active_skeleton_folders']}, "
                f"үүнээс GDA-аас бусад домэйнд дахин үүсгэх {f['non_gda_recreated_folders']}). create_folder үйлдэл {f['create_folder_actions']} = "
                f"S4 {f['create_folder_actions_S4_skeleton']} + S1 {f['create_folder_actions_S1_archive']} (архивын бүтэц {f['archive_structure_folders']} + "
                f"огноотой архивын сав {f['dated_archive_containers_outside_target_list']}).")
    return (f"- Target folder records **{f['target_folder_records']}** = {f['existing_anchors_not_created']} existing anchors (not created) + "
            f"**{f['new_target_folders']}** new ({f['archive_structure_folders']} archive structure + {f['active_skeleton_folders']} active skeleton, of which "
            f"{f['non_gda_recreated_folders']} re-create non-GDA folders). create_folder actions {f['create_folder_actions']} = S4 "
            f"{f['create_folder_actions_S4_skeleton']} + S1 {f['create_folder_actions_S1_archive']} ({f['archive_structure_folders']} archive structure + "
            f"{f['dated_archive_containers_outside_target_list']} dated-archive containers).")


def _catalog_line(rc: dict[str, Any], mn: bool = False) -> str:
    c = rc["catalog"]
    miss = ", ".join(f"{k or '?'} {v}" for k, v in sorted(c["not_instantiated_by_missing_token"].items(), key=lambda x: -x[1]))
    if mn:
        return (f"- Заавал байх (M) каталог: **{c['mandatory_total']}** = төлөвлөгөө батлагдахыг хүлээж буй {c['mandatory_planned_pending_approval']} + "
                f"нэр дэвшсэн токеноор хаагдсан {c['mandatory_planned_blocked_candidate_tokens']} + **үүсгэх боломжгүй {c['mandatory_not_instantiated']}** "
                f"(замын токен нь эх сурвалжид нотлогдоогүй тул зохиохгүй: {miss}).")
    return (f"- Mandatory (M) catalog types: **{c['mandatory_total']}** = {c['mandatory_planned_pending_approval']} planned (pending plan approval) + "
            f"{c['mandatory_planned_blocked_candidate_tokens']} planned but blocked by candidate tokens + **{c['mandatory_not_instantiated']} not instantiated** "
            f"(their path token has no source evidence and is not invented: {miss}).")


def _naming_line(rc: dict[str, Any], mn: bool = False) -> str:
    n = rc["naming_categories_of_copies"]
    order = ", ".join(f"{k} {n.get(k, 0)}" for k in ("A", "B", "C", "D", "X"))
    if mn:
        return (f"- Хуулах файлын нэршлийн ангилал (§04A): {order}. B = {rc['copy_rename_files']} файлыг стандарт нэрээр хуулна (COPY_RENAME, эх нэр архивт хадгалагдана); "
                "C = физик нэрийг профайлын дагуу хадгалж, хяналттай логик нэр өгнө; D = NAMING_HOLD; X = GDA-аас бусад домэйн (§04A хамаарахгүй).")
    return (f"- Naming of planned copies (§04A): {order}. B = {rc['copy_rename_files']} files copied under a standardized name (COPY_RENAME; original kept in the archive); "
            "C = physical name preserved under a validated profile with a controlled logical name; D = NAMING_HOLD; X = non-GDA copies (outside §04A).")


def _dup_line(rc: dict[str, Any], mn: bool = False) -> str:
    d = rc["duplicate_resolution"]
    if mn:
        return (f"- DR-01 давхардал: үндсэн {d.get('PRIMARY', 0)}, хоёрдогч (зөвхөн архивт) {d.get('SECONDARY_OF', 0)}. md5-ыг урьдчилан хэмжсэн "
                "(DUPLICATE_CHECKSUM_VERIFICATION.csv); хэмжээгүй бүлэг DUPLICATE_CHECKSUM_UNVERIFIED блоктой, агуулга зөрсөн бүлэг нэгтгэгдээгүй (хяналтад).")
    return (f"- DR-01 duplicates: {d.get('PRIMARY', 0)} primaries, {d.get('SECONDARY_OF', 0)} secondaries (archive only). md5 measured before planning "
            "(DUPLICATE_CHECKSUM_VERIFICATION.csv); unmeasured groups carry DUPLICATE_CHECKSUM_UNVERIFIED, content-differing groups are not merged (review).")


def _darch3_en(cfg) -> str:
    d = ((cfg or {}).get("archive_decisions") or {}).get("D-ARCH-03") or {}
    if d.get("value") == "ARCHIVE_ONLY_NO_ACTIVE" and d.get("approval_status") == "APPROVED":
        return "D-ARCH-03: APPROVED = ARCHIVE_ONLY_NO_ACTIVE (no active copy of non-GDA content)."
    return (f"D-ARCH-03 = {d.get('value') or 'RECREATE_ACTIVE_STRUCTURE'} ({d.get('approval_status') or 'PROPOSED'}): non-GDA files are copied to identical "
            "relative paths and non-GDA folders are re-created in the active structure; only an APPROVED ARCHIVE_ONLY_NO_ACTIVE removes them.")


def _darch3_mn(cfg) -> str:
    d = ((cfg or {}).get("archive_decisions") or {}).get("D-ARCH-03") or {}
    if d.get("value") == "ARCHIVE_ONLY_NO_ACTIVE" and d.get("approval_status") == "APPROVED":
        return "D-ARCH-03: БАТЛАГДСАН = ARCHIVE_ONLY_NO_ACTIVE (GDA-аас бусад агуулгын идэвхтэй хуулбар үүсэхгүй)."
    return (f"D-ARCH-03 = {d.get('value') or 'RECREATE_ACTIVE_STRUCTURE'} ({d.get('approval_status') or 'PROPOSED'}): GDA-аас бусад файлыг ижил харьцангуй "
            "замаар хуулж, фолдеруудыг идэвхтэй бүтцэд дахин үүсгэнэ; зөвхөн БАТЛАГДСАН ARCHIVE_ONLY_NO_ACTIVE үүнийг болиулна.")


def _archive_line(plan: dict[str, Any], mn: bool = False) -> str:
    ap = plan["meta"].get("archive_preservation") or {}
    if ap.get("policy") != "STRICT_LEGACY_ARCHIVE_PRESERVATION":
        return ""
    mv = [a for a in plan["archive"] if a["action"].startswith("MOVE_INTACT")]
    nb = ap.get("baseline_objects", 0)
    if mn:
        return (f"- **Архивыг бүрэн хадгалах (STRICT):** root-ын шууд доорх {len(mv)} объект (анхны GDA фолдер орно) огноотой архив руу "
                f"бүтнээрээ шилжинэ; ID, нэр, зам, эх-хүүхдийн холбоо, хоосон фолдер, давхардал, native объект, хасагдсан фолдер өөрчлөгдөхгүй. "
                f"PRE_ARCHIVE_MANIFEST {nb} объект. ARCHIVE_INTEGRITY = PASS болохоос өмнө идэвхтэй бүтэц үүсгэх, хуулах үйлдэл эхлэхгүй; "
                "PASS биш бол гүйцэтгэл зогсоно.")
    return (f"- **Strict legacy archive preservation:** the {len(mv)} direct children of the source root (original GDA folder included) move intact "
            f"into the dated archive; IDs, names, paths, parent-child links, empty folders, duplicates, native objects and the excluded folder are "
            f"preserved. PRE_ARCHIVE_MANIFEST: {nb} objects. No active folder/register/copy action runs before ARCHIVE_INTEGRITY = PASS; "
            "any other result stops execution.")
