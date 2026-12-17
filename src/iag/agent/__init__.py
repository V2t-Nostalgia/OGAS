"""A plain agent harness: persistent sessions, a tool loop, streamed events.

Nothing in this package knows about a game. A session is one durable conversation; a turn
appends an input, lets the model answer and call tools until it stops, and records every
message. The platform supplies the system prompt, the tools and the model.
"""

from iag.agent.events import EventLog
from iag.agent.runtime import AgentRuntime
from iag.agent.session import AgentSession, ModelBinding, TurnResult
from iag.agent.tools import Tool, ToolCall

__all__ = ["AgentRuntime", "AgentSession", "EventLog", "ModelBinding", "Tool", "ToolCall", "TurnResult"]
