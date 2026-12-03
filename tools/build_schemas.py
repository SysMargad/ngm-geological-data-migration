"""Emit schemas/*.schema.json (project config, plan row, action, classification rule, execution policy)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = "https://json-schema.org/draft/2020-12/schema"
VO = {"type": ["object", "null"], "properties": {"value": {}, "evidence_status": {"type": ["string", "null"]},
                                                  "approval_status": {"type": ["string", "null"]}, "evidence_ref": {"type": ["array", "string", "null"]}}}
DISP = ["COPY_RENAME", "COPY_KEEP_ORIGINAL", "COPY_BUNDLE", "REFERENCE_ONLY", "ARCHIVE_ONLY", "EXCLUDE", "NEEDS_REVIEW"]
PLAN_COLUMNS = ["migration_id", "source_file_id", "source_parent_id", "source_file_url", "original_path", "original_filename", "source_mime_type",
                "source_size_bytes", "source_checksum", "checksum_type", "checksum_status", "source_modified_time", "source_version", "project_code",
                "campaign_year", "area_code", "entity_id", "dataset_id", "target_domain", "target_lifecycle", "target_folder_path",
                "target_folder_plan_id", "proposed_physical_filename", "controlled_logical_filename", "catalog_id", "naming_rule_id",
                "source_profile", "classification_rule_id", "classification_method", "evidence_ref", "confidence", "bundle_id",
                "duplicate_status", "migration_action", "review_status", "approval_status", "approval_ref", "execution_batch_id",
                "dependency_ids", "idempotency_key", "reason"]

SCHEMAS = {
    "project_config.schema.json": {
        "$schema": S, "$id": "ngm/project_config.schema.json", "title": "PROJECT_CONFIG.json", "type": "object",
        "required": ["config_version", "master_version", "mode", "allow_production_write", "project_key", "campaigns", "source"],
        "properties": {
            "config_version": {"type": "string"}, "master_version": {"const": "GDA_v1.1"},
            "mode": {"enum": ["MIGRATION_PLAN", "PLAN_ONLY", "AUDIT_ONLY", "DRY_RUN"]}, "allow_production_write": {"const": False},
            "project_key": {"$ref": "#/$defs/vo"}, "project_name": {"$ref": "#/$defs/vo"}, "project_abbr": {"$ref": "#/$defs/vo"},
            "license_id": {"$ref": "#/$defs/vo"},
            "campaigns": {"type": "array", "items": {"type": "object", "properties": {"year": {"$ref": "#/$defs/vo"}, "project_code": {"$ref": "#/$defs/vo"},
                                                                                       "areas": {"type": "array"}}}},
            "area_model": {"type": "object", "properties": {"area_mode": {"$ref": "#/$defs/vo"}, "subareas": {"type": "array"},
                                                            "subarea_register_status": {"type": ["string", "null"]}}},
            "naming_adapters": {"type": "array", "items": {"type": "object", "required": ["adapter_id", "token", "approval_status"]}},
            "source": {"type": "object", "required": ["source_root_id"],
                       "properties": {"source_root_id": {"type": ["string", "null"]}, "gda_branch_id": {"type": ["string", "null"]}}}},
        "$defs": {"vo": VO}},
    "migration_plan.schema.json": {
        "$schema": S, "$id": "ngm/migration_plan.schema.json", "title": "FILE_MIGRATION_PLAN row", "type": "object", "required": PLAN_COLUMNS,
        "properties": {
            "migration_id": {"type": "string", "pattern": "^MIG-[0-9A-F]{16}$"}, "source_file_id": {"type": "string", "minLength": 1},
            "migration_action": {"enum": DISP}, "approval_status": {"enum": ["NOT_APPROVED", "APPROVED"]}, "executable": {"enum": ["FALSE", "TRUE"]},
            "review_status": {"enum": ["PENDING_INPUT_APPROVAL", "PENDING_PLAN_APPROVAL", "NEEDS_REVIEW", "PENDING_DECISION_D-ARCH-02", "APPROVED"]},
            "idempotency_key": {"type": "string", "pattern": "^IDK-[0-9A-F]{24}$"}}},
    "migration_action.schema.json": {
        "$schema": S, "$id": "ngm/migration_action.schema.json", "title": "MIGRATION_ACTIONS.jsonl record", "type": "object",
        "required": ["action_id", "seq", "stage", "operation", "source_id", "destination_folder_plan_id", "destination_name", "expected_source",
                     "dependencies", "idempotency_key", "required_approval", "execution_policy", "verification", "blockers", "executable"],
        "properties": {
            "action_id": {"type": "string", "pattern": "^ACT-[0-9A-F]{16}$"}, "seq": {"type": "integer", "minimum": 1},
            "stage": {"enum": ["S0_PRECHECK", "S1_ARCHIVE_CREATE", "S2_ARCHIVE_MOVE", "S3_ARCHIVE_VERIFY", "S4_FOLDER_CREATE",
                               "S5_REGISTER_CREATE", "S6_COPY", "S7_POST_VERIFY"]},
            "operation": {"enum": ["verify_gate", "create_folder", "create_file", "move_file", "copy_file"]},
            "dependencies": {"type": "array", "items": {"type": "string"}}, "idempotency_key": {"type": "string", "pattern": "^IDK-[0-9A-F]{24}$"},
            "blockers": {"type": "array", "items": {"type": "string"}}, "executable": {"type": "boolean"},
            "execution_policy": {"type": "object", "required": ["policy_version", "mode_required", "allow_overwrite", "allow_delete"],
                                 "properties": {"allow_overwrite": {"const": False}, "allow_delete": {"const": False},
                                                "mode_required": {"const": "APPROVED_EXECUTION"}}}}},
    "classification_rule.schema.json": {
        "$schema": S, "$id": "ngm/classification_rule.schema.json", "title": "Classification rule", "type": "object",
        "required": ["rule_id", "version", "tier", "priority", "conditions", "action", "approval_status"],
        "properties": {
            "rule_id": {"type": "string", "pattern": "^[A-Z][A-Z0-9-]+$"}, "tier": {"type": "integer", "minimum": 1, "maximum": 8},
            "priority": {"type": "integer", "minimum": 0},
            "conditions": {"type": "object", "additionalProperties": False, "properties": {
                "path_prefix": {"type": ["array", "string"]}, "path_regex": {"type": "string"}, "name_regex": {"type": "string"},
                "ext_in": {"type": "array"}, "mime_in_any": {"type": "array"}, "is_shortcut": {"type": "boolean"}, "is_native": {"type": "boolean"},
                "depth_eq": {"type": "integer"}, "mime_prefix": {"type": "array"}, "file_id_in": {"type": "array"}}},
            "action": {"enum": DISP}, "approval_status": {"enum": ["PROPOSED", "APPROVED", "REJECTED", "AI_PROPOSED_NOT_APPROVED"]}}},
    "execution_policy.schema.json": {
        "$schema": S, "$id": "ngm/execution_policy.schema.json", "title": "Execution policy", "type": "object",
        "required": ["mode", "allow_production_write", "allow_production_delete", "allow_overwrite", "ai_during_execution", "archive_policy",
                     "migration_policy", "policy_version"],
        "properties": {
            "mode": {"enum": ["DEVELOPMENT", "AUDIT_ONLY", "MIGRATION_PLAN", "DRY_RUN", "APPROVED_EXECUTION", "POST_MIGRATION_AUDIT", "ROLLBACK"]},
            "allow_production_write": {"type": "boolean"}, "allow_production_delete": {"const": False}, "allow_overwrite": {"const": False},
            "ai_during_execution": {"const": False}, "archive_policy": {"const": "FULL_ORIGINAL_PRESERVATION"},
            "migration_policy": {"const": "ARCHIVE_AND_COPY"}, "max_concurrency": {"type": "integer", "minimum": 1, "maximum": 16},
            "max_retries": {"type": "integer", "minimum": 0, "maximum": 10}}},
}

if __name__ == "__main__":
    for name, schema in SCHEMAS.items():
        (ROOT / "schemas" / name).write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
    print(f"{len(SCHEMAS)} schemas written")
