# Research Is Economy Governance

Date: 2026-11-14. Source-only integration and frozen Model-only acceptance.
No game startup, Native write, deployment, production database migration or Push.

## Final Architecture

Economy is the sole research decision owner. Supreme sets macro outcomes;
Economy chooses technology routes, all three research fields, priorities and
cross-date research tasks. A technology benefiting military or diplomacy is
still an Economy decision. Other departments can communicate goals, not operate
an independent research model or scheduler.

Research remains a data domain and a set of tools/Native commands. Its actions
belong to `economy_governance`. Economy uses its existing model, authorized state,
tool discovery, PlanBook, Scheduler, Broker, Native validation and receipts.
Research events and failed task corrections route to Economy.

## Removed And Integrated

- Removed `AgentRole.RESEARCH`, `_run_research`, `harness/research.py`,
  `research_decision_mode`, `research_priorities`, deterministic selection and
  their independent plan/scheduling paths.
- Removed the `research_strategy` Application manifest, registration, package,
  `ResearchConversationAgent`, dedicated prompt, model routing, Control Center
  conversation, autonomous agent entry and release bundle entries.
- Moved the actual save-backed tools and their tests into
  `applications/economy_governance/research_tools.py` and
  `tests/test_research_tools.py`. No hidden agent call is involved.
- Economy's toolbox exposes research inspection directly, retains prepare and
  ordered stop/confirm/start execution safeguards, and accounts for research
  receipts without consuming the construction-only quota.
- Economy's conversation plan fact provider now includes `/research/...` and
  the last research execution result on the same pinned snapshot. This does not
  add research details to every ordinary empire-state response.
- Both the Harness responsibility text and Control Center's Chinese Economy
  prompt state the sole research ownership, including military-benefiting
  technologies; research reading is not described as a gated decision mode.
- Updated Application manifests, Native domain action ownership and reviewed
  start/stop action metadata to Economy. The C++ changes are owner declarations
  and their contract assertion, not command construction or Native validation.
- Removed Bridge's Research department card, deterministic/model toggle and
  related English/Chinese labels. Retained the research resource/status panel.
- Removed the experimental native UI's research contact and corrected its
  descriptor count. Existing fleet/other contacts remain.
- Updated current architecture, research and Broker documents and code map.
  Historical reports, captured requests, receipts and original source archive
  remain intact; they are not active compatibility routes.

The existing experimental research write/reselection flags control the legacy
session-proxy transport and permission to change an occupied slot. They do not
select a decision owner, model or department. Read-only research inspection is
available without enabling those write permissions. The web-research client is
also unrelated to technology decision ownership and remains unchanged.

## Explicit One-Time Migration

Implementation: `scripts/migration/research_ownership.py`.

Stop application workers before running the offline migration. For identified
deployment files, use:

```powershell
python scripts/migration/research_ownership.py --config PATH --database PATH
python scripts/migration/research_ownership.py --research-history OLD_DB --economy-history ECONOMY_DB
```

The first operation creates mandatory backups and an original-row audit, then
migrates typed ownership fields. Plan/node/intent IDs and terminal submitted
request/receipt bytes remain unchanged. Research summaries are archived, not
relabelled as fresh Economy opinions. Retired settings/model routes are removed.
Nonempty deterministic priorities require an explicit Economy directive rather
than an invented conversion.

The second operation reads the retired private store read-only, archives its
complete conversation/state records inside the Economy database, and transfers
campaign-bound work and compatible permissions. It does not inject the former
Research model conversation into Economy's live model history. Existing target
permission rows are also archived before combination. Identical import is a
no-op; conflicting owner records/scopes refuse atomically.

Retired Application plans have their condition paths moved from `/...` to
`/research/...`; observation caches are recomputed, while execution node state
and receipts remain. Unsettled/provisional work is refused before migration.
Simultaneous Economy/Research current plans, unknown executions and incompatible
permissions are reported, never silently merged, replayed or reauthorized.

Current runtime constructors reject retired model bindings, configuration,
active plans, conversation plan keys and permission owners. There is no alias,
legacy mode or fallback to the removed department. No production paths were
inferred or modified in this task; the repository contains deployment examples,
not an identified active local production database.

Existing deployed native binaries/manifests carrying the retired Application
owner must be rebuilt/refreshed with the updated declarations before deployment.
Old captured evidence must not be relabelled as current Native legality.

## Regression Results

- `regression04`: **1,438 passed, 28 skipped, 271 subtests passed**, 74.55 s.
  Covers Harness, Platform, Economy/Application, Native execution/state,
  Control Center, core persistence and model configuration.
  The skips are 27 opt-in Playwright/Chromium tests and one test requiring the
  `OGAS_REAL_SAVES` directory. No visual browser acceptance is claimed.
- Final focused ownership/accounting suite: **24 passed**, 6.80 s. Final Bridge
  route projection check: **10 passed, 1 skipped, 7 subtests passed**, 11.76 s;
  specifically asserts no Research department while research data remains.
- Final responsibility-prompt and conversation follow-up: **28 passed**, 10.95 s,
  including the added consistency assertion for both Economy entrypoints.
