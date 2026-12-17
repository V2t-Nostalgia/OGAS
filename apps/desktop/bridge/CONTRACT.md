# OGAS Bridge — Semantic Architecture Contract

Author: parent architect (integration owner). Audience: the frontend creator.
Updated 2026-11-14 against `docs/integration/FRONTEND_BACKEND_HANDOFF.md`.
The dated unified handoff and actual backend contracts supersede older baseline markers.
This document describes **what OGAS is and what the application layer
offers**. It deliberately says nothing about how any earlier interface looked.
Every visual and interaction decision belongs to the frontend creator.

Status markers used below:

- **[live]** — exists in the backend at baseline `fd975cde` and is callable now.
- **[parent]** — application-boundary route/API the parent is adding for the
  new bridge. It may arrive while you work; code against the contract, handle
  `Unknown platform operation` / transport errors honestly, and ask the parent
  if a shape is unclear.
- **[gap]** — a real integration that is absent or unverified. The UI must
  say so plainly; never simulate it.

---

## 1. What OGAS is

OGAS is an autonomous Stellaris empire-governance platform. One player plays
one empire in a single-player Stellaris session. OGAS independently governs
any number of other (AI) empires in the same session, and may optionally be
delegated governance of the player's own empire.

Conceptual flow (keep these distinctions visible in the product):

```
Game Session / Empire Identity
  → World Observation (save files, fog-of-war filtered per empire)
  → Supreme Leader and Departments (LLM roles + deterministic systems)
  → Plans / GameDate Scheduling (PlanBook)
  → Execution Broker (authority, idempotency, receipts)
  → Native Game Execution (in-process runtime inside Stellaris)
  → Receipts / Observation / Verification
  → Player Interface (this bridge)
```

### 1.1 Organization per empire

| Department | Nature | Notes |
|---|---|---|
| Supreme Leader (`supreme_leader`) | LLM, long-horizon | Reviews every 3–5 game years (`leader_review_interval_years`, default 4, range 3–5) plus justified event-driven intervention. Authorizes strategy. |
| Economy / Domestic (`economy`) | LLM | Autonomous economic + domestic governance, including all research decisions, plans and feedback. |
| Diplomacy (`diplomacy`) | LLM | Reasons about relations; acts through Galaxy Meeting. Its `system_prompt` is also the empire's diplomatic policy. |
| Military (`military`) | Department + planning/control domain | Real department; may share a model or have none. Owns ArmyGroups/operations. |

These are the only four roles. Each department finalizes its own plans.
Research is an observation domain, not a department or configurable decision mode.
Retired role/configuration data requires the backend's explicit offline migration;
the UI never aliases it to another role. An obsolete saved chat preference blocks
the composer until the user explicitly selects a current role.

Departments and plans are **persistent organizational entities**, not chat
sessions. A department may be: unconfigured (no model), configured but idle,
working (a job is running for that empire), or in error.

### 1.2 Truth tiers (never collapse these)

1. **Response** — text a department said.
2. **Proposal / plan** — a structured plan recorded in the PlanBook.
3. **Submitted** — an execution request was handed to the Broker.
4. **Accepted** — the runtime/domain accepted the request. *Not* proof of effect.
5. **Verified** — effect confirmed (by packet, by a later save, or — for OGAS-
   internal domains — by recorded domain state).
6. **Uncertain** — outcome unknown; OGAS will **not** resend. Needs inspection.
7. **Failed / Rejected / Cancelled** — terminal negative outcomes.

"Accepted" must never be displayed as success of the effect. Auto-dismissing a
notification never changes any of these states.

---

## 2. Authority and visibility rules (hard requirements)

