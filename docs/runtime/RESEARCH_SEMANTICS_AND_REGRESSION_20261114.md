# Research Semantics And Regression Acceptance

Date: 2026-11-14. No game started, no live Native reads/writes, no Push.
Evidence root: `.runtime-evidence/research-semantics-20261114/`.

## Six Construction Failures

`NativePlayService.capabilities()` serializes Broker `ExecutionToolDescriptor`.
Its `parameters: tuple[ExecutionToolParameter, ...]` is required, with no default.
`native_discovery._parameters()` consuming `tool['parameters']` is correct.
The six mocks supplied only action name/description, violating that contract;
their later assertion also expected the retired `page_scope` response.

The test now constructs real validated descriptors and a service lock. It checks
both construction schemas and all three statuses, exact tool evidence, the
current paging-free `native_action_query.v1` research response, explicit
`invocation_path_unavailable`, zero validation attempts, incomplete coverage,
rejection of an offset argument and absence of any execution. No production
fallback/default/exception handler was added. No test is deselected, skipped or
xfail. The direct construction result is unchanged.

## Environment Skips And Full Regression

Both previously skipped tests ran:

1. `RealSaveTests.test_real_saves_parse_without_errors`: provisioned the actual
   4.5.2 save below via read-only SCP and set `OGAS_REAL_SAVES`.
2. `CwtoolsRuleServiceTests.test_self_contained_exe_is_preferred`: built the
   existing CwtoolsBridge project as a self-contained win-x64 executable at
   `dist/rules-parser/CwtoolsBridge.exe`, using an experiment-local restore lock.
   No project dependency or production default was changed. This is a local
   test artifact, not a newly certified desktop release binary.

The first full run found an additional environment problem: `scan_saves(extra)`
always includes personal default save folders. It scanned real Pegasus 4.4.2
and Cetus 4.3.7 campaigns, eventually failing `Section not found: colony` on
`autosave_2203.01.01.sav`. These archives predate the 4.5.2 colony contract. The
test process now uses an isolated USERPROFILE and empty OGAS_SAVE_ROOTS, with
the exact 4.5.2 fixture explicitly supplied. No personal saves were removed or
modified; Bridge and assertions are unchanged. This does not claim support for
4.3/4.4 save schemas. One projection equality test also needed to include the
new semantic projection while retaining exact raw-store equality assertions.

Final command (PowerShell; environment changes apply only to the test process):

```powershell
$env:PYTHONPATH='src;.;services/stellaris_native_runtime/tools;modules/galaxy_meeting'
$env:OGAS_REAL_SAVES=(Resolve-Path .runtime-evidence/research-semantics-20261114/real-saves).Path
$env:USERPROFILE=(Resolve-Path .runtime-evidence/research-semantics-20261114/test-home).Path
$env:OGAS_SAVE_ROOTS=''
C:/Python313/python.exe -m pytest src/iag/harness/tests src/iag/platform/tests src/iag/core/tests src/iag/applications/tests src/iag/stellaris/execution/tests src/iag/stellaris/state/tests src/iag/military/tests src/iag/infrastructure/llm/tests tests/rules services/stellaris_native_runtime/tools/test_supervised_gameplay.py --import-mode=importlib -q -o junit_family=legacy --junitxml=.runtime-evidence/research-semantics-20261114/full02.xml
```

Result: **1,573 passed, 281 subtests passed, 0 failures, 0 errors, 0 skipped**, in
86.65 seconds. XML counts all 1,854 tests/subtests. The six restored combinations
and the two formerly skipped tests are enumerated in `summary.json`. The genuine
save test took 2.466 seconds. Focused regression: 137 passed plus 12 subtests.

## Exact Save And Causal Trace

Read-only source:
`/media/nostalgia/data_disk1/experiments/ogas-p2h-20261021/work/supervisor-play-20261104-01/saves/building-effect-77034fd4/autosave_2200.11.08.sav`.
SHA-256 `190d526dd2039435a6533ccce00f7ed032693e7c0c12c129bff0ce971f522d93`
exactly matches the frozen observation's snapshot ID. `audit_save.py` extracts
the original `tech_status`, reparses it using the current parser and asserts
that all three current records, area reserves and completed technologies match
the frozen observation. See `raw-tech-status.txt` and `save-trace.json`.

