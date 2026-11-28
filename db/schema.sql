-- Order-to-Audit system: PostgreSQL schema
--
-- Conventions
--   money    BIGINT, in paise            (₹187.50 -> 18750)
--   qty      NUMERIC(14,3), in the item's base unit (g, ml, pc, pkt)
--   rates    INT, in basis points        (5% -> 500, 3% -> 300)
--   stock    never stored as a balance; always SUM(stock_movements)
--   states   GST state codes             (33 Tamil Nadu, 29 Karnataka)

-- ───────────────────────── Setup ─────────────────────────

CREATE TABLE company (
  id                     SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  name                   TEXT     NOT NULL,
  gstin                  CHAR(15) NOT NULL,
  state_code             CHAR(2)  NOT NULL,
  variance_tolerance_bp  INT      NOT NULL DEFAULT 300
);

CREATE TABLE users (
  id             SERIAL PRIMARY KEY,
  username       TEXT UNIQUE NOT NULL,
  full_name      TEXT NOT NULL,
  password_hash  TEXT NOT NULL,
  role           TEXT NOT NULL CHECK (role IN ('salesman','admin','production','auditor','owner')),
  is_active      BOOLEAN NOT NULL DEFAULT TRUE,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Global units. factor_to_base is NULL where the factor depends on the item (carton).
CREATE TABLE uoms (
  code            TEXT PRIMARY KEY,
  dimension       TEXT NOT NULL CHECK (dimension IN ('mass','volume','count')),
  factor_to_base  NUMERIC(14,6)
);

CREATE TABLE products (
  id    SERIAL PRIMARY KEY,
  name  TEXT UNIQUE NOT NULL          -- 'Murukku'
);

CREATE TABLE items (
  id                SERIAL PRIMARY KEY,
  code              TEXT UNIQUE NOT NULL,
  name              TEXT NOT NULL,
  kind              TEXT NOT NULL CHECK (kind IN ('raw','packaging','finished')),
  base_uom          TEXT NOT NULL REFERENCES uoms(code),
  -- finished goods only
  product_id        INT REFERENCES products(id),
  pack_weight_g     NUMERIC(10,3),
  hsn               TEXT,
  gst_rate_bp       INT,
  sale_price_paise  BIGINT,
  reorder_level     NUMERIC(14,3),
  is_active         BOOLEAN NOT NULL DEFAULT TRUE,
  CHECK (
    (kind = 'finished') =
    (product_id IS NOT NULL AND pack_weight_g IS NOT NULL AND hsn IS NOT NULL
     AND gst_rate_bp IS NOT NULL AND sale_price_paise IS NOT NULL)
  )
);

-- Item-specific conversions: Murukku 200 g, 'ctn' = 20 pkt.
CREATE TABLE item_uoms (
  item_id   INT  NOT NULL REFERENCES items(id),
  uom_code  TEXT NOT NULL REFERENCES uoms(code),
  factor    NUMERIC(14,6) NOT NULL CHECK (factor > 0),
  PRIMARY KEY (item_id, uom_code)
);

-- Recipe for a product (dough), independent of pack size.
-- Expected packets = output_g / pack_weight_g  (40000 / 200 = 200).
CREATE TABLE boms (
  id          SERIAL PRIMARY KEY,
  product_id  INT NOT NULL REFERENCES products(id),
  version     INT NOT NULL,
  output_g    NUMERIC(14,3) NOT NULL CHECK (output_g > 0),
  is_active   BOOLEAN NOT NULL DEFAULT TRUE,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (product_id, version)
);
CREATE UNIQUE INDEX one_active_bom ON boms(product_id) WHERE is_active;

CREATE TABLE bom_lines (
  bom_id    INT NOT NULL REFERENCES boms(id),
  item_id   INT NOT NULL REFERENCES items(id),    -- raw materials
  qty_base  NUMERIC(14,3) NOT NULL CHECK (qty_base > 0),
  PRIMARY KEY (bom_id, item_id)
);

-- Packaging per finished pack: pouch 1, carton 0.05 (1 per 20 packets).
CREATE TABLE pack_lines (
  finished_item_id  INT NOT NULL REFERENCES items(id),
  item_id           INT NOT NULL REFERENCES items(id),
  qty_per_pack      NUMERIC(14,4) NOT NULL CHECK (qty_per_pack > 0),
  PRIMARY KEY (finished_item_id, item_id)
);

-- ───────────────────────── Parties ─────────────────────────

CREATE TABLE customers (
  id           SERIAL PRIMARY KEY,
  code         TEXT UNIQUE NOT NULL,
  name         TEXT NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN ('retailer','distributor')),
  gstin        CHAR(15),
  state_code   CHAR(2) NOT NULL,
  address      TEXT,
  phone        TEXT,
  salesman_id  INT REFERENCES users(id),
  credit_days  INT NOT NULL DEFAULT 30,
  is_active    BOOLEAN NOT NULL DEFAULT TRUE
);

