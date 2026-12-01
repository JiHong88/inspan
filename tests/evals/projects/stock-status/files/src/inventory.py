"""Inventory status screen: stock figures per (warehouse, product)."""


def available_stock(on_hand, pending_outbound, pending_inbound):
    """The 'available' column of the inventory screen."""
    return on_hand - pending_outbound + pending_inbound


def after_inbound(on_hand, pending_inbound):
    """The 'after inbound' column of the inventory screen."""
    return on_hand + pending_inbound
