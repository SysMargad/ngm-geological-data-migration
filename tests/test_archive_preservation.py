"""STRICT LEGACY ARCHIVE PRESERVATION. All execution runs against the in-memory MockDriveClient only."""
from __future__ import annotations

import copy

from src.archive_integrity import (DATE_FOLDER_REF, baseline_digest, compare, permission_fingerprint, pre_archive_rows,
                                   strict_archive_problems, walk_rows)
from src.database import Database
from src.drive_client import MockDriveClient
from src.pipeline import load_validation
from tests.conftest import EXCL_ID, GDA_ID, ROOT_ID
from tests.test_execution_safety import _approved, _executor

ACTIVE = ("S4_FOLDER_CREATE", "S5_REGISTER_CREATE", "S6_COPY")


def _done_stages(ex, rep):
    return {ex.by_id[a]["stage"] for a in rep.done + rep.reused}


def test_ap01_top_level_trees_move_intact(mock_project):
    plan = mock_project.load_plan()
    moves = [a for a in plan["actions"] if a["operation"] == "move_file"]
    assert {a["source_id"] for a in moves} == {GDA_ID, "M-GIM", "M-F013"}              # every direct child of the root, nothing deeper
    assert all(a["destination_name"] == a["expected_source"]["name"] for a in moves)  # never renamed
    assert len({a["destination_parent_ref"] for a in moves}) == 1                     # one dated folder: no reconstructed hierarchy
    assert not any(a["operation"] == "create_folder" and a["destination_name"] == "1. Geological Data Acquisition" and a["stage"] == "S1_ARCHIVE_CREATE"
                   for a in plan["actions"])
    gda_new = [t for t in plan["target_folders"] if t["target_path"].endswith("/1. Geological Data Acquisition") and "Archive" not in t["target_path"]]
    assert gda_new and gda_new[0]["origin"] == "ACTIVE_ROOT_FOLDER" and gda_new[0]["existing_folder_id"] is None
    exc = next(a for a in plan["archive"] if a["source_object_id"] == EXCL_ID)
    assert exc["action"] == "CARRIED_INTACT_IN_PARENT_MOVE_OPAQUE" and exc["descendants_inspected"] == 0


def test_ap02_pre_archive_manifest_preserves_everything(mock_project):
    plan = mock_project.load_plan()
    base = {r["object_id"]: r for r in plan["archive_baseline"]}
    assert not {"M-SECRET", "M-SECRET2", "M-EXSUB"} & set(base)                         # excluded folder never inspected
    assert base[EXCL_ID]["object_kind"] == "EXCLUDED_FOLDER_OPAQUE" and base[EXCL_ID]["parent_id"] == GDA_ID
    assert base["M-SC"]["object_kind"] == "SHORTCUT" and base["M-SC"]["shortcut_target_id"] == EXCL_ID
    assert base["M-NAT"]["object_kind"] == "NATIVE_GOOGLE_OBJECT"
    assert base[GDA_ID]["expected_parent_id"] == DATE_FOLDER_REF and base[GDA_ID]["parent_id"] == ROOT_ID
    assert base["M-F001"]["relative_path"] == base["M-F001"]["expected_archive_relative_path"]
    assert base["M-F001"]["duplicate_group"] == "" and base["M-F003"]["duplicate_group"] == ""   # different folders: not a DR-01 group
    gates = {a["gate"]: a for a in plan["actions"] if a.get("gate") in ("PRE_ARCHIVE_SNAPSHOT", "ARCHIVE_INTEGRITY")}
    dig = baseline_digest(plan["archive_baseline"])
    assert gates["PRE_ARCHIVE_SNAPSHOT"]["baseline_sha256"] == dig == gates["ARCHIVE_INTEGRITY"]["baseline_sha256"]
    assert gates["ARCHIVE_INTEGRITY"]["on_fail"] == "STOP_EXECUTION"
    assert strict_archive_problems(plan) == ([], len(base))
    assert {c["check_id"]: c["status"] for c in load_validation(mock_project)["checks"]}["V26"] == "PASS"


def test_ap03_full_mock_run_integrity_pass(mock_project, tmp_path):
    _, snap, guard, mock = _approved(mock_project, tmp_path)
    db = Database(tmp_path / "e.db")
    ex = _executor(mock_project, mock, snap, guard, db)
    rep = ex.run()
    assert rep.status == "COMPLETED", (rep.held, rep.stop_reason)
    import json
    res = json.loads(db.scalar("SELECT payload FROM archive_integrity_records WHERE phase='ARCHIVE_INTEGRITY_RESULT'"))
    assert res["ARCHIVE_INTEGRITY"] == "PASS" and res["pre_objects"] == res["post_objects"] == len(snap["archive_baseline"])
    assert not any(c == ("list", EXCL_ID, None) for c in mock.calls)                  # excluded folder never listed, before or after
    assert mock.store[GDA_ID]["name"] == "1. Geological Data Acquisition"            # original GDA folder keeps ID and name


class TamperingDrive(MockDriveClient):
    """Simulates an unexpected change to archived originals during relocation."""

    def __init__(self, base: MockDriveClient, tamper):
        super().__init__(dry_run=False)
        self.store, self.guard, self.tamper = base.store, base.guard, tamper

    def move_file(self, file_id, old_parent, new_parent, action_id):
        r = super().move_file(file_id, old_parent, new_parent, action_id)
        if file_id == GDA_ID:
            self.tamper(self.store)
        return r


