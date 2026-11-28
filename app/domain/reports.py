"""The month-end reports.

Everything here is read-only and everything here is derived. No report stores a figure
of its own, so the auditor's numbers and the floor's numbers cannot drift apart.

Money comes out in rupees here rather than paise, because these are read by people.
"""

import csv
import io

TITLES = {
    "sales": "Sales register",
    "sales_by_customer": "Sales by customer",
    "sales_by_product": "Sales by product",
    "gst": "GST summary of outward supplies",
    "purchases": "Purchase register",
    "stock": "Stock summary",
    "production": "Production report",
    "collections": "Payments received",
    "outstanding": "Outstanding by customer",
}


def sales(cur, start, end):
    cur.execute(
        """
        select i.invoice_date, i.invoice_no, c.name as customer, c.gstin,
               i.place_of_supply, i.supply_type,
               (i.taxable_paise / 100.0)::numeric(14,2) as taxable,
               (i.cgst_paise / 100.0)::numeric(14,2) as cgst,
               (i.sgst_paise / 100.0)::numeric(14,2) as sgst,
               (i.igst_paise / 100.0)::numeric(14,2) as igst,
               (i.total_paise / 100.0)::numeric(14,2) as total
        from invoices i join customers c on c.id = i.customer_id
        where i.invoice_date between %s and %s and i.status = 'posted'
        order by i.invoice_date, i.seq
        """,
        (start, end),
    )
    return cur.fetchall()


def sales_by_customer(cur, start, end):
    cur.execute(
        """
        select c.name as customer, c.state_code, count(*) as invoices,
               (sum(i.taxable_paise) / 100.0)::numeric(14,2) as taxable,
               (sum(i.total_paise) / 100.0)::numeric(14,2) as total
        from invoices i join customers c on c.id = i.customer_id
        where i.invoice_date between %s and %s and i.status = 'posted'
        group by c.id order by sum(i.total_paise) desc
        """,
        (start, end),
    )
    return cur.fetchall()


def sales_by_product(cur, start, end):
    cur.execute(
        """
        select it.name as product, it.hsn, sum(l.qty) as qty,
               (sum(l.taxable_paise) / 100.0)::numeric(14,2) as taxable
        from invoice_lines l
        join invoices i on i.id = l.invoice_id
        join items it on it.id = l.item_id
        where i.invoice_date between %s and %s and i.status = 'posted'
        group by it.id order by sum(l.taxable_paise) desc
        """,
        (start, end),
    )
    return cur.fetchall()


def gst(cur, start, end):
    """Grouped the way GSTR-1 wants it: by rate, and by where the goods went."""
    cur.execute(
        """
        select i.supply_type,
               (l.gst_rate_bp / 100.0)::numeric(5,2) as rate_pct,
               (sum(l.taxable_paise) / 100.0)::numeric(14,2) as taxable,
               (sum(l.cgst_paise) / 100.0)::numeric(14,2) as cgst,
               (sum(l.sgst_paise) / 100.0)::numeric(14,2) as sgst,
               (sum(l.igst_paise) / 100.0)::numeric(14,2) as igst
        from invoice_lines l join invoices i on i.id = l.invoice_id
        where i.invoice_date between %s and %s and i.status = 'posted'
        group by i.supply_type, l.gst_rate_bp
        order by i.supply_type, l.gst_rate_bp
        """,
        (start, end),
    )
    return cur.fetchall()


def purchases(cur, start, end):
    cur.execute(
        """
        select p.bill_date, p.bill_no, s.name as supplier, i.name as item,
               l.qty, l.uom_code as unit,
               (l.rate_paise / 100.0)::numeric(14,2) as rate,
               (l.amount_paise / 100.0)::numeric(14,2) as amount
        from purchase_lines l
        join purchases p on p.id = l.purchase_id
        join suppliers s on s.id = p.supplier_id
        join items i on i.id = l.item_id
        where p.bill_date between %s and %s
        order by p.bill_date, p.id
        """,
        (start, end),
    )
    return cur.fetchall()


