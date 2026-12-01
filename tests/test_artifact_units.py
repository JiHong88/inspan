"""Artifact units: leaves inside a file that narrow where a Node's code is, never design truth.

Units and unit/path-scoped bindings are optional parts of the one Artifact schema; an Artifact
without them never gains them by an unrelated edit. nodePath is a loose pointer: an edit that
removes it is a quality warning, not a validation error.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
import re
from unittest.mock import patch

from jsonschema import Draft202012Validator, FormatChecker

from test_artifact_model import ArtifactCase, binding, create_op
from inspan.report import design_quality
from inspan.report import renderer as report_renderer
from inspan.core.apply_engine import prepare_apply
from inspan.core.query import ModelQuery
from inspan.core.resources import schema_directory
from inspan.report.design_quality import inspect_quality
from inspan.core.model_store import decode_json
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.report.text import TEXT
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal

UNIT = re.compile(r'u_[0-9a-f]{16}')


def unit(temp, name, kind='api', **extra):
    return {'tempId': temp, 'kind': kind, 'name': name, **extra}


def scoped(temp=None, node='n_prd_003', relation='implements', path=None, status='confirmed'):
    value = binding(node, relation, status)
    if temp:
        value['unitId'] = temp
    if path:
        value['nodePath'] = path
    return value


class UnitCase(ArtifactCase):
    def create_units(self, units, bindings, suffix='units', path='src/api.py'):
        op = create_op(path, bindings)
        op['artifact']['units'] = units
        change, meta, result = self.commit_ops([op], suffix)
        return meta['temporaryIds']['tmp:file'], change, result

    def raw(self, aid):
        return (self.project / f'model/artifacts/{aid}.json').read_bytes()


class ArtifactUnitTests(UnitCase):
    def test_units_create_with_core_ids_and_resolved_bindings(self):
        aid, change, result = self.create_units(
            [unit('tmp:create', 'POST /bookings', locator='create_booking'), unit('tmp:list', 'GET /bookings')],
            [scoped('tmp:create', path='/content'), scoped('tmp:list', node='n_feat_012'), binding('n_ux_005')])
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual(artifact['schemaVersion'], '0.0.1')
        ids = [u['id'] for u in artifact['units']]
        self.assertTrue(all(UNIT.fullmatch(i) for i in ids), ids)
        self.assertEqual(artifact['units'][0]['locator'], 'create_booking')
        self.assertEqual([b.get('unitId') for b in artifact['bindings']], [ids[0], ids[1], None])
        self.assertNotIn('tmp:', json.dumps(artifact))
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        operation = next(op for op in change['operations'] if op['entity'] == 'artifact')
        self.assertEqual(operation['data'], artifact)

    def test_unit_ids_are_deterministic_for_one_plan_and_differ_across_plans(self):
        op = create_op('src/api.py', [scoped('tmp:create')])
        op['artifact']['units'] = [unit('tmp:create', 'POST /bookings')]
        first = compile_proposal(self.plan([deepcopy(op)], 'same'), self.project)[0]
        again = compile_proposal(self.plan([deepcopy(op)], 'same'), self.project)[0]
        other = compile_proposal(self.plan([deepcopy(op)], 'other'), self.project)[0]
        pick = lambda change: next(o for o in change['operations'] if o['entity'] == 'artifact')['data']['units'][0]['id']
        self.assertEqual(pick(first), pick(again))
        self.assertNotEqual(pick(first), pick(other))

    def test_artifacts_without_units_stay_without_units_after_an_edit(self):
        aid, _, _ = self.register()
        self.assertEqual(ModelQuery(self.project).get_artifact(aid)['schemaVersion'], '0.0.1')
        before = self.raw(aid)
        self.commit_ops([self.update_op(aid, [{'op': 'add', 'path': '/description', 'value': 'Edited'}])], 'desc')
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual(artifact['schemaVersion'], '0.0.1')
        self.assertNotIn('units', artifact)
        self.assertNotEqual(self.raw(aid), before)

    def test_update_adds_units_and_rollback_restores_the_artifact_without_them(self):
        aid, _, _ = self.register([binding()])
        before = self.raw(aid)
        change, _, _ = self.commit_ops([self.update_op(aid, [
            {'op': 'add', 'path': '/units', 'value': [unit('tmp:create', 'POST /bookings')]},
            {'op': 'add', 'path': '/bindings/-', 'value': scoped('tmp:create', node='n_feat_012')},
        ])], 'add-units')
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual(artifact['schemaVersion'], '0.0.1')
        self.assertEqual(artifact['bindings'][0], binding())
        self.assertEqual(artifact['bindings'][1]['unitId'], artifact['units'][0]['id'])
        self.apply(prepare_rollback(self.project, change['id'], 'Undo unit registration'))
        restored = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual(restored['schemaVersion'], '0.0.1')
        self.assertNotIn('units', restored)
        self.assertEqual({k: v for k, v in restored.items() if k != 'revision'},
                         {k: v for k, v in decode_json(before).items() if k != 'revision'})

    def test_rename_keeps_unit_id_and_id_or_kind_cannot_be_patched(self):
        aid, _, _ = self.create_units([unit('tmp:create', 'POST /bookings')], [scoped('tmp:create')])
        uid = ModelQuery(self.project).get_artifact(aid)['units'][0]['id']
        self.commit_ops([self.update_op(aid, [{'op': 'replace', 'path': '/units/0/name', 'value': 'POST /reservations'}])],
                        'rename')
        renamed = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual((renamed['units'][0]['id'], renamed['units'][0]['name']), (uid, 'POST /reservations'))
        self.assertEqual(renamed['bindings'][0]['unitId'], uid)
        for path, value in (('/units/0/id', 'u_forgedforged00'), ('/units/0/kind', 'component')):
            with self.subTest(path=path), self.assertRaises(CompileError):
                compile_proposal(self.plan([self.update_op(aid, [{'op': 'replace', 'path': path, 'value': value}])],
                                           'forge'), self.project)

    def test_broken_or_ambiguous_unit_references_are_rejected(self):
        cases = {
            'unknown temporary unit': ([unit('tmp:create', 'POST /bookings')], [scoped('tmp:other')]),
            'duplicate temporary unit': ([unit('tmp:create', 'POST /a'), unit('tmp:create', 'POST /b')], [binding()]),
            'unknown Core unit': ([unit('tmp:create', 'POST /a')], [dict(binding(), unitId='u_missingunit00')]),
            'duplicate kind and name': ([unit('tmp:unit_a', 'POST /a'), unit('tmp:unit_b', 'POST /a')], [binding()]),
            'duplicate exact binding': ([unit('tmp:unit_a', 'POST /a')], [scoped('tmp:unit_a'), scoped('tmp:unit_a')]),
        }
        for label, (units, bindings) in cases.items():
            with self.subTest(label):
                op = create_op('src/api.py', bindings)
                op['artifact']['units'] = units
                proposal = self.plan([op], 'bad')
                with self.assertRaises(CompileError):
                    compile_proposal(proposal, self.project)
        op = create_op('src/api.py', [scoped('tmp:missing')])
        op['artifact']['units'] = [unit('tmp:create', 'POST /a')]
        self.assertTrue(any('unknown temporary unit ID' in e for e in validate_proposal(self.plan([op], 'bad'), self.project)))

    def test_removing_a_bound_unit_requires_moving_or_dropping_its_bindings(self):
        aid, _, _ = self.create_units([unit('tmp:unit_a', 'POST /a'), unit('tmp:unit_b', 'POST /b')], [scoped('tmp:unit_a')])
        with self.assertRaises(CompileError):
            compile_proposal(self.plan([self.update_op(aid, [{'op': 'remove', 'path': '/units/0'}])], 'orphan'),
                             self.project)
        moved = ModelQuery(self.project).get_artifact(aid)['units'][1]['id']
        self.commit_ops([self.update_op(aid, [
            {'op': 'replace', 'path': '/bindings/0/unitId', 'value': moved},
            {'op': 'remove', 'path': '/units/0'},
        ])], 'move')
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual([u['name'] for u in artifact['units']], ['POST /b'])
        self.assertEqual(artifact['bindings'][0]['unitId'], moved)

    def test_whole_file_and_unit_bindings_may_coexist_and_unit_changes_are_not_destructive(self):
        aid, _, _ = self.create_units([unit('tmp:unit_a', 'POST /a')], [binding(), scoped('tmp:unit_a')])
        self.assertEqual(len(ModelQuery(self.project).get_artifact(aid)['bindings']), 2)
        change = compile_proposal(self.plan([self.update_op(aid, [
            {'op': 'remove', 'path': '/bindings/1'}, {'op': 'remove', 'path': '/units'}])], 'drop'), self.project)[0]
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])

    def test_plain_and_unit_artifacts_validate_and_another_schema_version_is_invalid(self):
        plain, _, _ = self.register([binding()], path='src/plain.py', suffix='plain')
        unit_aid, _, _ = self.create_units([unit('tmp:unit_a', 'POST /a')], [scoped('tmp:unit_a')], suffix='mixed')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        forged = ModelQuery(self.project).get_artifact(unit_aid)
        forged['schemaVersion'] = '0.7.0'
        self.write(f'model/artifacts/{unit_aid}.json', forged)
        errors = validate_project(self.project, quiet=True)[0]
        self.assertTrue(any(unit_aid in e and "'0.0.1' was expected" in e for e in errors), errors)
        self.assertFalse(any(plain in e for e in errors), 'the untouched Artifact stays valid')

    def test_unresolved_node_path_is_a_quality_warning_not_a_validation_error(self):
        aid, _, _ = self.create_units([unit('tmp:unit_a', 'POST /a')], [scoped('tmp:unit_a', path='/content/noSuchField')])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        report = inspect_quality(self.project)
        rules = {(f['ruleId'], f['targetId']) for f in report['findings']}
        self.assertIn(('artifact.node_path_missing', aid), rules)
        self.assert_report_schema(report)

    def test_overlap_and_broad_file_findings(self):
        aid, _, _ = self.create_units([unit('tmp:unit_a', 'POST /a')], [binding(), scoped('tmp:unit_a')], suffix='overlap')
        broad, _, _ = self.register([binding(n) for n in ('n_arc_008', 'n_dom_002', 'n_feat_012', 'n_prd_003')],
                                    path='src/everything.py', suffix='broad')
        with patch.object(design_quality, 'BROAD_FILE_NODES', 3):
            report = inspect_quality(self.project)
        rules = {(f['ruleId'], f['targetId'], f['severity']) for f in report['findings']}
        self.assertIn(('artifact.binding_overlap', aid, 'warning'), rules)
        self.assertIn(('artifact.broad_file', broad, 'info'), rules)
        self.assertEqual(report['ruleSetVersion'], '0.0.1')
        self.assert_report_schema(report)
        self.assertNotIn('artifact.broad_file', {f['ruleId'] for f in inspect_quality(self.project)['findings']})

    def test_a_node_bound_by_too_many_whole_files_is_told_to_narrow_or_scope_them(self):
        # Three files bound as a whole to one Node by implements (one of them only suggested), a fourth only
        # through a unit, and one bound by verifies: with the cap at 2, implements is over it and verifies is not.
        ops = [create_op(f'src/wide_{at}.py', [binding('n_prd_003', status='suggested' if at == 2 else 'confirmed')], name=f'wide{at}')
               for at in range(3)]
        ops.append(create_op('src/wide_test.py', [binding('n_prd_003', 'verifies')], name='widetest'))
        self.commit_ops(ops, 'wide')
        self.create_units([unit('tmp:unit_w', 'POST /wide')], [scoped('tmp:unit_w')], suffix='wideunit', path='src/wide_api.py')
        with patch.object(design_quality, 'BROAD_NODE_FILES', 2):
            report = inspect_quality(self.project)
            found = [f for f in report['findings'] if f['ruleId'] == 'node.broad_binding']
            self.assertEqual([(f['targetId'], f['severity'], f['entity'], f['nodeIds']) for f in found], [('n_prd_003', 'info', 'node', ['n_prd_003'])])
            self.assertIn('(3 as implements)', found[0]['message'])
            self.assertIn('content.appliesTo', found[0]['suggestion'])
            self.assert_report_schema(report)
            ko = report_renderer._rule_message(found[0], TEXT['ko'], {}, ModelQuery(self.project))
            self.assertEqual(ko, '이 Node에 파일 전체로 묶인 파일이 한 관계에 2개를 넘어(implements 3), 연결이 볼 곳을 좁혀 주지 못합니다.')
        with patch.object(design_quality, 'BROAD_NODE_FILES', 3):
            self.assertNotIn('node.broad_binding', {f['ruleId'] for f in inspect_quality(self.project)['findings']}, 'more than the cap, not as many')
        self.assertNotIn('node.broad_binding', {f['ruleId'] for f in inspect_quality(self.project)['findings']}, '50 by default')
        # A Node whose scope is recorded keeps its bindings as judgements of that scope.
        many = {'follows': {f'a_{at}' for at in range(60)}, 'implements': {'a_x'}}
        self.assertEqual(design_quality.broad_relations({'id': 'n_rule', 'content': {}}, many), [('follows', 60)])
        self.assertEqual(design_quality.broad_relations({'id': 'n_rule', 'content': {'appliesTo': ['src/**']}}, many), [])
        self.assertEqual(design_quality.BROAD_NODE_FILES, 50)

    def assert_report_schema(self, report):
        schema = decode_json((schema_directory() / 'quality-report.schema.json').read_bytes())
        errors = list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(report))
        self.assertEqual(errors, [])


if __name__ == '__main__':
    import unittest
    unittest.main()
