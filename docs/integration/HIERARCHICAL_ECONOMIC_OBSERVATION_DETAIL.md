# Complete Colony Summary and On-Demand Evidence

## Scope

This extends the P0/P1 prototype; the original prototype report and experiments
remain historical records. No Native writer, candidate ranking, research
recommender, execution authorization, or gameplay configuration is changed.

`HarnessConfig.economic_observation_mode` supports:

| Mode | Default economic context | Economic detail tool |
| --- | --- | --- |
| `full` | Existing full role-filtered observation | No |
| `summary` | All-colony compact projection | No |
| `summary_detail` | Same compact projection | Yes, subject to Application and role authority |

The compatibility default remains `full`. This work does not deploy a production
mode change. Existing complete WorldSnapshot observations and HarnessStore
baseline/latest observations remain intact.

## Summary Selection

`economic_observation.py` emits `economic_summary.v2`. Every recorded colony is
included, including normal colonies, without a top-N selection. Each row contains
identity, stability, crime, available housing and amenities, estimated unemployed
population, estimated free workforce capacity, resource profit, and a queue head
with depth and recorded progress. Shared definitions avoid repeating metric
contracts in every row. Positive housing capacity, idle workforce, and an empty
queue are descriptive development signals, not instructions or buildability tests.

Country stockpiles and extracted monthly budget balances retain their distinct
scope. Baseline endpoint comparisons retain the P0/P1 exact 30-day/360-day rules;
no new time series or interpolation is introduced. Existing anomaly and queue
indices remain available. Current research slots remain compact; complete research
history, job records, zones, districts, and production/upkeep breakdowns are not
injected by default.

The selection addresses the previous prototype's omission of ordinary development
opportunities and queue identity. It is not a claim that these fields are minimal
for every empire size or that all economic facts fit in a summary.

## Metric Semantics

`economic_detail.DEFINITIONS` supplies metric definition, unit, source path, colony
scope, and snapshot-date time basis to both projection and detail responses.

- Unemployment and free workforce estimates use the existing extraction scale of
  100 raw workforce units per estimated population/job-capacity unit.
- Housing, amenities, and recorded population retain explicitly named saved
  units where a further conversion has not been established. They are not silently
  relabelled as population or percentage.
- Colony profit, production, and upkeep are resource quantities in the saved
  monthly accounting view, not empire budget or stockpile change.
- Construction resources are recorded item metadata. Remaining payment and
  future upkeep are not inferred. Queue progress uses saved construction work
  units, not an independently established ETA.
- Absent/nonfinite numeric fields remain unknown, not zero. Derived estimates
  are marked derived. Source errors remain attached to detail evidence.

## Read-Only Query

`economy_governance__inspect_economic_observation` accepts the current
`snapshot_id`, an integer `planet_id`, and 1-8 unique documented field names.
Available fields are stability, crime, free_housing, free_amenities,
unemployed_pops, population_raw, free_jobs, resource_profit,
resource_production, resource_upkeep, construction, active_jobs, zones, and
districts. The model chooses both the planet and fields.

Example shape (identifiers must come from the actual observation):

```json
{
  "snapshot_id": "<current snapshot ID>",
  "planet_id": 7,
  "fields": ["resource_production", "resource_upkeep", "construction"]
}
```

`EconomicDetailProvider` decorates the existing tool provider for one immutable
observation. It requires an existing economy_governance Application grant,
matching session/country, and a snapshot identity. Existing LazyToolRegistry role
filters then determine visibility and invocation. Military, Diplomacy, Supreme,
and the legacy Research role cannot discover or invoke this economy-only tool.
Unrelated tools continue through the existing provider.

The response includes snapshot/date/country/planet, an economic-source SHA-256,
per-metric original JSON paths and quality, and the selected original data.
Snapshot mismatch, ambiguous/absent planet, conflicting owner, and invalid fields
fail closed. Reads neither refresh the game nor claim Native legality.

The existing ModelToolSession preloads this authorized observation tool and
retains its actual result as completed read evidence for the existing planning
handoff. It does not rely on a model's paraphrase as the sole evidence. The
PlanBook -> Scheduler -> Broker chain remains unchanged; this tool cannot submit
an action or manufacture an executable handle.

## Validation and Limits

Offline regression covers pinned data, original preservation, exact snapshot
queries, field validation, authority and role isolation, all-colony summary,
queue identity, and actual planner mode wiring. Full/summary/detail model-only
results are reported separately in the experiment report.

Detailed structured fields can be large. The existing tool-output limits still
apply; selecting many fields can cost more than Full. Detail only exposes facts
already captured in the observation: it cannot answer missing market prices,
unrecorded payment status, or unobserved building effects. Native candidate
queries and current execution-time validation remain separate requirements.

The new query is colony/metric-oriented. It is not a general raw-state escape
hatch, an empire-history browser, or a mechanism for exposing other departments.