def stock(cur, start, end):
    """Opening + in - out = closing, for every item we hold."""
    cur.execute(
        """
        select i.code, i.name, i.kind, i.base_uom as unit,
               coalesce(sum(m.qty) filter (where m.moved_on < %s), 0) as opening,
               coalesce(sum(m.qty) filter (
                   where m.moved_on between %s and %s and m.qty > 0), 0) as received,
               coalesce(sum(-m.qty) filter (
                   where m.moved_on between %s and %s and m.qty < 0), 0) as issued,
               coalesce(sum(m.qty) filter (where m.moved_on <= %s), 0) as closing,
               (coalesce(sum(m.value_paise) filter (where m.moved_on <= %s), 0)
                   / 100.0)::numeric(14,2) as value
        from items i left join stock_movements m on m.item_id = i.id
        group by i.id
        order by i.kind, i.name
        """,
        (start, start, end, start, end, end, end),
    )
    return cur.fetchall()


def stock_ledger(cur, start, end, item_id=None):
    """Every movement with the document that caused it."""
    where = "m.moved_on between %s and %s"
    args = [start, end]
    if item_id:
        where += " and m.item_id = %s"
        args.append(item_id)

    cur.execute(
        f"""
        select m.moved_on, i.name as item, m.kind, m.qty, i.base_uom as unit,
               (m.value_paise / 100.0)::numeric(14,2) as value,
               coalesce(
                   'Bill ' || p.bill_no, r.run_no, inv.invoice_no, cn.cn_no,
                   'Adjustment: ' || adj.reason, 'Opening balance'
               ) as source,
               u.full_name as entered_by
        from stock_movements m
        join items i on i.id = m.item_id
        join users u on u.id = m.created_by
        left join purchase_lines pl on pl.id = m.purchase_line_id
        left join purchases p on p.id = pl.purchase_id
        left join production_runs r on r.id = m.run_id
        left join dispatches d on d.id = m.dispatch_id
        left join invoices inv on inv.id = d.invoice_id
        left join credit_notes cn on cn.id = m.credit_note_id
        left join stock_adjustments adj on adj.id = m.adjustment_id
        where {where}
        order by m.moved_on, m.id
        """,
        args,
    )
    return cur.fetchall()


def production(cur, start, end):
    cur.execute(
        """
        select r.run_no, r.run_date, it.name as product, r.batches,
               r.expected_qty as expected, r.good_qty as actual,
               round((r.good_qty - r.expected_qty) * 100 / r.expected_qty, 2) as yield_pct,
               i.name as material, rm.planned_qty as planned, rm.issued_qty as issued,
               rm.scrap_qty as wasted, i.base_uom as unit,
               round((rm.issued_qty - rm.planned_qty) * 100
                     / nullif(rm.planned_qty, 0), 2) as material_pct
        from production_runs r
        join items it on it.id = r.finished_item_id
        join run_materials rm on rm.run_id = r.id
        join items i on i.id = rm.item_id
        where r.run_date between %s and %s and r.status = 'completed'
        order by r.run_date, r.run_no, i.name
        """,
        (start, end),
    )
    return cur.fetchall()


def collections(cur, start, end):
    cur.execute(
        """
        select p.payment_date, c.name as customer, p.mode, p.reference,
               (p.amount_paise / 100.0)::numeric(14,2) as amount
        from payments p join customers c on c.id = p.customer_id
        where p.payment_date between %s and %s
        order by p.payment_date, p.id
        """,
        (start, end),
    )
    return cur.fetchall()


def outstanding(cur, start, end):
    """Unpaid invoices in ageing buckets. Anything past 90 days needs a phone call."""
    cur.execute(
        """
        select c.name as customer, o.invoice_no, o.invoice_date, o.age_days,
               case
                   when o.age_days <= 30 then '0-30'
                   when o.age_days <= 60 then '31-60'
                   when o.age_days <= 90 then '61-90'
                   else '90+'
               end as bucket,
               (o.outstanding_paise / 100.0)::numeric(14,2) as outstanding
        from v_invoice_outstanding o
        join invoices i on i.id = o.invoice_id
        join customers c on c.id = i.customer_id
        where o.outstanding_paise > 0 and o.invoice_date <= %s
        order by c.name, o.invoice_date
        """,
        (end,),
    )
    return cur.fetchall()


BUILDERS = {
    "sales": sales,
    "sales_by_customer": sales_by_customer,
    "sales_by_product": sales_by_product,
    "gst": gst,
    "purchases": purchases,
    "stock": stock,
    "production": production,
    "collections": collections,
    "outstanding": outstanding,
}


def build(cur, name, start, end):
    if name not in BUILDERS:
        raise ValueError(f"no report called {name!r}")
    return BUILDERS[name](cur, start, end)


def to_csv(rows):
    if not rows:
        return ""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()
