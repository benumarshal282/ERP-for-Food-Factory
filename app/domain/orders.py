"""Orders taken in the field.

The salesman's phone is the only place an order is typed. The admin can cut a line back
before approving it, but nobody re-keys the order.
"""

from decimal import Decimal

from . import ledger


def submit(cur, salesman_id, customer_id, lines, client_ref, ordered_at):
    """lines is [(item_id, qty)]. Prices come from the price list, not the phone.

    client_ref is made on the handset. If a weak network makes it send the same order
    twice we hand back the one we already have instead of writing it again.
    """
    # a salesman can only book orders for the shops on his own list
    cur.execute(
        "select 1 from customers where id = %s and salesman_id = %s and is_active",
        (customer_id, salesman_id),
    )
    if cur.fetchone() is None:
        raise ValueError("that customer is not on your list")

    cur.execute("select id from sales_orders where client_ref = %s", (client_ref,))
    already = cur.fetchone()
    if already:
        return already["id"]

    cur.execute(
        """
        insert into sales_orders (order_no, client_ref, salesman_id, customer_id, ordered_at)
        values (%s, %s, %s, %s, %s)
        returning id
        """,
        (next_order_no(cur), client_ref, salesman_id, customer_id, ordered_at),
    )
    order_id = cur.fetchone()["id"]

    for item_id, qty in lines:
        cur.execute(
            """
            insert into sales_order_lines (order_id, item_id, qty_ordered, rate_paise)
            values (%s, %s, %s, %s)
            """,
            (order_id, item_id, Decimal(str(qty)), price_for(cur, customer_id, item_id)),
        )
    return order_id


def price_for(cur, customer_id, item_id):
    cur.execute(
        "select price_paise from customer_prices where customer_id = %s and item_id = %s",
        (customer_id, item_id),
    )
    special = cur.fetchone()
    if special:
        return special["price_paise"]

    cur.execute("select sale_price_paise from items where id = %s", (item_id,))
    return cur.fetchone()["sale_price_paise"]


def stock_check(cur, order_id):
    """What the admin sees before approving: ordered against what is on the shelf."""
    cur.execute(
        """
        select l.item_id, i.name, l.qty_ordered, l.rate_paise
        from sales_order_lines l join items i on i.id = l.item_id
        where l.order_id = %s
        order by i.name
        """,
        (order_id,),
    )
    rows = cur.fetchall()
    for row in rows:
        row["in_stock"] = ledger.available(cur, row["item_id"])
        row["short_by"] = max(Decimal(0), row["qty_ordered"] - row["in_stock"])
    return rows


def shortages(cur, order_id):
    return [row for row in stock_check(cur, order_id) if row["short_by"] > 0]


def approve(cur, order_id, user_id, quantities=None):
    """quantities is {line_item_id: qty} where the admin has cut a line back."""
    require_status(cur, order_id, "submitted")
    quantities = quantities or {}

    cur.execute(
        "select item_id, qty_ordered from sales_order_lines where order_id = %s", (order_id,)
    )
    for line in cur.fetchall():
        qty = quantities.get(line["item_id"], line["qty_ordered"])
        cur.execute(
            "update sales_order_lines set qty_approved = %s where order_id = %s and item_id = %s",
            (Decimal(str(qty)), order_id, line["item_id"]),
        )

    cur.execute(
        "update sales_orders set status = 'approved', approved_by = %s, approved_at = now() "
        "where id = %s",
        (user_id, order_id),
    )


def reject(cur, order_id, user_id, reason):
    require_status(cur, order_id, "submitted")
    cur.execute(
        "update sales_orders set status = 'rejected', approved_by = %s, approved_at = now(), "
        "reject_reason = %s where id = %s",
        (user_id, reason, order_id),
    )


def require_status(cur, order_id, wanted):
    cur.execute("select status from sales_orders where id = %s", (order_id,))
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"no order {order_id}")
    if row["status"] != wanted:
        raise ValueError(f"order {order_id} is {row['status']}, not {wanted}")
    return row


def for_salesman(cur, salesman_id):
    cur.execute(
        """
        select o.id, o.order_no, o.status, o.ordered_at, c.name as customer,
               coalesce(sum(l.qty_ordered * l.rate_paise), 0) as value_paise
        from sales_orders o
        join customers c on c.id = o.customer_id
        left join sales_order_lines l on l.order_id = o.id
        where o.salesman_id = %s
        group by o.id, c.name
        order by o.ordered_at desc
        """,
        (salesman_id,),
    )
    return cur.fetchall()


def waiting(cur):
    cur.execute(
        """
        select o.id, o.order_no, o.ordered_at, c.name as customer, c.state_code,
               u.full_name as salesman,
               coalesce(sum(l.qty_ordered * l.rate_paise), 0) as value_paise
        from sales_orders o
        join customers c on c.id = o.customer_id
        join users u on u.id = o.salesman_id
        left join sales_order_lines l on l.order_id = o.id
        where o.status = 'submitted'
        group by o.id, c.name, c.state_code, u.full_name
        order by o.ordered_at
        """
    )
    return cur.fetchall()


def customer_totals(cur, salesman_id):
    """What each of this salesman's customers has bought."""
    cur.execute(
        """
        select c.name as customer, c.state_code,
               count(distinct o.id) as orders,
               coalesce(sum(l.qty_ordered * l.rate_paise), 0) as value_paise
        from customers c
        left join sales_orders o on o.customer_id = c.id and o.salesman_id = %s
        left join sales_order_lines l on l.order_id = o.id
        where c.salesman_id = %s
        group by c.id order by c.name
        """,
        (salesman_id, salesman_id),
    )
    return cur.fetchall()


def detail(cur, order_id):
    cur.execute(
        """
        select o.*, c.name as customer, c.state_code, c.gstin, u.full_name as salesman
        from sales_orders o
        join customers c on c.id = o.customer_id
        join users u on u.id = o.salesman_id
        where o.id = %s
        """,
        (order_id,),
    )
    return cur.fetchone()


def next_order_no(cur):
    cur.execute("select count(*) + 1 as n from sales_orders")
    return f"ORD-{cur.fetchone()['n']:04d}"
