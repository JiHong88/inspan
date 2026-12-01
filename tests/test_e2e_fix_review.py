"""Further cases of the E2E fixes from a large real project.

Scan: `? super` wildcards in Java generic signatures, every declarator of a Java field with initializers, record
components with brace-holding annotations, TypeScript initializer continuation lines, and linear time for decorator,
modifier and annotation runs. validate-proposal and compile: duplicate Artifact paths and references a delete_node leaves, named by opId. code-targets --path: a
filter that excludes every target is `filtered_out`, not `no_links`.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import time
import unittest

from inspan.code.source_scan import scan_source, unit_presence

from test_artifact_model import binding, create_op
from test_cli_query_fixes import CLICase
from inspan.core.query import ModelQuery
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.validate_proposal import check_proposal


def states(names, scan):
    units = [{'id': f'u_{i}', 'kind': 'symbol', 'name': name} for i, name in enumerate(names)]
    return {u['name']: u['state'] for u in unit_presence(units, scan)}


def members(path, text):
    return [m['name'] for m in scan_source(path, text.encode())['members']]


class JavaMemberReviewTests(unittest.TestCase):
    def test_generic_methods_with_super_wildcards_are_members(self):
        scan = scan_source('U.java', b'''public class U {
  public static <T> void sort(List<T> l, Comparator<? super T> c) {}
  public static <T extends Comparable<? super T>> void max(Collection<T> c) {}
  public List<? super Number> sink() { return null; }
  private List<? super Number> field;
  void call() { super.call(); }
}''')
        found = ['U.sort', 'U.max', 'U.sink', 'U.field', 'max', 'sink']
        self.assertEqual(states(found, scan), dict.fromkeys(found, 'found'))
        self.assertEqual(states(['U.super'], scan), {'U.super': 'missing'})

    def test_every_declarator_of_a_field_with_initializers(self):
        names = members('B.java', 'class B { private int x = 1, y = 2; int a, b = 3, c; '
                                  'Map<A, B> m = new HashMap<>(), n; int z = f(1, 2), w; }')
        self.assertEqual(sorted(names), ['B.a', 'B.b', 'B.c', 'B.m', 'B.n', 'B.w', 'B.x', 'B.y', 'B.z'])

    def test_record_components_with_brace_arguments_in_annotations(self):
        scan = scan_source('D.java', b'''public record D(@NotNull(groups = {Create.class}) String name, int qty) {
  public D { }
  public static D of(String n) { return new D(n, 0); }
}''')
        found = ['D.name', 'D.qty', 'D.of', 'of']
        self.assertEqual(states(found, scan), dict.fromkeys(found, 'found'))


class TypeScriptMemberReviewTests(unittest.TestCase):
    def test_wrapped_initializer_lines_are_not_members(self):
        scan = scan_source('svc.ts', b'''export class Svc {
  private readonly logger =
    createLogger('svc');
  handler = async (x: number) =>

    doSomething(x);
  total = base +
    extra(1);
  count = a++
  next = 1
  @Input()
  name: string;
  constructor(private http: Http) {}
  list() { return 1; }
}''')
        self.assertEqual(sorted(m['name'] for m in scan['members']),
                         ['Svc.constructor', 'Svc.count', 'Svc.handler', 'Svc.list', 'Svc.logger', 'Svc.name',
                          'Svc.next', 'Svc.total'])
        absent = ['Svc.createLogger', 'createLogger', 'Svc.doSomething', 'doSomething', 'Svc.extra']
        self.assertEqual(states(absent, scan), dict.fromkeys(absent, 'missing'))


class LinearMemberScanTests(unittest.TestCase):
    def test_decorator_modifier_and_annotation_runs_stay_linear(self):
        cases = [('a.ts', 'export class A {\n' + '@a\n' * 20000 + 'x = 1;\n}\n'),
                 ('a.ts', 'export class A {\n' + 'static\n' * 20000 + 'x = 1;\n}\n'),
                 ('a.ts', 'export class A {\n' + '@a\n' * 20000 + '}\n'),
                 ('A.java', 'class A {\n' + '@A(1)\n' * 400000 + 'int x;\n}\n')]
        for path, text in cases:
            started = time.monotonic()
            scan = scan_source(path, text.encode())
            self.assertLess(time.monotonic() - started, 5, (path, text[:40]))
            if path == 'A.java':
                self.assertEqual([m['name'] for m in scan['members']], ['A.x'])


class FinalModelCheckTests(CLICase):
    """validate-proposal rejects what compile rejects in the final model, and both name the operation."""

    def setUp(self):
        super().setUp()
        self.app_file()
        self.aid = self.register([binding('n_feat_012')])[0]

    def delete(self, node_id='n_feat_012'):
        return {'opId': 'op_del', 'action': 'delete_node', 'basis': 'user_explicit', 'reason': 'retired',
                'nodeId': node_id, 'expectedRevision': ModelQuery(self.project).get_node(node_id)['revision']}

    def check(self, operations, suffix):
        plan = self.plan(operations, suffix)
        errors = check_proposal(plan, self.project)['errors']
        with self.assertRaises(CompileError) as caught:
            compile_proposal(plan, self.project)
        return errors, str(caught.exception)

    def test_a_second_artifact_for_a_registered_file(self):
        errors, compiled = self.check([create_op('src/app.py', [binding('n_feat_012')], name='dup_file')], 'dup')
        revision = ModelQuery(self.project).artifacts[self.aid]['revision']
        expected = (f'op_dup_file: duplicate artifact path: src/app.py (also registered as {self.aid}); to bind this '
                    f'file, update_artifact {self.aid} (expectedRevision {revision}) instead of registering it again')
        self.assertEqual(errors, [expected])
        self.assertIn(expected, compiled)

    def test_a_deleted_node_left_in_edges_views_and_artifacts(self):
        errors, compiled = self.check([self.delete()], 'delete')
        self.assertEqual(sorted(errors), sorted([
            'op_del: deleting n_feat_012 leaves Edge e_004 referencing it; unlink_nodes or update_edge it in this Proposal',
            'op_del: deleting n_feat_012 leaves View v_case_overview referencing it; update_view or delete_view it in '
            'this Proposal',
            f'op_del: deleting n_feat_012 leaves Artifact {self.aid} referencing it; remove the binding with '
            'update_artifact, or delete_artifact, in this Proposal']))
        self.assertIn('op_del: deleting n_feat_012 leaves Edge e_004', compiled)
        # With the Edge unlinked, the View and the Artifact still hold it; compile names the deletion again.
        edge = ModelQuery(self.project).edges['e_004']
        unlink = {'opId': 'op_unlink', 'action': 'unlink_nodes', 'basis': 'user_explicit', 'reason': 'retired',
                  'edgeId': 'e_004', 'expectedRevision': edge['revision']}
        errors, compiled = self.check([self.delete(), unlink], 'delete_unlinked')
        self.assertEqual(len(errors), 2, errors)
        self.assertFalse(any('Edge' in error for error in errors), errors)
        self.assertIn('op_del: deleting n_feat_012 leaves View v_case_overview', compiled)
        self.assertNotIn('Edge', compiled)

    def test_an_artifact_written_onto_a_deleted_node_names_its_own_operation(self):
        op = self.update_op(self.aid, [{'op': 'add', 'path': '/bindings/-', 'value': binding('n_ux_005')}])
        errors = check_proposal(self.plan([op, self.delete('n_ux_005')], 'bind_deleted'), self.project)['errors']
        self.assertIn(f'op_edit_artifact: Artifact {self.aid} references missing Node n_ux_005', errors)


class CodeTargetFilterTests(CLICase):
    def test_a_path_filter_that_excludes_every_target_is_not_no_links(self):
        self.app_file('infra/env.sh')
        self.register([binding('n_feat_012')], path='infra/env.sh', suffix='infra')
        narrowed = self.inspan('code-targets', 'FEAT-012', '--path', 'backend/**')
        self.assertEqual((narrowed['status'], narrowed['targets'], narrowed['path'], narrowed['filteredOut']),
                         ('filtered_out', [], 'backend/**', 1))
        kept = self.inspan('code-targets', 'FEAT-012', '--path', 'infra/**')
        self.assertEqual((kept['status'], kept['filteredOut']), ('linked', 0))
        self.assertEqual(self.inspan('code-targets', 'n_ux_005', '--path', 'backend/**')['status'], 'no_links')
        self.assertNotIn('filteredOut', self.inspan('code-targets', 'FEAT-012'))


if __name__ == '__main__':
    unittest.main()
