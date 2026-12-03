# Automated Test Report

- Command: `python tools/run_tests.py  (python -m pytest tests -q -p no:cacheprovider)`
- Run: 2026-12-03T05:46:22+00:00 → 2026-12-03T05:46:50+00:00 (Python 3.13.14)
- Result: **96 passed, 0 failed, 0 errors, 0 skipped** of 96 (exit code 0)
- pytest summary line: `96 passed in 27.38s`

All Drive interactions in tests use the in-memory `MockDriveClient` with synthetic IDs (`M-…`, `MOCKPROJ…`). No test touches Google Drive.

## Prompt §29 categories

| # | Category | Status | Tests |
|---|---|---|---|
| 1 | Master manifest parsing | PASS | test_01_master_manifest_counts, test_01b_parser_is_deterministic |
| 2 | Catalog extraction and schema preservation | PASS | test_22b_d_arch_02_decision[None-None-None], test_22b_d_arch_02_decision[ARCHIVE_INTACT-PROPOSED-None], test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-None], test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-d33], test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-d34], test_22b_d_arch_02_decision[RETAIN_IN_PLACE-APPROVED-None], test_02_catalog_classes_and_schema, test_02b_register_bytes_csv_and_xlsx |
| 3 | Fullwidth QA／QC path preservation | PASS | test_03_fullwidth_qaqc_preserved |
| 4 | Dynamic scope resolution | PASS | test_04_whole_area_resolution, test_04b_multi_area_and_unresolved, test_04c_approved_adapter_only_changes_area_tokens |
| 5 | Exclusion root handling | PASS | test_05_excluded_root_is_opaque, test_05b_excluded_root_moves_intact_and_is_never_copied |
| 6 | Exclusion bypass through shortcuts | PASS | test_06_shortcut_into_excluded_not_followed |
| 7 | Pagination | PASS | test_07_pagination_and_transient_retry |
| 8 | Inventory idempotency | PASS | test_08_inventory_idempotent |
| 9 | Classification precedence | PASS | test_09_precedence_lower_tier_wins |
| 10 | Conflicting classification rules | PASS | test_10_conflicting_rules_go_to_review |
| 11 | Unknown entity handling | PASS | test_11_unknown_entities_never_invented, test_11c_token_assignment_values_and_approval, test_11d_alias_components |
| 12 | Naming rule matching | PASS | test_12_naming_rule_matching |
| 13 | Native Google object titles | PASS | test_13_native_titles_kept |
| 14 | GIS sidecar preservation | PASS | test_14_shapefile_sidecars_one_bundle, test_14b_missing_required_member_is_review |
| 15 | QField bundle preservation | PASS | test_15_qgis_project_bundle_and_package_structure |
| 16 | Duplicate checksum handling | PASS | test_16_duplicates_checksum_vs_name_size, test_16b_unverified_duplicates_are_still_copied |
| 17 | Path collision detection | PASS | test_17_destination_collision_goes_to_review, test_17b_alias_and_name_override_in_plan[PROPOSED], test_17b_alias_and_name_override_in_plan[APPROVED], test_17c_unportable_name_without_override_needs_review |
| 18 | Mandatory template generation | PASS | test_18_30_skeleton_zip |
| 19 | Plan schema validation | PASS | test_19_plan_schema |
| 20 | Plan hash verification | PASS | test_20_plan_hash |
| 21 | Production write protection | PASS | test_21_write_protection |
| 22 | Archive self-recursion prevention | PASS | test_22_archive_self_recursion, test_22b_d_arch_02_decision[None-None-None], test_22b_d_arch_02_decision[ARCHIVE_INTACT-PROPOSED-None], test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-None], test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-d33], test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-d34], test_22b_d_arch_02_decision[RETAIN_IN_PLACE-APPROVED-None] |
| 23 | Copy retry idempotency | PASS | test_23_rerun_is_idempotent |
| 24 | API timeout reconciliation | PASS | test_24_timeout_after_commit_reconciled |
| 25 | Checkpoint and resume | PASS | test_25_checkpoint_and_resume |
| 26 | Source changes after approval | PASS | test_26_source_change_blocks_execution |
| 27 | Rollback safety | PASS | test_27_rollback_quarantines_and_restores_without_delete |
| 28 | Count reconciliation | PASS | test_28_count_reconciliation, test_28b_manifests |
| 29 | Excel and CSV consistency | PASS | test_29_excel_csv_consistency, test_29b_dashboard_escapes_untrusted_names |
| 30 | Staging ZIP integrity | PASS | test_18_30_skeleton_zip, test_30b_generate_skeleton_step_tree_matches |

