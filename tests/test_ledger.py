from decimal import Decimal

import psycopg
import pytest

from app.domain import ledger, units


def test_balance_is_the_sum_of_movements(cur, masters, purchase_line):
    flour = masters["flour"]
    ledger.post(cur, flour, "OPENING", 100_000, "2026-04-01", masters["user"],
                value_paise=420_000)

    line = purchase_line(flour, 60, "kg", 60_000, 4_500, 270_000)
    ledger.post(cur, flour, "PURCHASE", 60_000, "2026-04-02", masters["user"],
                value_paise=270_000, source_id=line)

    qty, value = ledger.balance(cur, flour)
    assert qty == Decimal("160000")
    assert value == 690_000


def test_issuing_stock_uses_the_running_average(cur, masters, purchase_line, adjustment):
    """100 kg at Rs 42 then 60 kg at Rs 45 averages Rs 43.125, so 40 kg costs Rs 1725."""
    flour = masters["flour"]
    ledger.post(cur, flour, "OPENING", 100_000, "2026-04-01", masters["user"],
                value_paise=420_000)
    line = purchase_line(flour, 60, "kg", 60_000, 4_500, 270_000)
    ledger.post(cur, flour, "PURCHASE", 60_000, "2026-04-02", masters["user"],
                value_paise=270_000, source_id=line)

    assert ledger.avg_cost(cur, flour) == Decimal("4.3125")  # paise per gram

    ledger.post(cur, flour, "ADJUST", -40_000, "2026-04-03", masters["user"],
                source_id=adjustment)

    qty, value = ledger.balance(cur, flour)
    assert qty == Decimal("120000")
    assert value == 517_500


def test_outward_movements_are_stored_negative(cur, masters, adjustment):
    flour = masters["flour"]
    ledger.post(cur, flour, "OPENING", 5_000, "2026-04-01", masters["user"],
                value_paise=21_000)
    ledger.post(cur, flour, "ADJUST", -2_000, "2026-04-05", masters["user"],
                source_id=adjustment)

    cur.execute("select qty from stock_movements where kind = 'ADJUST'")
    assert cur.fetchone()["qty"] == Decimal("-2000")


def test_a_posted_movement_cannot_be_edited(cur, masters):
    flour = masters["flour"]
    movement = ledger.post(cur, flour, "OPENING", 5_000, "2026-04-01",
                           masters["user"], value_paise=21_000)

    with pytest.raises(psycopg.errors.RaiseException):
        cur.execute("update stock_movements set qty = 9999 where id = %s", (movement,))


def test_incoming_stock_must_carry_a_price(cur, masters):
    with pytest.raises(ValueError, match="value_paise"):
        ledger.post(cur, masters["flour"], "OPENING", 1_000, "2026-04-01",
                    masters["user"])


def test_a_movement_needs_its_source_document(cur, masters):
    with pytest.raises(ValueError, match="document"):
        ledger.post(cur, masters["flour"], "ADJUST", -100, "2026-04-01",
                    masters["user"])


def test_kilograms_convert_to_grams(cur, masters):
    assert units.to_base(cur, masters["flour"], 40, "kg") == Decimal("40000")
    assert units.to_base(cur, masters["flour"], "1.2", "kg") == Decimal("1200")
    assert units.to_base(cur, masters["oil"], "10.5", "l") == Decimal("10500")


def test_pieces_need_no_conversion(cur, masters):
    assert units.to_base(cur, masters["pouch"], 200, "pc") == Decimal("200")


def test_flour_cannot_be_measured_in_litres(cur, masters):
    with pytest.raises(ValueError, match="mass cannot be measured"):
        units.to_base(cur, masters["flour"], 40, "l")


def test_a_carton_means_what_the_item_says_it_means(cur, masters):
    """'ctn' has no global factor; it only means something against an item."""
    pouch = masters["pouch"]
    with pytest.raises(ValueError, match="no conversion"):
        units.to_base(cur, pouch, 1, "ctn")

    cur.execute(
        "insert into item_uoms (item_id, uom_code, factor) values (%s, 'ctn', 20)",
        (pouch,),
    )
    assert units.to_base(cur, pouch, 9, "ctn") == Decimal("180")
