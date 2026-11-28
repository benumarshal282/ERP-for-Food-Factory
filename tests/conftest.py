import subprocess
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
TEST_DB = "snacks_test"


@pytest.fixture(scope="session", autouse=True)
def build_test_db():
    subprocess.run(["dropdb", "--if-exists", TEST_DB], check=True)
    subprocess.run(["createdb", TEST_DB], check=True)
    subprocess.run(
        ["psql", "-q", "-v", "ON_ERROR_STOP=1", TEST_DB,
         "-f", str(ROOT / "db" / "schema.sql")],
        check=True,
    )


@pytest.fixture
def db():
    """Rolled back after every test, so tests cannot see each other's rows."""
    conn = psycopg.connect(f"postgresql:///{TEST_DB}", row_factory=dict_row)
    yield conn
    conn.rollback()
    conn.close()


@pytest.fixture
def cur(db):
    return db.cursor()


@pytest.fixture
def masters(cur):
    """The least master data a stock movement needs."""
    cur.execute(
        "insert into company values (1, 'Demo Foods', '33AAAAA0000A1Z5', '33', 300)"
    )
    cur.execute(
        "insert into users (username, full_name, password_hash, role) "
        "values ('kumar', 'Kumar', 'x', 'production') returning id"
    )
    user = cur.fetchone()["id"]

    cur.execute(
        """
        insert into uoms (code, dimension, factor_to_base) values
        ('g', 'mass', 1), ('kg', 'mass', 1000),
        ('ml', 'volume', 1), ('l', 'volume', 1000),
        ('pc', 'count', 1), ('pkt', 'count', 1), ('ctn', 'count', null)
        """
    )

    ids = {"user": user}
    for code, name, kind, base in [
        ("FLOUR", "Flour", "raw", "g"),
        ("OIL", "Cooking oil", "raw", "ml"),
        ("POUCH", "200 g pouch", "packaging", "pc"),
    ]:
        cur.execute(
            "insert into items (code, name, kind, base_uom) values (%s, %s, %s, %s) returning id",
            (code, name, kind, base),
        )
        ids[code.lower()] = cur.fetchone()["id"]
    return ids


@pytest.fixture
def seeded(db, cur):
    """The real section 5 master data, rolled back after the test."""
    from app import seed

    seed.load(db)

    ids = {}
    for table, key in [("items", "code"), ("users", "username"),
                       ("customers", "code"), ("suppliers", "name")]:
        cur.execute(f"select {key} as k, id from {table}")
        ids.update({row["k"]: row["id"] for row in cur.fetchall()})

    cur.execute("select id from boms")
    ids["bom"] = cur.fetchone()["id"]
    cur.execute("select id from products")
    ids["product"] = cur.fetchone()["id"]
    return ids


@pytest.fixture
def purchase_line(cur, masters):
    """Makes a supplier bill line so a PURCHASE movement has something to point at."""
    cur.execute("insert into suppliers (name) values ('Local Mill') returning id")
    supplier = cur.fetchone()["id"]
    cur.execute(
        "insert into purchases (supplier_id, bill_no, bill_date, created_by) "
        "values (%s, 'B-1', '2026-04-02', %s) returning id",
        (supplier, masters["user"]),
    )
    purchase = cur.fetchone()["id"]

    def make(item_id, qty, uom, qty_base, rate_paise, amount_paise):
        cur.execute(
            """
            insert into purchase_lines
                (purchase_id, item_id, qty, uom_code, qty_base, rate_paise, amount_paise)
            values (%s, %s, %s, %s, %s, %s, %s) returning id
            """,
            (purchase, item_id, qty, uom, qty_base, rate_paise, amount_paise),
        )
        return cur.fetchone()["id"]

    return make


@pytest.fixture
def adjustment(cur, masters):
    cur.execute(
        "insert into stock_adjustments (adj_date, reason, created_by) "
        "values ('2026-04-30', 'monthly count', %s) returning id",
        (masters["user"],),
    )
    return cur.fetchone()["id"]
