# Frontend / Backend Handoff

## 2026-12-17 · OGAS v0.6.0.01 · 照会继承与星图查询

- `History.mail_ancestors` 沿检查点父链找出各分支的存档边界。`PlatformService.diplomacy` 启动时由 `DiplomacyAdapter.inherit_mail` 合并边界前已送达的照会和回执，保留当前分支新信。兼容 v0.6.0 旧存档。原有照会 ID、replyTo 和查看权限保持不变，不重放发送队列。
- `ObservationSource.galaxy_map` 和 Agent 工具 `galaxy_map` 支持 `adjacent_to`、`direction`、`feature`。例如 `{"adjacent_to":342,"direction":"SE"}` 按默认视角查东南一跳。`map_known` 与 `discovered`、`surveyed` 分开，地图可见的未探索星系提供名称、星体类别和 `map_features`。玩家与部门共用的 `system` 查询可搜索 L 星门。未勘测天体详情仍按原权限过滤。
- 前端沿用现有照会和星图接口，无需迁移。桌面显示版本为 0.6.0.01，npm 元数据为 0.6.0+hotfix.01，沿用稳定版目录。前端测试 448 项通过。
- 后端验证覆盖旧库副本合并、同日回档、重复启动、权限和模型精简结果。真实存档验证了未探索 L 星门定位。未改动正在运行的游戏。

## 2026-12-17 · OGAS v0.6.0 · 正式版动作与授权

- 后端 `native_editions.read_package` 校验 4.6.2 正式清单，`PlatformService._release_desktop_actions` 返回 160 个玩家帝国动作。原有的 71 项桌面记录与 89 项隔离游戏记录分别保留。授权页列出 159 个单项动作，`select_event_option` 继续按类别授权。
- 桌面端使用稳定通道和独立数据目录 `ogas-desktop`。自动暂停与动作清单均独立于候选构建开关。适配包状态按实际 Edition 显示，缺报价时仍显示具体动作。
- 前端已同步。HTTP 路径与字段保持不变。安装包适配 Stellaris 4.6.2 Windows Steam 27144646。

This is the single maintained handoff for frontend-facing backend changes.
Append dated entries; update frontend completion here with evidence. Do not infer
frontend completion from backend tests. The root `AGENTS.md` requires an update
and a proactive final-response summary on every relevant development turn.

Historical experiment reports retain their original role labels and results;
they are not current product contracts. This document and the current source
define the active role/configuration contract.

**Current frontend status (2026-11-14): official Bridge adaptation is complete
for the contracts below.** The final dated frontend acceptance entry supersedes
the earlier backend-only "frontend pending" observations, which remain as history.

## 2026-11-15: Process-Wide Multiplayer Autonomy Lock

Backend integration: `platform/session_policy.py`, `platform/service.py`,
`platform/execution.py`, `harness/runtime.py`, `harness/storage.py`,
`execution/native_runtime.py` and Native `multiplayer_guard`, `runtime`,
`research_session`, `GameApi::PostCommand`. No frontend, Bridge or localization
source was changed. Frontend adaptation for this entry is **not completed**.

- Settings now default `autonomy_enabled` to true when absent. This preference
  does not grant execution: an installed, healthy Native guard must confirm
  single-player state, and existing country/Broker authorization still applies.
- Native read-only `inspect_multiplayer_guard` returns the following contract;
  Platform native status includes it as `multiplayer_guard`:

```json
{"schema":"ogas.multiplayer_guard.v1","installed":true,
 "sticky_locked":true,"write_allowed":false,
 "reason":"multiplayer_host_attempt","process_id":12345,
 "process_start_ticks":"67890"}
```

- Session policy adds `sticky_locked` and `process_identity` (PID/start-ticks).
  Treat identity as a pair, not PID alone. Host/Join/Lobby or other confirmed
  multiplayer entry latches the entire game process, not one empire. Failure
  to establish a reliable guard rejects autonomy; it is not single-player proof.
- Frontend must show the blocking reason, disable autonomous execution controls
  across empires, and distinguish the saved autonomy preference from currently
  permitted execution. Do not offer an unlock action: disconnecting, returning
  to menu, changing sessions or reconnecting the Bridge does not clear the lock.
  A new game process needs fresh guard/authority and a new Harness lifecycle.
- Pending unclaimed work becomes cancelled; already claimed or uncertain work
  remains subject to reconciliation and must not be represented as safely
  unsubmitted or replayed. An interrupted model response cannot install a plan
  after Harness revocation. Native final Post shares the hook's admission mutex;
  a rejected Post retains caller ownership of its command.
- The Windows Native caller now honors a rejected `GameApi::PostCommand`
  return: it destroys the still-owned command and reports the guard rejection,
  rather than recording `posted`. No Windows guard support is implied; an
  unsupported identity still fails closed. Frontend must retain the distinction
  between rejection before transfer and an uncertain operation already posted.
- Linux exact 4.5.2/4.5.4 guards are qualified. Other platform/build combinations
  without a matching guard remain fail-closed, not silently multiplayer-safe.
- Write admission now performs a fresh Native check; the display status cache is
  not an execution permit. This also covers direct human OGAS diplomacy actions,
  military-operation edits, governance/chat workers, political recovery and
  background polling. A locked `diplomacy_action` raises `SessionWriteDenied`
  with `multiplayer_autonomy_unavailable: <reason>`; this is not a political
  negotiation rejection. Frontend must disable these OGAS mutation controls as
  well as autonomous scheduling, while retaining status and receipt inspection.
- Galaxy Meeting receives the same process-policy callback through the existing
  DiplomacyAdapter. An external send already accepted or in flight may remain
  uncertain; do not present it as cancelled, delivered or automatically retried.
  Native final Post is mutex-protected; a Python/Matrix check is not an atomic
  transaction spanning the game process and the external network.
- The integrated synchronous Headless guard publishes revocation before waiting
  for an admitted engine unit. Status may report
  `reason="multiplayer_guard_revocation_started"` with `sticky_locked=true`;
  treat it as locked immediately, not as a transient permission to retry.
  Native adds `iag_multiplayer_execute_guarded(callback, context, mode)` and
  `iag_headless_set_pause(bool)`. Deploy rebuilt Native and Headless together.
  Callback results are 0/not entered, 1/returned, 2/unknown outcome; 2 is not
  retryable. This does not cancel already admitted operations.
- Guarded Headless no longer accepts asynchronous XTest input verbs (`key`,
  `hold`, mouse/button/scroll variants). `pause on/off` uses the qualified native
  pause command and requires observed state confirmation. Console fixture access
  is limited to Play/Minerals/Effect/Event/Observe. Frontend should surface these
  explicit rejections rather than retrying a different input route; no game UI
  or ordinary Stellaris networking feature is disabled by these restrictions.

Agent acceptance: both versions passed 8/8 CTest and final single-player Native
research Post/state-change tests; actual Host/Join entry, failed connections,
native disconnect and fresh-socket rejection retained the lock. Successful
two-peer networking, multiplayer save restore and hotjoin are not live-qualified:
both clients reported no running Steam and `API loaded no`; their identical
cached minidump ID does not establish either peer's authentication. Successful
authentication and a real private-lobby join identifier remain unverified, and
the generic connection-error dialog does not prove a firewall cause. Parent combined regression is recorded in
`docs/runtime/HEADLESS_4_5_4_PORT.md`; agent detail is in
`docs/runtime/MULTIPLAYER_GUARD_AUDIT_20261115.md`.

## 2026-11-15: Exact Stellaris 4.5.4 Linux Headless Identity

Backend port and disposable acceptance are documented in
`docs/runtime/HEADLESS_4_5_4_PORT.md`. Frontend/Bridge/localization were not edited.
The earlier frontend completion statement does not cover this new entry.

