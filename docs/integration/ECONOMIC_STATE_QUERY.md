# Summary + Model-Directed State Query

## Configuration and Ownership

`HarnessConfig.economic_observation_mode="summary_query"` retains the complete
all-colony summary and adds two read-only tools through the existing provider and
LazyToolRegistry. `full`, `summary`, and `summary_detail` remain unchanged as
compatibility and experimental baselines. The default is still `full`.

The query universe is one pinned economic observation, not live memory or an
independent database. `EconomicStateQueryProvider` reuses EconomicDetailProvider's
immutable observation, source hash, session/country identity, and Application
grant check. The registry and existing Economy responsibility filter control
discovery and invocation. Other departments and Supreme cannot discover tool
names/schemas or invoke the query. No Native, PlanBook, Scheduler, or Broker
execution semantics are changed.

## Variable Registry

The economic variable registry is built from existing metric definitions and
owned snapshot resource identifiers. It provides definition, type, unit, source,
time basis, scope, permission and derived/observed quality. It is not a second
Command registry. Arbitrary property traversal is not accepted.

Datasets:

- `colonies`: identities, normalized workforce estimates, saved-unit housing and
  amenities, stability/crime, queue depth, separately selectable resource
  production/upkeep/profit variables, and original structured queue/job/zone/
  district evidence when requested.
- `empire_resources`: one resource per row, empire stockpile and extracted
  current-month budget balance. These are not sums of colony profits.

Resource variables are named, for example, `resource_production.minerals`.
They identify one registered metric and currency, not an unrestricted JSON path.
Research slots remain in the existing summary. This version does not expose a
research-history query, a technology recommender, or other departments' state.

`economy_governance__describe_economic_variables` accepts `dataset`, optional
case-insensitive name/definition `search`, and a row `window`. Definitions are
returned on demand with a continuation offset; the full registry is not inserted
into every prompt. Common variable names and the query grammar are described in
the authorized query tool schema.

## Deterministic Query Contract

`economy_governance__query_economic_state` requires the exact `snapshot_id` and a
`queries` array (1-4 queries). Each query has:

- `dataset`: colonies or empire_resources.
- `select`: up to 16 registered variables. Default identity columns only.
- `where`: up to eight AND predicates using eq/ne/gt/ge/lt/le/in/is_known/
  is_unknown. Literal operands must match the variable type. `other_field`
  compares compatible scalar variables with the same unit.
- `order_by`: up to four scalar row keys and asc/desc direction; unknowns always
  sort last, with stable source-order ties.
- `aggregate`: up to eight sum/mean/min/max/count_known operations.
- `group_by`: up to four scalar keys for aggregate queries. Use this instead of
  `select` with aggregate. Aggregate ordering is not supported; a separate row
  query can be included in the same batch.
- `window`: result-row `offset` and `limit` (1-100, default 30). This is NOT a
  historical time window. No unsupported history is synthesized.

Example shape, not an instruction to select these objects or metrics:

```json
{
  "snapshot_id": "<the current observation ID>",
  "queries": [
    {
      "dataset": "colonies",
      "select": ["planet_id", "name", "unemployed_pops", "resource_production.minerals"],
      "where": [{"field": "unemployed_pops", "op": "gt", "value": 0}],
      "order_by": [{"field": "unemployed_pops", "direction": "desc"}],
      "window": {"offset": 0, "limit": 10}
    },
    {
      "dataset": "colonies",
      "aggregate": [{"field": "resource_production.minerals", "op": "sum"}]
    }
  ]
}
```

Predicates run before selected payloads are materialized. Aggregates include ALL
matching source rows before the result window, never just a displayed prefix.
Each referenced cell is extracted at most once per pinned provider and reused
across batch queries and repeated reads. There is no dependency on another
snapshot or live mutable state. Selected results use column names once and row
arrays, with shared definitions and original row-source paths.

## Unknowns, Coverage and Evidence

Unknown numeric values are null, not zero; predicates with unknown operands do
not match and are counted separately. `is_unknown` explicitly selects such rows.
Negative values remain valid. Incomplete source collections and excluded foreign
records are reported. `source_complete` describes the collection;
`selection_complete` additionally accounts for unknown predicate outcomes.

Aggregates report known/unknown counts and completeness. If missing values or
selection/source incompleteness prevent an exact total, `value` is null while
`known_value` explicitly describes the observed subset. `count_known` counts only
observed values. Empty means/minima/maxima are null, not zero. Different resource
currencies cannot be summed or averaged together; filter to one currency or group
by resource. These calculations do not establish game-rule effects or legality.

Every result includes snapshot/date/country, economic-source SHA-256, source
errors, selected-variable definitions and coverage (observed/matched/returned
counts, unknown-predicate rows, total results, offset and next_offset). A limited
window is not described as complete coverage. Actual query results enter the
existing completed-read evidence handoff to authorized experts and the finalizing department. Full original
observations stay in the existing persistence path.

## Scope and Limits

This is a typed, bounded query algebra, not SQL or a sandbox language. There is
no eval, arbitrary join, write, cross-department lookup or hidden action choice.
Models choose variables, objects, predicates and aggregates. Defaults do not
select a preferred colony. Standardized metrics reuse P0/P1 source semantics;
unproven saved-unit conversions, queued payment status and building/technology
effects remain unknown.

The implementation scans the pinned collection to evaluate predicates; it does
not claim sublinear database execution or incremental live-state indexing.
Projection and cell reuse avoid unnecessary structured-field materialization.
Existing total tool-output limits still apply. Large requested structures may
cost more than scalar queries. Model-only comparisons and remaining decision
errors are documented separately; no production-default change is implied.
