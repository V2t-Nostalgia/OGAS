"""Errors raised by the military operation domain."""

from __future__ import annotations


class MilitaryError(ValueError):
    """The supplied military plan, observation, or command is invalid."""


class OperationNotFound(MilitaryError, KeyError):
    """No operation with the requested identifier exists for this session/country."""


class StateError(MilitaryError):
    """Durable military state is missing, corrupt, or belongs to another owner."""


class AuthorityError(MilitaryError):
    """The caller has not supplied enough authority for a native write."""


class UnsupportedCapability(MilitaryError):
    """The requested native capability has not been discovered or registered."""


class ExecutionAmbiguous(MilitaryError):
    """A command may have reached the game, so it must not be blindly retried."""
