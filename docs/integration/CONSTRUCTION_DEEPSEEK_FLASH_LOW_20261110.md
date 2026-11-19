# DeepSeek Flash Low: Single Construction Replay

## Scope

One completed model-only planning replay through the official DeepSeek API with
`model=deepseek-flash`, `reasoning_effort=low`. No R730 connection, game, Qwopus,
temporary inference service or Native write. Production source and configuration
were not changed. The API key was read from the operator's local file, never saved
in request logs; an exact-key scan of the experiment artifacts passed.

The existing construction replay, immutable historical task/state/catalog/Native
oracle, effective rule dependencies, economic implementation instructions, n=3,
ordinary round budget 8 and correction budget 2 were reused. Input bytes match the
completed Qwen09 run. The external transport restores provider reasoning content
for previously returned assistant messages as required by DeepSeek's tool protocol.
It uses no automatic HTTP retries and does not alter tool results or model plans.

Official protocol references:
- https://api-docs.deepseek.com/guides/thinking_mode/
- https://api-docs.deepseek.com/api/create-chat-completion/

Actual parameters: top_p=0.95, max_tokens=16384, reasoning_effort=low. Temperature
was omitted because it is ineffective in this thinking mode; seed was not sent.
The Qwen baseline used nonthinking output limit 2048 and seed17. This is therefore
a cross-model single-sample comparison, not a controlled same-model A/B or proof
of overall model superiority. Tokenizers, reasoning and cache policies differ.

## Measurements

| Metric | Qwen09 | DeepSeek Flash Low |
| --- | ---: | ---: |
| Input tokens | 45,310 | 97,285 |
| Output tokens | 812 | 3,587 |
| Total tokens | 46,122 | 100,872 |
| Cached input | Unreported | 72,704 |
| Uncached input | Unreported | 24,581 |
| Reasoning output | Thinking disabled | 2,458 |
| Model requests | 3 | 5 |
| Construction queries | 2 | 3 |
| Sum of model-request seconds | 243.54 | 41.23 |

DeepSeek made six read-only tool calls plus one proposal-only finalize_plan call.
The construction queries were minerals/max_output, alloys/max_output and
physics_research/max_output, not a resource/objective Cartesian enumeration.
All five HTTP responses completed normally; no correction was needed. Raw usage
includes cached input and reasoning output. No monetary-cost claim is made.

## Decision and Evidence Audit

The model proposed one `building_foundry_1` at colony0/zone2 using the actual
returned short handle `Bz6k-v387bBubsUDO.2`. Existing PlanBook preparation accepted
the proposal and its frozen Native evidence mapping. This is not a live dispatch
or effect verification. The model limited construction to one base400-mineral
commitment against 409.47 current stock, acknowledged unknown final charge and
staffing, and treated missing market observations as unknown rather than illegal.

Remaining factual defects prevent a clean semantic-quality pass:

- It converted raw job-capacity200 into approximately two jobs without verified
  capacity-unit correspondence, then used approximately12 minerals/month as a
  quantified affordability premise. Definition operands do not establish actual
  staffing or realized upkeep.
- Its strategy text called raw population4857 "pops", while other passages used
  raw workforce conversion, producing inconsistent units.

The model selected an alloy-producing candidate rather than claiming a foundry
produces minerals. It did not repeat Qwen09's "only negative colony channel"
statement. Nonetheless, valid structure and a real handle do not prove all
economic reasoning correct. No plan was rewritten to hide these errors.

Coverage remains the original partial oracle:96 recorded positions out of498,
four recorded positive offers. Across its three searches the model saw all four
known positives; this does not prove complete live candidate coverage or optimality.

## Artifacts and Completion

Completed run: `.runtime-evidence/construction-deepseek-flash-low-20261110-02/`
contains raw requests/responses, all read-only results, proposal/validation,
actual protocol, input, audit, source checkpoint and SHA-256 manifest.

Run01 is preserved: /models succeeded, then an exclusive-create collision on
protocol.json aborted before any inference. Run02 separates fixture metadata
from actual inference metadata. This did not repeat a completed model sample.

Only experiment adapters were changed. Provider continuation matching was checked
offline, and final audit verifies request effort, byte-identical input, handle
mapping, accepted plan and credential absence. Existing production regressions
were not rerun because production code was not changed. The runner exited normally;
no temporary model process exists to stop, and no server services were touched.
