"""Optional original-intent conditions on the existing bound-movement lane.

This transport type does not authorize a move or enable the production intent
registry. Deadlines use the same host QPC clock as Native market conditions.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class NativeMoveConditions:
    intent_id: str
    fleet_id: int
    expected_origin: int
    destination_system_id: int
    allow_replace_order: bool
    decision_date: int
    valid_through_date: int
    deadline_qpc_ticks: int

    def __post_init__(self):
        if not isinstance(self.intent_id, str) or not re.fullmatch(r"intent-[0-9a-f]{64}", self.intent_id):
            raise ValueError("invalid_move_intent_conditions:intent_id")
        for field in ("fleet_id", "expected_origin", "destination_system_id",
                      "decision_date", "valid_through_date", "deadline_qpc_ticks"):
            value = getattr(self, field)
            maximum = ((1 << 63) - 1 if field == "deadline_qpc_ticks" else
                       (1 << 32) - 1 if field.endswith("date") else (1 << 32) - 2)
            if type(value) is not int or not 0 <= value <= maximum:
                raise ValueError("invalid_move_intent_conditions:" + field)
        if (type(self.allow_replace_order) is not bool or self.deadline_qpc_ticks == 0
                or self.expected_origin == self.destination_system_id
                or self.decision_date > self.valid_through_date):
            raise ValueError("invalid_move_intent_conditions")

    @property
    def request_id(self) -> str:
        return "request-" + self.intent_id[7:]

    def to_wire(self) -> str:
        return ";".join(map(str, (
            "move_intent_v1", self.intent_id, self.fleet_id, self.expected_origin,
            self.destination_system_id, int(self.allow_replace_order),
            self.decision_date, self.valid_through_date, self.deadline_qpc_ticks,
        )))
