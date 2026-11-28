# Order-to-Audit System

A small ERP for a packaged snacks factory. A salesman takes an order on his phone, the
admin turns it into a GST invoice, the production floor logs runs against a recipe, and
every one of those actions moves stock and shows up in the month-end reports.

Built for the Centre for Digital Infrastructure winter internship problem statement.

## Stack

Python 3.13, FastAPI, PostgreSQL 17, Jinja2 templates with HTMX.

I picked Python because the hard part of this problem is arithmetic that has to be
exactly right - stock balances, GST splits, yield variance - and I can reason about and
defend that code faster in Python than anywhere else. FastAPI serves HTML pages instead
of a JSON API with a separate frontend, so there is one codebase, no build step, and the
salesman's phone screen is a normal server-rendered page that works on a weak network.
HTMX handles the few places that need to update without a reload (stock check on an
order, variance on a run).

| Piece | Choice | Why |
| --- | --- | --- |
| Database | PostgreSQL 17 | `NUMERIC` for quantities, `BIGINT` for paise, CHECK constraints and triggers that enforce the accounting rules in the database itself |
| DB access | psycopg 3, plain SQL | `db/schema.sql` is the source of truth. No ORM mapping layer to explain |
| Templates | Jinja2 + HTMX | Server-rendered, no JS build |
| Invoice PDF | WeasyPrint | The PDF is the same HTML template as the on-screen invoice |
| Tests | pytest | The benchmark scenario is a test file |
| Run | Docker Compose | `docker compose up` gives the graders the app and the database with seed data |

## Numbers

Money is integer paise. `₹187.50` is `18750`. There is no float anywhere in the money
path.

Quantities are `Decimal`, stored in one base unit per item: grams, millilitres, pieces or
packets. Kilograms, litres and cartons are converted when they are entered, so a report
never has to guess what unit a row is in.

Tax rates are basis points. 5% is `500`.

## Stock

Stock is never a column someone writes to. Every movement is a row in `stock_movements`
with a sign, a source document and a value in paise. The balance is `SUM(qty)` over those
rows, which is what `v_stock_balance` does. A trigger blocks UPDATE and DELETE on that
table, so the only way to correct something is another row.

## Setup

```
docker compose up
```

App on http://localhost:8000, database seeded with the benchmark master data.

To run it without Docker you need PostgreSQL 17 and Python 3.13:

```
createdb snacks
psql snacks -f db/schema.sql
pip install -e .
python -m app.seed
uvicorn app.main:app --reload
```

## Test logins

| Role | Username | Password |
| --- | --- | --- |
| Salesman | ravi | demo1234 |
| Salesman | suresh | demo1234 |
| Admin | admin | demo1234 |
| Production | kumar | demo1234 |
| Auditor | auditor | demo1234 |
| Owner | owner | demo1234 |

## Costing

Material is valued at a moving weighted average. A small factory buys the same flour
from the same mill every few weeks at slightly different rates, and nobody on that floor
is tracking which sack came from which bill, so FIFO would be a fiction. The average is
what they would actually tell you a kilo of flour costs today.

Overheads are booked against a run and divided over the packets that came out good, not
the packets we hoped for. The wastage has to be paid for by what we can sell.

Finished goods sit in stock at material cost. Labour, gas and power are treated as costs
of the period, so they reach the cost-per-packet figure without being capitalised into
stock value. That keeps one number in the ledger and one in the costing report, each
with a clear meaning.

## Benchmark

`pytest` runs the section 5 scenario. The production half passes with the numbers the
problem asks for:

| Check | Expected | Got |
| --- | --- | --- |
| Flour closing | 120 kg | 120 kg |
| Oil closing | 19.5 L | 19.5 L |
| Pouches closing | 306 | 306 |
| Finished goods after the run | 238 | 238 |
| Yield variance | −6%, flagged | −6.00%, flagged |
| Oil consumption variance | +5%, flagged | +5.00%, flagged |
| Cost per packet | ours to state | ₹31.14 |

Cost per packet is ₹4,055.00 of material plus ₹1,800.00 of overhead over 188 good
packets. Against the ₹50 selling price that is a margin of about 38%.

### Differences and assumptions

**Cartons are flagged too, at −10%.** The run used 9 cartons where the recipe planned
10. The problem's results table does not mention it, but 188 packets need 9.4 cartons,
so 9 is genuinely short and a supervisor should see it.

**Pouches come out at exactly −3%**, which is the tolerance, so they are not flagged.
Only variance past the tolerance is.

**Opening finished goods are valued at ₹22 a packet.** The problem gives 50 packets but
no rate. ₹22 is roughly their material cost. It affects no number in the results table.

The sales half matches too: Retailer A's invoice is ₹7,500 + ₹187.50 CGST + ₹187.50 SGST
= ₹7,875, leaving ₹3,875 after the ₹4,000 payment. Distributor B is flagged 32 packets
short and billed IGST. `tests/test_benchmark.py` asserts all of it.

## What is built

Everything in the must-have and should-have tiers.

**Must have.** Five roles behind a login, each with its own screens. Product, customer,
raw-material and BOM masters loaded by a seed script. Mobile order entry and admin
approval. GST invoice as a PDF. A production run that moves raw and finished stock by
itself. Planned against actual for both consumption and yield, with variance flagged.
Stock summary and a stock ledger. Every report exports to CSV.

**Should have.** Purchases and suppliers. Payments, outstanding and ageing. Cost per
packet with overheads. GST summary in a GSTR-1 shape. Variance alerts past a tolerance.
An owner's dashboard.

**Not built.** The stretch goals. Orders carry a `client_ref` the handset generates and
the server treats as idempotent, so offline capture has somewhere to land, but there is
no service worker yet. `batches` exists in the schema with expiry dates, but nothing
writes to it. No Tally export, no e-invoice format, no Tamil interface.

## Known gaps

- `docker compose up` is written but has not been run here, because Docker is not
  installed on the machine this was built on. The local setup above is what has been
  tested end to end.
- Partial dispatch is not supported. An invoice dispatches in full or not at all.
- A credit note reverses a whole invoice, not selected lines.
- Order numbers and run numbers come from `count(*) + 1`. That is fine for one factory
  and one billing desk; it would need a sequence if two people billed at once.

## Design note

`docs/design-note.md` covers the data model, how BOM consumption and variance are
computed, and the costing method.

## Layout

```
db/schema.sql        tables, constraints, triggers, views
app/domain/          ledger, BOM, costing, GST - the arithmetic, no web code
app/routes/          one module per role
app/templates/       Jinja2 pages
tests/               benchmark and unit tests
docs/                design note
```
