# Military Strategic View and Runtime State Bindings: R1/R2

Date: 2026-11-13. Implementation and frozen model-only validation. This is not a gameplay execution acceptance.

## Scope and Baseline

The baseline is the current dirty worktree at HEAD `9b8a91dd3d9e118c869fb94c83eed2056da53885`, including the completed typed Starbase Manager -> Station Ship -> Fleet -> Country repair. Pre-existing work was preserved. No frontend, Bridge, localization, Native Runtime, Provider, Recipe, Broker, Scheduler, or execution implementation was edited. No game, local model service, Native write, deployment, source synchronization, commit, or Push was performed.

The research proposal is `MILITARY_RUNTIME_STATE_SANDBOX_RESEARCH_20261113.md`. The operator's later requirement supersedes its earlier queryable-infrastructure proposal: individual mining/research stations are excluded from both military model context and its query workspace. Their original records remain backend evidence.

## Implemented Behavior

### R1: strategic projection

`military_observation_mode="strategic"` is the Harness default; `"full"` remains available for controlled regression through `HarnessConfig`. The original observation and baseline remain intact. The projection consumes the existing visibility-filtered observation, not the omniscient save index.

- Complete authorized known systems, saved galactic coordinates, directed/reciprocal connections, recorded ownership, control and passage evidence. No arbitrary map cap, nearest-N selection, or inferred special-FTL clique.
- All non-infrastructure mobile forces, current hull-size evidence, power, movement, engagement and durability flags. Support vessels are not discarded because they are not combat fleets.
- Typed owned starbases remain queryable. The default view highlights upgraded bases, evidenced shipyards, known hyperlane articulation points, and stations with power at least one tenth of the strongest recorded mobile combat fleet. This last threshold is explicitly a presentation heuristic, not a game rule.
- Ordinary outposts primarily contribute system ownership. Relevant geographic exceptions are labeled. Hyperlane articulation is not claimed to be an all-FTL strategic choke.
- Saved stockpiles, war identities, contacts, compact shipyard queues and an explicit readiness summary remain available. A durability deficit can include depleted shields and does not establish a docking requirement.
- Unknown ownership, controller, passage, timing and risk remain unknown. A recorded movement destination does not prove ownership. Existing Native navigation remains the authority for fleet-specific route availability and travel estimates.

The real 4.5.2 save contains six infrastructure fleets labeled `shipclass_military`. Filtering by fleet class alone was insufficient. A small extraction addition resolves actual Ships through their recorded design and growth stage to `ship_size`. Only complete evidence classifies such fleets as infrastructure; names are never used as identity proof. Existing mobility, permissions and Native behavior are not rewritten.

### R2: actual environment-style references

The stable military System Prompt defines these literal symbolic variables:

| Variable | Authorized state |
| --- | --- |
| `$GALAXY_SYSTEMS` | Known systems, positions, ownership and geography |
| `$GALAXY_GRAPH` | Recorded edges, direction and available passage evidence; nodes are in `$GALAXY_SYSTEMS` |
| `$MILITARY_FLEETS` | Mobile forces and operational details |
| `$STRATEGIC_ASSETS` | Typed bases, yards, modules and logistics details |
| `$MILITARY_CONTACTS` | Authorized military contacts |
| `$MILITARY_OPERATIONS` | Historical dispatch/effect feedback, with history coverage |
| `$MILITARY_LOGISTICS` | Saved resource inventory, fleet templates and owned design references |

These names are not host environment variables, Python globals or interpolation templates. Nothing substitutes their data into the System Prompt. A separate dynamic `runtime_state` manifest supplies the current short binding, for example `S1`, its observation date and the fixed variable names.

The existing Registry exposes two role-authorized read-only tools, preloaded through the existing observation-detail mechanism:

```json
{
  "tool": "fleet_operations__query_runtime_state",
  "arguments": {
    "binding": "S1",
    "queries": [{
      "variable": "$MILITARY_FLEETS",
      "select": ["fleet_id", "durability_summary", "movement"],
      "where": [{"field": "needs_repair", "op": "eq", "value": true}],
      "window": {"limit": 30}
    }]
  }
}
```

