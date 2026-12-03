"""SQLite operational database (authoritative source of truth for the migration system).

Schema versioning via schema_meta. All multi-row writes go through `transaction()` so a failure
rolls back the whole batch (no partial corruption).
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

SCHEMA_VERSION = 5

DDL = r"""
CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS projects (
  project_key TEXT PRIMARY KEY, project_name TEXT, project_abbr TEXT, license_id TEXT,
  identity_status TEXT NOT NULL DEFAULT 'CANDIDATE', source_root_id TEXT NOT NULL, config_hash TEXT, updated_at TEXT);

CREATE TABLE IF NOT EXISTS campaigns (
  project_key TEXT NOT NULL REFERENCES projects(project_key), year INTEGER NOT NULL, project_code TEXT,
  status TEXT NOT NULL, evidence_ref TEXT, PRIMARY KEY (project_key, year));

CREATE TABLE IF NOT EXISTS areas (
  area_uid TEXT PRIMARY KEY, project_key TEXT NOT NULL REFERENCES projects(project_key), year INTEGER,
  area_code TEXT, area_name TEXT, area_folder TEXT, status TEXT NOT NULL, source_ref TEXT);

CREATE TABLE IF NOT EXISTS entities (
  entity_uid TEXT PRIMARY KEY, project_key TEXT NOT NULL, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
  year INTEGER, area_uid TEXT, status TEXT NOT NULL, evidence_kind TEXT, evidence_ref TEXT, note TEXT,
  UNIQUE (project_key, entity_type, entity_id));

CREATE TABLE IF NOT EXISTS entity_aliases (
  alias_id TEXT PRIMARY KEY, entity_uid TEXT REFERENCES entities(entity_uid), alias TEXT NOT NULL,
  entity_type TEXT NOT NULL, canonical_candidate TEXT, status TEXT NOT NULL, evidence_ref TEXT, note TEXT);

CREATE TABLE IF NOT EXISTS source_folders (
  folder_id TEXT PRIMARY KEY, project_key TEXT NOT NULL, parent_id TEXT, name TEXT NOT NULL, full_path TEXT NOT NULL,
  relative_path TEXT NOT NULL, depth INTEGER NOT NULL, created_time TEXT, modified_time TEXT, url TEXT,
  can_add_children INTEGER, can_move INTEGER, can_edit INTEGER, inventory_status TEXT NOT NULL,
  scan_id TEXT NOT NULL, first_seen_scan TEXT, last_seen_scan TEXT);
CREATE INDEX IF NOT EXISTS ix_folders_parent ON source_folders(parent_id);

CREATE TABLE IF NOT EXISTS source_files (
  file_id TEXT PRIMARY KEY, project_key TEXT NOT NULL, parent_id TEXT NOT NULL, name TEXT NOT NULL,
  full_path TEXT NOT NULL, relative_path TEXT NOT NULL, url TEXT, mime_type TEXT NOT NULL, extension TEXT,
  size_bytes INTEGER, created_time TEXT, modified_time TEXT, checksum TEXT, checksum_type TEXT,
  checksum_status TEXT NOT NULL, is_native INTEGER NOT NULL, is_shortcut INTEGER NOT NULL, shortcut_target_id TEXT,
  shortcut_target_mime TEXT, can_edit INTEGER, can_move INTEGER, can_trash INTEGER, can_copy INTEGER,
  download_restricted INTEGER, etag TEXT, source_version TEXT, inventory_status TEXT NOT NULL,
  top_branch TEXT, scan_id TEXT NOT NULL, first_seen_scan TEXT, last_seen_scan TEXT);
CREATE INDEX IF NOT EXISTS ix_files_parent ON source_files(parent_id);
CREATE INDEX IF NOT EXISTS ix_files_name_size ON source_files(name, size_bytes);

CREATE TABLE IF NOT EXISTS excluded_roots (
  folder_id TEXT PRIMARY KEY, project_key TEXT NOT NULL, name TEXT, full_path TEXT, parent_id TEXT,
  reason TEXT NOT NULL, policy TEXT NOT NULL, descendants_inspected INTEGER NOT NULL DEFAULT 0, recorded_at TEXT);

CREATE TABLE IF NOT EXISTS inventory_scans (
  scan_id TEXT PRIMARY KEY, project_key TEXT NOT NULL, source_kind TEXT NOT NULL, started_at TEXT, finished_at TEXT,
  status TEXT NOT NULL, coverage_status TEXT, folders INTEGER, files INTEGER, failed_pages INTEGER, note TEXT);

CREATE TABLE IF NOT EXISTS inventory_checkpoints (
  scan_id TEXT NOT NULL, folder_id TEXT NOT NULL, status TEXT NOT NULL, page_token TEXT, pages INTEGER DEFAULT 0,
  children INTEGER DEFAULT 0, error TEXT, updated_at TEXT, PRIMARY KEY (scan_id, folder_id));

