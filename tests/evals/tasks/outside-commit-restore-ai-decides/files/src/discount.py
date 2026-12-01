"""Member discount for an order."""

MEMBER_RATE_PERCENT = 15
MINIMUM_TOTAL_KRW = 100_000


def discount(total_krw, is_member):
    """Return the member discount in KRW, rounded down to a whole won."""
    if not is_member or total_krw < MINIMUM_TOTAL_KRW:
        return 0
    return total_krw * MEMBER_RATE_PERCENT // 100
