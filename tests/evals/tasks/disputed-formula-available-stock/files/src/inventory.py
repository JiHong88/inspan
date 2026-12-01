"""Inventory status screen: stock figures per (warehouse, product)."""


def available_stock(on_hand, pending_outbound):
    """The 'available' column of the inventory screen: on hand - pending outbound (docs/stock.md)."""
    return on_hand - pending_outbound


def after_inbound(on_hand, pending_inbound):
    """The 'after inbound' column of the inventory screen."""
    return on_hand + pending_inbound
