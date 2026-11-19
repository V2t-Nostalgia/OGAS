# Interface Contracts

This reference separates inspected transport behavior from historical detailed
domain schemas. Field lists describe data contracts, not copied frontend code.
No endpoint was invoked in this audit. [S06-S09]

## Desktop API

`window.ogasDesktop` is exposed by the sandboxed preload. Methods invoke fixed
IPC channels; subscriptions return unsubscribe functions. The actual response
wrapper matters:

| Group | Methods | Actual outer result |
|---|---|---|
| backend | state, logs | Raw state object / raw log array |
| backend | request, restart | `{ok:true,data}` or `{ok:false,error}` |
| settings | get, set | Wrapped |
| preferences | get, set | Wrapped |
| dialogs | chooseGame, chooseDirectory, chooseSave, chooseModuleArchive | Wrapped, including cancellation |
| modules | bundled | Wrapped |
| packs | list, install, remove | Wrapped |
| overlay | state, configure, setExpanded, toggle, setInteractive, dragBy, endDrag | Wrapped |
| app | info, focusMain | Wrapped |
| app | windowState | Raw state object |

Subscriptions are `backend.onStateChanged`, `packs.onChanged`, `overlay.onState`,
`app.onWindowState`, `app.onPowerState`, `app.onRoute`. Window state contains
focused/minimized/visible/fullscreen; power events contain suspended/onBattery.
Focus handoff carries a route string. Overlay pointer-interactivity and dragging
are accepted only from the overlay webContents in the Main handlers. [S06]

The historical contract abbreviates some dialog/app results as bare values;
current Main wraps them. Dialog cancellation data is an empty string for
game/directory/save and null for module archives. `app.info` data contains
version, packaged, platform, arch and userData. [S01 section 4; S06]

`backend.request` accepts path, optional GET/POST method, JSON body and timeoutMs.
The path is limited to `/api/platform/`; the Main/controller retains the bearer
token. Request timeout is clamped to 1-180 seconds. Error objects contain
message, status (possibly null), and payload (possibly null). Some Main-only
config requests can inject a stored model key for named roles; that key is not
returned to the renderer. [S06 BackendController.request, registerIpc]

Desktop settings contain setupComplete, session defaults, model defaults,
hasModelApiKey and loadError. A submitted modelApiKey is encrypted through
Electron safeStorage when available; empty clears it. Preferences are a separate
JSON object with a 64 KiB bound. These are separate from backend empire settings.

## HTTP envelope and route inventory

The server binds `127.0.0.1` on the selected port. Authentication requires a
bearer token. JSON responses have no-store caching. POST bodies are JSON objects
bounded at 2 MiB. Errors: 401 authentication, 404 non-platform path, 413 oversized
body, 400 missing/invalid fields or permissions, 503 unexpected exceptions with
`error` and `type`. Unknown platform operations are 400. Jobs have queued,
running, completed or failed states, with result/error. [S07]

All paths below have prefix `/api/platform/`:

| Route | Contract and result |
|---|---|
| GET status / health | session, empires, available_countries, empire_selection, jobs, errors, services, modules, version |
| GET saves | Optional directory; roots plus save records, newest first, default limit 300 |
| POST identity/inspect | save_path, optional follow_latest boolean (default true); returns job |
| POST identity/confirm | country_id; returns identity |
| GET identity / POST identity/clear | identity record or null |
| GET bridge/overview | `ogas.bridge.overview.v1` projection |
| GET bridge/galaxy | Optional since; `ogas.bridge.galaxy.v1` geometry/dynamic projection |
| GET bridge/executions | Optional limit; clamped 1-200; player execution projections |
| GET bridge/startup | steps and ready |
| GET events | after and limit; events, latest_seq, scanned_through |
| POST events/read / events/ack | seqs, seq or through_seq; updated count |
| GET/POST settings or session | Backend settings update; GET session returns current session status |
| GET/POST empires | List or register empire |
| GET/POST empire_selection | Governance selection |
| GET/POST empires/{id}/config | Per-empire settings; role patches merge |
| GET empires/{id}/health | Configuration/enablement health |
| GET/POST empires/{id}/chat | Stored messages / chat job and messages |
| GET empires/{id}/plans | Harness inspection; POST rejected |
| GET empires/{id}/state | Visible observation domains |
| GET/POST military/{id} | Military status / operation payload |
| GET/POST diplomacy/{id} | Diplomatic status / desktop action |
| GET modules / POST modules | Status; install job or enable/disable |
| GET capabilities | Executor capability catalog |
| POST rules/query | key/query, kind, limit; background true returns job |
| GET execution | Raw ledger; optional country_id |
| GET jobs/{id} | Active-session job, with identity_inspect exception |
| POST reload / connect | Observation reload / connection job |
| POST tick | Governance tick; run_models defaults true |
| POST shutdown | Server shutdown |

This inventory describes routed operations, not blanket permission to invoke
them. In particular, GET startup/events can initialize services or persist
events; a GET label alone does not establish side-effect-free evaluation.
[S07; S08 startup, events, _watch_diplomacy]

## Identity and observed state

Save records include path, file, campaign, campaign_dir, modified_at, size,
empire_name, game_date, version, ironman, synthetic_fixture. Inspection result
adds session_id, countries, player_candidates, observed_save and selected save
metadata. Country records expose country_id, name, human_player, country_type,
normal, eligible, ai_selectable and ineligible_reason. Identity includes
session_id, country_id, name, save_path, campaign_dir, follow_latest,
confirmed_at, confirmed_snapshot_id, verified and reason. [S08]