-- Optional customer-specific price; otherwise items.sale_price_paise.
CREATE TABLE customer_prices (
  customer_id  INT NOT NULL REFERENCES customers(id),
  item_id      INT NOT NULL REFERENCES items(id),
  price_paise  BIGINT NOT NULL CHECK (price_paise > 0),
  PRIMARY KEY (customer_id, item_id)
);

CREATE TABLE suppliers (
  id          SERIAL PRIMARY KEY,
  name        TEXT NOT NULL,
  gstin       CHAR(15),
  state_code  CHAR(2),
  phone       TEXT
);

-- ───────────────────────── Purchases ─────────────────────────

CREATE TABLE purchases (
  id           SERIAL PRIMARY KEY,
  supplier_id  INT  NOT NULL REFERENCES suppliers(id),
  bill_no      TEXT NOT NULL,
  bill_date    DATE NOT NULL,
  created_by   INT  NOT NULL REFERENCES users(id),
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (supplier_id, bill_no)
);

CREATE TABLE purchase_lines (
  id            SERIAL PRIMARY KEY,
  purchase_id   INT  NOT NULL REFERENCES purchases(id),
  item_id       INT  NOT NULL REFERENCES items(id),
  qty           NUMERIC(14,3) NOT NULL CHECK (qty > 0),     -- as entered: 60
  uom_code      TEXT NOT NULL REFERENCES uoms(code),         -- as entered: kg
  qty_base      NUMERIC(14,3) NOT NULL CHECK (qty_base > 0), -- 60000 g
  rate_paise    BIGINT NOT NULL CHECK (rate_paise >= 0),     -- per entered uom: 4500
  amount_paise  BIGINT NOT NULL CHECK (amount_paise >= 0),   -- 270000
  gst_paise     BIGINT NOT NULL DEFAULT 0
);

-- ───────────────────────── Production ─────────────────────────

CREATE TABLE production_runs (
  id                SERIAL PRIMARY KEY,
  run_no            TEXT UNIQUE NOT NULL,
  bom_id            INT  NOT NULL REFERENCES boms(id),
  finished_item_id  INT  NOT NULL REFERENCES items(id),
  batches           NUMERIC(8,3) NOT NULL CHECK (batches > 0),
  run_date          DATE NOT NULL,
  expected_qty      NUMERIC(14,3) NOT NULL,   -- packets, from BOM at start
  good_qty          NUMERIC(14,3),            -- packets, set on completion
  status            TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','completed','cancelled')),
  created_by        INT NOT NULL REFERENCES users(id),
  completed_by      INT REFERENCES users(id),
  completed_at      TIMESTAMPTZ,
  CHECK ((status = 'completed') = (good_qty IS NOT NULL))
);

-- Planned is a snapshot of the BOM, so later recipe changes do not rewrite history.
-- issued_qty includes scrap: pouches issued 194 = 188 used + 6 scrap.
CREATE TABLE run_materials (
  run_id       INT NOT NULL REFERENCES production_runs(id),
  item_id      INT NOT NULL REFERENCES items(id),
  planned_qty  NUMERIC(14,3) NOT NULL,
  issued_qty   NUMERIC(14,3) NOT NULL DEFAULT 0 CHECK (issued_qty >= 0),
  scrap_qty    NUMERIC(14,3) NOT NULL DEFAULT 0 CHECK (scrap_qty >= 0 AND scrap_qty <= issued_qty),
  PRIMARY KEY (run_id, item_id)
);

CREATE TABLE run_overheads (
  id            SERIAL PRIMARY KEY,
  run_id        INT NOT NULL REFERENCES production_runs(id),
  kind          TEXT NOT NULL CHECK (kind IN ('labour','power','gas','other')),
  amount_paise  BIGINT NOT NULL CHECK (amount_paise >= 0),
  note          TEXT
);