- **Viewpoint.** The player's operational viewpoint is the empire they actually
  play (the save's human-player country), subject to Stellaris fog of war. All
  maps, intel, fleets and summaries come from that empire's permitted view.
- **Other managed empires.** The player may configure their *ordinary
  settings* — model provider/endpoint/model name/API key, system prompts,
  department options, automation preferences, execution grants — but must not
  see their private reasoning, conversations, plans, intelligence, or game
  knowledge. The backend enforces this [parent]; the UI must not try to route
  around it (no "peek" views for AI empires).
- **No substitute authority.** The UI never fabricates readiness, receipts,
  verification, game data or maps. If data is missing, say so.
- **API keys are write-only.** The UI may send a key; the backend only ever
  returns `has_api_key: true|false`.
- **Execution authority** comes only from per-empire grants
  (`execution_authorized` + `allowed_actions`) *and* a live native session that
  authorizes the actor country. Without a live native session, game writes are
  refused by the backend; OGAS-internal actions (chat, diplomacy notes, plan
  drafting) still work.
- **Session administration** (diplomacy settings, ending a diplomacy session)
  requires the authenticated desktop operator — that is the bridge itself; AI
  models can never obtain it.

---

## 3. Runtime environment of the bridge

- Electron 45 desktop app. The renderer is **sandboxed**: no Node.js, no
  `require`, context isolation on. Everything privileged goes through
  `window.ogasDesktop` (section 4).
- The renderer is served from the custom origin `ogas://app/` (dev harness:
  `http://127.0.0.1:<port>/`). The bridge directory `apps/desktop/bridge/` is
  the web root: `index.html` = main bridge window, `overlay.html` = in-game
  overlay window. Use **relative URLs** only.
- **No build step, no npm dependencies, no CDN, no network.** Plain modern
  JavaScript ES modules (Chromium ~140+), HTML, CSS. Canvas 2D / WebGL / Web
  Audio / Web Animations are available. Any font must be bundled locally
  (record its license) or use system fonts; CJK text falls back to system
  fonts (`Microsoft YaHei`, `PingFang SC`, `Noto Sans CJK SC`).
- Content-Security-Policy will be strict: `default-src 'self'`; scripts only
  from `'self'`; no inline `<script>` blocks, no `eval`, no inline event
  handler attributes. Inline `style` attributes and CSSOM are fine. `blob:` and
  `data:` are allowed for images, media and fonts.
- Windows primary target; must also run on Linux (dev). Handle 1280×720 laptops
  through 1440p/4K, OS scaling (devicePixelRatio 1–3), resizing, multi-monitor.
- Language: all user-facing strings through a message catalog. Ship English
  (`en`) complete and Simplified Chinese (`zh-CN`) for the core flows (falling
  back to `en` for long-tail strings). Backend error messages arrive in English
  or Chinese — display them verbatim inside your own framing.

---

## 4. Desktop bridge API — `window.ogasDesktop`

All methods return Promises. Methods returning `{ok, data}` resolve to either
`{ok: true, data}` or `{ok: false, error: {message, status, payload}}` — they
do not throw for backend errors.

### 4.1 `backend` [live]

| Method | Result |
|---|---|
| `state()` | `{phase, message, version, restartAttempt, byoaBaseUrl}`; `phase ∈ stopped, starting, ready, error, restarting, stopping`. The BYOA address is a loopback origin when ready. |
| `onStateChanged(fn)` | subscribe; returns unsubscribe fn |
| `request({path, method?, body?, timeoutMs?})` | `{ok, data}`; `path` must start with `/api/platform/`; GET and POST are supported. DELETE is limited to individual BYOA token and registration routes. |
| `restart()` | `{ok, data: state}` |
| `logs()` | array of sanitized backend log lines (`"[stdout] ..."`) — real process output, usable in the startup terminal and Developer Mode |

The backend is a local Python process started by Electron. It is "ready" only
after it prints its readiness handshake. Restarts happen automatically on
crash (bounded attempts).

### 4.2 `settings` [live] — desktop-local defaults

`get()` → `{ok, data: {setupComplete, session:{session_id,name,save_path,save_directory,game_root,native_endpoint}, model:{base_url, model, provider, transport, model_context_window_tokens, max_input_tokens, max_output_tokens}, hasModelApiKey, loadError}}`;
`set(value)` with the same groups (+ optional `modelApiKey` string, stored
encrypted by the OS keychain; empty string clears it). The optional token fields
are numbers or null and copy into the department model drafts when applying defaults.

### 4.3 `preferences` [parent] — bridge UI preferences

`get()` → `{ok, data: object}`; `set(patch)` → `{ok, data: merged}`.
A JSON object ≤ 64 KiB persisted per user. You own its schema (theme id,
celestial default, cinematic id / skip, sound volumes, quality, animated
background off, reduced motion, developer mode, notification durations,
locale…). The main process reads only `overlay.*` keys (see 4.6).

### 4.4 `dialogs` [live + parent]

`chooseGame()` (Stellaris executable), `chooseDirectory(title)`,
`chooseModuleArchive()` → `{filename,url,sha256,size}` or `null`,
`chooseSave()` [parent] → absolute path of a `.sav` or `""`.

### 4.5 `packs` [parent] — themes and startup cinematics

Two separate customization systems share one container format.

- `packs.list()` → `{ok, data: {themes: Pack[], cinematics: Pack[]}}`
  where `Pack = {kind, id, name, version, author, description, source: "builtin"|"user", base_url, manifest, error?}`.
  `base_url` is an origin-relative URL ending in `/` from which every file in
  the pack can be fetched (`fetch(base_url + manifest.entry)`, CSS `url()`,
  `<img>`, `<audio>`, `FontFace`).
- `packs.install(kind)` → opens a picker for a `.zip` or folder, validates,
  copies into the user's pack directory, returns `{ok, data: Pack}`.
- `packs.remove(kind, id)` → user packs only.
- `packs.onChanged(fn)` → subscribe.

**Container format** (fixed by the parent): a directory (or zip of it)
containing `manifest.json`:

```json
{ "format": "ogas-pack/1", "kind": "theme" | "cinematic",
  "id": "lowercase-id-3-64", "name": "Display name", "version": "1.0.0",
  "author": "optional", "description": "optional",
  "entry": "theme.json | cinematic.json (relative path)" }
```

Allowed file types inside packs: `.json .css .png .jpg .jpeg .webp .svg .gif
.ogg .mp3 .wav .woff2 .woff .ttf .otf .txt .md`. **No JavaScript** — packs
are data. Max 64 MiB per pack. Builtin packs live in
`apps/desktop/bridge/packs/<kind>s/<id>/` (e.g. `packs/themes/blue-white-star/`)
and must use exactly the same mechanism as community packs; the official
cinematic is a builtin cinematic pack.

**You define** the content schemas behind `entry` (theme tokens / lighting /
motion / sound; cinematic timeline steps) and document them in
`apps/desktop/bridge/docs/PACKS.md` with a worked example. A cinematic
timeline must be able to bind to **real** initialization progress (section
11) rather than scripted fake progress, and must be skippable.

### 4.6 `overlay` [parent] — in-game overlay window

The main process owns a second, frameless, transparent, always-on-top window
that loads `overlay.html`. It is click-through except where the overlay asks
for input.

| Method / event | Meaning |
|---|---|
| `overlay.state()` | `{enabled, expanded, corner, position:{x,y}|null, hotkey, beaconHidden, interactive, bounds}` |
| `overlay.configure({enabled?, hotkey?, corner?, beaconHidden?})` | persist + apply (hotkey is an Electron accelerator, e.g. `Alt+Shift+O`); result includes `hotkeyRegistered: bool` |
| `overlay.setExpanded(bool)` / `overlay.toggle()` | collapse to beacon / expand panel (window resizes) |
| `overlay.setInteractive(bool)` | overlay window only: `true` while the pointer is over beacon/panel, otherwise clicks pass through to the game |
| `overlay.dragBy(dx, dy)`, `overlay.endDrag()` | overlay window only: move the beacon; position persists |
| `overlay.onState(fn)` | subscribe (fires on hotkey toggle too) |
| `app.focusMain(route?)` | bring the main bridge forward, optionally at a route |

`corner ∈ top-left, top-right, bottom-left, bottom-right`. Collapsed window
size ~ 56×56 CSS px; expanded panel ~ 380×520 CSS px anchored to the beacon
corner. The overlay must be cheap: no full-screen canvas, no starfield, minimal
timers, pause animation when collapsed.

### 4.7 `app` [live + parent]

`info()` → `{ok, data: {version, buildId, channel, appId, productName, packaged, platform, arch, userData, channelUserData}}`;
`onWindowState(fn)` [parent] → `{focused, minimized, visible, fullscreen}`;
`onPowerState(fn)` [parent] → `{suspended, onBattery}`;
`focusMain(route?)` [parent]. Also use `document.visibilityState`.

### 4.8 `modules.bundled()` [live]

Optional module archives shipped with the installer:
`[{module_id, version, filename, sha256, size, url}]`.

---

## 5. Platform HTTP API (through `backend.request`)

All paths are under `/api/platform/`. Errors: HTTP 400 for validation /
permission errors (`{error}`), 503 for internal failures (`{error, type}`).
`body` is JSON. Long work runs as **jobs**: `{job: {job_id, kind, session_id,
country_id, state}}`; poll `GET jobs/{job_id}` → `state ∈ queued, running,
completed, failed`, plus `result` or `error`.

### 5.1 Status [live]

During multiplayer observation, `session.multiplayer_guard` and launch preflight's
`multiplayer_guard` may carry these fields in `ogas.multiplayer_guard.v1`.

| Field | Meaning |
| --- | --- |
| `room_state`, `room_route`, `room_reason` | `controlled / uncontrolled / unknown`, `host / list / direct / unknown`, and a localized reason key such as `too_short` or `no_challenge` |
| `room_generation`, `room_sequence` | Process-local connection generation and observation sequence |
| `room_rejected_event`, `room_same_server_probe`, `room_submitted_event`, `room_accepted_event` | Ordered events for this attempt. Zero or an omitted field means absent. The optional same-server probe does not qualify as a rejection or acceptance. |
| `room_row_protected`, `room_digest_equal`, `room_target_equal`, `room_route_equal`, `room_lobby_equal`, `room_peer_equal` | Positive evidence only. False also covers unavailable data and inapplicable comparisons. The peer comparison uses the resolved server ID for a list entry. |

The private T-407 C build can report `single_player=false` together with
`room_state=controlled`, `room_reason=verified`, and `write_allowed=true`.
This admits only the current local player seat (`live_player_country_id`) to
the ordinary authorized player path. The multiplayer verdict alone grants
nothing. A lobby, loss of evidence or a room change can still show
`write_allowed=false`. Refresh the current status and display the lock in
that case. Keep managed empires and finance disabled. Only `uncontrolled`
adds a persistent room lock. Existing revocations and integrity failures remain binding.
Older guards omit these fields. Use their existing lock semantics. Display the
specific reason and the direct-join instructions in both languages. Never ask
for the game password in Bridge. No secret, checksum value or server ID is exposed.

For controlled clients, an execution with `phase=verified`,
`raw_state=confirmed_by_live_read`, `verification_tier=live_read` is
“Confirmed by live read” / “已由实时读数确认”. Only the backend can
confirm it. The host continues to use save confirmation. Pending acceptance
does not confirm the declared effect.

`GET status` →
```json
{ "version": "0.6.0a5",
  "session": { "mode": "unknown|single_player|multiplayer",
               "write_allowed": false, "reason": "...",
               "authorized_country_ids": [], "session_id": "...",
               "game_date": "2231.04.12", "snapshot_id": "<sha256>|null" },
  "empires": [{"country_id": 3, "name": "...", "enabled": true}],
  "available_countries": [Country],
  "empire_selection": {"manage_player": false, "player_country_id": null,
     "ai_country_ids": [], "normal_empire_count": 9, "max_ai_empires": 8},
  "jobs": [Job], "errors": {"observation": "...", "military/3": "..."},
  "services": {"backend": "running", "scheduler": "running|manual",
               "diplomacy": "running|inactive"},
  "modules": [{"module_id","version","enabled","loaded","error"}] }
```
`Country = {country_id, name, human_player, country_type, normal, eligible,
ai_selectable, ineligible_reason}`. Only `normal` countries can be managed;
fallen/awakened empires, enclaves etc. are never selectable.

### 5.2 Session establishment and identity [parent]

| Route | Semantics |
|---|---|
| `GET saves` (`?directory=` optional) | Scan real local Stellaris save folders (default OS locations + configured directory). → `{roots:[{path, exists}], saves:[{path, campaign, campaign_dir, file, modified_at, size, empire_name, game_date, version, ironman}]}` newest first. `empire_name`/`game_date` come from the save's own metadata. |
| `POST identity/inspect {save_path, follow_latest?=true}` | Binds the session to that save's campaign and loads it (a job — large saves take seconds). Job result: `{session_id, game_date, save:{...}, countries:[Country], player_candidates:[Country]}`. `player_candidates` = normal human-player countries in the save. Fails while governance work is running for another session. |
| `POST identity/confirm {country_id}` | Confirms the player's actual playable empire. Must be a normal human-player country of the loaded save. → `{identity}` |
| `GET identity` | `{identity: {session_id, country_id, name, save_path, campaign_dir, follow_latest, confirmed_at, verified: bool, reason}|null}`. `verified` re-checks the *current* observation: same session, empire still present and still the human player. |
| `POST identity/clear` | Forget the confirmed identity (return to login). |

Identity confirmation is the moment the bridge transitions from the login
terminal into the startup sequence.

### 5.3 Bridge projections for the player's empire [parent]

Compact, viewpoint-filtered projections designed for the bridge (the backend
extracts only what the scene needs and caches per observation revision).
Every section has `available: bool` and `error: string|null`; any individual
field may be `null` when the save does not provide it — show that honestly.

`GET bridge/overview?locale=en` (also accepts `zh-CN`) →
```json
{ "schema": "ogas.bridge.overview.v1",
  "identity": {...}, "observation": {"game_date","revision","timeline",
     "snapshot_id","observed_at","checked_at","error"},
  "posture": "peace|war|unknown",
  "wars": [{"war_id","opponents":[{"country_id","name"}]}],
  "player_events": {"available","error","game_date","truncated",
     "items":[{"event_key","saved_event_id","title","department","source":"save",
        "status":"scheduled|readiness_unknown","date",
        "options":[{"definition_ordinal","labels":[{"key","text"}],"available":null}],
        "options_truncated":false}]},
  "economy": {"available","error",
     "resources":[{"key":"energy","stockpile":1234.5,"net_monthly":12.3}],
     "colonies": 7, "pops": 143, "notes": []},
  "research": {"available","error",
     "fields":[{"area":"physics|society|engineering","current":{"technology_id","progress_points":0}|null,
       "slot_status":"selected|empty|unknown", "progress_quality":"observed|unknown",
       "selection_started_at":null, "stored_research_points":null, "queue_observation":"...", "monthly_output":null}], "semantics":{}},
  "military": {"available","error","fleet_count":5,"military_power":12345.0,
     "fleets":[{"fleet_id","name","system_id","system_name","power","ships","state"}]},
  "territory": {"systems_owned","systems_known","colonies","starbases"},
  "departments": [{"role","label","configured","state":"unconfigured|idle|working|error|disabled",
     "model": "provider/model|null","active_plan":{"plan_id","title","done","total"}|null,
     "last_activity_at": "ISO|null","error": "...|null"}],
  "attention": [{"id","severity":"info|notice|warning|critical","kind","title","detail",
     "route":"diplomacy|military|command|settings|events", "refs":{}}],
  "governance": {"delegated": false, "autonomy_enabled": false,
     "execution_authorized": false, "allowed_actions": []},
  "diplomacy": {"available": true, "reason": null, "counterparts": 3} }
```
Player event records are dated save evidence. An option with `available:null`
has unknown availability, and the renderer should display the supplied
localized text or stable key. A future current Runtime item uses
`source:"runtime"`, `status:"waiting_for_player"`, `open_event_id`, and Boolean
option availability. Both sources are read-only in Command → Plans.

Resource keys you may see: `energy, minerals, food, consumer_goods, alloys,
influence, unity, physics_research, society_research, engineering_research,
volatile_motes, exotic_gases, rare_crystals, sr_*` (strategic). Unknown keys
should still render generically.

`GET bridge/galaxy` (`?since=<geometry_key>` optional) →
```json
{ "schema": "ogas.bridge.galaxy.v1", "geometry_key": "...",
  "snapshot_id": "...", "game_date": "...",
  "geometry": { "bounds": {"min_x","max_x","min_y","max_y"},
     "systems": [{"id","name","x","y","star_class":null}],
     "hyperlanes": [[12, 40], ...] } | null,
  "dynamic": { "systems": [{"id","surveyed","owner_country_id":null,
        "owned_by_player","colonies","starbase"}],
     "countries": [{"country_id","name","relation":"self|known|at_war"}],
     "fleets": [{"fleet_id","name","owner_country_id","system_id",
        "power","ships","kind":"military|civilian","in_transit","target_system_id","hostile"}] },
  "visibility": "player_known_systems_only" }
```
`geometry` is `null` when `since` equals the current `geometry_key` (cache it
client-side; geometry only changes when the player discovers systems or the
session/timeline changes). Coordinates are raw save coordinates; to match
Stellaris' on-screen orientation **mirror the x axis** (`screen_x = -x`).
Only systems the player has discovered appear. **There is no other source of
galaxy data — never invent systems, lanes, borders or fleets.**

`GET bridge/executions?limit=50` →
```json
{ "executions": [{ "request_id", "created_at", "action_type", "application_id",
   "origin": "native|domain", "phase": "submitted|accepted|verified|uncertain|failed|rejected|cancelled",
   "verification_tier": "domain_state|packet|save|null",
   "raw_state": "...", "error": "...|null", "summary": "...", "receipt": {...} }] }
```
Phase mapping from raw ledger states: `dispatching → submitted`;
`provisional_pending_save, execution_observed → accepted`;
`confirmed_by_packet → verified(packet)`; `confirmed_by_save → verified(save)`;
`confirmed_domain_state → verified(domain_state)` (an OGAS-internal record,
e.g. a diplomatic note filed or an operation planned — label it "recorded",
not "in-game effect"); `uncertain → uncertain`; `rejected/failed/cancelled` as
named. The full `receipt.evidence` is for on-demand detail views.

`GET bridge/startup` → real subsystem initialization state for the startup
sequence (section 11):
```json
{ "steps": [{"id":"backend|store|modules|observation|identity|diplomacy|military|harness|native|scheduler",
   "label":"...", "state":"pending|running|ok|warning|unavailable|error",
   "detail":"...", "at":"ISO|null"}], "ready": true }
```
`ready` becomes true when every *required* step is `ok`/`warning`;
`unavailable` (e.g. native runtime absent) is allowed and must be shown as such.

### 5.4 Events and attention [parent]

`GET events?after=<seq>&limit=100` → `{events:[Event], latest_seq}`,
`POST events/read {seqs:[...]}` or `{through_seq}`, `POST events/ack {seq}`.
```json
Event = { "seq": 812, "created_at": "ISO", "game_date": "2231.04.12|null",
  "kind": "department_reply|plan_updated|execution_finished|execution_uncertain|diplomacy_inbound|meeting_invitation|draft_awaiting_signature|military_warning|observation_changed|connection|job_failed|config_error|crisis",
  "category": "department|execution|diplomacy|military|crisis|system|connection",
  "severity": "info|notice|warning|critical", "requires_attention": false,
  "title": "...", "detail": "...", "country_id": 3,
  "refs": {"job_id","request_id","plan_id","mail_id","meeting_session_id","draft_id","operation_id","role"},
  "read": false, "acknowledged": false }
```
Events concern the player's own empire and the system; never other empires'
private activity. Poll every few seconds (no push channel exists). `read` and
`acknowledged` change **only** through explicit `events/read` /
`events/ack` calls made because of a deliberate player action.

### 5.5 Empires, configuration and governance [live]

- `GET empires` → `{empires:[{country_id,name,enabled}]}`.
- `GET empire_selection` / `POST empire_selection {manage_player: bool,
  player_country_id?: int, ai_country_ids: [int]}` — which empires OGAS
  governs. `manage_player=true` delegates governance of the player's own empire
  to OGAS departments. Requires a loaded save. → `{selection, empires}`.
- `GET empires/{id}/config` → 
  ```json
  { "roles": { "supreme_leader": {"model": {"provider":"openai|anthropic|responses|chat_completions_compatible|anthropic_messages_compatible|responses_compatible",
                 "base_url":"https://...", "model":"name", "transport":"raw_http",
                 "has_api_key": true}, "reasoning_effort":"minimal|low|medium|high",
                 "system_prompt": "...", "request_options": {}},
               "economy": {...}, "diplomacy": {...}, "military": {...} },
    "experts": [ {"expert_id","model":{...},"reasoning_effort","system_prompt"} ],
    "leader_review_interval_years": 4,
    "execution_authorized": false, "allowed_actions": ["*"|action_type...],
    "permission_revision": 7 }
  ```
  `POST empires/{id}/config` with a partial patch (roles merge per role). To
  set a key send `roles.<role>.model.api_key`; it is moved to the secret store.
  The model's optional token budgets are positive integers or null to use the
  endpoint preset. The top-level `max_tool_schemas` sets the optional tool
  definitions budget for this empire (1–32 or null to restore the default).
  Validation errors come back as 400. Experts are optional advisers, not model
  departments: default consultation count is zero. A fresh Supreme Leader grant
  may authorize at most two for one specific event/department/discussion and
  current snapshot. Urgency alone does not grant consultation permission.
- `GET empires/{id}/health` [parent] → `{enabled, governed, config_setup_errors:
  ["model_not_configured:economy", ...], max_tool_schemas,
  roles:{role:{configured, has_api_key, model_budget?}}}`
  — safe for any managed empire. Configured roles expose the effective
  `model_context_window_tokens`, `max_input_tokens` and `max_output_tokens`
  under `model_budget`.
- Private routes — `empires/{id}/chat`, `empires/{id}/plans`,
  `empires/{id}/state`, `military/{id}`, `diplomacy/{id}`,
  `execution?country_id=` — are **only for the player's confirmed empire**
  [parent enforcement]. Config/health routes work for every managed empire.

Backend settings: `GET settings` / `POST settings {patch}` with keys
`name, save_path, save_directory, game_root, native_endpoint, enabled_mods,
mod_user_data_dir, rules_parser, rules, diplomacy, read_launcher_order,
dlc_load_path, order_source, poll_seconds (1–60), autonomy_enabled (bool),
game_version`. (Session/save binding should go through 5.2, not raw settings.)
`autonomy_enabled` = whether departments run model-driven governance on each
new observation. `POST reload` re-reads the save without running models.
`POST connect` (job) asks the native runtime to connect [gap: no live native
runtime in the dev environment; expect a failure message].

### 5.6 Conversations with departments [live]

Each role of the player's empire (`supreme_leader`, `economy`, `diplomacy`,
`military`) is one persistent agent session. Talking to a minister never
depends on the game being paused, linked or in any governance phase; the input
is accepted whenever an empire is selected, and inputs posted while the
minister is busy queue in order. The player can interrupt the running turn at
any time.

