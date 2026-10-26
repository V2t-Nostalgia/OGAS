from uuid import UUID, uuid4
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from ..system.gameDate import GameDate
from typing import Any
from datetime import datetime, timezone

class Event(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    subject:str
    content:str
    gamedate:GameDate | None = None
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    sources_ref:list[Any] = Field(default_factory=list)