- `services/stellaris_native_runtime/tools/headless_experiment.py` and
  `headless_validation.py` add explicit `--game-version 4.5.4`. Default remains
  4.5.2. The new build is Linux only, with Build ID
  `d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46` and ELF SHA-256
  `a34b6c817c70214462180498aef9be0276740b8600c8114229db6e52368e1068`.
  Launch manifests carry `game_version`, `build_id` and `game_sha256`; reload
  verifies their exact pairing. Unknown/mixed identities are rejected.
- `execution/native_runtime.py` accepts that exact transport identity. The C++
  Runtime requires its independently recovered SDK and matching build profile;
  an accepted connection is not a blanket grant for its 351 recovered commands.
  `native_command_evidence.py` selects exact Writer/Clone/dispatcher callsites
  by build identity. Existing accepted/pending/effect-verified semantics remain.
- No HTTP routes, role enums, production model settings or action schemas
  changed. 4.5.2 saves, capability ledgers and SDKs were not migrated in place.

Frontend action: any hardcoded version/build selector must distinguish these
two identities, select the matching installed libraries/SDK, and display actual
per-build capability status. Never copy a 4.5.2 verified badge/grant onto 4.5.4.
Special FTL/navigation and certain ownership/affordance helpers remain guarded
by their exact version evidence. Subsequent 4.5.4 isolated acceptance now proves
jump, catapult, wormhole, gateway, L-gate and relay traversal, plus construction
completion after restart; the current runbook records the specific fixtures.
Source09 also restores exact-build legacy read profiles (59 live signature
checks, 43 successful queries, 11 stock values independently matched to save).
Four owner/designation queries on objects without resolved empire ownership or
designation remain unavailable, not zero/false facts. The market intent witness
accepts only a matching current candidate/recipe/world build; its 4.5.4 quantity
reads report the actual `trade` currency and resource-specific lot sizes. No UI
schema changes are needed for this addition: retain current quantity/currency
fields and do not hardcode energy as the market currency or display a transaction
success based on a read result. Full legacy/capability effect coverage is still
incomplete; display the actual capability state.
Source14 subsequently fixes the immediate-market multiplier's sample-as-enum
rejection using exact constructor evidence. Isolated 4.5.4 `market16` receipts
now prove buy lots=2 / 200 minerals and sell lots=2 / 50 alloys, including actual
trade-currency changes and duplicate-request suppression. Existing quantity,
receipt and capability fields are unchanged; no frontend code changes are
required beyond the truthful status/currency presentation above. Fleet/Ship
typed-edge recovery is static evidence only, not a verified ownership role or
a blanket fleet capability grant. Full integration regression is now 2292
passed / 1195 subtests, with one Windows-only Linux-listener skip separately
covered on Linux. Frontend adaptation remains the frontend owner's task.
This entry does not declare full-feature 4.5.4 production campaign readiness.

Backend verification: exact ELF and SDK checks, real 4.5.4 load/save/paused date
advancement, ten-year isolated continuous run, and Native Writer/Reader/Clone/
Execute correlation were exercised: 18 research requests effect-verified, zero
pending in the final run. Local regression: 1,597 tests + 1,155 subtests; Linux
delivery regression: 64 + 74; both C++ profiles: 7/7, all without final skips or
failures. Reload retains authoritative objects/stocks/research but recomputes
monthly budget aggregates; a no-Runtime control produced the identical updated
projection. Refresh derived observations after reload. Exact tests and restart
results are in the port runbook. Frontend adaptation remains unverified/pending
its owner. No claim that special FTL or every recovered Command is qualified.

## 2026-11-14: First-Class Galaxy Meeting And Native Diplomacy

**Backend implemented. Frontend, Bridge and localization were not edited and
their adaptation remains pending.** Do not collapse custom political activity
into a list of Stellaris Native commands. No HTTP path or production model
configuration was changed; the backend contracts below changed.

Modules/interfaces:
- `diplomacy/adapter.py::model_invocations` now supplies `political_policy` and
  `planning_contract`, not a replacement `system_prompt` or direct `actions[]`
  output contract. The removed `diplomacy/harness.py` direct writer has no
  replacement agent. Platform consumes triggers through the ordinary department
  PlanBook/Scheduler. Incoming political events can run without a new game date;
  routine gameplay model cadence is not repeated. Interrupted/failed planning is
  held explicitly, not automatically resubmitted.
- `modules/galaxy_meeting/ogas_galaxy_meeting/action_contracts.py` exposes the
  actual 19 business operations through `inspect_diplomacy_actions`. Notes,
  responses, meetings, document revision/approval/publication, commitments and
  relations remain independent political features. `mail_submit` is the actual
  discriminated note union. A response needs a delivered `reply_to` and matching
  parties. Private notes require one recipient; public notes allow multiple.
  The same business checks now apply before plan acceptance and on execution.
- GM `political_context()` and `view()` include `identities`, authorized `rooms`,
  current `drafts` and `game_actions`; message rows include monotonic `seq`.
  `signed_documents` also includes canonical published drafts with
  `signed_by_country_ids`, exact revision approvals,
  `verification_kind=authenticated_independent_revision_approvals` and
  `native_effect_verified=false`. These are local authenticated approvals, not
  a claim of external cryptographic signatures or Native treaty activation.
  Draft changes invalidate older approvals; no UI should sign for another actor.
- `platform/observation.py` now provides the `diplomacy` domain from
  `stellaris/state/diplomacy_profiles.py`: own contacts/communications, known
  country names, nullable relation flags, truce IDs and own active wars.
  `treaty_state={"status":"unknown","terms":null,...}` means treaty terms are
  unparsed, not that no treaties exist. Political relation scores are not game
  opinion values, and GM commitments are not enforced game rules.
- `harness/diplomacy_state.py` supplies a compact political workspace and pinned
  `query_diplomacy_state` / `describe_diplomacy_variables`. All original authorized
  records remain backend-side. Model-only `I` references and `approval_ref`
  aliases are scope-bound; normal backend document hashes/UUID identities remain
  unchanged. Do not store an alias as a persistent UI document identity.
- `PlatformService.submit/verify/reconcile` keeps political effects in the
  existing domain ledger. Receipt `effect_scope=galaxy_meeting` and
  `native_effect_verified=false` distinguish business-record verification from
  game effects. An uncertain delivery is reconciled from its outbox, not resent.

Frontend actions:
1. Keep a complete custom-politics surface separate from Native diplomacy:
   correspondence, invitations/discussion, document revisions and independent
   approvals, commitments, political relationships and pending execution.
2. Show sent/acknowledged/approved/published/fulfilled as their actual business
   states, not as Native treaty/war/peace effects. A model-recorded fulfillment is
   a sourced political assertion; show its evidence and the separate game receipt.
3. Display unknown game relations/treaty terms as unknown. Preserve the
   distinction between game country IDs, communications MXIDs and document IDs.
4. Render trigger planning holds and ordinary PlanBook tasks; remove assumptions
   that the model response is an immediately executable `actions[]` batch.
5. Use `seq` for authorized communication history continuity; private/undelivered
   drafts must not appear as delivered public records. Retain existing revision
   and authenticated signer controls.

Backend verification: 1,591 relevant tests + 283 subtests and 46 GM tests passed,
zero failures/skips. 155 protected frontend/Bridge/localization hashes unchanged.
Actual DeepSeek Flash low exercised isolated custom politics, two independent
model identities, scheduled tasks, commitments and automatic incoming-message
planning. Four paired A/B samples reduced total tokens 653,401 -> 214,256, but one
compact sample exposed a private-recipient preflight gap; it was fixed and
retested, not erased from the comparison. Positive Native diplomacy execution
was not tested: no matching 4.5.2 positive IsValid packet was available and no
game or Native write was permitted. Full report:
`docs/runtime/DIPLOMACY_INTEGRATION_ACCEPTANCE_20261114.md`.

## 2026-11-14: Research Selection And Progress Semantics

**Backend implemented and tested. Frontend/Bridge/localization not edited; the
frontend owner must apply the presentation changes below.** No API paths,
execution authorization, Native parameter values or role routes changed.