- `POST empires/{id}/chat {role, message}` (1–12000 chars) → immediately
  `{input_id, session_id, text, kind, at}`. The message enters the role's
  session; it runs when earlier inputs finish. The desktop never re-posts a
  player message.
- `GET empires/{id}/chat?role=<role>` → that session's transcript:
  ```
  { role, session_id,
    items: [ … ],      // persisted entries, in order
    turns: [ {type:"turn.completed"|"turn.failed"|"turn.interrupted", turn_id, at, rounds, tool_calls, usage, error?} … ],
    live: { epoch, cursor, turn_id|null, items:[ {item_id, item_type, text, name?, arguments?} … ] },
    running: input_id|null, queued: [ {input_id, text, kind, at} … ] }
  ```
  Item types: `user_message` (`kind:"user"|"wake"`; wake entries are background
  wake-ups, not player speech), `reasoning` (`text`), `agent_message`
  (`text`, `partial` when the stream broke off), `tool_call` (`name`,
  `arguments` JSON string; no `ok` key while executing, then `ok, seconds,
  result, result_chars`).
- `GET empires/{id}/agent/events?after={cursor}&epoch={epoch}&wait={≤25}` →
  long-poll `{epoch, cursor, reset, events:[…]}` covering all four roles of the
  empire (each event carries `role`, `session_id`, `turn_id`, `seq`, `at`).
  The request `timeoutMs` must exceed `wait`. Events:
  `turn.started {kind}`, `turn.retrying {error, delay_seconds}`,
  `turn.completed|turn.failed|turn.interrupted {rounds, tool_calls, usage, error?}`,
  `item.started {item_id, item_type, name?, arguments?}`,
  `item.delta {item_id, item_type, delta}` (agent_message and reasoning text),
  `item.completed {item}`, `input.queued {input_id, text, kind}`,
  `context.compacted`. `reset: true` invalidates the cursor (backend restart
  or falling too far behind): reload the transcripts — their `live` carries the
  already-streamed text and the fresh `epoch`/`cursor` — and continue.
