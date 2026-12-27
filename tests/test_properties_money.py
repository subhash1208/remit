import re
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from remit.money import Money, MoneyError

MAX_PAISE = 10**17 - 1
PAISE = st.integers(min_value=0, max_value=MAX_PAISE)
DECIMAL_TEXT = st.from_regex(r"(0|[1-9][0-9]{0,14})(\.[0-9]{1,2})?", fullmatch=True)
GROUPED_INR = re.compile(r"INR (0|[1-9][0-9]{0,2}(,[0-9]{3})*)\.[0-9]{2}")


@settings(max_examples=200, deadline=None)
@given(paise=PAISE)
def test_plain_decimal_rendering_round_trips(paise):
    text = f"{paise // 100}.{paise % 100:02d}"

    assert Money.from_rupees_str(text) == Money(paise)


@settings(max_examples=200, deadline=None)
@given(text=DECIMAL_TEXT)
def test_parsed_paise_equals_the_exact_decimal_times_one_hundred(text):
    assert Decimal(text) * 100 == Money.from_rupees_str(text).paise


@settings(max_examples=200, deadline=None)
@given(text=st.text())
def test_arbitrary_text_is_rejected_or_parsed_exactly(text):
    try:
        paise = Money.from_rupees_str(text).paise
    except MoneyError:
        return
    assert Decimal(text) * 100 == paise


@settings(max_examples=100, deadline=None)
@given(text=st.from_regex(r"(0|[1-9][0-9]{0,14})\.[0-9]{3,6}", fullmatch=True))
def test_more_than_two_decimal_places_is_always_rejected(text):
    with pytest.raises(MoneyError):
        Money.from_rupees_str(text)


@settings(max_examples=200, deadline=None)
@given(low=PAISE, gap=PAISE)
def test_subtraction_of_ordered_amounts_is_exact_and_closed(low, gap):
    high = Money(low + gap)

    difference = high - Money(low)

    assert difference == Money(gap)
    assert difference + Money(low) == high


@settings(max_examples=200, deadline=None)
@given(low=PAISE, gap=st.integers(min_value=1, max_value=MAX_PAISE))
def test_subtraction_below_zero_always_raises(low, gap):
    with pytest.raises(MoneyError):
        _ = Money(low) - Money(low + gap)


@settings(max_examples=200, deadline=None)
@given(paise=PAISE)
def test_rendering_is_grouped_inr_and_parses_back_to_the_same_amount(paise):
    rendered = str(Money(paise))

    assert GROUPED_INR.fullmatch(rendered)
    digits = rendered.removeprefix("INR ").replace(",", "")
    assert digits.replace(".", "") == str(paise).zfill(3)
    assert Money.from_rupees_str(digits) == Money(paise)