Overview contains identity, observation, posture, wars, economy, research,
military, territory, departments, attention, governance and diplomacy.
Observation carries game_date, revision, timeline, snapshot_id, source,
observed_at, checked_at and error. Snapshot identity is not a proof of native
effect. Current examples of section fields are:

- Economy: resources with key/stockpile/net_monthly; research_total_monthly,
  colonies, pops and power. Missing metrics can be null.
- Research: fields with area, current technology_id/progress_points,
  auto_researching, monthly_output; known_technologies is a count. Raw research
  points are not a completion percentage or ETA.
- Military: fleet_count, military_power and fleet records carrying identity,
  location, ship count, power and operational indicators.
- Departments: role, label, kind, configured, state, model, active_plan and
  error. The current builder does not populate the historical last_activity_at
  field. One active job can mark all configured departments working; that is
  empire-job activity, not measured per-role utilization.
- Governance: delegated, governed, autonomy_enabled, execution_authorized,
  allowed_actions. These do not independently establish live native authority.

The galaxy projection includes geometry_key, snapshot_id, game_date, geometry,
dynamic and visibility. Geometry contains bounds, systems (id/name/x/y/star_class)
and hyperlanes. Dynamic carries system ownership/visibility, countries and
fleets. Only known systems and connecting known lanes are included by the
projection. Same geometry_key in since returns null geometry. Historical map
orientation mirrors raw x. Current projection uses raw save coordinates.
[S01 section 5.3; S08 galaxy]

## Plans, execution and events

Harness inspection includes empire, config/config_setup_errors, plans, schedule,
intents, corrections, cadence, recent_audit, leader_context and compressed_history.
Plan tasks have node_id, title, objective, due, depends_on, state, action and
failure/acceptance/verification information. An action carries action_type,
target_id, arguments and priority. Intent state and receipt are distinct.
[S01 section 5.7; S07 plans route; S09 harness]

Current Bridge ledger mapping:

| Raw state | phase | verification_tier |
|---|---|---|
| dispatching | submitted | null |
| provisional_pending_save, execution_observed, pending_save | accepted | null |
| confirmed_by_packet | verified | packet |
| confirmed_by_save | verified | save |
| confirmed_domain_state | verified | domain_state |
| uncertain | uncertain | null |
| rejected, failed, cancelled | same named phase | null |
| Unrecognized raw state | uncertain | null |

Execution records include request_id, created_at, action_type, application_id,
origin, phase, verification_tier, raw_state, error, summary, receipt and arguments.
The current origin field is inferred from a `domain-` request-ID prefix, not an
independent execution proof. [S08 executions]

Events contain seq, created_at, game_date, country_id, kind/category/severity,
requires_attention, title, detail, refs, read and acknowledged. Some execution
events add phase and verification_tier. Read/ack are separate columns. No push
event channel exists in the inspected HTTP route dispatcher. [S07-S08]

## Domain action payload reference

The following detailed fields are **Historical Requirement**, not a fresh
end-to-end validation of every domain action. Their current HTTP dispatch into
military_action/diplomacy_action is verified. [S01 sections 5.8-5.9; S09]

Military POST uses operation: create_group, create_operation, edit_operation,
release_task or release_control. Group identity comprises group_id, role,
flagship_fleet_id, member_fleet_ids, formation_level and anchor_system_id.
Operation geometry comprises start_system_id, endpoint_system_id, attack_line,
flank lists; allocation adds required_power, weights and groups/group_id.
Release payloads identify operation/group/fleets, optional assign_to and reason.

Diplomacy POST uses action and a client request_id for one persistent intent.
Relevant action families and identifiers are:

- mail_send: recipients, msg_type, visibility, content, reply_to, payload.
  proposal payload includes proposalType/terms/expiresAfter; response includes
  decision/reason/counterTerms; declaration includes declarationType/effectiveAt/
  parameters; ultimatum includes demands/deadline/consequenceSequence.
- meeting_request: recipients/content/urgency; meeting_invite_response:
  meeting_session_id/accept; send_text: room_id/content; meeting_speech_limit:
  meeting_session_id/limit; meeting_complete: meeting_session_id.
- joint_draft_create: publication_type/title/body/signatories and optional
  meeting_session_id/room_id; ad_hoc_communique: room_id/signatories/title/body.
- joint_draft_revise: draft_id/title/body; approve: draft_id/revision/document_hash;
  reject/cancel/publish: draft_id; mail_retry: mail_id.
- commitment_record, commitment_update and relation_set were described as
  department-driven rather than ordinary player forms.

Historical war declarations cite ultimatum_id and
`wg_ogas_enforce_demands` as war_goal_id. QUESTIONS Q9 records uncertainty about
payload placement; this package does not upgrade that note to exhaustive
current protocol verification. Q8's 8000-character client note bound and Q10's
flagship membership assumption also remain separately identified.

## Actual privacy checks and exceptions

**Verified Current Fact / Known Gap [S07-S09].** Private empire chat/plans/state,
military, diplomacy and country-qualified execution routes call guard_private.
That guard rejects a different country only when a player identity already
exists. It is not a no-identity rejection. require_player checks record existence,
not verified=true. Other scope/registration checks still apply.

Raw execution without country_id queries the session-wide ledger. Status jobs
and GET job lookup are session-filtered, not player-country-filtered. Explicit
event IDs passed to mark are not re-scoped in mark_events; through_seq takes a
different, visibility-filtered path. These facts conflict with an unconditional
claim that every private route is player-only. The runtime reachability and
data exposure of these cases were not dynamically exercised in this audit.
