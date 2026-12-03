"""Archive one Drive-connector search page (JSON) into the inventory evidence folder.

Usage: python tools/capture_connector_page.py <saved_tool_result> <dest_dir> <prefix>
Prints: page file name, file count, next page token (or <NONE>).
Read-only helper: it never contacts Drive.
"""
import json, shutil, sys
from pathlib import Path

src, dest, prefix = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
dest.mkdir(parents=True, exist_ok=True)
n = len(list(dest.glob(f"{prefix}_page_*.json"))) + 1
out = dest / f"{prefix}_page_{n:03d}.json"
shutil.copyfile(src, out)
d = json.loads(out.read_text(encoding="utf-8"))
print(out.name, len(d.get("files", [])))
print(d.get("nextPageToken", "<NONE>"))
