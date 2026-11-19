# Fleet Selector and FTL Navigation Audit

Date: 2026-11-11. Application-only implementation. No game launch, Native write, deployment, production configuration change or commit.

## Delivered

Exact `move_fleet(fleet_id, destination_system_id)` lookup no longer requires a historical candidate record or a scan of the first candidate pages. The existing Native producer already constructs a complete controlled-fleet/adjacent-destination domain and sorts it lexicographically by **full fleet reference, full destination reference**. The application now uses its current count and identity-bearing validation responses as an ordered lookup interface.

The first probe obtains the domain size and first key. Subsequent probes perform bounded binary search, with at most 32 existing Provider single-position validation requests inside one model tool call. Native code still computes coordinates, verifies controller identity and performs IsValid. The application neither reads a new memory offset nor constructs coordinates. A returned candidate must match its Native identity, actor, command, action, index and complete requested target before the existing offer is recorded.

Complete equality filters for both movement parameters use the same exact path. The existing Harness semantic plan compiler already calls this application resolver and now benefits without a separate compiler or execution implementation. Discovery without a complete target remains the existing bounded backend search with explicit incomplete coverage, not a model cursor.

Each query builds a fresh mapping from its observed probes. Audit files preserve index-to-target and target-to-index pairs, Native identity, origin, count and decision frame. They are not persisted as a reusable legality cache. Same-date index movement, country/world/Runtime changes, changing domain size, missing rejected-row identity and observed sort violations are covered. Unknown Native failures propagate isolation; no operation retry or history replay is introduced.

This is a **current sorted-domain lookup**, not a claim that a complete fleet position projection has been recovered. It closes the previous origin-reader blocker for exact adjacent-system movement by reusing the producer's own coordinate and controller queries. An older transport that omits rejected candidate identities cannot always support this search and returns a capability gap instead of a guessed pivot.

## FTL Audit and Boundary

Two current strategic planners were inspected: `CampaignRoutePlanner` in `stellaris/state/campaign_routes.py` and `OperationPlanner`/`ObservedGraph` in `military/`. Both build their graph from observed hyperlanes. The former already accounts for border access, inhibitors, known hostile force, uncertainty and corridor commitments; the latter maintains group/task/control state. Neither currently consumes a qualified Native multi-modal route or travel-time query.

| Movement | Existing evidence | This delivery |
| --- | --- | --- |
| Adjacent hyperlane movement | Current `FleetMovementCandidate` sorts controlled fleet/destination tuples, resolves current origin and calls native `CalcMoveToPoint` | Exact sorted lookup implemented; fresh Native validation retained |
| Gateway | Bypass/Order infrastructure exists, but current endpoint activation, access and route binding are not exposed by the reviewed planner adapters | No invented gateway edges; explicit planning coverage gap |
| Natural wormhole | `CUseBypassCommand` and `CBypassBaseOrder` evidence; current pair/exploration/access qualification is not a route projection | Not inferred from object presence; explicit gap |
| L-gate | No reviewed current activated-network/exit/access projection qualified for this planner | No all-to-all or ordinary-gateway assumption |
| Hyper relay | Existing game rule `can_country_connect_to_relay_network`; current eligibility and traversal time are not exposed | No fictitious zero-cost shortcut or ETA |
| Jump drive | 4.5.2 `CJumpDriveFleetOrder::IsPossible`, range/access/controller/script-rule calls; older 4.4.6 natural capture is separately documented | Active decision, not an automatic graph edge; no newly authorized action |
| Quantum catapult | Game definitions contain launch/scatter-related constants; no reviewed complete current launch ABI/selector/permission/scatter contract exposed to the application | Explicit active-capability gap; no speculative parameters |

The existing general Command/Recipe query surface is preserved: this report does not revoke any separately registered capability. Static command constructibility does not establish a current legal multi-modal route. In particular the old all-351 static report lists `use_bypass_command` as typed-constructible, while nested queue wrappers retain lifecycle gaps; neither statistic is a current gameplay acceptance result.

Shared `navigation_coverage()` is now included in campaign route results and the military map response. It distinguishes unresolved automatic channels from active movement, states that no hyperlane path is not proof of global unreachability, leaves travel time unknown, and distinguishes existing force/corridor coordination from synchronized arrivals. These additions do not alter persisted graph hashes, strategic targets, route ranking or execution choices. The move tool description carries the same adjacent-domain limitation only when the current Application is assigned `move_fleet`; economy does not receive military tool names or these capabilities.

