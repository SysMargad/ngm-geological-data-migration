"""Short owner decision register (Mongolian) from the full OWNER_DECISION_REGISTER + a project triage-rules file.

Every full-register decision is mapped to exactly one essential decision (first matching rule); an unmapped decision is
an error (nothing is silently dropped). Output: DECISION_TRIAGE.csv (full -> essential mapping with class) and an .xlsx
with sheets 'Шийдвэр' (essential decisions, yellow 'Таны шийдвэр' column is the only input), 'Нотолгоотой санал'
(the evidence-resolved batch, one row per full decision) and 'Бүрэн жагсаалт'. Nothing is approved by this tool.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

CLASS_MN = {"EVIDENCE_RESOLVED": "Нотолгоогоор шийдэгдсэн техникийн санал (нэг удаа багцаар батлах)",
            "OWNER_AUTHORIZATION": "Эзэмшигчийн эрх мэдлийн шийдвэр",
            "OWNER_INFORMATION": "Эзэмшигч/багийн мэдээлэл шаардлагатай (хариултгүй бол HOLD)",
            "PROCEDURAL": "Гүйцэтгэлийн өмнөх журмын алхам (одоо шийдэхгүй)"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--register", type=Path, required=True, help="OWNER_DECISION_REGISTER_*.csv")
    ap.add_argument("--rules", type=Path, required=True)
    ap.add_argument("--plan-hash", type=Path, required=True, help="MIGRATION_PLAN_HASH.json")
    ap.add_argument("--out-xlsx", type=Path, required=True)
    ap.add_argument("--out-csv", type=Path, required=True)
    a = ap.parse_args()
    full = list(csv.DictReader(a.register.open(encoding="utf-8-sig")))
    tr = json.loads(a.rules.read_text(encoding="utf-8"))
    hj = json.loads(a.plan_hash.read_text(encoding="utf-8"))
    ess = {e["eid"]: e for e in tr["essential"]}
    mapped, groups = [], defaultdict(list)
    for r in full:
        did, text = r["Decision ID"], r["Proposed decision"]
        rule = next((x for x in tr["rules"] if re.search(x["id_regex"], did) and re.search(x.get("text_regex", ""), text, re.I)), None)
        if not rule:
            raise SystemExit(f"unmapped decision {did}: add a triage rule (nothing is dropped silently)")
        e = ess[rule["eid"]]
        groups[e["eid"]].append(r)
        mapped.append({"decision_id": did, "essential_id": e["eid"], "class": e["class"], "issue_category": r["Issue category"],
                       "proposed_decision": text, "affected_files": r["Affected file count"], "required_approval": r["Required approval"],
                       "evidence": r["Supporting evidence"][:1000], "status": "PROPOSED_NOT_APPROVED"})
    a.out_csv.parent.mkdir(parents=True, exist_ok=True)
    with a.out_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(mapped[0].keys()))
        w.writeheader()
        w.writerows(mapped)

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Шийдвэр"
    head = ["№", "Ангилал", "Шийдвэр", "Асуулт", "Санал (техникийн)", "Хариулт өгөхгүй бол", "Хамаарах шийдвэр (бүрэн бүртгэл)", "Файлын тоо",
            "Таны шийдвэр"]
    ws.append([f"BK26 эзэмшигчийн шийдвэрийн товч бүртгэл · төлөвлөгөө {hj['plan_version']} · hash {hj['plan_hash']}"])
    ws.append(["Зөвхөн шар баганыг бөглөнө. Энэ бүртгэл юуг ч батлаагүй. PRODUCTION_EXECUTION = NOT_AUTHORIZED."])
    ws.append([])
    ws.append(head)
    for c in ws[4]:
        c.font = Font(bold=True)
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for eid, e in ess.items():
        rs = groups.get(eid, [])
        nfiles = sum(int(x["Affected file count"] or 0) for x in rs)
        ws.append([eid, CLASS_MN[e["class"]], e["title_mn"], e["question_mn"], e["recommend_mn"], e["default_mn"],
                   ", ".join(x["Decision ID"] for x in rs), nfiles, ""])
        ws.cell(ws.max_row, 9).fill = yellow
    for col, wdt in zip("ABCDEFGHI", (6, 26, 30, 60, 45, 34, 40, 10, 24)):
        ws.column_dimensions[col].width = wdt
    for row in ws.iter_rows(min_row=5):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    w2 = wb.create_sheet("Нотолгоотой санал")
    w2.append(["Decision ID", "Асуудал", "Санал", "Нотолгоо", "Файлын тоо", "Батлах эрх", "Таны шийдвэр (татгалзвал тэмдэглэ)"])
    for c in w2[1]:
        c.font = Font(bold=True)
    for r in groups.get("E02", []):
        w2.append([r["Decision ID"], r["Issue category"], r["Proposed decision"], r["Supporting evidence"][:1500], r["Affected file count"],
                   r["Required approval"], ""])
        w2.cell(w2.max_row, 7).fill = yellow
    for col, wdt in zip("ABCDEFG", (16, 26, 60, 80, 10, 24, 24)):
        w2.column_dimensions[col].width = wdt
    w3 = wb.create_sheet("Бүрэн жагсаалт")
    w3.append(list(mapped[0].keys()))
    for m in mapped:
        w3.append(list(m.values()))
    w4 = wb.create_sheet("Тайлбар")
    for k, v in CLASS_MN.items():
        w4.append([k, v, sum(1 for m in mapped if m["class"] == k)])
    w4.append([])
    w4.append(["Бүрэн бүртгэлийн шийдвэр", len(mapped)])
    w4.append(["Эзэмшигчид тавих товч шийдвэр", len(ess)])
    w4.append(["Триажийн дүрэм", f"{a.rules.name} ({tr.get('version')})"])
    a.out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(a.out_xlsx)
    summary = {cls: sum(1 for m in mapped if m["class"] == cls) for cls in CLASS_MN}
    print(json.dumps({"full_decisions": len(mapped), "essential": len(ess), "by_class": summary,
                      "per_essential": {k: len(v) for k, v in groups.items()}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
