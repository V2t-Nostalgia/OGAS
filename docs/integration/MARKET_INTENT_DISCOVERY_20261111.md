# Exact-Intent Immediate Market Discovery

Date: 2026-11-11. Scope: local implementation, deterministic regression, and real DeepSeek model-only replay. No game started, Native call, real trade, deployment, or production configuration change was performed in this work. Existing unrelated dirty-worktree changes were retained. No commit or Push was made.

## Result

The model-facing interface is now:

```text
inspect_market_trade(direction="buy", resource="minerals", lots=3)
```

It validates one exact intent through the existing Provider and Native IsValid, returning one current offer or a classified failure. It has no offset, continuation, result-limit, resource-grid enumeration, or model-driven paging. A valid offer uses the existing PlanBook -> Scheduler -> Broker path. Semantic market plans also compile by exact intent rather than searching four generic candidate pages.

The real model-only comparison reduced aggregate tokens from 124,020 to 88,070 (-28.99%) across three paired scenarios. Both arms produced two valid exact-offer purchase plans and one justified rejection/empty plan. This is not live trade execution evidence or a general decision-quality benchmark.

## Native Quantity Evidence

The implementation is pinned to Stellaris 4.5.2 ELF build `121ecb516cbc5f1d39917fbcc36620534384e2c2`.

Existing artifact `.runtime-evidence/native-command-producers-4.5.2-20261020-01/pass-02/functions.json` records `CMarket::CalcResourceTradeAmount const(STradeData const&, int)` at RVA `0x1d4c890`:

```asm
mov rcx, [rsi+8]          ; STradeData resource pointer
movsxd rax, edx           ; signed integer multiplier (lots)
imul rax, [rcx+0x158]     ; effective resource fixed-point market unit
ret
```

The exact signature is `488b4e084863c2480faf8158010000c3`. The recovered fixed-point scale is 100000. The new read-only accessor checks this signature and reads the current resource database, not a second resource-to-lot table. It checks positive units, signed-integer input, multiplication overflow, resource identity stability, and the existing signature-checked market currency getter. Decimal strings preserve exact quantities, including fractional Mod-defined units.

Captured definitions in `.runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/construction-definitions-units-20261110/common/strategic_resources/00_strategic_resources.txt` show these examples:

| Resource | Units per lot in captured definitions |
| --- | ---: |
| minerals / food / energy | 100 |
| alloys | 25 |
| consumer_goods | 50 |
| volatile_motes / exotic_gases / rare_crystals | 10 |

These examples are not hardcoded production rules or proof of a future world's effective values. The current native definition, including effective Mod overrides, supplies the unit. The current currency must not be assumed to be energy; the historical replay uses `trade`.

`CMarket::CanBuyResource` at RVA `0x1d4c8a0` uses the resource-validity predicate, the same multiplier arithmetic, `CalcResourcePriceForAmount`, and current country currency resources. The inspected path has no UI button-size whitelist. Positive signed-32-bit input is therefore the recovered input domain, not a declaration that every such transaction is legal. Native IsValid still decides affordability and other current rules. Existing sell execution evidence also calls the amount function; no new live sell experiment was run.

`CMonthlyTradeView::InitAmount` at RVA `0x2f99670` additionally uses `MARKET_MONTHLY_TRADE_FRACTION` and belongs to the separate editable monthly amount/price/order-ID mechanism. See `docs/runtime/NATIVE_COMMAND_PRODUCER_DISCOVERY_4_5_2.md` section 4.1 and `docs/runtime/SDK_MONTHLY_TRADE_IDENTITY_4_5_2.md`. This change does not create or edit monthly orders, interpret lots as order amounts, or treat resource amount as price. Total price and fee remain explicitly unknown without a current native quote.

## Root Causes and Changes

The generic discovery path enumerated resources and recovered Producer literal samples, then returned bounded pages. Separately, semantic plan compilation searched at most four pages for matching parameters. Execution-time parameter witnesses could also mistake sampled multiplier literals for the complete legal scalar domain. Merely removing a model-side offset would not fix these latter failures.

Modified production files:

| File under `src/iag/` | Change |
| --- | --- |
| `stellaris/execution/market_intent.py` (new) | Exact build/ABI contract, resource-specific quantity arithmetic, scoped explicit-input witness |
| `stellaris/execution/native_world.py` | Signature-checked current resource unit read and definition stability checks |
| `stellaris/execution/capability_provider.py` | Market-specific exact multiplier witness at preparation and pre-execution validation; other domains stay unchanged |
| `stellaris/execution/native_play.py` | Serialized exact-intent query; reuse existing offer persistence via extracted `_record_offer` |
| `applications/native_tools.py` | Authorized buy/sell schema; remove market actions from generic instance-query enum and reject old market query route |
| `harness/native.py` | Application/Harness routing and exact semantic-plan compilation |
| `harness/tools.py` | Correct catalog query source; preserve market terms in handoffs; remove generic paging advice from exact market results |
| `harness/semantic_presentation.py` | Recognize exact market results and use existing scoped short instance references |

Added tests: `src/iag/stellaris/execution/tests/test_market_intent.py`.
Added reproduction tool: `services/stellaris_native_runtime/tools/market_intent_replay.py`.

Only the proven market integer multiplier receives a singleton explicit-input domain. Resource membership, actor, trade direction, relations, resolved recipe, build, and field mappings are still checked by the existing candidate witness machinery. This does not promote Producer sample lists to general authorization or relax unrelated contracts.

Application grants/risk are checked before reading memory. A query performs at most one requested-trade validation, not a broader search. The response states `coverage=exact_requested_trade_only`. Native false is `rule_not_satisfied`, with the existing native reason. Unavailable parameter evidence and resolver failures are distinguished from native rejection. State changes during a query prevent issuance of an offer. No missing evidence is labelled illegal.

The full offer and validation stay backend-side. Existing SemanticPresentation converts its identity into a scoped `I...` reference and restores it before plan validation. Export/import tests reject other sessions, countries, roles, and snapshots. Broker rechecks the current parameters and native legality before dispatch; idempotency and unknown-outcome recovery are unchanged. Generic pagination remains available for unrelated command families and internal research, but market actions cannot use that model route.

## Deterministic Verification

Final selected regression artifact: `.runtime-evidence/market-intent-20261111-final-regression.xml`.

- 229 JUnit test cases, zero failures/errors, 13.738 seconds. This count includes subtest cases; it is not a repository-wide test claim.
- 23 focused market cases cover different resource units, fractional Mod units, integer/overflow rejection, signature/definition changes, explicit 37-lot input outside a Producer sample of 1, native rejection versus missing evidence, grants, old-route denial, exact semantic compilation, sell-direction witness, stale frames, scoped aliases, and department handoff.
- Shared regressions cover NativePlay, candidates/capabilities, Broker, Harness Native Adapter, responsibility catalog, tool loop, semantic presentation, action recovery, planning protocol, and Platform native ports.
- Ruff undefined/unused-name checks pass for all changed Python files. Full Ruff checks pass for the three newly added Python files. Scoped `git diff --check` passes. Existing unrelated style issues were not rewritten.

Earlier fixture failures and completed intermediate XML files remain in `.runtime-evidence/market-intent-20261111-*.xml`. The first fixture attempt had incomplete test-only probe bindings, followed by a missing RecipeEvidence fixture; these were not runtime failures or hidden as successes. The final wire audit initially used invalid PowerShell pipeline syntax; the corrected read-only audit completed successfully.

## Real Model-Only Comparison

Artifacts: `.runtime-evidence/market-intent-20261111-model02/` contains immutable fixture, protocol, source manifest, complete requests/responses, tool events, semantic mappings, isolated PlanBook databases and results. Both arms use the same historical observation and Native results from `manual-review-evidence-20261104.tar.gz`, entries `manual-0018-observation.json`, `manual-0019-query.json`, and `manual-0020-query.json`.

- Model: `deepseek-flash`, `reasoning_effort=low`, top_p 0.95, max output 16384, retries 0.
- A: pre-change paged market interface with functioning cursor presentation, current planner and recovery.
- B: exact-intent selection of the same immutable recorded offers through the new Harness interface.
- Same economy role, authorized market-buy capability, snapshot and one-lot intent within each pair. Order AB / BA / AB. One sample per arm per scenario, no explicit API seed.
- This deliberately isolates acquisition friction, not autonomous strategic choice. Both arms were asked to investigate the same purchase and propose it only with a positive offer.
- Raw resource-unit memory was absent from the historical archive. The replay therefore reports quantity and price as unknown rather than inventing new native observations. The new production unit reader is covered by deterministic tests, not by a new live process experiment.
- No Runtime client, process reader, SSH connection, game operation, or Native validation call is created by the replay. Historical native-positive results are historical evidence only.

