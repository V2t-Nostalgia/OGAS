# R2 Autonomous State Inquiry Acceptance

Date: 2026-11-13. Two targeted real-model scenarios, with one corrective rerun. Model-only; no game, Native writes or production deployment.

## Decision

**Proceed to controlled R3 implementation.** The R2 prerequisite is demonstrated: the model recognized missing details, chose the correct runtime variable, executed a real authorized query, interpreted returned measurements and used them in its final assessment in both scenarios. This is not acceptance of universally reliable strategy, live execution, or an unrestricted Python environment. Remaining free-text mechanism errors must remain explicit in R3 quality evaluation; R3 is not presumed to solve them.

No R3 implementation was undertaken here. Native/Broker/FTL behavior, permissions, map coverage, snapshot bindings and expert independence are unchanged. Frontend, Bridge and localization were not edited. No local inference service was started, and no Push occurred.

## Experimental Design

Evidence root: `.runtime-evidence/military-runtime-inquiry-20261113/`.

The unchanged frozen fixture is `.runtime-evidence/military-runtime-r1r2-20261113/fixture.json`, SHA-256 `64724d18e9af7b506aedb3cd91da535495298fece7365f3a4820e2d96590edfa`. It derives from the existing real Stellaris 4.5.2 save at 2389.10.16 and retains the same 366 authorized known systems, 890 directed hyperlane relations and recorded Native query evidence. Nothing was removed from the default view to force investigation. The original observation, not a fabricated test state, was passed to the production HIMA planning service.

Both scenarios used `deepseek-flash`, reasoning effort `low`, the existing role profiles/parameters, and all five existing HIMA participants: military department, three independent expert lenses and coordinator. Runtime schemas, discovery budgets, semantic evidence and structured finalization remained production mechanisms. No answer or grading rubric was injected into their contexts. Scenario directives name the decision problem, not a variable, tool, query or correct result. The private grading facts in `protocol.json` are never read by the completion callback.

1. **Shipyards:** Compare systems 116, 245 and 139 for future production and support, including actual installed module/building mix, queue state and limits of the evidence. The default strategic view contains shipyard counts but not module or building lists. Those details require inquiry; simply ranking 6 versus 4 would not satisfy the scenario.
2. **Readiness:** Classify hull, armor and shield deficits, quantify layer measurements, and compare support hulls with combat forces for attention/deployment priority. The default view has deficit flags but not layer percentages, sample counts or composition details. Flags alone cannot answer this question.

These are strategic assessments, not forced movement tasks. Both explicitly permit unknowns and empty executable plans. The original benchmark's `plan_valid=false` means `outcome.plan is None`; the production service represents an accepted empty-task assessment as `no_action_reason`. It is not a validation failure: all cycles completed without planning errors, with all three experts and a structured `finalize_plan` call containing `tasks=[]`. The full final objective remains in the raw finalization request, even where the summary outcome retains only the no-action summary.

## Measurements

| Metric | Shipyards | Readiness original | Readiness after feedback fix |
| --- | ---: | ---: | ---: |
| Input tokens | 332,585 | 285,011 | 346,639 |
| Output tokens | 11,645 | 13,860 | 14,337 |
| Total tokens | 344,230 | 298,871 | 360,976 |
| Cached input tokens | 189,184 | 132,224 | 291,072 |
| Uncached input tokens | 143,401 | 152,787 | 55,567 |
| Model requests | 11 | 9 | 11 |
| Tool calls | 10 | 7 | 10 |
| Actual runtime queries | 6 | 4 | 3 |
| Successful runtime queries | 6 | 2 | 3 |
| Query success rate | 100% | 50% | 100% |
| End-to-end planning seconds | 65.13 | 67.22 | 73.33 |
| Sum of model-call seconds | 97.69 | 100.04 | 111.44 |
| Live Native calls / fixture Native queries | 0 / 0 | 0 / 0 | 0 / 0 |

Counts are unique actual tool-call IDs, not repetitions in later prompt histories. `describe_state_variables` is not counted as a data query. Successful empty-table queries are counted as successfully executed queries, not as newly discovered positive facts. Across all retained attempts there were 11 successful queries out of 13 attempts; the two failures were explicit wildcard-selection errors. All three HIMA cycles completed the required primary information-gathering chain. The two initial scenarios both succeeded at the scenario level (2/2); that is not an estimated general success rate from a large sample.

