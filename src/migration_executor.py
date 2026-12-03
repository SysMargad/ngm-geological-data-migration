"""Deterministic migration executor (future APPROVED_EXECUTION; tested only against MockDriveClient).

Consumes an approved snapshot verbatim - no AI, no dynamic re-planning. Sequence:
gates (approval/hash, source refresh, capabilities) -> archive structure -> intact archive moves ->
ARCHIVE PRESERVATION GATE -> skeleton -> registers -> server-side copies -> post-verify.

Safety properties
* every mutation goes through the client, which calls ExecutionGuard.authorize() (dry-run mock excepted)
* state persisted before and after each mutation; resume trusts only DONE_VERIFIED checkpoints
* uncertain outcomes are reconciled by appProperties.ngm_action_id - never blindly retried
* any pre-existing destination with the same name (NFC+casefold) -> HOLD (no overwrite, no reuse)
* permission / source-change / ambiguity -> HOLD and stop; transient errors -> bounded retry
* never deletes, trashes, renames archive originals or changes permissions
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .archive_integrity import DATE_FOLDER_REF, baseline_digest, baseline_drift, compare, permission_fingerprint, walk_rows
from .checkpoint_manager import CheckpointManager
from .common import collision_key, utc_now
from .database import Database
from .drive_client import PermanentDriveError, RetryPolicy, TransientDriveError, UncertainOutcome, with_retry
from .inventory_scanner import detect_source_changes
from .policy import ExecutionGuard, ProductionWriteBlocked
from .progress import NullProgress

log = logging.getLogger("ngm.executor")


class Hold(Exception):
    """Stop condition requiring human review."""


class StopExecution(Hold):
    """Hard stop: always ends the run, whatever stop_on_hold says (e.g. ARCHIVE_INTEGRITY != PASS)."""


@dataclass
class ExecutionReport:
    run_id: str
    mode: str
    done: list[str] = field(default_factory=list)
    skipped_done: list[str] = field(default_factory=list)
    reused: list[str] = field(default_factory=list)
    held: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    stopped: bool = False
    stop_reason: str = ""

    @property
    def status(self) -> str:
        if self.stop_reason:
            return "STOPPED"
        if self.held or self.failed:
            return "HOLD"
        return "COMPLETED"


class MigrationExecutor:
    def __init__(self, db: Database, client: Any, snapshot: dict[str, Any], run_id: str, guard: ExecutionGuard | None = None,
                 mode: str = "APPROVED_EXECUTION", retry: RetryPolicy | None = None,
                 template_resolver: Callable[[str], Path] | None = None, stop_on_hold: bool = True, progress: Any = None):
        self.db = db
        self.client = client
        self.snap = snapshot
        self.guard = guard
        self.mode = mode
        self.retry = retry or RetryPolicy(max_retries=3, base=0.0, sleep=lambda s: None)
        self.cp = CheckpointManager(db, run_id)
        self.run_id = run_id
        self.templates = template_resolver
        self.stop_on_hold = stop_on_hold
        self.progress = progress or NullProgress()
        self.actions = sorted(snapshot["actions"], key=lambda a: a["seq"])
        self.by_id = {a["action_id"]: a for a in self.actions}
        self.folder_action = {a["destination_folder_plan_id"]: a["action_id"] for a in self.actions
                              if a["operation"] == "create_folder" and a.get("destination_folder_plan_id")}
        self.anchors = {p["plan_id"]: p["source_id"] for p in snapshot["source_preconditions"] if p.get("kind") == "ANCHOR"}

    # ------------------------------------------------------------------------------------------
    def run(self) -> ExecutionReport:
        rep = ExecutionReport(self.run_id, self.mode)
        if self.mode != "DRY_RUN":
            if self.guard is None or self.guard.approved_plan is None:
                raise ProductionWriteBlocked("Execution requires an ExecutionGuard with an approved snapshot.")
            self.guard.approved_plan.verify(self.guard.expected_hash)
        self.cp.log(None, "run_start", self.mode, "STARTED", f"actions={len(self.actions)}")
        already = {a["action_id"] for a in self.actions if self.cp.state(a["action_id"]) == "DONE_VERIFIED"}
        self.progress.start(self.actions, self.mode, self.run_id, self.snap.get("plan_version", ""), already)
        for a in self.actions:
            aid = a["action_id"]
            st = self.cp.state(aid)
            if st == "DONE_VERIFIED":
                rep.skipped_done.append(aid)
                continue
            if st == "HOLD":
                rep.held.append((aid, "previous HOLD not cleared"))
                self.progress.update(a, "HOLD", "previous HOLD not cleared")
                if self.stop_on_hold:
                    rep.stopped = True
                    break
                continue
            unmet = [d for d in a["dependencies"] if self.cp.state(d) != "DONE_VERIFIED"]
            if unmet:
                rep.held.append((aid, f"unmet dependencies {unmet[:3]}"))
                self.cp.set(aid, a["idempotency_key"], "HOLD", error="UNMET_DEPENDENCY")
                self.progress.update(a, "HOLD", f"unmet dependencies {unmet[:3]}")
                if self.stop_on_hold:
                    rep.stopped = True
                    break
                continue
            try:
                dest, reused = self._execute(a, st)
                self.cp.set(aid, a["idempotency_key"], "DONE_VERIFIED", destination_id=dest)
                self.cp.log(aid, a["operation"], self.mode, "DONE_VERIFIED", f"dest={dest} reused={reused}")
                (rep.reused if reused else rep.done).append(aid)
                self.progress.update(a, "REUSED" if reused else "DONE_VERIFIED")
            except (Hold, PermanentDriveError, ProductionWriteBlocked) as e:
                self.cp.set(aid, a["idempotency_key"], "HOLD", error=f"{type(e).__name__}: {e}")
                self.cp.log(aid, a["operation"], self.mode, "HOLD", str(e))
                rep.held.append((aid, str(e)))
                self.progress.update(a, "HOLD", str(e))
                if isinstance(e, StopExecution):
                    rep.stopped, rep.stop_reason = True, str(e)
                    self.cp.log(aid, a["operation"], self.mode, "STOPPED", str(e))
                    break
                if self.stop_on_hold:
                    rep.stopped = True
                    break
            except TransientDriveError as e:
                self.cp.set(aid, a["idempotency_key"], "FAILED_RETRYABLE", error=str(e))
                rep.failed.append((aid, str(e)))
                self.progress.update(a, "FAILED_RETRYABLE", str(e))
                rep.stopped = True
                break
        self.cp.log(None, "run_end", self.mode, rep.status, f"done={len(rep.done)} reused={len(rep.reused)} held={len(rep.held)}")
        self.progress.finish(rep.status + (" (stopped – review HOLD before resume)" if rep.stopped else ""))
        return rep

    # ------------------------------------------------------------------------------------------
    def _parent_id(self, ref: str | None) -> str:
        if not ref:
            raise Hold("No destination parent reference")
        if ref.startswith("DRIVE_ID:"):
            return ref.split(":", 1)[1]
        if ref in self.anchors:
            return self.anchors[ref]
        act = self.by_id.get(ref) and ref or self.folder_action.get(ref)
        if not act:
            raise Hold(f"Parent reference {ref} not resolvable from approved snapshot")
        cp = self.cp.get(act)
        if not cp or cp["state"] != "DONE_VERIFIED" or not cp["destination_id"]:
            raise Hold(f"Parent {ref} not yet created/verified")
        return cp["destination_id"]

    def _existing(self, parent_id: str, name: str) -> list[dict[str, Any]]:
        out, token = [], None
        while True:
            items, token = with_retry(lambda: self.client.list_children(parent_id, token, 1000), self.retry, f"list {parent_id}")
            out.extend(i for i in items if collision_key(i["name"]) == collision_key(name))
            if not token:
                return out

    def _reconcile(self, a: dict[str, Any], parent_id: str) -> dict[str, Any] | None:
        found = self.client.find_by_app_property(parent_id, "ngm_action_id", a["action_id"])
        if len(found) > 1:
            raise Hold(f"AMBIGUOUS_DUPLICATE_DESTINATIONS: {len(found)} objects carry ngm_action_id {a['action_id']}")
        return found[0] if found else None

    def _guarded_create(self, a: dict[str, Any], parent_id: str, do: Callable[[], dict[str, Any]], prior_state: str) -> tuple[str, bool]:
        """Idempotent create: reconcile -> conflict check -> mutate -> (timeout) reconcile once."""
        if prior_state in ("IN_PROGRESS", "UNCERTAIN", "HOLD_CLEARED", "FAILED_RETRYABLE"):
            hit = self._reconcile(a, parent_id)
            if hit:
                return self._verify_created(a, hit, parent_id), True
        same = self._existing(parent_id, a["destination_name"])
        mine = [s for s in same if (s.get("app_properties") or {}).get("ngm_action_id") == a["action_id"]]
        if mine:
            return self._verify_created(a, mine[0], parent_id), True
        if same:
            raise Hold(f"DESTINATION_NAME_CONFLICT: '{a['destination_name']}' already exists under {parent_id} (no overwrite)")
        self.cp.set(a["action_id"], a["idempotency_key"], "IN_PROGRESS", bump=True)
        try:
            res = do()
        except UncertainOutcome as e:
            self.cp.set(a["action_id"], a["idempotency_key"], "UNCERTAIN", error=str(e))
            hit = self._reconcile(a, parent_id)
            if hit:
                return self._verify_created(a, hit, parent_id), True
            # verified absent -> exactly one controlled re-attempt
            self.cp.set(a["action_id"], a["idempotency_key"], "IN_PROGRESS", bump=True)
            try:
                res = do()
            except UncertainOutcome as e2:
                raise Hold(f"UNCERTAIN_OUTCOME_UNRESOLVED after reconciliation: {e2}") from e2
        return self._verify_created(a, res, parent_id), False

    def _verify_created(self, a: dict[str, Any], obj: dict[str, Any], parent_id: str) -> str:
        cur = self.client.get(obj["id"])
        if cur["name"] != a["destination_name"]:
            raise Hold(f"VERIFY_FAILED name {cur['name']!r} != {a['destination_name']!r}")
        if parent_id not in cur["parents"]:
            raise Hold("VERIFY_FAILED parent mismatch")
        if a["operation"] == "copy_file":
            exp = a.get("expected_source") or {}
            if exp.get("size_bytes") is not None and cur.get("size_bytes") is not None and int(exp["size_bytes"]) != int(cur["size_bytes"]):
                raise Hold("VERIFY_FAILED size mismatch")
            if exp.get("checksum") and cur.get("checksum") and exp.get("checksum_type") == cur.get("checksum_type") and exp["checksum"] != cur["checksum"]:
                raise Hold("VERIFY_FAILED checksum mismatch")
            self.db.upsert_many("copy_id_mapping", [{"action_id": a["action_id"], "source_file_id": a["source_id"], "destination_file_id": cur["id"],
                                                     "destination_parent_id": parent_id, "destination_name": cur["name"], "verified": 1,
                                                     "run_id": self.run_id, "at": utc_now()}], ["action_id"])
        return cur["id"]

    # ------------------------------------------------------------------------------------------
    def _execute(self, a: dict[str, Any], prior_state: str) -> tuple[str | None, bool]:
        op = a["operation"]
        props = {**a.get("app_properties", {}), "ngm_action_id": a["action_id"], "ngm_idem": a["idempotency_key"]}
        if op == "verify_gate":
            self._gate(a)
            return None, False
        if op == "create_folder":
            parent = self._parent_id(a.get("destination_parent_ref"))
            return self._guarded_create(a, parent, lambda: self.client.create_folder(a["destination_name"], parent, a["action_id"], props), prior_state)
        if op == "create_file":
            parent = self._parent_id(a.get("destination_folder_plan_id"))
            if not self.templates:
                raise Hold("No local template resolver for register creation")
            path = self.templates(a["catalog_id"])
            mime = "text/csv" if str(path).endswith(".csv") else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            return self._guarded_create(a, parent, lambda: self.client.create_file(a["destination_name"], parent, path, mime, a["action_id"], props), prior_state)
        if op == "copy_file":
            parent = self._parent_id(a.get("destination_folder_plan_id"))
            src = with_retry(lambda: self.client.get(a["source_id"]), self.retry, "get source")
            exp = a.get("expected_source") or {}
            for k in ("name", "size_bytes", "mime_type"):
                if exp.get(k) is not None and src.get(k) is not None and str(exp[k]) != str(src[k]):
                    raise Hold(f"SOURCE_CHANGED_SINCE_APPROVAL: {k} {exp[k]!r} -> {src[k]!r}")
            return self._guarded_create(a, parent, lambda: self.client.copy_file(a["source_id"], parent, a["destination_name"], a["action_id"], props), prior_state)
        if op == "move_file":
            target = self._parent_id(a.get("destination_parent_ref"))
            cur = with_retry(lambda: self.client.get(a["source_id"]), self.retry, "get move source")
            exp_parent = (a.get("expected_source") or {}).get("parent_id")
            if target in cur["parents"] and exp_parent not in cur["parents"]:
                return a["source_id"], True                      # already moved (reconciled)
            if exp_parent not in cur["parents"]:
                raise Hold(f"SOURCE_PARENT_CHANGED: {a['source_id']} no longer under {exp_parent}")
            if cur["name"] != (a.get("expected_source") or {}).get("name", cur["name"]):
                raise Hold("SOURCE_NAME_CHANGED")
            if self._existing(target, cur["name"]):
                raise Hold("ARCHIVE_TARGET_NAME_CONFLICT")
            self.cp.set(a["action_id"], a["idempotency_key"], "IN_PROGRESS", bump=True)
            try:
                self.client.move_file(a["source_id"], exp_parent, target, a["action_id"])
            except UncertainOutcome:
                cur = self.client.get(a["source_id"])
                if target not in cur["parents"]:
                    raise Hold("UNCERTAIN_MOVE_NOT_APPLIED - review before retry")
            cur = self.client.get(a["source_id"])
            if cur["parents"] != [target] or cur["id"] != a["source_id"] or cur["name"] != (a.get("expected_source") or {}).get("name", cur["name"]):
                raise Hold("VERIFY_FAILED archive move")
            return a["source_id"], False
        raise Hold(f"Operation {op} not supported by executor")

    def _moved_by_this_plan(self, source_id: str) -> bool:
        """True when the object's new parent is the archive container this plan created: either the move is
        checkpointed DONE_VERIFIED, or (checkpoints lost) the current parent carries the creating action's
        ngm_action_id marker. Anything else is a genuine source change."""
        mv = next((m for m in self.actions if m["operation"] == "move_file" and m["source_id"] == source_id), None)
        if mv is None:
            return False
        if self.cp.state(mv["action_id"]) == "DONE_VERIFIED":
            return True
        ref = mv.get("destination_parent_ref") or ""
        creator = ref if ref in self.by_id else self.folder_action.get(ref)
        try:
            cur = self.client.get(source_id)
            par = self.client.get(cur["parents"][0]) if cur.get("parents") else {}
        except Exception:  # noqa: BLE001 - unverifiable -> treated as a change (HOLD)
            return False
        return bool(creator) and (par.get("app_properties") or {}).get("ngm_action_id") == creator

    def _gate(self, a: dict[str, Any]) -> None:
        gate = a.get("gate")
        pre = [p for p in self.snap["source_preconditions"] if p.get("kind") != "ANCHOR"]
        if gate == "APPROVAL_AND_HASH":
            if self.mode != "DRY_RUN":
                self.guard.approved_plan.verify(self.guard.expected_hash)
            return
        if gate == "SOURCE_REFRESH":
            # objects already archived in a previous run legitimately have a new parent
            changes = [c for c in detect_source_changes(pre, self.client) if not (c["change"] == "PARENT_ID_CHANGED" and self._moved_by_this_plan(c["source_id"]))]
            if changes:
                raise Hold(f"SOURCE_CHANGES_DETECTED: {len(changes)} e.g. {changes[:2]}")
            return
        if gate == "CAPABILITIES":
            for p in self.snap["source_preconditions"]:
                o = self.client.get(p["source_id"])
                if p.get("kind") == "ANCHOR" and o.get("can_add_children") is False:
                    raise Hold(f"CAPABILITY: cannot add children to anchor {p['source_id']}")
                if p.get("kind") in ("FOLDER", "FILE") and any(m["source_id"] == p["source_id"] and m["operation"] == "move_file" for m in self.actions) and o.get("can_move") is False:
                    raise Hold(f"CAPABILITY: cannot move {p['source_id']}")
                if any(m["source_id"] == p["source_id"] and m["operation"] == "copy_file" for m in self.actions) and o.get("can_copy") is False:
                    raise Hold(f"CAPABILITY: cannot copy {p['source_id']}")
            return
        if gate == "ARCHIVE_PRESERVATION":
            moves = [m for m in self.actions if m["operation"] == "move_file"]
            for m in moves:
                o = self.client.get(m["source_id"])
                tgt = self._parent_id(m["destination_parent_ref"])
                if o["parents"] != [tgt]:
                    raise Hold(f"ARCHIVE_GATE_FAILED: {m['source_id']} not under archive container")
            return
        if gate == "PRE_ARCHIVE_SNAPSHOT":
            self._pre_archive_snapshot(a)
            return
        if gate == "ARCHIVE_INTEGRITY":
            self._archive_integrity(a)
            return
        if gate == "POST_MIGRATION_AUDIT":
            bad = [x for x in a["dependencies"] if self.cp.state(x) != "DONE_VERIFIED"]
            if bad:
                raise Hold(f"POST_VERIFY: {len(bad)} actions not verified")
            return
        raise Hold(f"Unknown gate {gate}")

    # ---- strict legacy archive preservation ------------------------------------------------------
    def _baseline(self, a: dict[str, Any]) -> list[dict[str, Any]]:
        base = self.snap.get("archive_baseline") or []
        if not base or baseline_digest(base) != a.get("baseline_sha256"):
            raise StopExecution("ARCHIVE_BASELINE_UNBOUND: the snapshot's archive baseline is missing or does not match baseline_sha256 - "
                                "archive integrity cannot be established")
        return base

    def _record(self, phase: str, payload: Any) -> None:
        self.db.replace_all("archive_integrity_records", [{"plan_version": self.snap.get("plan_version", ""), "phase": phase,
                                                           "payload": json.dumps(payload, ensure_ascii=False, default=str), "recorded_at": utc_now()}],
                            "plan_version=? AND phase=?", (self.snap.get("plan_version", ""), phase))

    def _recorded(self, phase: str) -> Any:
        v = self.db.scalar("SELECT payload FROM archive_integrity_records WHERE plan_version=? AND phase=?", (self.snap.get("plan_version", ""), phase))
        return json.loads(v) if v else None

    def _perms(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        reader = getattr(self.client, "permissions", None)
        out = {}
        for i in ids:
            try:
                out[i] = permission_fingerprint(reader(i) if reader else None)
            except PermanentDriveError:
                out[i] = {"available": False}
        return out

    def _tops(self, base: list[dict[str, Any]]) -> tuple[str, list[str], set[str], dict[str, dict[str, Any]]]:
        tops = sorted({r["top_level_object_id"] for r in base})
        root = next(r["parent_id"] for r in base if r["object_id"] == r["top_level_object_id"])
        opaque = {r["object_id"] for r in base if r["object_kind"] == "EXCLUDED_FOLDER_OPAQUE"}
        moves = {r["top_level_object_id"]: {"action_id": r["carried_by_action"], "archive_scope": r["archive_scope"]} for r in base}
        return root, tops, opaque, moves

    def _pre_archive_snapshot(self, a: dict[str, Any]) -> None:
        """Before any mutation: live walk == approved baseline, then record the live PRE_ARCHIVE_MANIFEST (with API md5) and permissions."""
        base = self._baseline(a)
        root, tops, opaque, moves = self._tops(base)
        live = walk_rows(self.client, tops, opaque, root, root, moves)
        drift = baseline_drift(base, live)
        relocated = {t for t in tops if any(r["object_id"] == t and r["parent_id"] != root for r in live) and self._moved_by_this_plan(t)}
        if drift and relocated:
            # re-run after lost checkpoints: the pre-move evidence must already exist - it can never be re-captured after relocation
            if self._recorded("PRE_ARCHIVE_MANIFEST") is None or self._recorded("PRE_ARCHIVE_PERMISSIONS") is None:
                raise StopExecution("PRE_ARCHIVE_EVIDENCE_LOST: originals already relocated by this plan but the pre-archive manifest/permission "
                                    "record is missing from the execution database - archive integrity cannot be established (restore the "
                                    "execution database; never re-baseline after relocation)")
            live = [{**r, "parent_id": root} if r["object_id"] in relocated else r for r in live]
            drift = baseline_drift(base, live)
            if drift:
                raise Hold(f"PRE_ARCHIVE_BASELINE_DRIFT: {len(drift)} difference(s) since approval, e.g. {drift[:3]} - re-plan")
            return                                    # keep the evidence recorded before the relocation
        if drift:
            raise Hold(f"PRE_ARCHIVE_BASELINE_DRIFT: {len(drift)} difference(s) since approval, e.g. {drift[:3]} - re-plan")
        self._record("PRE_ARCHIVE_MANIFEST", [{k: v for k, v in r.items() if k != "_parents"} for r in live])
        self._record("PRE_ARCHIVE_PERMISSIONS", self._perms(tops))

    def _archive_integrity(self, a: dict[str, Any]) -> None:
        """After the moves: walk the dated archive, compare with the recorded live baseline; anything but PASS stops execution."""
        base = self._baseline(a)
        root, tops, opaque, moves = self._tops(base)
        pre = self._recorded("PRE_ARCHIVE_MANIFEST")
        perm_pre = self._recorded("PRE_ARCHIVE_PERMISSIONS")
        mv = [m for m in self.actions if m["operation"] == "move_file"]
        date_id = self._parent_id(mv[0]["destination_parent_ref"]) if mv else None
        post: list[dict[str, Any]] = []
        root_after = None
        try:
            post = walk_rows(self.client, tops, opaque, date_id, DATE_FOLDER_REF, moves) if date_id else []
            root_after, token = [], None
            while True:
                kids, token = self.client.list_children(root, token)
                root_after += kids
                if not token:
                    break
        except PermanentDriveError as e:
            raise StopExecution(f"ARCHIVE_INTEGRITY = FAIL: archive could not be walked ({e})") from e
        res = compare(pre or [], post, date_id, root_after, set(tops), perm_pre, self._perms(tops))
        self._record("POST_ARCHIVE_MANIFEST", [{k: v for k, v in r.items() if k != "_parents"} for r in post])
        self._record("ARCHIVE_INTEGRITY_RESULT", res)
        if res["ARCHIVE_INTEGRITY"] != "PASS":
            failed = {k: v["mismatches"] for k, v in res["checks"].items() if v["status"] == "FAIL"}
            raise StopExecution(f"ARCHIVE_INTEGRITY = FAIL {failed} - execution stopped before any active copy operation")