def _run_tampered(ws, tmp_path, tamper):
    _, snap, guard, mock = _approved(ws, tmp_path)
    t = TamperingDrive(mock, tamper)
    ex = _executor(ws, t, snap, guard, Database(tmp_path / "t.db"))
    rep = ex.run()
    return ex, rep, t


def test_ap04_renamed_original_stops_before_active_operations(mock_project, tmp_path):
    ex, rep, t = _run_tampered(mock_project, tmp_path, lambda s: s["M-F004"].update(name="renamed.docx"))
    assert rep.status == "STOPPED" and "ARCHIVE_INTEGRITY = FAIL" in rep.stop_reason and "NAME" in rep.stop_reason
    assert not _done_stages(ex, rep) & set(ACTIVE)
    assert not any(c[0] in ("copy_file", "create_file") for c in t.calls)


def test_ap05_empty_folder_and_duplicate_and_permission_changes_stop(mock_project, tmp_path):
    for i, tamper in enumerate((
            lambda s: s.__setitem__("X-NEW", {**s["M-F011"], "id": "X-NEW", "parents": ["M-PLAN"], "parent_id": "M-PLAN"}),   # new object
            lambda s: s["M-F001"].update(parents=["M-B2"], parent_id="M-B2"),                                                # reorganised
            lambda s: s[GDA_ID].update(permissions=[{"id": "X", "role": "reader", "type": "anyone", "inherited": False}]))):  # access change
        d = tmp_path / f"c{i}"
        d.mkdir()
        ex, rep, _ = _run_tampered(mock_project, d, tamper)
        assert rep.status == "STOPPED", (i, rep.held)
        assert ("OBJECT_ID_SET", "PARENT_CHILD", "PERMISSIONS")[i] in rep.stop_reason, rep.stop_reason
        assert not _done_stages(ex, rep) & set(ACTIVE)


def test_ap06_unbound_baseline_stops_before_any_mutation(mock_project, tmp_path):
    _, snap, guard, mock = _approved(mock_project, tmp_path)
    snap2 = copy.deepcopy(snap)
    snap2["archive_baseline"] = snap2["archive_baseline"][1:]
    rep = _executor(mock_project, mock, snap2, guard, Database(tmp_path / "u.db")).run()
    assert rep.status == "STOPPED" and "ARCHIVE_BASELINE_UNBOUND" in rep.stop_reason
    assert not any(c[0] in ("create_folder", "move_file", "copy_file") for c in mock.calls)


def test_ap07_compare_unit():
    files = [{"file_id": "f1", "name": "a.csv", "parent_id": "d1", "mime_type": "text/csv", "size_bytes": 5},
             {"file_id": "f2", "name": "a.csv", "parent_id": "d1", "mime_type": "text/csv", "size_bytes": 5}]
    folders = [{"folder_id": "d1", "name": "D", "parent_id": "R"}, {"folder_id": "e1", "name": "Empty", "parent_id": "d1"}]
    moves = {"d1": {"action_id": "MV", "archive_scope": "GDA_LEGACY"}}
    pre = pre_archive_rows(files, folders, [], "R", moves)
    assert {r["object_id"]: r["is_empty_folder"] for r in pre if r["object_kind"] == "FOLDER"} == {"d1": 0, "e1": 1}
    assert len({r["duplicate_group"] for r in pre if r["object_kind"] == "FILE"}) == 1   # name+size+parent duplicates kept and grouped
    m = MockDriveClient([{"id": "A", "name": "Arch", "mimeType": "application/vnd.google-apps.folder", "parents": []},
                         {"id": "R", "name": "Root", "mimeType": "application/vnd.google-apps.folder", "parents": []},
                         {"id": "d1", "name": "D", "mimeType": "application/vnd.google-apps.folder", "parents": ["A"]},
                         {"id": "e1", "name": "Empty", "mimeType": "application/vnd.google-apps.folder", "parents": ["d1"]},
                         {"id": "f1", "name": "a.csv", "mimeType": "text/csv", "parents": ["d1"], "size": 5},
                         {"id": "f2", "name": "a.csv", "mimeType": "text/csv", "parents": ["d1"], "size": 5}])
    perm = {"d1": permission_fingerprint(m.permissions("d1"))}
    post = walk_rows(m, ["d1"], set(), "A", DATE_FOLDER_REF, moves)
    assert compare(pre, post, "A", [], {"d1"}, perm, perm)["ARCHIVE_INTEGRITY"] == "PASS"
    m.store["f2"]["trashed"] = True                                                    # a duplicate disappears
    bad = compare(pre, walk_rows(m, ["d1"], set(), "A", DATE_FOLDER_REF, moves), "A", [], {"d1"}, perm, perm)
    assert bad["ARCHIVE_INTEGRITY"] == "FAIL" and bad["checks"]["DUPLICATES_PRESERVED"]["status"] == "FAIL"
    m.store["f2"]["trashed"] = False
    assert compare(pre, post, "A", [{"id": "d1"}], {"d1"}, perm, perm)["checks"]["SOURCE_ROOT_CLEARED"]["status"] == "FAIL"
    assert compare(pre, post, "A", [], {"d1"}, None, perm)["ARCHIVE_INTEGRITY"] == "FAIL"   # permissions not captured -> cannot pass
    assert compare([], post, "A", [], {"d1"}, perm, perm)["ARCHIVE_INTEGRITY"] == "FAIL"     # no baseline -> cannot pass
