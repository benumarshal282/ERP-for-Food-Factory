"""Loads the master data and opening stock from section 5 of the problem statement.

    python -m app.seed

Safe to run twice - it stops if the company row is already there.
"""

import bcrypt

from app import db
from app.domain import ledger

PASSWORD = "demo1234"
OPENING_DATE = "2026-04-01"

USERS = [
    ("ravi", "Ravi Kumar", "salesman"),
    ("suresh", "Suresh Babu", "salesman"),
    ("admin", "Meena R", "admin"),
    ("kumar", "Kumar S", "production"),
    ("auditor", "Ramesh & Co", "auditor"),
    ("owner", "Lakshmi N", "owner"),
]

UOMS = [
    ("g", "mass", 1), ("kg", "mass", 1000),
    ("ml", "volume", 1), ("l", "volume", 1000),
    ("pc", "count", 1), ("pkt", "count", 1),
    ("ctn", "count", None),  # depends on the item, see item_uoms
]

# code, name, kind, base unit, opening qty in base units, opening value in paise
STOCK = [
    ("FLOUR", "Flour", "raw", "g", 100_000, 420_000),          # 100 kg at Rs 42
    ("OIL", "Cooking oil", "raw", "ml", 30_000, 420_000),      # 30 L at Rs 140
    ("SPICE", "Salt and spice mix", "raw", "g", 5_000, 100_000),  # 5 kg at Rs 200
    ("POUCH200", "200 g pouch", "packaging", "pc", 500, 125_000),  # at Rs 2.50
    ("CARTON", "Carton", "packaging", "pc", 30, 45_000),       # at Rs 15
]

CUSTOMERS = [
    ("RET-A", "Retailer A", "retailer", "33AACCR5678M1ZK", "33", "Trichy", "ravi"),
    ("DIS-B", "Distributor B", "distributor", "29AADCD9012N1ZP", "29", "Bengaluru", "suresh"),
]


def load(conn):
    cur = conn.cursor()

    cur.execute("select count(*) as n from company")
    if cur.fetchone()["n"]:
        print("already seeded, nothing to do")
        return

    cur.execute(
        "insert into company values (1, 'Anbu Snacks', '33AABCS1234L1ZV', '33', 300)"
    )

    hashed = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt()).decode()
    users = {}
    for username, full_name, role in USERS:
        cur.execute(
            "insert into users (username, full_name, password_hash, role) "
            "values (%s, %s, %s, %s) returning id",
            (username, full_name, hashed, role),
        )
        users[username] = cur.fetchone()["id"]

    cur.executemany("insert into uoms values (%s, %s, %s)", UOMS)

    items = {}
    for code, name, kind, base, qty, value in STOCK:
        cur.execute(
            "insert into items (code, name, kind, base_uom) values (%s, %s, %s, %s) returning id",
            (code, name, kind, base),
        )
        items[code] = cur.fetchone()["id"]
        ledger.post(cur, items[code], "OPENING", qty, OPENING_DATE, users["admin"],
                    value_paise=value)

    # the finished product and its 200 g pack
    cur.execute("insert into products (name) values ('Murukku') returning id")
    murukku = cur.fetchone()["id"]

    cur.execute(
        """
        insert into items (code, name, kind, base_uom, product_id, pack_weight_g,
                           hsn, gst_rate_bp, sale_price_paise, reorder_level)
        values ('MUR200', 'Murukku 200 g', 'finished', 'pkt', %s, 200,
                '21069099', 500, 5000, 100)
        returning id
        """,
        (murukku,),
    )
    items["MUR200"] = cur.fetchone()["id"]
    cur.execute(
        "insert into item_uoms (item_id, uom_code, factor) values (%s, 'ctn', 20)",
        (items["MUR200"],),
    )

    # The problem does not price the 50 packets we start with. Rs 22 is roughly what a
    # packet costs in material, which is how finished goods are valued here.
    ledger.post(cur, items["MUR200"], "OPENING", 50, OPENING_DATE, users["admin"],
                value_paise=110_000)

    # one batch of dough: 40 kg of murukku
    cur.execute(
        "insert into boms (product_id, version, output_g) values (%s, 1, 40000) returning id",
        (murukku,),
    )
    bom = cur.fetchone()["id"]
    cur.executemany(
        "insert into bom_lines (bom_id, item_id, qty_base) values (%s, %s, %s)",
        [(bom, items["FLOUR"], 40_000),
         (bom, items["OIL"], 10_000),
         (bom, items["SPICE"], 1_200)],
    )

    # a carton holds 20 packets, so 0.05 of one per packet
    cur.executemany(
        "insert into pack_lines (finished_item_id, item_id, qty_per_pack) values (%s, %s, %s)",
        [(items["MUR200"], items["POUCH200"], 1),
         (items["MUR200"], items["CARTON"], "0.05")],
    )

    for code, name, kind, gstin, state, address, salesman in CUSTOMERS:
        cur.execute(
            """
            insert into customers (code, name, kind, gstin, state_code, address, salesman_id)
            values (%s, %s, %s, %s, %s, %s, %s)
            """,
            (code, name, kind, gstin, state, address, users[salesman]),
        )

    cur.execute(
        "insert into suppliers (name, gstin, state_code) "
        "values ('Trichy Flour Mills', '33AAFFT3344Q1ZB', '33')"
    )

    print(f"seeded {len(users)} users, {len(items)} items, {len(CUSTOMERS)} customers")


if __name__ == "__main__":
    with db.connect() as conn:
        load(conn)
        conn.commit()