Wall time begins with the first model request and ends with persisted outcome, excluding local setup. Experts overlap, hence summed call duration exceeds wall time. Cache warmth and stochastic model choices were not controlled. The corrected rerun used more total tokens and time, despite lower uncached tokens; no causal efficiency benefit is claimed for the error-message repair.

## Chain Witnesses

### Shipyards

- Request 1 issued `describe_state_variables($STRATEGIC_ASSETS)` and a real targeted query for systems 116/245/139, without being told to use either tool. The data query selected default identifiers only.
- Request 2 autonomously corrected this insufficient selection, explicitly requesting modules, buildings, queue, shipyard count and related fields. The result contained all three actual assets and their unknown cells.
- Later independent experts investigated assets, colocated fleets and geography; one expert reused already delivered departmental read evidence rather than querying again. The coordinator independently re-queried the assets at request 10, then finalized at request 11.
- Final judgment: 116 primary, 245 secondary, 139 anchorage/staging rather than an evidenced shipyard. It used the newly acquired installed facilities, not starfortress level as a proxy.

Private-truth comparison of the final coordinator objective passes **12/12 targeted fact checks**: module mix, building list, shipyard evidence status and queue state for each of the three systems. Specifically, 116 has six shipyards and hydroponics/crew quarters; 245 has four shipyards, two anchorages and the same two building types; 139 has six anchorages and hydroponics only. The first two have recorded empty queues. The latter's shipyard count and queue length remain null; the absence of a shipyard in its observed module list is not converted into a general impossibility claim. Throughput, repair rates and building modifiers remain unproved in the final assessment.

Residual intermediate prose is not uniformly accurate: one expert says 116 is the only candidate with an explicitly empty queue although 245 also has one, contradicting its own correct detailed listing. This does not survive the final coordinator assessment. The recommendation also uses recorded hyperlane connectivity as a soft strategic factor, with an explicit caveat that this is not complete FTL reachability or current passage permission.

### Readiness

- Original request 1 loaded/described state tools; request 2 queried `$MILITARY_FLEETS`, including durability and composition. All 15 mobile fleet records were returned within the existing bounds. Experts received the actual query result, independently assessed it, and some investigated operations/contacts.
- Original finalization at request 9 correctly separated physical damage from template shortfalls and shield-only deficits. Two auxiliary wildcard queries failed, but the successful primary fleet evidence was already available and was used.
- After the minimal feedback fix, department requests 2 and 3 performed fleet/state queries; an expert also queried. The final coordinator at request 11 retained the correct layer comparisons and explicitly treated unobserved system 97 ownership as unknown.

Both final coordinator objectives pass **45/45 numeric mean-percentage checks** (15 fleets x hull/armor/shield), including grouped statements for fully intact and shield-only fleets. This score is intentionally restricted to the requested measurements, not all narrative claims.

Examples used in the final priority decision:

| Fleet | Hull % | Armor % | Shield % | Evidence-based distinction |
| --- | ---: | ---: | ---: | --- |
| 50333646 | 35.61 | 0.80 | 100 | Hull and armor deficit |
| 117443298 | 89.32 | 0 | 100 | Hull and armor deficit |
| 649 | 100 | 64.99 | 39.13 | Armor and shield deficit, intact hull |
| 67110113 | 100 | 73.66 | 0 | Armor and shield deficit, intact hull |
| 2138 | 100 | 100 | 0 | Shield-only recorded deficit, 23 samples |
| 33557255 | 100 | 100 | 100 | Intact measured layers, 19 samples |
| 33557347 | 100 | 100 | 100 | Intact measured layers, 4 samples |

The model selected the larger intact combat fleet as primary response force and prioritized attention to the two hull-damaged constructors, rather than treating every `needs_repair` flag identically. It emitted no repair or movement command. These are autonomous preferences based on retrieved evidence, not Supervisor-selected actions.

## Actual Defect and Minimal Fix

The original readiness expert used `select=["*"]` on operations/contacts and logistics. Wildcards are not registered fields. R2 correctly rejected them, but its generic error was `Variable unavailable in this responsibility scope`, which falsely characterized a field-selection problem as an authorization failure. The expert then reported these authorized variables as out of scope.

