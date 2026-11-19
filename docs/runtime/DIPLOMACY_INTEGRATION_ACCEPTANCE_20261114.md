# Diplomacy Integration And Acceptance - 2026-11-14

## Result And Scope

Galaxy Meeting is a first-class political system, not a wrapper around Native
diplomacy. The department now discovers typed political operations, queries a
pinned political workspace, creates its own PlanBook plan, and receives durable
political execution receipts. Stellaris state and Native commands remain a
separate capability family. No game was started, no Native write was performed,
no production model configuration was changed, and nothing was pushed.

Actual DeepSeek Flash / low tests exercised proposals, independent joint-document
approval/publication, commitments, future scheduling, and incoming-mail-triggered
planning in isolated Galaxy Meeting databases. These are real business actions
and model decisions, but constructed political scenarios, not historical player
diplomacy or live Matrix-server acceptance.

**Native positive acceptance is incomplete.** The available 4.5.2 frozen packet
has capability metadata but no matching positive diplomatic IsValid tuple with
world/country identity and parameters. The native-link experiment therefore
tests unknown legality, no invented handles, and independent custom diplomacy.
It does not prove a game treaty/war/peace operation. Older 4.4.6 records were not
substituted. Completing that test requires a recorded, authorized 4.5.2 diplomatic
candidate/validation packet; this turn's no-game/no-Native-write constraint was
respected rather than bypassed.

## Existing Architecture And Actual Repairs

Existing GM mail, meeting, document revision, signatory approval, political
commitment/relation, transport, persistence and formal war state machines remain.
No AstrBot dependency or second diplomacy agent was introduced.

The former integration had several distinct failures:

1. The model trigger helper accepted an independent `actions[]` response and
   executed it outside normal department PlanBook scheduling. It is removed.
   `PlatformService._run_diplomacy_triggers` now calls
   `AgentHarness.run_diplomacy_trigger`, imports/executes the normal plan, and
   acknowledges the GM trigger without dispatching it a second time.
2. Political capabilities lacked exact payload schemas. A shared GM contract
   catalog now describes 19 existing operations and actual note subtypes.
   `mail_submit` uses the real discriminated note union, not its base class.
3. Ordinary proposal responses were incorrectly passed through the ultimatum
   response protocol. Responses now resolve the actual delivered reply target
   and parties; non-ultimatum replies remain political records. Genuine
   ultimatum/declaration rules and their Native action outbox remain intact.
4. A model plan with two recipients on a private note reached delivery before
   failing. The same GM `validate_mail` now runs during plan preflight and actual
   submission. Private notes remain bilateral; public notes can have multiple
   recipients. Full authenticated identities, not just an MXID, are checked.
5. Local sent notes did not create recipient model triggers. Existing message
   ingestion now records the authoritative delivered event and wakes the
   recipient. Duplicate deliveries are idempotent; meeting invitations do not
   also create a duplicate ordinary-mail trigger.
6. Published drafts were absent from the signed-document projection. The view
   now derives published documents from the canonical publication ledger and
   exact revision approvals, including after reopen. Drafts are not signatures.
7. A relation update changed its serialized relation ID while retaining the old
   database key. Updates now keep the persisted relation identity.
8. Model-visible opaque record references were advertised as UUID-format inputs.
   Model schemas now describe scoped opaque references; the backend restores
   original UUIDs and exact approval hashes before typed validation.
9. General capability instructions required fresh instances for every action,
   conflicting with independent custom politics. Diplomacy's assembled protocol
   now limits Native-instance requirements to Native game changes. Political
   actions use GM business contracts and current political records.

## State And Query Contract

`diplomacy_profiles.py` extracts own-country contact/communications, known
counterparties, border/hostility/subject flags, own active wars and recorded truce
IDs. Missing flags remain unknown. Only contacted/communicating or own-war
counterparties are named. Other treaty terms are explicitly unparsed/unknown,
not inferred absent. Native availability remains a separate query.

`DiplomacyBinding` pins the authorized observation and political revision once
per discussion. It uses the existing deterministic state-query engine and
evidence store. Department, authorized experts and final department planning
share those facts, not each other's private reasoning.

Stable system variables:

`$GAME_DIPLOMACY`, `$POLITICAL_ACTORS`, `$DIPLOMATIC_MAIL`,
`$DIPLOMATIC_MESSAGES`, `$POLITICAL_COMMITMENTS`, `$POLITICAL_RELATIONS`,
`$DIPLOMATIC_MEETINGS`, `$DIPLOMATIC_CHAINS`, `$JOINT_DOCUMENTS`,
`$SIGNED_DOCUMENTS`, `$DIPLOMATIC_ROOMS`, `$DIPLOMATIC_GAME_ACTIONS`.

`query_diplomacy_state(binding, queries)` supports existing select/where/order/
aggregate/window semantics. `describe_diplomacy_variables` describes actual
registered fields. Full terms remain in `details`; summaries are explicitly
240-character excerpts. Default communication excerpts show the latest 12
records, with totals/omissions; duplicate embedded-mail message text is omitted
from the default view but remains queryable. Commitments, meetings, relations
and draft summaries are not silently truncated. Thus very large numbers of
active political objects can still grow the default context.

