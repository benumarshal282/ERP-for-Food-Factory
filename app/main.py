from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import auth
from app.routes import admin, books, floor, selling
from app.web import HERE, HOME, NeedsLogin, current_user, get_db, templates

app = FastAPI(title="ERP for Food Factory")
app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")

app.include_router(selling.router)
app.include_router(admin.router)
app.include_router(floor.router)
app.include_router(books.router)


@app.exception_handler(NeedsLogin)
async def send_to_login(request: Request, exc: NeedsLogin):
    return RedirectResponse("/login", status_code=303)


@app.get("/")
def home(user=Depends(current_user)):
    return RedirectResponse(HOME[user["role"]], status_code=303)


@app.get("/login")
def login_form(request: Request):
    return templates.TemplateResponse(request, "login.html", {"user": None})


@app.post("/login")
def sign_in(request: Request, username: str = Form(), password: str = Form(),
            conn=Depends(get_db)):
    cur = conn.cursor()
    user_id = auth.login(cur, username, password)
    if not user_id:
        return templates.TemplateResponse(
            request, "login.html",
            {"user": None, "error": "That username and password do not match."},
            status_code=401,
        )

    user = auth.load(cur, user_id)
    reply = RedirectResponse(HOME[user["role"]], status_code=303)
    reply.set_cookie(auth.COOKIE, auth.sign(user_id), httponly=True, samesite="lax")
    return reply


@app.get("/logout")
def sign_out():
    reply = RedirectResponse("/login", status_code=303)
    reply.delete_cookie(auth.COOKIE)
    return reply