## PROJECT_LIST multi-project contract

| # | Category | Status | Tests |
|---|---|---|---|
| 1 | Multiple independent projects | PASS | test_pl01_multiple_independent_projects |
| 2 | Disabled records | PASS | test_pl02_disabled_records_not_processed |
| 3 | WHOLE_AREA | PASS | test_pl03_whole_area |
| 4 | MULTI_AREA | PASS | test_pl04_multi_area |
| 5 | Unresolved scope | PASS | test_pl05_unresolved_scope |
| 6 | Multiple campaign years | PASS | test_pl06_multiple_campaign_years |
| 7 | Missing optional fields | PASS | test_pl07_missing_optional_fields |
| 8 | Duplicate URLs | PASS | test_pl08_duplicate_urls |
| 9 | Overlapping roots | PASS | test_pl09_overlapping_roots |
| 10 | Invalid JSON | PASS | test_pl10_invalid_json |
| 11 | Configuration conflicts | PASS | test_pl11_config_conflicts_never_silently_replaced |
| 12 | Project-specific exclusions | PASS | test_pl12_project_specific_exclusions |
| 13 | Unicode and Mongolian names | PASS | test_pl13_unicode_mongolian_names |
| 14 | Config hashing, versioning, pre-execution revalidation | PASS | test_pl14_config_hash_versioning_and_revalidation |
| 15 | Isolated multi-project batch run | PASS | test_pl15_batch_isolated_projects |

## All test cases

