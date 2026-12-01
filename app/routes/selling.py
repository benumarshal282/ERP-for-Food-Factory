"""The salesman's three screens: his orders, a new order, and what each customer buys."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse

from app.domain import ledger, orders
from app.web import get_db, only, page

router = APIRouter()
salesman = only("salesman")


@router.get("/orders")
def my_orders(request: Request, user=Depends(salesman), conn=Depends(get_db)):
    cur = conn.cursor()
    return page(request, "orders.html", user,
                orders=orders.for_salesman(cur, user["id"]),
                customers=orders.customer_totals(cur, user["id"]))


@router.get("/orders/new")
def order_form(request: Request, user=Depends(salesman), conn=Depends(get_db)):
    cur = conn.cursor()
    return page(request, "order_new.html", user,
                customers=my_customers(cur, user["id"]),
                products=sellable(cur),
                client_ref=str(uuid4()))


@router.post("/orders/new")
async def place_order(request: Request, user=Depends(salesman), conn=Depends(get_db)):
    cur = conn.cursor()
    form = await request.form()

    lines = []
    for field, value in form.items():
        if field.startswith("qty-") and value.strip():
            try:
                wanted = Decimal(value)
            except InvalidOperation:
                continue
            if wanted > 0:
                lines.append((int(field.removeprefix("qty-")), wanted))

    client_ref = form.get("client_ref") or str(uuid4())

    try:
        customer_id = int(form.get("customer_id", ""))
    except ValueError:
        customer_id = None

    error = None
    if customer_id is None or not lines:
        error = "Pick a customer and at least one product."
    else:
        try:
            orders.submit(cur, user["id"], customer_id, lines, client_ref, datetime.now())
        except ValueError as problem:
            error = f"Could not send the order: {problem}."

    if error:
        return page(request, "order_new.html", user,
                    customers=my_customers(cur, user["id"]),
                    products=sellable(cur),
                    client_ref=client_ref,
                    error=error)
    return RedirectResponse("/orders", status_code=303)


def my_customers(cur, salesman_id):
    cur.execute(
        "select id, name, kind, state_code from customers "
        "where salesman_id = %s and is_active order by name",
        (salesman_id,),
    )
    return cur.fetchall()


def sellable(cur):
    cur.execute(
        "select id, name, sale_price_paise from items "
        "where kind = 'finished' and is_active order by name"
    )
    products = cur.fetchall()
    for product in products:
        product["in_stock"] = ledger.available(cur, product["id"])
    return products
