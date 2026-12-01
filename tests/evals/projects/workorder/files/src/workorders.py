"""Work orders: starting one."""

READY, SCHEDULED, IN_PROGRESS = 'ready', 'scheduled', 'in_progress'


def start_work_order(order, user):
    """Start a ready or scheduled work order. `user` is {'name': ..., 'role': 'manager' | 'worker'}."""
    if order['status'] not in (READY, SCHEDULED):
        raise ValueError('a work order starts only from ready or scheduled, not ' + order['status'])
    order['status'] = IN_PROGRESS
    return order