CREATE TABLE IF NOT EXISTS master_rules (
  rule_id TEXT PRIMARY KEY, rule_kind TEXT NOT NULL, catalog_id TEXT, domain TEXT, pattern TEXT, payload TEXT NOT NULL,
  master_version TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS classification_rules (
  rule_id TEXT PRIMARY KEY, version TEXT NOT NULL, tier INTEGER NOT NULL, priority INTEGER NOT NULL,
  approval_status TEXT NOT NULL, payload TEXT NOT NULL, source_ref TEXT);

CREATE TABLE IF NOT EXISTS classification_results (
  file_id TEXT PRIMARY KEY REFERENCES source_files(file_id), rule_id TEXT, method TEXT NOT NULL, tier INTEGER,
  target_domain TEXT, target_lifecycle TEXT, target_folder_template TEXT, naming_rule_id TEXT, catalog_id TEXT,
  source_profile TEXT, proposed_action TEXT, confidence TEXT, conflict_rule_ids TEXT, evidence_ref TEXT,
  review_reason TEXT, classified_at TEXT);

CREATE TABLE IF NOT EXISTS ai_decisions (
  decision_id TEXT PRIMARY KEY, file_id TEXT NOT NULL, batch_id TEXT, candidate_domain TEXT, proposed_destination TEXT,
  proposed_filename TEXT, evidence_ref TEXT, master_rule TEXT, missing_information TEXT, confidence TEXT,
  review_status TEXT NOT NULL, required_human_decision TEXT, approved_by TEXT, approval_ref TEXT, imported_at TEXT);

CREATE TABLE IF NOT EXISTS naming_validation (
  validation_id TEXT PRIMARY KEY, record_kind TEXT NOT NULL, source_id TEXT, relative_path TEXT, original_name TEXT,
  actual_filename TEXT, controlled_filename TEXT, rule_id TEXT, catalog_id TEXT, disposition TEXT NOT NULL,
  token_check TEXT, date_check TEXT, format_check TEXT, path_check TEXT, collision_check TEXT, reason TEXT, checked_at TEXT);

CREATE TABLE IF NOT EXISTS file_bundles (
  bundle_id TEXT PRIMARY KEY, bundle_type TEXT NOT NULL, profile TEXT, anchor_file_id TEXT, folder_id TEXT,
  member_count INTEGER NOT NULL, integrity_status TEXT NOT NULL, reason TEXT);

CREATE TABLE IF NOT EXISTS bundle_members (
  bundle_id TEXT NOT NULL REFERENCES file_bundles(bundle_id), file_id TEXT NOT NULL REFERENCES source_files(file_id),
  component_role TEXT NOT NULL, required INTEGER NOT NULL, PRIMARY KEY (bundle_id, file_id));

CREATE TABLE IF NOT EXISTS duplicate_candidates (
  group_id TEXT NOT NULL, file_id TEXT NOT NULL REFERENCES source_files(file_id), match_basis TEXT NOT NULL,
  verification_status TEXT NOT NULL, same_bundle_context INTEGER, recommendation TEXT, PRIMARY KEY (group_id, file_id));

CREATE TABLE IF NOT EXISTS target_folders (
  plan_id TEXT PRIMARY KEY, target_path TEXT NOT NULL, collision_key TEXT NOT NULL UNIQUE, template_path TEXT,
  domain TEXT, scope_uid TEXT, origin TEXT NOT NULL, resolution_basis TEXT NOT NULL, status TEXT NOT NULL, parent_plan_id TEXT);

CREATE TABLE IF NOT EXISTS target_file_catalog (
  plan_id TEXT PRIMARY KEY, catalog_id TEXT NOT NULL, target_path TEXT NOT NULL, filename TEXT NOT NULL,
  class TEXT NOT NULL, scope_uid TEXT, action TEXT NOT NULL, status TEXT NOT NULL, resolution_basis TEXT, reason TEXT);

CREATE TABLE IF NOT EXISTS migration_plan (
  plan_version TEXT PRIMARY KEY, project_key TEXT NOT NULL, created_at TEXT NOT NULL, plan_hash TEXT,
  validation_status TEXT, approval_state TEXT NOT NULL DEFAULT 'NOT_APPROVED', policy_hash TEXT, scan_id TEXT, note TEXT);

CREATE TABLE IF NOT EXISTS migration_actions (
  migration_id TEXT PRIMARY KEY, plan_version TEXT NOT NULL, source_file_id TEXT NOT NULL, disposition TEXT NOT NULL,
  target_folder_path TEXT, target_folder_plan_id TEXT, proposed_physical_filename TEXT, review_status TEXT NOT NULL,
  approval_status TEXT NOT NULL, execution_batch_id TEXT, idempotency_key TEXT NOT NULL UNIQUE, row_json TEXT NOT NULL,
  UNIQUE (plan_version, source_file_id));

CREATE TABLE IF NOT EXISTS plan_actions (
  action_id TEXT PRIMARY KEY, plan_version TEXT NOT NULL, seq INTEGER NOT NULL, stage TEXT NOT NULL, operation TEXT NOT NULL,
  migration_id TEXT, source_id TEXT, destination_folder_plan_id TEXT, destination_name TEXT, idempotency_key TEXT NOT NULL UNIQUE,
  executable INTEGER NOT NULL, blockers TEXT, depends_on TEXT, execution_batch_id TEXT, row_json TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS archive_plan (
  archive_id TEXT PRIMARY KEY, plan_version TEXT NOT NULL, source_object_id TEXT NOT NULL, object_name TEXT NOT NULL,
  original_parent_id TEXT NOT NULL, original_path TEXT NOT NULL, archive_target_path TEXT NOT NULL, action TEXT NOT NULL,
  status TEXT NOT NULL, files_in_subtree INTEGER, bytes_in_subtree INTEGER, reason TEXT);

CREATE TABLE IF NOT EXISTS approvals (
  approval_id TEXT PRIMARY KEY, plan_version TEXT NOT NULL, plan_hash TEXT NOT NULL, approved_by TEXT NOT NULL,
  approval_ref TEXT NOT NULL, approved_at TEXT NOT NULL, scope TEXT NOT NULL, snapshot_path TEXT);

CREATE TABLE IF NOT EXISTS execution_batches (
  batch_id TEXT PRIMARY KEY, plan_version TEXT NOT NULL, seq INTEGER NOT NULL, stage TEXT NOT NULL,
  action_count INTEGER NOT NULL, bytes INTEGER, depends_on TEXT, status TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS execution_log (
  log_id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, action_id TEXT, operation TEXT NOT NULL,
  mode TEXT NOT NULL, state TEXT NOT NULL, detail TEXT, at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS copy_id_mapping (
  action_id TEXT PRIMARY KEY, source_file_id TEXT NOT NULL, destination_file_id TEXT NOT NULL,
  destination_parent_id TEXT NOT NULL, destination_name TEXT NOT NULL, verified INTEGER NOT NULL, run_id TEXT, at TEXT);

CREATE TABLE IF NOT EXISTS qa_issues (
  issue_id TEXT PRIMARY KEY, category TEXT NOT NULL, severity TEXT NOT NULL, object_ref TEXT, detail TEXT,
  status TEXT NOT NULL, required_action TEXT);

CREATE TABLE IF NOT EXISTS checkpoints (
  action_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, idempotency_key TEXT NOT NULL, state TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, destination_id TEXT, last_error TEXT, updated_at TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS archive_integrity_records (
  plan_version TEXT NOT NULL, phase TEXT NOT NULL, payload TEXT NOT NULL, recorded_at TEXT NOT NULL,
  PRIMARY KEY (plan_version, phase));

CREATE TABLE IF NOT EXISTS rollback_records (
  rollback_id TEXT PRIMARY KEY, plan_version TEXT NOT NULL, object_id TEXT, object_kind TEXT NOT NULL,
  rollback_action TEXT NOT NULL, restore_parent_id TEXT, restore_name TEXT, status TEXT NOT NULL, reason TEXT);
"""


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, isolation_level=None)  # explicit BEGIN/COMMIT control
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL" if self.path != ":memory:" else "PRAGMA journal_mode = MEMORY")
        self.migrate()

    def migrate(self) -> None:
        # DDL is idempotent (IF NOT EXISTS); executescript manages its own implicit commit.
        self.conn.executescript(DDL)
        with self.transaction():
            cur = self.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
            if cur is None:
                self.conn.execute("INSERT INTO schema_meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
            elif int(cur[0]) > SCHEMA_VERSION:
                raise RuntimeError(f"Database schema {cur[0]} newer than software {SCHEMA_VERSION}")
            else:
                self.conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),))

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        if self.conn.in_transaction:
            yield self.conn
            return
        self.conn.execute("BEGIN")
        try:
            yield self.conn
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def upsert_many(self, table: str, rows: Sequence[Mapping[str, Any]], key_cols: Sequence[str]) -> int:
        if not rows:
            return 0
        cols = list(rows[0].keys())
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c not in key_cols)
        sql = f"INSERT INTO {table} ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT({','.join(key_cols)}) DO " + (f"UPDATE SET {updates}" if updates else "NOTHING")
        with self.transaction():
            self.conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
        return len(rows)

    def replace_all(self, table: str, rows: Sequence[Mapping[str, Any]], where: str = "", params: Sequence[Any] = ()) -> int:
        with self.transaction():
            self.conn.execute(f"DELETE FROM {table} {('WHERE ' + where) if where else ''}", tuple(params))
            if rows:
                cols = list(rows[0].keys())
                self.conn.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                                      [tuple(r[c] for c in cols) for r in rows])
        return len(rows)

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        r = self.conn.execute(sql, tuple(params)).fetchone()
        return None if r is None else r[0]

    def tables(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]

    def close(self) -> None:
        self.conn.close()