- `POST empires/{id}/agent/interrupt {role}` → `{interrupted: bool}`; ends the
  role's running turn. Queued inputs are unaffected.

The full AI Command workspace, the summonable side drawer and the overlay's
comms tab are three views of **the same** session store: one long-poll loop per
empire feeds all roles; rows keyed by `item_id` are never rendered twice.
Player messages, streamed reasoning, replies and tool calls interleave in one
timeline in the order they happened; turn endings (`failed` with its error
text, `interrupted`, `retrying` with its cause) appear in place.

### 5.7 Plans and scheduling [live]

`GET empires/{id}/plans` →
```json
{ "schema": "iag.harness.empire.v1", "empire": {...},
  "config_setup_errors": ["model_not_configured:military"],
  "config": {"leader_review_interval_years", "diplomacy_interval_years",
             "department_review_interval_years", "expert_ids", "reasoning_effort": {}},
  "plans": [{"role","plan_id","status":"active|cancelled|...","updated_at",
     "plan": {"plan_id","title","objective","revision","role","strategy_summary",
       "tasks":[{"node_id","title","objective","due":"YYYY.MM.DD|null","depends_on":[],
         "state":"planned|claimed|accepted|verified|rejected|failed|uncertain|correction_required|cancelled",
         "action":{"action_type","target_id","arguments","priority"},
         "accepted_at","verified_at","failure"}]}}],
  "schedule": [{"role","plan_id","node_id","due_date","priority","depends_on","action","state","intent_id"}],
  "intents": [{"intent_id","role","plan_id","node_id",
     "state":"prepared|submitting|accepted|verified|rejected|failed|uncertain|deferred",
     "request":{},"receipt":{"accepted","verified","run_id","error","evidence"},"error","created_at","updated_at"}],
  "corrections": [{"correction_id","role","plan_id","node_id","observed","expected","status":"pending|consumed","created_at"}],
  "cadence": {}, "recent_audit": [{"event","payload","created_at"}],
  "leader_context": {}, "compressed_history": ... }
```
GameDate is `YYYY.MM.DD` with 12×30-day months. Plans are authored by
departments; the player cannot directly edit, pause or cancel individual plan
nodes in this release — do not invent those controls. Present plans,
schedule-by-game-date, progress, deferrals and corrections intelligibly.

