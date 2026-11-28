"""Tax on a sale.

Where the goods are going decides the tax. Same state as the factory and it splits into
CGST and SGST; another state and the whole thing is IGST. That is the only rule in here,
and it is the one the auditor checks first.
"""

from decimal import Decimal

from .ledger import to_paise


def split(taxable_paise, rate_bp, place_of_supply, home_state):
    """Returns (cgst, sgst, igst) in paise."""
    tax = to_paise(Decimal(taxable_paise) * rate_bp / 10_000)

    if place_of_supply != home_state:
        return 0, 0, tax

    # an odd paise cannot be halved, so CGST takes the floor and SGST the rest
    cgst = tax // 2
    return cgst, tax - cgst, 0


def supply_type(place_of_supply, home_state):
    return "intra" if place_of_supply == home_state else "inter"
