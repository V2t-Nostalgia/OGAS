"""Coverage of the existing strategic graph, not a replacement pathfinder."""


def navigation_coverage():
    return {
        'graph_modes': ['hyperlane'],
        'automatic_navigation_unresolved': {
            'gateway': 'Current endpoints, activation and country access are not bound to a native route query.',
            'wormhole': 'Current endpoint pairing, exploration and passage permission are unverified.',
            'l_gate': 'Current activated network and exit/access semantics are unverified.',
            'hyper_relay': 'Current relay eligibility and traversal time are unverified; no synthetic shortcut is added.',
        },
        'active_movement_unresolved': {
            'jump_drive': 'Requires a separately qualified order, current range, cooldown and combat-effect evidence.',
            'quantum_catapult': 'Requires a separately qualified launch, access, range, scatter and recovery evidence.',
        },
        'route_scope': 'Observed hyperlane topology with existing border, risk and task constraints; not all FTL routes.',
        'no_path_meaning': 'No route in this observed graph; other movement modes remain unknown.',
        'travel_time_days': None,
        'timing_quality': 'Hyperlane jumps are hop counts, not elapsed time or arrival estimates.',
        'coordination_quality': 'Existing force/corridor allocation is not proof of synchronized multi-fleet arrival.',
        'execution_policy': 'A strategic route is not an executable offer; current Native validation is required.',
    }
