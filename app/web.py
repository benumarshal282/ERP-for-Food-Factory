"""Shared plumbing for the routes: the connection, who is logged in, and page rendering."""

from decimal import Decimal
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from fastapi.templating import Jinja2Templates

from app import auth, db
from app.domain import ledger

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))


class NeedsLogin(Exception):
    pass


def get_db():
    conn = db.connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def current_user(request: Request, conn=Depends(get_db)):
    token = request.cookies.get(auth.COOKIE)
    user_id = auth.unsign(token) if token else None
    if not user_id:
        raise NeedsLogin()

    cur = conn.cursor()
    user = auth.load(cur, user_id)
    if not user:
        raise NeedsLogin()

    # the audit triggers in the database read this to know who made the change
    cur.execute("select set_config('app.user_id', %s, true)", (str(user["id"]),))
    return user


def only(*roles):
    """Dependency that keeps a screen to the roles that need it."""
    def check(user=Depends(current_user)):
        if user["role"] not in roles:
            raise HTTPException(403, "This screen is not for your role.")
        return user
    return check


def page(request, template, user, **context):
    # not "name": a couple of screens pass a name of their own in the context
    return templates.TemplateResponse(
        request, template, {"user": user, **context}
    )


def to_paise(rupees_text):
    """What someone typed in a rupees box, as whole paise. Decimal, never float."""
    return ledger.to_paise(Decimal(rupees_text) * 100)


def rupees(paise):
    if paise is None:
        return ""
    return f"{Decimal(paise) / 100:,.2f}"


def qty(value):
    """3800.000 reads badly on a shop floor. 3800 does."""
    if value is None:
        return ""
    value = Decimal(value).normalize()
    return f"{value:f}"


def in_unit(value, unit):
    """Grams and millilitres are how we store; kilos and litres are how people talk."""
    value = Decimal(value)
    if unit == "g":
        return f"{qty(value / 1000)} kg"
    if unit == "ml":
        return f"{qty(value / 1000)} L"
    return f"{qty(value)} {unit}"


templates.env.filters["rupees"] = rupees
templates.env.filters["qty"] = qty
templates.env.filters["in_unit"] = in_unit

HOME = {
    "salesman": "/orders",
    "admin": "/admin",
    "production": "/production",
    "auditor": "/reports",
    "owner": "/dashboard",
}
