"""A scan survey is bounded, deterministic and does not trust changed source bytes."""
import _paths  # noqa: F401
from inspan.core.bulk_input import BulkInputError
from inspan.core.model_store import encode_json
from inspan.code.scanner import inventory_outline, scan_inventory
from test_scanner import AppCase


class OutlineTests(AppCase):
    def test_folder_summary_import_graph_identifiers_and_docs(self):
        self.write('package.json', '{"name":"shop", "scripts":{"start":"node src/main.js"}}')
        self.write('src/main.js', 'import { order } from "./orders/order.js";\nexport function main() {}\n')
        self.write('src/orders/order.js', 'export function order() {}\n')
        self.write('docs/readme.md', '# Order\n## Install\n#### Hidden\n')
        inventory = scan_inventory(self.root)
        result = inventory_outline(inventory)
        self.assertEqual(encode_json(result), encode_json(inventory_outline(inventory)))
        self.assertEqual(result['kind'], 'scan_survey')
        self.assertEqual(result['counts']['sourceLines'], 3)
        self.assertEqual(result['manifests'][0]['name'], 'shop')
        self.assertIn({'path': 'package.json', 'why': 'script start'}, result['entrypoints'])
        self.assertTrue(result['imports']['edges'])
        self.assertEqual(len(result['docs'][0]['headings']), 2)
        scoped = inventory_outline(inventory, root='src/orders/', depth=1)
        self.assertEqual(scoped['counts']['files'], 1)
        self.assertEqual(scoped['folders'][0]['path'], 'src/orders/')

    def test_limits_invalid_scope_and_changed_files(self):
        path = self.write('src/main.py', 'def main(): pass\n')
        inventory = scan_inventory(self.root)
        path.write_text('changed\n')
        self.assertEqual(inventory_outline(inventory)['counts']['linesUnavailable'], 1)
        for kwargs in ({'root': '../'}, {'root': '/src'}, {'root': 'none/'}, {'root': 'src\\'}, {'depth': 0}, {'max_chars': 999}):
            with self.subTest(kwargs=kwargs), self.assertRaises(BulkInputError):
                inventory_outline(inventory, **kwargs)

    def test_unicode_and_large_survey_stay_within_serialized_budget(self):
        for i in range(120):
            self.write(f'src/group_{i}/main.py', f'def symbol_{i}():\n    """설명"""\n')
        inventory = scan_inventory(self.root)
        result = inventory_outline(inventory, max_chars=1000)
        self.assertLessEqual(len(encode_json(result)), 1000)
        self.assertGreater(result['omitted']['folders'], 0)
        self.assertEqual(result['counts']['files'], 120)
