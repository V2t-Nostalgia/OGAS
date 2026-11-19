# E2.1: Compact Semantic Evidence Presentation

## Status

Implemented as an opt-in Harness presentation layer. Deterministic regression and
archived-request projection audit passed. **Real model-only acceptance is incomplete:**
the original R730 SSH endpoint was offline before the model launch command could be
issued. There are no new model outcomes, tokenizer measurements, inference latencies,
or decision-quality claims in this delivery.

No game, Qwopus, Native write, production configuration update, commit, or Push was
performed. No temporary inference service was started, so this attempt has no service
to stop. Existing unrelated worktree changes were retained.

## Implementation

- `src/iag/harness/semantic_presentation.py`: one scoped presentation object owns
  evidence references, candidate aliases, wire projection, reference checks and audit
  export. `E<scope>.<ordinal>` and `I<scope>.<ordinal>` are allocated counters, never
  shortened digests. The production scope number comes from the existing SQLite audit
  sequence. Scope binds session, country, role, observation, timeline and world, plus
  the authorized action set.
- `HarnessConfig.compact_semantic_evidence` defaults to `False`. Platform configuration
  passes this explicit option through without changing any saved/default profile.
- `HimaPlanningService` creates the view for each role session; `AgentHarness` supplies
  its existing `HarnessStore`. Store audit insertion now returns its generated ID;
  existing callers can continue ignoring the return value. No new database is added.
- `RoleModelInvoker` projects the complete conversation and tool schemas immediately
  before the completion call, including previous responses, errors, provider blocks,
  capability directory, context and handoff text. Canonical backend messages are not
  overwritten. Candidate aliases are restored before the existing validators and
  read-only handlers; original Native handles and execution contracts remain intact.
- Final plans have a presentation-only `evidence_basis` array. Reference existence,
  supplied scope, quality and applicability are checked before the original plan
  validator. This field is archived and removed before canonical plan validation. A
  definition cannot be cited as an observed effect; unknown/partial facts require
  hypothesis use. Unknown references enter the existing bounded correction path.

## Semantic View

Each candidate retains its order, action, semantic parameters and an exact handle
alias. Identity comes from the definition key/parameters, not Native IsValid diagnostic
text. The dictionary shares metric meanings and definition facts. Definition literals,
conditions, contextual costs, actual effects and job-capacity unknowns stay separate.
Unproven downstream unlocks remain unknown rather than being inferred from incoming
prerequisites.

Clausewitz expressions remain ordered `[key, operator, value-or-children]` trees.
Repeated keys, AND/OR/NOT nesting, conditional branches and exceptions are preserved.
They are not evaluated or paraphrased into a potentially stronger condition.

Economic and research tables retain every row, aligned value, definition, unit,
quality and coverage entry. Values already use their declared units. Raw table bindings
and full reconstructable DecisionFacts stay in the backend. Scope mismatches fail the
projection rather than silently rebinding another observation.

Every outbound request carries one dictionary with the meanings of all references
used in that request, including their dependencies. Repeated pages do not repeat the
full definition/source dictionaries. This is request-level deduplication, not a claim
that stateless model APIs retain meanings without retransmission.

Backend exports retain full source payloads, SHA identities, facts, source paths,
bindings, alias maps and reference-validation records. `resolve`, `reference`, `export`
and `from_export` support both directions and persistence. Same-authority, same-
observation handoffs can rebind a previous scope's reference through the existing
store. Different roles, changed grants or stale observations cannot resolve it.

Model-authored assistant messages, assessments and the existing expert-opinion
handoff sections do not register new fact-shaped objects as backend evidence. Known
references can still resolve to the actual stored evidence. This does not elevate
model prose into verified rules.

## Verification

Final scoped suite:

```text
1022 passed, 272 subtests passed, 2 skipped, 1 deselected, 52.07 seconds
```

The one deselection is the previously documented real-save-discovery environment
test, not a new E2.1 failure. Three pre-existing JUnit `record_property` warnings remain.
Ruff passed for the new module and tests; scoped `git diff --check` passed. Earlier
test-fixture failures and the initial regression XML are retained.

