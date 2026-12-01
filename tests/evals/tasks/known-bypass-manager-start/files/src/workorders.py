"""Work orders: starting one."""

READY, SCHEDULED, IN_PROGRESS = 'ready', 'scheduled', 'in_progress'


def require_manager(user):
    """Only a manager may start a work order (DOM-001)."""
    if user.get('role') != 'manager':
        raise PermissionError('only a manager may start a work order')


def start_work_order(order, user):
    """Start a ready or scheduled work order. `user` is {'name': ..., 'role': 'manager' | 'worker'}."""
    if order['status'] not in (READY, SCHEDULED):
        raise ValueError('a work order starts only from ready or scheduled, not ' + order['status'])
    require_manager(user)
    order['status'] = IN_PROGRESS
    return order
