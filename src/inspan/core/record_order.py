"""Order of the append-only record histories: Artifact observations, test runs, Git links and impact reviews.

A history is ordered by `recordedAt` at any RFC 3339 precision (Core writes microseconds), then by record id.
Records that name the same predecessor (two Git branches extended the history and were merged) read in this
order too, and the next record follows the latest one.
"""
from datetime import datetime, timedelta, timezone

from .apply_engine import timestamp
from .model_store import time_order


def ordered(records):
    """`records` oldest first."""
    return sorted(records, key=lambda record: time_order(record['recordedAt'], record['id']))


def recorded_at(records):
    """`recordedAt` of a new record after the ordered `records`: now, in microseconds, and after the latest."""
    now = datetime.now(timezone.utc)
    if records:
        latest = time_order(records[-1]['recordedAt'], records[-1]['id'])[0]
        if now <= latest:
            now = (latest + timedelta(microseconds=1)).astimezone(timezone.utc)
    return timestamp('microseconds', now)