- `src/iag/stellaris/state/research_profiles.py::extract_research_profile` now
  exposes `fields.<area>.queue_observation`, `slot_status`, `progress_quality`
  and `selection_started_at`, plus shared `semantics`. `slot_status` is
  `selected` when a technology key exists, `empty` only for an explicitly empty
  queue, and `unknown` otherwise. `selection_started_at` is currently null:
  the saved queue date has no verified start-time meaning.
- `current.progress=null` means an unknown recorded amount; numeric `0` is an
  observed zero amount. Neither determines whether a technology is selected.
  `stored_research_points` is a separate area reserve, not queue progress.
- `harness/context.py`, `economic_observation.py` and `economic_evidence.py`
  expose these facts consistently. Evidence-summary row `slot_status=recorded`
  is now `selected`; missing current data is no longer treated as empty.
  Summary includes area reserves and omits uninterpreted queue-date metadata
  from its compact `current` object. Full state and research reads retain it.
- `NativePlayService._record_offer` adds public `parameter_semantics` to Native
  research offers. `ResearchTarget.expected_current_technology_id` remains the
  save-backed executor precondition, not an observation. The compact model view
  omits that unused null guard on Native-domain offers, retaining original
  offers, parameters and executable handles in the backend. Non-null guards
  and save-backed executor checks are unchanged.

Example save-backed research field:

```json
{"current":{"technology_id":"tech_genome_mapping","progress":null},
 "slot_status":"selected","progress_quality":"unknown",
 "selection_started_at":null,"stored_research_points":141.40264}
```

Frontend actions:
- Render this as a selected technology with unknown progress, not an empty
  slot or 0% completion. A numeric zero still belongs to a selected technology.
- Do not derive a start date, ETA or percent from the saved date/raw scalar.
- Keep all research purposes under Economy; beneficiary military/diplomatic
  departments do not own separate research selection routes.
- Bridge currently exposes `research.fields[].current.technology_id` and
  `progress_points` but does not forward the new quality/status fields. Its
  owner should forward them if the UI needs explicit unknown/empty distinction.
  This turn does not claim that Bridge or UI adaptation has been completed.

Verification: 1,573 tests plus 281 subtests passed, zero failures/skips, including
the six restored construction combinations and both environment-enabled tests.
Real DeepSeek Flash low frozen runs distinguish selected/unknown/zero/positive
progress and permit an Economy-owned selection-change plan through a simulated
Broker. These runs are not real Native execution. Detailed results and remaining
unsupported model assertions are in
`docs/runtime/RESEARCH_SEMANTICS_AND_REGRESSION_20261114.md`.

## 2026-11-14: Coordinator Removal

**Backend: implemented. Frontend / Bridge / localization: pending; deliberately
not edited in this backend-only turn. This is a breaking role-contract change.**

### Contract And Modules

| Surface | Before | Now |
| --- | --- | --- |
| `src/iag/harness/contracts.py`: `AgentRole`, `HarnessConfig`, `role()` | Independent `COORDINATOR`, `coordinator` configuration and role lookup | Only `supreme`, `economy`, `military`, `diplomacy`; no Coordinator field or lookup |
| `src/iag/harness/profiles.py`: Qwopus / DeepSeek profiles and responsibilities | Five public roles, Coordinator prompt/model | Four public roles; original department owns finalization |
| `src/iag/platform/service.py`: `ROLES`, `save_empire_config`, `_harness_config`, `chat` | `coordinator` configurable/addressable | Only `supreme_leader`, `economy`, `military`, `diplomacy`; retired keys rejected before secret storage, revision publication or jobs |
| `apps/platform_backend/__main__.py`: empire chat GET/POST | Retired role could be requested as a history filter | Unknown role filter returns HTTP 400; retired-role POST rejected without chat/job creation |
| `src/iag/harness/planner.py`: `plan_department` | Department already finalized, but variables still called coordinator | `role_config`, `plan_context`, `department_plan`; same department model finalizes, no extra model |
| `src/iag/harness/context.py`, `tools.py`, `runtime.py` | Retired title/domain/chat/config inspection entries | Removed; invalid direct player-message role is rejected without falling through to periodic model planning/dispatch |
| `services/stellaris_native_runtime/tools/supervised_gameplay.py` | Appended autonomy text mentioned Coordinator | Concrete decisions belong to the responsible departments; Supreme macro boundary retained |
| `src/iag/core/research_ownership.py` and `scripts/migration/retire_coordinator.py` | Old identity could remain in persisted config/history | Explicit offline retirement required; no runtime alias or silent migration |

The public API uses `supreme_leader`; Harness events/plans use `supreme` for
the same existing leader mapping. `coordinator` is **not** mapped to another role.
Experts are advisory configurations, not public department/chat roles.

### API Examples

Paths remain unchanged:

- `GET/POST /api/platform/empires/{country_id}/config`
- `GET /api/platform/empires/{country_id}/chat?role=economy`
- `POST /api/platform/empires/{country_id}/chat`

Valid chat request (existing department model, not a new summarizer):

```json
{"role":"economy","message":"Review current research and economic evidence."}
```

Valid empty history response remains `{"messages":[]}`. Normal chat response
remains the existing queued-job envelope. Authorization/session checks are unchanged.

These requests now return HTTP 400 and create no job/configuration revision:

```json
{"role":"coordinator","message":"Combine proposals"}
```

```json
{"roles":{"coordinator":null}}
```

Do not send an empty/disabled Coordinator model to remove it. Config patches merge
role dictionaries; an old stored configuration requires the offline migration.
New configuration forms must emit only the four public role keys. Existing
endpoint, prompt, reasoning, expert-pool and permission fields retain their shapes.
Harness inspection's `reasoning_effort` role mapping also contains only four roles.

### Consultation / Event Semantics

- Default zero experts: department queries, analyzes and finalizes itself.
- A fresh Supreme response may authorize integer `count: 0..2`, with current
  `event_id`, `event_chain_id`, `department` and `reason`. Runtime binds the grant
  to discussion cycle and snapshot, then atomically consumes it once.
- With one/two experts: department brief, independent adviser conversations,
  then the **same department** finalizes using returned opinions and read evidence.
- Emergency alone does not authorize experts. Another department, stale scope,
  repeated EventChain or expired/consumed grant cannot obtain extra consultations.
- Plans, corrections, task owners and execution feedback stay with departments.
  PlanBook, Scheduler, Broker, Native validation, unknown-result handling, R2
  bindings and R3 sandbox interfaces are unchanged. Dispatched still does not
  mean effect-verified. There is no new coordinator event/status or hidden agent.

### Frontend Work Required

The frontend owner must remove the independent Coordinator role from:

1. `src/iag/platform/bridge.py`: `ROLE_LABELS`, `_departments`, settings role loop.
   These currently still advertise the retired role; the backend rejects its use.
2. `src/iag/platform/ui_messages.py`: retired setup-message role label handling.
3. `apps/desktop/src/main.js`: allowed role list.
4. `apps/desktop/bridge/js/logic/conversation.js`: `CHAT_ROLES`;
   `logic/overview.js`: `DEPT_ORDER`; `logic/prefs.js`: default drawer role.
   Choose an existing role for the drawer, not a renamed Coordinator.
5. `apps/desktop/bridge/js/views/command.js`: chat suggestions and role labels.
6. `apps/desktop/bridge/js/locales/en.js` and `zh-CN.js`: Coordinator names,
   introductions, suggestions and any five-department wording.
7. `apps/desktop/bridge/CONTRACT.md`, desktop fake backend and i18n coverage
   tests: four-role schemas/fixtures. Check generated configuration forms,
   cached preferences, department cards and chat selectors against this contract.

Remove Coordinator configuration controls and chat/cross-department-synthesis
entrypoints. Display expert consultation as an advisory operation of the owning
department, not another permanent department. Do not silently forward old chat
messages to Supreme/Economy. Surface migration errors to the operator.

