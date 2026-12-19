"""Embedded Galaxy Meeting diplomacy module."""

from .service import GalaxyMeetingService, create_service

__all__ = ["GalaxyMeetingService", "create_service"]
# Ships inside the OGAS release and carries its version (kept equal by a test).
__version__ = "0.6.1.00"
