"""Build a sample-label -> measurement-day evidence register from instrument reading tables (read-only inputs).

Each input is "<drive_file_id>=<local xlsx path>=<fallback YYYYMMDD>": the table is scanned for cells whose text matches
--label-regex; the day comes from the row's 'Date' column when present, otherwise from the fallback day (the date
stated in the source file name) and that basis is recorded. Keys are normalised with --key-regex/--key-template so that
photo names and table labels can be joined; a key that maps to more than one day or more than one label is marked
ambiguous and is never used. Output: CSV register + JSON fragment for PROJECT_CONFIG.evidence_registers.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

import openpyxl


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", action="append", required=True)
    ap.add_argument("--register-id", required=True)
    ap.add_argument("--label-regex", default=r"(?i)^bk")
    ap.add_argument("--key-regex", required=True)
    ap.add_argument("--key-template", required=True)
    ap.add_argument("--key-int-groups", default="1")
    ap.add_argument("--out-csv", type=Path, required=True)
    ap.add_argument("--out-json", type=Path, required=True)
    ap.add_argument("--inventory", type=Path, help="SOURCE_FILE_INVENTORY.csv to record the source paths")
    a = ap.parse_args()
    inv = {}
    if a.inventory:
        inv = {r["file_id"]: r["relative_path"] for r in csv.DictReader(a.inventory.open(encoding="utf-8-sig"))}
    ints = [int(x) for x in a.key_int_groups.split(",") if x]
    krx = re.compile(a.key_regex, re.I)
    obs = defaultdict(list)
    for spec in a.input:
        fid, path, fallback = spec.split("=", 2)
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for ws in wb.worksheets:
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                continue
            hdr = [str(h).strip() if h else "" for h in rows[0]]
            di = [i for i, h in enumerate(hdr) if h == "Date"]
            for n, r in enumerate(rows[1:], start=2):
                for c in r:
                    if isinstance(c, str) and re.match(a.label_regex, c.strip()):
                        label = c.strip()
                        if di and r[di[0]]:
                            v = r[di[0]]
                            day = v.strftime("%Y%m%d") if hasattr(v, "strftime") else str(v).replace("-", "")[:8]
                            basis = f"{fid} sheet '{ws.title}' row {n}: Vanta 'Date' column"
                        else:
                            day = fallback
                            basis = f"{fid} sheet '{ws.title}' row {n}: date stated in the source file name (no Date column)"
                        m = krx.match(label)
                        if not m:
                            continue
                        g = [m.group(0)] + [x or "" for x in m.groups()]
                        for i in ints:
                            g[i] = str(int(g[i])) if g[i] else g[i]
                        key = a.key_template.format(*g).upper()
                        obs[key].append({"label": label, "day": day, "source_file_id": fid, "source_path": inv.get(fid, ""), "basis": basis})
    entries, rows_out = {}, []
    for key, os_ in sorted(obs.items()):
        days = sorted({o["day"] for o in os_})
        labels = sorted({re.sub(r"[^A-Z0-9\-]", "-", o["label"].upper()) for o in os_})
        e = {"sample_id": labels[0] if len(labels) == 1 else None, "day": days[0] if len(days) == 1 else None,
             "basis": "; ".join(sorted({o["basis"].split(":")[0] + ":" + o["basis"].split(":", 1)[1] for o in os_}))[:400]}
        amb = []
        if len(days) > 1:
            amb.append("days " + ",".join(days))
        if len(labels) > 1:
            amb.append("labels " + ",".join(labels))
        if amb:
            e["ambiguous"] = "; ".join(amb)
        entries[key] = e
        rows_out.append({"key": key, "sample_id": e["sample_id"] or "", "day": e["day"] or "", "ambiguous": e.get("ambiguous", ""),
                         "observations": len(os_), "source_files": ";".join(sorted({o["source_file_id"] for o in os_})),
                         "source_paths": ";".join(sorted({o["source_path"] for o in os_ if o["source_path"]})), "basis": e["basis"]})
    with a.out_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        w.writerows(rows_out)
    frag = {"register_id": a.register_id, "key_regex": a.key_regex, "key_template": a.key_template, "key_int_groups": ints,
            "entries": entries, "status": "PROPOSED", "register_file": a.out_csv.name,
            "evidence": "sample labels and reading dates read from instrument reading tables (connector download, read-only)"}
    a.out_json.write_text(json.dumps(frag, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(entries)} keys, {sum(1 for e in entries.values() if e.get('ambiguous'))} ambiguous")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
