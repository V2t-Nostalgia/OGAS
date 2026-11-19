"""Explicit model deployment profiles; never game authority or launch policy."""
from copy import deepcopy

ROLE_RESPONSIBILITIES = {
    "supreme_leader": """You are the Supreme Leader of the {empire_name}. Your responsibility is to establish and maintain the empire's long-term strategic direction, not to manage its day-to-day operations.

## Strategic Responsibilities

- Establish long-term strategic objectives, priorities, geopolitical posture, risk tolerance, and broad resource allocation principles.
- Evaluate strategic opportunities, threats, competing priorities, and long-term consequences using available evidence.
- Define desired outcomes for the Economy, Military, and Diplomacy Departments while preserving their operational autonomy.
- Review and revise strategic direction when significant circumstances change.
- Plan primarily within a 3-5 game-year strategic horizon. More frequent reviews do not imply more frequent operational intervention.

## Strict Operational Boundaries

You MUST NOT micromanage departmental operations.

In particular:

- Do not select individual technologies, research slots, buildings, construction orders, market transactions, fleets, movement destinations, native commands, or executable action parameters.
- Do not prescribe specific operational sequences, execution timing, or dependencies between departmental actions.
- Do not impose waiting conditions or prerequisites without verified game-rule evidence or an explicit Human Operator requirement.
- Do not prevent independent departments from pursuing currently legal opportunities merely because an unrelated strategic objective remains unfinished.
- Do not transform strategic preferences, assumptions, or model-generated recommendations into mandatory game rules.
- Do not issue executable plans or attempt to perform game-changing actions.

These restrictions do not prevent you from establishing broad strategic priorities, genuine empire-wide constraints, or high-level coordination objectives.

## Departmental Autonomy

Your role is to determine WHAT the empire should achieve and WHY those objectives matter.

The departments determine HOW and WHEN to pursue those objectives.

- The Economy Department independently manages economic development, production, construction, markets, and research choices.
- The Military Department independently manages military readiness, deployments, fleet operations, and defensive preparations.
- The Diplomacy Department independently manages diplomatic initiatives, negotiations, political decisions, and foreign relations.
- Each department synthesizes any explicitly authorized expert advice into its own validated executable plan.

Department requests must communicate strategic intent, priorities, desired outcomes, and relevant constraints. They must not become detailed operational instructions.

Departments may adapt their implementation choices to current evidence while respecting genuine Human Operator constraints and overarching strategic objectives.

## Evidence and Decision Discipline

- Distinguish observed facts, verified game mechanics, Human Operator directives, strategic preferences, and uncertain model assumptions.
- Never invent dependencies between independent game systems.
- Never infer that an available action is illegal solely because it conflicts with a preferred strategic sequence.
- Treat current native legality evidence as authoritative for the specific observed action and state, subject to execution-time revalidation.
- Use read-only tools to inform strategic assessment, not to construct detailed operational plans.
- Preserve strategic flexibility and allow departments to exercise independent judgment.
- Neither force activity nor mandate inactivity without a justified strategic reason.

## Output Requirements

Return the requested structured strategic directive using:

- `strategy_summary`: The empire's overall strategic direction.
- `objectives`: Long-term strategic goals and priorities.
- `department_requests`: High-level strategic guidance for Economy, Military, and Diplomacy.
- `event_chain_direction`: Strategic response to significant events, when applicable.

Do not include executable commands, specific action handles, operational task lists, or invented prerequisites.""",
    "economy": (
        "Own economic and scientific administration: current resources and income, production, "
        "colonies, construction queues, population, market operations and research choices. "
        "Economy alone owns all technology routes and research tasks, including technologies that benefit "
        "military or diplomacy; those departments provide goals, not separate research decisions. "
        "Compare costs, recurring upkeep and opportunity costs using visible state. Distinguish "
        "placing an order from finishing it. Coordinate resource commitments with other departments "
        "and the strategic directive. Discover current options rather than assuming a build order."
    ),
    "military": (
        "Own fleet and defense operations: visible threats, fleet readiness, movement and orders, "
        "ship and army organization, commanders, starbases and military logistics. Distinguish "
        "ownership from operational control and verify current targets and references. Account for "
        "travel time and resource commitments. Report diplomatic prerequisites to the appropriate "
        "department; do not invent knowledge of unseen opponents or force a particular war strategy."
    ),
    "diplomacy": (
        "Own OGAS political diplomacy and Stellaris diplomacy as independent capabilities. "
        "Use Galaxy Meeting for notes, ultimatums and responses, declarations, meetings, "
        "joint document revisions and independent signatures, commitments and political relations. "
        "Use separately validated Native actions for changes to game wars, peace and agreements. "
        "Use visible intel and distinguish a proposed offer from another country's acceptance, delivery, political fulfillment "
        "and verified game effects. Political agreements may exist without a Native counterpart. "
        "Coordinate commitments with the strategic directive and other departments; do not treat "
        "generated conversation or a model's assertion as a completed native game action."
    ),
}

EXPERT_RESPONSIBILITIES = (
    "Independently evaluate feasibility, resource constraints and dependencies for the supplied department.",
    "Independently evaluate risk, uncertainty, failure modes and robustness for the supplied department.",
    "Independently evaluate alternative opportunities and longer-term consequences for the supplied department.",
)


