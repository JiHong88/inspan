"""Batches and the coverage ledger for folder-sized inputs (bulk-input CLI, stages ③/④; docs/bulk-input.md).

The ledger is a working document outside `.inspan`. It records two human-driven facts:
which sections were handed to the host AI together (a batch, later linked to the
Proposal it produced) and which sections will never become design (reference / excluded /
deferred). What the model actually contains is never copied here: `reflected` is computed
on every status call from the applied ChangeSets of the project, because the ChangeSet ID
derives deterministically from the Proposal ID (`proposal_compiler.new_id`). The ledger can
therefore not disagree with the model.

This module is the ledger's one entry point and holds no code of its own; the work lives in
`ledger_core` (validation, revisions, per-section states), `ledger_records` (init, decide, batch, split, link,
withdraw), `ledger_inflight`, `ledger_progress` (status), `ledger_sources` (where, source map), `ledger_drift`
(drift, rebase), `ledger_find` and `ledger_fork` (fork warnings, merge). A test that replaces a function must patch
the module that defines it.
"""
from .ledger_core import (DECISION_STATES, DEFAULT_MAX_CHARS, LIVE_STATUSES, MAX_BATCH_CHARS, STATES, change_state,
                          checked_ledger, counted_units, expected_change_set_id, index_match, nfc, project_changes,
                          project_root_warning, recorded_store, reverted_change_sets, root_warning)
from .ledger_drift import bulk_drift, rebase_ledger
from .ledger_find import FIND_BYTES, FIND_FILES, LEDGER_PLACES, WORKING_NAMES, find_ledger, ledger_places, places_stamp
from .ledger_fork import chain_ledgers, fork_warnings, ledger_family, merge_ledgers
from .ledger_inflight import MAX_INFLIGHT_FILES, inflight_batches, inflight_notes
from .ledger_progress import ledger_status, source_warnings
from .ledger_records import (MAX_RETIRED, brief_parts, decide, decide_many, file_units, ledger_init, link_batch, make_batch,
                             proposal_plan, proposal_questions, proposal_targets, split_batches, withdraw_batch)
from .ledger_sources import (app_path, artifacts_by_path, bulk_where, citation_targets, cited_section, cited_sections,
                             citing_changes, source_map, source_map_markdown)

# The helpers' names from before the split, which GUI modules and tests still read through this module.
_app_path = app_path
_artifacts_by_path = artifacts_by_path
_brief_parts = brief_parts
_change_state = change_state
_changes = project_changes
_checked = checked_ledger
_cited = cited_sections
_cited_section = cited_section
_citing_changes = citing_changes
_source_warnings = source_warnings
_units = counted_units
