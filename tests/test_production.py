"""The production half of the section 5 benchmark.

Steps 1 to 3 and step 8: buy flour, run a batch, close it with what actually came out,
then book the overheads and see what a packet cost.
"""

from decimal import Decimal

import pytest

from app.domain import ledger, production, purchasing


@pytest.fixture
def run(cur, seeded):
    """Steps 1 and 2: the flour purchase and the material issued to an open run."""
    ids = seeded
    purchasing.record(
        cur, ids["Trichy Flour Mills"], "TFM/114", "2026-04-02",
        [(ids["FLOUR"], 60, "kg", 4_500)], ids["kumar"],
    )

    run_id = production.start(cur, ids["bom"], ids["MUR200"], 1, "2026-04-02", ids["kumar"])
    production.issue(cur, run_id, ids["FLOUR"], 40, "kg", ids["kumar"])
    production.issue(cur, run_id, ids["OIL"], "10.5", "l", ids["kumar"])
    production.issue(cur, run_id, ids["SPICE"], "1.2", "kg", ids["kumar"])
    return run_id


def test_expected_output_comes_from_the_recipe(cur, seeded, run):
    cur.execute("select expected_qty from production_runs where id = %s", (run,))
    assert cur.fetchone()["expected_qty"] == Decimal("200")


def test_a_bigger_pack_shares_the_same_recipe(cur, seeded):
    """The interview question: add a 500 g pack without touching the BOM."""
    ids = seeded
    cur.execute(
        """
        insert into items (code, name, kind, base_uom, product_id, pack_weight_g,
                           hsn, gst_rate_bp, sale_price_paise)
        values ('MUR500', 'Murukku 500 g', 'finished', 'pkt', %s, 500,
                '21069099', 500, 12000)
        returning id
        """,
        (ids["product"],),
    )
    big = cur.fetchone()["id"]
    cur.execute(
        "insert into pack_lines (finished_item_id, item_id, qty_per_pack) values (%s, %s, 1)",
        (big, ids["POUCH200"]),
    )

    run_id = production.start(cur, ids["bom"], big, 1, "2026-04-02", ids["kumar"])
    cur.execute("select expected_qty from production_runs where id = %s", (run_id,))
    assert cur.fetchone()["expected_qty"] == Decimal("80")  # 40 kg of dough / 500 g


def test_closing_the_run_moves_all_the_stock(cur, seeded, run):
    """Step 3, and the closing balances the problem asks us to check."""
    ids = seeded
    production.complete(cur, run, 188,
                        {ids["POUCH200"]: (188, 6), ids["CARTON"]: (9, 0)},
                        ids["kumar"])

    def qty(code):
        return ledger.balance(cur, ids[code])[0]

    assert qty("FLOUR") == Decimal("120000")   # 120 kg
    assert qty("OIL") == Decimal("19500")      # 19.5 L
    assert qty("SPICE") == Decimal("3800")
    assert qty("POUCH200") == Decimal("306")   # 500 - 188 used - 6 damaged
    assert qty("CARTON") == Decimal("21")
    assert qty("MUR200") == Decimal("238")     # 50 opening + 188 made


def test_variance_is_flagged_past_tolerance(cur, seeded, run):
    ids = seeded
    production.complete(cur, run, 188,
                        {ids["POUCH200"]: (188, 6), ids["CARTON"]: (9, 0)},
                        ids["kumar"])

    rows = {r["name"]: r for r in production.variance(cur, run)}

    assert rows["Murukku 200 g"]["variance_pct"] == Decimal("-6.00")
    assert rows["Murukku 200 g"]["flagged"] is True

    assert rows["Cooking oil"]["variance_pct"] == Decimal("5.00")
    assert rows["Cooking oil"]["flagged"] is True

    assert rows["Flour"]["variance_pct"] == Decimal("0.00")
    assert rows["Flour"]["flagged"] is False

    # exactly 3% under, which is the tolerance and not past it
    assert rows["200 g pouch"]["variance_pct"] == Decimal("-3.00")
    assert rows["200 g pouch"]["flagged"] is False


def test_cost_per_packet(cur, seeded, run):
    """Step 8. Material at weighted average, plus Rs 1200 labour and Rs 600 gas."""
    ids = seeded
    production.complete(cur, run, 188,
                        {ids["POUCH200"]: (188, 6), ids["CARTON"]: (9, 0)},
                        ids["kumar"])
    production.add_overhead(cur, run, "labour", 120_000)
    production.add_overhead(cur, run, "gas", 60_000)

    c = production.cost(cur, run)
    assert c["material_paise"] == 405_500   # Rs 4055.00
    assert c["overhead_paise"] == 180_000
    assert c["per_packet_paise"] == 3_114   # Rs 31.14


def test_cannot_issue_more_than_there_is(cur, seeded):
    ids = seeded
    run_id = production.start(cur, ids["bom"], ids["MUR200"], 1, "2026-04-02", ids["kumar"])
    with pytest.raises(ValueError, match="not enough stock"):
        production.issue(cur, run_id, ids["SPICE"], 50, "kg", ids["kumar"])


def test_a_closed_run_stays_closed(cur, seeded, run):
    ids = seeded
    production.complete(cur, run, 188, {ids["POUCH200"]: (188, 6)}, ids["kumar"])
    with pytest.raises(ValueError, match="completed"):
        production.complete(cur, run, 10, {}, ids["kumar"])


def test_the_run_leaves_a_trail_back_to_itself(cur, seeded, run):
    """Every movement the run made has to name the run."""
    ids = seeded
    production.complete(cur, run, 188, {ids["POUCH200"]: (188, 6)}, ids["kumar"])

    cur.execute(
        "select count(*) as n from stock_movements "
        "where run_id = %s and kind in ('ISSUE', 'SCRAP', 'PRODUCE')",
        (run,),
    )
    assert cur.fetchone()["n"] == 6  # 3 raw issues, pouches issued, pouches scrapped, output