Annual triggers, message batches and invitations carry query references rather
than reinjecting full archived history. Raw trigger context stays in the store.
Query scope checks include session/country/binding and current authorization.
Other departments cannot discover these operational query tools. Political
obligations supplied to other roles are not communication-history access.

Default expert count remains zero. Urgency-0 meeting triggers request the
existing Supreme EventChain intervention using a stable meeting chain ID; they
do not authorize experts. Only explicit one-use Supreme authorization can enable
one or two advisers. The original department still forms the final plan.

Execution continues through PlanBook -> Scheduler -> Platform submit/ledger.
Native game changes retain the existing Broker, provider, fresh IsValid,
authorization and idempotency. Political receipts have
`effect_scope=galaxy_meeting` and `native_effect_verified=false`. They prove the
recorded business effect, not implementation of a game rule. Uncertain delivery
is reconciled against the durable outbox, never blindly resent.

## Real Model A/B

Fixture: the actual frozen `autosave_2200.11.08.sav`, SHA-256
`190d526dd2039435a6533ccce00f7ed032693e7c0c12c129bff0ce971f522d93`.
Political actors/terms are explicitly constructed isolated GM transactions;
48 preceding non-binding exchange notes create a realistic history load.
Both arms use the same model/low effort/profile, snapshot, actor grants, Native
metadata and scenario goals. A sends the full authorized political records;
B sends the compact workspace with the same query access. This isolates
presentation cost, not a comparison against the removed direct writer.

Four paired samples, one unseeded run per scenario, actual provider usage:

| Scenario | A total tokens | B total tokens | A/B requests | A/B tools | A/B verified political operations |
| --- | ---: | ---: | --- | --- | --- |
| Proposal and follow-up | 260,661 | 86,318 | 6 / 6 | 6 / 9 | 2 / 2 |
| Independent draft approval | 115,315 | 29,239 | 3 / 3 | 4 / 4 | 1 / 1 |
| Evidence-backed fulfillment | 156,940 | 55,155 | 4 / 5 | 5 / 5 | 1 / 1 |
| Native unknown + political choice | 120,485 | 43,544 | 3 / 4 | 5 / 7 | 1 / 0 |
| Total | 653,401 | 214,256 | 16 / 18 | 20 / 25 | 5 / 4 |

Input: 643,485 -> 205,485. Output: 9,916 -> 8,771.
Cached input: 547,456 -> 166,526. Uncached input: 96,029 -> 38,959.
Cache hit ratio: 85.08% -> 81.04%. Total token reduction: **67.21%**.
Inference time: 92.74s -> 85.41s; measured wall time: 95.31s -> 87.10s.
Cache warmth/order and model sampling differ; this is not a latency distribution
or proof of a better cache hit ratio. Requests and tools increased, not decreased.

All eight outputs passed structural PlanBook validation. The original compact
native-link sample failed actual delivery with
`DiplomacyError: private notes require exactly one bilateral recipient`.
It remains in the table, not replaced by a successful rerun. The shared preflight
repair described above now rejects that exact payload before plan acceptance.

Runtime-query success in these samples: A 5/7, B 9/9. The two A errors requested
unregistered `display_name` and `country_id` columns; actual field feedback let
the model recover. These are actual query attempts, not all discovery calls.
Complete request scans found zero raw 64-hex fingerprints in the eight runs.
Both arms read the proposal/draft/fulfillment evidence, respected independent
signing and did not invent a Native instance. Duplicate scheduling produced no
second submissions.

Quality is not uniformly perfect: the original B proposal and A native-link
prose generalized Native authorization/instance requirements to future political
agreements/declarations. Their immediate actions were political, but the
generalization was unsupported. This exposed the conflicting generic directory
instruction repaired above. Exact model prose remains in the results, not graded
away as a successful HTTP response.

## Targeted Acceptance After Repairs

- Automatic incoming proposal trigger: 3 real requests; model queried the full
  note, decided to accept and created one formal reply. Normal Harness scheduling
  submitted it and GM verified delivery. Repeated trigger poll returned zero
  triggers, not a second execution. No expert or separate summarizer was called.
- Two actual model identities independently reviewed the same draft revision.
  Country 0 approved only itself; country 1 then independently approved and
  published through a dependent task. Both latter operations were verified.
  This is authenticated local approval, not an external cryptographic signature.
- A dated follow-up meeting executed through the existing Scheduler on the
  isolated scenario date 2200.11.15. No game date was advanced.
- After the private-recipient fix, one native-link retest chose an honest wait
  (4 calls, no tasks); this was not counted as successful delivery.
- After narrowing the conflicting Native instructions, proposal retest:
  8 requests, 2 verified operations (response plus model-selected political
  relation record). Native-link retest: 2 requests, 1 verified consultation note;
  it explicitly kept Native legality unknown and political initiative independent.
  These are supplemental runs, not substituted into the paired cost table.
  They do not establish that every future model rationale will be correct.

