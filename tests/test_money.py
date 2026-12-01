from decimal import Decimal

from app.web import to_paise


def test_rupees_typed_in_a_box_become_whole_paise():
    assert to_paise("4000") == 400_000
    assert to_paise("187.50") == 18_750
    assert to_paise("0.07") == 7


def test_a_half_paise_rounds_up_the_same_way_every_time():
    # float("1.005") * 100 is 100.49999999999999, which is why this is Decimal
    assert to_paise("1.005") == 101


def test_the_edit_is_logged_against_the_user_who_made_it(cur, seeded):
    """The audit trigger reads app.user_id, which the web layer sets per request."""
    admin = seeded["admin"]
    cur.execute("select set_config('app.user_id', %s, true)", (str(admin),))

    cur.execute(
        "insert into sales_orders (order_no, client_ref, salesman_id, customer_id, ordered_at) "
        "values ('ORD-9', gen_random_uuid(), %s, %s, now()) returning id",
        (seeded["ravi"], seeded["RET-A"]),
    )
    order = cur.fetchone()["id"]
    cur.execute(
        "insert into sales_order_lines (order_id, item_id, qty_ordered, rate_paise) "
        "values (%s, %s, 10, 5000)", (order, seeded["MUR200"]),
    )
    cur.execute(
        "update sales_order_lines set qty_approved = 8 where order_id = %s", (order,)
    )

    cur.execute(
        "select user_id, action from audit_log "
        "where table_name = 'sales_order_lines' order by id"
    )
    rows = cur.fetchall()
    assert [r["action"] for r in rows] == ["INSERT", "UPDATE"]
    assert all(r["user_id"] == admin for r in rows)
