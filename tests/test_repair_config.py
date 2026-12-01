"""config.json repair (docs/apply-engine.md, config 복구).

Each case copies tests/fixtures/minimal, journals real writes, breaks config.json outside Core and
repairs it through the real check, draft, compile, prepare, approve and apply. Route 1 restores the
last journaled config; route 2 (`replace_config` in a repair Proposal) rewrites it. A config.json repair
is approved under the default preset policy.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)

from test_repair_engine import DOM_PATH, RepairEngineCase, plain_names
from inspan.core.apply_engine import ApplyError, approval_for, prepare_apply
from inspan.core.model_repair import check_repairs
from inspan.core.model_store import byte_hash
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import RepairTargetError, prepare_restore
from inspan.core.validate_proposal import check_proposal

CONFIG = 'config.json'

class ConfigRepairCase(RepairEngineCase):
    def update_config(self, *changes):
        config = self.read(CONFIG)
        return self.propose({'opId': 'op_config', 'action': 'update_config', 'expectedRevision': config['revision'],
                             'changes': list(changes)})

    def journal_config(self):
        """One journaled update_config (the adapter), so route 1 has a last write to restore."""
        result = self.update_config({'op': 'replace', 'path': '/ai/adapter', 'value': 'codex'})
        return result['transactionId'], self.read(CONFIG)

    def rewrite_config(self, proposal, change):
        op = next(op for op in proposal['operations'] if op['action'] == 'replace_config')
        change(op['config'])
        return proposal


class CheckTests(ConfigRepairCase):
    def test_a_broken_journaled_config_has_both_routes(self):
        head, _ = self.journal_config()
        self.truncate(CONFIG)
        result = check_repairs(self.project)
        item = self.record(CONFIG)
        self.assertEqual((item['entity'], item['id'], item['cause'], item['state'], item['headTransactionId']),
                         ('config', 'project', 'invalid_json', 'edited', head))
        self.assertEqual(item['routes'], {'journal': {'available': True, 'transactionId': head},
                                          'proposal': {'available': True}})
        self.assertEqual(plain_names(item['commands']), ['inspan log --entity config --target project',
                                            'inspan repair config.json --out repair.prepared.json',
                                            'inspan repair --draft-out repair.proposal.json config.json'])
        self.assertEqual(result['outOfScope'], [])
        self.assertEqual(plain_names(result['commands']), ['inspan repair --all --out repair.prepared.json',
                                              'inspan repair --draft-out repair.proposal.json --all'])

    def test_an_init_config_has_only_the_rewrite_route(self):
        self.rewrite(CONFIG, lambda d: d.update(extra=True))
        item = self.record(CONFIG)
        self.assertEqual((item['cause'], item['state']), ('schema', 'unrecorded'))
        self.assertEqual(item['routes'], {'journal': {'available': False, 'reason': 'no journaled write'},
                                          'proposal': {'available': True}})
        self.assertEqual(item['commands'], ['inspan repair --draft-out repair.proposal.json config.json'])

    def test_a_rejected_content_policy_is_a_broken_config(self):
        self.rewrite(CONFIG, lambda d: d.update(validation={'contentSchemas': [
            {'layer': 'L2', 'type': 'design_rule', 'schemaId': 'core.unknown', 'version': '0.0.1'}]}))
        item = self.record(CONFIG)
        self.assertEqual((item['cause'], item['errors'][0]['pointer']), ('schema', '/validation'))

    def test_a_valid_config_is_not_listed(self):
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        self.assertEqual(prepare_restore(self.project, [CONFIG])['status'], 'ok')


class RestoreTests(ConfigRepairCase):
    def test_route_1_restores_the_journaled_config_one_revision_up(self):
        head, journaled = self.journal_config()
        self.truncate(CONFIG)
        prepared = prepare_restore(self.project, ['config'])
        op = prepared['changeSet']['operations'][0]
        self.assertEqual(prepared['changeSet']['schemaVersion'], '0.0.1')
        self.assertEqual((op['entity'], op['targetId'], op['path'], op['source'], op['sourceTransactionId']),
                         ('config', 'project', CONFIG, 'journal', head))
        self.assertEqual(prepared['approvalRequirement']['alwaysExplicit'], ['config.repair'])
        self.assertEqual(prepared['repairs'][0]['revision'], {'from': None, 'to': journaled['revision'] + 1})
        with self.assertRaises(ApplyError) as caught:
            approval_for(prepared, dict(self.approval(prepared), approvedVia='non_interactive'))
        self.assertEqual(caught.exception.code, 'APPROVAL_REQUIRED')
        self.apply(prepared)
        self.assertEqual(self.read(CONFIG), dict(journaled, revision=journaled['revision'] + 1))
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

    def test_config_and_a_node_are_repaired_in_one_changeset(self):
        self.journal_config()
        self.truncate(CONFIG)
        self.truncate(DOM_PATH)
        message = self.expect('INVALID_MODEL', prepare_restore, self.project, [CONFIG])
        self.assertIn(DOM_PATH, message)
        prepared = prepare_restore(self.project, all_records=True)
        self.assertEqual(sorted(op['path'] for op in prepared['changeSet']['operations']), [CONFIG, DOM_PATH])
        self.apply(prepared)
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

    def test_an_init_config_cannot_be_restored(self):
        self.truncate(CONFIG)
        with self.assertRaises(RepairTargetError) as caught:
            prepare_restore(self.project, [CONFIG])
        self.assertEqual(caught.exception.targets[0]['problem'], 'no_journal_route')


class RewriteTests(ConfigRepairCase):
    def test_route_2_unchanged_from_the_journal_compiles_to_a_restore(self):
        head, journaled = self.journal_config()
        self.rewrite(CONFIG, lambda d: d.update(extra=True))
        proposal, report = draft_repair_proposal(self.project, [CONFIG])
        self.assertEqual(proposal['schemaVersion'], '0.0.1')
        self.assertEqual(report['targets'][0]['droppedEdits'], [])
        change, _ = compile_proposal(proposal, self.project)
        self.assertEqual((change['operations'][0]['source'], change['operations'][0]['sourceTransactionId']),
                         ('journal', head))

    def test_a_rewrite_sets_the_policy_it_names(self):
        self.journal_config()
        self.truncate(CONFIG)
        proposal, _ = draft_repair_proposal(self.project, [CONFIG])
        relaxed = self.rewrite_config(proposal, lambda c: c['approval'].update(defaultMode='autonomous'))
        self.assertEqual(check_proposal(relaxed, self.project)['errors'], [])
        change, _ = compile_proposal(relaxed, self.project)
        self.assertEqual(change['operations'][0]['source'], 'proposal')
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'balanced')  # the default preset
        self.apply(prepared)
        self.assertEqual(self.read(CONFIG)['approval']['defaultMode'], 'autonomous')

    def test_a_repair_at_another_path_is_refused(self):
        head, journaled = self.journal_config()
        self.truncate(CONFIG)
        data = dict(journaled, revision=journaled['revision'] + 1)
        op = {'id': 'op_repair_001', 'entity': 'config', 'action': 'repair', 'targetId': 'project',
              'path': 'model/nodes/config.json', 'beforeFileHash': byte_hash((self.project / CONFIG).read_bytes()),
              'source': 'proposal', 'replacesTransactionId': head, 'data': data}
        message = self.expect('INVALID_CHANGESET', prepare_apply, self.project, self.changeset(op))
        self.assertIn('config.json', message)

    def test_an_init_config_is_rewritten_with_its_own_policy(self):
        before = self.read(CONFIG)['approval']
        self.rewrite(CONFIG, lambda d: d.update(extra=True))
        proposal, report = draft_repair_proposal(self.project, [CONFIG])
        self.assertEqual(proposal['operations'][0]['config']['approval'], before)
        change, _ = compile_proposal(proposal, self.project)
        self.apply(prepare_apply(self.project, change))
        self.assertEqual(self.read(CONFIG)['approval'], before)
        self.assertNotIn('extra', self.read(CONFIG))

    def test_a_content_policy_migration_is_flagged(self):
        binding = {'layer': 'L2', 'type': 'design_rule', 'schemaId': 'core.description', 'version': '0.0.1'}
        self.update_config({'op': 'add', 'path': '/validation', 'value': {'contentSchemas': [binding]}})
        self.truncate(CONFIG)
        proposal, _ = draft_repair_proposal(self.project, [CONFIG])
        dropped = self.rewrite_config(proposal, lambda c: c.pop('validation'))
        change, _ = compile_proposal(dropped, self.project)
        prepared = prepare_apply(self.project, change)
        self.assertIn('schema_migration', prepared['approvalRequirement']['riskFlags'])


class OrderTests(ConfigRepairCase):
    def test_an_update_over_an_outside_config_edit_is_the_head(self):
        """The last config.json write is the head, so a later break restores it."""
        self.journal_config()
        self.rewrite(CONFIG, lambda d: d['project'].update(name='Edited outside Core'))
        result = self.update_config({'op': 'replace', 'path': '/ai/adapter', 'value': 'claude'})
        self.truncate(CONFIG)
        item = self.record(CONFIG)
        self.assertEqual((item['state'], item['headTransactionId']), ('edited', result['transactionId']))
        self.apply(prepare_restore(self.project, [CONFIG]))
        self.assertEqual(self.read(CONFIG)['project']['name'], 'Edited outside Core')


if __name__ == '__main__':
    import unittest
    unittest.main()
