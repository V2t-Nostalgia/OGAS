# Functional Reference

The behaviors below are attributed to the historical semantic contract and
design unless explicitly described as current. Planned behavior is not proof
that the corresponding page is implemented. [S01-S03]

## Entry, identity and connection

The login terminal presents locally discovered saves, campaign metadata and
an explicit synthetic-fixture indicator when present. Inspection is an
asynchronous job. Its eligible player candidates are normal human-player
countries, not arbitrary AI countries. Confirmation establishes the operational
viewpoint. A still-verified identity can resume without reconfirmation. [S01
sections 5.2, 10; S03 Q5]

Current inspection defaults to following the newest save in the selected
campaign directory. Its result distinguishes the selected save metadata from
`observed_save`, the actual loaded save. A selection is therefore not always
a request to freeze on that exact file. [S08 inspect]

The startup sequence reflects actual subsystem telemetry; cinematic skip is a
presentation action. `startup.ready` is not evidence of live native write
authority. The Bridge can operate in an observing state with no native session.

Historical connection states are live, observing and lost. Current link logic
also has boot, verifying and mismatch. Reconnection checks session/country
identity before restoring the interface. A lost connection retains the previous
view with a read-only indication, last sync time and last game date. [S01 section
6; S10 linkstate]

## Pages and shared surfaces

| Surface | Historical functional meaning | Current boundary |
|---|---|---|
| Overview | Empire posture, wars, resources, research, military, territory, departments, attention and known-space map | Page and projection exist; not graphically accepted in this audit |
| AI Command | Department conversations, PlanBook, schedule and evidence | Logic/store access exists; page absent |
| Comms drawer | Another view of the same conversations and active job, not a separate chat store | Shell imports the absent Command page |
| Military | ArmyGroups, operations, whole-fleet membership, observed-lane planning, execution/arrival/control distinctions | Logic and backend exist; page absent; military logic syntax fails |
| Diplomacy | Correspondence, meetings, joint documents and archives | Logic and backend exist; page absent |
| Modules | List/install/enable/disable optional modules and report restart requirement | Backend/desktop helpers exist; page absent |
| Settings | Appearance, cinematic, sound, overlay, performance, empire/model settings, session, language and Advanced | Preference/config plumbing exists; page absent |
| Event center | Durable events, filtering, explicit read and separate acknowledgement | Shell and backend implementations exist |
| In-game overlay | Small beacon and expandable panel, route handoff to main window | Main controller exists; overlay document absent |

Sources: S01 sections 4-7, S02 information architecture, S10-S12.

## Plans and conversations

Chat recipients are `supreme_leader`, `economy`, `military`, `diplomacy` and
`coordinator`. Current chat schedules a governance job; its outcome can contain
role responses, changed plans, submissions, verifications, corrections and
deferrals. A successful HTTP response is not proof of a reply or action.
Delegation and role configuration affect whether a department can reply.
[S01 section 5.6; S07 routes; S09 chat]

Plans have roles, objectives, revisions, tasks, dependencies and GameDate due
dates. Intents and corrections are separate persisted objects. The historical
release did not expose direct player editing, pausing or cancellation of
individual plan nodes. Current POST to the plans route is rejected with a
message that plans are submitted through the selected department's Harness.
[S01 section 5.7; S07]

## Military operations

Historical controls cover group creation, operation creation/editing, and
release of task/control. Group inputs refer to whole fleets. An operation has
a spearhead route on observed hyperlanes, explicit flanks, power requirements,
weights and group assignments. Only advance was documented as executable;
withdraw/hold direction metadata was described as unsupported-paused. Command
states distinguish desired/reserved from accepted, arrival and unknown outcomes.
No new military-runtime acceptance was performed in this audit. [S01 section
5.8; S09 military_action]

## Diplomatic interaction

Galaxy Meeting's default historical transport is durable local rooms. Matrix
is optional, not an AstrBot dependency. The player corresponds as a human;
governed counterparts have LLM identities. [S01 section 5.9; S04]

Historical correspondence includes messages, proposals, responses, declarations,
ultimata and joint publications. Private notes are bilateral; multiple private
recipients mean separate explicitly presented notes. Formal documents have a
preview and explicit confirmation. Formal decisions depend on synchronized
GameDate. Meetings have invitations, participation, chairman controls, speech
limits and archives. Joint documents have revisions, signatories and approvals
bound to the current document hash; revision invalidates old approvals.

Delivery states are pending, sending, sent, local, failed and uncertain. Sent
means transport delivery; local means locally filed. `mail_retry` is documented
as reconciliation rather than blind resend. War-related correspondence may
produce separately tracked game executions. Historical form and transport rules
are recorded here; comprehensive live diplomacy validation remains unknown.

## Notifications, customization and developer information

Historical notification behavior includes severity, timed nonblocking toasts,
hover pause, retraction into the event center and persistent critical items.
Expiry changes neither read nor acknowledged nor execution status. Current
logic contains those distinctions. [S01 section 7; S10 notifications]

Themes and cinematics are separate data-pack types. Builtin and user packs use
the same container. Themes affect light, atmosphere, surfaces, motion and sound;
cinematics bind their progress phase to real startup telemetry. Settings UI for
these facilities is still missing. [S01 section 4.5; S11-S12]

Developer Mode was historically off by default and contained capability catalog,
rule queries, raw execution ledger, backend logs and raw payload inspection.
These are not evidence that the ordinary user pages already exist or that raw
cross-empire data access is authorized. [S01 section 5.11]
