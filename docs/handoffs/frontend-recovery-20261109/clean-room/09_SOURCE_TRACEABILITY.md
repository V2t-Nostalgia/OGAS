# Source Traceability

Paths are relative to OGAS. Lines refer to the audited working tree, not
necessarily committed HEAD. Named functions/sections disambiguate moving lines.
This index contains no frontend source copies.

## Sources

| ID | Source and locator | Nature |
|---|---|---|
| S01 | `apps/desktop/bridge/CONTRACT.md`: 20 product; 40 organization; 55 truth tiers; 71 authority; 97 runtime; 124 desktop; 236 HTTP; 266 identity; 279 projections; 361 events; 379 configuration; 421 chat; 445 plans; 472 military; 529 diplomacy; 606 modules; 613 developer; 623 connection; 647 notifications; 655 rendering; 665 gaps; 678 startup; 691 old ownership | Historical Requirement; live/parent/gap are baseline-era labels |
| S02 | `apps/desktop/bridge/docs/DESIGN.md`: 11 principles; 29 information architecture; 50 overview; 70 command; 75 military; 83 diplomacy; 89 themes; 108 typography; 120 components; 138 motion; 154 sound; 164 performance; 175 accessibility | Historical Design Decision |
| S03 | `apps/desktop/bridge/QUESTIONS.md`, Q1-Q10 and parent answers | Historical decisions and unresolved assumptions |
| S04 | `docs/integration/BRIDGE_INTEGRATION.md`, process model, additions, tests, retired surfaces | Historical integration narrative, not independent completion proof |
| S05 | `docs/integration/CLAUDE_RECOVERY_20261026.md`; `.runtime-evidence/phase2-4.5.2-20261021-01/non-native-20261026/claude-snapshot-01.json`, `claude-bridge-tests.log`, `claude-recovery-tests.xml` | Recovery and original diagnostic evidence |
| S06 | `apps/desktop/src/main.js`: backendCommand/createWindow/registerIpc/lifecycle; `preload.js`; `backend-controller.js`: parseReadiness/assertApiPath/request; `security.js`; `app-protocol.js`; `settings-store.js`; `preferences-store.js`; `overlay-window.js`; `packs.js`; `apps/desktop/package.json` | Current desktop/API/build source |
| S07 | `apps/platform_backend/__main__.py`: make_server, Handler._handle, Handler.route, main | Current HTTP boundary |
| S08 | `src/iag/platform/bridge.py`: inspect/confirm; identity:233; require_player:254; guard_private:260; overview/_observed_sections; _departments:432; galaxy:556; executions:700; startup/events; mark:811; _watch_diplomacy | Current projections, identity and event boundaries |
| S09 | `src/iag/platform/service.py`: constructor:266; require_scope:596; config:602; harness:749; submit; chat:1208; military_action:1537; diplomacy_action:1677; status:1833; `store.py`: executions:182, events_after:218, mark_events:244 | Current integration/persistence |
| S10 | `apps/desktop/bridge/js/views/shell.js`: PAGES:9, route, toggleDrawer; overview.js/login.js/data.js/galaxymap.js/ui.js; `js/core/api.js`; `js/logic/{execution,conversation,linkstate,notifications,military,diplomacy,overview}.js` | Existing Claude Reconstruction; inspected during audit, authorized for direct continuation under S17 |
| S11 | `apps/desktop/bridge/js/main.js`: applyActivity; `js/engine/{ambience,sound,cinematic,theme,packs-loader}.js`; `css/{bridge,terminal}.css`; `js/locales/{en,zh-CN}.js` | Current design implementation |
| S12 | `apps/desktop/bridge/packs/themes/{blue-white-star,yellow-star,black-hole}/{manifest,theme}.json`; `packs/cinematics/ogas-official/{manifest,cinematic}.json`; `js/logic/packs.js` | Surviving design data and validators |
| S13 | `src/iag/platform/tests/test_bridge.py`: discovery:95, identity, privacy, startup, optional RealSaveTests; `apps/desktop/tests/desktop-main.test.js`; `apps/desktop/bridge/tests/*.test.mjs` | Existing test coverage, not newly passing tests |
| S14 | `src/iag/harness/contracts.py`: research_decision_mode:98 and review fields; `tools.py`: role mapping:41; `runtime.py`: research mode:729; `profiles.py`: Supreme role text/model profile; `docs/integration/RESPONSIBILITY_CAPABILITIES_STAGE1.md` | Current organization and later documentation |
| S15 | `apps/desktop/renderer/`, `tests/smoke.electron.js`, `tests/smoke.packaged.js`, `apps/desktop/README.md`; path history at 5cb039c | Legacy existence/history only, no source transferred |
| S16 | 2026-11-09 read-only inventory, HEAD/status, per-file recovery-manifest comparison and explicit ES-module stdin parse | Current audit observations described in chapters 5 and 7 |
| S17 | Operator's subsequent ruling in this conversation, titled "OGAS Frontend Handoff Documentation Revision: Clarifying the Clean-room Boundary" (English translation of the message title); reproduced in scope in this package's README and chapter 8 | Current Operator Ruling, not a historical Claude decision |