### 5.8 Military [live]

`GET military/{player_id}` →
```json
{ "schema": "iag.military_status_summary.v1",
  "groups": [Group], "army_groups": [Group],
  "operations": [Operation], "observed_snapshot_id": "...",
  "map": {"systems":[{"id","system_id","name","x","y","owned","surveyed"}],
          "edges":[{"source","target"}], "source_snapshot", "country_id"} }
Group = {"group_id","role":"ASSAULT|FOLLOW_ON","flagship_fleet_id","member_fleet_ids":[],
  "formation_level":1|2,"anchor_system_id","operational_state":"READY|MANEUVERING|INCAPACITATED|SUCCESSION",
  "successor_fleet_id","flagship_alive","anchor_target_system_id","warnings":[],
  "operation_id":null|"op-...","status":"DRAFT|ACTIVE_TASK|PENDING_FOR_TASK|IDLE","name","progress"?}
Operation = {"operation_id","name","revision","status":"ACTIVE_TASK|PENDING_FOR_TASK|IDLE",
  "direction":{"value":"advance|withdraw|hold","supported":bool,"state":"active|unsupported_paused"},
  "plan":{"original_trunk":[sys],"trunk":[sys],"formal_targets":[sys],
     "tasks":[{"task_id","system_id","role":"ASSAULT|FLANK|REAR|DEFEND","required_power","weight","group_id","target_fleet_id"}],
     "groups":[GroupSpec],"flank_system_ids":[],"left_flank_system_ids":[],"right_flank_system_ids":[],
     "revision","created_at","source_graph_hash"},
  "groups":{group_id: Group+{"controls":{fleet_id:{"state","task_id","manual_override","owner":"ogas|human|human_ai","ogas_may_execute","human_ai_may_execute"}}}},
  "desired":{fleet_id: task_id|null}, "reserved":{...},
  "accepted":[Command], "accepted_not_arrived":[Command], "arrived":{fleet_id: ...},
  "commands":[Command], "progress":{"controlled_systems":[],"completed_tasks":[],"assault_done","flank_done","operation_done","updated_at"},
  "deployment_suggestions": {...}|null, "handoff": null|{...},
  "execution":{"executor_configured","authority_configured","capabilities_supplied"},
  "warnings":[string], "limitations":[string], "native_follow":{"supported":false,"reason"} }
Command = {"command_id","fleet_id","task_id","group_id","kind":"MOVE|ATTACK|HOLD",
  "destination_system_id","target_fleet_id","route":[sys],
  "state":"DESIRED|RESERVED|ACCEPTED|ACCEPTED_PENDING|ARRIVED|REJECTED|FAILED|UNKNOWN|CANCELLED|ORPHANED",
  "request_id","created_at","accepted_at","arrived_at","result_status","evidence","error"}
```
`POST military/{player_id}` with `operation`:

- `create_group` — `{group_id, role, flagship_fleet_id, member_fleet_ids,
  formation_level (1|2), anchor_system_id (0 = derive), allow_emergency_reserve,
  operation_id?}` → a DRAFT ArmyGroup (or attach to an operation). Whole
  fleets only; a fleet may belong to one operation.
- `create_operation` — `{name, start_system_id, endpoint_system_id,
  attack_line?: [system ids along observed hyperlanes], flank_system_ids?,
  left_flank_system_ids?, right_flank_system_ids?, required_power (>0),
  flank_required_power?, weights?: {system_id: weight}, groups?: [GroupSpec] |
  group_id?, attack_targets?: {system_id: hostile_fleet_id}, direction: "advance"}`.
- `edit_operation` — `{operation_id, attack_line?, endpoint?, replace_endpoint?,
  flank_system_ids?, left_flank_system_ids?, right_flank_system_ids?, weights?,
  group_updates?: [GroupSpec], resume?: bool, name?, required_power?,
  flank_required_power?, direction?}`.
- `release_task` / `release_control` — `{operation_id?, group_id?, fleet_ids?,
  assign_to?, reason}`: hand fleets back from OGAS task / control.

Semantics to convey: the attack line (front axis / spearhead) must follow
observed hyperlanes; flanks are explicit systems; only `advance` direction
executes (others are paused metadata); "accepted is not arrived; arrival is
not control; control is not victory". Without a live native session, commands
stay DESIRED/RESERVED planning state — show that as planning, not motion.
The military map uses the same real galaxy as section 5.3 (prefer
`bridge/galaxy`, which also carries fleets).

### 5.9 Diplomacy — first-class OGAS Galaxy Meeting [live]

Galaxy Meeting uses durable local rooms inside OGAS. Participants need no
external accounts. The persistent `mxid` field identifies a local participant.
Global diplomacy settings accept `countries`, `claimable_countries`, `policies` and
`start_date`. Delivery is fixed and has no settings.

