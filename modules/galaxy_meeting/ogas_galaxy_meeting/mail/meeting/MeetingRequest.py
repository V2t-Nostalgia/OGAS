from ...mail.base import Mail
from pydantic import BaseModel
from enum import IntEnum
from typing import Literal

class MeetingRequestUrgencyLevel(IntEnum):
    Emergency = 0
    High = 1
    Normal = 2

class MeetingRequest(Mail):
    mailType:Literal["Meeting_request"] = "Meeting_request"
    urgency:MeetingRequestUrgencyLevel = MeetingRequestUrgencyLevel.Normal