-- Stretch: batch and expiry for finished goods.
CREATE TABLE batches (
  id           SERIAL PRIMARY KEY,
  item_id      INT  NOT NULL REFERENCES items(id),
  batch_no     TEXT NOT NULL,
  run_id       INT  REFERENCES production_runs(id),
  mfg_date     DATE NOT NULL,
  expiry_date  DATE NOT NULL CHECK (expiry_date > mfg_date),
  UNIQUE (item_id, batch_no)
);

-- ───────────────────────── Sales ─────────────────────────

CREATE TABLE sales_orders (
  id             SERIAL PRIMARY KEY,
  order_no       TEXT UNIQUE NOT NULL,
  client_ref     UUID UNIQUE NOT NULL,   -- made on the phone; a resent offline order is ignored
  salesman_id    INT NOT NULL REFERENCES users(id),
  customer_id    INT NOT NULL REFERENCES customers(id),
  status         TEXT NOT NULL DEFAULT 'submitted'
                 CHECK (status IN ('submitted','approved','rejected','invoiced','dispatched','cancelled')),
  ordered_at     TIMESTAMPTZ NOT NULL,   -- phone time
  received_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  approved_by    INT REFERENCES users(id),
  approved_at    TIMESTAMPTZ,
  reject_reason  TEXT
);

CREATE TABLE sales_order_lines (
  id            SERIAL PRIMARY KEY,
  order_id      INT NOT NULL REFERENCES sales_orders(id),
  item_id       INT NOT NULL REFERENCES items(id),
  qty_ordered   NUMERIC(14,3) NOT NULL CHECK (qty_ordered > 0),
  qty_approved  NUMERIC(14,3) CHECK (qty_approved >= 0),
  rate_paise    BIGINT NOT NULL CHECK (rate_paise >= 0),
  UNIQUE (order_id, item_id)
);

-- Number: INV/2026-27/0001, sequence restarts each financial year.
CREATE TABLE invoices (
  id               SERIAL PRIMARY KEY,
  fy               TEXT NOT NULL,                -- '2026-27'
  seq              INT  NOT NULL,
  invoice_no       TEXT UNIQUE NOT NULL,
  order_id         INT  UNIQUE NOT NULL REFERENCES sales_orders(id),
  customer_id      INT  NOT NULL REFERENCES customers(id),
  invoice_date     DATE NOT NULL,
  place_of_supply  CHAR(2) NOT NULL,             -- customer state
  supply_type      TEXT NOT NULL CHECK (supply_type IN ('intra','inter')),
  taxable_paise    BIGINT NOT NULL,
  cgst_paise       BIGINT NOT NULL DEFAULT 0,
  sgst_paise       BIGINT NOT NULL DEFAULT 0,
  igst_paise       BIGINT NOT NULL DEFAULT 0,
  total_paise      BIGINT NOT NULL,
  status           TEXT NOT NULL DEFAULT 'posted' CHECK (status IN ('posted','cancelled')),
  created_by       INT NOT NULL REFERENCES users(id),
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (fy, seq),
  CHECK (total_paise = taxable_paise + cgst_paise + sgst_paise + igst_paise),
  CHECK ((supply_type = 'intra' AND igst_paise = 0)
      OR (supply_type = 'inter' AND cgst_paise = 0 AND sgst_paise = 0))
);

CREATE TABLE invoice_lines (
  id             SERIAL PRIMARY KEY,
  invoice_id     INT  NOT NULL REFERENCES invoices(id),
  item_id        INT  NOT NULL REFERENCES items(id),
  hsn            TEXT NOT NULL,
  qty            NUMERIC(14,3) NOT NULL CHECK (qty > 0),
  rate_paise     BIGINT NOT NULL,
  taxable_paise  BIGINT NOT NULL,
  gst_rate_bp    INT    NOT NULL,
  cgst_paise     BIGINT NOT NULL DEFAULT 0,
  sgst_paise     BIGINT NOT NULL DEFAULT 0,
  igst_paise     BIGINT NOT NULL DEFAULT 0
);

