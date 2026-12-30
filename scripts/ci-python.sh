#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON:-python3}"
CHECKS_PASSED=0

cd "$ROOT"
export PYTHONHASHSEED=0
export PYTHONDONTWRITEBYTECODE=1
export TZ=UTC

# CI must never inherit credentials that could turn an offline test into a live call.
unset ANTHROPIC_API_KEY CLAUDE_CODE_OAUTH_TOKEN PIPELINE_TOKEN WIKILEAN_AGENT_TOKEN CLOUDFLARE_API_TOKEN \
  WIKILEAN_ARTICLES_R2_ACCESS_KEY_ID WIKILEAN_ARTICLES_R2_SECRET_ACCESS_KEY \
  WIKILEAN_CONTRIB_R2_ACCESS_KEY_ID WIKILEAN_CONTRIB_R2_SECRET_ACCESS_KEY

run_check() {
  local name="$1"
  shift
  printf '\n==> %s\n' "$name"
  printf '    '
  printf '%q ' "$@"
  printf '\n'
  "$@"
  CHECKS_PASSED=$((CHECKS_PASSED + 1))
}

"$PYTHON_BIN" -c 'import sys; assert sys.version_info[:2] == (3, 12), f"Python 3.12 required, found {sys.version.split()[0]}"'