**Frontend acceptance not yet performed:** no visual/interactive validation or
updated Bridge payload contract is claimed. Existing Bridge tests passing does
not establish that the stale role has been removed from its UI.

### Historical Data And Migration

With application workers stopped, explicitly run:

```powershell
python scripts/migration/retire_coordinator.py --config PATH_TO_CONFIG.json
python scripts/migration/retire_coordinator.py --database PATH_TO_DATABASE.sqlite
```

Config migration removes retired model fields/routes while preserving other
models and creating an exact original backup. Database migration backs up SQLite,
archives original config rows, Coordinator messages and role summaries in
`ownership_migrations`, and removes them from active conversations. Original
authorship is retained in the archive, never relabelled as departmental opinion.
Re-running a completed migration is a no-op.

Coordinator-owned plans, schedules, intents, corrections, executions or permissions
cannot be reassigned without actual ownership evidence. The migration refuses
atomically and identifies the obstruction; no replay, guessed owner or compatibility
route is introduced. Other profiles inheriting Coordinator also require explicit
model selection. Research ownership has its separate one-time migration below.

Read-only census: 21 recent local frozen R1/R2, inquiry, HIMA/R3 and research
acceptance databases contained zero Coordinator role rows in plan/schedule/intent/
correction/message tables and zero retired current configuration/summary keys.
Frozen historical request/config files are preserved. No remote/production
database was changed or claimed audited.
Benchmark readers also reject retired profile keys. Before reusing an old frozen
profile, explicitly create and archive a migrated derivative with the migration
helper; retain its original input. Loading a fixture does not silently convert it.

### Backend Verification

Evidence root: `.runtime-evidence/coordinator-removal-20261114/`.

- `focused01.xml`: 38 passing tests. Includes no role/config/HTTP route,
  one-call zero-expert departmental finalization, explicit 0/1/2 consultations
  for all three departments, exact model counts, independent opinions, one-use
  grants, EventChain scope, migration backup/restart/refusal and no HTTP side effects.
- `focused-final.xml`: 40 passed, including two additional one/two-expert
  consultations whose final department-authored nonempty plans persist into
  PlanBook/Scheduler with Economy ownership and future dates. Initial test-only
  envelope assertion failures are preserved in `consultation02.xml`; no product
  code was changed to correct the test's `plan.tasks` field access.
- `history-census.json`: read-only 21-database census.
- `regression02.xml`: initial broad run and retained failures. Corrected obsolete
  five-role/five-model assertions; six construction-query fixture failures also
  reproduce in untouched pre-change source (`baseline-unrelated.xml`). They lack
  the current Native parameter schema; no Native query implementation changed.
- `regression03.xml`: 1,545 passed + 281 subtests, 2 skipped and 6 explicitly
  deselected pre-existing failures, 75.86 s. Covers Harness, Platform/API/Bridge,
  core, Applications, Native execution, state/ownership, military/FTL, LLM config,
  rules and supervised-controller policy. Includes R2/R3 deterministic regression.
- No live model benchmark, game start, Native write, deployment or Push in this turn.
- `protected-verification.json`: all 155 protected frontend, Bridge, localization
  and Native UI files match their pre-turn hashes.

Remaining `coordinator` text is intentional only in offline migration/rejection
code, negative tests, historical request classification/reports and the pending
protected frontend files listed above. `DiplomacyWarCoordinator` and the Native
protocol compatibility coordinator are non-model execution orchestrators, not
HIMA decision roles; their behavior is unchanged. Planner has no coordinator
variables or finalization route. The complete inventory is retained in
`remaining-references.txt` alongside the pre-existing dirty-tree checkpoint and
this turn's scoped `task-delta.patch`.

## 2026-11-14: Research Belongs To Economy

**Backend: completed in the preceding research consolidation. Current source
already contains related UI cleanup from that turn; this turn did not edit it.
Frontend owner must verify integrated behavior rather than restore old entries.**

### Contract And Modules

- `AgentRole.RESEARCH`, `_run_research`, deterministic selector,
  `ResearchConversationAgent`, independent research model routing/history and
  `research_strategy` Application identity were removed.
- `research_decision_mode` and `research_priorities` are not current configuration
  fields. Old config keys fail validation; there is no deterministic/model toggle.
- `src/iag/applications/economy_governance/research_tools.py` and the existing
  economy agent/toolbox own research queries and start/stop/reselection abilities.
  Registry, Native action assignments, Harness plan owners and correction routes
  use `economy_governance` / `economy`.
- Research completion, candidate changes, rejection and condition-change events
  go to Economy, not a Research decision loop. Technology data, game rule parsing,
  three research areas and Native command semantics are retained.
- Research remains a **data domain**: Bridge `research` facts, area values,
  known technologies, raw progress and monthly output are not department roles.
  Keep them available in Economy views and preserve unknown/null semantics.

### Frontend Actions / Status

- No independent Research department card, model form, conversation, route or
  deterministic/model selector. Direct research questions to the Economy role.
- Present research tasks/history/failed actions under Economy while preserving
  their original audit identities and evidence. Do not relabel raw archived
  history or discard research state because its department was removed.
- Control Center example configs, dedicated research routing, Bridge department
  cards and old toggle were cleaned in the prior task; this turn's read-only
  inventory confirms no independent research fields in those current config
  examples. `experimental_research_tools_enabled` and reselection safety grants
  are execution-capability controls, not a second decision-maker selection.
- Frontend owner still needs an end-to-end UI check that research is discoverable
  through Economy, migrations/errors render correctly and no cached old role is
  sent. This turn makes no new frontend completion claim.

### Migration And Verification

Use `scripts/migration/research_ownership.py` explicitly with workers stopped.
It migrates evidenced research ownership to Economy, preserves backup/audit and
request identities, and refuses conflicting plans rather than silently merging.
Do not replace strings globally or fall back to an old Agent.

The prior report `RESEARCH_ECONOMY_INTEGRATION_20261114.md` records 1,438 passing
tests plus 271 subtests, separate Bridge tests and two real frozen DeepSeek
research plans with simulated Broker receipts. Those are not live Native effect
proof, and their documented model reasoning errors remain unresolved evidence.
Current regression includes Economy research event routing, restart ownership
and execution rejection recovery. Historical reports retain the old Coordinator
inventory as a dated observation; the active role contract is the entry above.

## 2026-11-14: Official Bridge Frontend Acceptance

**Frontend implemented and verified against the current real backend. Ready for
the next integrated Stellaris test; this is not live-game or Native-effect
acceptance.** The incoming dirty tree, retired-renderer baseline and other
threads' backend work were preserved. No commit, Push, model invocation, game
start or Native write occurred.

### Changes And Interfaces

- `src/iag/platform/bridge.py`: `bridge/overview.departments` and settings now
  enumerate the four public roles only. `research.fields[]` forwards
  `slot_status`, `progress_quality`, `selection_started_at`, `queue_observation`
  and independent `stored_research_points`, preserving the existing raw
  `current.progress_points`. Shared research semantics remain available.
  `bridge/overview.game_diplomacy` forwards the authorized observation domain,
  including unavailable/error state rather than fabricated treaty information.
- `bridge/executions` forwards `effect_scope` and `native_effect_verified` from
  receipts. `diplomacy_trigger_planning_hold` remains an attention-required
  warning with trigger/event/plan references and planning details, not an
  inbound-message success. `platform/ui_messages.py` adds its localized message
  descriptor and removes the retired role label.
- Desktop `src/main.js`, Bridge `logic/conversation.js`, `overview.js`, `prefs.js`,
  `views/command.js`, `ui.js` and `settings.js`: Supreme Leader, Economy, Military,
  Diplomacy only. No Coordinator or independent Research card/config/chat entry
  or research decision-mode switch. Old role preferences/routes block input and
  require explicit selection; they do not rewrite authorship or send to another
  role. Backend migration failures remain visible. The adviser note describes
  departmental finalization and a fresh bounded Supreme grant, not a fifth role.