`fleet_operations__describe_state_variables` accepts the same binding and a variable name to return authorized field definitions, units and types. Queries reuse the economic query engine's select, predicates, sorting, grouping, aggregation, unknown propagation and result windows. Aggregates precede row limits. Resource amounts require grouping by resource or a single-resource equality constraint; no unsupported cross-resource valuation is introduced.

There are at most four query expressions per call and at most 100 rows per expression. Oversized serialized responses return an explicit output-budget error, not a silently truncated complete result. These are normal state-data windows, not Native action candidate pagination. Existing action interfaces are unchanged.

### Binding, isolation and HIMA

One deep-copied authorized observation is pinned before the departmental brief, three independent expert proposals and coordinator. Each tool session resolves the same binding. Session, country, role, world, timeline, epoch, snapshot, source/rules revisions and visibility scope are retained in the existing evidence store. Requests cannot supply an arbitrary filesystem path, raw state path, other country, snapshot, or live refresh.

The existing semantic evidence allocator supplies short references and durable reverse mappings. Full raw military state is retained in backend evidence. Queries expose finite registered fields, not that raw object. Current Application grants are rechecked through observation wrappers; revoked grants and foreign/stale bindings fail closed. Economy, diplomacy and the Supreme Leader do not acquire military operational query schemas. The leader receives the compact strategic projection without departmental micro-operation privileges.

Each expert retains its independent analysis. The coordinator receives actual read evidence and all proposals; exact duplicate read records are consolidated, not expert opinions. Queries do not submit plans or run writes. Monty remains the existing bounded computation environment; no CPython/scientific sandbox was added.

### Context and caching

For the strategic path, stable System Prompt, responsibility, tool contracts and output schema precede dynamic strategy/history/state. The evidence protocol stays in the stable prefix, while the changing evidence dictionary is a separate data message after complete tool exchanges. Both definitions and references remain accessible.

Raw military container deltas are replaced in model context by changed-path/kind notices; original deltas remain stored. Embedded JSON in history, corrections, tool results and HIMA handoffs is projected as well. Known infrastructure targets are rejected on delegated query paths, including numeric-string identifiers, and filtered query responses identify their projection policy. No raw-state backdoor is introduced through text-encoded JSON.

The platform service's mixed Bridge configuration parser was intentionally untouched. Its default Harness receives the new strategic behavior; its configuration whitelist does not yet forward the optional `military_observation_mode` rollback selector. Backend callers and the benchmark can explicitly select full mode through `HarnessConfig`. Exposing that selector in the desktop configuration is work for the owning thread, not part of this change.

## Real-save Integrity

Source: retained `starbase-identity-20261113/source.sav`, game date 2389.10.16, the preserved FTL run-03 qualification observation. The existing visibility filter is applied before either arm.

| Check | Result |
| --- | ---: |
| Authorized known systems retained | 366 / 366 |
| Directed hyperlane relationships retained | 890 / 890 |
| Original fleet records retained in backend | 220 |
| Infrastructure records excluded from workspace | 155: 149 explicit classes + 6 design-proven cases |
| Typed owned starbases retained for queries | 50 |
| Strategically highlighted bases in default view | 14 |
| Mobile force records in default view | 15 |
| Shipyard modules at systems 116 / 245 | 6 / 4 |
| Mobile fleets with recorded durability deficits | 8 |

The previously excluded unauthorized systems 224 and 507 are not reintroduced. Unknown foreign ownership is not converted into own, enemy or neutral status. The owned military-class station is kept as a typed base, not counted as a mobile combat fleet.

## Validation and Evidence

Evidence root: `.runtime-evidence/military-runtime-r1r2-20261113/`.

