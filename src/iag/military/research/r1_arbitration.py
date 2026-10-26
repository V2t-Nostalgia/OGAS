# Vendored research source: .integration/military-research/military_operations/prototype/arbitration.py
# Source SHA256: 0337c5e158e8eb33eebd218f0c0a7d64c892c748185fd5d11fda281c61857aa7
# Adapted only for package-relative imports; see provenance.json.
"""Pure command-source arbitration. No native interception or dispatch occurs here.

Runtime must supply authenticated origin and complete target fleet IDs. A mixed
batch requires a proven native reconstruction path; filtering IDs in this model
alone does not make native reserialization safe.
"""
from dataclasses import dataclass
from enum import StrEnum

try:
    from .r1_domain import source_permission
except ImportError:
    from .r1_domain import source_permission

class Origin(StrEnum):
    HUMAN = 'human'
    MILITARY_LLM = 'military_llm'
    OGAS = 'ogas'
    NATIVE_AI = 'native_ai'
    UNKNOWN = 'unknown'

@dataclass(frozen=True)
class FleetLease:
    fleet_id: int
    state: str
    empire_kind: str
    human_override: bool = False

    def __post_init__(self):
        if type(self.human_override) is not bool:
            raise ValueError('Human override evidence must be boolean')
        if self.state not in {'ACTIVE_TASK', 'PENDING_FOR_TASK', 'IDLE'}:
            raise ValueError('Invalid control state')
        if self.empire_kind not in {'player', 'llm'}:
            raise ValueError('Invalid empire kind')

@dataclass(frozen=True)
class BatchDecision:
    disposition: str
    permitted_fleets: tuple[int, ...]
    denied_fleets: tuple[int, ...]
    manual_takeovers: tuple[int, ...]
    reason: str


def arbitrate(origin: Origin, targets: tuple[int, ...], leases: dict[int, FleetLease],
              *, target_set_complete: bool, native_split_verified: bool = False) -> BatchDecision:
    """Classify a batch without mutating leases or discarding valid members.

    'hold_unresolved' explicitly means a native integration blocker; it must not
    be presented as successful enforcement. Human takeover effects are applied
    only after the authentic human command has been admitted by the real engine.
    """
    if type(target_set_complete) is not bool or type(native_split_verified) is not bool:
        raise ValueError('Batch evidence flags must be boolean')
    if not targets or len(targets) != len(set(targets)):
        raise ValueError('Expected distinct nonempty fleet targets')
    if not target_set_complete or origin not in {Origin.HUMAN, Origin.MILITARY_LLM, Origin.OGAS, Origin.NATIVE_AI} or any(i not in leases for i in targets):
        return BatchDecision('hold_unresolved', (), (), (), 'Unknown origin or incomplete target/ownership evidence')
    allowed, denied, takeovers = [], [], []
    for fleet_id in targets:
        lease = leases[fleet_id]
        if lease.fleet_id != fleet_id:
            raise ValueError('Lease identity mismatch')
        permit = source_permission(origin, lease.state, empire_kind=lease.empire_kind,
                                   manual_override=lease.human_override)
        if permit is None:
            return BatchDecision('hold_unresolved', (), (), (), 'Unknown command provenance')
        if origin == Origin.HUMAN and permit:
            takeovers.append(fleet_id)
        (allowed if permit else denied).append(fleet_id)
    if allowed and denied:
        disposition = 'split_required' if native_split_verified else 'hold_unresolved'
        reason = 'Preserve allowed targets; native reconstruction must be verified before split dispatch'
    elif allowed:
        disposition, reason = 'allow', 'Source priority and fleet lease permit this command'
    else:
        disposition, reason = 'deny', 'Source cannot overwrite current fleet control'
    return BatchDecision(disposition, tuple(allowed), tuple(denied), tuple(takeovers), reason)