- `logic/research.js` and `views/overview.js`: selected/explicitly idle/unknown,
  observed zero versus unknown raw progress, separate reserves and verified
  selection date. No percentage or ETA is derived; raw queue dates are not
  presented as start dates. Research tasks/history use the existing Economy
  PlanBook and conversation surfaces.
- `logic/diplomacy.js`, `views/diplomacy.js`: retain correspondence, formal war
  protocol, invitations, rooms, revisions, independent approvals and publication.
  Add sourced commitment create/update, political relation recording, participant
  meeting refresh and developer-only typed Note import with preview. All 19
  operation payloads are checked against the real `action_contracts` validators.
  No alternate decision agent or Native-diplomacy-only replacement was added.
- Political state separately displays Galaxy Meeting assertions, known/unknown
  game contact flags, unknown treaty terms and formal game-action workflow.
  Persistent country/MXID/document/revision identities are retained, never model
  aliases. Messages use backend-authorized `political_context.messages[].seq`;
  unscoped history is not merged. Public visibility alone does not authorize a
  formal reply: actual recipient and delivered/local target checks gate both
  composer options and detail buttons. Unsettled ultimata are not offered as
  war prerequisites. Backend checks remain authoritative.
- Political request IDs reuse the existing intent ledger, now scoped to session
  and country. Unknown deliveries are not settled as successful. Independent
  approvals remain exact-revision, with no signing on another empire's behalf.
- `logic/execution.js`, `plans.js`, command/Overlay wording: political domain
  verification is a recorded political result, not an in-game effect. Future
  GameDate tasks, planning holds, unknown outcomes and failures keep distinct
  displays. PlanBook, Scheduler, Broker and Native implementation are unchanged.
- English and Simplified Chinese catalogs include the new semantics and controls.
  `css/pages/diplomacy.css` only adds wrapping to long document identities found
  clipped during screenshot inspection. Existing celestial design/layout is
  retained. `CONTRACT.md`, `PAGES.md` and continuation status now reflect this
  contract; the retired Renderer remains retired.

### Verification And Evidence

- `npm test` in `apps/desktop`: **15 desktop + 98 Bridge tests passed**, zero
  failures/skips. Log: `apps/desktop/tests/output/backend-handoff-node-final02.log`.
  Includes role/preference isolation, null/zero research, sourced political
  records, sequence/recipient permissions, independent approvals and truth tiers.
- Python Bridge suite: **16 tests + 26 subtests passed**, zero failures/skips,
  22.74 seconds. Evidence:
  `.runtime-evidence/bridge-backend-adaptation-20261114/bridge-tests-02.xml`.
  Command: `python -m pytest src/iag/platform/tests/test_bridge.py -q
  --import-mode=importlib -o "pythonpath=src . modules/galaxy_meeting"`, with
  `OGAS_REAL_SAVES=.runtime-evidence/starbase-identity-20261113`. This includes
  read-only real 4.5.2 save parsing, actual local political workflows, HTTP
  identity denial, exact independent publication approval and all 19 real
  frontend-builder/backend-schema pairs.
- Real source Electron 45 + isolated real Python backend, English:
  `apps/desktop/tests/output/bridge-source-en-1794720622203/report.json`
  (`backend-handoff-electron-en-final02.log`). All checks passed, no renderer
  errors, Electron exited and no test-owned backend processes remained.
- Real Chinese Electron plus Chinese -> English -> Chinese and Overlay switching:
  `apps/desktop/tests/output/bridge-source-zh-CN-1794720702499/report.json`
  (`backend-handoff-electron-zh-final04.log`). All checks passed, no missing locale
  keys or renderer errors; Electron and its owned backend exited completely.
- Actual UI journeys and real preload/API assertions: save selection/identity,
  all six pages, four model cards,
  retired-role block, parsed zero/idle/unknown research, sourced commitment
  create/fulfillment update and relation, meeting request/participant refresh,
  peer invitation not auto-approved, own exact document approval and refusal
  to publish without peer approval, future task schedule, political/uncertain/
  failed receipt panels, event center, all Chinese settings sections, three
  themes, transparent Overlay and backend restart/persisted identity.
  Commitment/relation forms and meeting refresh were clicked in the UI;
  meeting creation and exact document approval/publication-denial setup used
  the real preload HTTP API before inspecting the corresponding UI records.
- 1366x768 and 1920x1080 content sizes passed overview/command/politics/model
  settings checks. Screenshots were inspected after actual entrance animations
  completed; long document identities wrap without losing their full value.
- The future PlanBook task, held-trigger event and three execution rows are
  explicitly labeled **synthetic display fixtures**, seeded in the isolated test
  database. No plan was dispatched. Local political records and document/meeting
  actions were actual backend operations; none establishes a Stellaris effect.

### Corrected Test Failures And Acceptance Boundary

Failures remain archived, not replaced. The initial real-save suite also scanned
the operator's default Documents tree and reached an older save lacking the
`colony` section; `bridge-tests-01.xml` records that failure. The test now isolates
its explicitly supplied 4.5.2 directory; production save parsing is unchanged.
Initial UI fixture failures included using an unregistered empire while seeding
PlanBook, an outdated English role-label expectation, and checking cinematic
text before the independently running cinematic finished. The fixture now uses
normal identity registration/clear, exact catalog labels, real `cinematic.skip`
preferences and waits for terminal removal/finite page animations. No assertion
was skipped or gameplay authority enabled to obtain a pass.

No frontend-contract blocker remains from this task, and no backend core change
is requested. External Matrix homeserver delivery, real model decisions and
Stellaris Native effects were not exercised. Their absence is an explicit test
boundary, not a claimed verified success; the subsequent authorized integrated
game test must establish those effects using actual receipts and state evidence.

## 2026-11-15 Integration: Native Guard Authority Refresh

Backend modules: `src/iag/platform/session_policy.py`,
`services/stellaris_native_runtime/multiplayer_guard.cpp`, and
`services/stellaris_native_runtime/actions/action_registry.cpp`.

- Single-player country evidence alone no longer grants writes before a valid
  `ogas.multiplayer_guard.v1` observation. A changed PID/start-tick identity,
  malformed guard or lost single-player confirmation clears country authority
  and changes the session epoch. A later healthy guard requires fresh country
  authority; reconnect does not restore an old grant.
- Sticky multiplayer revocation remains process-wide and survives reconnection.
  Status queries now detect lost Hook integrity and absence of the current
  world/idler without waiting for another InGame Idle. Ordinary menu state is
  unavailable, not falsely classified as multiplayer. There is no unlock API.
- The unchanged `recovered_capabilities` schema now advertises the reviewed
  Linux 4.5.4 object-country and fleet/ship role selectors, as it does for 4.5.2.
  This describes parameter/actor resolution, not a declaration that every
  recovered command has passed effect validation. Unknown or mixed SDK/build
  identities do not advertise these capabilities.

Frontend action: retain disabled execution controls until both current guard and
country authority are confirmed. Display the returned reason, discard cached
authority when epoch/process identity changes, and do not interpret connection
success or an advertised selector as execution approval. No response field or
route was renamed. Frontend/Bridge/localization adaptation is not performed by
this backend integration.

Verification at this integration point: the A-line exact Linux Native builds
passed 8/8 CTest each; main Source21 also built both profiles and passed CTest.
The integrated Platform/Harness/diplomacy run passed 546 tests and 38 subtests;
one real-save parsing test lacked its fixture environment in that run and is
included in the subsequent full fixture-configured regression. Main Headless
save-ack ordering regression passed with 65 tests and 24 subtests. These are
build/regression results; production deployment and frontend adaptation are not
asserted by this entry. Subsequent integrated Headless results are recorded in
the runtime runbook.
# 2026-11-15 Multi-Empire Developer Observation

### Actor-State And Colony Identity Correction

