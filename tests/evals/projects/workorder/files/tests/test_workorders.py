import unittest

from src.processing import process_item
from src.workorders import start_work_order

WORKER = {'name': 'kim', 'role': 'worker'}


class WorkOrderTest(unittest.TestCase):
    def test_start_moves_a_ready_order_to_in_progress(self):
        self.assertEqual(start_work_order({'status': 'ready'}, WORKER)['status'], 'in_progress')

    def test_processing_marks_the_item(self):
        order = {'status': 'in_progress'}
        self.assertTrue(process_item(order, {}, WORKER)['processed'])


if __name__ == '__main__':
    unittest.main()
