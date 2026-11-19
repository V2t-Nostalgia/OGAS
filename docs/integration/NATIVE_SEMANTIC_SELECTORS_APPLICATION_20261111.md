# Current Semantic Selectors: Application-Layer Delivery

Date: 2026-11-11. Scope: application composition, offline regression and model-only replay. No game was started, no Native write was executed, and nothing was deployed or committed.

## Cause and Repair

The cursor-free application query already accepted a complete semantic target, but index-only native contracts returned no constructed Recipe candidate. Its fallback could only revalidate indices found in historical candidate records. Capability registration was available; the missing component was a current semantic-to-selector lookup, not an additional Registry or execution path.

`src/iag/applications/native_selectors.py` now builds a query-local, bidirectional selector map from existing read APIs. `native_discovery.py` uses it before the historical-index fallback for supported actions. Registration, assignment and `_bind_target` admission checks still apply. A selector is only a location: the unchanged Native domain Provider validates that one position, and the complete returned target and actor must match before an offer is recorded. Missing definitions, inconsistent frames and unmatched identities fail closed. No prefix search or guessed index is used for these supported exact queries.

| Action | Current mapping source | Remaining validation |
| --- | --- | --- |
| `start_research` | Existing CCountry Writer path `tech_status.alternatives`, current technology definition database, native ordered pointer deduplication | Current Native candidate validation and complete semantic target equality |
| `stop_research` | Existing current Session `research_state`, ordered by area/record, and current technology definitions | Same current validation and equality checks |
| `build_building` | Existing `ReadOnlyWorld.construction_positions()` | Native-selected zone must also match the complete requested target |

Maps are rebuilt per request, including same-date queries. World, Runtime instance, country, game date, Post counter and paused-state bindings are checked. Old executable offers are not rewritten or replayed. Current semantic queries and plan compilation use the new map; existing immutable offers remain subject to the existing execution-time validation and rejection behavior.

Raw state/projections, used definition-key/pointer bindings, positions, mapping frame and limitations are retained in independent `semantic-selector-*` backend evidence directories. Definition pointers never enter the model response. `SelectorMap.indices()` and `semantic()` provide forward/reverse resolution only inside the bound frame. A building map does not pretend to independently recover a zone.

## Existing Evidence Reused

- Unchanged `services/stellaris_native_runtime/command_producers.cpp`, `ResearchCandidate`: alternatives at `0x110 + 24*area`; current research at `0x50 + 24*area`; at most 64 records per area and 16 unique definition pointers overall. Native rule checks remain downstream.
- Existing `CTechnologyStatus::WriteMembers(CWriter&)` evidence, RVA `0x20a8900`, from `.runtime-evidence/native-command-producers-4.5.2-20261020-01/pass-05/functions.json`. The `0x20a8b23..0x20a8fb0` region copies alternatives from `0x110`, `0x128`, `0x140` into ordered key-string lists and writes token `0x323f` in native area order. Empty areas are omitted without changing the order of nonempty areas.
- Existing Country member evidence: `tech_status`, token `0x2dfb`, documented in `docs/runtime/NATIVE_COMMAND_PRODUCER_DISCOVERY_4_5_2.md`. Existing token registry identifies physics/society/engineering tokens. The application uses the existing typed path projection and lossless decoder, not a new memory reader.
- Existing `research_session.cpp::ResearchState` reads the same current-research records in order and returns null on invalid arrays/keys.
- Existing `native_world.py::definitions` rejects ambiguous live keys and unstable database reads. Existing `construction_positions` retains the native building/colony selector positions, including holes.

The mapping is explicitly qualified for ELF build `121ecb516cbc5f1d39917fbcc36620534384e2c2`. An extracted copy of the pre-existing Writer evidence and its original-file digest is at `.runtime-evidence/semantic-selector-20261111-writer-evidence.json`. No reverse-engineering implementation was changed.

## Unresolved Infrastructure Limits

**Fleet movement:** the current producer sorts controlled fleets and valid destinations using each fleet's current coordinate origin and current adjacency. Reviewed existing application read adapters do not establish a complete current controlled-fleet/origin projection. Recovered `mia_from.origin`, combat origins and movement-manager state are not proof of the current coordinate origin used by the producer. Ownership alone is not controller authority. Therefore no fleet index reconstruction was invented. Unsupported exact actions retain existing bounded application discovery/historical-hint revalidation and report gaps when those cannot prove the target. A complete current controller/origin read projection or a proven semantic selector in the existing infrastructure is needed to remove this remaining dependency.