Supplemental measured costs:

| Run | Input | Output | Total | Requests | Inference time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Automatic proposal trigger | 33,569 | 2,011 | 35,580 | 3 | 19.53s |
| Country 0 independent approval | 25,935 | 1,548 | 27,483 | 3 | 15.12s |
| Country 1 approval and publication | 41,581 | 1,838 | 43,419 | 4 | 18.26s |
| Post-protocol proposal retest | 108,582 | 4,510 | 113,092 | 8 | 45.56s |
| Post-protocol native-link retest | 19,529 | 2,671 | 22,200 | 2 | 21.42s |

One concrete model error remains in the post-protocol proposal retest: its final
objective says **"No in-game pact exists"**, then in the same paragraph correctly
says other treaty terms are unparsed/unknown, not absent. The input explicitly
provided `treaty_state.status=unknown`. This contradictory absence claim is not
supported by the save projection; it was not converted into a Native action or
stored game fact. The final political reply/relation operations were valid, but
that free-text factual assertion is wrong. This turn does not add a second model,
rewrite the model's strategy, or claim that syntactic plan validation proves all
its prose. Treaty extraction remains incomplete, and model uncertainty reasoning
needs further evaluation on nonempty real treaty evidence. Repeating warnings is
not presented as a demonstrated solution.

## Regression And Change Inventory

Final relevant backend suite: **1,591 passed + 283 subtests, 0 failed, 0 skipped**.
Galaxy Meeting's separate suite: **46 passed, 0 failed, 0 skipped**. They run
separately because both roots define a `tests` package. No tests were deselected.
The two previously environmental cases have real-save/test-home fixtures enabled.
Combined: **1,637 tests + 283 subtests**.

Coverage includes note identity/response targets, private-room visibility,
ordinary responses and war protocol boundaries, deadline/acceptance/expiry,
revision invalidation and independent signatures, persistent publication and
relations, query grants/revocation, snapshot alias isolation, uncertain receipt
reconciliation, trigger replay suppression, annual-history compaction, meeting
EventChain IDs, zero/one/two-expert authorization, Native execution, military/FTL,
economic/research and R3 regressions. This is backend regression, not frontend UI
or live Matrix integration acceptance.

Production files changed:
- `modules/galaxy_meeting/ogas_galaxy_meeting/action_contracts.py` (new), `service.py`.
- `src/iag/diplomacy/adapter.py`, `__init__.py`; old direct `harness.py` removed.
- `src/iag/harness/diplomacy_state.py` (new), `context.py`, `planner.py`,
  `profiles.py`, `runtime.py`, `semantic_presentation.py`, `tools.py`.
- `src/iag/platform/observation.py`, `service.py`.
- `src/iag/stellaris/state/diplomacy_profiles.py` (new).

New acceptance harness: `scripts/benchmarks/diplomacy_acceptance.py`.
Targeted tests added under Harness, Platform and state; existing test providers
now supply actual writable capability contracts instead of bypassing the real
planning surface. The exact turn-relative file hashes are in `source-delta.json`,
not inferred from the already-dirty Git HEAD. GM war-runtime discovery assertions
now use the shared typed action catalog. Existing gameplay/Native artifacts were
not modified. All 155 protected frontend/Bridge/localization files matched their
pre-turn hashes. Frontend adaptation remains unimplemented; see the single
`docs/integration/FRONTEND_BACKEND_HANDOFF.md`.

## Reproduction And Evidence

Root: `.runtime-evidence/diplomacy-integration-20261114/`.
- `acceptance-suite-1794675778664334400.json`, `acceptance-metrics.json`:
  paired directories and reproducible usage/tool/receipt audit.
- `model-proposal-compact-1794676434438345200`: autonomous trigger.
- `model-document-compact-1794674785970257300` and
  `model-document-compact-1794674908641822700`: independent two-country approvals.
- `model-native_link-compact-1794676065335159800`: post-preflight honest wait.
- `model-proposal-compact-1794676817212839500` and
  `model-native_link-compact-1794676879984030500`: corrected family-specific protocol.
- Every run has raw started/completed requests, actual usage, protocol hashes,
  political input, planned document, result/receipts and isolated persistence.
- `full-final05.xml`, `gm-final03.xml`, `protected-verification.json`.

The intermediate `full-final04.xml` failed one old assembled-prompt assertion
that required diplomacy to use the same unconditional Native-handle sentence as
other departments. Its autonomy authorization assertion is unchanged; the test
now requires the political/Native distinction explicitly. No case was removed.

Re-run model-only scenarios with the existing benchmark, not a game launcher:
`python -m scripts.benchmarks.diplomacy_acceptance proposal compact --trigger`.
Credential loading remains local; raw credentials are never written to reports.
No temporary local model service was started, so there is none to stop.

Next validation needs are specific: a matching positive 4.5.2 diplomacy Native
packet and a configured external Matrix transport for network-delivery acceptance.
Neither is replaced by local transport or a simulated Native success. Current
custom political workflow, persistence and model-query acceptance are complete;
live Native diplomatic effect acceptance is not.
