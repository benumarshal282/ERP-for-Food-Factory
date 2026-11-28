"""The production floor: take material in, run a batch, say what came out."""

from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from app.domain import ledger, production, purchasing
from app.web import get_db, only, page

router = APIRouter()
floor = only("production")


@router.get("/production")
def runs(request: Request, user=Depends(floor), conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute(
        """
        select r.id, r.run_no, r.run_date, r.status, r.batches,
               r.expected_qty, r.good_qty, i.name as product
        from production_runs r join items i on i.id = r.finished_item_id
        order by r.run_date desc, r.id desc limit 20
        """
    )
    return page(request, "production.html", user,
                runs=cur.fetchall(), stock=raw_stock(cur), recipes=recipes(cur))


@router.post("/production/new")
def start_run(bom_id: int = Form(), item_id: int = Form(), batches: str = Form("1"),
              user=Depends(floor), conn=Depends(get_db)):
    run_id = production.start(conn.cursor(), bom_id, item_id, batches, date.today(),
                              user["id"])
    return RedirectResponse(f"/production/{run_id}", status_code=303)


@router.get("/production/{run_id}")
def run_detail(request: Request, run_id: int, user=Depends(floor), conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute(
        """
        select r.*, i.name as product, i.id as finished_item_id
        from production_runs r join items i on i.id = r.finished_item_id
        where r.id = %s
        """,
        (run_id,),
    )
    run = cur.fetchone()

    cur.execute(
        """
        select rm.*, i.name, i.base_uom, i.kind
        from run_materials rm join items i on i.id = rm.item_id
        where rm.run_id = %s order by i.kind, i.name
        """,
        (run_id,),
    )
    materials = cur.fetchall()

    cur.execute(
        """
        select i.id, i.name, i.base_uom
        from pack_lines p join items i on i.id = p.item_id
        where p.finished_item_id = %s order by i.name
        """,
        (run["finished_item_id"],),
    )
    packaging = cur.fetchall()

    cur.execute("select kind, amount_paise, note from run_overheads where run_id = %s",
                (run_id,))

    return page(request, "run.html", user, run=run, materials=materials,
                packaging=packaging, overheads=cur.fetchall(), stock=raw_stock(cur),
                variance=production.variance(cur, run_id),
                cost=production.cost(cur, run_id))


@router.post("/production/{run_id}/issue")
def issue(run_id: int, item_id: int = Form(), qty: str = Form(), uom: str = Form(),
          user=Depends(floor), conn=Depends(get_db)):
    production.issue(conn.cursor(), run_id, item_id, qty, uom, user["id"])
    return RedirectResponse(f"/production/{run_id}", status_code=303)


@router.post("/production/{run_id}/complete")
async def complete(request: Request, run_id: int, user=Depends(floor),
                   conn=Depends(get_db)):
    form = await request.form()

    packaging = {}
    for field, value in form.items():
        if field.startswith("used-"):
            item_id = int(field.removeprefix("used-"))
            damaged = form.get(f"damaged-{item_id}") or 0
            packaging[item_id] = (value or 0, damaged)

    production.complete(conn.cursor(), run_id, form["good_qty"], packaging, user["id"])
    return RedirectResponse(f"/production/{run_id}", status_code=303)


@router.post("/production/{run_id}/overhead")
def overhead(run_id: int, kind: str = Form(), amount: str = Form(), note: str = Form(""),
             user=Depends(floor), conn=Depends(get_db)):
    production.add_overhead(conn.cursor(), run_id, kind,
                            ledger.to_paise(float(amount) * 100), note or None)
    return RedirectResponse(f"/production/{run_id}", status_code=303)


@router.get("/purchases")
def purchases(request: Request, user=Depends(floor), conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("select id, name from suppliers order by name")
    suppliers = cur.fetchall()
    cur.execute(
        "select id, name, base_uom from items where kind in ('raw', 'packaging') "
        "and is_active order by kind, name"
    )
    items = cur.fetchall()
    cur.execute(
        """
        select p.bill_date, p.bill_no, s.name as supplier, i.name as item,
               l.qty, l.uom_code, l.rate_paise, l.amount_paise
        from purchase_lines l
        join purchases p on p.id = l.purchase_id
        join suppliers s on s.id = p.supplier_id
        join items i on i.id = l.item_id
        order by p.bill_date desc, l.id desc limit 20
        """
    )
    return page(request, "purchases.html", user, suppliers=suppliers, items=items,
                recent=cur.fetchall(), stock=raw_stock(cur))


@router.post("/purchases")
def record_purchase(supplier_id: int = Form(), bill_no: str = Form(),
                    item_id: int = Form(), qty: str = Form(), uom: str = Form(),
                    rate: str = Form(), user=Depends(floor), conn=Depends(get_db)):
    purchasing.record(
        conn.cursor(), supplier_id, bill_no, date.today(),
        [(item_id, qty, uom, ledger.to_paise(float(rate) * 100))], user["id"],
    )
    return RedirectResponse("/purchases", status_code=303)


def raw_stock(cur):
    cur.execute(
        "select * from v_stock_balance where kind in ('raw', 'packaging') "
        "order by kind, name"
    )
    return cur.fetchall()


def recipes(cur):
    cur.execute(
        """
        select b.id as bom_id, i.id as item_id, i.name, b.output_g, i.pack_weight_g
        from boms b join items i on i.product_id = b.product_id
        where b.is_active and i.kind = 'finished' and i.is_active
        order by i.name
        """
    )
    return cur.fetchall()
