"""Stellaris GameDate arithmetic using its fixed 360-day calendar."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

_DATE_RE = re.compile(r"^\s*(\d{1,6})[.:-](\d{1,2})[.:-](\d{1,2})\s*$")


def _ordinal(year: int, month: int, day: int) -> int:
    return (year * 12 + (month - 1)) * 30 + (day - 1)


@dataclass(frozen=True, slots=True, order=True)
class GameDate:
    """One valid day in Stellaris' twelve 30-day months."""

    year: int
    month: int
    day: int

    def __post_init__(self) -> None:
        if self.year < 1:
            raise ValueError("Game year must be positive.")
        if not 1 <= self.month <= 12:
            raise ValueError("Game month must be between 1 and 12.")
        if not 1 <= self.day <= 30:
            raise ValueError("Game day must be between 1 and 30.")

    @classmethod
    def parse(cls, value: GameDate | str | date) -> GameDate:
        if isinstance(value, cls):
            return value
        if isinstance(value, date):
            return cls(value.year, value.month, min(value.day, 30))
        match = _DATE_RE.fullmatch(str(value))
        if match is None:
            raise ValueError(f"Unsupported GameDate: {value!r}")
        return cls(*(int(part) for part in match.groups()))

    @classmethod
    def from_ordinal(cls, value: int) -> GameDate:
        if value < 0:
            raise ValueError("GameDate ordinal cannot be negative.")
        year_index, day_index = divmod(value, 360)
        month_index, day = divmod(day_index, 30)
        return cls(year_index, month_index + 1, day + 1)

    @property
    def ordinal(self) -> int:
        return _ordinal(self.year, self.month, self.day)

    @property
    def month_index(self) -> int:
        return self.year * 12 + self.month - 1

    def add_days(self, days: int) -> GameDate:
        return GameDate.from_ordinal(self.ordinal + int(days))

    def add_months(self, months: int) -> GameDate:
        target = self.month_index + int(months)
        year, month_zero = divmod(target, 12)
        return GameDate(year, month_zero + 1, self.day)

    def start_of_month(self) -> GameDate:
        return GameDate(self.year, self.month, 1)

    def end_of_month(self) -> GameDate:
        return GameDate(self.year, self.month, 30)

    def start_of_year(self) -> GameDate:
        return GameDate(self.year, 1, 1)

    def days_until(self, other: GameDate | str) -> int:
        return GameDate.parse(other).ordinal - self.ordinal

    def __str__(self) -> str:
        return f"{self.year:04d}.{self.month:02d}.{self.day:02d}"


@dataclass(frozen=True, slots=True)
class DueSpec:
    """A durable absolute date or month-end expression."""

    kind: str
    year: int | None = None
    month: int | None = None
    day: int | None = None

    @classmethod
    def parse(cls, value: DueSpec | GameDate | str | None) -> DueSpec:
        if isinstance(value, cls):
            return value
        if value is None:
            return cls("immediate")
        if isinstance(value, GameDate):
            return cls("at", value.year, value.month, value.day)
        rendered = str(value).strip().lower()
        if rendered in {"immediate", "now"}:
            return cls("immediate")
        month_end = re.fullmatch(
            r"\s*(\d{1,6})[.:-](\d{1,2})[.:-](?:month_end|month-end)\s*",
            rendered,
        )
        if month_end:
            year, month = (int(part) for part in month_end.groups())
            GameDate(year, month, 1)
            return cls("month_end", year, month)
        parsed = GameDate.parse(rendered)
        return cls("at", parsed.year, parsed.month, parsed.day)

    def resolve(self, current: GameDate | str) -> GameDate:
        if self.kind == "immediate":
            return GameDate.parse(current)
        if self.kind == "month_end":
            assert self.year is not None and self.month is not None
            return GameDate(self.year, self.month, 30)
        if self.kind == "at":
            assert self.year is not None and self.month is not None
            assert self.day is not None
            return GameDate(self.year, self.month, self.day)
        raise ValueError(f"Unsupported due specification: {self.kind!r}")

    def to_dict(self) -> dict[str, int | str | None]:
        return {
            "kind": self.kind,
            "year": self.year,
            "month": self.month,
            "day": self.day,
        }
