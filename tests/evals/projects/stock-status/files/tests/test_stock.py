import unittest

from src.dashboard import stock_alerts
from src.inventory import after_inbound, available_stock


class StockTest(unittest.TestCase):
    def test_inventory_available(self):
        self.assertEqual(available_stock(10, 4, 3), 9)

    def test_after_inbound(self):
        self.assertEqual(after_inbound(10, 3), 13)

    def test_dashboard_alerts_at_zero(self):
        rows = [{'warehouse': 'W1', 'product': 'P1', 'on_hand': 4, 'pending_outbound': 4}]
        self.assertEqual([r['product'] for r in stock_alerts(rows)], ['P1'])


if __name__ == '__main__':
    unittest.main()
