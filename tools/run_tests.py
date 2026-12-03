"""Run the automated test suite and record the ACTUAL results.

Writes data/test_results.json (read by the report generator) and docs/TEST_REPORT.md.
Nothing is claimed that pytest did not report.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATEGORIES = {1: "Master manifest parsing", 2: "Catalog extraction and schema preservation", 3: "Fullwidth QA／QC path preservation",
              4: "Dynamic scope resolution", 5: "Exclusion root handling", 6: "Exclusion bypass through shortcuts", 7: "Pagination",
              8: "Inventory idempotency", 9: "Classification precedence", 10: "Conflicting classification rules", 11: "Unknown entity handling",
              12: "Naming rule matching", 13: "Native Google object titles", 14: "GIS sidecar preservation", 15: "QField bundle preservation",
              16: "Duplicate checksum handling", 17: "Path collision detection", 18: "Mandatory template generation", 19: "Plan schema validation",
              20: "Plan hash verification", 21: "Production write protection", 22: "Archive self-recursion prevention",
              23: "Copy retry idempotency", 24: "API timeout reconciliation", 25: "Checkpoint and resume", 26: "Source changes after approval",
              27: "Rollback safety", 28: "Count reconciliation", 29: "Excel and CSV consistency", 30: "Staging ZIP integrity"}
PL = {1: "Multiple independent projects", 2: "Disabled records", 3: "WHOLE_AREA", 4: "MULTI_AREA", 5: "Unresolved scope", 6: "Multiple campaign years",
      7: "Missing optional fields", 8: "Duplicate URLs", 9: "Overlapping roots", 10: "Invalid JSON", 11: "Configuration conflicts",
      12: "Project-specific exclusions", 13: "Unicode and Mongolian names", 14: "Config hashing, versioning, pre-execution revalidation",
      15: "Isolated multi-project batch run"}


BASELINE_CONFIG = "config/history/migration_config_MIG-CFG-1.1.json"     # previous master baseline (GDA_v1.1)


def _run(xml: Path, config: str | None):
    cmd = [sys.executable, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider", f"--junitxml={xml}"]
    env = {**__import__("os").environ, "PYTHONIOENCODING": "utf-8"}
    env.pop("NGM_TEST_CONFIG", None)
    if config:
        env["NGM_TEST_CONFIG"] = config
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    finished = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return proc, started, finished


def _cases(xml: Path) -> list[dict]:
    root = ET.parse(xml).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    out = []
    for tc in suite.iter("testcase"):
        status, msg = "passed", ""
        for tag in ("failure", "error", "skipped"):
            el = tc.find(tag)
            if el is not None:
                status = {"failure": "failed", "error": "error", "skipped": "skipped"}[tag]
                msg = (el.get("message") or "")[:300]
        out.append({"file": tc.get("classname"), "name": tc.get("name"), "status": status, "message": msg})
    return out


def main() -> int:
    xml = ROOT / "data" / "pytest_junit.xml"
    proc, started, finished = _run(xml, None)
    # the identical suite re-run on the previous master baseline (regression evidence; plan-level v1.2 tests skip there)
    bxml = ROOT / "data" / "pytest_junit_baseline_v11.xml"
    bproc = None
    if (ROOT / BASELINE_CONFIG).exists():
        bproc, bstart, bfin = _run(bxml, BASELINE_CONFIG)
        bcases = _cases(bxml)
        bcnt = {k: sum(1 for c in bcases if c["status"] == k) for k in ("passed", "failed", "error", "skipped")}
        baseline = {"config": BASELINE_CONFIG, "started_at": bstart, "finished_at": bfin, "exit_code": bproc.returncode, "total": len(bcases),
                    **bcnt, "pytest_tail": bproc.stdout.strip().splitlines()[-1:] if bproc.stdout else [],
                    "not_passed": [c for c in bcases if c["status"] != "passed"]}
    else:
        baseline = None
    root = ET.parse(xml).getroot()
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    cases = []
    for tc in suite.iter("testcase"):
        status = "passed"
        msg = ""
        for tag in ("failure", "error", "skipped"):
            el = tc.find(tag)
            if el is not None:
                status = {"failure": "failed", "error": "error", "skipped": "skipped"}[tag]
                msg = (el.get("message") or "")[:300]
        cases.append({"file": tc.get("classname"), "name": tc.get("name"), "status": status, "seconds": float(tc.get("time") or 0), "message": msg})
    cnt = defaultdict(int)
    for c in cases:
        cnt[c["status"]] += 1
    cat: dict[str, list[str]] = defaultdict(list)
    for c in cases:
        m = re.match(r"test_(\d\d)", c["name"])
        if m:
            cat[f"C{int(m.group(1)):02d}"].append(c["status"])
            for extra in re.findall(r"_(\d\d)_", c["name"][7:]):        # e.g. test_18_30_... covers both
                if 1 <= int(extra) <= 30:
                    cat[f"C{int(extra):02d}"].append(c["status"])
        m = re.match(r"test_pl(\d\d)", c["name"])
        if m:
            cat[f"PL{int(m.group(1)):02d}"].append(c["status"])
    res = {"command": "python tools/run_tests.py  (" + " ".join(["python", "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"]) + ")",
           "started_at": started, "finished_at": finished, "exit_code": proc.returncode, "total": len(cases), "passed": cnt["passed"],
           "failed": cnt["failed"], "errors": cnt["error"], "skipped": cnt["skipped"], "cases": cases,
           "categories": {k: ("PASS" if v and all(s == "passed" for s in v) else "FAIL") for k, v in sorted(cat.items())},
           "python": sys.version.split()[0], "pytest_tail": proc.stdout.strip().splitlines()[-1:] if proc.stdout else [],
           "active_config": "config/migration_config.json", "baseline_run": baseline}
    (ROOT / "data" / "test_results.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    L = ["# Automated Test Report", "", f"- Command: `{res['command']}`", f"- Run: {started} → {finished} (Python {res['python']})",
         f"- Result: **{res['passed']} passed, {res['failed']} failed, {res['errors']} errors, {res['skipped']} skipped** of {res['total']} (exit code {proc.returncode})",
         f"- pytest summary line: `{' '.join(res['pytest_tail'])}`",
         f"- Active configuration: `{res['active_config']}`",
         (f"- Baseline re-run (`NGM_TEST_CONFIG={baseline['config']}`): **{baseline['passed']} passed, {baseline['failed']} failed, "
          f"{baseline['error']} errors, {baseline['skipped']} skipped** of {baseline['total']} (exit code {baseline['exit_code']}); skipped = plan-level "
          "GDA_v1.2 tests that need the v1.2 configuration") if baseline else "- Baseline re-run: not available", "",
         "All Drive interactions in tests use the in-memory `MockDriveClient` with synthetic IDs (`M-…`, `MOCKPROJ…`). No test touches Google Drive.", "",
         "## Prompt §29 categories", "", "| # | Category | Status | Tests |", "|---|---|---|---|"]
    for n, name in CATEGORIES.items():
        k = f"C{n:02d}"
        tests = [c["name"] for c in cases if re.match(rf"test_{n:02d}(_|[a-z])", c["name"]) or re.search(rf"_{n:02d}_", c["name"][7:])]
        L.append(f"| {n} | {name} | {res['categories'].get(k, 'NOT_COVERED')} | {', '.join(tests)} |")
    L += ["", "## PROJECT_LIST multi-project contract", "", "| # | Category | Status | Tests |", "|---|---|---|---|"]
    for n, name in PL.items():
        k = f"PL{n:02d}"
        tests = [c["name"] for c in cases if c["name"].startswith(f"test_pl{n:02d}")]
        L.append(f"| {n} | {name} | {res['categories'].get(k, 'NOT_COVERED')} | {', '.join(tests)} |")
    L += ["", "## All test cases", "", "| test | status | seconds |", "|---|---|---|"]
    L += [f"| {c['file']}::{c['name']} | {c['status']} | {c['seconds']:.2f} |" for c in cases]
    fails = [c for c in cases if c["status"] in ("failed", "error")]
    L += ["", "## Failures", ""] + ([f"- {c['name']}: {c['message']}" for c in fails] or ["None."])
    L += ["", "## Limitations", "",
          "- Mutation, retry, timeout, resume and rollback behaviour is verified against the mock Drive only; live Drive API semantics "
          "(quota, eventual consistency, Shared Drive permission edge cases) are not exercised.",
          "- QGIS/QField project openability is not tested (no QGIS runtime); bundles are verified structurally.",
          "- The connector inventory provides no checksums, so checksum-based duplicate logic is verified with synthetic MD5 values only."]
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "TEST_REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"{res['passed']} passed, {res['failed']} failed, {res['errors']} errors, {res['skipped']} skipped (exit {proc.returncode})")
    if baseline:
        print(f"baseline {baseline['config']}: {baseline['passed']} passed, {baseline['failed']} failed, {baseline['error']} errors, "
              f"{baseline['skipped']} skipped (exit {baseline['exit_code']})")
    return proc.returncode or (bproc.returncode if bproc else 0)


if __name__ == "__main__":
    sys.exit(main())
