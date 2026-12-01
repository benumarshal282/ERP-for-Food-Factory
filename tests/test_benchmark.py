"""Section 5 of the problem statement, start to finish.

The nine steps in order, then the results table. If this file passes, the system does
what the brief asks.
"""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.domain import billing, ledger, orders, production, purchasing, reports

APRIL = ("2026-04-01", "2026-04-30")


@pytest.fixture
def factory(cur, seeded):
    """Steps 1 to 3: the purchase, the run, and what came out of it."""
    ids = seeded

    purchasing.record(
        cur, ids["Trichy Flour Mills"], "TFM/114", "2026-04-02",
        [(ids["FLOUR"], 60, "kg", 4_500)], ids["kumar"],
    )

    run = production.start(cur, ids["bom"], ids["MUR200"], 1, "2026-04-02", ids["kumar"])
    production.issue(cur, run, ids["FLOUR"], 40, "kg", ids["kumar"])
    production.issue(cur, run, ids["OIL"], "10.5", "l", ids["kumar"])
    production.issue(cur, run, ids["SPICE"], "1.2", "kg", ids["kumar"])
    production.complete(cur, run, 188,
                        {ids["POUCH200"]: (188, 6), ids["CARTON"]: (9, 0)},
                        ids["kumar"])

    ids["run"] = run
    return ids


@pytest.fixture
def retailer_a(cur, factory):
    """Steps 4 and 5: Ravi's order for Retailer A, invoiced and dispatched."""
    ids = factory
    order = orders.submit(cur, ids["ravi"], ids["RET-A"], [(ids["MUR200"], 150)],
                          uuid4(), "2026-04-03 10:15")
    orders.approve(cur, order, ids["admin"])
    invoice = billing.create_invoice(cur, order, "2026-04-03", ids["admin"])
    billing.dispatch(cur, invoice, "2026-04-03", ids["admin"], vehicle_no="TN45AB1234")
    return invoice


def test_closing_balances(cur, factory, retailer_a):
    ids = factory

    def qty(code):
        return ledger.balance(cur, ids[code])[0]

    assert qty("FLOUR") == Decimal("120000")   # 120 kg
    assert qty("OIL") == Decimal("19500")      # 19.5 L
    assert qty("POUCH200") == Decimal("306")
    assert qty("MUR200") == Decimal("88")      # 50 + 188 - 150


def test_variance_on_the_run(cur, factory):
    rows = {r["name"]: r for r in production.variance(cur, factory["run"])}
    assert (rows["Murukku 200 g"]["variance_pct"], rows["Murukku 200 g"]["flagged"]) \
        == (Decimal("-6.00"), True)
    assert (rows["Cooking oil"]["variance_pct"], rows["Cooking oil"]["flagged"]) \
        == (Decimal("5.00"), True)


def test_retailer_a_invoice_is_cgst_and_sgst(cur, factory, retailer_a):
    head, lines = billing.invoice_for(cur, retailer_a)

    assert head["supply_type"] == "intra"
    assert head["taxable_paise"] == 750_000   # Rs 7,500.00
    assert head["cgst_paise"] == 18_750       # Rs 187.50
    assert head["sgst_paise"] == 18_750
    assert head["igst_paise"] == 0
    assert head["total_paise"] == 787_500     # Rs 7,875.00
    assert head["invoice_no"] == "INV/2026-27/0001"
    assert lines[0]["hsn"] == "21069099"


def test_payment_leaves_the_right_outstanding(cur, factory, retailer_a):
    """Step 7: Rs 4,000 against an invoice of Rs 7,875."""
    ids = factory
    billing.record_payment(cur, ids["RET-A"], 400_000, "2026-04-10", "upi", ids["admin"])

    due = billing.outstanding(cur, ids["RET-A"])
    assert len(due) == 1
    assert due[0]["outstanding_paise"] == 387_500   # Rs 3,875.00


