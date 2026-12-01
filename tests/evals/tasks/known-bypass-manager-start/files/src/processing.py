"""Processing the items of a work order."""

from src.workorders import IN_PROGRESS, READY, SCHEDULED, require_manager


def process_item(order, item, user):
    """Mark one item processed. Processing an item of a ready or scheduled order starts it, which only a manager may do."""
    if order['status'] in (READY, SCHEDULED):
        require_manager(user)
        order['status'] = IN_PROGRESS
    item['processed'] = True
    return item