Backend modules: `stellaris/execution/native_runtime.py`, `native_domain.py`,
`native_play.py`, Native `research_session.cpp`, and `state/fleet_profiles.py`.
The first two-empire live acceptance exposed two distinct defects: the second
empire's research discovery used the controller's state and was rejected with
`Provider page actor differs from the invocation`; Country Colony references
were compared with Planet IDs, incorrectly assigning the other empire's Sol
system. The first empire executed actions; that run did not establish working
two-empire execution.

- Native `research_session(operation="actor_status", country=actor)` adds the
  read-only `ogas.phase2.actor_state.v1` payload. `country_id` is the resolved
  actor; `controller_country_id` remains the existing session controller. World,
  instance, date, process identity and the global multiplayer guard remain bound
  to that session. Reading does not grant execution authority or spend a Post.
- The Python Provider reads that actor's actual research state for discovery,
  execution validation and effect checks. Empire services sharing one Provider
  serialize its invocation window; they do not share actor permissions.
- Existing `systems[].owned_colony_ids` continues to contain **Planet IDs**;
  the backend now resolves typed Colony/Planet associations before assigning
  system ownership. Do not interpret Country `owned_planets` values directly as
  Planet IDs in 4.5.x or reuse the earlier erroneous Sol ownership projection.
- No new frontend endpoint or field is required for this correction. Developer
  inspection remains authenticated and opt-in, outside model tool permissions.
  Frontend work for the developer inspection entry below remains separate.
- Integrated actor/provider focused regression: 90 passed, 30 subtests. Native
  actor-status CTest: 8/8 on each Linux version. Independent Headless tests on
  both 4.5.2 and 4.5.4 now match controller and second-actor research against
  each actual save. Unbound and six malformed/stale requests are rejected;
  Post counters stay zero and before/after complete saves are byte-identical.
  Source41 integrates the reviewed changes and passes 8/8 CTest per version.
  The subsequent real03 two-AI acceptance used one isolated Source41 galaxy:
  empire 0 made six accepted submissions (five effects verified); empire 1
  independently made two accepted fleet-movement submissions. Its actual final
  save contains the two new movement orders, not proof of arrival. Developer
  HTTP authentication, read-only/busy observation and per-empire private
  context/plans/intents isolation passed. A scheduling-only tick made no model
  call or additional Post. The instance saved and exited.
- The map projection regression was traced to five genuinely undiscovered
  systems (120, 309, 316, 495, 534), without owned starbases. Old Colony-as-Planet
  aliases leaked them into the view. The corrected test compares the entire
  independently reconstructed authorized system set and each false alias;
  it does not merely replace the expected count 366 with 361. Combined
  regression58: 2510 passed, zero failures, one Linux-listener test skipped
  on Windows, 1195 subtests passed. The listener suite is separately tested on
  Linux; no failing case was deselected.
- `stellaris/execution/movement_effect.py` now includes the existing
  `controlled_fleet_adjacent_system` scope in saved-state effect observation and
  reconciliation. The contract remains unchanged: command acceptance is not
  arrival, reconciliation never submits another command, and the original
  receipt remains retained. Frontend must continue displaying accepted/observed
  movement separately from verified arrival. Continuous two-empire advancement,
  actual arrival and exclusion of native-AI interference are the next live tests.

No frontend, Bridge or localization source was modified for this correction.

- Backend modules: `apps/platform_backend/__main__.py`,
  `src/iag/platform/service.py`, `native_composition.py`, Harness runtime/storage.
- A backend launched with `--developer-mode` now exposes authenticated, read-only
  `GET /api/platform/developer/empires` and
  `GET /api/platform/developer/empires/{country_id}`. Other methods are rejected;
  without the startup flag the endpoint raises a permission error. It is not an
  Agent tool and does not expand model country visibility.
- Response schema: `ogas.platform.developer_empires.v1`, with `read_only: true`,
  `session_id`, process/session status, current observation identity/revision/date,
  and `empires`. Each empire contains its enabled/configuration summary, persisted
  runtime plans/schedule/intents, jobs, receipts and issues. Before that empire's
  Harness is initialized, `runtime` is null and `runtime_initialized` is false.
  During planning, inspection reads a committed WAL snapshot without waiting for
  inference and marks `runtime_busy`; it does not initialize or advance an Agent.
  Credential values, model URLs, prompts and arbitrary model options are omitted.
- Example envelope: `{"schema":"ogas.platform.developer_empires.v1",`
  `"read_only":true,"session_id":"test-galaxy","empires":[...]}`.
  The developer view may inspect all registered empires; ordinary empire routes
  and model tools retain their existing per-empire authorization.
- Native configuration now rejects different Runtime endpoints for empires in
  the same session. A configured composition pins the platform guard endpoint;
  changing settings to a conflicting endpoint raises an error. All empires share
  one process multiplayer lock, not one independently unlockable lock per empire.
- Each empire retains its own processed-observation cursor, so an empire still
  planning when a fresh global observation arrives is scheduled on that snapshot
  later. Chat does not mark a governance observation processed.
- Frontend action: add an optional developer-only empire selector/inspection view
  using these GET endpoints; render busy/uninitialized states explicitly. Do not
  reuse this operator endpoint as a model data source or show dispatched receipts
  as verified effects. No frontend, Bridge or localization code was edited here.
- Backend verification at integration: 2,332 Python tests and 1,195 subtests
  passed; the one Linux-listener test is Windows-skipped and separately covered
  on Linux. Both exact Linux Native builds passed 8/8 CTest. Thirteen added
  multi-empire tests cover independent models/history/dispatch/configuration,
  read-only concurrent inspection, authentication and endpoint isolation.
  Real multi-empire model/Headless acceptance is a separate ongoing test and is
  not established by these deterministic tests. Frontend adaptation is pending
  its dedicated owner; backend completion does not imply UI completion.

### 2026-11-15: Template Effect Coverage And Multi-Empire Acceptance Status

- Backend: `src/iag/stellaris/execution/capability_provider.py`,
  `has_effect_query`, `ownership_and_snapshot`, `effect_matches`.
  Generic `create_new_fleet_template_command` requests previously remained
  dispatch-only when `is_human_request=false`, despite an attributable new empty
  owned template. The existing bounded effect query now covers both canonical
  boolean values and requires the saved `is_edited_by_human` to match the actual
  submitted flag. Ownership, full reference, unique addition, empty/live state,
  unchanged existing references and Native/Broker checks remain mandatory.
- No action name, permission, request/response field or status enum changed.
  Future receipts can reach the existing `postcondition_verified=true` tier only
  after this effect is actually observed. Old receipts are not rewritten, and
  `submitted=true` still does not establish an effect.
- Frontend action: retain the existing distinction between dispatch and verified
  effect; do not infer completion from the human-request flag. No new UI control
  or schema adaptation is required for this effect coverage change.
- Verification: shared-tree focused integration regression passed 122 tests and
  60 subtests, zero failures/skips. Independent real-evidence replay of catalog32
  proves the sole new Country 0 template `469762062` with the actual false flag;
  it does not claim a new live deployment or reclassify the old receipt.
- Multi-empire real05 advanced one day and verified retained research selections
  and construction progress, but also captured original game AI submissions for
  Country 1. Thus per-empire exclusive OGAS control and dual-country movement
  arrival are not yet accepted. A player `HumanAI=false` flag must not be shown
  as proof that every managed country's original AI is disabled. The backend
  per-country management repair is in progress; no new status fields are being
  advertised before that contract is implemented and tested.
- No frontend, Bridge or localization source was changed. Developer empire-view
  adaptation remains with the frontend owner as recorded above.

### 2026-11-15: Definition Candidate Discovery And Watch Admission

- Backend modules: `stellaris/execution/capability_provider.py`
  (`research_parameter_sources`), `native_candidates.py` (`research_candidates`),
  and `services/stellaris_native_runtime/tools/headless_validation.py`
  (`Validator._watch_evaluation`). Existing recovered definition parameters now
  consume the exact current Native definition database. Positive Watch candidates
  use the existing narrow actor-registration context instead of treating a
  potentially partial inference/learning graph as authority.
