"""Turning what someone typed into the unit we store.

Every item has one base unit - grams, millilitres, pieces or packets - and that is the
only unit the ledger ever sees. People on the floor type kilograms, litres and cartons,
so this is where that gets converted.
"""

from decimal import Decimal


def to_base(cur, item_id, qty, uom):
    """40 kg of flour -> Decimal('40000') grams."""
    cur.execute(
        """
        select i.base_uom, base.dimension as base_dim, entered.dimension as entered_dim
        from items i
        join uoms base on base.code = i.base_uom
        join uoms entered on entered.code = %s
        where i.id = %s
        """,
        (uom, item_id),
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"unknown item {item_id} or unit {uom!r}")

    # stops someone entering flour in litres
    if row["base_dim"] != row["entered_dim"]:
        raise ValueError(f"{row['base_dim']} cannot be measured in {uom!r}")

    if uom == row["base_uom"]:
        return Decimal(str(qty))
    return Decimal(str(qty)) * factor(cur, item_id, uom)


def factor(cur, item_id, uom):
    # a carton holds 20 packets of Murukku 200 g but 8 of a bigger pack, so the
    # item's own conversion wins over the global one
    cur.execute(
        "select factor from item_uoms where item_id = %s and uom_code = %s",
        (item_id, uom),
    )
    row = cur.fetchone()
    if row:
        return row["factor"]

    cur.execute("select factor_to_base from uoms where code = %s", (uom,))
    row = cur.fetchone()
    if row is None or row["factor_to_base"] is None:
        raise ValueError(f"no conversion from {uom!r} for item {item_id}")
    return row["factor_to_base"]