run_check "Every tracked test file runs here or is corpus-only" "$PYTHON_BIN" scripts/check_ci_python_tests.py
run_check "native annotation lifecycle tests" "$PYTHON_BIN" site/test_native_annotations.py
run_check "native annotation consumers" "$PYTHON_BIN" site/test_annotation_consumers.py
run_check "anchor resolution tests" "$PYTHON_BIN" site/test_anchor_resolve.py
run_check "moderation unit tests" "$PYTHON_BIN" site/test_moderate.py
run_check "cross-language parity tests" "$PYTHON_BIN" site/test_parity.py
run_check "Agent sandbox tests (no bypassPermissions, positive tool sets)" "$PYTHON_BIN" site/test_agent_sandbox.py
run_check "Multi-library decl fabric builder tests" "$PYTHON_BIN" site/test_build_library_decls.py
run_check "offline moderation evaluation" "$PYTHON_BIN" site/eval_moderation.py --offline --require-all
run_check "Nightly health summary tests" "$PYTHON_BIN" manage/test_nightly_health.py
run_check "Brain v2 fixture tests" "$PYTHON_BIN" brain/test_v2.py
run_check "Brain storage fixture tests" "$PYTHON_BIN" brain/test_store.py
run_check "Brain serving database build" "$PYTHON_BIN" brain/test_build_serving_db.py
run_check "Brain D1 importer against a local stand-in" "$PYTHON_BIN" site/ops/test_brain_d1_import.py
run_check "Brain harvest fixture tests" "$PYTHON_BIN" brain/test_harvest.py
run_check "Bot triage process-boundary tests" "$PYTHON_BIN" bot/test_triage.py
run_check "Status dashboard health-check tests" "$PYTHON_BIN" manage/test_status.py
run_check "Hugging Face acquisition tests" "$PYTHON_BIN" catalog/test_huggingface_download.py
run_check "Hugging Face immutable source evidence tests" "$PYTHON_BIN" brain/test_huggingface_sources.py
run_check "Wikidata acquisition tests" "$PYTHON_BIN" catalog/test_wikidata_acquisition.py
run_check "Mathlib source metadata tests" "$PYTHON_BIN" catalog/test_mathlib_sources.py
run_check "Mathlib source acquisition evidence tests" "$PYTHON_BIN" brain/test_mathlib_source_evidence.py
run_check "Public Git source acquisition evidence tests" "$PYTHON_BIN" brain/test_public_git_sources.py
run_check "Git harvest source evidence tests" "$PYTHON_BIN" brain/test_git_harvest_sources.py
run_check "External Git source evidence tests" "$PYTHON_BIN" brain/test_external_git_sources.py
run_check "Public file source evidence tests" "$PYTHON_BIN" brain/test_public_file_sources.py
run_check "ProofWiki source normalization tests" "$PYTHON_BIN" brain/test_proofwiki_sources.py
run_check "EOM API source evidence tests" "$PYTHON_BIN" brain/test_eom_sources.py
run_check "EOM source normalization tests" "$PYTHON_BIN" brain/test_eom_normalization.py
run_check "DLMF source evidence tests" "$PYTHON_BIN" brain/test_dlmf_sources.py
run_check "DLMF source normalization tests" "$PYTHON_BIN" brain/test_dlmf_normalization.py
run_check "OEIS source evidence tests" "$PYTHON_BIN" brain/test_oeis_sources.py
run_check "Kerodon source evidence tests" "$PYTHON_BIN" brain/test_kerodon_sources.py
run_check "Kerodon source normalization tests" "$PYTHON_BIN" brain/test_kerodon_normalization.py
run_check "LMFDB read-only source evidence tests" "$PYTHON_BIN" brain/test_lmfdb_sources.py
run_check "LMFDB source normalization tests" "$PYTHON_BIN" brain/test_lmfdb_normalization.py
run_check "PlanetMath source evidence tests" "$PYTHON_BIN" brain/test_planetmath_sources.py
run_check "OpenAlex source evidence tests" "$PYTHON_BIN" brain/test_openalex_sources.py
run_check "OpenAlex source normalization tests" "$PYTHON_BIN" brain/test_openalex_normalization.py
run_check "Concept layer generation tests" "$PYTHON_BIN" catalog/test_build_concept_layer.py
run_check "Derived graph semantic parity tests" "$PYTHON_BIN" catalog/test_derived_graph_adapters.py
run_check "Derived catalog source evidence tests" "$PYTHON_BIN" brain/test_derived_catalog_sources.py
run_check "Derived identifier source evidence tests" "$PYTHON_BIN" brain/test_derived_identifier_sources.py
run_check "Normalized input metadata tests" "$PYTHON_BIN" brain/test_normalized_input_metadata.py
run_check "Immutable Git snapshot tests" "$PYTHON_BIN" brain/test_git_snapshot.py
run_check "Formal Conjectures and Erdos Git harvester tests" "$PYTHON_BIN" brain/test_git_harvesters_fc_erdos.py
run_check "Generic Lean Git harvester tests" "$PYTHON_BIN" brain/test_git_harvester_lean_repo.py
run_check "D1 acquisition snapshot tests" "$PYTHON_BIN" brain/test_acquire_d1_snapshot.py
run_check "D1 immutable source export tests" "$PYTHON_BIN" brain/test_export_d1_sources.py
run_check "Wikidata entity bundle tests" "$PYTHON_BIN" brain/test_acquire_wikidata_entities.py
run_check "Wikidata crossref source evidence tests" "$PYTHON_BIN" brain/test_wikidata_crossref_sources.py
run_check "Shared Wikidata observation tests" "$PYTHON_BIN" brain/test_wikidata_observation.py
run_check "D1 annotation mirror tests" "$PYTHON_BIN" wiki/scripts/test_pull_annotations.py
run_check "Local D1 backup fail-closed tests" "$PYTHON_BIN" wiki/scripts/test_backup_d1.py
run_check "D1-backed public concept export tests" "$PYTHON_BIN" site/test_export_wikidata_rdf.py
run_check "Articles store builder tests" "$PYTHON_BIN" scripts/articles/test_build_store.py
run_check "Articles store uploader tests" "$PYTHON_BIN" scripts/articles/test_upload_store.py
run_check "Contributor bucket uploader: index bundles, content-addressed" "$PYTHON_BIN" scripts/articles/test_upload_contrib.py
run_check "Contributed record set intake tests" "$PYTHON_BIN" scripts/articles/test_verify_submission.py
run_check "Self-service submission client and real loopback intake" "$PYTHON_BIN" scripts/articles/test_submission_transport.py
run_check "Contributor transport: index bundle downloads and the claims client" "$PYTHON_BIN" scripts/articles/test_contrib_transport.py
run_check "Contributed set promoted to reviewable overlay rows" "$PYTHON_BIN" scripts/articles/test_promote_submission.py
run_check "Pipeline Literature Links pin" "$PYTHON_BIN" scripts/pipeline/test_links.py
run_check "Pipeline revision-free key tests" "$PYTHON_BIN" scripts/pipeline/test_keys.py
run_check "Pipeline locate vocabulary parity" "$PYTHON_BIN" scripts/pipeline/test_vocab.py
run_check "Pipeline derived-status parity (rules 1, 2 and 3)" "$PYTHON_BIN" scripts/pipeline/test_status.py
run_check "Pipeline record builder tests" "$PYTHON_BIN" scripts/pipeline/test_records.py
run_check "Pipeline sealed record set read back and re-exported" "$PYTHON_BIN" scripts/pipeline/test_record_sets.py
run_check "Pipeline sealed statement set, written and read back" "$PYTHON_BIN" scripts/pipeline/test_statement_sets.py
run_check "Pipeline tally, challenge semantics and carry-over" "$PYTHON_BIN" scripts/pipeline/test_tally.py
run_check "Pipeline web-html/3 renderer, a use of the site text layer" "$PYTHON_BIN" scripts/pipeline/test_render_web.py
run_check "Pipeline sourceset, the append-only manifest" "$PYTHON_BIN" scripts/pipeline/test_sourceset.py
run_check "Pipeline Wikipedia client, behind --execute, no network" "$PYTHON_BIN" scripts/pipeline/test_wikinet.py
run_check "Pipeline stage-9 prompts render and read the gate" "$PYTHON_BIN" scripts/pipeline/test_prompts.py
run_check "Pipeline declaration index converted from a universe corpus" "$PYTHON_BIN" scripts/pipeline/test_index_from_corpus.py
run_check "Pipeline index bundle: manifest, licences, names-only subset" "$PYTHON_BIN" scripts/pipeline/test_package_index.py
run_check "Pipeline cut, retrieval, locate and challenge plans" "$PYTHON_BIN" scripts/pipeline/test_model_stages.py
run_check "Pipeline locate gate, rules 1 to 10 out of tree" "$PYTHON_BIN" scripts/pipeline/gate/test_gate.py
run_check "Pipeline run, harvest reconciliation and spend watchdog" "$PYTHON_BIN" scripts/pipeline/run/test_run.py
run_check "Pipeline worker contract: the spend CLI, and what a prompt may ask" "$PYTHON_BIN" scripts/pipeline/run/test_worker_contract.py
run_check "Pipeline task runner: a stub worker through gate and harvest" "$PYTHON_BIN" scripts/pipeline/run/test_task_runner.py
run_check "Pipeline contribute transport, claim and sandbox" "$PYTHON_BIN" scripts/pipeline/contribute/test_contribute.py
run_check "Pipeline contribute claims mode (run_package --claims)" "$PYTHON_BIN" scripts/pipeline/contribute/test_claims.py
run_check "Pipeline extraction packages: plan, export check, seal, intake, waves" "$PYTHON_BIN" scripts/pipeline/contribute/test_extract.py
run_check "Pipeline extraction packages: articles cut side by side, stopped and resumed" "$PYTHON_BIN" scripts/pipeline/contribute/test_side_by_side.py
run_check "An extraction round on loopback: claim, cut, seal, intake, release" "$PYTHON_BIN" scripts/articles/test_extract_loopback.py
run_check "Statement sets for the store build: the accepted set of each done package, verified again" "$PYTHON_BIN" scripts/articles/test_collect_statement_sets.py
run_check "Statement sets added to a built store equal a full build" "$PYTHON_BIN" scripts/articles/test_add_to_store.py
run_check "A record set in place of its statement set equals a full build" "$PYTHON_BIN" scripts/articles/test_located.py
run_check "Accepted statement sets published automatically: a few a pass, journaled, undone" "$PYTHON_BIN" scripts/articles/test_auto_publish.py
run_check "Record sets put in place of published statement sets, undone, beside a second publisher" "$PYTHON_BIN" scripts/articles/test_auto_locate.py
run_check "Marked revisions attached to published articles, kept by what comes after, undone" "$PYTHON_BIN" scripts/articles/test_auto_reader.py
run_check "Mac client fixture safety (no client or model)" "$PYTHON_BIN" scripts/pipeline/contribute/test_mac_client_harness.py
run_check "Brain fold finalization tests" "$PYTHON_BIN" brain/test_fold_proposals.py
run_check "Sealed proposal fold adapter tests" "$PYTHON_BIN" brain/test_proposal_fold_adapter.py
run_check "Sealed proposal fold source evidence tests" "$PYTHON_BIN" brain/test_proposal_fold_sources.py
run_check "Brain agent input tests" "$PYTHON_BIN" brain/test_sync_agents.py
run_check "Brain authority contract tests" "$PYTHON_BIN" brain/test_authority_contracts.py
run_check "Brain release selector contract tests" "$PYTHON_BIN" brain/test_release_selector_contracts.py
run_check "Experimental assertion shadow tests" "$PYTHON_BIN" brain/test_assertion_kernel.py
run_check "Brain input acquisition coherence tests" "$PYTHON_BIN" brain/test_inventory_coherence.py
run_check "Brain offline-pack compiler tests" "$PYTHON_BIN" brain/test_compile_offline_pack_v2.py
run_check "Brain sealed pack publication tests" "$PYTHON_BIN" brain/test_pack_publication.py
run_check "Brain offline-pack preflight tests" "$PYTHON_BIN" brain/test_preflight_offline_pack_v2.py
run_check "Standalone source policy review tests" "$PYTHON_BIN" brain/test_source_policy_reviews.py
run_check "Release provenance coverage tests" "$PYTHON_BIN" -m unittest brain.test_provenance_coverage
run_check "Brain execution environment tests" "$PYTHON_BIN" brain/test_execution_environment.py
run_check "Brain verified OCI runtime tests" "$PYTHON_BIN" brain/test_oci_runtime.py
run_check "Brain build context tests" "$PYTHON_BIN" brain/test_build_context.py
run_check "Brain replay preparation tests" "$PYTHON_BIN" brain/test_prepare_replay_v2.py
run_check "Brain base graph context tests" "$PYTHON_BIN" brain/test_base_graph_context.py
run_check "Brain top-level shard publication tests" "$PYTHON_BIN" brain/test_build_shards.py
run_check "Brain cells context tests" "$PYTHON_BIN" brain/test_build_cells_context.py
run_check "Brain frontier context tests" "$PYTHON_BIN" brain/test_build_frontier_context.py
run_check "Legacy same-input halo preparation tests" "$PYTHON_BIN" brain/test_legacy_halo_projection.py
run_check "Legacy verified input preparation tests" "$PYTHON_BIN" brain/test_prepare_legacy_baseline.py
run_check "Native legacy execution driver tests" "$PYTHON_BIN" brain/test_run_legacy_baseline.py
run_check "Legacy SQLite compatibility projection tests" "$PYTHON_BIN" brain/test_legacy_sqlite_projection.py
run_check "Legacy compatibility release assembly tests" "$PYTHON_BIN" brain/test_assemble_legacy_release.py
run_check "Brain cell shard context tests" "$PYTHON_BIN" brain/test_build_cell_shards_context.py
run_check "Brain full-DAG replay tests" "$PYTHON_BIN" brain/test_run_replay_v2.py
run_check "Brain replay sandbox kernel test" "$PYTHON_BIN" -I brain/test_replay_sandbox.py
run_check "Brain release builder tests" "$PYTHON_BIN" brain/test_release_builder.py
run_check "Brain actual replay reproducibility gate tests" "$PYTHON_BIN" brain/test_reproducibility_gate.py
run_check "Brain private replay qualification gate tests" "$PYTHON_BIN" brain/test_private_replay_gate.py
run_check "Brain store metrics tests" "$PYTHON_BIN" brain/test_store_metrics.py
run_check "Brain semantic diff tests" "$PYTHON_BIN" brain/test_semantic_diff.py
run_check "Brain trusted transport tests" "$PYTHON_BIN" site/ops/test_brain_http.py
run_check "Brain release canary tests" "$PYTHON_BIN" site/ops/test_brain_canary.py
run_check "Brain deployment journal tests" "$PYTHON_BIN" site/ops/test_brain_deploy_journal.py
run_check "Brain public asset baseline tests" "$PYTHON_BIN" site/ops/test_brain_public_baseline.py
run_check "Brain exact-release promoter tests" "$PYTHON_BIN" site/ops/test_brain_promote_release.py
run_check "Release-neutral path policy tests" "$PYTHON_BIN" site/ops/test_brain_release_authority.py
run_check "Code-only release policy, record and Brain surface fence tests" "$PYTHON_BIN" site/ops/test_brain_code_only_release.py
run_check "Brain activation CI evidence tests" "$PYTHON_BIN" site/ops/test_brain_activation_ci.py
run_check "Brain activation evidence bundle tests" "$PYTHON_BIN" site/ops/test_brain_activation_bundle.py
run_check "Brain activation evidence integration test" "$PYTHON_BIN" site/ops/test_brain_activation_bundle_integration.py
run_check "Portable nightly launcher tests" "$PYTHON_BIN" site/ops/test_nightly_launchd.py
run_check "Brain nightly shell tests" "$PYTHON_BIN" site/ops/test_brain_nightly.py
run_check "Frontier suitability policy tests" "$PYTHON_BIN" brain/test_frontier_suitability.py
run_check "Frontier generated-page contract" "$PYTHON_BIN" site/test_frontier_page.py
run_check "Bot poller fail-closed tests" "$PYTHON_BIN" bot/test_poll.py
run_check "Bot settle per-tag rule tests" "$PYTHON_BIN" bot/test_settle_gate.py
run_check "Bot state branch tests" "$PYTHON_BIN" bot/test_state_branch.py
run_check "Bot settle trim tests" "$PYTHON_BIN" bot/test_split.py
run_check "Bot tag refresh refuses a truncated list" "$PYTHON_BIN" bot/test_refresh_tagged.py
run_check "Queue publisher keeps the bearer off argv" "$PYTHON_BIN" bot/test_publish_queue.py
run_check "Contributor CLI: token storage and redaction" "$PYTHON_BIN" worker/tests/test_token.py
run_check "Contributor CLI: the model boundary and answer validation" "$PYTHON_BIN" worker/tests/test_model_boundary.py
run_check "Contributor CLI: one round against a loopback site" "$PYTHON_BIN" worker/tests/test_round.py
run_check "Contributor CLI: the locate opt-ins and the read-only commands" "$PYTHON_BIN" worker/tests/test_locate_and_cli.py
run_check "Contributor CLI: wikilean start, its steps and the loopback hand-off" "$PYTHON_BIN" worker/tests/test_start.py
run_check "Contributor CLI: the extract unit, first whenever an extraction package is open" "$PYTHON_BIN" worker/tests/test_extract_unit.py
run_check "Contributor CLI: two commands, start ending in work --loop and work doing what is missing" "$PYTHON_BIN" worker/tests/test_two_commands.py
run_check "WikiLean agent: selection, budgets and resumable loops" "$PYTHON_BIN" worker/tests/test_agent_cli.py
run_check "WikiLean agent: Codex subscription boundary" "$PYTHON_BIN" worker/tests/test_agent_codex.py
run_check "WikiLean agent: Claude and external command boundaries" "$PYTHON_BIN" worker/tests/test_agent_other.py
run_check "WikiLean agent: local Ollama adapter" "$PYTHON_BIN" worker/tests/test_agent_ollama.py
run_check "WikiLean agent: review and tag validation, versioned writes" "$PYTHON_BIN" worker/tests/test_agent_links.py
run_check "WikiLean agent: offline extraction through the real gates" "$PYTHON_BIN" worker/tests/test_agent_extraction.py
run_check "WikiLean agent: provider-independent account setup" "$PYTHON_BIN" worker/tests/test_agent_onboarding.py
run_check "Workflow credential handling and backup Wrangler pin" "$PYTHON_BIN" scripts/test_workflow_credentials.py
run_check "Leaked GitHub token revocation never shows a token" "$PYTHON_BIN" scripts/test_revoke_github_tokens.py
run_check "Tau Ceti plans: text rules" "$PYTHON_BIN" scripts/tauceti_plans/test_parse.py
run_check "Tau Ceti plans: fixture build" "$PYTHON_BIN" scripts/tauceti_plans/test_build.py
run_check "Tau Ceti plans: offline fetch" "$PYTHON_BIN" scripts/tauceti_plans/test_fetch.py
run_check "Tau Ceti plans as Literature Links: fixture conversion" "$PYTHON_BIN" scripts/tauceti_plans_ll/test_build.py
run_check "Articles to Brain: the section 13 rules and the fold's row shapes" "$PYTHON_BIN" scripts/articles_brain/test_build.py
run_check "Articles to Brain: offline fetch and pinning" "$PYTHON_BIN" scripts/articles_brain/test_fetch.py
run_check "Tau Ceti declarations: fixture build" "$PYTHON_BIN" scripts/tauceti_decls/test_build.py
run_check "Mathlib declarations: list reader and fixture build" "$PYTHON_BIN" scripts/mathlib_decls/test_build.py
run_check "riemann-hypothesis declarations: fixture build and local fetch" "$PYTHON_BIN" scripts/rh_decls/test_build.py
run_check "Brain producers: declaration fetch offline" "$PYTHON_BIN" scripts/brain_producers/test_fetch_decls.py
run_check "Brain producers: exports agree on shared pins" "$PYTHON_BIN" scripts/brain_producers/test_check_pins.py
run_check "Brain producers: build is offline and refuses a bad input" "$PYTHON_BIN" scripts/brain_producers/test_build_inputs.py
run_check "Brain plans layer: export checks, plan nodes, held edges and their accounting" "$PYTHON_BIN" brain/test_plans_layer.py
run_check "Brain plan cells: a roadmap cell per roadmap, its bonds, its card, never homeless" "$PYTHON_BIN" brain/test_plan_cells.py
run_check "Brain producers in the nightly: run, stage and check offline" "$PYTHON_BIN" site/ops/test_brain_producers.py
run_check "Brain step 0 measurement harness" "$PYTHON_BIN" scripts/brain_measure/test_brain_measure.py

printf '\nCI Python summary: %s commands passed; all required offline scenarios ran.\n' "$CHECKS_PASSED"