`GET diplomacy/{player_id}` →
```json
{ "mode": "local", "status": "active|unconfigured|ended",
  "session_id", "settings": {...}, "lobby_room_id", "game_date": {"year","month","day"}|null,
  "paused": false,
  "country": Identity, "identities": [Identity],
  "meetings": [Meeting], "drafts": [Draft], "rooms": [{"room_id","kind":"lobby|private|meeting","members":[mxid],"dissolved"?,"closing"?}],
  "archives": [{"room_events": [...], ...}], "room_archives": [{"room_events": [...], ...}],
  "notes": [{"mail": Note, "status": "pending|sending|sent|local|failed|uncertain", "event_id"}],
  "messages": [{"room_id","sender","body","event_id","ts"...}],
  "commitments": [...], "relations": [...], "signed_documents": [...],
  "policy": {...}|null, "political_context": {...},
  "game_executions": [...] }
Identity = {"country_id","display_name","mxid":"@country-3:ogas.local","control":"human|llm|admin"}
Note = {"id","mailType":"Diplomatic_note|meeting_request","msgType":"message|proposal|response|declaration|ultimatum|joint_publication",
  "fromPoliticalEntityRef":[{"uuid","name","mxid"}],"toPoliticalEntityRef":[...],
  "selectedRoom":{"room"},"content","replyTo":uuid|null,"visibility":"private|public","payload":{...}}
Meeting = {"meeting_session_id","request_id","mode":"formal|ad_hoc",
  "meeting_status":"requested|scheduled|rejected|cancelled|accepted|convening|active|closing|completed",
  "participants":[{"uuid","name","mxid"}],"chairman_mxid","room_id","invitation_approvals":[mxid],
  "topic","urgency":0|1|2,"joined_mxids":[],"speech_limit","speech_count","archive_ref",...}
Draft = {"draft_id","meeting_session_id","publication_type":"joint_statement|joint_communique",
  "title","body","signatories":[ref],"revision","approvals":{mxid: document_hash},"rejections":[mxid],
  "status":"draft|approved|publishing|published|cancelled","history":[...],"document_hash"}
```

`POST diplomacy/{player_id}` with `action`, always include a client-generated
`request_id` (UUID) for idempotency — reuse the same id when retrying the same
intent (persist it until the player confirms or abandons the intent).

| Action | Payload | Rules |
|---|---|---|
| `mail_send` | `{recipients:[country_id], msg_type, visibility:"private|public", content, reply_to?, payload}` | **Private notes are bilateral**: exactly one recipient. Multirecipient private correspondence = one separate private note per recipient (make the fan-out explicit). Public notes may name many recipients and appear in the public lobby. |
| — `msg_type: message` | `payload:{subject?, topic?}` | |
| — `msg_type: proposal` | `payload:{proposalType:"non_aggression|alliance|trade|ceasefire|open_borders|custom", terms:{...}, expiresAfter:{year,month,day}}` | |
| — `msg_type: response` | `payload:{decision:"accept|reject|counter|acknowledge", reason?, counterTerms?}`, `reply_to` = the note answered | formal |
| — `msg_type: declaration` | `payload:{declarationType:"war|close_borders|open_borders|break_relations|guarantee|neutrality|custom", effectiveAt?:{y,m,d}, parameters:{}}` | war declarations must cite `parameters.ultimatum_id` (an existing ultimatum UUID) and `war_goal_id: "wg_ogas_enforce_demands"`; one sender, one recipient |
| — `msg_type: ultimatum` | `payload:{demands:[string], deadline:{year,month,day}, consequenceSequence:[string]}` | one recipient; formal |
| `meeting_request` | `{recipients:[country_id], content (topic/agenda), urgency: 0 emergency |1 |2 normal}` | creates a formal meeting in `requested` |
| `meeting_invite_response` | `{meeting_session_id, accept: bool}` | invited participants only |
| `send_text` | `{room_id, content}` | members of that room only (meeting room talk) |
| `meeting_speech_limit` | `{meeting_session_id, limit}` | formal chairman only |
| `joint_draft_create` | `{publication_type, title, body, signatories:[country_id], meeting_session_id?, room_id?}` | communiqués require a meeting; formal meeting drafts by chairman; statements need ≥2 signatories |
| `ad_hoc_communique` | `{room_id, signatories:[2 country_ids], title, body}` | two-party private room only |
| `joint_draft_revise` | `{draft_id, title, body}` | new revision; all approvals reset |
| `joint_draft_approve` | `{draft_id, revision, document_hash}` | each signatory independently; must match current revision/hash |
| `joint_draft_reject` | `{draft_id}` | a rejected draft needs a new revision |
| `joint_draft_cancel` | `{draft_id}` | signatory withdraws/cancels |
| `joint_draft_publish` | `{draft_id}` | after all approvals; formal public release |
| `meeting_complete` | `{meeting_session_id}` | chairman (formal) / participants (ad hoc); all drafts must be published or cancelled first; archives the room |
| `mail_retry` | `{mail_id}` | reconciles an uncertain delivery; never blindly resends |
| `commitment_record` | `{counterparty_ids:[country_id string], text, due_game_date?, provenance:SourceRef}` | Sourced political assertion; no automatic game effect. |
| `commitment_update` | `{commitment_id, state:"active|fulfilled|broken|cancelled", evidence:SourceRef}` | Only a participant may update an active commitment; fulfillment is an assertion with evidence. |
| `relation_set` | `{to_country_id:string, state:"hostile|neutral|friendly|allied", score:-100..100, provenance:SourceRef}` | Political assessment, not a Stellaris opinion value. |
| `meeting_refresh` | `{meeting_session_id}` | Current participant only. |
| `mail_submit` | `{mail: typed Note}` | Complete persistent identities, discriminated note schema and delivery/reply checks. Developer document import; ordinary composer uses `mail_send`. |

`SourceRef = {kind, reference, detail?, recorded_at?}`. The political-state tab
retains provenance and fulfillment evidence. `political_context.messages` has
monotonic `seq`, already filtered by room visibility; do not merge unscoped
history or infer identities from model aliases. `signed_documents` records exact
revision approvals by independent authenticated identities, with
`native_effect_verified:false`; it is not external cryptographic certification.

`bridge/overview.game_diplomacy` exposes the own-country saved-state projection,
separately from Galaxy Meeting availability: contacts, nullable relation flags,
truce IDs, own wars and `treaty_state`. Unknown treaty terms stay unknown.
`diplomacy_trigger_planning_hold` events retain their trigger ID, failure and
retryability; they require attention, not automatic resend. Department tasks
remain in the existing PlanBook/GameDate views. Domain receipts retain
`effect_scope` and `native_effect_verified`; political task verification must
not be described as a verified game effect.

Delivery states to show per note: `pending` → `sending` → `sent` (delivered,
has `event_id`) | `local` (filed locally without delivery) | `failed` |
`uncertain` (needs reconcile via `mail_retry`). Formal decisions
(`ultimatum`, `response`, `declaration`) require a synchronized game date;
otherwise the backend refuses with a clear error. War-related notes may also
produce `game_actions` (dispute casus belli / war declaration) whose execution
follows the receipt tiers of section 1.2 and appear in `game_executions`.

