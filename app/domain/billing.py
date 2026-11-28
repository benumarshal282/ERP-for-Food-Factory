"""Invoices, dispatch and money coming back.

An approved order becomes an invoice, the invoice becomes a dispatch, and the dispatch
is what actually takes stock off the shelf. A posted invoice is never deleted; if it is
wrong it gets a credit note.
"""

from datetime import date
from decimal import Decimal

from . import gst, ledger, orders


def create_invoice(cur, order_id, invoice_date, user_id):
    orders.require_status(cur, order_id, "approved")
    invoice_date = as_date(invoice_date)

    cur.execute(
        """
        select o.customer_id, c.state_code, co.state_code as home
        from sales_orders o
        join customers c on c.id = o.customer_id
        cross join company co
        where o.id = %s
        """,
        (order_id,),
    )
    head = cur.fetchone()
    place = head["state_code"]
    home = head["home"]

    cur.execute(
        """
        select l.item_id, l.qty_approved as qty, l.rate_paise, i.hsn, i.gst_rate_bp
        from sales_order_lines l join items i on i.id = l.item_id
        where l.order_id = %s and l.qty_approved > 0
        order by i.name
        """,
        (order_id,),
    )
    lines = cur.fetchall()
    if not lines:
        raise ValueError("nothing approved on this order")

    for line in lines:
        line["taxable"] = ledger.to_paise(line["qty"] * line["rate_paise"])
        line["cgst"], line["sgst"], line["igst"] = gst.split(
            line["taxable"], line["gst_rate_bp"], place, home
        )

    totals = {key: sum(line[key] for line in lines)
              for key in ("taxable", "cgst", "sgst", "igst")}
    fy = financial_year(invoice_date)
    seq = next_seq(cur, "invoices", fy)

    cur.execute(
        """
        insert into invoices
            (fy, seq, invoice_no, order_id, customer_id, invoice_date, place_of_supply,
             supply_type, taxable_paise, cgst_paise, sgst_paise, igst_paise, total_paise,
             created_by)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        returning id
        """,
        (fy, seq, f"INV/{fy}/{seq:04d}", order_id, head["customer_id"], invoice_date,
         place, gst.supply_type(place, home), totals["taxable"], totals["cgst"],
         totals["sgst"], totals["igst"], sum(totals.values()), user_id),
    )
    invoice_id = cur.fetchone()["id"]

    for line in lines:
        cur.execute(
            """
            insert into invoice_lines
                (invoice_id, item_id, hsn, qty, rate_paise, taxable_paise,
                 gst_rate_bp, cgst_paise, sgst_paise, igst_paise)
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (invoice_id, line["item_id"], line["hsn"], line["qty"], line["rate_paise"],
             line["taxable"], line["gst_rate_bp"], line["cgst"], line["sgst"], line["igst"]),
        )

    cur.execute("update sales_orders set status = 'invoiced' where id = %s", (order_id,))
    return invoice_id


def dispatch(cur, invoice_id, dispatch_date, user_id, vehicle_no=None):
    """The only thing that takes finished goods off the shelf."""
    cur.execute("select status, order_id from invoices where id = %s", (invoice_id,))
    invoice = cur.fetchone()
    if invoice is None:
        raise ValueError(f"no invoice {invoice_id}")
    if invoice["status"] != "posted":
        raise ValueError("this invoice is cancelled")

    cur.execute("select count(*) as n from dispatches where invoice_id = %s", (invoice_id,))
    if cur.fetchone()["n"]:
        raise ValueError("this invoice has already been dispatched")

    cur.execute(
        "insert into dispatches (invoice_id, dispatch_date, vehicle_no, created_by) "
        "values (%s, %s, %s, %s) returning id",
        (invoice_id, as_date(dispatch_date), vehicle_no, user_id),
    )
    dispatch_id = cur.fetchone()["id"]

    cur.execute("select item_id, qty from invoice_lines where invoice_id = %s", (invoice_id,))
    for line in cur.fetchall():
        if ledger.available(cur, line["item_id"]) < line["qty"]:
            raise ValueError(f"not enough stock of item {line['item_id']} to dispatch")
        ledger.post(cur, line["item_id"], "DISPATCH", line["qty"], as_date(dispatch_date),
                    user_id, source_id=dispatch_id)

    cur.execute(
        "update sales_orders set status = 'dispatched' where id = %s", (invoice["order_id"],)
    )
    return dispatch_id


def record_payment(cur, customer_id, amount_paise, payment_date, mode, user_id,
                   reference=None):
    """Money in, settled against the oldest unpaid invoices first."""
    cur.execute(
        "insert into payments (customer_id, payment_date, amount_paise, mode, reference, "
        "created_by) values (%s, %s, %s, %s, %s, %s) returning id",
        (customer_id, as_date(payment_date), amount_paise, mode, reference, user_id),
    )
    payment_id = cur.fetchone()["id"]

    left = amount_paise
    for invoice in outstanding(cur, customer_id):
        if left <= 0:
            break
        part = min(left, invoice["outstanding_paise"])
        cur.execute(
            "insert into payment_allocations (payment_id, invoice_id, amount_paise) "
            "values (%s, %s, %s)",
            (payment_id, invoice["invoice_id"], part),
        )
        left -= part

    return payment_id


def outstanding(cur, customer_id=None):
    where = "where o.outstanding_paise > 0"
    args = []
    if customer_id:
        where += " and i.customer_id = %s"
        args.append(customer_id)

    cur.execute(
        f"""
        select o.invoice_id, o.invoice_no, o.invoice_date, o.outstanding_paise, o.age_days,
               c.name as customer, i.total_paise
        from v_invoice_outstanding o
        join invoices i on i.id = o.invoice_id
        join customers c on c.id = i.customer_id
        {where}
        order by o.invoice_date
        """,
        args,
    )
    return cur.fetchall()


def cancel(cur, invoice_id, reason, user_id, cn_date=None):
    """A posted invoice is reversed, never deleted."""
    cur.execute("select * from invoices where id = %s", (invoice_id,))
    invoice = cur.fetchone()
    if invoice["status"] != "posted":
        raise ValueError("already cancelled")

    cn_date = as_date(cn_date or date.today())
    fy = financial_year(cn_date)
    seq = next_seq(cur, "credit_notes", fy)

    cur.execute(
        """
        insert into credit_notes
            (fy, seq, cn_no, invoice_id, cn_date, reason, taxable_paise,
             cgst_paise, sgst_paise, igst_paise, total_paise, created_by)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        returning id
        """,
        (fy, seq, f"CN/{fy}/{seq:04d}", invoice_id, cn_date, reason,
         invoice["taxable_paise"], invoice["cgst_paise"], invoice["sgst_paise"],
         invoice["igst_paise"], invoice["total_paise"], user_id),
    )
    note_id = cur.fetchone()["id"]

    # goods coming back on to the shelf
    cur.execute("select item_id, qty from invoice_lines where invoice_id = %s", (invoice_id,))
    for line in cur.fetchall():
        cur.execute(
            "select count(*) as n from dispatches where invoice_id = %s", (invoice_id,)
        )
        if cur.fetchone()["n"]:
            ledger.post(cur, line["item_id"], "RETURN", line["qty"], cn_date, user_id,
                        value_paise=ledger.to_paise(ledger.avg_cost(cur, line["item_id"])
                                                    * line["qty"]),
                        source_id=note_id)

    cur.execute("update invoices set status = 'cancelled' where id = %s", (invoice_id,))
    return note_id


def invoice_for(cur, invoice_id):
    """Everything the PDF and the on-screen invoice need."""
    cur.execute(
        """
        select i.*, c.name as customer, c.gstin as customer_gstin, c.address,
               c.state_code as customer_state, co.name as company, co.gstin as company_gstin
        from invoices i
        join customers c on c.id = i.customer_id
        cross join company co
        where i.id = %s
        """,
        (invoice_id,),
    )
    head = cur.fetchone()
    cur.execute(
        """
        select l.*, it.name
        from invoice_lines l join items it on it.id = l.item_id
        where l.invoice_id = %s order by it.name
        """,
        (invoice_id,),
    )
    return head, cur.fetchall()


def financial_year(d):
    """April to March. 2 April 2026 falls in 2026-27."""
    d = as_date(d)
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def next_seq(cur, table, fy):
    cur.execute(f"select coalesce(max(seq), 0) + 1 as n from {table} where fy = %s", (fy,))
    return cur.fetchone()["n"]


def as_date(value):
    return date.fromisoformat(value) if isinstance(value, str) else value