## Claim Map

| Claim | Category | Basis |
|---|---|---|
| One player viewpoint, managed AI empires, optional delegation | Historical Requirement | S01 sections 1-2 |
| Departments are persistent, not chat sessions | Historical Requirement | S01 section 1.1 |
| Economy includes research; model research mode exists | Verified Current Fact | S14 tools/contracts/runtime/profile |
| Bridge always emits deterministic Research | Known Gap | S08 _departments versus S14 |
| Strategy horizon differs from cadence and microcontrol | Verified Current Fact | S14 profiles/contracts |
| Submitted/Accepted/Verified/Recorded/Uncertain differ | Historical Requirement and Verified Current Fact | S01 sections 1.2/5.3; S08 execution mapping |
| Selected save/current observation/identity differ | Verified Current Fact | S08 inspect/confirm/identity |
| Follow-latest can load a newer save | Verified Current Fact | S08 inspect and observed_save |
| Player-private-state restriction | Historical Requirement | S01 section 2 |
| Identity, raw-ledger, jobs and event-ID guard exceptions | Known Gap | S07 routes; S08 require_player/guard_private/mark; S09 status/store |
| Runtime exposure through those paths | Unverified / Unknown | No dynamic probe in this audit |
| Preload methods and wrapper differences | Verified Current Fact | S06 preload/registerIpc |
| HTTP errors/body limit/jobs | Verified Current Fact | S07 _handle/route; S09 queue_job |
| Startup ready excludes native readiness | Verified Current Fact | S08 startup required set |
| Known-system galaxy filtering | Verified Current Fact (source behavior) | S08 galaxy; existing S13 fixture assertion |
| Research points are not a percentage | Verified Current Fact | S08 _observed_sections; S10 overview |
| No direct player plan-node editing in old release | Historical Requirement | S01 section 5.7; current POST rejection S07 |
| Military arrival/control/victory distinctions | Historical Requirement | S01 section 5.8 |
| Diplomacy bilateral notes, preview, revision approvals | Historical Requirement | S01 section 5.9 |
| Every detailed diplomacy payload works today | Unverified / Unknown | Routing exists; no complete downstream runtime validation |
| Terminal/Bridge eras and light metaphor | Historical Design Decision | S02 opening and sections 1/6 |
| Crown/Helm/drawer/grid and page interactions | Historical Design Decision | S02 section 2 |
| Themes, typography, components, motion/sound | Historical Design Decision | S02 sections 3-7 |
| Three themes and official cinematic exist | Verified Current Fact | S12, byte comparison S16 |
| Light-angle and unfocused-FPS divergence | Known Gap | S02 sections 3/6 versus S12/S11 |
| Contrast/performance/multi-monitor outcomes | Unverified / Unknown | Targets S01/S02, no new measurement |
| Sandboxed renderer, CSP, authenticated backend | Historical Requirement and Verified Current Fact | S01 section 3; S06-S07 |
| No-build/plain-module renderer restriction | Historical Requirement | S01 section 3, not a new audit decision |
| Pack limits and data-only types | Verified Current Fact | S06 packs.js; S12 |
| Five pages, overlay.html, PACKS.md absent | Known Gap | S05 historical list; S16 inventory; S10 imports/S06 overlay URL |
| Military syntax failure | Known Gap | S10 military.js:149; S05 log and S16 current parse |
| Legacy renderer/smokes still exist | Verified Current Fact and documentation conflict | S15 versus S04 retirement paragraph |
| 75 recovered files, 73 now identical | Verified Current Fact (comparison) | S05 manifest; S16 current hashes |
| Historical test counts | Verified Current Fact about historical records | S05 logs/XML, not new acceptance |
| Discovery test includes default save roots | Known Gap | S13 setup/assertion; S08 scan_saves/default_save_roots |
| Complete current GUI/installer/gameplay acceptance | Unverified / Unknown | Not executed under read-only scope |
| Interruption cause and complete original conversation | Unverified / Unknown | No proving source established |
| Continuation of the October 26 Bridge work, not a second clean-room reconstruction | Current Operator Ruling | S17 |
| Legacy Renderer excluded as a reference; all existing Bridge work authorized for reading/modification/extension | Current Operator Ruling | S17 |
| Electron integration and Backend Bridge/Python reading permitted; Electron modification needs follow actual integration boundary | Current Operator Ruling | S17 |

## Disclosure Boundary

Descriptions and necessary API vocabulary are included; source files, archives
and screenshots were not bundled. This is a packaging statement, not a ban on
reading existing reconstruction source. Under S17, Opus may directly read,
modify, extend and continue all of `apps/desktop/bridge/**`. The isolated Legacy
Renderer is `apps/desktop/renderer/**`, excluded as a design/implementation
reference. Electron integration and related Backend Bridge/Python sources are
readable under the operator's stated boundary. The reference directory is not
a source-access sandbox, and historical ownership is not current Codex authority.
No new framework, visual style, code-retention rule, implementation sequence or
acceptance threshold is introduced.
