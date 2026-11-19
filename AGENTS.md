# OGAS Development Rules

## Backend To Frontend Handoff

The single ongoing backend/frontend contract handoff is
`docs/integration/FRONTEND_BACKEND_HANDOFF.md`.

For every completed development turn that changes a frontend-facing backend
contract, update that document before the final response. This includes APIs,
request/response schemas, role and department ownership, model configuration,
tools/actions/permissions, execution/error semantics, entity identity, state,
events/notifications and persistence migrations. Do not create a competing
temporary frontend handoff document.

Each dated entry must identify:
- Backend modules and exact interfaces affected.
- Concrete before/after fields and behavior, with examples where useful.
- Required frontend actions.
- Backend verification performed and its limits.
- Frontend adaptation status and remaining work, separately from backend status.

The final response must proactively summarize frontend-facing changes and link
the handoff document. Do not wait for the user to ask. If a turn has no frontend
impact, no extra handoff entry or final-response announcement is required.

Backend completion does not establish frontend completion. During backend-only
work, do not modify frontend, Bridge or localization code unless the user
explicitly authorizes that scope. Preserve parallel changes; record the needed
adaptation for the frontend owner instead. Frontend work may update the same
handoff's completion status with its own verification evidence.

## Problem Resolution And Completion Reports

Resolve small, diagnosable issues autonomously: local defects, invalid fixtures,
clear contract mismatches and configuration errors. Investigate, fix and verify
within the authorized scope. A failure predating the current change is not a
reason to abandon in-scope work, deselect a test, weaken an assertion or ask for
routine approval. Follow fail-fast contracts; do not add arbitrary defaults,
exception swallowing, compatibility routes or retries merely to obtain a pass.

For a genuinely blocked issue or a decision requiring the user, explain directly:
- The exact affected feature/interface and observed error.
- Its effect on functionality, tests or execution.
- Confirmed cause, reproduction and attempted remedies.
- The specific missing external condition or product/architecture choice that
  prevents autonomous completion.
- Feasible options, their costs/tradeoffs and the technical recommendation.
- One explicit question stating what the user must decide.

Logs may be archived, but the final response must expose the concrete problem and
key evidence (error, test result or reproduction) without making the user search
logs. Phrases such as "historical issue", "known limitation", "evidence retained"
or "pending follow-up" are not a sufficient explanation.

At completion distinguish resolved/verified issues, unresolved issues that can
still be handled autonomously, and issues genuinely requiring user judgment.
Continue the second category within scope rather than handing it back because
it was pre-existing. Ask an explicit decision question for the third category.
If there is no decision required, report completion without empty risk caveats.
Frontend handoff obligations above continue to apply; backend completion does
not mean frontend adaptation is complete.

## Current Decision Ownership

Supreme Leader supplies macro strategy and can authorize one event/department/
discussion-bound consultation of at most two experts. Emergencies alone do not
authorize experts. Departments decide and finalize their own plans; experts are
advisers. There is no Coordinator decision role, model route or substitute agent.
Research belongs exclusively to Economy, not an independent Research agent.

Preserve PlanBook, Scheduler, Broker, Native validation, idempotency, unknown
outcome handling, authorized snapshot visibility and evidence provenance. Do not
reintroduce model-side Native candidate pagination. Do not start games, perform
Native writes or Push without task-specific authorization.
