from dataclasses import FrozenInstanceError

import pytest

from remit.money import Money, MoneyError

CAP = Money(5_000_000)


def test_int_paise_is_stored_as_is():
    assert Money(4_800_000).paise == 4_800_000


@pytest.mark.parametrize("value", [480.0, True, False, "4800000", None])
def test_constructor_rejects_non_int(value):
    with pytest.raises(TypeError):
        Money(value)


@pytest.mark.parametrize("paise", [-1, -4_800_000])
def test_constructor_rejects_negative(paise):
    with pytest.raises(MoneyError):
        Money(paise)


@pytest.mark.parametrize(
    ("text", "paise"),
    [
        ("480.00", 48_000),
        ("480", 48_000),
        ("480.5", 48_050),
        ("0.10", 10),
        ("0.01", 1),
        ("0", 0),
    ],
)
def test_from_rupees_str_is_exact(text, paise):
    assert Money.from_rupees_str(text).paise == paise


@pytest.mark.parametrize(
    "text", ["", "-1", "-0.50", "1.001", "480.", ".50", "1e3", "12,000.00", "abc", " 480", "1.2.3"]
)
def test_from_rupees_str_rejects_garbage_and_more_than_two_decimals(text):
    with pytest.raises(MoneyError):
        Money.from_rupees_str(text)


@pytest.mark.parametrize("value", [480.0, 480])
def test_from_rupees_str_rejects_non_str(value):
    with pytest.raises(TypeError):
        Money.from_rupees_str(value)


def test_decimal_strings_add_exactly():
    total = Money.from_rupees_str("0.10") + Money.from_rupees_str("0.20")
    assert total == Money.from_rupees_str("0.30")


def test_s1_remainder_is_invoice_minus_partial_payment():
    remainder = Money.from_rupees_str("48000") - Money.from_rupees_str("30000")
    assert remainder == Money(1_800_000)
    assert str(remainder) == "INR 18,000.00"


def test_subtraction_to_exactly_zero_is_allowed():
    assert Money(200) - Money(200) == Money(0)


def test_subtraction_below_zero_raises():
    with pytest.raises(MoneyError):
        Money(100) - Money(200)


@pytest.mark.parametrize("other", [5, 5.0, True])
def test_arithmetic_and_ordering_reject_plain_numbers(other):
    money = Money(500)
    with pytest.raises(TypeError):
        money + other
    with pytest.raises(TypeError):
        other + money
    with pytest.raises(TypeError):
        money - other
    with pytest.raises(TypeError):
        _ = money < other


def test_cap_comparison_allows_exact_cap_and_flags_above_cap():
    assert Money(5_000_000) <= CAP
    assert Money.from_rupees_str("48000") <= CAP
    assert Money.from_rupees_str("75000") > CAP


def test_equal_amounts_are_equal_and_hash_alike():
    assert Money.from_rupees_str("18000") == Money(1_800_000)
    assert len({Money(1_800_000), Money.from_rupees_str("18000.00")}) == 1


@pytest.mark.parametrize(
    ("paise", "rendered"),
    [
        (0, "INR 0.00"),
        (5, "INR 0.05"),
        (1_800_000, "INR 18,000.00"),
        (123_456_789, "INR 1,234,567.89"),
    ],
)
def test_str_renders_inr_with_grouping(paise, rendered):
    assert str(Money(paise)) == rendered


@pytest.mark.parametrize("text", ["007", "00.5", "00", "01.00"])
def test_from_rupees_str_rejects_leading_zeros(text):
    with pytest.raises(MoneyError):
        Money.from_rupees_str(text)


def test_from_rupees_str_accepts_fifteen_digits_and_rejects_sixteen():
    assert Money.from_rupees_str("9" * 15).paise == int("9" * 15) * 100
    with pytest.raises(MoneyError):
        Money.from_rupees_str("9" * 16)


def test_money_is_immutable():
    money = Money(500)
    with pytest.raises(FrozenInstanceError):
        money.paise = 1
    assert money.paise == 500
