"""Shared utilities: canonical JSON, hashing, CSV I/O, path normalisation and portability checks.

All functions are deterministic and side-effect free except explicit file writers.
"""
from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

FULLWIDTH_SLASH = "／"  # 'QA／QC' path component character – must never be NFKC-normalised
FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
NATIVE_PREFIX = "application/vnd.google-apps."

WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
UNSAFE_CHARS = re.compile(r'[<>:"|?*\\/\x00-\x1f]')
VAGUE_TOKENS = re.compile(r"(?i)(^|[_\-\s.(])(final|final_final|latest|new|copy|untitled|scanned document|delete|deletw|temp)([_\-\s.)]|$)|\(\d+\)")
REPEATED_EXT = re.compile(r"(?i)\.(xlsx|xls|csv|pdf|jpg|jpeg|png|tif|tiff|docx|zip)\.\1$")
COMPOUND_EXTS = ("tif.aux.xml", "tif.ovr", "tif.msk", "shp.xml", "gpkg-wal", "gpkg-shm", "aux.xml", "tar.gz")


def utc_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path, obj: Any, indent: int = 2) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=False) + "\n", encoding="utf-8")
    return path


def sanitize_cell(value: Any) -> Any:
    """Neutralise spreadsheet formula injection for untrusted text (raw value preserved elsewhere)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") and not re.fullmatch(r"-?\d+(\.\d+)?", value):
        return "'" + value
    return value


def write_csv(path: Path, header: Sequence[str], rows: Iterable[Mapping[str, Any] | Sequence[Any]], bom: bool = True) -> int:
    """RFC4180 CSV, UTF-8 (BOM for Excel), header row 1. Returns data row count."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig" if bom else "utf-8") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
        w.writerow(header)
        for r in rows:
            if isinstance(r, Mapping):
                vals = [r.get(h, "") for h in header]
            else:
                vals = list(r)
            w.writerow(["" if v is None else sanitize_cell(v) for v in vals])
            n += 1
    return n


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    # undo formula sanitisation prefix
    for r in rows:
        for k, v in r.items():
            if isinstance(v, str) and v.startswith("'") and v[1:2] in ("=", "+", "-", "@"):
                r[k] = v[1:]
    return rows


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def collision_key(path: str) -> str:
    """NFC + casefold comparison key. Never NFKC (would fold U+FF0F into '/')."""
    return nfc(path).casefold()


def split_ext(name: str) -> tuple[str, str]:
    """Return (stem, ext) honouring compound extensions such as .tif.aux.xml and .gpkg-wal."""
    low = name.lower()
    for ce in COMPOUND_EXTS:
        if low.endswith("." + ce):
            return name[: -(len(ce) + 1)], ce
    if low.endswith("-wal") or low.endswith("-shm"):
        base = name[:-4]
        b_stem, b_ext = split_ext(base)
        return b_stem, (b_ext + name[-4:]).lower() if b_ext else name[-3:].lower()
    if "." in name.strip(".") and not name.endswith("."):
        stem, ext = name.rsplit(".", 1)
        if " " in ext or len(ext) > 12:
            return name, ""
        return stem, ext.lower()
    return name, ""


def path_component_issues(component: str, max_bytes: int = 180) -> list[str]:
    """Portability findings for a single path component (folder or file name)."""
    issues = []
    if component != component.strip():
        issues.append("LEADING_OR_TRAILING_SPACE")
    if component.endswith("."):
        issues.append("TRAILING_DOT")
    if component in ("", ".", ".."):
        issues.append("INVALID_COMPONENT")
    if UNSAFE_CHARS.search(component.replace(FULLWIDTH_SLASH, "")):
        issues.append("UNSAFE_CHARACTER")
    stem = component.split(".")[0].strip().upper()
    if stem in WINDOWS_RESERVED:
        issues.append("WINDOWS_RESERVED_NAME")
    if len(component.encode("utf-8")) > max_bytes:
        issues.append("COMPONENT_TOO_LONG")
    return issues


def path_issues(path: str, max_len: int = 240) -> list[str]:
    issues: list[str] = []
    if path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", path):
        issues.append("ABSOLUTE_PATH")
    for comp in path.split("/"):
        for i in path_component_issues(comp):
            issues.append(f"{i}:{comp}")
    if len(path) > max_len:
        issues.append("PATH_LONGER_THAN_PORTABLE_LIMIT")
    return issues


def natural_key(s: str) -> list[Any]:
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", s)]


def drive_url(file_id: str, mime: str) -> str:
    if mime == FOLDER_MIME:
        return f"https://drive.google.com/drive/folders/{file_id}"
    if mime == "application/vnd.google-apps.document":
        return f"https://docs.google.com/document/d/{file_id}/edit"
    if mime == "application/vnd.google-apps.spreadsheet":
        return f"https://docs.google.com/spreadsheets/d/{file_id}/edit"
    if mime == "application/vnd.google-apps.presentation":
        return f"https://docs.google.com/presentation/d/{file_id}/edit"
    return f"https://drive.google.com/file/d/{file_id}/view"


def stable_id(prefix: str, *parts: Any, length: int = 16) -> str:
    return f"{prefix}-{sha256_text('|'.join(str(p) for p in parts))[:length].upper()}"


def folder_of(f: dict) -> str:
    """Parent folder path of a source record. Uses the parent-derived `folder_path` when present
    (unambiguous even if a Drive name contains '/'); falls back to splitting relative_path."""
    if f.get("folder_path") is not None:
        return f["folder_path"]
    rel = f["relative_path"]
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


HARD_COMPONENT_ISSUES = ("UNSAFE_CHARACTER", "WINDOWS_RESERVED_NAME", "LEADING_OR_TRAILING_SPACE", "TRAILING_DOT", "INVALID_COMPONENT")


def components_issues(components: list[str], max_len: int = 240) -> tuple[list[str], list[str]]:
    """(hard, soft) findings for a path given as explicit components (names may contain '/')."""
    hard, soft = [], []
    for comp in components:
        for i in path_component_issues(comp):
            (hard if i in HARD_COMPONENT_ISSUES else soft).append(f"{i}:{comp}")
    if len("/".join(components)) > max_len:
        soft.append("PATH_LONGER_THAN_PORTABLE_LIMIT")
    return hard, soft