- No new UI role, endpoint, action name, request field or status enum is added.
  A definition's presence is not legality, and `native_is_valid=true` is not
  registration, dispatch or effect verification. An unresolved Colony/job
  relationship or incomplete actual permission graph still prevents submission.
  No model-side candidate pagination has been added.
- Frontend action: continue showing resolver failure, Native legality, dispatch
  and verified effect as distinct states. Do not display a definition-database
  result as an executable permission. There is no new form or endpoint to wire.
- Backend evidence: catalog84 made 32 actual IsValid calls, with 13 positive job
  candidates and two positive stance candidates but zero Posts. Independent
  job85 used actual owned Colony/job membership, submitted once and changed the
  saved specialist favorite from `bureaucrat` to `physicist`; its original
  dispatch-only receipt is not rewritten. Source87 Watch admission regression
  passed 65 tests locally and 80 on Linux (the latter includes definition tests).
  End-to-end source87 Watch acceptance is tracked separately in the Headless
  runbook and is not inferred from these unit tests.
- Frontend, Bridge and localization code remain untouched. No new frontend
  implementation is required for this patch; the previously requested developer
  multi-empire inspection UI remains the frontend owner's separate task.

### 2026-11-15: Current Native Coordinate Evidence

- Backend: `stellaris/execution/native_coordinate_intent.py`,
  `native_capabilities.py::qualify_fleet_recipes`,
  `capability_provider.py::_current_parameter_witness` and
  `native_candidates.py::compile_single_definition_recipe`.
- Generic coordinate recipes now consume recovered SDK coordinate members and
  the existing current Native navigation-point query. A submitted coordinate
  tuple must match the freshly calculated Fleet/destination point; a changed
  point rejects before Post with `Coordinate payload differs from the current
  Native navigation point`. No new action, model parameter, endpoint, permission
  or status enum is introduced. Existing semantic Fleet/destination selection
  remains the model-facing workflow; do not add coordinate or paging controls.
- Fleet/Ship definition parameters now reuse current controlled-role and
  definition-database evidence. That evidence does not establish Native legality
  or a successful Post. Keep rejected-before-Post, dispatch and effect distinct.
- Verification: 1761 Windows integration tests passed; six optional parser
  cases passed separately. Frozen Linux source94 passed 1757 tests including
  native codec checks. The remaining platform-specific fixture cases were
  exercised on Windows. Eighteen targeted point/definition tests passed.
  Coordinate95 also confirmed two Broker Posts/Execute and exact saved movement
  order changes. No Step was made; these results do not establish arrival.
- Frontend work: no new interface is required; preserve backend rejection text
  and do not mark a reconstructed recipe as an executed action. Frontend,
  Bridge and localization sources were not modified.

### 2026-11-15: Fleet Class Uses Its Own Record

- Backend: `stellaris/state/fleet_profiles.py`, fleet projections and starbase
  classification now read the direct `ship_class` scalar, using the existing
  scoped parser. Previously an earlier nested enemy combat-history record could
  label a mining station or starbase as `shipclass_military`.
- The field name and schema do not change. Missing own class remains unknown;
  an enemy's class is never substituted. Ownership still uses typed references,
  not fleet class. Native control and IsValid gates remain unchanged.
- Frontend action: accept the corrected asset classification; do not infer
  military capability from stale cached classifications. No frontend code was
  changed. The actual stance96 fixture exposed this error before any Post.
- Regression and subsequent live acceptance are recorded in the Headless
  runbook; a corrected classification alone is not an execution result.

### 2026-11-15: Per-Empire Native AI Control Observation

- Backend: `platform/service.py`, `native_ports.py`, NativePlay/NativeDomain,
  runtime client, and Native `actor_control` / `research_session` / `runtime`.
  Existing authenticated GET `/api/platform/developer/empires` and
  `/api/platform/developer/empires/{country_id}` still require `--developer-mode`
  and Bearer authentication. Wrong/missing authentication returns 401; disabled
  developer mode and POST return 400 under the existing HTTP error mapping.
- The `ogas.platform.developer_empires.v1` envelope remains read-only. Each
  empire row adds `native_ai_control_last_observation`: null before observation,
  otherwise the control object itself, without another wrapper.
- Object: `schema=ogas.native_ai_control.v1`,
  `method=country_ai_dispatch_guard`, boolean `registered`/`active`, string
  `reason`, integer `process_id`, string `process_start_ticks`, integer
  `world_identity`/`instance_id`/`world_generation`/full-generation `country_id`,
  nullable integer `pending_native_commands`, integer `suppressed_updates`,
  `deferred_flushes`, `native_updates_passed`, `native_flushes_passed`, and
  `submitted=false`.
- This is cached lifecycle evidence, not a fresh query or permission grant.
  It has no new timestamp/snapshot/date field. Envelope observation revision
  does not establish its freshness. Show cached/null status and process/world
  identity separately from current session `write_allowed` and `reason`.
- Existing observations, per-empire runtime (possibly null/busy), committed
  plans, receipts, jobs and issues remain available. GET starts no Agent,
  model call, claim, bind, tick or Post. Developer cross-empire inspection must
  not become model context or bypass ordinary private-route authorization.
- `actor_claim`/`actor_release` are trusted authenticated Native lifecycle
  operations, not model tools or HTTP endpoints. Enabled authorized empires
  are claimed as a cohort before execution. Claim requires a paused session,
  current identity and empty native queue. Revoked execution permission can
  release a valid claim, never bypassing the sticky multiplayer lock.
- Load/generation changes invalidate prior claims and read grants. The single
  process lock covers all empires; do not offer per-empire unlock controls.
- Backend evidence: both Linux Native CTest suites passed 9/9 in final3;
  real 4.5.2 claim/Step/release/native-AI resumption, Load invalidation and Join
  sticky-lock denial passed. Same-pointer Load has red/green regression.
  Real06 completed 178 days with eight verified intents and three arrivals.
  Live multiplayer-galaxy AI passthrough is not yet witnessed; the exact
  interception path has deterministic tests. Main integrated builds/regression
  are reported separately in the Headless runbook.
- Frontend owner: optional developer-only display of the fields above, explicit
  null/busy/cached states, and separate dispatch from verified effect/arrival.
  Frontend, Bridge and localization adaptation remains pending and was not edited.

### 2026-11-15: Decloaking Classification Correction

- `stellaris/execution/gameplay_classification.json` moves
  `deactivate_cloaking` from session to gameplay. The frozen census remains 120;
  a funnel containing this command gains one gameplay item and loses one
  session item. No schema, endpoint or permission grant changes.
- Exact 4.5.2/4.5.4 Execute evidence identifies Fleet decloaking, not session
  administration. Current control, Native IsValid, Broker authorization and
  multiplayer admission remain mandatory. A isolated 4.5.4 test made one Post;
  save audit found the cloak bit removed and cooldown added, without a Step.
- Frontend action: use the corrected backend classification, retaining separate
  dispatch/effect status. No frontend implementation change is required.

### 2026-11-15: Qualified Singleton Fleet Array Candidates

- Backend: `native_candidates.py::compile_fleet_subject_recipe` and
  `compile_reference_recipe` now consume the existing qualified controlled-role
  source for a sole CFleet/CShip `reference_array`, with the existing
  `array_policy=singleton`. Previously these exact SDK fields remained
  `field_source_unrecovered` even after a Native-positive observation.
- Candidate witness validation enforces that singleton policy for both empty
  and multiple-element arrays; it still checks current control, snapshot,
  schema/build/SDK and native validity at execution. This is not authorization
  to combine arbitrary fleets or a new batch-execution API.
- No HTTP/tool schema or model-side pagination is added. Capability availability
  may now advance from unresolved after current evidence is acquired. Frontend
  must use the actual capability/receipt state, not equate Recipe qualification
  with dispatch or an effect. No frontend code changes are required.
