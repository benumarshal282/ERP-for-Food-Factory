"""Production runs.

A run is opened against a recipe, material is issued to it, and it is closed with what
actually came out. Opening the run freezes what the recipe says it should take and make,
so changing the recipe next month does not rewrite the variance on runs already done.

The recipe belongs to the product, not to the pack size. A batch makes 40 kg of murukku;
how many packets that is depends on which pack you are filling. That is why a 500 g pack
needs no new recipe.
"""

from decimal import Decimal

from . import ledger, units


def start(cur, bom_id, finished_item_id, batches, run_date, user_id):
    batches = Decimal(str(batches))

    cur.execute(
        """
        select b.output_g, i.pack_weight_g
        from boms b, items i
        where b.id = %s and i.id = %s
        """,
        (bom_id, finished_item_id),
    )
    recipe = cur.fetchone()
    if recipe is None:
        raise ValueError("no such recipe or finished item")
    expected = recipe["output_g"] / recipe["pack_weight_g"] * batches

    cur.execute(
        """
        insert into production_runs
            (run_no, bom_id, finished_item_id, batches, run_date, expected_qty, created_by)
        values (%s, %s, %s, %s, %s, %s, %s)
        returning id
        """,
        (next_run_no(cur), bom_id, finished_item_id, batches, run_date, expected, user_id),
    )
    run_id = cur.fetchone()["id"]

    # the freeze: raw material per batch, packaging per packet we expect to fill
    cur.execute(
        """
        insert into run_materials (run_id, item_id, planned_qty)
        select %s, item_id, qty_base * %s from bom_lines where bom_id = %s
        union all
        select %s, item_id, qty_per_pack * %s from pack_lines where finished_item_id = %s
        """,
        (run_id, batches, bom_id, run_id, expected, finished_item_id),
    )
    return run_id


def issue(cur, run_id, item_id, qty, uom, user_id):
    """Send material to the floor. qty is as the supervisor typed it, e.g. (40, 'kg')."""
    run = open_run(cur, run_id)
    qty_base = units.to_base(cur, item_id, qty, uom)

    if ledger.available(cur, item_id) < qty_base:
        raise ValueError(f"not enough stock of item {item_id} to issue {qty} {uom}")

    ledger.post(cur, item_id, "ISSUE", qty_base, run["run_date"], user_id, source_id=run_id)
    record(cur, run_id, item_id, issued=qty_base)


def complete(cur, run_id, good_qty, packaging, user_id):
    """Close the run.

    packaging is {item_id: (used, damaged)} in base units - for the benchmark that is
    188 good pouches plus 6 damaged, and 9 cartons.
    """
    run = open_run(cur, run_id)
    good_qty = Decimal(str(good_qty))

    for item_id, (used, damaged) in packaging.items():
        used, damaged = Decimal(str(used)), Decimal(str(damaged))
        if used:
            ledger.post(cur, item_id, "ISSUE", used, run["run_date"], user_id, source_id=run_id)
        if damaged:
            ledger.post(cur, item_id, "SCRAP", damaged, run["run_date"], user_id, source_id=run_id)
        record(cur, run_id, item_id, issued=used + damaged, scrapped=damaged)

    # the good packets carry everything the run swallowed, damaged pouches included
    ledger.post(cur, run["finished_item_id"], "PRODUCE", good_qty, run["run_date"],
                user_id, value_paise=consumed(cur, run_id), source_id=run_id)

    cur.execute(
        """
        update production_runs
        set good_qty = %s, status = 'completed', completed_by = %s, completed_at = now()
        where id = %s
        """,
        (good_qty, user_id, run_id),
    )


def variance(cur, run_id):
    """Planned against actual, for each material and for the yield."""
    cur.execute(
        """
        select v.line, v.planned, v.actual, v.variance_pct, v.flagged, i.name, i.base_uom
        from v_run_variance v
        join items i on i.id = v.item_id
        where v.run_id = %s
        order by v.line desc, i.name
        """,
        (run_id,),
    )
    return cur.fetchall()


def add_overhead(cur, run_id, kind, amount_paise, note=None):
    cur.execute(
        "insert into run_overheads (run_id, kind, amount_paise, note) values (%s, %s, %s, %s)",
        (run_id, kind, amount_paise, note),
    )


def cost(cur, run_id):
    """What a packet from this run cost to make.

    Material comes out of the ledger at weighted average. Overheads are whatever was
    booked against the run. Both are divided by the packets that came out good, not by
    the packets we hoped for - the wastage has to land somewhere.
    """
    cur.execute("select good_qty from production_runs where id = %s", (run_id,))
    good_qty = cur.fetchone()["good_qty"]
    if not good_qty:
        return None

    cur.execute(
        "select coalesce(sum(amount_paise), 0) as total from run_overheads where run_id = %s",
        (run_id,),
    )
    overhead = cur.fetchone()["total"]
    material = consumed(cur, run_id)
    total = material + overhead

    return {
        "material_paise": material,
        "overhead_paise": overhead,
        "total_paise": total,
        "good_qty": good_qty,
        "per_packet_paise": ledger.to_paise(Decimal(total) / good_qty),
    }


def consumed(cur, run_id):
    """Paise of material this run has taken, scrap included."""
    cur.execute(
        """
        select -coalesce(sum(value_paise), 0) as spent
        from stock_movements
        where run_id = %s and kind in ('ISSUE', 'SCRAP')
        """,
        (run_id,),
    )
    return cur.fetchone()["spent"]


def open_run(cur, run_id):
    cur.execute(
        "select run_date, finished_item_id, status from production_runs where id = %s",
        (run_id,),
    )
    run = cur.fetchone()
    if run is None:
        raise ValueError(f"no run {run_id}")
    if run["status"] != "open":
        raise ValueError(f"run {run_id} is {run['status']}")
    return run


def record(cur, run_id, item_id, issued=0, scrapped=0):
    """Keep run_materials in step with the ledger. Off-recipe items get planned 0."""
    cur.execute(
        """
        insert into run_materials (run_id, item_id, planned_qty, issued_qty, scrap_qty)
        values (%s, %s, 0, %s, %s)
        on conflict (run_id, item_id) do update
            set issued_qty = run_materials.issued_qty + excluded.issued_qty,
                scrap_qty  = run_materials.scrap_qty + excluded.scrap_qty
        """,
        (run_id, item_id, issued, scrapped),
    )


def next_run_no(cur):
    cur.execute("select count(*) + 1 as n from production_runs")
    return f"RUN-{cur.fetchone()['n']:04d}"