Fourteen focused tests cover reversible facts and original handles, ordered conditions,
scope rejection, request-wide sanitization, protocol-call identity pairing, dictionary
availability on later rounds, reference applicability, unknown facts, persistent
recovery, existing-validator ordering, default-off behavior, non-enriched offers,
cross-role/stale handoffs, complete economic/research tables and model-authored objects.

The final independent projection audit used seven frozen E2 pages and 38 complete
historical E2 requests (planning, correction/history and factual probes):

| Measurement | Result |
| --- | --- |
| Original executable offers | 7; all round-trip exactly |
| Definition facts | 32; full contracts round-trip exactly |
| Candidate order/parameters/pagination/coverage | Unchanged |
| Observed hex digest / UUID leakage in projected requests | 0 |
| Old serialized `messages + tools` characters | 2,964,481 |
| E2.1 serialized `messages + tools` characters | 1,903,241 |
| Aggregate character reduction | 35.80% |

These are **character counts, not Qwen tokenizer counts**. Single empty candidate
pages can grow because the evidence protocol has fixed overhead. The measurement
uses the same historical request stream; it does not predict how many discovery or
correction rounds the new model behavior will need. Existing old E2 outcomes are not
relabeled as E2.1 results.

## Acceptance Blocker

The attempted new experiment (`e21-model-run01`) failed at initial SSH connection to
`100.86.173.72` with WinError 10060. Tailscale reported that original host offline and
three bounded pings timed out. No remote preflight or launch was issued.

An already-known, online host named `nostalgia` at `100.109.85.22` was inspected
read-only. It has neither the original model/experiment directories, the required
Python environment, nor `nvidia-smi`; it was not treated as the original R730 or used
for inference. Its read-only probe results and the initial probe failure are retained.

## Remaining Acceptance Work

Once the actual R730 connection returns, run the six new seed-17 E2.1 samples against
the already completed old E2 cases; do not repeat the old samples. The adapted runner
uses the same frozen state/catalog/native pages, Qwen3.8-27B NVFP4, TP2, 65,536 context,
temperature 0.2, top-p 0.95, max output 2048 and no thinking. Its new option is
`--compact-semantic-evidence`; factual-probe requests use the same projection too.
Use a new exclusive output/deployment directory, not the failed run's directory.

Inspect all new actual requests, reference-validation records and plan rationales.
Compare total tokens, calls and latency separately for planning and factual probes;
score factual recall and unknowns with the corrected research-domain oracle. Audit
the previous failures explicitly: mislabeled candidate identity, invented downstream
unlocks, dropped OR exceptions, progress/ETA confusion and unsupported stop-research
penalties. Expand paired seeds if needed; retain failures. Stop the exact owned
temporary inference service using the existing identity-checked cleanup path.

## Limits and Next Decision

Reference validation proves the cited record and its declared applicability. It is
**not a general semantic-entailment checker for arbitrary natural-language prose**.
Model strategy and causal interpretations remain opinions/hypotheses even when a
nearby reference is valid. The real model test must determine whether this presentation
improves that behavior; it has not yet done so.

Inline-script evaluation, contextual prices, actual staffed output, downstream unlock
graph recovery and Native mechanism discovery are unchanged. No extra model, candidate
ranker or execution system was added. Keep the feature opt-in until the outstanding
model acceptance is complete.

## Evidence Index

All paths below are relative to
`.runtime-evidence/phase2-4.5.2-20261021-01/`:

- `supervised-20261028-01/e21-regression02.xml`
- `supervised-20261028-01/e21-deterministic-audit03/summary.json`
- `supervised-20261028-01/e21-deterministic-audit03/*-*.json` (wire views and full backend maps)
- `supervised-20261028-01/e21-model-run01/protocol.json`
- `supervised-20261028-01/e21-model-run01/transport-failure.json`
- `supervised-20261028-01/e21-host-probe01.json`, `e21-host-probe02.json`
- `executor-20261025-01/e21_audit.py`
- `executor-20261025-01/e2_model_runner.py` (opt-in experiment extension)

The failed attempt's frozen source precedes the final handoff/provenance corrections;
it is not an evaluated source claim. The separate E2.1 source checkpoint captures the
final offline-tested implementation. No server synchronization is claimed while the
server is unavailable.
