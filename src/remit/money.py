from __future__ import annotations

import re
from dataclasses import dataclass

_RUPEES = re.compile(r"(0|[1-9][0-9]{0,14})(?:\.([0-9]{1,2}))?")


class MoneyError(ValueError):
    pass


@dataclass(frozen=True, order=True)
class Money:
    paise: int

    def __post_init__(self) -> None:
        if type(self.paise) is not int:
            raise TypeError(f"paise must be int, not {type(self.paise).__name__}")
        if self.paise < 0:
            raise MoneyError("money cannot be negative")

    @classmethod
    def from_rupees_str(cls, text: str) -> Money:
        match = _RUPEES.fullmatch(text)
        if match is None:
            raise MoneyError(f"not a rupee amount: {text!r}")
        rupees, fraction = match.groups()
        return cls(int(rupees) * 100 + int((fraction or "").ljust(2, "0")))

    def __add__(self, other: object) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        return Money(self.paise + other.paise)

    def __sub__(self, other: object) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        return Money(self.paise - other.paise)

    def __str__(self) -> str:
        rupees, paise = divmod(self.paise, 100)
        return f"INR {rupees:,}.{paise:02d}"