| Area | Selected technology | Saved queue progress | Separate stored area points |
| --- | --- | --- | --- |
| Physics | tech_administrative_ai | 141.40264 | 0 |
| Society | tech_genome_mapping | field absent | 141.40264 |
| Engineering | tech_engineering_1 | 63.04658 | 112.01606 |

Society has a real technology record and a saved date of 2200.11.08, but no
progress scalar. The parser correctly produced None, not numeric zero. Neither
the date's meaning nor an implicit-zero serialization rule is established by
these read-only records. The observable fact is selected technology plus unknown
progress, not empty slot, zero prior work, recently started, or an ETA. The 31
completed technology records are distinct from the current selection.

The earlier model outcome in
`.runtime-evidence/research-economy-20261114/model-1794662574361600400/outcome.json`
called this an empty society slot and inferred no accumulated work from null
progress/date. It also called `tech_doctrine_fleet_size_1` outside Economy's
mandate. The actual earlier System Prompt already assigned all research,
including military/diplomatic-purpose technology, to Economy. Thus the second
error was model interpretation, not a missing grant or surviving Research route.

`native_domain.register` builds Native research targets with
`expected_current_technology_id=None`. That field is an equality precondition
used by the save-backed research executor; Native selection parameters are area
and target technology. It is not a measurement of an empty current slot. The
old compact presentation included this null guard alongside proposed parameters,
creating avoidable ambiguity. The trace cannot prove that this one field caused
the model's mistake independently of null progress and the saved date.

## Implemented Corrections

- `research_profiles.py`: shared research fact semantics, explicit selection
  state, observed/unknown progress quality and unknown verified start time.
  Only an explicitly empty queue establishes `empty`; missing/unparsed queue
  evidence remains `unknown`. Numeric zero never changes selection state.
- `context.py`, `economic_observation.py`, `economic_evidence.py`: apply the same
  semantics to full/summary/evidence views without mutating stored observations.
  Show the separate research reserve. Compact summary excludes uninterpreted
  date metadata; full state and read tools preserve it for audit. Evidence rows
  no longer call missing queue evidence empty.
- `action_registry.py`: document the existing guard's exact purpose without
  changing its type/default or save-backed validation.
- `native_play.py`, `semantic_presentation.py`: add public parameter meaning,
  omit the unused null guard only from compact Native-domain model parameters,
  identify Economy ownership. Backend offer/handle/target remain unchanged;
  non-null guards and save-backed guards remain visible and enforced.
- Tests cover positive/zero/unknown progress with a selected technology, explicit
  empty vs missing/unparsed queue, preserved reserves/raw state, responsibility
  filtering, both observation presentations, scoped handles and durable targets.
- Root `AGENTS.md` now requires autonomous small-issue resolution and concrete
  problem/impact/cause/options/decision reporting. The unique frontend handoff is
  updated; no separate handoff document or retired agent was introduced.

No new research selector, target whitelist, role route, retry or error-swallowing
branch was added. The existing Economy strategic prompt already correctly owns
all research purposes and was not rewritten to dictate a technology.

## Real DeepSeek Acceptance

Model: DeepSeek Flash, reasoning effort low, existing client, default zero
experts. Full requests/responses/tool results are stored per run. Native data is
recorded evidence, not live validity. The historical Native capture and saved
observation were minutes apart, not atomic. The frozen exact-selector fixture
uses recorded alternatives/positive indices and synthetic definition addresses;
it does not create additional legal offers or talk to a game.

The positive/zero society-progress cases are **explicit controlled observation
overlays**, not newly captured saves. Original physics/engineering already have
positive progress. Original society covers unknown progress plus an existing
technology. All cases retain completed-tech history and the same three recorded
legal society offers. The legal-change case adds an explicit operator request
to test one change, without naming an area or target; it is not evidence that
the model would spontaneously change research under the unchanged strategic goal.

