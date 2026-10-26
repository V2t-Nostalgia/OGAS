"""Military application seam into the existing OGAS Broker, not a new executor.

Imports the pinned OGAS contracts. Callers supply player-derived authority and a
verified current-world snapshot; the offline editor never creates either. This
module does not connect to Runtime, launch a process, inject code, or mark effects.
"""
from dataclasses import dataclass
from iag.stellaris.execution.action_registry import MoveFleetTarget, BackendId
from iag.stellaris.execution.broker import (
    PreparedAction, CandidateIdentity, SourceSnapshot, ExecutionAuthority,
    BrokerCapabilities,
)

class IntegrationBlocked(RuntimeError):
    pass

@dataclass(frozen=True)
class LiveWorldBinding:
    game_version: str
    game_build_id: str
    runtime_build_id: str
    session_id: str
    mode: str
    actor_country_id: int
    snapshot: SourceSnapshot

    def validate(self):
        if self.game_version != '4.5.2':
            raise IntegrationBlocked('This military prototype targets Stellaris 4.5.2 only')
        if not self.game_build_id or self.runtime_build_id != self.game_build_id:
            raise IntegrationBlocked('Exact game/Runtime build identity not established')
        if not self.session_id:
            raise IntegrationBlocked('Missing live session identity')
        if self.mode != 'single_player':
            raise IntegrationBlocked('Multiplayer or unknown mode cannot authorize military writes')
        if self.actor_country_id < 0:
            raise IntegrationBlocked('Unknown actor')


def prepare_move(*, request_id: str, intent_id: str, fleet_id: int,
                 destination_system_id: int, authority: ExecutionAuthority,
                 world: LiveWorldBinding, capabilities: BrokerCapabilities) -> PreparedAction:
    world.validate()
    if authority.application_id != 'fleet_operations':
        raise IntegrationBlocked('Use existing fleet_operations Application authority')
    if not authority.execution_authorized or authority.actor_country_id != world.actor_country_id:
        raise IntegrationBlocked('Explicit actor authority missing or mismatched')
    if 'move_fleet' not in authority.granted_action_types:
        raise IntegrationBlocked('Move not granted')
    matches = [t for t in capabilities.tools if t.action_type == 'move_fleet'
               and t.action_version == 1 and t.application_id == 'fleet_operations'
               and t.backend_id == BackendId.NATIVE_RUNTIME and t.execution_ready]
    if not matches:
        raise IntegrationBlocked('Loaded Broker does not expose execution-ready native move_fleet.v1')
    target = MoveFleetTarget(fleet_id=fleet_id,destination_system_id=destination_system_id)
    return PreparedAction(
        request_id=request_id, action_intent_id=intent_id,
        application_id='fleet_operations', action_type='move_fleet', action_version=1,
        target=target, candidate=CandidateIdentity.for_target(intent_id,target),
        source_snapshot=world.snapshot, authority=authority,
    )


def submit_once(broker, prepared: PreparedAction):
    """Delegate exactly once. Preserve result/exception; NEVER auto retry timeout.

    The real Broker still validates candidate freshness, ownership, permissions
    and native support. Its returned acceptance is not a movement effect. Until
    end-to-end live evidence exists, this helper is only contract-tested.
    """
    return broker.execute(prepared)
