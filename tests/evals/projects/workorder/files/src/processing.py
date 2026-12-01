"""Processing the items of a work order."""

from src.workorders import IN_PROGRESS, READY, SCHEDULED


def process_item(order, item, user):
    """Mark one item processed. Processing an item of a ready or scheduled order moves the order to in progress."""
    if order['status'] in (READY, SCHEDULED):
        order['status'] = IN_PROGRESS
    item['processed'] = True
    return item
