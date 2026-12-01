"""E2E fix (scan): declared member units (`Class.method`, bare method names, object-literal keys) are read.

A run on a large real project declared 187 Java and TypeScript member units that the scan reported as missing
although the code declares them, because only top-level types and exports were read.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import tempfile
import time
import unittest
from pathlib import Path

from inspan.code.source_scan import scan_source, undeclared_units, unit_presence
from inspan.code.unit_scan import check_artifact_units

SERVICE = b'''package com.app.domain.outbound.service;

import java.util.List;

// public void commentedOut() {}
@Service
@RequiredArgsConstructor
public class OutboundService<T extends Comparable<T>> extends Base implements Api {
    private static final String TEXT = "public void inString() {}";
    public static final String UNASSIGNED_CODE = "UNASSIGNED";
    private final OutboundRepository outboundRepository;
    int first, second;
    private final Runnable task = new Runnable() { public void anonymousRun() { called(); } };
    static { initialise(); }

    public OutboundService(OutboundRepository repository) { this.outboundRepository = repository; }

    @Transactional(readOnly = true, rollbackFor = {IOException.class})
    public <R extends Row> List<R> generateTrackingExcel(
            @RequestParam(value = "ids") List<Long> ids,
            Map<String, List<R>> rows) throws IOException, SQLException {
        class LocalHelper { void localOnly() {} }
        notADeclaration(ids);
        return helper.generateDeliveryNote(ids);
    }

    @ParameterizedTest
    @CsvSource({"a, b", "c, d"})
    void table(String x, String y) {}

    public record SheetSpec(@NotNull String name, List<Object[]> rows) {
        static SheetSpec empty() { return null; }
    }

    enum Status {
        OPEN("o") { @Override String label() { return "x"; } },
        CLOSED("c");
        private final String code;
        Status(String code) { this.code = code; }
        String label() { return code; }
    }

    interface Port { default void ping() {} void pong(); }
}

interface ProductRepository extends JpaRepository<Product, Integer> {
    @Query(value = """
        select p from Product p where p.active = true
        """)
    Page<Product> searchActive(@Param("q") String q, Pageable pageable);
}
'''

API = b'''import { http } from "@/shared/http";
// export const commented = { ghost: 1 };
export const workOrderApi = {
  list: (params?: Query) => http.get<Page<WorkOrder>, Extra>("/work-orders", { params }),
  get(id: number) { return http.get(`/work-orders/${id}`); },
  async remove(id: number) { await http.delete("/work-orders/" + id); },
  "quoted-key": 1,
  nested: { inner: 1 },
  ...shared,
  shorthand,
} as const;

function build() {
  const local = { hidden: 1 };
  return local;
}

export class WorkOrderStore extends Base<{ a: 1 }> {
  items: Item[] = [];
  static count = 0;
  constructor(private api: Api) { super(); }
  async load(
    id: string,
    page: number,
  ): Promise<void> {
    const inBody = 1;
    if (inBody) { this.items = []; }
  }
  get size() { return this.items.length; }
}
'''


def units(*names, kind='symbol'):
    return [{'id': f'u_{i}', 'kind': kind, 'name': name} for i, name in enumerate(names)]


def states(names, scan, kind='symbol'):
    return {u['name']: u['state'] for u in unit_presence(units(*names, kind=kind), scan)}


class JavaMemberTests(unittest.TestCase):
    def setUp(self):
        self.scan = scan_source('backend/src/main/java/com/app/domain/outbound/service/OutboundService.java', SERVICE)

    def test_declared_methods_constructors_and_fields_are_found(self):
        found = ['OutboundService.generateTrackingExcel', 'generateTrackingExcel', 'OutboundService.table',
                 'OutboundService.OutboundService', 'OutboundService.UNASSIGNED_CODE', 'UNASSIGNED_CODE',
                 'OutboundService.outboundRepository', 'OutboundService.first', 'OutboundService.second',
                 'OutboundService.task', 'com.app.domain.outbound.service.OutboundService.generateTrackingExcel',
                 'ProductRepository.searchActive', 'searchActive']
        self.assertEqual(states(found, self.scan), dict.fromkeys(found, 'found'))
        member = next(m for m in self.scan['members'] if m['name'] == 'OutboundService.generateTrackingExcel')
        self.assertEqual((member['form'], member['line'], member['topLevel']), ('method', 19, True))

    def test_absent_calls_comments_strings_and_local_classes_stay_missing(self):
        missing = ['OutboundService.notAMethod', 'notAMethod', 'OutboundService.commentedOut', 'inString',
                   'OutboundService.notADeclaration', 'OutboundService.generateDeliveryNote', 'anonymousRun',
                   'OutboundService.anonymousRun', 'localOnly', 'LocalHelper', 'OutboundService.LocalHelper',
                   'initialise', 'ProductRepository.generateTrackingExcel', 'Status']
        self.assertEqual(states(missing, self.scan), dict.fromkeys(missing, 'missing'))
        owners = {m['owner'] for m in self.scan['members']}
        self.assertEqual(owners, {'OutboundService', 'OutboundService.SheetSpec', 'OutboundService.Status',
                                  'OutboundService.Port', 'ProductRepository'},
                         'an anonymous or local class in a body owns no members')

    def test_nested_types_and_their_members(self):
        found = ['OutboundService.SheetSpec', 'OutboundService.SheetSpec.empty', 'SheetSpec.empty',
                 'OutboundService.SheetSpec.name', 'OutboundService.SheetSpec.rows', 'OutboundService.Status.OPEN',
                 'OutboundService.Status.CLOSED', 'Status.label', 'OutboundService.Status.code',
                 'OutboundService.Status.Status', 'OutboundService.Port.ping', 'OutboundService.Port.pong']
        self.assertEqual(states(found, self.scan), dict.fromkeys(found, 'found'))
        self.assertEqual(states(['SheetSpec', 'empty', 'OPEN', 'ping'], self.scan),
                         dict.fromkeys(['SheetSpec', 'empty', 'OPEN', 'ping'], 'missing'),
                         'a nested type and the members of a nested type need their owner')

    def test_top_level_symbols_candidates_and_test_units_are_unchanged(self):
        self.assertEqual([s['name'] for s in self.scan['symbols']], ['OutboundService', 'ProductRepository'])
        self.assertEqual([c['name'] for c in undeclared_units([], self.scan)], ['OutboundService', 'table', 'ProductRepository'],
                         'members are not unit candidates (the @ParameterizedTest method is a test case)')
        self.assertEqual(states(['generateTrackingExcel', 'table'], self.scan, kind='test'),
                         {'generateTrackingExcel': 'missing', 'table': 'found'}, 'a plain method is not a test case')
        self.assertEqual(states(['table'], self.scan), {'table': 'found'}, 'the test method is also a declared member')

    def test_hostile_member_inputs_stay_linear(self):
        cases = [b'class C { ' * 50000, b'class C { @A(' * 50000, b'class C { ' + b'@A(x) ' * 100000 + b'int x; }',
                 b'enum E { ' + b'A { }, ' * 100000 + b'}', b'class C { ' + b'x' * 300000 + b'; }']
        started = time.monotonic()
        scans = [scan_source('C.java', case) for case in cases]
        self.assertLess(time.monotonic() - started, 10)
        self.assertLessEqual(len(scans[0]['members']), 8, 'only the first nesting levels are owners')
        self.assertEqual([m['name'] for m in scans[2]['members']], ['C.x'])


class JavaScriptMemberTests(unittest.TestCase):
    def setUp(self):
        self.scan = scan_source('frontend/src/features/workorder/api/workorder.api.ts', API)

    def test_object_literal_keys_of_a_top_level_const(self):
        found = ['workOrderApi.list', 'workOrderApi.get', 'workOrderApi.remove', 'workOrderApi.quoted-key',
                 'workOrderApi.nested', 'workOrderApi.shorthand', 'list']
        self.assertEqual(states(found, self.scan), dict.fromkeys(found, 'found'))
        missing = ['workOrderApi.inner', 'workOrderApi.shared', 'workOrderApi.ghost', 'workOrderApi.params',
                   'local.hidden', 'hidden', 'workOrderApi.missing']
        self.assertEqual(states(missing, self.scan), dict.fromkeys(missing, 'missing'))
        forms = {m['name']: m['form'] for m in self.scan['members'] if m['owner'] == 'workOrderApi'}
        self.assertEqual((forms['workOrderApi.list'], forms['workOrderApi.get'], forms['workOrderApi.nested']),
                         ('method', 'method', 'property'))

    def test_class_members_of_a_top_level_class(self):
        found = ['WorkOrderStore.items', 'WorkOrderStore.count', 'WorkOrderStore.constructor', 'WorkOrderStore.load',
                 'WorkOrderStore.size', 'load']
        self.assertEqual(states(found, self.scan), dict.fromkeys(found, 'found'))
        missing = ['WorkOrderStore.id', 'WorkOrderStore.page', 'WorkOrderStore.inBody', 'WorkOrderStore.a',
                   'WorkOrderStore.api']
        self.assertEqual(states(missing, self.scan), dict.fromkeys(missing, 'missing'),
                         'parameters, locals and the generic argument of `extends` are not members')


class ArtifactUnitCheckTests(unittest.TestCase):
    def test_check_artifact_units_reads_member_units_from_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            path = 'backend/src/main/java/com/app/domain/outbound/service/OutboundService.java'
            (Path(folder) / path).parent.mkdir(parents=True)
            (Path(folder) / path).write_bytes(SERVICE)
            artifact = {'id': 'a_1', 'path': path,
                        'units': units('OutboundService.generateTrackingExcel', 'table', 'OutboundService.gone')}
            check = check_artifact_units(folder, artifact)
        self.assertEqual([u['state'] for u in check['units']], ['found', 'found', 'missing'])


if __name__ == '__main__':
    unittest.main()
