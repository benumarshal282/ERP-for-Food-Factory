"""The billing desk: approve orders, raise invoices, dispatch, take money."""

from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response

from app.domain import billing, ledger, orders
from app.invoice_pdf import render
from app.web import get_db, only, page

router = APIRouter()
desk = only("admin")


@router.get("/admin")
def queue(request: Request, user=Depends(desk), conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute(
        """
        select i.id, i.invoice_no, i.invoice_date, i.total_paise, c.name as customer,
               exists (select 1 from dispatches d where d.invoice_id = i.id) as dispatched
        from invoices i join customers c on c.id = i.customer_id
        where i.status = 'posted'
        order by i.invoice_date desc, i.seq desc limit 20
        """
    )
    return page(request, "admin.html", user,
                waiting=orders.waiting(cur),
                invoices=cur.fetchall(),
                due=billing.outstanding(cur))


@router.get("/admin/orders/{order_id}")
def verify(request: Request, order_id: int, user=Depends(desk), conn=Depends(get_db)):
    cur = conn.cursor()
    return page(request, "order_verify.html", user,
                order=orders.detail(cur, order_id),
                lines=orders.stock_check(cur, order_id))


@router.post("/admin/orders/{order_id}/approve")
async def approve(request: Request, order_id: int, user=Depends(desk), conn=Depends(get_db)):
    cur = conn.cursor()
    form = await request.form()

    cut_back = {}
    for field, value in form.items():
        if field.startswith("approve-") and value.strip():
            cut_back[int(field.removeprefix("approve-"))] = value

    orders.approve(cur, order_id, user["id"], cut_back)
    invoice_id = billing.create_invoice(cur, order_id, date.today(), user["id"])
    return RedirectResponse(f"/admin/invoices/{invoice_id}", status_code=303)


@router.post("/admin/orders/{order_id}/reject")
def reject(order_id: int, reason: str = Form(), user=Depends(desk), conn=Depends(get_db)):
    orders.reject(conn.cursor(), order_id, user["id"], reason)
    return RedirectResponse("/admin", status_code=303)


@router.get("/admin/invoices/{invoice_id}")
def invoice(request: Request, invoice_id: int, user=Depends(desk), conn=Depends(get_db)):
    cur = conn.cursor()
    head, lines = billing.invoice_for(cur, invoice_id)
    cur.execute(
        "select dispatch_date, vehicle_no from dispatches where invoice_id = %s", (invoice_id,)
    )
    return page(request, "invoice.html", user,
                invoice=head, lines=lines, dispatch=cur.fetchone())


@router.get("/admin/invoices/{invoice_id}/pdf")
def invoice_pdf(invoice_id: int, user=Depends(desk), conn=Depends(get_db)):
    head, lines = billing.invoice_for(conn.cursor(), invoice_id)
    return Response(
        render(head, lines),
        media_type="application/pdf",
        headers={"Content-Disposition":
                 f'inline; filename="{head["invoice_no"].replace("/", "-")}.pdf"'},
    )


@router.post("/admin/invoices/{invoice_id}/dispatch")
def send_out(invoice_id: int, vehicle_no: str = Form(""), user=Depends(desk),
             conn=Depends(get_db)):
    billing.dispatch(conn.cursor(), invoice_id, date.today(), user["id"],
                     vehicle_no or None)
    return RedirectResponse(f"/admin/invoices/{invoice_id}", status_code=303)


@router.get("/admin/payments")
def payments(request: Request, user=Depends(desk), conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("select id, name from customers where is_active order by name")
    return page(request, "payments.html", user,
                customers=cur.fetchall(),
                due=billing.outstanding(cur))


@router.post("/admin/payments")
def take_payment(customer_id: int = Form(), amount: str = Form(), mode: str = Form(),
                 reference: str = Form(""), user=Depends(desk), conn=Depends(get_db)):
    paise = ledger.to_paise(float(amount) * 100)
    billing.record_payment(conn.cursor(), customer_id, paise, date.today(), mode,
                           user["id"], reference or None)
    return RedirectResponse("/admin/payments", status_code=303)
