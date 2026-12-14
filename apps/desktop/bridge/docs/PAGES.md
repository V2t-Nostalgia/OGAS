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
| Start console (continue · new game · empire designer) | `views/login.js`, `views/new-game.js`, `views/empire-editor.js`, `views/start-ui.js` | `desktop.backend.state/onStateChanged/logs/restart`, `GET saves`, `GET launch`, `GET launch/preflight`, `POST identity/inspect`, `POST identity/confirm`, `GET identity`, `POST launch/single-player` (`setup`, `catalog`, `design`, `design_check`, `create`, `edit`, `delete`, `configs`, `config_save`, `config_delete`, `new`, `load`, `status`, `save`), `POST launch`, `dialogs.chooseDirectory/chooseSave` |
| Startup sequence | `engine/cinematic.js`, `logic/timeline.js` | cinematic pack (`desktop.packs`), `GET bridge/startup` (real initialization progress), backend logs |
| Crown (identity, game date, posture, read-only planning chip, link) | `views/shell.js` | `GET status` (5 s), `GET identity` (10 s), `GET bridge/overview`, link state machine `logic/linkstate.js` |
| Read-only dimming and recovery | `logic/linkstate.js`, `bridge.css` (`--illum`) | status + identity + `overview.observation`; reconnection re-checks `GET identity` |
| Event center and alerts | `views/shell.js`, `logic/notifications.js` | `GET events?after=` (3 s); `POST events/read` only when the player opens an event; `POST events/ack` |
| Comms drawer | `views/command.js` (`createConversationPanel`) | `GET/POST empires/{id}/chat`, `GET jobs/{job_id}` until the job finishes, `GET empire_selection`, `GET empires/{id}/health` |
| Celestial switcher | `views/shell.js`, `engine/theme.js` | `desktop.packs.list`, pack content files; records `theme.active` in `desktop.preferences` |
| Ambience and sound | `engine/ambience.js`, `engine/sound.js`, `engine/tactile.js` | active theme; window state from `desktop.app.onWindowState/onPowerState` |

## Pages

- **In-game diplomacy** (`#/game-diplomacy`) uses the existing GameDiplomacy bridge. Selecting an operation again clears its editable fields. A confirmation is bound to the exact visible inputs, session, authorization and observed decision date. Incoming event titles use the requested locale, and pending proposal titles use the game-name catalog.
- The create-federation, join-federation and untargeted resolution selectors appear when their actions are projected by the backend. Candidate sets are scoped to the bound session and save snapshot. Each join row keeps the federation ID paired with its receiving empire. Any change to the candidate source or exact target invalidates the prior quote. The test fixture is confined to the Electron probe and Bridge tests.

