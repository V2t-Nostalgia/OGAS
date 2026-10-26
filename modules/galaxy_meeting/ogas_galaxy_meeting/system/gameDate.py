from pydantic import BaseModel, Field
from functools import total_ordering

@total_ordering
class GameDate(BaseModel):
    year: int = Field(ge=0)
    month: int = Field(ge=1, le=12)
    day: int = Field(ge=1, le=30)

    def ordinal(self) -> int:
        return self.year * 360 + (self.month - 1) * 30 + self.day - 1

    def days_since(self, other: "GameDate") -> int:
        return self.ordinal() - other.ordinal()

    def add_days(self, days: int) -> "GameDate":
        ordinal = self.ordinal() + days
        year, remainder = divmod(ordinal, 360)
        month, day = divmod(remainder, 30)
        return GameDate(year=year, month=month + 1, day=day + 1)

    def _key(self):
        return (
            self.year,
            self.month,
            self.day
        )

    def __lt__(self, other):
        if not isinstance(other, GameDate):
            return NotImplemented

        return self._key() < other._key()

    def __eq__(self, other):
        if not isinstance(other, GameDate):
            return NotImplemented

        return self._key() == other._key()