- Desktop Bridge Node tests: **90 passed**, 0 failed, 789.98 ms; includes
  English/Chinese key coverage.
- Capture-action generator `--check`: **25 action declarations consistent**.
- New-file Ruff checks pass. Existing broad-exception/import-style lint findings
  in the older conversation/toolbox files are recorded, not rewritten here.
- No local CMake/C++ compiler was available on PATH. A fresh native binary build
  and the C++ contract executable were **not** run; Python Native regressions and
  generated-declaration consistency are not a substitute for that build.

Targeted tests cover unique owner registration, rejection of retired modes,
research/technology events, cross-date due tasks, failure correction ownership,
restart non-duplication, explicit plan migration, conflicting plans/permissions,
unknown execution refusal, archived history import, new fact namespace, pinned
state consistency and research receipt accounting. The moved tool tests retain
research parsing, allowed candidates, reselection ordering and rejection checks.

Earlier collection/fixture failures and their logs remain under the evidence
directory. The optional Galaxy Meeting package was added to test PYTHONPATH for
the full suite; no diplomacy implementation was changed to conceal its missing
import in the initial run.

## Real Model Evidence

Model: existing DeepSeek Flash, reasoning effort low. Zero experts and no
coordinator. Input: retained real save observation and recorded Native research
offers in `semantic-selector-20261111-model01/fixture.json`. The source records
were captured minutes apart on the same game date, **not an atomic live frame**.
The experiment discloses this and treats legality as recorded evidence only.
Only the copied offer's typed Application owner is migrated; original data stays
unchanged. No Native service is connected.

| Run | Requests | Read tools | Input | Output | Total | Cached input | Uncached input | Model time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Initial ownership integration | 3 | 4 | 29,453 | 2,579 | 32,032 | 19,456 | 9,997 | 24.06 s |
| Final Economy responsibility prompt | 2 | 2 | 17,449 | 1,117 | 18,566 | 11,008 | 6,441 | 12.38 s |

Both runs autonomously queried capabilities/current recorded research offers,
selected `tech_society_1` using a returned instance handle, and produced a
structurally valid Economy plan. The second completed in 12.60 s end to end.
These two runs are not a controlled cost A/B and establish no general percentage
saving. Complete requests, responses, queries and plans are retained.

The plan passed production PlanBook preparation with an experiment-specific
recorded-offer validator, persisted, and was claimed after reopening the store.
Production ExecutionBroker checked the prepared ownership/authority/target and
used an explicitly simulated session backend. Its receipt says simulation-only,
no actual Native Post and no actual effect verification. Reopening the store
again did not dispatch the completed simulated task twice.

The first simulation fixture initially omitted a required authority field; no
backend had run. Its failure is retained. The saved model plan was reused to
complete that simulation, not regenerated to hide the failure. The final run
completed the entire simulated path directly. A separate initial import failure
before any model request is also preserved.

### Decision Quality Limits

Both models selected a recorded legal target, but their explanatory reasoning
was not fully correct. They interpreted missing progress as zero/empty and
asserted research-purpose distinctions not established by supplied definitions.
The final run still described a military-benefiting technology as outside Economy
despite the explicit opposite responsibility rule in its actual request.

These are retained model assertions, not game rules or backend routing facts.
The ownership/plan/receipt integration passes; these samples do **not** certify
strategic reasoning quality, live Native execution or research effects. There
is no hidden Research agent to compensate for the model. Improving unknown-value
interpretation is a separate evidence/decision-quality task, not permission to
restore the deleted department or replace model choices deterministically.

## Evidence Index

Root: `.runtime-evidence/research-economy-20261114/`.

- `preexisting.patch`, `source-before.tar.gz`: original dirty-tree protection.
- `task-delta.patch`, `baseline-changes.json`: task delta for archived source
  paths, not the whole preexisting worktree diff. Newly added files are listed in
  the implementation sections above.
- `regression01..04.*`, `targeted01.*`, `bridge-node.log`, `ruff01.log`: tests
  and preserved failures.
- `retired-identity-scan.txt`: remaining current-tree matches are explicit
  migration/rejection code, negative tests, frozen fixture adaptation and
  historical UI evidence, not executable decision routes.
- `architecture-runtime-inventory.txt`: actual runtime roles are supreme,
  economy, diplomacy, military and coordinator at the time of this research-only
  acceptance. Coordinator was subsequently removed; the current contract is in
  [Frontend/Backend Handoff](FRONTEND_BACKEND_HANDOFF.md). Applications are economy,
  fleet and etc. Both retired agent and deterministic selector module lookups
  return `None`.
- `model-1794661675191348300/`, `model-1794662574361600400/`: full wire, read
  evidence, persistent test databases and simulated receipts.
- `model-metrics.json`, `final_audit.py`: reproducible usage accounting and
  source-baseline comparison. API credential values are not recorded.

Unrelated frontend work, military/diplomacy/HIMA behavior, FTL validation and
Native command lifecycles were not redesigned or reset. No Push was performed.
