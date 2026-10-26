"""Production military operation domain for OGAS.

Public service surface:

    MilitaryService.map/status/create/edit/release/tick

Research algorithms are vendored under iag.military.research and attributed in
provenance.json. No native command is sent without an explicit executor and
ExecutionAuthority.
"""

from .adapter import SaveWorldAdapter
from .allocation import AllocationResult, OperationAllocator
from .broker import (
    ControlHandoffRequest,
    ExecutionOutcome,
    NativeBrokerAdapter,
)
from .control import (
    ControlOwner,
    ControlState,
    FleetControl,
    native_ai_may_execute,
    ogas_may_execute,
    source_permission,
)
from .errors import (
    AuthorityError,
    ExecutionAmbiguous,
    MilitaryError,
    OperationNotFound,
    StateError,
    UnsupportedCapability,
)
from .formation import deployment_suggestions
from .model import (
    ArmyGroupSpec,
    CampaignDirection,
    CommandKind,
    CommandState,
    FleetState,
    GroupOperationalState,
    GroupRole,
    MilitaryWorldView,
    ObservedGraph,
    OperationPlan,
    OperationTaskSpec,
    StrategicIntent,
    TaskRole,
)
from .service import MilitaryService
from .state import (
    CommandRecord,
    DurableMilitaryStore,
    GroupRuntime,
    MilitaryState,
    OperationProgress,
    OperationRecord,
    Reservation,
)

__all__ = [
    "AllocationResult",
    "ArmyGroupSpec",
    "AuthorityError",
    "CampaignDirection",
    "CommandKind",
    "CommandRecord",
    "CommandState",
    "ControlHandoffRequest",
    "ControlOwner",
    "ControlState",
    "DurableMilitaryStore",
    "ExecutionAmbiguous",
    "ExecutionOutcome",
    "FleetControl",
    "FleetState",
    "GroupOperationalState",
    "GroupRole",
    "GroupRuntime",
    "MilitaryError",
    "MilitaryService",
    "MilitaryState",
    "MilitaryWorldView",
    "NativeBrokerAdapter",
    "ObservedGraph",
    "OperationAllocator",
    "OperationNotFound",
    "OperationPlan",
    "OperationProgress",
    "OperationRecord",
    "OperationTaskSpec",
    "Reservation",
    "SaveWorldAdapter",
    "StateError",
    "StrategicIntent",
    "TaskRole",
    "UnsupportedCapability",
    "deployment_suggestions",
    "native_ai_may_execute",
    "ogas_may_execute",
    "source_permission",
]