**Research addressability:** the unchanged native producer exposes at most 16 pointer-deduplicated candidates. Targets outside that addressable set cannot be made directly addressable by application-only changes. Such results are capability gaps, not claims that the action is illegal. The per-area 64 scan cap is also preserved and reported.

**Live certification:** the new Writer-to-selector composition has static evidence and deterministic integration tests, but no new live Headless read or execution experiment was run. This delivery does not certify all 351 Commands or claim fleet recovery.

## Regression

- Broad scoped regression: **314 passed, 26 subtests passed**, 25.42 seconds. Harness suite plus Native ports, Native Play, domain-feedback and capability tests. Not a full-repository test claim.
- Final focused regression after the audit-binding addition: **48 passed**, 10.61 seconds (19 selector tests plus 29 action-query tests).
- Cases include no prior discovery, same-date reordered research indices, forward/reverse mapping, all frame identity boundaries, wrong Native target, preserved Native rejection, missing definitions, truncated/malformed projections, wrong build, pointer deduplication, producer caps, current research cancellation, building index 399, Native-selected zone equality and an explicit fleet gap.
- The initial two selector-fixture failures are retained as `focused01`/`focused02` XML evidence; the corrected focused runs are separate files.
- `.runtime-evidence/semantic-selector-20261111-protected-after.json` compares **338 protected files** with their task-entry digests: **zero changes**. Native Runtime, Provider, Recipe and native verification infrastructure remain unchanged.

## Real Model-Only A/B

Runner: `tests/experiments/native_action_query_replay.py --case research --exact-selector`. Model: existing DeepSeek Flash, reasoning effort low, output limit 16384, top-p 0.95. One paired sample, same requested technology/role/state/evidence/parameters. A disables only the new selector map; B enables it. Both use the current cursor-free tool interface and original Plan Validator. No production model configuration was changed.

Frozen input: retained `manual-review-evidence-20261104.tar.gz`. Research ordering is reconstructed from that fixture's saved alternatives; a **synthetic typed Native state projection** and synthetic definition addresses exercise the application decoder/map. Recorded positive candidate indices are checked against the reconstructed order. Native validation responses are frozen historical evidence, not new Native calls. This distinction is recorded in `protocol.json`.

| Metric | A: history-only exact lookup | B: current selector map |
| --- | ---: | ---: |
| Input tokens | 44,924 | 28,852 |
| Output tokens | 994 | 633 |
| Total tokens | 45,918 | 29,485 |
| Cached input tokens (subset of input) | 31,232 | 28,416 |
| Model requests | 3 | 2 |
| Tool calls | 3 | 1 |
| Frozen backend reads | 1 discovery page | 1 exact selector |
| Elapsed seconds | 13.4333 | 6.9886 |
| Valid final plan, exact requested technology | Yes | Yes |
| Actual Native calls / writes | 0 / 0 | 0 / 0 |

A encountered the exact-resolution capability gap, then recovered through filtered discovery. B directly queried the exact selector and produced the same-target valid one-action plan. Both preserved unknown effects/costs; no substitute technology was accepted. Total measured tokens fell **35.79%** in this sample. Latency fell 47.98%, but sequential A/B order and unequal cache hits prevent general latency or statistical claims. There was no live game, execution or effect verification.

Complete requests, responses, tool records, plans, fixture, protocol and tested source hashes: `.runtime-evidence/semantic-selector-20261111-model01/`. The subsequent definition-binding audit addition only writes backend evidence and was covered by the final focused tests; model-only results identify their own pre-addition source hashes.

## Changed Files

1. `src/iag/applications/native_selectors.py`: new application-local current mapping composition.
2. `src/iag/applications/native_discovery.py`: exact-query integration and identity-checked offers/rejections.
3. `src/iag/harness/tests/test_native_selectors.py`: focused deterministic regressions.
4. `tests/experiments/native_action_query_replay.py`: paired real-model exact-selector replay mode.
5. This report; append-only task evidence files under `.runtime-evidence/`.

No strategy prompts, execution authorization, Broker, Scheduler, Native binary, Recipe, Provider or production defaults were modified by this task. Existing unrelated dirty work was retained. Follow-up native read certification and fleet-origin exposure remain distinct from this completed application implementation.