**No non-hyperlane channel met the current-runtime qualification needed to add a usable edge in this application-only task.** This is an explicit remaining interface/evidence blocker, not a claimed implementation of all FTL navigation.

## Original Sources Checked

1. Unchanged `services/stellaris_native_runtime/command_producers.cpp`, `FleetMovementCandidate`: full generation-bearing fleet references; controller rather than owner; current origin; deduplicated valid adjacent systems; sort by `(fleet, destination)`; stable-count checks; native destination-point calculation. Native `candidate_count` and sorted identity are sufficient for the new exact lookup.
2. Unchanged `native_domain.py::command_candidate_page`, `_semantic_candidate_page`, `_native_movement`: current single-index validation, typed identity parsing, registration/Recipe witnesses and rejected-row identity. `native_runtime.py::native_candidate_limit` remains authoritative; the application never expands it.
3. Existing 4.5.2 static evidence: `.runtime-evidence/script-candidates-4.5.2-20261020-01/pass-07/native_functions.json`:
   - `CUseBypassCommand::IsValid`, `0x22e4a70`, constructs `CUseBypassOrder` then calls `CBypassBaseOrder::IsPossible`, `0x29c4d50`. An unresolved indirect dispatch remains; its presence is not a complete permission implementation.
   - `CJumpDriveFleetOrder::IsPossible`, `0x29a1fa0`, calls the fleet precheck, `CanEnterSystemByJump`, `HasAccess`, exploration checks, controller lookup, `CalcJumpDriveRange` and coordinate distance.
   - `IsPossible_CheckFleet_IgnoreCooldownOrOtherOrders`, `0x29d0200`, is explicitly **not** the complete cooldown/order predicate. It must not be used as full action legality.
   - `CGameRules::CanJumpDrive`, `0x1ad5350`, calls a scripted rule evaluator; source binding alone does not evaluate current conditions.
4. Retained game rules: `pass-07/external-content/0/common/game_rules/00_rules.txt`, lines 1686 onward (`can_jump_drive`, cooldown handled in code; `can_enter_system_by_jump`) and 3098 onward (relay network country conditions). These are historical definitions, not current evaluated truth.
5. Retained 4.5.2 definitions under `construction-definitions-units-20261110/common/defines/00_defines.txt` include jump cooldown base 200, windup 14 and range 100, and catapult reach/radius definitions. These are **base definition values**, not a live fleet's cooldown, effective range, travel time or scatter outcome; none was injected as current navigation fact.
6. `docs/runtime/NATIVE_COMMAND_PRODUCER_DISCOVERY_4_5_2.md` distinguishes shared UI/AI order construction from stateful AI plan operations. Calling the full AI mover as a read-only path query would be incorrect.
7. `docs/runtime/FLEET_MOVEMENT_NATIVE_4_4_6.md` has older jump natural-capture evidence. Its version is not silently upgraded to 4.5.2 qualification.

An independently inspectable extraction of the existing Native call evidence is `.runtime-evidence/fleet-navigation-20261111-native-evidence.json`. No new reverse-engineering implementation was introduced.

