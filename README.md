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

## Benchmark

`pytest tests/test_benchmark.py` runs the section 5 scenario and asserts every number in
the results table.

(Numbers and any differences will be written up here once the app runs.)

## What is built

Nothing yet beyond the schema. This section will track the section 6 tiers as they land.

## Layout

```
db/schema.sql        tables, constraints, triggers, views
app/domain/          ledger, BOM, costing, GST - the arithmetic, no web code
app/routes/          one module per role
app/templates/       Jinja2 pages
tests/               benchmark and unit tests
docs/                design note
```
