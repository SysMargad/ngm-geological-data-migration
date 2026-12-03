"""Automated plan validation (prompt §21) and approved-snapshot mechanism.

States are kept separate:
  PLAN_VALID              – every structural check passed (no FAIL)
  READY_FOR_REVIEW        – PLAN_VALID and the review package was generated
  APPROVED_FOR_EXECUTION  – only after the USER records an approval whose hash matches an immutable
                            snapshot (create_approved_snapshot is run by the user, never by the planner)
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .common import collision_key, components_issues, utc_now, write_json
from .migration_planner import COPY_ACTIONS, DISPOSITIONS, STAGES
from .policy import ProductionWriteBlocked, compute_plan_hash

ALLOWED_OPS = {"verify_gate", "create_folder", "create_file", "move_file", "copy_file"}


class PlanValidator:
    def __init__(self, plan: dict[str, Any], source_files: list[dict[str, Any]], source_folders: list[dict[str, Any]],
                 spec: dict[str, Any], scan: dict[str, Any] | None, connector_coverage: dict[str, Any] | None,
                 exploration_root_label: str, gda_root: str, archive_root: str):
        self.p = plan
        self.files = source_files
        self.folders = source_folders
        self.spec = spec
        self.scan = scan or {}
        self.cov = connector_coverage
        self.root = exploration_root_label
        self.gda = f"{exploration_root_label}/{gda_root}"
        self.arch = f"{exploration_root_label}/{archive_root}"
        self.checks: list[dict[str, Any]] = []

    def _c(self, cid: str, name: str, ok: bool | None, detail: str, n: int | None = None, warn: bool = False) -> None:
        status = "PASS" if ok else ("WARN" if warn else "FAIL")
        if ok is None:
            status = "NOT_APPLICABLE"
        self.checks.append({"check_id": cid, "check": name, "status": status, "count": n, "detail": detail})

    # ------------------------------------------------------------------------------------------
    def run(self) -> dict[str, Any]:
        p, rows, actions = self.p, self.p["plan_rows"], self.p["actions"]
        by_file = Counter(r["source_file_id"] for r in rows)
        aid = {a["action_id"]: a for a in actions}
        tf = {t["plan_id"]: t for t in p["target_folders"]}

        # V01 coverage
        unverified = len(self.cov["unverified_folders"]) if self.cov else None
        ok = self.scan.get("coverage_status") == "COMPLETE" and (unverified in (None, 0))
        self._c("V01", "Complete accessible inventory coverage", ok,
                f"scan coverage={self.scan.get('coverage_status')}; connector folders without complete listing={unverified}")
        # V02 one primary disposition
        src_ids = {f["file_id"] for f in self.files}
        dup_rows = [k for k, v in by_file.items() if v > 1]
        missing = src_ids - set(by_file)
        extra = set(by_file) - src_ids
        bad = [r for r in rows if r["migration_action"] not in DISPOSITIONS]
        self._c("V02", "Exactly one primary disposition per included source", not (dup_rows or missing or extra or bad),
                f"rows={len(rows)} sources={len(src_ids)} duplicates={len(dup_rows)} missing={len(missing)} extra={len(extra)} invalid={len(bad)}", len(rows))
        # V03 exclusion integrity
        ex = p["excluded"]
        ex_paths = [e["full_path"] for e in ex]
        leaked = [f for f in self.files if any(f["full_path"].startswith(x + "/") for x in ex_paths)]
        leaked_f = [f for f in self.folders if any(f["full_path"].startswith(x + "/") or f["full_path"] == x for x in ex_paths)]
        inspected = [e for e in ex if e["descendants_inspected"]]
        self._c("V03", "Exclusion integrity (opaque subtree, no descendants inventoried)", not (leaked or leaked_f or inspected),
                f"excluded_roots={len(ex)} leaked_files={len(leaked)} leaked_folders={len(leaked_f)} inspected={len(inspected)}", len(ex))
        # V04 scope consistency
        copy = [r for r in rows if r["migration_action"] in COPY_ACTIONS]
        # D-ARCH-03 RECREATE_ACTIVE_STRUCTURE: non-GDA copies are legitimate only at the identical relative path under the root
        def _non_gda_ok(r):
            rel_dir = r["relative_path"].rsplit("/", 1)[0] if "/" in r["relative_path"] else ""
            want = self.gda.rsplit("/", 1)[0] + (("/" + rel_dir) if rel_dir else "")
            return r.get("scope") == "NON_GDA" and r["target_folder_template"] == "NON_GDA_PRESERVED_STRUCTURE" and r["target_folder_path"] == want
        non_gda = [r for r in copy if _non_gda_ok(r)]

        # owner-approved lifecycle destination in an Exploration Stage domain (PROJECT_CONFIG.lifecycle_destinations, APPROVED only)
        def _dest_ok(r):
            return (str(r["target_folder_template"]).startswith("LIFECYCLE_DESTINATION:") and "LIFECYCLE_DESTINATION[" in (r.get("reason") or "")
                    and r["target_folder_path"].startswith(self.root + "/") and not r["target_folder_path"].startswith(self.gda + "/"))
        dest = [r for r in copy if _dest_ok(r)]
        out_scope = [r for r in copy if not r["target_folder_path"].startswith(self.gda + "/") and not _non_gda_ok(r) and not _dest_ok(r)]
        ref_in_gda = [r for r in rows if r["migration_action"] == "REFERENCE_ONLY" and r["original_path"].startswith(self.gda + "/")]
        self._c("V04", "Source and target scope consistency", not (out_scope or ref_in_gda),
                f"copy targets outside GDA={len(out_scope)}; REFERENCE_ONLY inside GDA={len(ref_in_gda)}; "
                f"non-GDA copies at identical relative path (D-ARCH-03)={len(non_gda)}; owner-approved lifecycle destinations={len(dest)}")
        # V05 target folders exist in manifest / registry
        manifest = {f["template_path"] for f in self.spec["folders"]}
        no_tmpl = [r for r in copy if r["target_folder_template"] not in manifest and not _non_gda_ok(r) and not _dest_ok(r)]
        no_tf = [r for r in copy if r["target_folder_plan_id"] not in tf]
        self._c("V05", "Target folder existence in planned manifest", not (no_tmpl or no_tf),
                f"templates not in master manifest={len(no_tmpl)}; copies without planned folder={len(no_tf)}", len(copy))
        # V06 filename compliance
        bad_names = [r for r in copy if components_issues([r["proposed_physical_filename"]])[0]]
        bad_reg = [e for e in p["catalog_plan"] if e["status"].startswith("PLANNED") and e["naming_disposition"] != "PASS_CANONICAL"]
        self._c("V06", "Filename compliance (executable names safe; generated names canonical)", not (bad_names or bad_reg),
                f"unsafe copy names={len(bad_names)}; non-canonical planned registers={len(bad_reg)}")
        # V07 applicable master rule
        nrules = {r["rule_id"] for r in self.spec["naming"]["n_rules"]} | {r["rule_id"] for r in self.spec["naming"]["cat_rules"]}
        no_rule = [r for r in copy if (not r["classification_rule_id"] or r["naming_rule_id"] not in nrules)
                   and not (_non_gda_ok(r) and r.get("naming_category") == "X")]
        self._c("V07", "Applicable master naming/classification rule for every copy", not no_rule, f"copies without valid rule={len(no_rule)}", len(copy))
        # V08 entity relationships
        unres = [r for r in copy if r["unresolved_tokens"]]
        self._c("V08", "Required entity relationships resolved for copies", not unres, f"copies with unresolved tokens={len(unres)}")
        # V09 placeholders in executable actions
        ph_exec = [a for a in actions if a["executable"] and "[" in json.dumps([a.get("destination_name"), a.get("destination_parent_ref")])]
        ph_blocked = [a for a in actions if "[" in str(a.get("destination_name") or "")]
        ph_blocked_ok = all(any(b.startswith("ARCHIVE_DATE_NOT_SET") for b in a["blockers"]) for a in ph_blocked)
        self._c("V09", "No unresolved placeholders in executable actions", not ph_exec and ph_blocked_ok,
                f"executable with placeholder={len(ph_exec)}; blocked placeholder actions={len(ph_blocked)} (all ARCHIVE_DATE_NOT_SET={ph_blocked_ok})")
        # V10 destination collisions
        keys: Counter = Counter()
        for a in actions:
            if a["operation"] in ("create_folder", "create_file", "copy_file"):
                parent = a.get("destination_folder_plan_id") if a["operation"] != "create_folder" else a.get("destination_parent_ref")
                keys[(parent, collision_key(str(a.get("destination_name"))))] += 1
        coll = [k for k, v in keys.items() if v > 1]
        tf_ck = Counter(t["collision_key"] for t in p["target_folders"])
        self._c("V10", "No destination collisions (NFC+casefold)", not coll and max(tf_ck.values(), default=1) == 1,
                f"colliding action destinations={len(coll)}; folder key duplicates={sum(1 for v in tf_ck.values() if v > 1)}")
        # V11 overwrite / forbidden ops
        bad_ops = [a for a in actions if a["operation"] not in ALLOWED_OPS]
        ow = [a for a in actions if a["execution_policy"].get("allow_overwrite") or a["execution_policy"].get("allow_delete")]
        self._c("V11", "No unauthorized overwrite/delete operations", not (bad_ops or ow), f"forbidden ops={len(bad_ops)}; overwrite/delete flags={len(ow)}")
        # V12 bundle integrity
        bstate = defaultdict(set)
        dup_secondary = 0
        for r in rows:
            if r["bundle_id"]:
                if str(r.get("duplicate_resolution") or "").startswith("SECONDARY_OF:"):
                    dup_secondary += 1      # DR-01 re-upload duplicate: its primary is copied as the bundle member
                    continue
                bstate[r["bundle_id"]].add(r["migration_action"])
        broken = [b for b, s in bstate.items() if s & set(COPY_ACTIONS) and s != {"COPY_BUNDLE"}
                  and len([r for r in rows if r["bundle_id"] == b and not str(r.get("duplicate_resolution") or "").startswith("SECONDARY_OF:")]) > 1]
        self._c("V12", "No broken required bundle members (bundles copied whole or not at all)", not broken, f"split bundles={len(broken)}; DR-01 secondaries excluded={dup_secondary}", len(bstate))
        # V13/V14 dependencies + ordering
        missing_dep = [(a["action_id"], d) for a in actions for d in a["dependencies"] if d not in aid]
        order_bad = [a for a in actions for d in a["dependencies"] if d in aid and aid[d]["seq"] >= a["seq"]]
        stage_idx = {s: i for i, s in enumerate(STAGES)}
        stage_bad = [a for a in actions for d in a["dependencies"] if d in aid and stage_idx[aid[d]["stage"]] > stage_idx[a["stage"]]]
        gate = next((a["action_id"] for a in reversed(actions) if a["stage"] == "S3_ARCHIVE_VERIFY"), None)   # terminal archive gate
        copies_no_gate = [a for a in actions if a["operation"] == "copy_file" and gate not in a["dependencies"]]
        self._c("V13", "Valid dependencies", not missing_dep, f"dangling dependencies={len(missing_dep)}")
        self._c("V14", "Valid action ordering (acyclic, stage order, copy after archive gate)", not (order_bad or stage_bad or copies_no_gate),
                f"dependency after dependant={len(order_bad)}; stage inversions={len(stage_bad)}; copies not gated={len(copies_no_gate)}")
        # V15 idempotency keys
        ik = Counter(a["idempotency_key"] for a in actions)
        rk = Counter(r["idempotency_key"] for r in rows)
        self._c("V15", "Unique idempotency keys", max(ik.values(), default=1) == 1 and max(rk.values(), default=1) == 1,
                f"action key duplicates={sum(1 for v in ik.values() if v > 1)}; row key duplicates={sum(1 for v in rk.values() if v > 1)}")
        # V16 source metadata consistency
        fmeta = {f["file_id"]: f for f in self.files}
        mism = [pc for pc in p["preconditions"] if pc["kind"] == "FILE" and pc["source_id"] in fmeta and
                (fmeta[pc["source_id"]]["name"] != pc["name"] or fmeta[pc["source_id"]]["size_bytes"] != pc.get("size_bytes", fmeta[pc["source_id"]]["size_bytes"]))]
        self._c("V16", "Source metadata consistency (preconditions = inventory)", not mism, f"mismatches={len(mism)}", len(p["preconditions"]))
        # V17 capabilities
        cap = [a for a in actions if any(b.startswith("CAPABILITY_UNVERIFIED") for b in a["blockers"])]
        self._c("V17", "Sufficient copy and archive capabilities", False if cap else True,
                f"actions blocked by unverified capability={len(cap)} (connector identity reports canMove/canEdit=false; verify with executing identity)",
                len(cap), warn=True)
        # V18 storage
        st = p["storage"]
        self._c("V18", "Storage estimates present", bool(st), f"rows={len(st)}; new copy GiB={next((s['known_gib'] for s in st if s['scope'] == 'ALL'), 0)}")
        # V19 traceability
        rowmig = {r["migration_id"] for r in rows}
        untraced = [a for a in actions if a["operation"] == "copy_file" and (a["migration_id"] not in rowmig or a["source_id"] not in fmeta)]
        no_reason = [r for r in rows if r["migration_action"] in ("NEEDS_REVIEW",) and not r["reason"]]
        self._c("V19", "Complete traceability (action -> plan row -> source; review reasons)", not (untraced or no_reason),
                f"untraced copy actions={len(untraced)}; review rows without reason={len(no_reason)}")
        # V20 reconciliation totals
        disp_total = sum(Counter(r["migration_action"] for r in rows).values())
        gda_files = sum(1 for f in self.files if f["full_path"].startswith(self.gda + "/"))
        arch_files = sum(a["files_in_subtree"] or 0 for a in p["archive"] if a["action"] == "MOVE_INTACT_TO_ARCHIVE" and a.get("archive_scope") != "NON_GDA")
        nongda_rows = [a for a in p["archive"] if a.get("archive_scope") == "NON_GDA" or a["action"].startswith("RETAIN_IN_PLACE_PENDING")]
        nongda = sum(a["files_in_subtree"] or 0 for a in nongda_rows)
        nongda_arch = sum(a["files_in_subtree"] or 0 for a in nongda_rows if a["action"] == "MOVE_INTACT_TO_ARCHIVE")
        mixed = len({a["action"] for a in nongda_rows}) > 1
        ok20 = disp_total == len(self.files) and arch_files == gda_files and gda_files + nongda == len(self.files) and not mixed
        self._c("V20", "Correct reconciliation totals", ok20,
                f"dispositions={disp_total} files={len(self.files)}; GDA files={gda_files} archived-subtree files={arch_files}; "
                f"non-GDA files={nongda} (archived={nongda_arch}, retained={nongda - nongda_arch}); mixed non-GDA decision={mixed}")
        # V21 archive self-recursion
        moved_paths = [a["original_path"] for a in p["archive"] if a["action"].startswith("MOVE_INTACT")]
        recursive = [m for m in moved_paths if self.arch.startswith(m + "/") or self.arch == m]
        arch_in_src = [f for f in self.folders if f["full_path"] == self.arch or f["full_path"].startswith(self.arch + "/")]
        copy_from_arch_outputs = [r for r in copy if r["original_path"].startswith(self.arch + "/")]
        self._c("V21", "Archive self-recursion prevention", not (recursive or arch_in_src or copy_from_arch_outputs),
                f"archive under moved branch={len(recursive)}; pre-existing archive folders in source={len(arch_in_src)}; copies sourced from archive outputs={len(copy_from_arch_outputs)}")
        # V22 plan hash
        recomputed = compute_plan_hash(actions, p["preconditions"], p["meta"]["policy"])
        self._c("V22", "Plan hash verification", recomputed == p["meta"]["plan_hash"], f"recorded={p['meta']['plan_hash'][:16]}… recomputed={recomputed[:16]}…")
        # V23 production protection
        exe = [a for a in actions if a["executable"]]
        self._c("V23", "No action executable without approval", not exe, f"executable actions={len(exe)} (expected 0 before approval)")

        fails = [c for c in self.checks if c["status"] == "FAIL"]
        status = "PLAN_VALID" if not fails else "PLAN_INVALID"
        return {"validation_status": status, "checks": self.checks, "fail_count": len(fails),
                "warn_count": sum(1 for c in self.checks if c["status"] == "WARN"), "validated_at": utc_now(),
                "plan_version": p["meta"]["plan_version"], "plan_hash": p["meta"]["plan_hash"], "approval_state": "NOT_APPROVED"}


def render_qa_report(result: dict[str, Any], plan_meta: dict[str, Any]) -> str:
    lines = ["MIGRATION PLAN QA REPORT", "=" * 72, f"Plan version : {plan_meta['plan_version']}", f"Plan hash    : {plan_meta['plan_hash']}",
             f"Validated at : {result['validated_at']}", f"Result       : {result['validation_status']} (FAIL={result['fail_count']}, WARN={result['warn_count']})",
             f"Approval     : {plan_meta['approval_state']}  |  PRODUCTION_EXECUTION = NOT_AUTHORIZED", "", "Checks:"]
    for c in result["checks"]:
        lines.append(f"  [{c['status']:<14}] {c['check_id']} {c['check']}")
        lines.append(f"                   {c['detail']}")
    lines += ["", "Counts:", json.dumps(plan_meta["counts"], indent=2, ensure_ascii=False), "",
              "Executable actions are 0 by design: every action carries PLAN_NOT_APPROVED plus input/rule/naming/capability blockers.",
              "APPROVED_FOR_EXECUTION can only be reached by a user-recorded approval of an immutable snapshot (see README)."]
    return "\n".join(lines) + "\n"


def create_approved_snapshot(plan: dict[str, Any], approved_by: str, approval_ref: str, out_path: Path,
                             cleared_blockers: set[str] | None = None, migration_date: str | None = None) -> dict[str, Any]:
    """USER-INVOKED ONLY. Freeze the actions whose blockers are all cleared into an immutable snapshot.

    An action is included only if every remaining blocker is in `cleared_blockers` (the approval
    itself clears PLAN_NOT_APPROVED). The snapshot hash covers included actions, their source
    preconditions and the policy. Execution requires the operator to supply this hash.
    """
    if not approved_by or not approval_ref:
        raise ProductionWriteBlocked("Approval requires approved_by and approval_ref.")
    if plan["meta"].get("validation_status") != "PLAN_VALID":
        raise ProductionWriteBlocked("Only a PLAN_VALID plan can be approved.")
    cleared = {"PLAN_NOT_APPROVED"} | (cleared_blockers or set())
    actions = plan["actions"]
    if migration_date:
        from .archive_manager import apply_migration_date
        actions = apply_migration_date(actions, migration_date)
    inc = []
    for a in actions:
        if all(b in cleared or b.split(":")[0] in cleared for b in a["blockers"]):
            inc.append({**a, "blockers": [], "executable": True})
    ids = {a["source_id"] for a in inc if a.get("source_id")}
    pre = [p for p in plan["preconditions"] if p["source_id"] in ids or p.get("kind") == "ANCHOR"]
    h = compute_plan_hash(inc, pre, plan["meta"]["policy"])
    snap = {"plan_version": plan["meta"]["plan_version"], "full_plan_hash": plan["meta"]["plan_hash"], "plan_hash": h, "actions": inc,
            "source_preconditions": pre, "policy": plan["meta"]["policy"], "created_at": utc_now(),
            "archive_baseline": plan.get("archive_baseline") or [],
            "approval": {"approved_by": approved_by, "approval_ref": approval_ref, "cleared_blockers": sorted(cleared)}}
    write_json(Path(out_path), snap)
    return snap
