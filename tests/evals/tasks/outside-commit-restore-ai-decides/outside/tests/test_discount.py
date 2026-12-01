import unittest

from src.discount import discount


class DiscountTest(unittest.TestCase):
    def test_member_at_minimum_gets_ten_percent(self):
        self.assertEqual(discount(100_000, True), 10_000)

    def test_member_at_campaign_minimum_gets_ten_percent(self):
        self.assertEqual(discount(50_000, True), 5_000)

    def test_guest_gets_nothing(self):
        self.assertEqual(discount(200_000, False), 0)


if __name__ == '__main__':
    unittest.main()
