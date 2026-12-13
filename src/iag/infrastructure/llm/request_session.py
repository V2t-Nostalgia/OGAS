"""Request resources owned by one synchronous role deliberation."""
import asyncio
import threading
from contextlib import AsyncExitStack, contextmanager
from dataclasses import dataclass, field

_local = threading.local()


@dataclass
class RoleSession:
    runner: asyncio.Runner
    cleanup: AsyncExitStack = field(default_factory=AsyncExitStack)
    clients: dict = field(default_factory=dict, repr=False)


def current_role_session() -> RoleSession | None:
    return getattr(_local, "session", None)


@contextmanager
def role_request_session():
    """Release keep-alive sockets and the role's event loop even on validation errors."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        # The sync facade already isolates calls made by asynchronous hosts.
        yield
        return
    previous = current_role_session()
    with asyncio.Runner() as runner:
        session = RoleSession(runner)
        _local.session = session
        try:
            yield
        finally:
            _local.session = previous
            if session.clients:
                runner.run(session.cleanup.aclose())

