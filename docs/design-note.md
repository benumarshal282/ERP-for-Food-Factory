# Design note

## The one idea

Stock is not a number anyone writes. It is the sum of a ledger.

Every event that moves goods writes a row into `stock_movements` with a signed quantity,
a value in paise and the document that caused it. A balance is `SUM(qty)` over those
rows. A trigger blocks UPDATE and DELETE on the table, so a mistake is corrected by
another row, never by a quiet edit.

That one decision answers most of what an auditor asks. Why is there 120 kg of flour?
Because of these three rows. Who entered the middle one, and against which bill?

## Data model

Twenty-nine tables. The ones that matter:

```
products ──< boms ──< bom_lines            recipe: raw material per batch
         └─< items (finished) ──< pack_lines    packaging per packet

suppliers ──< purchases ──< purchase_lines ──┐
boms ──< production_runs ──< run_materials ──┼──> stock_movements >── items
customers ──< sales_orders ──< lines         │
          └─< invoices ──< invoice_lines     │
                  └─< dispatches ────────────┘
                  └─< credit_notes
payments ──< payment_allocations >── invoices
```

Three views do the derived work: `v_stock_balance` (quantity and value per item),
`v_run_variance` (planned against actual, with a flag), and `v_invoice_outstanding`
(invoiced less paid less credited, with age).

**Units.** Each item has one base unit: grams, millilitres, pieces or packets. Kilograms,
litres and cartons are converted on entry, so no query has to guess. A carton has no
global meaning, because a carton of 200 g packets holds 20 and a larger pack holds fewer;
`item_uoms` carries the per-item factor. Converting across dimensions is refused, so
flour cannot be entered in litres.

**Money.** Integer paise throughout. ₹187.50 is `18750`. No float touches the money path.
Tax rates are basis points: 5% is `500`.

## How BOM consumption is computed

The recipe belongs to the **product**, not the pack size. A batch of murukku dough is
40 kg. How many packets that is depends on which pouch is being filled:

```
expected packets = bom.output_g / item.pack_weight_g × batches
```

40,000 / 200 = 200 packets for the 200 g pack, and 80 for a 500 g pack with no second
recipe. Only the packaging lines differ between pack sizes.

Opening a run **freezes** the recipe into `run_materials.planned_qty`: raw material at
`bom_line.qty_base × batches`, packaging at `pack_line.qty_per_pack × expected packets`.
Editing the BOM next month cannot rewrite the variance on a run already closed.

Material is issued as the floor actually uses it, which writes `ISSUE` rows. Closing the
run writes `PRODUCE` for the good packets and `ISSUE` plus `SCRAP` for the packaging,
then sets `good_qty`. Variance is computed, not stored:

```
variance % = (actual − planned) / planned × 100
flagged when |actual − planned| × 10000 > tolerance_bp × planned
```

Tolerance lives on the company row and is 3%. In the benchmark this flags the yield at
−6% and the oil at +5%, leaves the pouches at exactly −3% unflagged, and also flags the
cartons at −10%, which the brief does not list but which is real: 188 packets need 9.4
cartons and only 9 were used.

## Costing and valuation

**Moving weighted average.** A small factory buys the same flour from the same mill at
slightly different rates and nobody tracks which sack came from which bill, so FIFO would
be a fiction. The average is what they would actually tell you a kilo costs today.

Each movement carries its own value. Goods coming in carry the price paid; goods going
out carry `SUM(value) / SUM(qty)` at that moment, rounded to whole paise once per
movement so rounding cannot compound. In the benchmark, 100 kg at ₹42 and 60 kg at ₹45
give ₹43.125/kg exactly, so the 40 kg issued costs ₹1,725.00.

**The good packets carry everything the run swallowed**, damaged pouches included. Cost
divides by the 188 that came out, not the 200 that were hoped for, because only sellable
packets can pay for the waste.

```
material  Rs 4,055.00   (flour 1,725 + oil 1,470 + spice 240 + 194 pouches 485 + 9 cartons 135)
overhead  Rs 1,800.00   (labour 1,200 + gas and power 600)
         ------------
total     Rs 5,855.00 / 188 packets = Rs 31.14 a packet, 38% margin on Rs 50
```

**Finished goods sit in stock at material cost.** Labour, gas and power are costs of the
period: they reach the cost-per-packet figure without being capitalised into stock value.
This is direct costing rather than full absorption. It keeps one meaning per number, and
for a factory this size the overhead allocation would be arbitrary anyway.

## GST

Place of supply against the factory's own state decides everything. Same state splits
into CGST and SGST, with an odd paise going to SGST; another state is IGST. The database
enforces it: a CHECK constraint rejects an intra-state invoice carrying IGST, and another
rejects a total that does not equal taxable plus tax. Invoice numbers are unique per
financial year, April to March.

A posted invoice is never deleted. It is reversed by a credit note, which puts the goods
back on the shelf if they had been dispatched.

## What the auditor can rely on

Every stock row names its source document and the user who entered it. Edits to invoices,
order lines, runs and run materials write before-and-after JSON into `audit_log` through
a trigger, so the trail does not depend on application code remembering to log. Reports
read only from these tables, so the floor's figures and the auditor's figures cannot
drift apart.
