# Bridge pages, components and their data

Every value on screen comes from the local platform API (`/api/platform/*`
through `window.ogasDesktop.backend.request`) or from the desktop preload API.
Nothing is simulated: when a route fails, the page shows the last valid data
marked as stale, or says the data is unavailable.

Polling lives in `js/views/data.js` (main window) and `js/overlay.js`
(overlay). Pollers slow down while the window is hidden; they never stop the
platform's own work.

## Shared frame

| Surface | Code | Data |
|---|---|---|
| Login terminal | `views/login.js` | `desktop.backend.state/onStateChanged/logs/restart`, `GET saves`, `POST identity/inspect`, `POST identity/confirm`, `GET identity`, `dialogs.chooseDirectory/chooseSave` |
| Startup sequence | `engine/cinematic.js`, `logic/timeline.js` | cinematic pack (`desktop.packs`), `GET bridge/startup` (real initialization progress), backend logs |
| Crown (identity, game date, posture, link) | `views/shell.js` | `GET status` (5 s), `GET identity` (10 s), `GET bridge/overview`, link state machine `logic/linkstate.js` |
| Read-only dimming and recovery | `logic/linkstate.js`, `bridge.css` (`--illum`) | status + identity + `overview.observation`; reconnection re-checks `GET identity` |
| Event center and alerts | `views/shell.js`, `logic/notifications.js` | `GET events?after=` (3 s); `POST events/read` only when the player opens an event; `POST events/ack` |
| Comms drawer | `views/command.js` (`createConversationPanel`) | `GET/POST empires/{id}/chat`, `GET jobs/{job_id}` until the job finishes, `GET empire_selection`, `GET empires/{id}/health` |
| Celestial switcher | `views/shell.js`, `engine/theme.js` | `desktop.packs.list`, pack content files; records `theme.active` in `desktop.preferences` |
| Ambience and sound | `engine/ambience.js`, `engine/sound.js`, `engine/tactile.js` | active theme; window state from `desktop.app.onWindowState/onPowerState` |

## Pages

| Route | Page | Main components | Data |
|---|---|---|---|
| `#/overview` | Overview: the empire first | state-of-the-empire wing, known-space hologram over the holotable, posture caption, awaiting intervention, government & departments | `GET bridge/overview` (6 s), `GET bridge/galaxy?since=` (9 s, incremental) |
| `#/command[/role]` | AI Command | department roster, conversation console, job card (truth tiers), PlanBook: plans / GameDate schedule / execution evidence / corrections | `GET empires/{id}/plans` (10 s), `GET bridge/executions?limit=80` (10 s), `GET empires/{id}/config`, chat as in the drawer |
| `#/military` | Military command | order of battle (operations, army groups, fleets), theatre map, operation planner, army group form, release controls, truth ladder | `GET military/{id}` (6 s), galaxy cache; actions `POST military/{id}` with `{operation: …}` |
| `#/diplomacy` | Diplomacy / Galaxy Meeting | counterparts, correspondence, meetings, rooms, joint documents, political commitments/relations, separate game diplomatic state, archive, four-step composer | `GET diplomacy/{id}` (4 s, only when `overview.diplomacy.available`), `GET empires/{other}/health`, `bridge/overview.game_diplomacy`; actions `POST diplomacy/{id}` |
| `#/modules` | Optional modules | module cards, install from bundled archive or file, restart notice, platform services | `GET modules` (15 s), `GET status`, `desktop.modules.bundled`, `dialogs.chooseModuleArchive`, `POST modules` (job), `desktop.backend.restart` |
| `#/settings/<section>` | Settings | appearance, startup, sound, notifications, game overlay, performance, language, empires & AI, game session, diplomacy transport, advanced, developer tools | `desktop.preferences`, `desktop.packs`, `desktop.overlay.*`, `desktop.settings`, `GET/POST empire_selection`, `GET/POST empires/{id}/config`, `GET empires/{id}/health`, `GET/POST settings`, `GET capabilities`, `GET execution?country_id=`, `POST rules/query`, `desktop.backend.logs` |

## In-game overlay (`overlay.html`, `js/overlay.js`, `css/overlay.css`)

The public roles are `supreme_leader`, `economy`, `military`, `diplomacy`.
Research plans, corrections and execution feedback belong to Economy. Old
Research/Coordinator preferences block the composer until explicit selection;
backend-owned historical data requires the explicit offline migration.

Overview research uses `research.fields[].slot_status`, `progress_quality`,
`selection_started_at` and independent `stored_research_points`. Observed zero
raw progress is zero points, never a derived percentage. Missing progress/start
remains unknown. The saved queue date is not a start time or ETA.

Political records use persistent country IDs, MXIDs and exact document revisions;
authorized message history uses `political_context.messages[].seq`. The political
state tab exposes sourced commitment/relation changes and separately shows nullable
Stellaris contact flags, unknown treaty terms and formal game-action workflow.
`diplomacy_trigger_planning_hold` is an attention-required event. PlanBook keeps
future dates; domain-verified political receipts display as recorded, never as
proof of game effects. See the unified frontend/backend handoff for acceptance.

| Part | Data |
|---|---|
| Beacon (quiet / pending / alert / offline) | `GET status` (8 s), `GET identity` (20 s), `GET events?after=` (5 s collapsed, 3 s open), `desktop.backend.state`; state rules in `logic/beacon.js` |
| Comms tab | same conversation API as the drawer; `GET empire_selection`, `GET empires/{id}/health` while open |
| Notices tab | events (important only: attention, or severity at or above the player's alert threshold); `POST events/read` when opened, `POST events/ack` |
| Tasks tab | `GET empires/{id}/plans`, `GET bridge/executions?limit=6` while open |
| Window behaviour | `desktop.overlay.state/onState/setExpanded/setInteractive/dragBy/endDrag`, `desktop.app.focusMain(route)`, `desktop.preferences.get` (theme, language, role) |

## Depends on the platform or the game session

| Feature | Behaviour now | Needs |
|---|---|---|
| Game actions (execution, military orders reaching the game) | Planning and recording work; game actions show *Needs a live game session* and are not offered | A native runtime session that authorizes the player's empire (`status.session.write_allowed` and `authorized_country_ids`) |
| Department replies and plans | Gated with a reason and a link to the fix | Governance delegated (**Settings › Empires & AI**) and a model configured for the department |
| Diplomacy | Hidden from navigation, with an explanation, until available | At least one AI empire governed by OGAS (the platform reports `overview.diplomacy.available`) |
| Matrix transport | Configurable | Not exercised against an external homeserver in this build |
| AstrBot | Explained as unavailable | No connection path exists in this build |
| Module version / enabled flags | Shown as `—` until a module is installed | Reported by `GET modules` after installation |
