from uuid import UUID, uuid4
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from ..system.gameDate import GameDate
from typing import Any
from ..events.base import Event

class EventChain(BaseModel):
    id:UUID = Field(default_factory=uuid4)
    event_chain:list[Event] = Field(default_factory=list)
    beginning_gamedate:GameDate | None = None
    terminal_date:GameDate | None = None