def test_distributor_b_is_short_and_pays_igst(cur, factory, retailer_a):
    """Step 6: 120 wanted, 88 on the shelf, and Karnataka means IGST."""
    ids = factory
    order = orders.submit(cur, ids["suresh"], ids["DIS-B"], [(ids["MUR200"], 120)],
                          uuid4(), "2026-04-04 09:00")

    short = orders.shortages(cur, order)
    assert len(short) == 1
    assert short[0]["short_by"] == Decimal("32")
    assert short[0]["in_stock"] == Decimal("88")

    # the admin cuts it back to what we have and bills that
    orders.approve(cur, order, ids["admin"], {ids["MUR200"]: 88})
    invoice = billing.create_invoice(cur, order, "2026-04-04", ids["admin"])
    head, _ = billing.invoice_for(cur, invoice)

    assert head["supply_type"] == "inter"
    assert head["cgst_paise"] == 0
    assert head["sgst_paise"] == 0
    assert head["igst_paise"] == 22_000       # 5% of Rs 4,400
    assert head["invoice_no"] == "INV/2026-27/0002"


def test_cost_per_packet(cur, factory):
    """Step 8."""
    ids = factory
    production.add_overhead(cur, ids["run"], "labour", 120_000)
    production.add_overhead(cur, ids["run"], "power", 60_000)

    cost = production.cost(cur, ids["run"])
    assert cost["material_paise"] == 405_500
    assert cost["overhead_paise"] == 180_000
    assert cost["per_packet_paise"] == 3_114   # Rs 31.14 against a Rs 50 price


def test_every_report_builds(cur, factory, retailer_a):
    """Step 9."""
    ids = factory
    billing.record_payment(cur, ids["RET-A"], 400_000, "2026-04-10", "upi", ids["admin"])

    for name in reports.BUILDERS:
        rows = reports.build(cur, name, *APRIL)
        assert rows, f"{name} came back empty"
        assert reports.to_csv(rows).count("\n") == len(rows) + 1


def test_gst_summary_adds_up_to_the_invoices(cur, factory, retailer_a):
    summary = reports.gst(cur, *APRIL)
    register = reports.sales(cur, *APRIL)

    assert sum(r["taxable"] for r in summary) == sum(r["taxable"] for r in register)
    assert sum(r["cgst"] + r["sgst"] + r["igst"] for r in summary) == Decimal("375.00")


def test_stock_summary_reconciles(cur, factory, retailer_a):
    """opening + received - issued = closing, for every single item."""
    for row in reports.stock(cur, *APRIL):
        assert row["opening"] + row["received"] - row["issued"] == row["closing"], row["name"]


def test_the_ledger_explains_every_packet(cur, factory, retailer_a):
    ids = factory
    rows = reports.stock_ledger(cur, *APRIL, item_id=ids["MUR200"])

    assert [r["kind"] for r in rows] == ["OPENING", "PRODUCE", "DISPATCH"]
    assert [r["source"] for r in rows] == ["Opening balance", "RUN-0001", "INV/2026-27/0001"]
    assert sum(r["qty"] for r in rows) == Decimal("88")


def test_a_resent_offline_order_is_not_duplicated(cur, factory):
    """The phone retries on a bad network. It must not create a second order."""
    ids = factory
    ref = uuid4()
    first = orders.submit(cur, ids["ravi"], ids["RET-A"], [(ids["MUR200"], 10)],
                          ref, "2026-04-05 08:00")
    again = orders.submit(cur, ids["ravi"], ids["RET-A"], [(ids["MUR200"], 10)],
                          ref, "2026-04-05 08:00")
    assert first == again


def test_a_salesman_cannot_order_for_another_salesmans_customer(cur, factory):
    """Ravi looks after Retailer A. Distributor B is Suresh's."""
    ids = factory
    with pytest.raises(ValueError, match="not on your list"):
        orders.submit(cur, ids["ravi"], ids["DIS-B"], [(ids["MUR200"], 5)],
                      uuid4(), "2026-04-05 08:00")

    cur.execute("select count(*) as n from sales_orders")
    assert cur.fetchone()["n"] == 0

    # and his own customer still works
    assert orders.submit(cur, ids["ravi"], ids["RET-A"], [(ids["MUR200"], 5)],
                         uuid4(), "2026-04-05 08:00")


def test_a_wrong_invoice_is_credited_not_deleted(cur, factory, retailer_a):
    ids = factory
    billing.cancel(cur, retailer_a, "wrong customer", ids["admin"], "2026-04-06")

    cur.execute("select status from invoices where id = %s", (retailer_a,))
    assert cur.fetchone()["status"] == "cancelled"

    # the 150 packets come back on to the shelf
    assert ledger.balance(cur, ids["MUR200"])[0] == Decimal("238")
