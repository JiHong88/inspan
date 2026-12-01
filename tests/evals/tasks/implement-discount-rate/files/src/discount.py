"""Member discount for an order."""

MEMBER_RATE_PERCENT = 15
MINIMUM_TOTAL_KRW = 100_000


def discount(total_krw, is_member):
    """Return the discount in KRW: 15% of the total for a member whose order is at least 100,000 KRW."""
    if not is_member or total_krw < MINIMUM_TOTAL_KRW:
        return 0
    return total_krw * MEMBER_RATE_PERCENT // 100
