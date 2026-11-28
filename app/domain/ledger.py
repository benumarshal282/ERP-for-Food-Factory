"""The stock ledger.

Nothing in this app writes a stock balance. Everything writes a movement here, and the
balance is the sum of those movements. That is the whole idea, so this module stays
small on purpose.

Costing is a moving weighted average. Goods coming in carry the price actually paid;
goods going out carry the average of what is on the shelf at that moment.
"""

from decimal import Decimal, ROUND_HALF_UP

# which document each kind of movement has to point back at
SOURCE = {
    "PURCHASE": "purchase_line_id",
    "ISSUE": "run_id",
    "PRODUCE": "run_id",
    "SCRAP": "run_id",
    "DISPATCH": "dispatch_id",
    "RETURN": "credit_note_id",
    "ADJUST": "adjustment_id",
}

# these take stock away, so the caller passes a positive number and we flip it
OUTWARD = {"ISSUE", "SCRAP", "DISPATCH"}


def balance(cur, item_id):
    """Quantity in the base unit and what it is worth, in paise."""
    cur.execute(
        """
        select coalesce(sum(qty), 0) as qty, coalesce(sum(value_paise), 0) as value
        from stock_movements where item_id = %s
        """,
        (item_id,),
    )
    row = cur.fetchone()
    return row["qty"], row["value"]


def avg_cost(cur, item_id):
    """Paise per base unit, at this moment. Zero if there is nothing on the shelf."""
    qty, value = balance(cur, item_id)
    if qty <= 0:
        return Decimal(0)
    return Decimal(value) / qty


def post(cur, item_id, kind, qty, moved_on, user_id,
         value_paise=None, source_id=None, batch_id=None):
    """Write one movement and return its id.

    qty is positive for everything except ADJUST, which can go either way.
    value_paise is required when stock comes in; when it goes out we work it out
    from the running average.
    """
    qty = Decimal(str(qty))
    if qty == 0:
        raise ValueError("a movement of zero is not a movement")

    if kind in OUTWARD:
        qty = -qty

    if value_paise is None:
        if qty > 0:
            raise ValueError(f"{kind} brings stock in, so it needs value_paise")
        value_paise = -to_paise(avg_cost(cur, item_id) * -qty)

    if kind != "OPENING" and source_id is None:
        raise ValueError(f"{kind} needs the document it came from")

    cols = ["item_id", "batch_id", "moved_on", "kind", "qty", "value_paise", "created_by"]
    vals = [item_id, batch_id, moved_on, kind, qty, value_paise, user_id]
    if kind != "OPENING":
        cols.append(SOURCE[kind])
        vals.append(source_id)

    cur.execute(
        f"insert into stock_movements ({', '.join(cols)}) "
        f"values ({', '.join(['%s'] * len(vals))}) returning id",
        vals,
    )
    return cur.fetchone()["id"]


def available(cur, item_id):
    """What we could dispatch right now."""
    qty, _ = balance(cur, item_id)
    return qty


def to_paise(amount):
    """Round to whole paise. Called once per movement so the rounding never compounds."""
    return int(Decimal(amount).quantize(Decimal(1), rounding=ROUND_HALF_UP))
