"""Cases exercised by every template PR. Main and manual CI run discovery in full."""

CORE_MODULES = {
    "test_release",
    "test_release_distribution",
    "test_release_identity",
    "test_rust_release",
    "test_security_templates",
    "test_tauri_release",
    "test_tauri_release_monitor",
    "test_tauri_updater",
    "test_tauri_credentials",
    "test_template_policy_workflow",
    "test_ci_runner",
}

# Keep one rejection for Chrome-to-Tauri numbering and run the rest of the
# rejection matrix, along with the broader Copier update cases, in full CI.
FULL_ONLY_CASES = {
    "test_release.ChromeToTauriNumberingTest.test_chrome_to_tauri_rejects_inconsistent_numbering_record",
    "test_release.ChromeToTauriNumberingTest.test_chrome_to_tauri_rejects_disagreeing_original_chrome_sources",
    "test_security_templates.SecurityTemplateTest.test_copier_update_toggle_preserves_project_sources_and_custom_config",
    "test_rust_release.RustReleaseTemplateTest.test_copier_update_adds_targets_and_preserves_product_staging_hook",
}

REPRESENTATIVE_CASES = {
    "test_codeql_templates.CodeQLTemplateTest": (
        "test_codeql_is_opt_in",
        "test_selected_languages_have_independent_secretless_analysis",
    ),
    "test_common_native_workflows.CommonNativeWorkflowTest": (
        "test_generated_native_builder_and_aggregate_verifier",
        "test_packaged_pr_preserves_locked_gates_and_runs_product_check",
    ),
    "test_common_native_workflows.VerifiedPublicationTest": (
        "test_placeholder_recovery_verifies_exact_bytes_before_publish",
        "test_shared_draft_lifecycle_and_immutable_publication",
    ),
    "test_docker_commonization.DockerCommonizationTest": (
        "test_default_docker_quality_keeps_single_job",
        "test_docker_release_smoke_can_run_offline_independently",
        "test_filtered_release_recovers_pending_inputs_after_control_only_push",
    ),
    "test_docker_image_owner.DockerImageOwnerTest": (
        "test_copier_update_adds_public_checksum_validation_and_keeps_project_changes",
        "test_failed_or_partial_completion_never_deletes",
        "test_recovery_checks_exact_commit_plan_and_live_digest_before_recording",
        "test_run_gate_checks_current_attempt_and_required_jobs",
    ),
    "test_docker_project_pipeline.DockerProjectPipelineTest": (
        "test_generated_workflows_and_helpers",
        "test_generated_pipeline_keeps_draft_until_distribution_completes",
        "test_missing_image_and_invalid_digest_fail_closed",
        "test_partial_release_resumes_in_dependency_order",
        "test_project_hook_receives_no_publication_credentials",
        "test_single_and_multi_image_plans_validate",
    ),
    "test_docker_workflow_unification.DockerWorkflowUnificationTest": (
        "test_existing_docker_release_gates_render_without_local_workflow",
        "test_numbered_single_image_keeps_existing_jobs_and_auto_publication",
        "test_unsafe_script_or_context_is_rejected",
    ),
    "test_homebrew_notification.HomebrewNotificationTest": (
        "test_generated_job_has_completion_stability_and_permission_guards",
        "test_recovery_does_not_promote_or_notify_failed_cancelled_or_prereleases",
        "test_successful_notification_sends_one_bounded_request",
    ),
    "test_native_pr.NativePullRequestTemplateTest": (
        "test_native_checks_are_opt_in_without_replacing_the_existing_job",
        "test_rust_target_matrix_and_release_are_consistent",
        "test_tauri_pr_and_release_share_linux_packaging_and_project_checks",
        "test_tauri_quality_workflow_ends_with_one_newline",
    ),
    "test_python_project_options.PythonProjectOptionsTest": (
        "test_render_existing_coverage_and_compatibility_settings",
    ),
    "test_release_templates.ReleaseTemplateTest": (
        "test_actionlint_enforces_queue_contract",
        "test_all_publication_jobs_checkout_numbered_commit",
        "test_all_publication_workflows_reject_non_main_before_preparation",
        "test_chrome_uses_original_event_identity_and_validates_dist",
        "test_docker_release_verifies_after_push_before_publication",
        "test_pr_ci_uses_local_quality_commands_and_read_only_permissions",
        "test_release_classifies_version_and_skips_prerelease_latest",
        "test_representative_publication_projects_are_already_formatted",
        "test_tauri_release_checks_out_verified_numbering_without_shared_caches",
    ),
    "test_template.TemplateTest": (
        "test_copier_update_merges_template_and_project_code_changes",
        "test_docker_build_context_policy_is_generated_only_for_docker",
        "test_generated_python_projects_pass_local_quality_gate",
        "test_generated_workflows_pin_current_github_actions",
        "test_release_workflows_classify_partial_release_states",
        "test_release_workflows_use_stable_copier_author",
        "test_release_workflows_use_tag_as_release_title",
        "test_rerun_timing_uses_the_attempt_start",
        "test_root_npm_dependabot_group_exclusions_preserve_other_rules",
        "test_tauri_build_releases_three_zips_after_main_merge",
        "test_tauri_template_generates_desktop_project",
        "test_tauri_tag_numbering_keeps_the_shared_distribution_workflow",
        "test_template_quality_workflow_is_not_generated",
        "test_workflow_pins_have_one_source_of_truth",
    ),
    "test_template_policy_languages.TemplateLanguagePolicyTests": (
        "test_chrome_to_tauri_migration_at_same_and_new_revisions",
        "test_disabling_chrome_without_selecting_tauri_is_still_rejected",
        "test_verified_rust_cli_migrates_only_to_canonical_tauri_distribution",
    ),
}
