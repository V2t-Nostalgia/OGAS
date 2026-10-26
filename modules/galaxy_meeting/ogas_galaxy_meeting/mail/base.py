from uuid import UUID, uuid4
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

class PoliticalEntityRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uuid:UUID = Field(default_factory=uuid4)
    name:str
    mxid:str

def entity_refs(value: PoliticalEntityRef | list[PoliticalEntityRef]) -> list[PoliticalEntityRef]:
    """Treat both legacy single-entity and multi-entity mail fields uniformly."""
    return value if isinstance(value, list) else [value]


class RoomSession(BaseModel):
    room : str

class Mail(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID = Field(default_factory=uuid4)
    mailType : Literal["mail"] = "mail"
    fromPoliticalEntityRef: PoliticalEntityRef | list[PoliticalEntityRef]
    toPoliticalEntityRef: PoliticalEntityRef | list[PoliticalEntityRef]
    selectedRoom : RoomSession
    content:str
    replyTo: UUID | None = None
