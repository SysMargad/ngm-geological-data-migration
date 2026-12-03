"""Migration planner: classification -> bundles/duplicates -> target mapping -> naming -> collisions ->
target folder registry -> archive plan -> mandatory-file plan -> atomic actions -> batches ->
rollback plan -> storage estimate -> plan hash.

Nothing here mutates Drive. Every action is emitted with executable=false plus explicit blockers
until the user approves configuration, rules and the plan snapshot (separate approval gate).
Project specifics (IDs, names, area mode) come only from configuration.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .archive_integrity import baseline_digest, pre_archive_rows
from .bundle_detector import detect_bundles, primary_bundle
from .classification_engine import ClassificationEngine
from .common import canonical_json, collision_key, components_issues, nfc, path_issues, sha256_text, stable_id, utc_now
from .database import Database
from .duplicate_detector import detect_duplicates, duplicate_status_by_file
from .folder_mapper import TOKEN_RE, FolderMapper, TokenResolver, destination_key
from .naming_audit import NamingAudit
from .naming_engine import NamingEngine
from .policy import ExecutionPolicy, compute_plan_hash

log = logging.getLogger("ngm.planner")

COPY_ACTIONS = ("COPY_RENAME", "COPY_KEEP_ORIGINAL", "COPY_BUNDLE")
DISPOSITIONS = COPY_ACTIONS + ("REFERENCE_ONLY", "ARCHIVE_ONLY", "EXCLUDE", "NEEDS_REVIEW")
V12_COLUMNS = ["lifecycle_class", "lifecycle_target_v12", "lifecycle_rule_id", "lifecycle_basis", "lifecycle_evidence_ref", "lifecycle_package_id",
               "ssot_home", "transfer_method", "interface_id", "governance_hold", "naming_v12_physical", "naming_v12_canonical",
               "naming_v12_logical", "raw_portable_name_label"]
STAGES = ("S0_PRECHECK", "S1_ARCHIVE_CREATE", "S2_ARCHIVE_MOVE", "S3_ARCHIVE_VERIFY", "S4_FOLDER_CREATE", "S5_REGISTER_CREATE",
          "S6_COPY", "S7_POST_VERIFY")
TABULAR_FORMATS = {"csv", "xlsx", "txt", "json", "md"}
DATE_TOKEN = "[ACTUAL_MIGRATION_DATE]"


class PlanInputError(ValueError):
    """Planning cannot start (e.g. GDA branch not identifiable)."""


@dataclass
class PlanInputs:
    db: Database
    spec: dict[str, Any]                 # load_spec(standards)
    project_config: dict[str, Any]
    migration_config: dict[str, Any]
    policy: ExecutionPolicy
    engine: ClassificationEngine
    project_key: str
    exploration_root_label: str
    ai_decisions: list[dict[str, Any]] = field(default_factory=list)


def _cfgval(obj: Any) -> Any:
    return obj.get("value") if isinstance(obj, dict) else obj


NON_GDA_DECISIONS = ("ARCHIVE_INTACT", "RETAIN_IN_PLACE")
NON_GDA_ACTIVE = ("RECREATE_ACTIVE_STRUCTURE", "ARCHIVE_ONLY_NO_ACTIVE")


def non_gda_active_decision(cfg: dict[str, Any]) -> tuple[str, str]:
    """Decision D-ARCH-03: what stays ACTIVE for non-GDA domains once D-ARCH-02 archives the originals.

    Default (no recorded decision) is RECREATE_ACTIVE_STRUCTURE with status DEFAULT_ORIGINAL_REQUIREMENT:
    the original requirement is to preserve the purpose and organisational structure of domains 2-7, so
    archive-only treatment needs its own explicit approval. Returns (value, approval_status)."""
    d = ((cfg or {}).get("archive_decisions") or {}).get("D-ARCH-03") or {}
    v = d.get("value") if d.get("value") in NON_GDA_ACTIVE else None
    if not v:
        return "RECREATE_ACTIVE_STRUCTURE", "DEFAULT_ORIGINAL_REQUIREMENT"
    st = d.get("approval_status") or "PROPOSED"
    if v == "ARCHIVE_ONLY_NO_ACTIVE" and st != "APPROVED":
        # an unapproved archive-only proposal never removes the active domains; the original requirement stays in force
        return "RECREATE_ACTIVE_STRUCTURE", f"ARCHIVE_ONLY_PROPOSED_NOT_APPROVED"
    return v, st


def non_gda_archive_decision(cfg: dict[str, Any]) -> str | None:
    """Decision D-ARCH-02 for content outside the GDA branch (other domains + root files).

    Returns ARCHIVE_INTACT / RETAIN_IN_PLACE only when the user APPROVED it in PROJECT_CONFIG.archive_decisions;
    otherwise None (content is retained in place, pending decision)."""
    d = ((cfg or {}).get("archive_decisions") or {}).get("D-ARCH-02") or {}
    if d.get("approval_status") == "APPROVED" and d.get("value") in NON_GDA_DECISIONS:
        return d["value"]
    return None


class MigrationPlanner:
    def __init__(self, inp: PlanInputs):
        self.i = inp
        self.cfg = inp.project_config
        self.mcfg = inp.migration_config
        self.gda = self.mcfg.get("gda_root_name") or inp.spec["master"].get("gda_root")
        self.manifest = {f["template_path"]: f for f in inp.spec["folders"]}
        self.resolver = TokenResolver(self.cfg)
        self.mapper = FolderMapper(self.resolver, inp.exploration_root_label, self.gda, set(self.manifest))
        self.naming = NamingEngine(inp.spec["naming"], self.cfg)
        src = self.cfg.get("source") or {}
        self.root_id = src.get("source_root_id")
        self.gda_id = src.get("gda_branch_id")
        self.gda_id_basis = "CONFIG" if self.gda_id else None
        if not self.gda_id:
            # PROJECT_LIST projects: locate the GDA branch in the inventory by exact (trimmed, NFC) name directly under the root
            want = nfc((src.get("gda_branch_name") or self.gda).strip())
            hits = [f for f in inp.db.query("SELECT folder_id, name FROM source_folders WHERE project_key=? AND parent_id=?", [inp.project_key, self.root_id])
                    if nfc(f["name"].strip()) == want]
            if len(hits) != 1:
                raise PlanInputError(f"GDA branch '{want}' {'not found' if not hits else 'is ambiguous'} directly under source root; "
                                     "set source.gda_branch_id in PROJECT_CONFIG")
            self.gda_id, self.gda_id_basis = hits[0]["folder_id"], "INVENTORY_EXACT_NAME_MATCH"
        self.arch = self.mcfg.get("archive_layout") or {}
        # STRICT_LEGACY_ARCHIVE_PRESERVATION: every top-level object of the source root (GDA folder included) moves intact
        self.strict_archive = self.mcfg.get("archive_scope") == "ROOT_CHILDREN_INTACT"
        self._baseline_meta: dict[str, Any] = {}
        self.d_arch_02 = non_gda_archive_decision(self.cfg)
        self.d_arch_03 = non_gda_active_decision(self.cfg)
        self.audit = NamingAudit(self.cfg, inp.spec["naming"], self.resolver)
        self.dup_policy = (self.cfg.get("duplicate_resolution") or {})
        self._lds_conflicts: set[str] = set()
        self._binfo: dict[str, dict[str, Any]] = {}
        self._role: dict[tuple[str, str], str] = {}
        self._non_gda_folders: list[dict[str, Any]] = []
        self.max_batch = int(self.mcfg.get("max_execution_batch_actions", 200))
        # ---- GDA Master v1.2 EDMS lifecycle overlay (§02A/§04A.1/§10A/§11A) -------------------------
        self.edms_cfg = self.mcfg.get("edms_governance") or {}
        gov = inp.spec.get("governance") or {}
        self.edms = bool(self.edms_cfg.get("enabled")) and bool(gov.get("present"))
        self.lc = None
        self.lc_evidence_hash = None
        if self.edms:
            from .lifecycle import LifecycleClassifier, load_evidence
            evp = self.edms_cfg.get("lifecycle_evidence")
            root = Path(self.mcfg.get("_root") or Path(__file__).resolve().parents[1])
            ev = load_evidence((root / evp) if evp else None)
            refo = self.edms_cfg.get("reference_only_target_paths") or []
            self.lc = LifecycleClassifier(ev, gov, refo)
            self.lc_evidence_hash = sha256_text(canonical_json({"evidence": ev, "reference_only_target_paths": refo}))
        pp = self.edms_cfg.get("approved_portability_policy") or {}
        self.raw_rename_allowed = bool(pp) and pp.get("approval_status") == "APPROVED"
        # an approved exception may be limited to named source files (owner condition: never applied to other RAW files)
        self.raw_rename_file_ids = set(pp.get("file_ids") or []) if self.raw_rename_allowed else set()
        # owner-approved WORK destinations for lifecycle-held objects (PROJECT_CONFIG.lifecycle_destinations)
        self.lc_destinations = [d for d in (self.cfg.get("lifecycle_destinations") or []) if d.get("approval_status") == "APPROVED"]
        # owner-approved: copy with the exact physical name while the logical name stays PROPOSED (e.g. LND-KMZ-01)
        self.logical_deferred = {e["file_id"]: e for e in (self.cfg.get("logical_name_deferred_copies") or [])
                                 if e.get("approval_status") == "APPROVED" and e.get("file_id")}
        # owner HOLD on a proposed token assignment (e.g. DEC-INS-01): dependent copies become explicit HOLD rows, not blocked copies
        self.held_assignments = [(a, re.compile(a["match"]["path_regex"])) for a in (self.cfg.get("token_assignments") or [])
                                 if a.get("hold") and a.get("approval_status") != "APPROVED" and (a.get("match") or {}).get("path_regex")]
        pe = self.cfg.get("path_exception_policy") or {}       # DEC-PATH-01: approved for the named files only
        self.path_exception = pe if pe.get("approval_status") == "APPROVED" else {}
        self.path_exception_ids = set(self.path_exception.get("file_ids") or [])
        lip = self.edms_cfg.get("logical_identity_unresolved_policy") or {}
        self.accept_unresolved_identity = lip.get("approval_status") == "APPROVED"

    # ==========================================================================================
    def build(self) -> dict[str, Any]:
        db, pk = self.i.db, self.i.project_key
        files = db.query("SELECT * FROM source_files WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%' ORDER BY relative_path, file_id", [pk])
        folders = db.query("SELECT * FROM source_folders WHERE project_key=? AND inventory_status NOT LIKE 'NOT_SEEN%' ORDER BY relative_path", [pk])
        excluded = db.query("SELECT * FROM excluded_roots WHERE project_key=?", [pk])
        scan_id = db.scalar("SELECT scan_id FROM inventory_scans WHERE project_key=? AND status='FINISHED' ORDER BY finished_at DESC LIMIT 1", [pk])
        # unambiguous folder context from parent IDs (Drive names may contain '/')
        fmap = {x["folder_id"]: x for x in folders}
        comps_cache: dict[str, list[str]] = {}

        def comps(fid: str | None) -> list[str]:
            if not fid or fid not in fmap:
                return []
            if fid not in comps_cache:
                comps_cache[fid] = comps(fmap[fid]["parent_id"]) + [fmap[fid]["name"]]
            return comps_cache[fid]
        for f in files:
            f["folder_components"] = comps(f["parent_id"])
            f["folder_path"] = fmap[f["parent_id"]]["relative_path"] if f["parent_id"] in fmap else ""
            f["depth"] = len(f["folder_components"]) + 1
        by_id = {f["file_id"]: f for f in files}
        gda_cache: dict[str, bool] = {}

        def in_gda(fid: str | None) -> bool:
            if not fid or fid not in fmap:
                return False
            if fid not in gda_cache:
                gda_cache[fid] = fid == self.gda_id or in_gda(fmap[fid]["parent_id"])
            return gda_cache[fid]

        # ---- 1. classification ---------------------------------------------------------------
        cls = {f["file_id"]: self.i.engine.classify(f) for f in files}
        coverage = self.i.engine.coverage(list(cls.values()))

        # ---- 2. bundles + duplicates ---------------------------------------------------------
        bundles, members = detect_bundles(files)
        prim = primary_bundle(members, bundles)
        bmap = {b["bundle_id"]: b for b in bundles}
        role = {(m["bundle_id"], m["file_id"]): m["component_role"] for m in members}
        self._role = role
        self._binfo = {b["bundle_id"]: {**b, "anchor_name": by_id[b["anchor_file_id"]]["name"] if b.get("anchor_file_id") in by_id else None}
                       for b in bundles}
        self._non_gda_folders = [x for x in folders if not in_gda(x["folder_id"])]
        dups = detect_duplicates(files, prim)
        dupstat = duplicate_status_by_file(dups)
        ai_by_file = defaultdict(list)
        for d in self.i.ai_decisions:
            ai_by_file[d["file_id"]].append(d)

        # ---- 3. target mapping + primary disposition -----------------------------------------
        rows: dict[str, dict[str, Any]] = {}
        for f in files:
            c = cls[f["file_id"]]
            hints, assigned = self.mapper.ta.apply(f, c.get("token_hints") or {})
            t = self.mapper.target_for(c, f, hints)
            reasons: list[str] = []
            act = c["proposed_action"]
            disp = act
            if act in COPY_ACTIONS:
                if not t["in_manifest"]:
                    disp = "NEEDS_REVIEW"
                    reasons.append(f"TARGET_TEMPLATE_NOT_IN_MASTER_MANIFEST:{t['template']}")
                elif t["unresolved"]:
                    notes = t.get("token_notes") or {}
                    disp = "NEEDS_REVIEW"
                    reasons.append("UNRESOLVED_TOKENS:" + ",".join(f"{u}({notes[u]})" if u in notes else u for u in t["unresolved"]))
                elif t["path_issues"]:
                    disp = "NEEDS_REVIEW"
                    reasons.append("TARGET_PATH_UNSAFE_COMPONENT:" + ";".join(t["path_issues"]))
                if disp in COPY_ACTIONS and t.get("path_warnings"):
                    reasons.append("PATH_EXCEPTION_PENDING:" + ";".join(t["path_warnings"]))
            elif act == "NEEDS_REVIEW":
                reasons.append(c.get("review_reason") or "Classification requires review")
            elif act == "REFERENCE_ONLY" and self.d_arch_02 == "ARCHIVE_INTACT" and not in_gda(f["parent_id"]):
                v3, st3 = self.d_arch_03
                if v3 == "RECREATE_ACTIVE_STRUCTURE":
                    t = self._non_gda_target(f, st3)
                    disp = "NEEDS_REVIEW" if t["path_issues"] else "COPY_KEEP_ORIGINAL"
                    reasons.append(f"D-ARCH-02 APPROVED (originals archived intact) + D-ARCH-03 {st3} (RECREATE_ACTIVE_STRUCTURE): active copy at the "
                                   "same relative path in the preserved non-GDA domain structure; original kept in the dated archive.")
                    if t["path_issues"]:
                        reasons.append("TARGET_PATH_UNSAFE_COMPONENT:" + ";".join(t["path_issues"]))
                    elif t["path_warnings"]:
                        reasons.append("PATH_EXCEPTION_PENDING:" + ";".join(t["path_warnings"]))
                else:
                    disp = "ARCHIVE_ONLY"
                    reasons.append(f"D-ARCH-02 APPROVED (ARCHIVE_INTACT) + D-ARCH-03 {st3} (ARCHIVE_ONLY_NO_ACTIVE): non-GDA content relocated "
                                   "intact into the dated legacy archive; no active copy.")
            rows[f["file_id"]] = {"f": f, "c": c, "t": t, "hints": hints, "rule_action": act, "disp": disp, "reasons": reasons, "assigned": assigned,
                                  "bundle": prim.get(f["file_id"]), "naming": None, "name": "", "audit": None,
                                  "scope": "GDA" if in_gda(f["parent_id"]) else "NON_GDA", "dup": None}

        # ---- 3b. EDMS lifecycle overlay (v1.2): evidence lifecycle vs target lifecycle -------
        if self.edms:
            self._lifecycle_pass(rows, fmap)
        self._owner_token_hold_pass(rows)

        # ---- 4/5. bundle consistency + naming + collisions (iterate to a fixed point) --------
        for _ in range(6):
            changed = self._bundle_pass(rows, bmap, by_id)
            changed |= self._naming_pass(rows)
            changed |= self._collision_pass(rows)
            changed |= self._logical_uniqueness(rows)
            if not changed:
                break

        # ---- 6. target folder registry -------------------------------------------------------
        tf, skeleton_unresolved, folder_conflicts = self._target_folders(rows)
        for fid in folder_conflicts:
            r = rows[fid]
            r["disp"] = "NEEDS_REVIEW"
            r["reasons"].append("TARGET_FOLDER_CASE_COLLISION")
        if folder_conflicts:
            self._bundle_pass(rows, bmap, by_id)
            self._naming_pass(rows)
            tf, skeleton_unresolved, _ = self._target_folders(rows)
        tf_by_path = {x["target_path"]: x for x in tf}

        # ---- 7. mandatory file plan + collision against copies -------------------------------
        catalog_plan = self._catalog_plan(tf_by_path)
        planned_names = defaultdict(set)
        for e in catalog_plan:
            if e["status"].startswith("PLANNED") and e["target_path"]:
                planned_names[collision_key(e["target_path"])].add(collision_key(e["filename"]))
        for fid, r in rows.items():
            if r["disp"] in COPY_ACTIONS and r["t"]["path"] and collision_key(r["name"]) in planned_names.get(collision_key(r["t"]["path"]), set()):
                r["disp"] = "NEEDS_REVIEW"
                r["reasons"].append("COLLIDES_WITH_PLANNED_REGISTER_FILE")

        # ---- 8. archive plan -----------------------------------------------------------------
        archive = self._archive_plan(files, folders, excluded)
        baseline: list[dict[str, Any]] = []
        if self.strict_archive:
            moves_map = {a["source_object_id"]: {"action_id": stable_id("ACT", "S2_ARCHIVE_MOVE", "move_file", a["source_object_id"]),
                                                 "archive_scope": a["archive_scope"]} for a in archive if a["action"].startswith("MOVE_INTACT")}
            md5 = {k: v.get("md5") for k, v in (self.cfg.get("_dup_checksums") or {}).items() if v.get("md5")}
            baseline = pre_archive_rows(files, folders, excluded, self.root_id, moves_map, md5)
            self._baseline_meta = {"baseline_sha256": baseline_digest(baseline), "baseline_objects": len(baseline)}

        # ---- 9. atomic actions ---------------------------------------------------------------
        actions, preconditions, tf_action = self._actions(rows, tf, catalog_plan, archive)
        policy_dict = {**self.i.policy.as_dict(), "master_version": self.i.spec["master"].get("master_version"),
                       **({"edms_governance": {"enabled": True, "lifecycle_evidence_sha256": self.lc_evidence_hash,
                                               "raw_physical_rename": "ALLOWED_BY_APPROVED_POLICY" if self.raw_rename_allowed else "FORBIDDEN"}}
                          if self.edms else {}),
                       "config_version": self.cfg.get("config_version"),
                       "rules_hash": sha256_text(canonical_json([r.raw for r in self.i.engine.rules])),
                       "area_model": self.resolver.area.summary()}
        batches = self._batches(actions, "")          # assigns execution_batch_id before hashing
        plan_hash = compute_plan_hash(actions, preconditions, policy_dict)
        plan_version = f"{pk}-MP2.0-{plan_hash[:12]}"
        for b in batches:
            b["plan_version"] = plan_version
        rollback = self._rollback(actions, plan_version)

        # ---- 10. per-file plan rows ----------------------------------------------------------
        copy_action_by_file = {a["source_id"]: a for a in actions if a["operation"] == "copy_file"}
        plan_rows = []
        for fid, r in rows.items():
            plan_rows.append(self._plan_row(r, plan_version, bmap, role, dupstat, copy_action_by_file.get(fid), tf_by_path, ai_by_file.get(fid, [])))
        storage = self._storage(plan_rows, archive, catalog_plan)

        meta = {"plan_version": plan_version, "plan_hash": plan_hash, "project_key": pk, "scan_id": scan_id, "created_at": utc_now(),
                "policy": policy_dict, "policy_hash": self.i.policy.policy_hash(), "area_model": self.resolver.area.summary(),
                "counts": {"files": len(files), "folders": len(folders), "excluded_roots": len(excluded), "actions": len(actions),
                           "executable_actions": sum(1 for a in actions if a["executable"]),
                           "dispositions": dict(Counter(p["migration_action"] for p in plan_rows)),
                           "review_status": dict(Counter(p["review_status"] for p in plan_rows)),
                           "target_folders": len(tf), "skeleton_unresolved_templates": len(skeleton_unresolved),
                           "archive_baseline_objects": len(baseline)},
                "archive_preservation": ({"policy": "STRICT_LEGACY_ARCHIVE_PRESERVATION", "scope": "ROOT_CHILDREN_INTACT", **self._baseline_meta}
                                         if self.strict_archive else {"policy": "LEGACY", "scope": self.mcfg.get("archive_scope")}),
                "validation_status": "NOT_VALIDATED", "approval_state": "NOT_APPROVED",
                "production_execution": "NOT_AUTHORIZED"}
        return {"meta": meta, "plan_rows": plan_rows, "actions": actions, "preconditions": preconditions, "target_folders": tf,
                "skeleton_unresolved": skeleton_unresolved, "catalog_plan": catalog_plan, "archive": archive, "batches": batches,
                "rollback": rollback, "storage": storage, "bundles": bundles, "bundle_members": members, "duplicates": dups,
                "classification": list(cls.values()), "coverage": coverage, "naming": [self._naming_row(r) for r in rows.values()],
                "excluded": excluded, "archive_baseline": baseline}

    # ==========================================================================================
    def _bundle_pass(self, rows: dict[str, dict[str, Any]], bmap: dict[str, dict[str, Any]], by_id: dict[str, Any]) -> bool:
        """A bundle is copied as one unit or not at all (never split)."""
        changed = False
        groups: dict[str, list[str]] = defaultdict(list)
        for fid, r in rows.items():
            if r["bundle"]:
                groups[r["bundle"]].append(fid)
        for bid, fids in groups.items():
            b = bmap[bid]
            if len(fids) < 2:
                continue
            fids = [x for x in fids if not (rows[x].get("dup") or {}).get("secondary")]
            if len(fids) < 2:
                continue
            disps = {rows[x]["disp"] for x in fids}
            if not disps & set(COPY_ACTIONS):
                continue
            problem = None
            if not disps <= set(COPY_ACTIONS):
                problem = f"BUNDLE_SPLIT_RISK:{bid}:members have dispositions {sorted(disps)}"
            elif b["integrity_status"] == "REVIEW" and b["bundle_type"] not in ("LAB_CERTIFICATE_PAIR_CANDIDATE",):
                problem = f"BUNDLE_INTEGRITY_REVIEW:{bid}:{b['reason']}"
            else:
                bases = set()
                for x in fids:
                    src_folder = rows[x]["f"]["folder_path"]
                    rel = src_folder[len(b["folder_path"]):].lstrip("/") if src_folder.startswith(b["folder_path"]) else None
                    if rel:
                        rel = "/".join(self.mapper.ta.alias_components(rel.split("/"))[0])
                    tgt = rows[x]["t"]["path"] or ""
                    if rel is None or (rel and not tgt.endswith("/" + rel)):
                        bases.add(None)
                    else:
                        bases.add(tgt[: len(tgt) - len(rel) - 1] if rel else tgt)
                if None in bases or len(bases) != 1:
                    problem = f"BUNDLE_STRUCTURE_NOT_PRESERVED:{bid}:members map to {len(bases)} target bases"
            for x in fids:
                r = rows[x]
                if problem:
                    if r["disp"] != "NEEDS_REVIEW":
                        r["disp"] = "NEEDS_REVIEW"
                        r["reasons"].append(problem)
                        changed = True
                elif r["disp"] != "COPY_BUNDLE":
                    r["disp"] = "COPY_BUNDLE"
                    changed = True
        return changed

    def _naming_pass(self, rows: dict[str, dict[str, Any]]) -> bool:
        changed = False
        for r in rows.values():
            c = r["c"]
            tv: dict[str, tuple[Any, str]] = {}
            rule = self.naming.n_rules.get(c.get("naming_rule_id") or "")
            if rule:
                for tok in dict.fromkeys(TOKEN_RE.findall(rule["canonical_pattern"])):
                    tv[tok] = self.resolver.lookup(tok, r["hints"])
            n = self.naming.evaluate_source(r["f"], c, tv, r["disp"])
            ov = self.mapper.ta.name_override(r["f"]["file_id"])
            if ov and r["disp"] in COPY_ACTIONS:
                # configured portable name for an unportable original name (original kept as metadata)
                n = {**n, "proposed_physical_filename": ov["name"]}
                if ov.get("approval_status") != "APPROVED":
                    tok = f"NAME_OVERRIDE:{ov['override_id']}"
                    if tok not in r["t"]["candidate_tokens"]:
                        r["t"]["candidate_tokens"] = [*r["t"]["candidate_tokens"], tok]
                        r["t"]["executable"] = False
                note = f"NAME_OVERRIDE:{ov['override_id']}:{ov.get('approval_status')}"
                if note not in r["reasons"]:
                    r["reasons"].append(note)
            na = self.audit.evaluate(f=r["f"], c=c, disp=r["disp"], hints=r["hints"], bundle=self._binfo.get(r["bundle"]) if r["bundle"] else None,
                                     bundle_role=self._role.get((r["bundle"], r["f"]["file_id"]), "") if r["bundle"] else "", scope=r["scope"],
                                     copy_actions=COPY_ACTIONS)
            if ov and r["disp"] in COPY_ACTIONS and na["naming_category"] in ("A", "B", "C", "D"):
                # an explicit per-file portable-name override is more specific than any family rule: standardized physical name (B)
                na = {**na, "naming_category": "B", "proposed_physical_name": ov["name"], "naming_rule_applied": na["naming_rule_applied"] or "N005",
                      "logical_status": "APPROVED" if ov.get("approval_status") == "APPROVED" else "PROPOSED",
                      "naming_reason": f"Portable physical name from name override {ov['override_id']} (original name unportable; kept as metadata)."}
            if na.get("logical_dataset_id") in self._lds_conflicts and na["naming_category"] in ("B", "C"):
                na = {**na, "naming_category": "D", "proposed_physical_name": r["f"]["name"], "physical_name_changed": False,
                      "naming_reason": f"Controlled logical name {na['controlled_logical_name']!r} is not unique (another logical dataset would "
                      "receive the same name); hold — a sequence/suffix is never used to conceal a conflict (04A.2 SEQ)."}
            r["audit"] = na
            cat = na["naming_category"]
            if cat != "NOT_APPLICABLE":
                n = {**n, "naming_rule_id": na["naming_rule_applied"].split("+")[0] or n["naming_rule_id"],
                     "controlled_logical_filename": na["controlled_logical_name"]}
                if cat == "B":
                    n["proposed_physical_filename"] = na["proposed_physical_name"]
                    n["disposition"] = "PASS_CANONICAL" if na["logical_status"] == "APPROVED" else "REVIEW"
                elif cat == "C":
                    n["proposed_physical_filename"] = r["f"]["name"]
                    n["disposition"] = "ACCEPTED_SOURCE_EXCEPTION" if na["logical_status"] == "APPROVED" and (
                        na["profile"] in self.naming.approved_profiles or self._family_status(na["naming_family_id"]) == "APPROVED") else "REVIEW"
                elif cat == "A":
                    n["proposed_physical_filename"] = r["f"]["name"]
                    n["disposition"] = "PASS_CANONICAL" if na["logical_status"] == "APPROVED" else "REVIEW"
                elif cat == "X":
                    n["proposed_physical_filename"] = r["f"]["name"]
                    n["disposition"] = "NOT_APPLICABLE_OUT_OF_GDA_SCOPE"
                else:
                    n["proposed_physical_filename"] = r["f"]["name"]
                    n["disposition"] = "REVIEW"
                n["reason"] = f"[{cat}] {na['naming_reason']}"
                want = cat == "B" and n["proposed_physical_filename"] != r["f"]["name"]
                if want and self.edms and (r.get("lc") or {}).get("target_lifecycle_v12") == "RAW" and not self._raw_rename_ok(r["f"]["file_id"]):
                    # v1.2 Z2 / §11A: an active RAW copy keeps the exact source name; a portable name is only a logical label
                    # until a separately approved portability adapter exists (never a silent rename).
                    want = False
                    n["proposed_physical_filename"] = r["f"]["name"]
                    n["disposition"] = "REVIEW"
                    tag = ("RAW_SOURCE_NAME_PRESERVED:portable name " + repr(na["proposed_physical_name"])
                           + " kept as logical label only (no approved portability policy)")
                    if tag not in r["reasons"]:
                        r["reasons"].append(tag)
                    r["raw_rename_blocked"] = na["proposed_physical_name"]
                if want and r["disp"] == "COPY_KEEP_ORIGINAL":
                    r["disp"] = "COPY_RENAME"
                    changed = True
                elif not want and r["disp"] == "COPY_RENAME":
                    r["disp"] = "COPY_KEEP_ORIGINAL"
                    changed = True
            r["naming"] = n
            r["name"] = n["proposed_physical_filename"] if r["disp"] in COPY_ACTIONS else ""
            if r["disp"] in COPY_ACTIONS:
                hard, _ = components_issues([r["name"]])
                if hard:
                    # master §04A: unsafe original names are metadata, not executable paths
                    r["disp"], r["name"] = "NEEDS_REVIEW", ""
                    r["reasons"].append(("RAW_SOURCE_NAME_UNSAFE_PORTABILITY_ADAPTER_REQUIRED:" if r.get("raw_rename_blocked") else
                                         "UNSAFE_PHYSICAL_FILENAME_REQUIRES_CONTROLLED_SAFE_NAME:") + ";".join(hard))
                    changed = True
        return changed

    def _logical_uniqueness(self, rows: dict[str, dict[str, Any]]) -> bool:
        """A controlled logical name must identify exactly one logical dataset (B/C rows); conflicts are held as D."""
        by: dict[str, set[str]] = defaultdict(set)
        for r in rows.values():
            na = r.get("audit") or {}
            if r["disp"] in COPY_ACTIONS and na.get("naming_category") in ("B", "C") and na.get("controlled_logical_name"):
                by[collision_key(na["controlled_logical_name"])].add(na["logical_dataset_id"])
        new = {d for ids in by.values() if len(ids) > 1 for d in ids} - self._lds_conflicts
        self._lds_conflicts |= new
        return bool(new)

    def _family_status(self, family_id: str) -> str:
        for fam in self.cfg.get("naming_families") or []:
            if fam.get("family_id") == family_id:
                return fam.get("approval_status") or "PROPOSED"
        return ""

    def _non_gda_target(self, f: dict[str, Any], status: str) -> dict[str, Any]:
        """Active copy target for non-GDA content: identical relative path under the Exploration Stage root."""
        comps = list(f.get("folder_components") or [])
        path = "/".join([self.i.exploration_root_label, *comps])
        hard, soft = components_issues([self.i.exploration_root_label, *comps])
        cand = [] if status == "APPROVED" else ["D-ARCH-03"]
        return {"template": "NON_GDA_PRESERVED_STRUCTURE", "in_manifest": True, "path": path, "basis": "PRESERVED_NON_GDA_STRUCTURE",
                "unresolved": [], "candidate_tokens": cand, "token_notes": {}, "adapters": [], "token_values": {}, "executable": not cand and not hard,
                "subpath": "/".join(comps), "subpath_components": comps, "resolved_template": None, "candidate_path_preview": path,
                "path_issues": hard, "path_warnings": soft}

    def _resolve_duplicates(self, rows: dict[str, dict[str, Any]], fids: list[str]) -> bool:
        """DR-01: same name + same size + same source folder = re-upload duplicate candidates (Drive allows equal names).
        One primary (earliest created, then file id) is copied; the others stay preserved in the archive (ARCHIVE_ONLY).
        Never applied to different names/sizes/folders (those remain DESTINATION_COLLISION -> NEEDS_REVIEW)."""
        pol = self.dup_policy
        if not pol or pol.get("status") == "WITHDRAWN":
            return False
        fs = [rows[x]["f"] for x in fids]
        if len({f["name"] for f in fs}) != 1 or len({f["parent_id"] for f in fs}) != 1 or any(f["size_bytes"] is None for f in fs) \
                or len({f["size_bytes"] for f in fs}) != 1:
            return False
        order = sorted(fids, key=lambda x: (rows[x]["f"].get("created_time") or "", x))
        prim, sec = order[0], order[1:]
        st = pol.get("approval_status") or "PROPOSED"
        rid = pol.get("rule_id", "DR-01")
        ck = self.cfg.get("_dup_checksums") or {}
        # measured md5 (read-only checksum register) or the Drive API md5 of the inventory record
        md5s = [(ck.get(x) or {}).get("md5") or (rows[x]["f"].get("checksum") if rows[x]["f"].get("checksum_type") == "MD5" else None) for x in fids]
        if all(md5s) and len(set(md5s)) > 1:
            for x in fids:
                note = (f"DUPLICATE_CONTENT_DIFFERS:{rid}: same name+size+folder but the measured md5 differs ({len(set(md5s))} distinct "
                        "contents) - not a re-upload duplicate; not merged")
                if note not in rows[x]["reasons"]:
                    rows[x]["reasons"].append(note)
            return False
        verified = "VERIFIED_IDENTICAL" if all(md5s) else "UNVERIFIED"
        if verified != "VERIFIED_IDENTICAL" and pol.get("require_verified_checksum"):
            for x in fids:
                note = (f"DUPLICATE_NOT_ASSUMED:{rid}: same name+size+folder but the checksum of {sum(1 for m in md5s if not m)} member(s) is not "
                        "available/verified - not treated as a duplicate (owner condition); each member follows its own plan row")
                if note not in rows[x]["reasons"]:
                    rows[x]["reasons"].append(note)
            return False
        rows[prim]["dup"] = {"primary": True, "group": sorted(fids), "rule": rid, "status": st, "checksum": verified}
        note = (f"DUPLICATE_PRIMARY:{rid}:{st}: {len(sec)} same-name/same-size re-upload(s) in the same folder; "
                + ("md5 of every member measured equal before planning (DUPLICATE_CHECKSUM_VERIFICATION or Drive API md5); at execution the "
                   "copy is HELD if name/size/type changed since approval and the copy's checksum is verified against the source."
                   if verified == "VERIFIED_IDENTICAL" else
                   "md5Checksum equality of the group NOT yet verified (connector limit) - must be verified before copy (else HOLD)."))
        if note not in rows[prim]["reasons"]:
            rows[prim]["reasons"].append(note)
        for x in sec:
            rows[x]["dup"] = {"secondary": True, "primary_id": prim, "group": sorted(fids), "rule": rid, "status": st, "checksum": verified}
            rows[x]["disp"] = "ARCHIVE_ONLY"
            rows[x]["reasons"].append(f"DUPLICATE_SECONDARY:{rid}:{st}: same name+size as {prim} in the same source folder; not copied, "
                                      "preserved intact in the dated archive (never deleted).")
        return True

    def _collision_pass(self, rows: dict[str, dict[str, Any]]) -> bool:
        keys: dict[str, list[str]] = defaultdict(list)
        for fid, r in rows.items():
            if r["disp"] in COPY_ACTIONS and r["t"]["path"]:
                keys[destination_key(r["t"]["path"], r["name"])].append(fid)
        changed = False
        for k, fids in keys.items():
            if len(fids) > 1:
                ld = [x for x in fids if (rows[x].get("lc") or {}).get("lifecycle_destination_id")]
                if not ld and self._resolve_duplicates(rows, fids):
                    changed = True
                    continue
                # an inserted owner-destination object is held; the existing active data it collides with is kept (never merged/overwritten)
                held = ld if ld and len(fids) - len(ld) <= 1 else fids
                for x in held:
                    rows[x]["disp"] = "NEEDS_REVIEW"
                    rows[x]["reasons"].append(f"DESTINATION_COLLISION:{len(fids)} sources -> same target name")
                    changed = True
        return changed

    # ==========================================================================================
    def _tf_row(self, path: str, template: str | None, origin: str, basis: str, status: str, parent: str | None, folder_id: str | None = None) -> dict[str, Any]:
        gda_prefix = f"{self.i.exploration_root_label}/{self.gda}/"
        domain = path[len(gda_prefix):].split("/")[0] if path.startswith(gda_prefix) else ("ARCHIVE" if "/" + self.arch.get("archive_root", "99. Archive") in path else "")
        return {"plan_id": stable_id("TF", collision_key(path)), "target_path": path, "collision_key": collision_key(path), "template_path": template,
                "domain": domain, "scope_uid": None, "origin": origin, "resolution_basis": basis, "status": status,
                "parent_plan_id": stable_id("TF", collision_key(parent)) if parent else None, "existing_folder_id": folder_id,
                "depth": path.count("/"), "path_issues": ";".join(path_issues(path))}

    def _target_folders(self, rows: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str]]:
        root, gda = self.i.exploration_root_label, f"{self.i.exploration_root_label}/{self.gda}"
        reg: dict[str, dict[str, Any]] = {}
        ck_owner: dict[str, str] = {}
        conflicts: set[str] = set()

        def add(row: dict[str, Any]) -> bool:
            ck = row["collision_key"]
            if ck in ck_owner and ck_owner[ck] != row["target_path"]:
                return False
            if row["target_path"] not in reg:
                reg[row["target_path"]] = row
                ck_owner[ck] = row["target_path"]
            return True

        add(self._tf_row(root, None, "EXISTING_ANCHOR", "SOURCE_ROOT_BY_ID", "EXISTS", None, self.root_id))
        if self.strict_archive:
            # the original GDA folder moves intact into the dated archive; the active standard structure gets a new GDA folder
            add(self._tf_row(gda, None, "ACTIVE_ROOT_FOLDER", "STRICT_ARCHIVE:ORIGINAL_GDA_MOVED_INTACT", "PLANNED_PENDING_PLAN_APPROVAL", root))
        else:
            add(self._tf_row(gda, None, "EXISTING_ANCHOR", "GDA_FOLDER_BY_ID", "EXISTS_RECEIVES_NEW_SKELETON", root, self.gda_id))
        unresolved = []
        for tmpl, m in sorted(self.manifest.items(), key=lambda kv: (kv[1]["depth"], kv[0])):
            res = self.resolver.resolve(tmpl)
            if res.path is None:
                unresolved.append({"template_path": tmpl, "scope_hint": m["scope_hint"], "unresolved_tokens": ",".join(res.unresolved),
                                   "token_notes": json.dumps(res.notes, ensure_ascii=False), "status": "NOT_INSTANTIATED_UNRESOLVED_TOKENS"})
                continue
            p = f"{gda}/{res.path}"
            parent = p.rsplit("/", 1)[0]
            basis = res.basis if not m["is_static"] else "MASTER_STATIC"
            status = "PLANNED_BLOCKED_CANDIDATE_TOKENS" if res.candidate_tokens else "PLANNED_PENDING_PLAN_APPROVAL"
            add(self._tf_row(p, tmpl, "MASTER_STATIC" if m["is_static"] else "MASTER_DYNAMIC", basis, status, parent))
        # folders required by file targets (dynamic branches with hints, preserved subpaths)
        v3, st3 = self.d_arch_03
        if self.d_arch_02 == "ARCHIVE_INTACT" and v3 == "RECREATE_ACTIVE_STRUCTURE":
            st = "PLANNED_PENDING_PLAN_APPROVAL" if st3 == "APPROVED" else "PLANNED_BLOCKED_CANDIDATE_TOKENS"
            for x in sorted(self._non_gda_folders, key=lambda x: (x["relative_path"].count("/"), x["relative_path"])):
                q = f"{root}/{x['relative_path']}"
                add(self._tf_row(q, None, "PRESERVED_NON_GDA_STRUCTURE", "D-ARCH-03:" + st3, st, q.rsplit("/", 1)[0]))
        for fid, r in rows.items():
            if r["disp"] not in COPY_ACTIONS or not r["t"]["path"]:
                continue
            p = r["t"]["path"]
            anchor = gda if (p == gda or p.startswith(gda + "/")) else root
            chain = []
            while p and p != anchor and p.startswith(anchor + "/"):
                chain.append(p)
                p = p.rsplit("/", 1)[0]
            for q in reversed(chain):
                if q in reg:
                    continue
                resolved_full = f"{gda}/{r['t']['resolved_template']}"
                origin = "MASTER_DYNAMIC_FROM_FILE_HINTS" if q == resolved_full else (
                    "PRESERVED_NON_GDA_STRUCTURE" if anchor == root else "PRESERVED_SOURCE_SUBPATH")
                status = "PLANNED_BLOCKED_CANDIDATE_TOKENS" if r["t"]["candidate_tokens"] else "PLANNED_PENDING_PLAN_APPROVAL"
                if not add(self._tf_row(q, r["t"]["template"] if origin != "PRESERVED_SOURCE_SUBPATH" else None, origin, r["t"]["basis"], status, q.rsplit("/", 1)[0])):
                    conflicts.add(fid)
        # archive structure (Option B)
        a_root = f"{root}/{self.arch.get('archive_root', '99. Archive')}"
        add(self._tf_row(a_root, None, "ARCHIVE_STRUCTURE", "MIGRATION_POLICY_OPTION_B", "PLANNED_PENDING_PLAN_APPROVAL", root))
        for k in ("legacy", "records", "duplicates", "needs_review"):
            add(self._tf_row(f"{a_root}/{self.arch[k]}", None, "ARCHIVE_STRUCTURE", "MIGRATION_POLICY_OPTION_B", "PLANNED_PENDING_PLAN_APPROVAL", a_root))
        out = sorted(reg.values(), key=lambda x: (x["depth"], x["target_path"]))
        return out, unresolved, conflicts

    # ==========================================================================================
    def _catalog_plan(self, tf_by_path: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        gda = f"{self.i.exploration_root_label}/{self.gda}"
        out = []
        for e in self.i.spec["catalog"]:
            fr = self.resolver.resolve(e["relative_folder"])
            nr = self.resolver.resolve(e["filename_pattern"])
            unresolved = sorted(set(fr.unresolved) | set(nr.unresolved))
            notes = {**fr.notes, **nr.notes}
            cand = sorted(set(fr.candidate_tokens) | set(nr.candidate_tokens))
            path = f"{gda}/{fr.path}" if fr.path else None
            fname = nr.path
            fmt = (e.get("format") or "").lower()
            if e["class"] != "M":
                action, status = "NOT_CREATED_CONDITIONAL_OR_SUPPLEMENTARY", "TEMPLATE_IN_STAGING_ONLY"
            elif fmt not in TABULAR_FORMATS:
                action, status = "NOT_CREATED_NON_TABULAR", "NO_DUMMY_FILE_PERMITTED"
            elif unresolved:
                action, status = "CREATE_REGISTER_TEMPLATE", "BLOCKED_UNRESOLVED:" + ",".join(f"{u}({notes[u]})" if u in notes else u for u in unresolved)
            elif path not in tf_by_path:
                action, status = "CREATE_REGISTER_TEMPLATE", "BLOCKED_FOLDER_NOT_PLANNED"
            else:
                action = "CREATE_REGISTER_TEMPLATE"
                status = "PLANNED_BLOCKED_CANDIDATE_TOKENS" if cand else "PLANNED_PENDING_PLAN_APPROVAL"
            gen = self.naming.evaluate_generated(fname, "CATALOG", e["catalog_id"], fname) if fname else {"disposition": "REVIEW", "reason": "unresolved"}
            out.append({"plan_id": stable_id("TC", e["catalog_id"], path or e["relative_folder"], fname or e["filename_pattern"]),
                        "catalog_id": e["catalog_id"], "class": e["class"], "scope": e["scope"], "domain": e.get("domain_code") or e.get("domain"),
                        "folder_template": e["relative_folder"], "filename_pattern": e["filename_pattern"], "target_path": path,
                        "target_folder_plan_id": tf_by_path[path]["plan_id"] if path in tf_by_path else None, "filename": fname or "",
                        "template_filename": e.get("template_filename"), "format": fmt, "action": action, "status": status,
                        "resolution_basis": "UNRESOLVED" if unresolved else ("CANDIDATE_CONFIG" if cand else "APPROVED_CONFIG"),
                        "candidate_tokens": ",".join(cand), "naming_disposition": gen["disposition"],
                        "content_policy": "HEADER_ONLY_EXACT_MASTER_SCHEMA_NO_FABRICATED_ROWS", "pk": e.get("pk_raw"),
                        "reason": e.get("purpose", "")})
        return out

    # ==========================================================================================
    def _archive_plan_strict(self, files: list[dict[str, Any]], folders: list[dict[str, Any]], excluded: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """STRICT_LEGACY_ARCHIVE_PRESERVATION: each direct child of the source root (folders incl. the GDA folder, and root
        files) is one MOVE_INTACT action into the dated legacy archive. Nothing below a moved object is touched separately:
        IDs, names, relative paths, empty folders, duplicates, native objects and the excluded folder travel with it."""
        root = self.i.exploration_root_label
        a_root = f"{root}/{self.arch.get('archive_root', '99. Archive')}/{self.arch.get('legacy')}/{DATE_TOKEN}"
        fmap = {f["folder_id"]: f for f in folders}
        rows = []

        def subtree(rel: str) -> tuple[int, int, int]:
            fs = [f for f in files if f["relative_path"].startswith(rel + "/")]
            return len(fs), sum(f["size_bytes"] or 0 for f in fs), sum(1 for f in fs if f["size_bytes"] is None)

        moved: set[str] = set()
        tops = [f for f in folders if f["parent_id"] == self.root_id] + [f for f in files if f["parent_id"] == self.root_id]
        for ch in tops:
            is_folder = "folder_id" in ch
            oid = ch["folder_id"] if is_folder else ch["file_id"]
            n, b, unk = subtree(ch["relative_path"]) if is_folder else (1, ch["size_bytes"] or 0, int(ch["size_bytes"] is None))
            is_gda = is_folder and oid == self.gda_id
            if is_gda or self.d_arch_02 == "ARCHIVE_INTACT":
                target, action, status = f"{a_root}/{ch['name']}", "MOVE_INTACT_TO_ARCHIVE", "BLOCKED_ARCHIVE_DATE_NOT_SET"
                reason = ("Original GDA folder relocated intact as ONE object: folder ID, name, every descendant (empty folders, duplicates, "
                          "native Google objects, shortcuts and the excluded workflow folder) preserved; nothing renamed, reorganised or "
                          "deduplicated. The active standard structure is built in a NEW GDA folder." if is_gda else
                          "D-ARCH-02 APPROVED (ARCHIVE_INTACT): top-level object relocated intact (ID, name, hierarchy preserved).")
                moved.add(oid)
            elif self.d_arch_02 == "RETAIN_IN_PLACE":
                target, action, status, reason = "", "RETAIN_IN_PLACE", "NO_ACTION", "D-ARCH-02 APPROVED (RETAIN_IN_PLACE): left untouched."
            else:
                target, action, status = "", "RETAIN_IN_PLACE_PENDING_D-ARCH-02", "PENDING_DECISION"
                reason = "Non-GDA content retained in place (REFERENCE_ONLY) pending decision D-ARCH-02."
            rows.append({"archive_id": stable_id("ARC", oid), "source_object_id": oid, "object_kind": "FOLDER" if is_folder else "FILE",
                         "object_name": ch["name"], "original_parent_id": self.root_id, "original_path": f"{root}/{ch['relative_path']}",
                         "archive_target_path": target, "action": action, "archive_scope": "GDA_LEGACY" if is_gda else "NON_GDA",
                         "status": status, "files_in_subtree": n, "bytes_in_subtree": b, "unknown_size_files": unk, "descendants_inspected": 1,
                         "can_move_reported": ch.get("can_move"), "reason": reason})

        def top_of(fid: str | None) -> str | None:
            while fid and fid in fmap and fmap[fid]["parent_id"] != self.root_id:
                fid = fmap[fid]["parent_id"]
            return fid if fid in fmap else None

        for ex in excluded:
            rel = ex["full_path"][len(root) + 1:] if ex["full_path"].startswith(root + "/") else ex["name"]
            base = {"archive_id": stable_id("ARC", ex["folder_id"]), "source_object_id": ex["folder_id"], "object_kind": "EXCLUDED_FOLDER",
                    "object_name": ex["name"], "original_parent_id": ex["parent_id"], "original_path": ex["full_path"], "files_in_subtree": None,
                    "bytes_in_subtree": None, "unknown_size_files": None, "descendants_inspected": 0, "can_move_reported": None}
            if ex["parent_id"] == self.root_id:
                rows.append({**base, "archive_target_path": f"{a_root}/{ex['name']}", "action": "MOVE_INTACT_TO_ARCHIVE_OPAQUE",
                             "archive_scope": "EXCLUDED_TOP_LEVEL", "status": "BLOCKED_ARCHIVE_DATE_NOT_SET",
                             "reason": "Excluded top-level folder: moved intact as one opaque object; descendants never inspected."})
            elif top_of(ex["parent_id"]) in moved:
                rows.append({**base, "archive_target_path": f"{a_root}/{rel}", "action": "CARRIED_INTACT_IN_PARENT_MOVE_OPAQUE",
                             "archive_scope": "GDA_EXCLUDED" if top_of(ex["parent_id"]) == self.gda_id else "EXCLUDED_CARRIED",
                             "status": "NO_SEPARATE_ACTION",
                             "reason": "Excluded workflow folder: stays inside its moved parent tree (same parent, same ID); never inspected, "
                                       "listed, copied or moved on its own."})
            else:
                rows.append({**base, "archive_target_path": "", "action": "RETAIN_IN_PLACE_OPAQUE", "archive_scope": "EXCLUDED_OUTSIDE_GDA",
                             "status": "NO_ACTION", "reason": "Excluded subtree outside archive scope: untouched."})
        return rows

    def _archive_plan(self, files: list[dict[str, Any]], folders: list[dict[str, Any]], excluded: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if self.strict_archive:
            return self._archive_plan_strict(files, folders, excluded)
        root = self.i.exploration_root_label
        a_root = f"{root}/{self.arch.get('archive_root', '99. Archive')}/{self.arch.get('legacy')}/{DATE_TOKEN}"
        rows = []

        def subtree(rel: str) -> tuple[int, int, int]:
            fs = [f for f in files if f["relative_path"].startswith(rel + "/")]
            return len(fs), sum(f["size_bytes"] or 0 for f in fs), sum(1 for f in fs if f["size_bytes"] is None)

        gda_children = [f for f in folders if f["parent_id"] == self.gda_id] + [f for f in files if f["parent_id"] == self.gda_id]
        for ch in gda_children:
            is_folder = "folder_id" in ch
            oid = ch["folder_id"] if is_folder else ch["file_id"]
            n, b, unk = subtree(ch["relative_path"]) if is_folder else (1, ch["size_bytes"] or 0, int(ch["size_bytes"] is None))
            rows.append({"archive_id": stable_id("ARC", oid), "source_object_id": oid, "object_kind": "FOLDER" if is_folder else "FILE",
                         "object_name": ch["name"], "original_parent_id": self.gda_id, "original_path": f"{root}/{ch['relative_path']}",
                         "archive_target_path": f"{a_root}/{self.gda}/{ch['name']}", "action": "MOVE_INTACT_TO_ARCHIVE",
                         "archive_scope": "GDA_LEGACY", "status": "BLOCKED_ARCHIVE_DATE_NOT_SET", "files_in_subtree": n, "bytes_in_subtree": b, "unknown_size_files": unk,
                         "descendants_inspected": 1, "can_move_reported": ch.get("can_move"),
                         "reason": "Legacy GDA top-level branch relocated intact (IDs, names, hierarchy preserved)."})
        for ex in excluded:
            if ex["parent_id"] == self.gda_id:
                rows.append({"archive_id": stable_id("ARC", ex["folder_id"]), "source_object_id": ex["folder_id"], "object_kind": "EXCLUDED_FOLDER",
                             "object_name": ex["name"], "original_parent_id": ex["parent_id"], "original_path": ex["full_path"],
                             "archive_target_path": f"{a_root}/{self.gda}/{ex['name']}", "action": "MOVE_INTACT_TO_ARCHIVE_OPAQUE",
                             "archive_scope": "GDA_EXCLUDED", "status": "BLOCKED_ARCHIVE_DATE_NOT_SET", "files_in_subtree": None, "bytes_in_subtree": None, "unknown_size_files": None,
                             "descendants_inspected": 0, "can_move_reported": None,
                             "reason": "Excluded workflow folder: preserved intact as one opaque object; descendants never inspected."})
            else:
                rows.append({"archive_id": stable_id("ARC", ex["folder_id"]), "source_object_id": ex["folder_id"], "object_kind": "EXCLUDED_FOLDER",
                             "object_name": ex["name"], "original_parent_id": ex["parent_id"], "original_path": ex["full_path"],
                             "archive_target_path": "", "action": "RETAIN_IN_PLACE_OPAQUE", "archive_scope": "EXCLUDED_OUTSIDE_GDA", "status": "NO_ACTION", "files_in_subtree": None,
                             "bytes_in_subtree": None, "unknown_size_files": None, "descendants_inspected": 0, "can_move_reported": None,
                             "reason": "Excluded subtree outside archive scope: untouched."})
        non_gda = [f for f in folders if f["depth"] == 1 and f["folder_id"] != self.gda_id] + [f for f in files if f["relative_path"].count("/") == 0]
        for ch in non_gda:
            is_folder = "folder_id" in ch
            oid = ch["folder_id"] if is_folder else ch["file_id"]
            n, b, unk = subtree(ch["relative_path"]) if is_folder else (1, ch["size_bytes"] or 0, int(ch["size_bytes"] is None))
            if self.d_arch_02 == "ARCHIVE_INTACT":
                target, action, status = f"{a_root}/{ch['name']}", "MOVE_INTACT_TO_ARCHIVE", "BLOCKED_ARCHIVE_DATE_NOT_SET"
                reason = "D-ARCH-02 APPROVED (ARCHIVE_INTACT): non-GDA branch/root file relocated intact (IDs, names, hierarchy preserved); no active copy."
            elif self.d_arch_02 == "RETAIN_IN_PLACE":
                target, action, status = "", "RETAIN_IN_PLACE", "NO_ACTION"
                reason = "D-ARCH-02 APPROVED (RETAIN_IN_PLACE): non-GDA content left untouched."
            else:
                target, action, status = "", "RETAIN_IN_PLACE_PENDING_D-ARCH-02", "PENDING_DECISION"
                reason = "Non-GDA Exploration Stage content retained in place (REFERENCE_ONLY) pending decision D-ARCH-02."
            rows.append({"archive_id": stable_id("ARC", oid), "source_object_id": oid, "object_kind": "FOLDER" if is_folder else "FILE",
                         "object_name": ch["name"], "original_parent_id": self.root_id, "original_path": f"{root}/{ch['relative_path']}",
                         "archive_target_path": target, "action": action, "archive_scope": "NON_GDA", "status": status,
                         "files_in_subtree": n, "bytes_in_subtree": b, "unknown_size_files": unk, "descendants_inspected": 1,
                         "can_move_reported": ch.get("can_move"), "reason": reason})
        return rows

    # ==========================================================================================
    def _actions(self, rows, tf, catalog_plan, archive) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
        pk = self.i.project_key
        pol = {"policy_version": self.i.policy.policy_version, "mode_required": "APPROVED_EXECUTION", "allow_overwrite": False,
               "allow_delete": False, "ai_during_execution": False}
        actions: list[dict[str, Any]] = []
        pre: list[dict[str, Any]] = []
        seq = 0

        def act(stage: str, op: str, key: tuple[Any, ...], **kw: Any) -> dict[str, Any]:
            nonlocal seq
            seq += 1
            aid = stable_id("ACT", stage, op, *key)
            a = {"action_id": aid, "seq": seq, "stage": stage, "operation": op, "migration_id": None, "source_id": None,
                 "destination_folder_plan_id": None, "destination_parent_ref": None, "destination_name": None, "expected_source": None,
                 "dependencies": [], "idempotency_key": stable_id("IDK", pk, op, *key, length=24), "required_approval": ["PLAN_SNAPSHOT_APPROVAL"],
                 "execution_policy": pol, "verification": [], "rollback": None, "blockers": ["PLAN_NOT_APPROVED"], "executable": False,
                 "app_properties": {"ngm_action_id": aid}}
            a.update(kw)
            actions.append(a)
            return a

        gates = {}
        gates["approval"] = act("S0_PRECHECK", "verify_gate", ("APPROVAL_AND_HASH",), gate="APPROVAL_AND_HASH", verification=["Approved snapshot present", "Recomputed plan hash equals approved hash", "Policy mode APPROVED_EXECUTION with allow_production_write"])
        gates["refresh"] = act("S0_PRECHECK", "verify_gate", ("SOURCE_REFRESH",), gate="SOURCE_REFRESH", dependencies=[gates["approval"]["action_id"]],
                               verification=["Refresh metadata of every precondition source", "Any change -> HOLD and re-plan"])
        gates["caps"] = act("S0_PRECHECK", "verify_gate", ("CAPABILITIES",), gate="CAPABILITIES", dependencies=[gates["refresh"]["action_id"]],
                            verification=["Executing identity has canAddChildren on source root", "canMoveItemWithinDrive on each archived branch", "canCopy on each copied file", "No active-editing/permission inheritance risk accepted by owner"],
                            blockers=["PLAN_NOT_APPROVED"] + ([] if self.cfg.get("_executor_access_verified")
                                                             else ["CAPABILITY_UNVERIFIED_FOR_EXECUTING_IDENTITY"]))
        first = gates["caps"]
        if self.strict_archive:
            first = gates["baseline"] = act(
                "S0_PRECHECK", "verify_gate", ("PRE_ARCHIVE_SNAPSHOT",), gate="PRE_ARCHIVE_SNAPSHOT", dependencies=[gates["caps"]["action_id"]],
                **self._baseline_meta,
                verification=["Approved archive baseline digest equals baseline_sha256", "Live walk of every top-level object (excluded folder "
                              "opaque, shortcuts not followed) equals the baseline: IDs, names, parents, relative paths, kinds, sizes",
                              "Live PRE_ARCHIVE_MANIFEST (with API md5) and permissions of every moved object recorded before any mutation",
                              "Any difference -> HOLD (source changed since approval; re-plan)"])
        tf_action: dict[str, str] = {}
        by_path = {x["target_path"]: x for x in tf}
        for x in tf:
            if x["origin"] == "EXISTING_ANCHOR":
                pre.append({"source_id": x["existing_folder_id"], "kind": "ANCHOR", "plan_id": x["plan_id"], "name": None, "parent_id": None})
        # S1 archive structure + dated snapshot containers
        for x in [t for t in tf if t["origin"] == "ARCHIVE_STRUCTURE"]:
            parent = by_path.get(x["target_path"].rsplit("/", 1)[0])
            deps = [tf_action[parent["plan_id"]]] if parent and parent["plan_id"] in tf_action else [first["action_id"]]
            a = act("S1_ARCHIVE_CREATE", "create_folder", (x["target_path"],), destination_folder_plan_id=x["plan_id"],
                    destination_parent_ref=x["parent_plan_id"] if parent and parent["origin"] != "EXISTING_ANCHOR" else f"DRIVE_ID:{self.root_id}",
                    destination_name=x["target_path"].rsplit("/", 1)[1], dependencies=deps,
                    verification=["Folder exists under expected parent", "appProperties.ngm_action_id matches"],
                    rollback={"kind": "QUARANTINE_CREATED_OBJECT_IF_EMPTY", "identify_by": "execution_record"})
            tf_action[x["plan_id"]] = a["action_id"]
        legacy_path = f"{self.i.exploration_root_label}/{self.arch.get('archive_root', '99. Archive')}/{self.arch['legacy']}"
        date_folder = act("S1_ARCHIVE_CREATE", "create_folder", (legacy_path, DATE_TOKEN), destination_parent_ref=by_path[legacy_path]["plan_id"],
                          destination_name=DATE_TOKEN, dependencies=[tf_action[by_path[legacy_path]["plan_id"]]],
                          blockers=["PLAN_NOT_APPROVED", "ARCHIVE_DATE_NOT_SET"], verification=["Folder exists", "Name equals approved migration date (YYYY-MM-DD)"],
                          rollback={"kind": "QUARANTINE_CREATED_OBJECT_IF_EMPTY", "identify_by": "execution_record"})
        container = date_folder
        if not self.strict_archive:   # legacy layout: GDA children re-parented under a reconstructed GDA container
            container = act("S1_ARCHIVE_CREATE", "create_folder", (legacy_path, DATE_TOKEN, self.gda), destination_parent_ref=date_folder["action_id"],
                            destination_name=self.gda, dependencies=[date_folder["action_id"]], blockers=["PLAN_NOT_APPROVED", "ARCHIVE_DATE_NOT_SET"],
                            verification=["Folder exists under dated snapshot"], rollback={"kind": "QUARANTINE_CREATED_OBJECT_IF_EMPTY", "identify_by": "execution_record"})
        # S2 move legacy GDA branches intact
        moves = []
        for r in archive:
            if not r["action"].startswith("MOVE_INTACT"):     # CARRIED_INTACT_* objects travel inside their moved parent
                continue
            bl = ["PLAN_NOT_APPROVED", "ARCHIVE_DATE_NOT_SET"]
            if r["can_move_reported"] in (0, None):
                bl.append("CAPABILITY_UNVERIFIED:canMoveItemWithinDrive")
            dest = date_folder if r.get("archive_scope") == "NON_GDA" else container
            a = act("S2_ARCHIVE_MOVE", "move_file", (r["source_object_id"],), source_id=r["source_object_id"], destination_parent_ref=dest["action_id"],
                    destination_name=r["object_name"], dependencies=[dest["action_id"]], blockers=bl,
                    expected_source={"name": r["object_name"], "parent_id": r["original_parent_id"]},
                    verification=["Object ID unchanged", "Single parent = archive container", "Name unchanged", "Child counts unchanged (non-excluded)",
                                  "No rename, no appProperties or content change on the original"],
                    preservation={"rename": False, "reorganise": False, "deduplicate": False, "modify": False, "follow_shortcuts": False},
                    rollback={"kind": "RESTORE_TO_ORIGINAL_PARENT", "restore_parent_id": r["original_parent_id"], "restore_name": r["object_name"]})
            moves.append(a["action_id"])
            pre.append({"source_id": r["source_object_id"], "kind": r["object_kind"], "name": r["object_name"], "parent_id": r["original_parent_id"]})
        gate_arc = act("S3_ARCHIVE_VERIFY", "verify_gate", ("ARCHIVE_PRESERVATION",), gate="ARCHIVE_PRESERVATION", dependencies=moves,
                       verification=["Every legacy branch under archive container", "GDA folder contains no legacy children", "Archived file count equals inventory count", "Excluded folder present, uninspected"])
        if self.strict_archive:
            gate_arc = act("S3_ARCHIVE_VERIFY", "verify_gate", ("ARCHIVE_INTEGRITY",), gate="ARCHIVE_INTEGRITY", dependencies=[gate_arc["action_id"]],
                           **self._baseline_meta, on_fail="STOP_EXECUTION", required_result="PASS",
                           verification=["POST_ARCHIVE_MANIFEST from a live walk of the dated archive equals the live PRE_ARCHIVE_MANIFEST: "
                                         "object IDs, names, folder names, relative paths, parent-child relationships, kinds, sizes, md5 where available",
                                         "Empty folders still empty; duplicate groups, native objects and shortcuts preserved",
                                         "Excluded folder present with the same parent and never listed", "No original top-level object left under the source root",
                                         "Principals/roles and direct grants of every moved object unchanged",
                                         "ARCHIVE_INTEGRITY != PASS -> STOP execution (no folder creation, register creation or copy)"])
        # S4 new skeleton (ordered by depth)
        for x in tf:
            if x["origin"] in ("EXISTING_ANCHOR", "ARCHIVE_STRUCTURE"):
                continue
            parent = by_path.get(x["target_path"].rsplit("/", 1)[0])
            deps = [gate_arc["action_id"]] + ([tf_action[parent["plan_id"]]] if parent and parent["plan_id"] in tf_action else [])
            bl = ["PLAN_NOT_APPROVED"] + (["CANDIDATE_CONFIG_TOKENS"] if x["status"] == "PLANNED_BLOCKED_CANDIDATE_TOKENS" else [])
            a = act("S4_FOLDER_CREATE", "create_folder", (x["target_path"],), destination_folder_plan_id=x["plan_id"],
                    destination_parent_ref=(f"DRIVE_ID:{parent['existing_folder_id']}" if parent and parent["origin"] == "EXISTING_ANCHOR" else x["parent_plan_id"]),
                    destination_name=x["target_path"].rsplit("/", 1)[1], dependencies=deps, blockers=bl,
                    verification=["Folder exists once under parent (no case-variant duplicate)", "appProperties.ngm_action_id matches"],
                    rollback={"kind": "QUARANTINE_CREATED_OBJECT_IF_EMPTY", "identify_by": "execution_record"})
            tf_action[x["plan_id"]] = a["action_id"]
        # S5 mandatory registers
        for e in catalog_plan:
            if not e["status"].startswith("PLANNED"):
                continue
            bl = ["PLAN_NOT_APPROVED"] + (["CANDIDATE_CONFIG_TOKENS"] if e["status"] == "PLANNED_BLOCKED_CANDIDATE_TOKENS" else [])
            act("S5_REGISTER_CREATE", "create_file", (e["target_path"], e["filename"]), destination_folder_plan_id=e["target_folder_plan_id"],
                destination_name=e["filename"], dependencies=[tf_action[e["target_folder_plan_id"]]], blockers=bl,
                local_template=f"{e['catalog_id']}:{e['template_filename']}", catalog_id=e["catalog_id"],
                verification=["File exists once", "Header equals master schema", "No data rows fabricated"],
                rollback={"kind": "QUARANTINE_CREATED_OBJECT", "identify_by": "execution_record"})
        # S6 copies (bundles kept adjacent)
        order = sorted((r for r in rows.values() if r["disp"] in COPY_ACTIONS), key=lambda r: (r["bundle"] or "~", r["f"]["relative_path"]))
        for r in order:
            f, t, c = r["f"], r["t"], r["c"]
            tfp = by_path[t["path"]]
            bl = ["PLAN_NOT_APPROVED"]
            if t["candidate_tokens"]:
                bl.append("CANDIDATE_CONFIG_TOKENS:" + ",".join(t["candidate_tokens"]))
            if c.get("rule_approval_status") != "APPROVED" and not (r.get("lc") or {}).get("lifecycle_destination_id"):
                # an owner-approved lifecycle destination supersedes the rule's target (the owner approved object set + destination)
                bl.append(f"RULE_NOT_APPROVED:{c['rule_id']}")
            na = r.get("audit") or {}
            if na.get("naming_category") == "D":
                ok, why = self._unresolved_identity_copy_ok(r)
                if not ok:
                    bl.append("NAMING_HOLD:INSUFFICIENT_EVIDENCE" + (f":{why}" if why else ""))
            elif r["naming"]["disposition"] == "REVIEW":
                ld = self.logical_deferred.get(f["file_id"])
                if ld and r["name"] == f["name"]:
                    r["reasons"].append(f"LOGICAL_NAME_DEFERRED[{ld.get('entry_id', '')}]:{ld.get('approval_ref', '')}: exact physical name and "
                                        "content copied; logical name stays PROPOSED; not deemed scientifically or legally validated.")
                else:
                    bl.append("NAMING_APPROVAL_PENDING" + (f":{na['decision_ref']}" if na.get("decision_ref") else ""))
            if (r.get("dup") or {}).get("primary") and r["dup"]["status"] != "APPROVED":
                bl.append(f"DUPLICATE_RESOLUTION_NOT_APPROVED:{r['dup']['rule']}")
            if (r.get("dup") or {}).get("primary") and r["dup"].get("checksum") != "VERIFIED_IDENTICAL":
                bl.append("DUPLICATE_CHECKSUM_UNVERIFIED")
            if t.get("path_warnings"):
                if f["file_id"] in self.path_exception_ids and all(w == "PATH_LONGER_THAN_PORTABLE_LIMIT" for w in t["path_warnings"]):
                    r["reasons"].append(f"PATH_EXCEPTION_APPROVED[{self.path_exception.get('policy_id', '')}]:"
                                        f"{self.path_exception.get('approval_ref', '')}: executed by Drive ID/parent ID; names, content and "
                                        "bundle structure unchanged; QGIS/QField openability NOT implied")
                else:
                    bl.append("PATH_LENGTH_OR_PORTABILITY_EXCEPTION_PENDING")
            if f.get("can_copy") in (0, None):
                bl.append("CAPABILITY_UNVERIFIED:canCopy")
            migration_id = stable_id("MIG", self.i.project_key, f["file_id"])
            a = act("S6_COPY", "copy_file", (f["file_id"], t["path"], r["name"]), migration_id=migration_id, source_id=f["file_id"],
                    destination_folder_plan_id=tfp["plan_id"], destination_name=r["name"],
                    destination_parent_ref=(f"DRIVE_ID:{tfp['existing_folder_id']}" if tfp["origin"] == "EXISTING_ANCHOR" else tfp["plan_id"]),
                    dependencies=[gate_arc["action_id"]] + ([tf_action[tfp["plan_id"]]] if tfp["plan_id"] in tf_action else []),
                    blockers=bl, bundle_id=r["bundle"],
                    expected_source={"name": f["name"], "parent_id": f["parent_id"], "size_bytes": f["size_bytes"], "modified_time": f["modified_time"],
                                     "mime_type": f["mime_type"], "checksum": f["checksum"], "checksum_type": f["checksum_type"]},
                    verification=["Destination name equals approved name", "Destination parent equals planned folder", "Size equals source (binary)",
                                  "md5Checksum equals source where Drive API provides it", "Source object unchanged in archive"]
                                 + ([f"Duplicate group {','.join(r['dup']['group'])}: md5Checksum of every member equal before copy, else HOLD"]
                                    if (r.get("dup") or {}).get("primary") else []),
                    rollback={"kind": "QUARANTINE_CREATED_COPY", "identify_by": "copy_id_mapping", "never_delete": True})
            a["app_properties"].update({"ngm_migration_id": migration_id, "ngm_source_id": f["file_id"]})
            pre.append({"source_id": f["file_id"], "kind": "FILE", "name": f["name"], "parent_id": f["parent_id"], "size_bytes": f["size_bytes"],
                        "modified_time": f["modified_time"], "checksum": f["checksum"]})
        copy_ids = [a["action_id"] for a in actions if a["stage"] == "S6_COPY"]
        act("S7_POST_VERIFY", "verify_gate", ("POST_MIGRATION_AUDIT",), gate="POST_MIGRATION_AUDIT", dependencies=copy_ids or [gate_arc["action_id"]],
            verification=["Every executed action has a verified checkpoint", "Count reconciliation source vs destination", "No unplanned objects under new skeleton"])
        # de-duplicate preconditions (a moved branch and copied file are distinct ids)
        seen, upre = set(), []
        for p in pre:
            if p["source_id"] not in seen:
                seen.add(p["source_id"])
                upre.append(p)
        return actions, upre, tf_action

    def _batches(self, actions: list[dict[str, Any]], plan_version: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        prev_stage_batches: list[str] = []
        for stage in STAGES:
            items = [a for a in actions if a["stage"] == stage]
            if not items:
                continue
            chunks: list[list[dict[str, Any]]] = [[]]
            for a in items:
                cur = chunks[-1]
                same_bundle = cur and a.get("bundle_id") and cur[-1].get("bundle_id") == a.get("bundle_id")
                if len(cur) >= self.max_batch and not same_bundle:
                    chunks.append([])
                chunks[-1].append(a)
            this_stage = []
            for n, ch in enumerate(chunks, 1):
                bid = f"B-{stage[:2]}-{n:03d}"
                for a in ch:
                    a["execution_batch_id"] = bid
                out.append({"batch_id": bid, "plan_version": plan_version, "seq": len(out) + 1, "stage": stage, "action_count": len(ch),
                            "bytes": sum((a.get("expected_source") or {}).get("size_bytes") or 0 for a in ch if a["operation"] == "copy_file"),
                            "depends_on": ",".join(prev_stage_batches), "status": "BLOCKED_PLAN_NOT_APPROVED",
                            "executable_actions": sum(1 for a in ch if a["executable"])})
                this_stage.append(bid)
            prev_stage_batches = this_stage
        return out

    def _rollback(self, actions: list[dict[str, Any]], plan_version: str) -> list[dict[str, Any]]:
        out = []
        for a in actions:
            rb = a.get("rollback")
            if not rb:
                continue
            out.append({"rollback_id": stable_id("RB", a["action_id"]), "plan_version": plan_version, "action_id": a["action_id"],
                        "object_id": a.get("source_id") or "CREATED_AT_EXECUTION", "object_kind": a["operation"], "rollback_action": rb["kind"],
                        "restore_parent_id": rb.get("restore_parent_id"), "restore_name": rb.get("restore_name"),
                        "status": "PLANNED_REQUIRES_SEPARATE_AUTHORIZATION",
                        "reason": "Originals are never deleted; created objects identified only from execution records; parent conflicts -> stop for review."})
        return out

    # ==========================================================================================
    def _plan_row(self, r, plan_version, bmap, role, dupstat, action, tf_by_path, ai) -> dict[str, Any]:
        f, c, t, n = r["f"], r["c"], r["t"], r["naming"]
        disp = r["disp"]
        if disp in COPY_ACTIONS:
            review = "PENDING_INPUT_APPROVAL" if t["candidate_tokens"] or n["disposition"] == "REVIEW" or t.get("path_warnings") else "PENDING_PLAN_APPROVAL"
        elif disp == "NEEDS_REVIEW":
            review = "NEEDS_REVIEW"
        elif disp == "ARCHIVE_ONLY" and r.get("dup"):
            review = "PENDING_INPUT_APPROVAL" if r["dup"]["status"] != "APPROVED" else "PENDING_PLAN_APPROVAL"
        elif disp == "REFERENCE_ONLY":
            review = "PENDING_PLAN_APPROVAL" if self.d_arch_02 == "RETAIN_IN_PLACE" else "PENDING_DECISION_D-ARCH-02"
        else:
            review = "PENDING_PLAN_APPROVAL"
        tv = t.get("token_values") or {}
        b = bmap.get(r["bundle"]) if r["bundle"] else None
        migration_id = stable_id("MIG", self.i.project_key, f["file_id"])
        return {
            "migration_id": migration_id, "plan_version": plan_version, "source_file_id": f["file_id"], "source_parent_id": f["parent_id"],
            "source_file_url": f["url"], "original_path": f["full_path"], "original_filename": f["name"], "source_mime_type": f["mime_type"],
            "source_size_bytes": f["size_bytes"], "source_checksum": f["checksum"], "checksum_type": f["checksum_type"],
            "checksum_status": f["checksum_status"], "source_modified_time": f["modified_time"], "source_version": f["source_version"],
            "project_code": tv.get("PROJECT_CODE", ""), "campaign_year": tv.get("YEAR", ""),
            "area_code": tv.get("AREA_CODE", ""), "area_folder": tv.get("AREA_FOLDER", ""),
            "entity_id": ";".join(f"{k}={v}" for k, v in sorted((r["hints"] or {}).items()) if not k.endswith("__approved")),
            "dataset_id": "", "target_domain": c.get("target_domain") or "", "target_lifecycle": c.get("target_lifecycle") or "",
            "target_folder_template": t.get("template") or "",
            "target_folder_path": t["path"] if disp in COPY_ACTIONS else "",
            "target_folder_preview": t.get("candidate_path_preview") or "",
            "target_folder_plan_id": tf_by_path[t["path"]]["plan_id"] if disp in COPY_ACTIONS and t["path"] in tf_by_path else "",
            "target_resolution_basis": t.get("basis") or "", "unresolved_tokens": ",".join(t.get("unresolved") or []),
            "candidate_tokens": ",".join(t.get("candidate_tokens") or []),
            "proposed_physical_filename": n["proposed_physical_filename"] if disp in COPY_ACTIONS else "",
            "controlled_logical_filename": n["controlled_logical_filename"], "naming_disposition": n["disposition"],
            "catalog_id": c.get("catalog_id") or "", "naming_rule_id": n["naming_rule_id"], "source_profile": c.get("source_profile") or "",
            "classification_rule_id": c.get("rule_id") or "", "classification_method": c["method"], "rule_approval_status": c.get("rule_approval_status") or "",
            "evidence_ref": c.get("evidence_ref") or "", "confidence": c.get("confidence") or "",
            "bundle_id": r["bundle"] or "", "bundle_type": b["bundle_type"] if b else "", "bundle_role": role.get((r["bundle"], f["file_id"]), "") if r["bundle"] else "",
            "duplicate_status": dupstat.get(f["file_id"], "NO_CANDIDATE"), "rule_proposed_action": r["rule_action"],
            "migration_action": disp, "review_status": review, "approval_status": "NOT_APPROVED", "approval_ref": "",
            "execution_batch_id": action.get("execution_batch_id", "") if action else "",
            "dependency_ids": ",".join(action["dependencies"]) if action else "",
            "action_id": action["action_id"] if action else "",
            "idempotency_key": action["idempotency_key"] if action else stable_id("IDK", self.i.project_key, "PRIMARY_DISPOSITION", f["file_id"], disp, length=24),
            "executable": "FALSE", "blockers": ";".join(action["blockers"]) if action else "",
            "ai_candidate": "; ".join(f"{d['decision_id']}:{d.get('candidate_domain')}:{d.get('review_status')}" for d in ai),
            "reason": " | ".join(dict.fromkeys([*r["reasons"], *([n["reason"]] if n["reason"] else []),
                                                *(["TOKEN_ASSIGNMENT_PROPOSED:" + ",".join(r["assigned"])] if r.get("assigned") else [])])),
            "is_native": f["is_native"], "is_shortcut": f["is_shortcut"], "top_branch": f["top_branch"],
            "relative_path": f["relative_path"], "naming_findings": n["findings"],
            "naming_category": (r.get("audit") or {}).get("naming_category", ""), "naming_family_id": (r.get("audit") or {}).get("naming_family_id", ""),
            "logical_status": (r.get("audit") or {}).get("logical_status", ""), "naming_profile": (r.get("audit") or {}).get("profile", ""),
            "scope": r.get("scope", ""),
            "duplicate_resolution": ("PRIMARY" if (r.get("dup") or {}).get("primary") else ("SECONDARY_OF:" + r["dup"]["primary_id"] if r.get("dup") else "")),
            "_naming_audit": r.get("audit") or {},
            **self._v12_columns(r, disp),
        }

    def _v12_columns(self, r: dict[str, Any], disp: str) -> dict[str, Any]:
        lc = r.get("lc") or {}
        if not self.edms:
            return {k: "" for k in V12_COLUMNS}
        na = r.get("audit") or {}
        cat = na.get("naming_category", "")
        physical_kept = disp in COPY_ACTIONS and (r["naming"] or {}).get("proposed_physical_filename") == r["f"]["name"]
        if disp not in COPY_ACTIONS:
            phys = "NO_ACTIVE_COPY_ORIGINAL_ARCHIVED_INTACT"
        elif physical_kept:
            phys = "SOURCE_NAME_PRESERVED"
        else:
            phys = "CONTROLLED_RENAME_PROPOSED"
        canon = {"A": "CANONICAL_COMPLIANT",
                 "B": "NOT_CANONICAL_RAW_ORIGINAL_KEPT" if r.get("raw_rename_blocked") else "CANONICAL_BY_RENAME_PENDING_APPROVAL",
                 "C": "NOT_CANONICAL_SOURCE_PROFILE", "D": "NOT_CANONICAL_SOURCE_PROFILE", "X": "NOT_APPLICABLE_OUT_OF_GDA",
                 "NOT_APPLICABLE": "NOT_APPLICABLE"}.get(cat, "")
        lstat = na.get("logical_status", "")
        if cat in ("X", "NOT_APPLICABLE"):
            logical = "NOT_APPLICABLE"
        elif cat == "D":
            logical = "LOGICAL_IDENTITY_UNRESOLVED:" + (na.get("missing_tokens") or "insufficient evidence")
        elif na.get("controlled_logical_name") and lstat in ("PROPOSED", "APPROVED"):
            logical = "LOGICAL_IDENTITY_RECORDED_" + lstat
        else:
            logical = lstat or ""
        return {"lifecycle_class": lc.get("lifecycle_class", ""), "lifecycle_target_v12": lc.get("target_lifecycle_v12", ""),
                "lifecycle_rule_id": lc.get("lifecycle_rule_id", ""), "lifecycle_basis": lc.get("lifecycle_basis", ""),
                "lifecycle_evidence_ref": lc.get("lifecycle_evidence_ref", ""), "lifecycle_package_id": lc.get("lifecycle_package_id", ""),
                "ssot_home": lc.get("ssot_home", ""), "transfer_method": lc.get("transfer_method", ""), "interface_id": lc.get("interface_id", ""),
                "governance_hold": lc.get("lifecycle_hold", "") if disp not in COPY_ACTIONS else "",
                "naming_v12_physical": phys, "naming_v12_canonical": canon, "naming_v12_logical": logical,
                "raw_portable_name_label": r.get("raw_rename_blocked") or ""}

    def _lifecycle_pass(self, rows: dict[str, dict[str, Any]], fmap: dict[str, dict[str, Any]]) -> None:
        from .lifecycle import gda_relative_components
        anc_cache: dict[str, list[str]] = {}

        def ancestors(fid: str | None) -> list[str]:
            if not fid or fid not in fmap:
                return []
            if fid not in anc_cache:
                anc_cache[fid] = [fid] + ancestors(fmap[fid]["parent_id"])
            return anc_cache[fid]
        for r in rows.values():
            f = r["f"]
            lc = self.lc.classify(f, r["c"], ancestors(f["parent_id"]), f["folder_components"], r["scope"],
                                  gda_relative_components(f["folder_components"], self.gda))
            r["lc"] = lc
            if lc["lifecycle_hold"] and self._apply_lifecycle_destination(r, lc):
                continue
            if lc["lifecycle_hold"] and r["disp"] in COPY_ACTIONS:
                r["disp"] = "NEEDS_REVIEW"
                r["reasons"].append("LIFECYCLE_HOLD[" + lc["lifecycle_rule_id"] + "]:" + lc["lifecycle_hold"])

    def _owner_token_hold_pass(self, rows: dict[str, dict[str, Any]]) -> None:
        """A copy whose target needs a token the owner put on HOLD gets no active copy (NEEDS_REVIEW); the original stays in the
        archive and the row is listed in the HOLD register with the owner reference and the future requirement."""
        for r in rows.values():
            if r["disp"] not in COPY_ACTIONS:
                continue
            for a, rx in self.held_assignments:
                if a["token"] in (r["t"].get("candidate_tokens") or []) and rx.search(r["f"]["relative_path"]):
                    r["disp"] = "NEEDS_REVIEW"
                    h = a["hold"]
                    r["reasons"].append(f"OWNER_HOLD[{a.get('decision_id', a['assignment_id'])}]:{h.get('ref', '')}: {h.get('status', 'HOLD')} - "
                                        f"token {a['token']} ('{a.get('value', '')}') not confirmed; original archived intact; "
                                        "future requirement: owner/specialist confirmation, then incremental migration")
                    break

    def _raw_rename_ok(self, file_id: str) -> bool:
        if not self.raw_rename_allowed:
            return False
        return not self.raw_rename_file_ids or file_id in self.raw_rename_file_ids

    def _unresolved_identity_copy_ok(self, r: dict[str, Any]) -> tuple[bool, str]:
        """Owner policy (E15): a category-D copy may proceed with its exact physical name and logical identity recorded as
        LOGICAL_IDENTITY_UNRESOLVED only when target location, data type, lifecycle and bundle integrity are clear and the
        target is not a validated/released dataset. No identifier is invented."""
        if not self.accept_unresolved_identity:
            return False, ""
        t, lc = r["t"], (r.get("lc") or {})
        if not t.get("path") or t.get("unresolved") or not t.get("in_manifest"):
            return False, "TARGET_NOT_CLEAR"
        if (not r["c"].get("rule_id") or r["c"].get("rule_approval_status") != "APPROVED") and not lc.get("lifecycle_destination_id"):
            return False, "DATA_TYPE_NOT_APPROVED"
        if lc and lc.get("lifecycle_class") in (None, "", "UNDETERMINED"):
            return False, "LIFECYCLE_NOT_DETERMINED"
        tl = str(lc.get("target_lifecycle_v12") or r["c"].get("target_lifecycle") or "").upper()
        if tl in ("VALID", "VALIDATED", "RELEASE", "RELEASED") or "Validated Data & Deliverables" in (t.get("path") or ""):
            return False, "VALIDATED_TARGET_REQUIRES_IDENTITY"
        if any(x.startswith(("BUNDLE_SPLIT", "BUNDLE_INCOMPLETE")) for x in r["reasons"]):
            return False, "BUNDLE_INTEGRITY"
        tag = ("LOGICAL_IDENTITY_UNRESOLVED: copied with the exact source name under owner policy (E15); not canonical, "
               "not a confirmed sample/assay/release record")
        if tag not in r["reasons"]:
            r["reasons"].append(tag)
        return True, ""

    TARGET_REASONS = ("TARGET_TEMPLATE_NOT_IN_MASTER_MANIFEST", "UNRESOLVED_TOKENS", "TARGET_PATH_UNSAFE_COMPONENT", "PATH_EXCEPTION_PENDING")

    def _apply_lifecycle_destination(self, r: dict[str, Any], lc: dict[str, Any]) -> bool:
        """Owner-approved WORK destination for an object the lifecycle classifier holds (LR-01 evidence package, LR-07
        reference-only path). The object is copied with its exact name; package structure below the anchor folder is
        preserved (approved path aliases only); nothing is promoted to RAW/VALID. Returns True when applied."""
        f = r["f"]
        if r["rule_action"] not in COPY_ACTIONS:
            return False                                                    # ARCHIVE_ONLY by rule stays archive-only
        for d in self.lc_destinations:
            m = d.get("match") or {}
            if lc["lifecycle_rule_id"] not in (d.get("applies_to_rules") or []):
                continue
            if not (m.get("lifecycle_package_ids") or m.get("relative_path_regex")):
                continue
            if m.get("lifecycle_package_ids") and lc.get("lifecycle_package_id") not in m["lifecycle_package_ids"]:
                continue
            if m.get("relative_path_regex") and not re.search(m["relative_path_regex"], f["relative_path"]):
                continue
            comps = list(f.get("folder_components") or [])
            sub: list[str] = []
            if d.get("preserve_subpath_after"):
                if d["preserve_subpath_after"] not in comps:
                    continue
                sub = comps[len(comps) - comps[::-1].index(d["preserve_subpath_after"]):]
            elif d.get("keep_source_parent_folder") and comps:
                sub = [comps[-1]]
            sub, pending = self.mapper.ta.alias_components(sub)
            if d["target_scope"] == "GDA":
                t = self.mapper.target_for({**r["c"], "target_folder_template": d["target_template"], "preserve_subpath_from": None}, f, r["hints"])
                if sub and t["path"]:
                    hard, soft = components_issues([self.gda, *t["path"].split("/")[2:], *sub])
                    t = {**t, "path": t["path"] + "/" + "/".join(sub), "subpath": "/".join(sub), "subpath_components": sub,
                         "path_issues": hard, "path_warnings": soft}
                t["candidate_tokens"] = list(t["candidate_tokens"]) + [f"PATH_ALIAS:{a}" for a in pending]
            else:                                                           # Exploration Stage domain (non-GDA), e.g. ES3
                full = [*d["target_components"], *sub]
                hard, soft = components_issues([self.i.exploration_root_label, *full])
                v3, st3 = self.d_arch_03
                ready = self.d_arch_02 == "ARCHIVE_INTACT" and v3 == "RECREATE_ACTIVE_STRUCTURE" and st3 == "APPROVED"
                cand = ([] if ready else ["D-ARCH-03"]) + [f"PATH_ALIAS:{a}" for a in pending]
                path = "/".join([self.i.exploration_root_label, *full])
                if sub:
                    pkg_root = collision_key("/".join([self.i.exploration_root_label, *d["target_components"], sub[0]]))
                    existing = {collision_key(f"{self.i.exploration_root_label}/{x['relative_path']}") for x in self._non_gda_folders}
                    if pkg_root in existing:
                        hard = list(hard) + [f"DESTINATION_PATH_COLLISION:{'/'.join([*d['target_components'], sub[0]])} exists in the source structure"]
                t = {"template": f"LIFECYCLE_DESTINATION:{d['destination_id']}", "in_manifest": True, "path": path,
                     "basis": "OWNER_APPROVED_DESTINATION", "unresolved": [], "candidate_tokens": cand, "token_notes": {}, "adapters": [],
                     "token_values": {}, "executable": not cand and not hard, "subpath": "/".join(sub), "subpath_components": sub,
                     "resolved_template": None, "candidate_path_preview": path, "path_issues": hard, "path_warnings": soft}
            r["t"] = t
            r["reasons"] = [x for x in r["reasons"] if not x.startswith(self.TARGET_REASONS)]
            r["disp"] = r["rule_action"]
            if not t["in_manifest"] or t.get("unresolved") or t["path_issues"] or not t["path"]:
                r["disp"] = "NEEDS_REVIEW"
                r["reasons"].append(f"LIFECYCLE_DESTINATION_UNRESOLVED[{d['destination_id']}]:"
                                    + ";".join(t.get("unresolved") or t["path_issues"] or ["no path"]))
            elif t.get("path_warnings"):
                r["reasons"].append("PATH_EXCEPTION_PENDING:" + ";".join(t["path_warnings"]))
            lc.update(lifecycle_class="WORK", target_lifecycle_v12="WORK", lifecycle_hold="",
                      lifecycle_basis=(lc.get("lifecycle_basis") or "") + f" | owner-approved WORK destination {d['destination_id']} "
                                                                           f"({d.get('approval_ref', '')})",
                      ssot_home=d.get("ssot_home") or "/".join(d.get("target_components") or [d.get("target_template", "")]),
                      transfer_method=d.get("transfer_method", "COPY_AS_WORK (owner-approved destination)"),
                      lifecycle_destination_id=d["destination_id"])
            r["reasons"].append(f"LIFECYCLE_DESTINATION[{d['destination_id']}]:{d.get('approval_ref', '')}: {lc['lifecycle_rule_id']} object "
                                "copied as WORK to the owner-approved destination; exact name kept; original preserved in the dated archive.")
            if d.get("ai_generated"):
                r["reasons"].append("AI_GENERATED_WORK_PRODUCT: not a validated geological result (owner condition)")
            return True
        return False

    def _naming_row(self, r: dict[str, Any]) -> dict[str, Any]:
        n, f = r["naming"], r["f"]
        return {"validation_id": stable_id("NV", f["file_id"]), "record_kind": "SOURCE_FILE", "source_id": f["file_id"], "relative_path": f["relative_path"],
                "original_name": f["name"], "actual_filename": None, "controlled_filename": n["controlled_logical_filename"] or None,
                "proposed_physical_filename": n["proposed_physical_filename"], "rule_id": n["naming_rule_id"], "catalog_id": r["c"].get("catalog_id"),
                "disposition": n["disposition"], "token_check": n["token_check"], "date_check": n["date_check"], "format_check": n["format_check"],
                "path_check": n["path_check"], "collision_check": "FAIL" if any(x.startswith("DESTINATION_COLLISION") for x in r["reasons"]) else "PASS",
                "findings": n["findings"], "reason": n["reason"], "checked_at": utc_now()}

    def _storage(self, plan_rows, archive, catalog_plan) -> list[dict[str, Any]]:
        out = []
        copy = [p for p in plan_rows if p["migration_action"] in COPY_ACTIONS]
        def add(cat, scope, n, b, unk, note):
            out.append({"category": cat, "scope": scope, "objects": n, "known_bytes": b, "known_gib": round(b / 2**30, 3), "unknown_size_objects": unk, "note": note})
        add("NEW_COPY_STORAGE", "ALL", len(copy), sum(p["source_size_bytes"] or 0 for p in copy), sum(1 for p in copy if p["source_size_bytes"] is None),
            "Server-side copies add storage; native Google objects report no size.")
        for dom, grp in sorted(_group(copy, "target_domain").items()):
            add("NEW_COPY_STORAGE", f"domain:{dom}", len(grp), sum(p["source_size_bytes"] or 0 for p in grp), sum(1 for p in grp if p["source_size_bytes"] is None), "")
        for disp, grp in sorted(_group(plan_rows, "migration_action").items()):
            add("SOURCE_BY_DISPOSITION", disp, len(grp), sum(p["source_size_bytes"] or 0 for p in grp), sum(1 for p in grp if p["source_size_bytes"] is None), "")
        for scope, label in (("GDA", "GDA legacy branches"), ("NON_GDA", "non-GDA domains + root files (D-ARCH-02)")):
            mv = [a for a in archive if a["action"].startswith("MOVE_INTACT") and (a.get("archive_scope") == "NON_GDA") == (scope == "NON_GDA")]
            if mv:
                add("ARCHIVE_RELOCATION", label, len(mv), sum(a["bytes_in_subtree"] or 0 for a in mv), sum(a["unknown_size_files"] or 0 for a in mv),
                    "Move within the Shared Drive adds no storage." + (" Excluded folder size not inspected." if scope == "GDA" else ""))
        regs = [e for e in catalog_plan if e["status"].startswith("PLANNED")]
        add("REGISTER_FILES", "mandatory templates", len(regs), 0, len(regs), "Header-only templates (a few KB each).")
        return out

    # ==========================================================================================
    def persist(self, plan: dict[str, Any]) -> None:
        db, meta, pv = self.i.db, plan["meta"], plan["meta"]["plan_version"]
        with db.transaction():
            db.replace_all("classification_results", [{k: c.get(k) for k in ("file_id", "rule_id", "method", "tier", "target_domain", "target_lifecycle",
                           "target_folder_template", "naming_rule_id", "catalog_id", "source_profile", "proposed_action", "confidence",
                           "conflict_rule_ids", "evidence_ref", "review_reason", "classified_at")} for c in plan["classification"]])
            db.replace_all("bundle_members", [])
            db.replace_all("file_bundles", [{k: b[k] for k in ("bundle_id", "bundle_type", "profile", "anchor_file_id", "folder_id", "member_count",
                                                                "integrity_status", "reason")} for b in plan["bundles"]])
            db.replace_all("bundle_members", plan["bundle_members"])
            db.replace_all("duplicate_candidates", [{k: d[k] for k in ("group_id", "file_id", "match_basis", "verification_status", "same_bundle_context",
                                                                          "recommendation")} for d in plan["duplicates"]])
            db.replace_all("naming_validation", [{k: n[k] for k in ("validation_id", "record_kind", "source_id", "relative_path", "original_name",
                           "actual_filename", "controlled_filename", "rule_id", "catalog_id", "disposition", "token_check", "date_check",
                           "format_check", "path_check", "collision_check", "reason", "checked_at")} for n in plan["naming"]])
            db.replace_all("target_folders", [{k: t[k] for k in ("plan_id", "target_path", "collision_key", "template_path", "domain", "scope_uid",
                                                                    "origin", "resolution_basis", "status", "parent_plan_id")} for t in plan["target_folders"]])
            db.replace_all("target_file_catalog", [{"plan_id": e["plan_id"], "catalog_id": e["catalog_id"], "target_path": e["target_path"] or e["folder_template"],
                           "filename": e["filename"] or e["filename_pattern"], "class": e["class"], "scope_uid": e["scope"], "action": e["action"],
                           "status": e["status"], "resolution_basis": e["resolution_basis"], "reason": e["reason"]} for e in plan["catalog_plan"]])
            db.upsert_many("migration_plan", [{"plan_version": pv, "project_key": meta["project_key"], "created_at": meta["created_at"],
                           "plan_hash": meta["plan_hash"], "validation_status": meta["validation_status"], "approval_state": "NOT_APPROVED",
                           "policy_hash": meta["policy_hash"], "scan_id": meta["scan_id"], "note": json.dumps(meta["counts"])}], ["plan_version"])
            db.replace_all("migration_actions", [{"migration_id": p["migration_id"], "plan_version": pv, "source_file_id": p["source_file_id"],
                           "disposition": p["migration_action"], "target_folder_path": p["target_folder_path"], "target_folder_plan_id": p["target_folder_plan_id"],
                           "proposed_physical_filename": p["proposed_physical_filename"], "review_status": p["review_status"],
                           "approval_status": "NOT_APPROVED", "execution_batch_id": p["execution_batch_id"], "idempotency_key": p["idempotency_key"],
                           "row_json": json.dumps(p, ensure_ascii=False, default=str)} for p in plan["plan_rows"]])
            db.replace_all("plan_actions", [{"action_id": a["action_id"], "plan_version": pv, "seq": a["seq"], "stage": a["stage"], "operation": a["operation"],
                           "migration_id": a.get("migration_id"), "source_id": a.get("source_id"), "destination_folder_plan_id": a.get("destination_folder_plan_id"),
                           "destination_name": a.get("destination_name"), "idempotency_key": a["idempotency_key"], "executable": int(a["executable"]),
                           "blockers": ";".join(a["blockers"]), "depends_on": ",".join(a["dependencies"]), "execution_batch_id": a.get("execution_batch_id"),
                           "row_json": json.dumps(a, ensure_ascii=False, default=str)} for a in plan["actions"]])
            db.replace_all("archive_plan", [{"archive_id": a["archive_id"], "plan_version": pv, "source_object_id": a["source_object_id"],
                           "object_name": a["object_name"], "original_parent_id": a["original_parent_id"] or "", "original_path": a["original_path"],
                           "archive_target_path": a["archive_target_path"], "action": a["action"], "status": a["status"],
                           "files_in_subtree": a["files_in_subtree"], "bytes_in_subtree": a["bytes_in_subtree"], "reason": a["reason"]} for a in plan["archive"]])
            db.replace_all("execution_batches", [{k: b[k] for k in ("batch_id", "plan_version", "seq", "stage", "action_count", "bytes", "depends_on", "status")}
                                                 for b in plan["batches"]])
            db.replace_all("rollback_records", [{k: r[k] for k in ("rollback_id", "plan_version", "object_id", "object_kind", "rollback_action",
                                                                     "restore_parent_id", "restore_name", "status", "reason")} for r in plan["rollback"]])


def _group(rows: list[dict[str, Any]], key: str) -> dict[str, list[dict[str, Any]]]:
    g: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        g[r.get(key) or ""].append(r)
    return g
