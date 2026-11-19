# Research Within Economy Governance

Frontend contracts and pending integration work are maintained only in
[Frontend/Backend Handoff](integration/FRONTEND_BACKEND_HANDOFF.md).

Research has one decision owner: Economy Department / `economy_governance`.
The Supreme Leader sets strategic outcomes, not individual technologies or slots.
Economy chooses technologies in all three fields, including military technologies,
and schedules research alongside construction and other economic work.

There is no Research Agent, model route, department cadence, deterministic
selector, independent conversation or research decision-mode setting.

## Data And Tools

`research_profiles.py` reads completed technologies, current projects, raw
progress, stored points, alternatives and native automation settings from the
authorized save. A saved date is not necessarily an ETA, and missing progress is
unknown, not zero. Current research is distinct from completed technology.
Rule definitions enrich evidence; they do not manufacture legal candidates.

`economy_governance/research_tools.py` provides state inspection and the existing
legacy session-proxy prepare/execute tools directly inside the Economy toolbox.
Its experimental write/reselection permissions remain transport safety controls,
not switches between decision owners. Read-only inspection does not require write
permission. Existing stop/confirm/start ordering and failure receipts remain.

The Native route discovers current `start_research` / `stop_research` instances
with Economy authority. Economy plans enter the same PlanBook, Scheduler and
Broker as its other tasks. Execution requires current identity, permissions and
Native validity. Research failures and condition changes wake Economy; they never
invoke another decision department. No model-side action candidate pagination is
introduced.

## Persistence And Migration

Old configurations and active ownership records are rejected explicitly, rather
than interpreted as a legacy mode. Use the offline
`scripts/migration/research_ownership.py` after stopping application workers.
It backs up changed databases/configuration, archives original rows, preserves
plan/node/intent identities and does not replay submitted operations.

Unsettled executions, conflicting current plans, incompatible permission scopes
and nonempty deterministic priority lists require explicit evidence-based
resolution. They are not silently merged. Retired private conversation history
can be imported as audit evidence into the Economy store, with transferable
campaign-bound plans and permissions; old model opinions are not reassigned as
new Economy instructions. Historical reports and original receipts remain intact.

See `integration/RESEARCH_ECONOMY_INTEGRATION_20261114.md` for verification and
deployment limitations. Offline/simulated receipts do not establish live Native
execution.
