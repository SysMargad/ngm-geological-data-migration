"""Plan batched parentId verification queries from captured bulk pages.

Never includes the excluded folder ID. Groups folders so that expected children <= limit.
Writes batches JSON to <out>. Read-only helper.
"""
import json, glob, sys
pages_glob, out, excluded = sys.argv[1], sys.argv[2], sys.argv[3]
root = sys.argv[4]
recs = {}
for p in sorted(glob.glob(pages_glob)):
    for x in json.load(open(p, encoding="utf-8"))["files"]:
        recs[x["id"]] = x
folders = [root] + [i for i, x in recs.items() if x["mimeType"] == "application/vnd.google-apps.folder" and i != excluded]
kids = {}
for x in recs.values():
    kids[x["parentId"]] = kids.get(x["parentId"], 0) + 1
batches, cur, cnt = [], [], 0
for f in sorted(folders, key=lambda i: -kids.get(i, 0)):
    k = kids.get(f, 0)
    if cur and (cnt + k > 800 or len(cur) >= 45):
        batches.append(cur); cur, cnt = [], 0
    cur.append(f); cnt += k
if cur: batches.append(cur)
q = [" or ".join(f"parentId = '{i}'" for i in b) for b in batches]
json.dump({"batches": batches, "queries": q}, open(out, "w", encoding="utf-8"), indent=1)
print(len(batches), [len(b) for b in batches], [sum(kids.get(i,0) for i in b) for b in batches])
