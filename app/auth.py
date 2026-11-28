import os

import bcrypt
from itsdangerous import BadSignature, URLSafeSerializer

COOKIE = "session"
signer = URLSafeSerializer(os.environ.get("SECRET_KEY", "dev-only-not-a-real-secret"),
                           salt="login")


def login(cur, username, password):
    """The user's id, or None if the password is wrong or the account is off."""
    cur.execute(
        "select id, password_hash, is_active from users where username = %s", (username,)
    )
    user = cur.fetchone()
    if not user or not user["is_active"]:
        return None
    if not bcrypt.checkpw(password.encode(), user["password_hash"].encode()):
        return None
    return user["id"]


def load(cur, user_id):
    cur.execute(
        "select id, username, full_name, role from users where id = %s", (user_id,)
    )
    return cur.fetchone()


def sign(user_id):
    return signer.dumps(user_id)


def unsign(token):
    try:
        return signer.loads(token)
    except BadSignature:
        return None
