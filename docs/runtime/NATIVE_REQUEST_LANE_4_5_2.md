# Native Request Lane, Stellaris 4.5.2

This implements the first scheduling stage of OGAS-018, amending OGAS-016 and
sharing lifecycle instrumentation with OGAS-017. It does not replace the Broker,
capability registry, native construction, or authorization policy.

## Scheduling Contract

The Linux Runtime uses a bounded FIFO of 64 outstanding tickets, including the
active ticket. Every ticket retains its immutable generation, full validated
wire fingerprint, phase, response, and waiter. Only `CGameIdler::Idle` takes work.
The initial drain budget is 8 ms measured with a monotonic clock. It is a soft
budget: an individual native call cannot be preempted. An over-budget call ends
the drain; it does not authorize an unsafe interruption of native code.

Read, validation and typed-construction requests can share an Idle entry. A Post,
compiled Action, or session mutation ends that drain. Compiled Actions additionally
retain the posted phase through their existing post-update observation. Recovered
Posts retain their existing Broker/operator observation lock and serial control
path. This change introduces no batch Post API and no direct Execute call.

There are at most 16 socket workers. Read/validation clients advertise and use at
most eight simultaneous requests. The Windows implementation is not silently
declared equivalent: its catalog continues to advertise capacity one and no
multi-request drain. Old Runtime catalogs default to the same serial behavior.

## Identity and Timeout

- Equal request ID and full wire payload join the same ticket. Different payloads
  with the same retained ID conflict.
- A queued timeout can cancel a request only while holding the same mutex as the
  game-thread dequeue. Its terminal response explicitly says `not_started`.
- A timeout after native entry does not cancel native execution or imply failure.
  The ticket can complete later. No automatic resend or new request ID is created.
- Effect, approval, body-research and control tickets are retained for the process
  lifetime, up to the existing 4,096-request admission ceiling. They are not evicted
  by read traffic. Completed read responses have a separate 256-entry/16 MiB bound.
- Lifecycle diagnostics are bounded and are not an idempotency ledger. Missing
  diagnostic history means unknown, not evidence that a request never ran.

The off-game-thread diagnostics are:

```text
IAG1 <id> inspect_runtime_lane 0 <after_idle_sequence> <limit>
IAG1 <id> inspect_request_lifecycle 0 <target_request_id>
IAG1 <id> inspect_request_result 0 <target_request_id>
```

Fields are tab-separated. The first endpoint accepts at most 4,096 samples and
reports history loss, pending depth and configured bounds. The second reports
enqueue/dequeue/native-enter/native-return/response-ready/response-written times
where observed. The third reads a cached response without submitting or executing
anything. It is a diagnostic endpoint, not a new production reconciliation API.
Large cached responses can exceed the ordinary Python client's 64 KiB response
limit after hex encoding; a budgeted production retrieval contract remains work.

## Consumers

`NativeRuntimeClient.validate_constraint_candidates` preflights the complete
bounded page before sending anything. Results preserve input order and request
identity, including per-request exceptions. All admitted requests in a wave are
joined before returning. An uncertain wave prevents later waves from starting.
`NativeValidationNotStarted` distinguishes proven client-side non-admission from
unknown native completion. It is neither an IsValid result nor a gameplay failure.

`PhaseTwoCapabilityProvider.prepare_many` binds parameters and checks relationships
sequentially in an owned frozen window, then pipelines only native validation.
`NativePlayService.available_instances` uses that path only when advertised by the
mapped Runtime. A Watch type likewise validates its current candidate set as a
page. These consumers retain individual native responses and parameter provenance.
They bind the frozen decision date/world/SDK, not historical example references.
Requests may occupy different Idle entries when the budget or arrival timing
requires it; no claim of one physical Idle sequence for every page is made.

Broker execution still refreshes and validates immediately before Post. Neither
offer creation nor a batched IsValid result is an execution receipt or an effect.

One Broker capability query reuses one manifest snapshot across registry overlays,
backend support checks, and tool descriptions. Previously, each tool rebuilt the
whole manifest from the shared ledger, making description costs quadratic in the
registered catalog size. This snapshot lives only within that query: subsequent
queries observe removals, quarantine, and availability changes, while execution
continues to use fresh invocation checks. It caches no current IsValid result.

## Verification Boundaries

Native tests cover FIFO order, duplicate waiters, conflicting payloads, capacity,
queued cancellation, non-cancellation after entry, posted barriers, stale
generations, and read eviction that cannot remove retained effect identities.
Python tests cover bounded concurrency, old-catalog fallback, complete preflight,
partial executor admission, individual evidence closure, and no batch Post.

Live comparison uses the same SHA-bound native save in separate owned processes,
with identical Python source and private SQLite backup copies. It measures RPC
waves, first-page latency, and all 351 logical Watches without Post or Step. The
acquisition comparison is a separate normal continuation, not a same-world control.
Use the English OGAS-016 stage delivery for actual measurements and qualifications.

The D2 semantic output modes, per-profile allocation ceilings, production read-only
authorization, running-world object reads, and additional qualified object profiles
are not implemented by this scheduling change. Existing query profiles and their
authorization/batch bounds remain unchanged. Their correction follows OGAS-018
item 3; a faster queue is not acceptance of the full D2 consumer contract.
