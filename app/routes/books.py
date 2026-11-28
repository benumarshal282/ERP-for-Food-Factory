"""Reports for the accountant, and the owner's one-screen summary."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from app.domain import billing, reports
from app.web import get_db, only, page

router = APIRouter()
books = only("auditor", "owner", "admin")
boss = only("owner", "admin")


def month_so_far():
    today = date.today()
    return today.replace(day=1).isoformat(), today.isoformat()


@router.get("/reports")
def index(request: Request, name: str = "sales", start: str = "", end: str = "",
          user=Depends(books), conn=Depends(get_db)):
    first, last = month_so_far()
    start, end = start or first, end or last

    return page(request, "reports.html", user,
                name=name, start=start, end=end, titles=reports.TITLES,
                rows=reports.build(conn.cursor(), name, start, end))


@router.get("/reports/{name}.csv")
def download(name: str, start: str = "", end: str = "", user=Depends(books),
             conn=Depends(get_db)):
    first, last = month_so_far()
    rows = reports.build(conn.cursor(), name, start or first, end or last)
    return Response(
        reports.to_csv(rows),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{name}-{end or last}.csv"'},
    )


@router.get("/ledger")
def stock_ledger(request: Request, start: str = "", end: str = "", item_id: int = 0,
                 user=Depends(books), conn=Depends(get_db)):
    cur = conn.cursor()
    first, last = month_so_far()
    start, end = start or first, end or last

    cur.execute("select id, name from items where is_active order by kind, name")
    return page(request, "ledger.html", user, start=start, end=end, item_id=item_id,
                items=cur.fetchall(),
                rows=reports.stock_ledger(cur, start, end, item_id or None))


@router.get("/dashboard")
def dashboard(request: Request, user=Depends(boss), conn=Depends(get_db)):
    cur = conn.cursor()
    today = date.today()

    cur.execute(
        "select count(*) as orders, coalesce(sum(l.qty_ordered * l.rate_paise), 0) as value "
        "from sales_orders o left join sales_order_lines l on l.order_id = o.id "
        "where o.received_at::date = %s",
        (today,),
    )
    todays = cur.fetchone()

    cur.execute(
        "select name, qty, base_uom, kind from v_stock_balance "
        "where kind = 'finished' or qty > 0 order by kind, name"
    )
    stock = cur.fetchall()

    cur.execute(
        """
        select r.run_no, i.name as item, v.line, v.variance_pct
        from v_run_variance v
        join production_runs r on r.id = v.run_id
        join items i on i.id = v.item_id
        where v.flagged and r.run_date > %s
        order by r.run_date desc, abs(v.variance_pct) desc
        """,
        (today - timedelta(days=30),),
    )
    alerts = cur.fetchall()

    cur.execute(
        """
        select i.name, i.sale_price_paise,
               (select -sum(m.value_paise) / nullif(r.good_qty, 0)
                from stock_movements m
                where m.run_id = r.id and m.kind in ('ISSUE', 'SCRAP')) as material_paise
        from production_runs r join items i on i.id = r.finished_item_id
        where r.status = 'completed'
        order by r.run_date desc limit 5
        """
    )
    costs = cur.fetchall()

    due = billing.outstanding(cur)
    return page(request, "dashboard.html", user, todays=todays, stock=stock,
                alerts=alerts, costs=costs, due=due,
                owed=sum(row["outstanding_paise"] for row in due))
