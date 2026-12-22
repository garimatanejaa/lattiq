def charge_card(card, amount):
    """Take money from the customer's card through the payment gateway."""
    check_expiry(card)


def check_expiry(card):
    if card.expired:
        raise ValueError("card has expired")


def refund_payment(payment_id):
    """Return money to the customer."""