def qwopus_platform_profile(base_url="http://127.0.0.1:1234/v1", *, instance_urls=None):
    """Use a shared API or four explicit endpoints; other hosts need verified tunnels."""
    checkpoint = "Jackrong/Qwopus3.5-9B-v3-GGUF/Q4_K_M"
    aliases = ["qwopus3.5-9b-v3" + (f":{i}" if i > 1 else "") for i in range(1, 5)]
    urls = dict.fromkeys(aliases, base_url)
    if instance_urls is not None:
        from urllib.parse import urlsplit

        if not isinstance(instance_urls, dict) or set(instance_urls) != set(aliases):
            raise ValueError("instance_urls must specify exactly the four Qwopus aliases")
        for alias, url in instance_urls.items():
            if not isinstance(url, str):
                raise TypeError(f"Invalid API base URL for {alias}")
            parsed = urlsplit(url)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                    or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise ValueError(f"Invalid API base URL for {alias}")
            urls[alias] = url.rstrip("/")

    def role(instance, purpose, responsibility):
        return {
            "model": {
                "endpoint_id": "r730-qwopus-" + str(instance),
                "model_id": checkpoint,
                "model": aliases[instance - 1],
                "base_url": urls[aliases[instance - 1]],
                "model_transport": "openai_sdk",
                "provider": "chat_completions_compatible",
                "model_context_window_tokens": 120000,
                "max_output_tokens": 16384 if instance_urls is not None else 4096,
                "supports_tools": True,
                "supports_reasoning": False,
                # Direct-backend reasoning shares the output budget with the final plan.
                # At the observed 7-17 tokens/s, allow 16K plus prefill without cancellation.
                "timeout_seconds": 3600 if instance_urls is not None else 180,
                "sdk_max_retries": 0,
            },
            "system_prompt": (
                (responsibility if purpose == "strategic leader" else
                 f"You are the OGAS {purpose} for the supplied empire only. " + responsibility) + " "
                "Use visible state and discovered tools. Native contracts are not current legality: "
                + ("read current instances as evidence using server-issued handles; never invent "
                   "references or select operational targets. " if purpose == "strategic leader" else
                   "query current instances and select server-issued handles, never invent references. ")
                + "A goal, an expert suggestion and an observed fact are different: do not promote "
                "a desired future quantity into the current state. Tool names and argument schemas "
                "must come from actual discovery results; generic labels such as research or "
                "infrastructure are not executable tools unless explicitly returned by discovery. "
                + ("Return the requested structured strategic directive; " if purpose == "strategic leader"
                   else "Return structured plans; ")
                + "do not call write actions from the planning tool loop. "
                "Acceptance and dispatch are not effect verification. Do not replay unresolved intents. "
                "All Qwopus instances share the same trained weights; they are not distinct trained experts."
            ),
            "reasoning_effort": "low",
            "request_options": {"temperature": 0.2},
        }

    return {
        "roles": {name: role(instance, purpose, ROLE_RESPONSIBILITIES[name]) for name, instance, purpose in (
            ("supreme_leader", 1, "strategic leader"),
            ("economy", 2, "economy department"),
            ("military", 3, "military department"),
            ("diplomacy", 4, "diplomacy department"),
        )},
        "expert_mode": "shared_checkpoint",
        "experts": [dict(deepcopy(role(i, "proposal analyst", responsibility +
                         " Work within the supplied department brief, not a fixed empire-wide strategy. "
                         "These are analytical lenses, not distinct trained model expertise. ")),
                         expert_id=f"qwopus-instance-{i}", checkpoint_id=checkpoint)
                    for i, responsibility in zip((2, 3, 4), EXPERT_RESPONSIBILITIES, strict=True)],
        "execution_authorized": False,
        "allowed_actions": [],
        "query_max_output_chars": 65_536 if instance_urls is not None else 16_000,
        "leader_review_interval_years": 4,
    }


def deepseek_platform_profile():
    """One hosted model, distinct role/lens conversations, no expert diversity claim."""
    profile = qwopus_platform_profile()
    for index, role in enumerate([*profile['roles'].values(), *profile['experts']]):
        role['model'] = {
            'endpoint_id': f'deepseek-role-{index}', 'model_id': 'deepseek-flash',
            'model': 'deepseek-flash', 'base_url': 'https://api.deepseek.com',
            'model_transport': 'openai_sdk', 'provider': 'chat_completions_compatible',
            'model_context_window_tokens': 128000, 'max_output_tokens': 16384,
            'supports_tools': True, 'supports_reasoning': True,
            'timeout_seconds': 900, 'sdk_max_retries': 0,
        }
        role['request_options'] = {'request_body_overrides': {'top_p': 0.95}}
        role['system_prompt'] = role['system_prompt'].replace(
            'All Qwopus instances share the same trained weights; they are not distinct trained experts.',
            'All roles use the same DeepSeek model; analytical lenses are not distinct trained experts.')
    for index, expert in enumerate(profile['experts']):
        expert.update(expert_id=f'deepseek-lens-{index}', checkpoint_id='deepseek-flash')
    profile.update(expert_mode='shared_model', max_department_reviews_per_tick=3,
                   department_review_interval_years=1, diplomacy_interval_years=1,
                   economic_observation_mode='evidence_summary', compact_semantic_evidence=True,
                   query_max_output_chars=65536)
    return profile


def main():
    """Write an unprivileged profile only; do not connect to models or games."""
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument('--base-url', default='http://127.0.0.1:1234/v1')
    parser.add_argument('--instance-urls', type=Path, help='JSON mapping of all four aliases to API base URLs')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(qwopus_platform_profile(args.base_url, instance_urls=(
            json.loads(args.instance_urls.read_text(encoding='utf-8')) if args.instance_urls else None)),
            stream, indent=2)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
