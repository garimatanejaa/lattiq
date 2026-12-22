from shop.payments import charge_card
from shop.stock import reserve


def place_order(cart, card):
    """Reserve the items, then take payment."""
    reserve(cart)
    total = order_total(cart)
    charge_card(card, total)
    return total


def order_total(cart):
    # prices are kept in paise to avoid rounding errors
    return sum(item.price * item.quantity for item in cart)