| Scenario | Arm | Input | Output | Total | Cached input* | Requests | Candidate queries | All tools | Seconds |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| minerals, 1 lot | A | 46,133 | 801 | 46,934 | 43,520 | 3 | 2 | 3 | 11.20 |
| minerals, 1 lot | B | 28,583 | 795 | 29,378 | 27,904 | 2 | 1 | 2 | 9.07 |
| alloys, 1 lot | A | 29,474 | 718 | 30,192 | 28,160 | 2 | 1 | 2 | 8.37 |
| alloys, 1 lot | B | 28,583 | 878 | 29,461 | 27,904 | 2 | 1 | 2 | 9.53 |
| unity, rejected | A | 46,175 | 719 | 46,894 | 43,520 | 3 | 2 | 3 | 11.01 |
| unity, rejected | B | 28,552 | 679 | 29,231 | 27,904 | 2 | 1 | 2 | 9.23 |
| Total | A | 121,782 | 2,238 | 124,020 | 115,200 | 8 | 5 | 8 | 30.58 |
| Total | B | 85,718 | 2,352 | 88,070 | 83,712 | 6 | 3 | 6 | 27.83 |

*Cached input is a subset of input tokens, not additional tokens. Warm-cache and network effects make these timings unsuitable for throughput or billing claims. Alloys was already on the first legacy page and is slower in B despite slightly fewer tokens. Aggregate total reduction is 28.99%; minerals alone is 37.41%. Output tokens increased in aggregate. No universal percentage reduction is claimed.

All six plans passed the replay validator: each arm selected the exact recorded minerals/alloys handle; each refused unity based on `RESOURCE_TRADEABLE`. B made one candidate query in each case. All three B market results have zero offset/next_offset/continuation/page_scope properties. All 14 actual model request JSON files contain zero 32-or-more-character hex identifiers. Raw identities in restored plans/backend records are intentionally retained.

### Failure-Driven Repair

The first real replay, `.runtime-evidence/market-intent-20261111-model01/`, is retained. It exposed a genuine integration omission: semantic presentation recognized paged candidate results but not `market_intent.v1`, masking the valid instance handle; generic tool handling also appended irrelevant pagination guidance. These failures prevented a usable proposal despite positive evidence. Both paths and handoff preservation were repaired and regression-tested before model02.

The first replay validator also incorrectly treated an otherwise valid empty wait plan as a nonempty StructuredPlan. This test-harness defect was corrected without changing production plan semantics. Model01 is not combined with model02 for paired cost comparisons.

### Decision Quality and Remaining Limits

- Both arms retain exact-offer planning and the explicit native rejection; no new observed live dispatch or effect is claimed.
- B's minerals narrative incorrectly concludes that one lot cannot cover a 400-mineral building while also acknowledging that the fixture does not contain the unit size. This remains an unsupported model inference, even though its action is valid. The production quantity response removes that missing input; this replay cannot prove the model will always use it correctly.
- Price, fee and future price movement remain unknown without a native quote. Native affordability validation is not an exact price quote. This change must not present definition prices as final debits.
- Only buy scenarios were compared with the real model. Sell and wider multiplier domains have deterministic contract tests, not new live or model evidence across every resource.
- Runtime signatures are exact-build-bound. Unsupported builds fail closed. Historical resource definitions are not substituted when current native units are unavailable.
- The small fixed-intent replay demonstrates fewer discovery round trips, not full-game economic benefit, statistical superiority, or complete elimination of model reasoning errors.

## Reproduction

Use the repository's normal test environment and `PYTHONPATH=src;services/stellaris_native_runtime/tools` on Windows. Run the focused test file and the shared regression modules listed above with `--import-mode=importlib`.

For a new paid, model-only replay, use a fresh output directory and an authorized credential file; never include its contents in evidence:

```powershell
python services/stellaris_native_runtime/tools/market_intent_replay.py `
  --archive .runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/manual-review-evidence-20261104.tar.gz `
  --key-file <private-key-file> --output <new-evidence-directory>
```

The experiment manifest pins the code used for model02. Subsequent changes to the replay script were import formatting and explicit closure binding, not another model run. All model requests finished; no local temporary inference service was launched. This report does not assert the state of unrelated pre-existing server processes.
