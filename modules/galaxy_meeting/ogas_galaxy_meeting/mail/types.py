from pydantic import Field,TypeAdapter
from typing import Annotated
from ..mail.meeting.MeetingRequest import MeetingRequest
from ..mail.base import Mail
from ..mail.diplomacy.DiplomaticNote import (
    MessageNote,
    ProposalNote,
    ResponseNote,
    DeclarationNote,
    UltimatumNote,
    JointPublicationNote,
)

DiplomaticMail = Annotated[MessageNote
                           |ProposalNote
                           |ResponseNote
                           |DeclarationNote
                           |UltimatumNote
                           |JointPublicationNote,Field(discriminator="msgType")]

Anymail = Annotated[Mail
                    |MeetingRequest
                    |DiplomaticMail,Field(discriminator="mailType")]

mail_adaptor = TypeAdapter(Anymail)