External background only: Paradox describes the [Hyper Relay network and Quantum Catapult](https://www.paradoxinteractive.com/games/stellaris/news/stellaris-overlord-will-release-on-may-12th) as distinct travel capabilities. That announcement is not used as evidence of a current 4.5.2 ABI, permission result or numerical route cost.

## Tests

- **417 tests passed, 26 subtests passed**, 28.80 seconds: Harness, Native ports/Play/domain/capabilities, campaign routes, military domain and fleet Application regressions. Three existing pytest XML warnings were retained. This is the scoped suite, not the full repository.
- **1 additional offline model-replay preflight passed**, verifying both the control's discovery recovery and the treatment's exact lookup without HTTP or Native calls.
- New coverage includes selector 1023 reached in at most 12 probes, Native-negative intermediate pivots, target-specific rejection, same-date renumbering, full-generation references, cross-frame mismatch, missing identity, wrong actor/index/target, changing count, not-started validation, unchanged native address limits, sort violations, empty domain, unknown-result isolation, role-local schema and the real Harness compiler-to-offer path.
- Navigation tests verify automatic/active mode separation, unknown time, absence of fictitious bypass edges and unchanged native-validation requirements.
- Initial test fixture failures are preserved in `focused01..03.xml`; corrected tests are included in the successful scoped regression.
- **338 protected implementation files unchanged**, checked against task-entry SHA-256 values in `fleet-navigation-20261111-before.json` and `fleet-navigation-20261111-protected-after.json`.

## Real Model-Only Comparison

DeepSeek Flash, reasoning effort low, output ceiling 16384, top-p 0.95, no automatic HTTP retries. Same target, state, authorization, model parameters and current cursor-free schema in both arms. A disables the new ordered selector and uses historical-hint lookup plus existing discovery; B enables it. This is a selector ablation, not a claim that every file is an old-version checkout.

The retained historical fleet page contains four positive identities but lacks identities for rejected rows and the rest of its 27-row domain. Therefore the experiment uses a **synthetic four-row sorted subdomain made only from those recorded positive identities**, with explicitly new fixture positions. Coordinates are preserved from recorded identities, not generated. The 1,024-row stress case is a separate deterministic synthetic test. Neither is a new Native experiment.

The first model run (`model01`) had a test-adapter method placement defect which prevented A's discovery fallback. It is retained and **excluded from efficacy conclusions**. After fixing the fixture and passing the offline preflight, `model02` produced:

| Metric | A: history-only selector | B: ordered current selector |
| --- | ---: | ---: |
| Input tokens | 43,954 | 43,382 |
| Output tokens | 766 | 874 |
| Total tokens | 44,720 | 44,256 |
| Cached input (subset of input) | 43,264 | 28,800 |
| Model requests | 3 | 3 |
| Model tool calls | 2 | 1 |
| Frozen backend reads | 1 four-row discovery page | 3 exact-position probes |
| Model request elapsed seconds | 10.5984 | 10.7192 |
| Valid one-action plan for fleet 2 / system 222 | Yes | Yes |
| Native calls / writes | 0 / 0 | 0 / 0 |

B's first final plan incorrectly used candidate reference `I2.1` as an evidence-fact reference. The existing scoped evidence validator rejected it before submission; the existing bounded correction produced a valid same-target plan. No action or target was automatically substituted. Consequently the complete planning cost fell only **1.04%** and latency did not improve in this sample, despite removing one discovery round. Both final plans retained unknown ETA and alternative-mode availability.

One pair with unequal cache hits is not a performance distribution. Native runtime CPU cost was not measured: each existing probe still builds its own Native candidate domain. The implementation bounds and reduces the number of probes relative to a full sequential scan; it does not claim a new Native index or cached route computation.

All model requests, responses, corrective feedback, plans, tool events, fixture qualification and source manifests are under `.runtime-evidence/fleet-navigation-20261111-model02/`. No temporary inference service was started; both HTTP experiments exited.

## Remaining Required Infrastructure

- For automatic multi-modal route planning: a qualified current native path query (or equivalent complete route evidence) bound to actor, fleet, source/destination, mode eligibility, border/access state and snapshot. It must report actual selected edge modes and time/unknowns. The existing destination-point selector is not that path query.
- For jump: a qualified owned nested-order construction/validation path plus current cooldown, fleet state, effective range, target access and resulting combat modifiers. Do not use the ignore-cooldown helper alone.
- For catapult: verified current launcher/fleet binding, eligibility, range/target contract, scatter/recovery semantics and submission mechanism.
- For coordinated arrival: qualified per-fleet timing and active-movement consequences; existing shared corridors/force allocations do not supply that evidence.
- Live read-only selector certification on the exact deployed runtime remains outstanding. This task deliberately did not launch a game or execute a movement.

These requirements are reported for a separately authorized lower-layer change. No Runtime, Provider, Recipe, native validation, Broker or idempotency implementation was changed here.

## Files Changed

- `applications/native_selectors.py`: bounded ordered fleet selector, probe identity audit.
- `applications/native_discovery.py`: exact fleet integration, complete equality-filter routing, country included in frozen-frame comparison.
- `applications/native_tools.py`: role-local exact movement and navigation-scope guidance.
- `stellaris/state/navigation_coverage.py`: shared truthful navigation coverage projection.
- `stellaris/state/campaign_routes.py`, `military/service.py`: expose coverage without changing routes or persisted graph identity.
- `harness/tests/test_fleet_selectors.py`, `stellaris/state/tests/test_navigation_coverage.py`: deterministic regression.
- `tests/experiments/native_action_query_replay.py`, `tests/experiments/test_fleet_selector_replay.py`: model-only ablation and offline replay preflight.
- This report and separate task evidence. All unrelated uncommitted work remains in place.