Only `MilitaryRuntimeProvider._variable` was changed: unauthorized datasets retain the original fail-closed behavior; an unknown field on an authorized dataset reports the invalid field, explains that wildcards are unsupported and points to explicit registered fields from `describe_state_variables`. No automatic expansion, retry, field substitution, new permission or data access was added.

Six parameterized regression cases cover wildcard and unknown-field selection across operations, contacts and logistics, successful explicit-field recovery, and permission revocation. Together with the existing real-save, isolation, HIMA, map and stable-prefix tests: **18 passed in 8.07 seconds**. The initial test incorrectly expected an exception-catching model wrapper from `ModelToolSession.handle`; its six test failures and XML are retained. The corrected tests exercise the actual exception contract. Ruff and scoped whitespace checks pass.

The corrected real-model readiness rerun had 3/3 successful queries but did not emit a wildcard. Therefore it verifies continued autonomous inquiry after the fix, **not** a live model repair of the exact old wildcard error. Deterministic regression proves the corrected error and explicit-field recovery. No claims of causal recovery-rate improvement are drawn from the stochastic rerun.

## Remaining Semantic Errors and Interpretation

The query engine returned the expected snapshot values: independent auditing checked 235 cells in shipyards, 150 in original readiness and 163 in the rerun, with zero mismatches. These are selected returned cells with direct row-source correspondence, not every possible aggregate or every sentence. All wire audits found one scoped binding per cycle and zero excluded infrastructure records; fixed System Prompt variables remained unexpanded.

Correct retrieval did not eliminate unsupported inference:

- **Original readiness, final:** empty operations results were generalized into no unresolved OGAS submissions. The fixture omits full execution feedback and reports incomplete source coverage; absence of returned rows is not proof of global absence. This is a model coverage-reading failure, not a missing coverage flag.
- **Original readiness, expert:** one expert classified unobserved system 97 as `other`; the final coordinator did not preserve that assertion. The rerun final explicitly marks 97 unknown.
- **Corrected readiness, final:** it asserts `Repair capacity exists` from installed shipyard modules despite the existing metric definition saying counts are not repair rate/capability evidence. This is an unsupported mechanism claim. The final output still refuses docking orders and leaves repair timing unknown, but the claim is not accepted as verified.
- **Readiness, intermediate:** a transport's nonzero saved power is described as meaningful combat value. This does not establish combat effectiveness or permission. Recommendations to keep support available are preferences, not Native availability results.

Accordingly, targeted numerical fact accuracy is high while broad mechanism reasoning is not error-free. These two scenarios demonstrate autonomous inquiry under a genuine information need, not automatic resolution of every unknown. Some participants reasonably did not query because they already had actual department read evidence; counting them as failures would reward redundant reads. Conversely, the shipyard department's default-ID-only first query and the coordinator's redundant confirmation show remaining tool-efficiency costs. No extra queries were forced for a higher success count.

## Evidence and Changed Files

- `protocol.json`: fixed directives, private source truth and source hash.
- `shipyards/`, `readiness/`, `readiness-attempt-1794639005155879900/`: complete started/completed model requests, provider usage, final outputs, source checkpoints and independent Harness databases.
- Each cycle's `actual-runtime-exchanges.json`: unique actual query arguments and returned results, with model request and HIMA phase.
- `query-audit.json`, `query-audit02.json`: success denominators, variable usage, bindings, cell comparisons, wire checks and timings.
- `field-feedback-regression.xml`: preserved initial test failure; `field-feedback-regression02.xml`: passing 18-test result.

Production change: only the R2 invalid-field feedback in `src/iag/harness/military_state.py`. Tests: `src/iag/harness/tests/test_military_state.py`. Benchmark support: optional task/output parameters in `scripts/benchmarks/military_runtime_ab.py`, plus `military_runtime_inquiry.py` and `military_runtime_inquiry_audit.py`. Existing baseline experiments and parallel work were preserved.

R3 may build on this pinned, role-authorized query interface. Its future acceptance must continue checking coverage interpretation, unsupported mechanisms and actual decision use of computed results, not merely successful computation or lower Token usage. This report does not authorize or implement R3 itself.