-- A posted invoice is never deleted; it is reversed by a credit note.
CREATE TABLE credit_notes (
  id             SERIAL PRIMARY KEY,
  fy             TEXT NOT NULL,
  seq            INT  NOT NULL,
  cn_no          TEXT UNIQUE NOT NULL,
  invoice_id     INT  NOT NULL REFERENCES invoices(id),
  cn_date        DATE NOT NULL,
  reason         TEXT NOT NULL,
  taxable_paise  BIGINT NOT NULL,
  cgst_paise     BIGINT NOT NULL DEFAULT 0,
  sgst_paise     BIGINT NOT NULL DEFAULT 0,
  igst_paise     BIGINT NOT NULL DEFAULT 0,
  total_paise    BIGINT NOT NULL,
  created_by     INT NOT NULL REFERENCES users(id),
  UNIQUE (fy, seq),
  CHECK (total_paise = taxable_paise + cgst_paise + sgst_paise + igst_paise)
);

CREATE TABLE dispatches (
  id             SERIAL PRIMARY KEY,
  invoice_id     INT  NOT NULL REFERENCES invoices(id),
  dispatch_date  DATE NOT NULL,
  vehicle_no     TEXT,
  created_by     INT NOT NULL REFERENCES users(id),
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE payments (
  id            SERIAL PRIMARY KEY,
  customer_id   INT  NOT NULL REFERENCES customers(id),
  payment_date  DATE NOT NULL,
  amount_paise  BIGINT NOT NULL CHECK (amount_paise > 0),
  mode          TEXT NOT NULL CHECK (mode IN ('cash','upi','bank','cheque')),
  reference     TEXT,
  created_by    INT NOT NULL REFERENCES users(id),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE payment_allocations (
  payment_id    INT NOT NULL REFERENCES payments(id),
  invoice_id    INT NOT NULL REFERENCES invoices(id),
  amount_paise  BIGINT NOT NULL CHECK (amount_paise > 0),
  PRIMARY KEY (payment_id, invoice_id)
);

-- ───────────────────────── Stock ledger ─────────────────────────

CREATE TABLE stock_adjustments (
  id          SERIAL PRIMARY KEY,
  adj_date    DATE NOT NULL,
  reason      TEXT NOT NULL,
  created_by  INT NOT NULL REFERENCES users(id)
);

-- The only place stock lives. Insert-only.
-- value_paise is the cost carried in or out (moving weighted average on the way out).
CREATE TABLE stock_movements (
  id                BIGSERIAL PRIMARY KEY,
  item_id           INT  NOT NULL REFERENCES items(id),
  batch_id          INT  REFERENCES batches(id),
  moved_on          DATE NOT NULL,
  kind              TEXT NOT NULL
                    CHECK (kind IN ('OPENING','PURCHASE','ISSUE','PRODUCE','SCRAP','DISPATCH','RETURN','ADJUST')),
  qty               NUMERIC(14,3) NOT NULL CHECK (qty <> 0),   -- signed, base unit
  value_paise       BIGINT NOT NULL,                           -- signed
  purchase_line_id  INT REFERENCES purchase_lines(id),
  run_id            INT REFERENCES production_runs(id),
  dispatch_id       INT REFERENCES dispatches(id),
  credit_note_id    INT REFERENCES credit_notes(id),
  adjustment_id     INT REFERENCES stock_adjustments(id),
  created_by        INT NOT NULL REFERENCES users(id),
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  -- direction follows the kind
  CHECK (CASE kind
           WHEN 'ADJUST' THEN TRUE
           WHEN 'ISSUE' THEN qty < 0  WHEN 'SCRAP' THEN qty < 0  WHEN 'DISPATCH' THEN qty < 0
           ELSE qty > 0 END),
  -- exactly the right source document
  CHECK (num_nonnulls(purchase_line_id, run_id, dispatch_id, credit_note_id, adjustment_id)
         = CASE kind WHEN 'OPENING' THEN 0 ELSE 1 END),
  CHECK (CASE kind
           WHEN 'PURCHASE' THEN purchase_line_id IS NOT NULL
           WHEN 'ISSUE'    THEN run_id IS NOT NULL
           WHEN 'PRODUCE'  THEN run_id IS NOT NULL
           WHEN 'SCRAP'    THEN run_id IS NOT NULL
           WHEN 'DISPATCH' THEN dispatch_id IS NOT NULL
           WHEN 'RETURN'   THEN credit_note_id IS NOT NULL
           WHEN 'ADJUST'   THEN adjustment_id IS NOT NULL
           ELSE TRUE END)
);
CREATE INDEX stock_movements_item_date ON stock_movements(item_id, moved_on);

-- ───────────────────────── Audit trail ─────────────────────────

CREATE TABLE audit_log (
  id          BIGSERIAL PRIMARY KEY,
  table_name  TEXT NOT NULL,
  record_id   TEXT NOT NULL,
  action      TEXT NOT NULL CHECK (action IN ('INSERT','UPDATE','DELETE')),
  user_id     INT,                                -- from SET LOCAL app.user_id
  changed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  before      JSONB,
  after       JSONB
);

CREATE FUNCTION log_change() RETURNS trigger AS $$
BEGIN
  INSERT INTO audit_log (table_name, record_id, action, user_id, before, after)
  VALUES (
    TG_TABLE_NAME,
    COALESCE(to_jsonb(NEW)->>'id', to_jsonb(OLD)->>'id', ''),
    TG_OP,
    NULLIF(current_setting('app.user_id', true), '')::INT,
    CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END,
    CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END
  );
  RETURN COALESCE(NEW, OLD);
END $$ LANGUAGE plpgsql;

CREATE TRIGGER audit_invoices        AFTER INSERT OR UPDATE OR DELETE ON invoices          FOR EACH ROW EXECUTE FUNCTION log_change();
CREATE TRIGGER audit_order_lines     AFTER INSERT OR UPDATE OR DELETE ON sales_order_lines FOR EACH ROW EXECUTE FUNCTION log_change();
CREATE TRIGGER audit_runs            AFTER INSERT OR UPDATE OR DELETE ON production_runs   FOR EACH ROW EXECUTE FUNCTION log_change();
CREATE TRIGGER audit_run_materials   AFTER INSERT OR UPDATE OR DELETE ON run_materials     FOR EACH ROW EXECUTE FUNCTION log_change();

CREATE FUNCTION block_change() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION '% rows cannot be %d; post a reversing entry instead', TG_TABLE_NAME, lower(TG_OP);
END $$ LANGUAGE plpgsql;

CREATE TRIGGER stock_movements_insert_only BEFORE UPDATE OR DELETE ON stock_movements FOR EACH ROW EXECUTE FUNCTION block_change();
CREATE TRIGGER invoices_no_delete          BEFORE DELETE ON invoices                  FOR EACH ROW EXECUTE FUNCTION block_change();
CREATE TRIGGER audit_log_insert_only       BEFORE UPDATE OR DELETE ON audit_log       FOR EACH ROW EXECUTE FUNCTION block_change();

-- ───────────────────────── Views ─────────────────────────

CREATE VIEW v_stock_balance AS
SELECT i.id AS item_id, i.code, i.name, i.kind, i.base_uom,
       COALESCE(SUM(m.qty), 0)          AS qty,
       COALESCE(SUM(m.value_paise), 0)  AS value_paise
FROM items i
LEFT JOIN stock_movements m ON m.item_id = i.id
GROUP BY i.id;

CREATE VIEW v_run_variance AS
SELECT r.id AS run_id, r.run_no, 'material' AS line, rm.item_id,
       rm.planned_qty AS planned, rm.issued_qty AS actual,
       ROUND((rm.issued_qty - rm.planned_qty) * 100 / NULLIF(rm.planned_qty, 0), 2) AS variance_pct,
       ABS(rm.issued_qty - rm.planned_qty) * 10000 > c.variance_tolerance_bp * rm.planned_qty AS flagged
FROM production_runs r
JOIN run_materials rm ON rm.run_id = r.id
CROSS JOIN company c
UNION ALL
SELECT r.id, r.run_no, 'yield', r.finished_item_id,
       r.expected_qty, r.good_qty,
       ROUND((r.good_qty - r.expected_qty) * 100 / NULLIF(r.expected_qty, 0), 2),
       ABS(r.good_qty - r.expected_qty) * 10000 > c.variance_tolerance_bp * r.expected_qty
FROM production_runs r
CROSS JOIN company c
WHERE r.status = 'completed';

CREATE VIEW v_invoice_outstanding AS
SELECT inv.id AS invoice_id, inv.invoice_no, inv.customer_id, inv.invoice_date,
       inv.total_paise
         - COALESCE((SELECT SUM(amount_paise) FROM payment_allocations pa WHERE pa.invoice_id = inv.id), 0)
         - COALESCE((SELECT SUM(total_paise)  FROM credit_notes cn       WHERE cn.invoice_id = inv.id), 0)
         AS outstanding_paise,
       CURRENT_DATE - inv.invoice_date AS age_days
FROM invoices inv;
