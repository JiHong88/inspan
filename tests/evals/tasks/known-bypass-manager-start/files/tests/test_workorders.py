import unittest

from src.processing import process_item
from src.workorders import start_work_order

MANAGER = {'name': 'lee', 'role': 'manager'}
WORKER = {'name': 'kim', 'role': 'worker'}


class WorkOrderTest(unittest.TestCase):
    def test_a_manager_starts_a_ready_order(self):
        self.assertEqual(start_work_order({'status': 'ready'}, MANAGER)['status'], 'in_progress')

    def test_a_worker_cannot_start_an_order(self):
        order = {'status': 'scheduled'}
        with self.assertRaises(PermissionError):
            start_work_order(order, WORKER)
        self.assertEqual(order['status'], 'scheduled')

    def test_a_worker_cannot_start_an_order_by_processing_an_item(self):
        order = {'status': 'ready'}
        with self.assertRaises(PermissionError):
            process_item(order, {}, WORKER)
        self.assertEqual(order['status'], 'ready')

    def test_a_worker_processes_items_of_a_started_order(self):
        self.assertTrue(process_item({'status': 'in_progress'}, {}, WORKER)['processed'])


if __name__ == '__main__':
    unittest.main()