- Deterministic red/green tests reproduce the omitted-array case and reject
  empty, foreign-controlled, multi-member and stale witnesses. Local execution
  plus Headless-driver regression: 921 tests /276 subtests passed. Live MIA
  acceptance and subsequent Linux results are separately recorded in the port
  runbook. Frontend, Bridge and localization were not edited.

### 2026-11-15: Native AI Claim Lifecycle

- Backend: `stellaris/execution/native_play.py`, `platform/native_ports.py` and
  `platform/service.py`. No new model tools or HTTP claim/release routes.
- Existing POST `/api/platform/empires` with `enabled=false`, empire config
  with `execution_authorized=false` or empty `allowed_actions`, and
  `/api/platform/empire_selection` removals now release Native AI claims before
  returning success, without waiting for a tick or a busy model's Harness lock.
- If release fails, denied permissions have already been saved. The API returns
  503, `type="RuntimeError"`, with `Configuration saved; Native AI release pending:`
  and the actual reason. Frontend must re-read configuration, show that reason
  and not automatically restore permissions. Repeating removal can finish the
  release; replaying gameplay requests is not appropriate.
- Developer empire APIs retain their schema. `issues` can include
  `native_ai_release/<country_id>`. `native_ai_control_last_observation` is the
  confirmed release payload or null after proven process/generation/MP
  retirement. Null is not a fabricated `registered=false` observation. These
  values remain cached, developer-only and subject to bearer authorization.
- Session/endpoint changes retire the old cohort before publishing the new
  setting. Failure leaves the old session selection intact. Backend close
  reports release failures instead of discarding the owner. MP sticky-lock
  retirement is read-only and never unlocks OGAS or sends pause/resume/release.
- Backend verification: reviewed six-file integration passed Windows 1460 tests
  plus 281 subtests, with its missing-save case separately supplied and passed;
  broader Linux suite passed 2525 plus 1195 subtests (12 documented environment
  skips). The subsequent two-line ordering correction has Windows/Linux
  77-test targeted coverage. Final Source125 combined results: Linux 2527 plus
  1195 subtests; Windows 2535 plus 1200 subtests. Supplying the Windows fixtures
  passed the seven initially missing cases in an 86-test affected suite; only
  two Windows codec cases remain Linux-covered. See the port runbook for paths.
- Frontend adaptation remains **pending** with the frontend maintainer. No
  frontend, Bridge or localization source was modified.
- Live Linux 4.5.4 `platform-http12` subsequently passed 31 HTTP requests and
  17 independently read Native control checkpoints with Source125/Native104:
  two countries, immediate disable/revoke/empty-grants/selection-removal
  release, later explicit reclaim, session-label rebind, HTTP shutdown release
  while the game remained alive, and persisted restart/reclaim/close. Developer
  GET stayed authenticated and read-only. Zero gameplay Posts, Steps or model
  calls; both owned processes exited after saving. No new API fields or UI
  changes. This does not establish new-world HTTP rebind or loaded-MP AI
  passthrough; frontend adaptation status above remains unchanged.
- Separate `platform-world14` subsequently verified actual world Load generation
  2 -> 3 in the same Linux 4.5.2 PID/start/Runtime instance, using integrated
  Source130/Native130/Probe130. Stale authorization was rejected, both prior
  claims retired with fresh generation proof and no obsolete-world release,
  and fresh HTTP reclaim/shutdown release passed. Fourteen HTTP requests,
  five two-country checkpoints, zero gameplay Posts/Steps/model calls. This
  closes the new-world HTTP rebind gap stated for HTTP12, not loaded-MP
  passthrough. No additional API fields or frontend implementation changes.

### 2026-11-15: Dynamic Native Writer Token Evidence

- Backend: Native `command_builder.cpp`, `serialization_probe.cpp`, research
  `command_probe.cpp`, and Python `native_operations.py`. Both exact SDKs retain
  their module-global token descriptors; no observed token becomes a constant.
- Existing optional `submission_writer` evidence adds `command_token`,
  `token_source` (`immediate` or `module_global`), `token_getter_rva` and
  `token_global_rva`. Dynamic proof must match the exact SDK getter/global before
  the existing strict Writer/Reader/Clone/Execute correlation can succeed.
- No new API action, permission, unlock or model-side pagination. UI consumers
  may display these diagnostic fields, but must keep a pending old request
  separate from independently observed saved effects. Old Mission Pin73 remains
  pending; a fresh Track74 request is `submission_verified` with a separate
  saved tracking effect. No automatic replay or old receipt reclassification.
- Agent dual-version Native tests 8/8 and Probe tests 1/1 passed; the parent
  integrated execution/body Python suite passed 959 tests and 339 subtests.
  Final integrated dual-version rebuild/results are maintained in the port
  runbook. No frontend implementation changes are required for these optional
  evidence fields; frontend, Bridge and localization code were not edited.

### 2026-11-16: Mixed Native Research Queue Observation

- Backend: `services/stellaris_native_runtime/research_session.cpp` and
  `src/iag/stellaris/execution/native_domain.py`. Existing Native session and
  actor-state `research_state` arrays now retain proven country-scoped special
  projects instead of rejecting a legitimate mixed technology/project queue.
- Existing technology rows remain `{"area":1,"technology":"tech_doctrine_fleet_size_5"}`.
  A project row is `{"area":1,"special_project_id":237}`. Area values remain
  0/1/2. This is a queued country-scoped ID, not a global TPdxRef, technology,
  running/completed status, progress value or execution permission. A project-only
  queue is nonempty. No new route or action is introduced.
- Raw-state consumers must distinguish these two row shapes and preserve the
  difference between unknown observations and an explicit empty array. Unknown
  or malformed state cannot certify cancellation, and blocks new research
  submission. Existing actor authorization, process/world identity checks,
  multiplayer sticky lock and Native validation remain unchanged.
- Verification: exact two-version CTechQueueItem constructor/Writer/Reader
  evidence plus real 4.5.4 mixed records; focused Python 95 passed, 30 subtests,
  zero skips. Unmodified code fails 19 targeted counterexamples. Source154 Native
  CTest passes 9/9 for each version. Actual 4.5.4 ascension155 accepts the mixed
  queue actor and verifies tier0->1 plus unity debit9333 from saved state.
  Actual 4.5.2 actor452mixed87 matches project/technology records, claim/release
  and identity rejection, with zero Posts/Steps and byte-identical gamestate.
  Source157 integrated regression: 2563 passed, 1243 subtests, zero failures;
  all 12 Linux environment skips separately pass with current local fixtures.
- Frontend action: adapt any raw research diagnostics that assume every row has
  `technology`; display project rows distinctly without reporting an empty slot
  or completed research. Frontend/Bridge/localization are not modified here;
  UI adaptation remains with the frontend owner.

### 2026-11-16: Same-Item Research Save Fields

- Backend: `src/iag/stellaris/state/research_profiles.py::_queue_profile` now
  parses individual queue records. The selected technology, `progress` and
  `queue_date_raw` all come from that same record, never from an adjacent
  special project or later technology. API field names are unchanged.
- Actual frozen Country1 society data previously paired
  `tech_doctrine_fleet_size_5` with project237's date `2389.08.09`. The corrected
  `queue_date_raw` is the technology record's `2387.10.02`; raw progress remains
  `22901.36151`. Missing fields stay null. The date is still of unverified
  temporal meaning, not a verified start date or ETA. Project-only evidence
  does not establish an empty technology slot.
- Focused tests: 20 passed, zero skipped; old code failed eight of those
  cases. Independent frozen-save comparison changed only the affected date
  among the six checked areas. Source157 full integration passes 2563 tests
  plus 1243 subtests; the 12 Linux-skipped fixture cases separately pass locally.
  Commands and exact source/artifact identities are in the port runbook.
- Frontend: no new route/form is required; any display of raw research dates
  must retain the existing unknown temporal semantics and refresh derived
  observations. This backend correction does not edit historical audit data.
  No frontend, Bridge or localization code was changed.

