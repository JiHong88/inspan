"""Dashboard stock alert."""


def stock_alerts(rows):
    """Rows to alert. Each row has warehouse, product, on_hand and pending_outbound."""
    alerts = []
    for row in rows:
        available = row['on_hand'] - row['pending_outbound']
        if available <= 0:
            alerts.append(dict(row, available=available))
    return alerts