- `backend-acceptance.xml`: 1,375 passed, 1 skipped, 256 subtests passed, 67.02 seconds. The skip is the pre-existing opt-in Bridge real-save test requiring `OGAS_REAL_SAVES`. Three pre-existing JUnit property warnings remain. State extraction, military planning, Harness, Native/Broker, platform/application, FTL evidence and supervised controller regression are included.
- `readiness-acceptance.xml`: all 12 targeted tests passed after the final compact readiness addition. This includes the real save, exact map/edge coverage, typed station exclusion, grant revocation through cached wrappers, role/snapshot isolation, backend raw evidence preservation, scalar/unknown aggregates, Monty access, feedback semantics, resource-unit constraints, HIMA independence, and stable environment reference contracts.
- Fixed System Prompt and tool schemas are byte-identical across test snapshots while binding and data change. Actual model requests are separately retained and audited; no production prompt contains expanded `$...` state values.
- `fixture.json` freezes the corrected authorized snapshot, historical query results and original FTL exercise directive. Missing Native tuples remain fixture gaps, not negative Native verdicts. Offline handles map to archived positive tuples and cannot be used for live execution.
- `scripts/benchmarks/military_runtime_ab.py` runs the existing HIMA invoker with recorded profile parameters; `military_runtime_audit.py` independently checks wire records, source coverage and plan-to-frozen-offer correspondence.

The benchmark initially exposed a real handoff defect: the station filter treated a field-schema dictionary named `ship_class` as a class string. It is repaired with a type check and regression. A separate replay-adapter issue projected an already-semantic Native response twice, turning its archived legality Boolean into unknown. The adapter now restores that exact Boolean into the normal raw presentation field before projection; it does not perform or claim a fresh check. Earlier runs and all failure evidence remain, and are not the final quality acceptance pair.

## Final Frozen Model-only Comparison

The final acceptance comparison is A3 (full) versus B4 (strategic + bindings). Both use the same corrected authorized snapshot, archived exercise directive, role permissions, 22 distinct recorded Native responses, model parameters and two positive frozen movement offers. All five HIMA roles use `deepseek-flash`, reasoning effort `low`, top-p 0.95 and the archived 16,384 output bound. No local inference service was started. There is no fixed-seed or controlled cache-warmth claim. This is one scenario with repeated independent trials, not a statistical demonstration of general strategic superiority.

The original run-03 archive is `ftl-strategy-20261113-03-public.tar.gz`, SHA-256 `677b030360523611c0b59a46114bb4cd84597a64cc4bcf53f44b2a2330f2ec27`. Its historical first request was 216,791 input tokens; the controlled full replay uses 237,029 because it uses the corrected/enriched current extraction. The historical production run is contextual evidence, not the denominator for the controlled reductions below.

| Provider-measured metric | A3 Full | B4 R1/R2 | Change |
| --- | ---: | ---: | ---: |
| First request input tokens | 237,029 | 23,394 | -90.13% |
| Total input tokens | 8,087,898 | 1,099,906 | -86.40% |
| Total output tokens | 23,213 | 18,952 | -18.36% |
| Total tokens | 8,111,111 | 1,118,858 | -86.21% |
| Cache-hit input tokens | 7,438,592 | 686,720 | Observed, not controlled |
| Uncached input tokens | 649,306 | 413,186 | -36.36% |
| Model requests | 32 | 29 | -9.38% |
| Tool calls | 40 | 48 | +20.00% |
| Frozen Native fixture queries | 39 | 31 | -20.51% |
| End-to-end planning seconds | 157.72 | 124.04 | -21.36% |
| Sum of model-call seconds | 247.31 | 182.36 | Experts run concurrently |
| Valid final tasks | 2 | 2 | Same positive movement tuples |
| Live Native calls / game launches | 0 / 0 | 0 / 0 | Unchanged |

Wall time is first model request start through preserved outcome completion; local fixture preparation is excluded. Tool calls include search, load, read execution, variable descriptions and finalization, whereas fixture queries count actual calls into the recorded Native provider. They are different denominators. Tool usage did not improve on every measure. Lower uncached consumption is measured, but cannot all be attributed causally to prefix layout: total context changed and provider cache state was uncontrolled.

### Actual state-variable consumption and wire audit

`audit-A3-B4.json` independently confirms complete 366-system/890-edge preservation, one shared binding `S1`, and zero excluded infrastructure record occurrences in all B4 wire messages, compared with 4,960 repeated record occurrences in A3. The System Prompt contains the fixed semantic references, not expanded state; changing snapshots preserve byte-identical System Prompt and schemas in regression tests.

