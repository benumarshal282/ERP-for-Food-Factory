"""Buying raw material and packaging.

A purchase is the only thing that puts a real price into the system. Everything
downstream - what a run costs, what a packet costs - comes from these rates.
"""

from decimal import Decimal

from . import ledger, units


def record(cur, supplier_id, bill_no, bill_date, lines, user_id):
    """lines is [(item_id, qty, uom, rate_paise)], rate per unit as entered."""
    cur.execute(
        "insert into purchases (supplier_id, bill_no, bill_date, created_by) "
        "values (%s, %s, %s, %s) returning id",
        (supplier_id, bill_no, bill_date, user_id),
    )
    purchase_id = cur.fetchone()["id"]

    for item_id, qty, uom, rate_paise in lines:
        qty = Decimal(str(qty))
        qty_base = units.to_base(cur, item_id, qty, uom)
        amount = ledger.to_paise(qty * rate_paise)

        cur.execute(
            """
            insert into purchase_lines
                (purchase_id, item_id, qty, uom_code, qty_base, rate_paise, amount_paise)
            values (%s, %s, %s, %s, %s, %s, %s)
            returning id
            """,
            (purchase_id, item_id, qty, uom, qty_base, rate_paise, amount),
        )
        line_id = cur.fetchone()["id"]

        ledger.post(cur, item_id, "PURCHASE", qty_base, bill_date, user_id,
                    value_paise=amount, source_id=line_id)

    return purchase_id