| test | status | seconds |
|---|---|---|
| tests.test_archive_preservation::test_ap01_top_level_trees_move_intact | passed | 0.43 |
| tests.test_archive_preservation::test_ap02_pre_archive_manifest_preserves_everything | passed | 0.04 |
| tests.test_archive_preservation::test_ap03_full_mock_run_integrity_pass | passed | 1.26 |
| tests.test_archive_preservation::test_ap04_renamed_original_stops_before_active_operations | passed | 0.12 |
| tests.test_archive_preservation::test_ap05_empty_folder_and_duplicate_and_permission_changes_stop | passed | 0.35 |
| tests.test_archive_preservation::test_ap06_unbound_baseline_stops_before_any_mutation | passed | 0.13 |
| tests.test_archive_preservation::test_ap07_compare_unit | passed | 0.00 |
| tests.test_execution_safety::test_19_plan_schema | passed | 0.01 |
| tests.test_execution_safety::test_20_plan_hash | passed | 0.11 |
| tests.test_execution_safety::test_21_write_protection | passed | 0.09 |
| tests.test_execution_safety::test_22_archive_self_recursion | passed | 0.02 |
| tests.test_execution_safety::test_23_rerun_is_idempotent | passed | 1.87 |
| tests.test_execution_safety::test_24_timeout_after_commit_reconciled | passed | 1.38 |
| tests.test_execution_safety::test_25_checkpoint_and_resume | passed | 1.22 |
| tests.test_execution_safety::test_26_source_change_blocks_execution | passed | 0.10 |
| tests.test_execution_safety::test_27_rollback_quarantines_and_restores_without_delete | passed | 1.21 |
| tests.test_execution_safety::test_22b_d_arch_02_decision[None-None-None] | passed | 0.44 |
| tests.test_execution_safety::test_22b_d_arch_02_decision[ARCHIVE_INTACT-PROPOSED-None] | passed | 0.42 |
| tests.test_execution_safety::test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-None] | passed | 1.03 |
| tests.test_execution_safety::test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-d33] | passed | 0.93 |
| tests.test_execution_safety::test_22b_d_arch_02_decision[ARCHIVE_INTACT-APPROVED-d34] | passed | 0.93 |
| tests.test_execution_safety::test_22b_d_arch_02_decision[RETAIN_IN_PLACE-APPROVED-None] | passed | 0.49 |
| tests.test_execution_safety::test_28_count_reconciliation | passed | 0.48 |
| tests.test_execution_safety::test_29_excel_csv_consistency | passed | 5.31 |
| tests.test_execution_safety::test_29b_dashboard_escapes_untrusted_names | passed | 0.00 |
| tests.test_execution_safety::test_28b_manifests | passed | 0.36 |
| tests.test_final_precheck::test_register_lookup_resolves_sample_and_day | passed | 0.00 |
| tests.test_final_precheck::test_register_missing_or_ambiguous_key_is_never_guessed | passed | 0.00 |
| tests.test_final_precheck::test_withdrawn_register_is_not_used | passed | 0.00 |
| tests.test_final_precheck::test_name_size_mtime_identity_shares_dataset_only_for_identical_copies | passed | 0.00 |
| tests.test_final_precheck::test_equivalence_key_links_zip_and_redelivery | passed | 0.00 |
| tests.test_final_precheck::test_native_google_object_is_not_a_byte_bundle_member | passed | 0.00 |
| tests.test_final_precheck::test_dr01_identical_checksums_merge_without_unverified_blocker | passed | 0.33 |
| tests.test_final_precheck::test_dr01_different_checksums_are_never_merged | passed | 0.31 |
| tests.test_final_precheck::test_dr01_unmeasured_member_keeps_unverified_blocker | passed | 0.31 |
| tests.test_final_precheck::test_previous_plan_is_snapshotted_before_overwrite | passed | 0.02 |
| tests.test_final_precheck::test_bundle_gate_uses_link_check_and_never_passes_untested | passed | 0.30 |
| tests.test_inventory_bundles_structure::test_05_excluded_root_is_opaque | passed | 0.06 |
| tests.test_inventory_bundles_structure::test_05b_excluded_root_moves_intact_and_is_never_copied | passed | 0.02 |
| tests.test_inventory_bundles_structure::test_06_shortcut_into_excluded_not_followed | passed | 0.38 |
| tests.test_inventory_bundles_structure::test_07_pagination_and_transient_retry | passed | 0.86 |
| tests.test_inventory_bundles_structure::test_08_inventory_idempotent | passed | 0.12 |
| tests.test_inventory_bundles_structure::test_14_shapefile_sidecars_one_bundle | passed | 0.02 |
| tests.test_inventory_bundles_structure::test_14b_missing_required_member_is_review | passed | 0.00 |
| tests.test_inventory_bundles_structure::test_15_qgis_project_bundle_and_package_structure | passed | 0.01 |
| tests.test_inventory_bundles_structure::test_16_duplicates_checksum_vs_name_size | passed | 0.00 |
| tests.test_inventory_bundles_structure::test_16b_unverified_duplicates_are_still_copied | passed | 0.01 |
| tests.test_inventory_bundles_structure::test_17_destination_collision_goes_to_review | passed | 0.37 |
| tests.test_inventory_bundles_structure::test_18_30_skeleton_zip | passed | 0.96 |
| tests.test_inventory_bundles_structure::test_30b_generate_skeleton_step_tree_matches | passed | 0.89 |
| tests.test_master_rules_naming::test_01_master_manifest_counts | passed | 0.00 |
| tests.test_master_rules_naming::test_01b_parser_is_deterministic | passed | 0.10 |
| tests.test_master_rules_naming::test_02_catalog_classes_and_schema | passed | 0.00 |
| tests.test_master_rules_naming::test_02b_register_bytes_csv_and_xlsx | passed | 0.02 |
| tests.test_master_rules_naming::test_03_fullwidth_qaqc_preserved | passed | 0.01 |
| tests.test_master_rules_naming::test_04_whole_area_resolution | passed | 0.00 |
| tests.test_master_rules_naming::test_04b_multi_area_and_unresolved | passed | 0.00 |
| tests.test_master_rules_naming::test_04c_approved_adapter_only_changes_area_tokens | passed | 0.00 |
| tests.test_master_rules_naming::test_09_precedence_lower_tier_wins | passed | 0.00 |
| tests.test_master_rules_naming::test_10_conflicting_rules_go_to_review | passed | 0.00 |
| tests.test_master_rules_naming::test_11_unknown_entities_never_invented | passed | 0.01 |
| tests.test_master_rules_naming::test_12_naming_rule_matching | passed | 0.00 |
| tests.test_master_rules_naming::test_13_native_titles_kept | passed | 0.01 |
| tests.test_naming_audit::test_b_standardize_standalone_document | passed | 0.00 |
| tests.test_naming_audit::test_b_never_invents_invalid_calendar_date | passed | 0.00 |
| tests.test_naming_audit::test_c_protected_package_keeps_physical_name | passed | 0.00 |
| tests.test_naming_audit::test_d_name_date_conflicting_with_folder_is_not_corrected | passed | 0.00 |
| tests.test_naming_audit::test_d_unmapped_operator_code | passed | 0.00 |
| tests.test_naming_audit::test_source_revision_strings_are_not_translated | passed | 0.00 |
| tests.test_naming_audit::test_profile_validated_against_format | passed | 0.00 |
| tests.test_naming_audit::test_linked_bundle_member_never_renamed | passed | 0.00 |
| tests.test_naming_audit::test_non_gda_copy_is_out_of_scope_x | passed | 0.00 |
| tests.test_naming_audit::test_pattern_regex_requires_resolved_values | passed | 0.00 |
| tests.test_naming_audit::test_v25_consistency_errors | passed | 0.00 |
| tests.test_naming_audit::test_rename_plan_actions_match_categories | passed | 0.00 |
| tests.test_naming_audit::test_e2e_dr01_duplicates_and_readiness | passed | 0.45 |
| tests.test_project_list::test_pl01_multiple_independent_projects | passed | 0.03 |
| tests.test_project_list::test_pl02_disabled_records_not_processed | passed | 0.01 |
| tests.test_project_list::test_pl03_whole_area | passed | 0.01 |
| tests.test_project_list::test_pl04_multi_area | passed | 0.01 |
| tests.test_project_list::test_pl05_unresolved_scope | passed | 0.00 |
| tests.test_project_list::test_pl06_multiple_campaign_years | passed | 0.03 |
| tests.test_project_list::test_pl07_missing_optional_fields | passed | 0.01 |
| tests.test_project_list::test_pl08_duplicate_urls | passed | 0.01 |
| tests.test_project_list::test_pl09_overlapping_roots | passed | 0.01 |
| tests.test_project_list::test_pl10_invalid_json | passed | 0.01 |
| tests.test_project_list::test_pl11_config_conflicts_never_silently_replaced | passed | 0.00 |
| tests.test_project_list::test_pl12_project_specific_exclusions | passed | 0.01 |
| tests.test_project_list::test_pl13_unicode_mongolian_names | passed | 0.03 |
| tests.test_project_list::test_pl14_config_hash_versioning_and_revalidation | passed | 0.06 |
| tests.test_project_list::test_pl15_batch_isolated_projects | passed | 1.17 |
| tests.test_token_assignments::test_11c_token_assignment_values_and_approval | passed | 0.00 |
| tests.test_token_assignments::test_11d_alias_components | passed | 0.00 |
| tests.test_token_assignments::test_17b_alias_and_name_override_in_plan[PROPOSED] | passed | 0.36 |
| tests.test_token_assignments::test_17b_alias_and_name_override_in_plan[APPROVED] | passed | 0.36 |
| tests.test_token_assignments::test_17c_unportable_name_without_override_needs_review | passed | 0.34 |

## Failures

None.

## Limitations

- Mutation, retry, timeout, resume and rollback behaviour is verified against the mock Drive only; live Drive API semantics (quota, eventual consistency, Shared Drive permission edge cases) are not exercised.
- QGIS/QField project openability is not tested (no QGIS runtime); bundles are verified structurally.
- The connector inventory provides no checksums, so checksum-based duplicate logic is verified with synthetic MD5 values only.