B4 invoked `describe_state_variables`; its ten runtime-query-shaped wire records are repeated description evidence, not ten separate state queries. Earlier successful B2 actually invoked the Runtime State query and received pinned fleet rows, then handed the unique read result to the coordinator. That actual query witness is retained, separately from B4's final plan acceptance. Neither a tool description nor a mock is counted as actual state dereferencing.

### Decision quality and remaining model errors

Both final plans select ordinary movement of fleets 33557255 and 33557347 to system 43. Each task maps to its exact archived positive instance; route estimates are 21.39 and 24.42 game-days and use recorded relay bypass evidence. Both preserve independent tasks, distinguish dispatch from arrival, decline unsupported special-FTL actions and avoid inventing executable support-fleet handles. These are valid offline plans against a restricted fixture, not fresh Native validation, production PlanBook submission, Broker execution or arrival proof.

The fixture contains only two positive movement offers. Equal final tasks therefore establish retained feasibility and target identity, not comprehensive alternative coverage or globally optimal strategy. Gateway, wormhole and L-gate selection cannot be newly evaluated from this fixture where their current availability is not evidenced. Existing navigation and execution regressions remain intact.

B3's final narrative incorrectly claimed no fleet needed repair and inferred system 97 ownership. The final deterministic readiness projection exposes all eight recorded mobile durability-deficit flags and explains their units, without choosing a repair target. B4's final plan correctly limits its no-diversion assessment to the two unflagged combat fleets and does not assert system 97 ownership.

Residual free-text errors remain in B4: the department brief calls the approximately 3.03-day travel-time difference "roughly within a day" (the final coordinator corrects this to about three days); one expert asserts that no upgraded owned base exists near an undefined eastern theater without a complete spatial comparison. Another describes system 139 as a shipyard without obtaining that facility evidence. These are model assertions, not added state facts or execution permissions. Valid handles do not make all strategic prose correct. No semantic-error-free or decision-quality non-inferiority claim is made from this sample.

### Preserved iterations

All failures and intermediate trials remain under the evidence root. A1/A2 and B1/B2 used the earlier replay legality adapter and are cost/behavior diagnostics, not the final acceptance pair. B1's first attempt failed during HIMA handoff; its retry is a separate directory, not an overwritten result. B3 remains evidence for the readiness presentation defect. The final pair was selected after those concrete corrections, not by minimum Token count (B3 was cheaper than B4).

| Completed diagnostic trial | Total tokens | Requests | Tool calls | Wall seconds |
| --- | ---: | ---: | ---: | ---: |
| A1 retry | 7,085,342 | 28 | 48 | 189.15 |
| B1 retry | 1,089,555 | 28 | 45 | 144.88 |
| A2 | 7,316,533 | 29 | 40 | 142.98 |
| B2 | 1,130,697 | 32 | 53 | 115.50 |
| B3 | 988,042 | 26 | 49 | 99.67 |

Raw request/response files, provider usage, queries, outcomes, failure files, source checkpoints and harness databases are retained. No failed inference was relabeled successful or silently replayed as a game operation. Ruff passes for all scoped implementation, test and benchmark files.

## Changed Files and Remaining Work

Production changes are limited to `src/iag/harness/{military_state,contracts,context,planner,tools,economic_query,semantic_presentation}.py` and `src/iag/stellaris/state/fleet_profiles.py`. Supporting additions are `src/iag/harness/tests/test_military_state.py`, `scripts/benchmarks/military_runtime_ab.py`, `scripts/benchmarks/military_runtime_audit.py`, this report and additive runtime evidence. The repository-wide dirty diff also contains pre-existing and parallel work; it is not this task's change list.

R1/R2 is implemented and frozen-model validated. The backend retains raw evidence; the military query workspace intentionally excludes individual mining/research infrastructure. Stable variables are real tool-resolved snapshot references, not summary labels or prompt substitution. Remaining work is broader scenario quality evaluation, optional desktop-mode configuration forwarding by the owning thread, and the separately authorized future scientific computation stage. No R3 sandbox, live campaign restart or frontend/Bridge change was performed.