Before sending anything formal, show a **live preview** of the exact document
and require explicit confirmation. Structured payloads need approachable forms
(dates as GameDate pickers, demand/consequence lists, proposal terms as
editable key/value rows, decision pickers, recipient multi-select with the
bilateral rule visible) — no raw JSON editing in the ordinary flow (Developer
Mode may expose raw payload).

Diplomacy is shown as a workspace when meaningful: `bridge/overview.diplomacy.available`
(≥1 counterpart identity) — otherwise hide it from primary navigation.

### 5.10 Modules [live]

`GET modules` → `{modules:[{module_id, version, enabled, loaded, error, ...}]}`;
`POST modules {action:"install", module_id, url, sha256}` → job;
`POST modules {action:"enable"|"disable", module_id}`. Installing/enabling
reports `restart_required`. Built-in: `galaxy_meeting` (diplomacy).

### 5.11 Developer Mode data [live]

- `GET capabilities` → Broker capability catalog `{tools:[{action_type, action_version, application_id, description, semantic_capability, verification_state, backend_id, ...}], ...}`.
- `POST rules/query {key? | query?, kind?, limit?, background?: true}` → `{results, package}` or `{job}` (indexing a mod collection can take minutes; requires `game_root`).
- `GET execution?country_id=` raw ledger; backend `logs()`; raw JSON of any
  payload.
These belong under Settings → Advanced → Developer Mode (off by default).

---

## 6. Link state, disconnection and reconnection

Inputs: `backend.state().phase`; `status.session` (native authority);
`bridge/overview.observation` (`error`, `checked_at`, `observed_at`);
`identity.verified`.

- **live** — backend ready, observation healthy, identity verified, native
  session authorizes the player country (`write_allowed` and player id in
  `authorized_country_ids`).
- **observing** — backend ready, observation healthy, identity verified, but
  no live native authority. Read and OGAS-internal actions work; game-write
  controls are disabled with the reason. (This is the expected state in the
  dev environment and whenever the native runtime is not attached.) [gap]
- **lost** — backend not ready, observation failing (`errors.observation`),
  or identity not verified. Keep the last valid empire view as a read-only
  bridge: dim smoothly over ~2–4 s (illumination, reflections, ambient motion
  reduce; text stays readable), show the disconnection state, the last
  synchronization wall time and last game date; disable actions that require a
  live session.
- **Reconnection** — re-check `GET identity` (`verified` true for the same
  session and country) before restoring; if the identity no longer matches,
  route to the login/identity flow instead. Restore light gradually; never
  replay the opening cinematic.

## 7. Notifications

Global event center (section 5.4). Significant events may surface as small
non-blocking toasts with a visible countdown bar; on expiry they retract
elegantly *into* the event center. Expiry/auto-retraction never marks read,
acknowledged, approved or executed. Hovering pauses the countdown. Critical
events persist until handled. Rate-limit toasts.

The event center renders `automatic_external_pause` from the verified player
feed using the current interface language. It advises the player to return to
Stellaris and shows `automatic_pause.waiting` when there are ready actions.
Use the existing event detail and acknowledgment behavior. Acknowledging this
notice does not change the game's pause state.

## 8. Rendering budget

Animated ambience must drop to near-zero cost when the window is hidden,
minimized or backgrounded (rAF stops, audio ambience fades/suspends) and
resume when foregrounded. Provide quality levels and a switch to disable the
animated background; respect `prefers-reduced-motion`. Rendering adaptation
never slows polling of backend state, jobs or events (keep data polling on
timers independent of animation frames, and reduce poll rates only modestly
when hidden — backend work continues regardless).

DOM stability is part of the rendering budget: a poll tick or timer that
brings no visible change must not insert or remove elements, because CSS entry
animations (message fade-ins, console sheens, lamp pulses, scanlines) restart
whenever their nodes are rebuilt. Subscribers therefore compare content
signatures before rebuilding (unchanged data is a no-op), lists reconcile by
stable keys so only genuinely new rows mount, and time-dependent text (relative
times, elapsed seconds) rewrites in place. Exceptions are limited to registered
clock-type text updates. This is enforced by `bridge/tests/render-stability.test.mjs`
and the real-window probe `npm run test:stability` in `apps/desktop`.


A view's update signature accounts for every value it draws and its subscriptions
cover each source of those values. Test both a single displayed field changing
and an identical notification leaving element nodes in place. Inputs update their
validated controls in place. Submit handlers resolve the current draft and
availability at click time. If a confirmed document or selected scope changed,
ask the player to review the new version before using it.


## 9. Known gaps you must represent honestly

- **[gap] Live native runtime / game writes.** Not attached in the dev
  environment; real gameplay verification has not been performed for this
  integration. Expect `session.mode = unknown`, `write_allowed = false`.
- **[gap] Real saves in the dev environment.** The dev harness uses a
  clearly labelled synthetic fixture save that goes through the real parsers.
  It is a fixture, not a game.
- **[gap] Installer acceptance** (NSIS build on Windows) unverified here.
- Model calls need real provider credentials; without them departments report
  `model_not_configured:*` — show setup guidance.

## 10. Startup and identity sequence (data side)

1. App launch → backend process starting (`backend.onStateChanged`, real
   phases + real log lines).
2. Login terminal: list real saves (`GET saves`); the player picks one; the
   backend inspects it (job); the player picks their actual playable empire
   from `player_candidates`; `POST identity/confirm`.
   If an identity is already confirmed and `verified`, offer resume.
3. After confirmation: the startup sequence polls `GET bridge/startup` and
   prints each real step as it changes state. Readiness is reached only when
   `ready` is true. Skippable; never artificially delayed.
4. The bridge awakens on the player's empire.

## 11. Ownership boundaries for the frontend creator

- Your implementation area: `apps/desktop/bridge/**` (web root, builtin packs,
  docs, tests under `apps/desktop/bridge/tests/`).
- Electron main/preload, the backend and all Python code belong to the parent.
  If you need a new capability there, ask the parent with a precise semantic
  request.
