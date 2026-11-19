# Hierarchical Economic Observation: P0/P1 Prototype

## Scope and configuration

Set `HarnessConfig.economic_observation_mode` to `summary` to project economic
and research observations at context assembly. `full` retains the existing
behavior and remains the compatibility default; no production configuration is
changed by this prototype. The setting reaches leader, department, expert and
coordinator context assembly. All projections run AFTER responsibility filtering.

No detailed-query endpoint, recommendation model, candidate ordering, Native
write, gameplay session or production deployment is included.

## Metric contract

`economic_observation.CONTRACT` is the versioned, model-visible contract.

- Country stockpile is an observed quantity. Its endpoint delta is not gross
  income, expenditure or an attribution of changes to any action.
- Country monthly balance is the extracted `budget.current_month.balance`
  aggregation, not independently measured realized cash flow for a whole month.
- Colony resource profit is scoped to that colony, not empire balance. No
  unproven sum or residual-upkeep inference is made.
- Queue resource metadata is not an outstanding bill. Payment status, remaining
  cost and future upkeep are unknown in this projection. It must not be deducted
  again from current inventory.
- Research progress remains raw. No percentage, ETA or Native legality is inferred.
- Numeric nonfinite, boolean, absent and null values do not become observed zero.
- Trends compare the retained baseline with the current observation. Exactly 30
  days qualifies as MoM and exactly 360 as YoY using the existing GameDate calendar.
  Other positive intervals are explicitly observation-interval comparisons.
  Missing, invalidated, same-date and reversed comparisons have unknown deltas.
  Percentage change requires a positive baseline and nonnegative current value;
  absolute change remains available for comparable negative values.

## Projection and evidence

The summary contains country stockpile/budget metrics, negative budget signals,
all detected anomalous colonies, pending queue counts, and current research slots.
No complete technology history, planet zones, job lists or candidate lists are
injected. Thresholds for stability below 50 and crime above 30 are labelled
heuristics, not game rules. Negative free housing/amenities, positive unemployment
and negative colony resource profits are preserved. All planets are scanned;
there is no top-N anomaly truncation. Missing fields and count discrepancies are
reported, so an empty anomaly list is not proof of complete health coverage.

Values refer to original JSON paths and the enclosing observation snapshot ID.
Projection does not mutate the input, WorldSnapshot cache, stored baseline or
stored latest observation. Existing persistence remains authoritative; no new
database or duplicate snapshot system is introduced. Raw economic/research
deltas (including container deltas) are omitted from summary contexts to avoid
reintroducing full histories/details. Existing model-authored historical prose is
not rewritten or erased. It remains subject to existing evidence precedence.

## Limitations and subsequent A/B acceptance

P1 compares existing baseline endpoints, not a newly built calendar time series.
It therefore cannot supply both monthly and yearly history when those observations
are unavailable. Baseline rebasing may remove a comparison from the projection;
the result explicitly says insufficient evidence. This is not trend interpolation.
Anomaly coverage means the documented signals, not every possible game problem.
Many anomalies can still produce a large summary; fidelity takes precedence over
a hard output cap. Detailed costs and prices remain unavailable in this prototype.

Offline regression covers semantics, missing/nonfinite values, interval labels,
negative bases, invalidation, full-mode compatibility, stored originals, role
isolation and anomalies beyond a small display prefix.

Next model-only A/B: same frozen real snapshots, authorized catalog, fixed query
evidence, model settings and correction policy; only full/summary mode differs.
Use multiple seeds and alternating AB/BA order. Include healthy/deficit economies,
negative colony profit with positive empire balance, already-queued buildings,
missing prices, zero crossings, partial observations and research-history growth.
Measure total input/output tokens across ALL rounds, query/model calls, P50/P95
latency, projection CPU/size, accepted-plan rate and independently judged factual
and decision errors. Require no role disclosure, no dropped defined anomaly and
no invented affordability/legality; token savings alone do not establish success.
No A/B inference or gameplay validation has been run for this prototype.