| Route | Page | Main components | Data |
|---|---|---|---|
| `#/overview` | Overview: the empire first | state-of-the-empire wing, known-space hologram over the holotable, posture caption, awaiting intervention, government & departments | `GET bridge/overview` (6 s), `GET bridge/galaxy?since=` (9 s, incremental) |
| `#/command[/role]` | AI Command | department roster, conversation console, job card (truth tiers), PlanBook: plans / GameDate schedule / execution evidence / corrections / market quotes | `GET empires/{id}/plans` (10 s), `GET bridge/executions?limit=80` (10 s), `GET empires/{id}/config`, chat as in the drawer. Market quotes read `bridge/intent-quotes/{id}` on entry or refresh and POST to `/preview` only on explicit request. |
| `#/military` | Military command | order of battle (operations, army groups, fleets), theatre map, operation planner, army group form, release controls, truth ladder | `GET military/{id}` (6 s), galaxy cache; actions `POST military/{id}` with `{operation: …}` |
| `#/game-diplomacy` | In-game diplomacy | player proposals, diplomat assignments, pending events and votes, engine quotes, game and save receipts | `GET bridge/game-diplomacy` (4.5 s while open), `POST bridge/game-diplomacy/quote` and `POST bridge/game-diplomacy/submit` |
| `#/diplomacy` | Diplomacy / Galaxy Meeting | counterparts, correspondence, meetings, rooms, joint documents, political commitments/relations, separate game diplomatic state, archive, four-step composer | `GET diplomacy/{id}` (4 s, only when `overview.diplomacy.available`), `GET empires/{other}/health`, `bridge/overview.game_diplomacy`; actions `POST diplomacy/{id}` |
| `#/modules` | Optional modules | module cards, install from bundled archive or file, restart notice, platform services | `GET modules` (15 s), `GET status`, `desktop.modules.bundled`, `dialogs.chooseModuleArchive`, `POST modules` (job), `desktop.backend.restart` |
| `#/settings/<section>` | Settings | appearance, startup, sound, notifications, game overlay, performance, language, empires & AI, game session, launch Stellaris, mod playsets, Galaxy Meeting, advanced, developer tools, About (desktop version and build ID) | `desktop.app.info`, `desktop.preferences`, `desktop.packs`, `desktop.overlay.*`, `desktop.settings`, `GET/POST empire_selection`, `GET/POST empires/{id}/config`, `GET empires/{id}/health`, `GET/POST settings`, `GET capabilities`, `GET execution?country_id=`, `POST rules/query`, `desktop.backend.logs`, `GET launch` (5 s on Settings), `GET launch/preflight` (on demand), `POST launch` (job), `GET playsets` (15 s on Settings), `GET mods`, `POST playsets…`, `GET/POST playsets/launcher`, `GET playsets/dlc_load`, `POST playsets/dlc_load/restore` |

The start console has three panes.

**Continue** lists saves by campaign with the newest preselected. The primary button
identifies the player's empire (a save with one playable empire needs no extra
choice), starts Stellaris through OGAS, loads that exact save and opens the bridge;
each of these steps is shown while it runs. *Open the bridge only* skips the game.

**New game** shows saved setups first (and *Last used*); one press starts the selected
one. A setup is an empire plus the game's own galaxy settings. After the launch the
console waits for day one, makes the first save through the game and identifies it.

**Empire designer** edits an empire with the game's own lists (species, traits, ethics,
authority, civics, origin, homeworld, flag colours). Every change is checked against
the game's rules by `design_check`; saving writes the design file through the same
writer and backup as before. The AI spawn setting (`views/empire-designs.js`,
`GET/POST launch/empire-designs`) sits below the list.

**Settings › Empires & AI** uses `status.session.desktop_execution`. Execution
permissions (`views/execution-grants.js`) are edited as one page — all on, all off,
a whole department, one action — and saved with a single
`POST bridge/execution-grants {grants: {actions, event_categories, event_irreversible}}`.
The player's own empire starts with every offered action on; the irreversible-event
permission is separate and off. `paused` is live runtime evidence. Chat
and plan results reuse the department card's details for current construction
and fleet quotes. **AI Command › Execution evidence** uses the same save
evidence as the plan's status and reminds the player to turn on Stellaris
autosaves and wait for the configured interval.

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
| Read-only planning mode | Crown chip with the reason; game actions, connect and military orders disabled with that reason; chat, save observation, advisory plans ("Suggested · not executed") and playsets keep working | Leaves only through a successful launch from OGAS (`status.session.planning_mode.upgrade_path`); never while the backend runs with `--read-only-planning` |
| Department replies and plans | Gated with a reason and a link to the fix | Governance delegated (**Settings › Empires & AI**) and a model configured for the department |
| Diplomacy | Hidden from navigation, with an explanation, until available | At least one AI empire governed by OGAS (the platform reports `overview.diplomacy.available`) |
| Galaxy Meeting | Notes, proposals, meetings and documents use persistent local rooms. Settings › Diplomacy explains where to find the history. | Built into OGAS |
| Module version / enabled flags | Shown as `—` until a module is installed | Reported by `GET modules` after installation |