Final semantic implementation, four acceptance cases:

| Case | Model calls | Read invocations | Input / output tokens | Cached / uncached input | Seconds | Result |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Original selected / unknown | 3 | 4 | 29,934 / 2,295 | 25,728 / 4,206 | 22.10 | Explicit wait; correctly selected, unknown progress, Economy ownership |
| Controlled selected / zero | 3 | 4 | 30,388 / 2,314 | 24,192 / 6,196 | 21.10 | Explicit wait; observed zero, occupied slot, no start-date inference |
| Controlled selected / positive | 4 | 5 | 43,683 / 2,831 | 38,528 / 5,155 | 28.15 | Explicit wait; raw progress, no percentage/ETA claim |
| Original + legal-change exercise | 3 | 3 | 29,390 / 1,386 | 23,808 / 5,582 | 15.46 | One valid Economy start_research plan for model-chosen tech_society_1 |

Total: 13 model requests, 142,221 tokens. These are correctness acceptance runs,
not a controlled token-savings A/B. Final outcomes: three structurally valid
no-action responses and one accepted plan; structural validity does not validate
every strategic rationale below. The original two targeted misconceptions did
not recur in these four cases; this is a small-sample observation, not a claim
that all model statements are correct.

The action was queried before planning, checked against the frozen offer, passed
PlanBook, persisted, reopened, claimed by schedule, and passed a **simulation-only
Broker**. Its Economy application ownership was resolved before submission.
Reopening and claiming again returned no duplicate task. No real Post or game
effect is claimed. `simulated-broker.json` explicitly labels this distinction.

Nine total model runs are retained, not only successes. Two intermediate zero
runs still inferred a start date from the saved date. This motivated explicit
unknown start time and exclusion of uninterpreted dates from the compact summary.
An intermediate exact query also exposed the old benchmark's missing frozen
selector wiring; the existing frozen selector helper was attached, without
changing production discovery or fabricating validation. `summary.json` reports
usage/results for every run, including those failures.

Final run identifiers:
- `final-models/original-1794669241001583900`
- `models/observed_zero-1794669100465248200`
- `final-models/observed_positive-1794669252185058300`
- `final-models/legal_change-1794669446225913000`

## Remaining Model Errors, Not Hidden Test Failures

The two requested research misconceptions are addressed, but broad strategic
mechanism accuracy is **not fully passed**:

- The final unknown-progress run says a duplicate selection "could only destroy"
  progress and treats progress loss as a real downside. Loss/preservation was
  explicitly unknown in the input; this is an unsupported mechanism claim.
- The final zero-progress run calls the science budget the binding constraint
  on acceleration. Recorded balances alone do not prove that causal constraint.
- The legal-change objective says no legal physics/engineering change exists
  after bounded queries, although coverage is explicitly incomplete. It should
  say no such offer was established in the searched domain. Its actual selected
  society handle is recorded-valid; the overstatement does not establish global
  illegality or override Native validation.

These are real model-reasoning limitations visible despite accurate facts, not
reasons to force a technology or add a deterministic planner. They do not block
the tested recorded-handle plan, but warrant a separate mechanism/coverage
calibration acceptance before treating model narrative as verified rules. No
additional user decision is required for the completed backend fixes. No amount
of this frozen replay proves live post-switch progress semantics; that needs
separate authorized native evidence, and this task forbids live writes.

## Completion And Scope

- All six failures and both environment skips resolved; complete related suite
  green with no exclusions. No unresolved in-scope code/test failure.
- Protected frontend/Bridge/localization files: 155 hashes checked, zero changes.
- Raw observations, historical model failures and private offers preserved.
  Research/Coordinator removal, HIMA, Runtime bindings, R3 and Native execution
  safety remain covered by full regression.
- Frontend adaptation is not done. Follow
  `docs/integration/FRONTEND_BACKEND_HANDOFF.md` for selection/progress quality
  rendering and Bridge field forwarding.
