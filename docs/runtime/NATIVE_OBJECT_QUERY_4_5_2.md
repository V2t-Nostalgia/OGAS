# Native Object Query Qualification (OGAS-016 D2 / OGAS-017)

This is a staged migration, not completion of the native domain service or
Agent current-state acceptance. The existing Runtime request lane now supports
qualified read-only object queries on the game thread. No new Broker, Registry,
execution queue, or Command admission rule is introduced.

## Exact Scope

- Linux Stellaris 4.5.2 Build ID `121ecb516cbc5f1d39917fbcc36620534384e2c2`.
- ELF SHA256 `1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b`.
- SDK fingerprint `6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4`.
- Qualified object types: `CFleet`, `CPlanet`, `CColony`, `CCountry`.
- Operations: full-generation reference resolution, the qualified Fleet
  controller/owner and Planet controller getters, and native `WriteMembers`.
- Single-object catalog revision 19; bounded batch revision 20. Older mapped
  runtimes do not advertise the new operations. Windows builds compile and run
  the portable tests but do not advertise the Linux-qualified profiles.

The selector accepts a typed reference and an operation, never a pointer or
caller-selected RVA. The compiled profile binds exact native instruction
prefixes, primary vtables and the SDK typed database. The native request checks
the research grant, single-player controller, SDK, world, instance and paused
date before and after the read. A stale generation is rejected, not masked to
an index. A batch runs in one existing game-thread dispatch and returns no
partial result if any member fails. Reads never authorize later Command use.

`WriteMembers` uses the existing native CBlob / CMemoryFile / CBinWriter
lifecycle. Each result carries the complete serialization SHA256 and byte size,
plus an explicitly bounded prefix with its own SHA256 and truncation flag.
The prefix is not represented as a complete Country snapshot.

## Code and Consumer

- `services/stellaris_native_runtime/native_object_query.cpp`: compiled
  qualification and reference/accessor/Writer operations.
- `research_session.cpp` and `runtime.cpp`: existing grant and request lane.
- `serialization_probe.cpp`: shared native Writer lifecycle and bounded output.
- `src/iag/stellaris/execution/native_object_state.py`: strict result contracts.
- `native_runtime.py`: versioned single and batch client operations.
- `native_world.py`: `native_object_state` and `native_object_states` consumers,
  including process and frozen-frame checks before dispatch and process checks
  after return. They do not cache legality or expose arbitrary native calls.

The single API is `NativeRuntimeClient.inspect_native_object`. The batch API is
`inspect_native_objects`, with a tuple of `(native_type, full_reference)` pairs.
There are at most eight unique objects and 24 KiB of combined prefix budgets
per batch, within the existing 64 KiB transport. The SDK/build-qualified catalog
states both limits. Invalid selectors and unsupported revisions fail locally;
the native side independently checks the same boundaries.

## Evidence and Reproduction

The retained, non-submitting comparison uses the exact native save:

`/home/nostalgia/ogas-p2d-20261022/work/agent-date-113-03/saves/agent-date113-final-203e8ae8/autosave_2306.01.02.sav`

SHA256: `cb1fa355eec00552443d953e4445344e7ef476a9d98d1492ba8235bd09201eaa`.
Each new isolated process loads the save normally and resolves references anew.
No old request, pointer, validity proof, or pending intent is replayed. The
continuing source114 acquisition world is not modified or hot-loaded.

The shared delivery is
`coordination/ogas/deliveries/OGAS-016/stage-20261024-02-native-query/`.
It contains the independent audits, frozen source manifests, test/build logs,
reproduction scripts, native replies and synchronization record. Run a copied
experiment only with new output/run names and new request IDs. Preserve all
previous artifacts, including failures, and release its owned processes.

The initial source117 experiment paired all 31 requests: 23 successful queries
and eight stale-generation/date rejections. Three repeated large-prefix
serializations and one 64-byte-prefix serialization per type produced the same
complete hash. Fleet and Planet controller getters matched the old reader.
Native save `gamestate` bytes before and after were identical; the date, Post
counter and Probe record count were unchanged. This does not prove that every
unserialized internal cache is side-effect-free.

Native query time includes resolution, Writer work and hashing: Fleet 0.186 ms,
Planet 0.099 ms, Colony 0.513 ms, Country 19.138 ms mean in that four-sample
experiment. Full Country serialization was 283,925 bytes and its reply was
explicitly truncated. Some single RPCs took over one second, so these native
times are not end-to-end latency or a Watch speedup. The batch comparison is
recorded separately, with alternating order and identical per-object budgets.

Source118 repeated the four-object read ten times in each mode, alternating
single/batch ordering, with 6,144 prefix bytes per object. All 52 requests paired
(50 successful reads, two stale-context rejections), yielding 80 serialized
object observations. Complete hashes agreed in both modes. The native save
`gamestate` remained byte-identical and no date or Post counter changed. Both
temporary experiment process groups were independently confirmed absent.

| Four-object group | Mean | P95 | Samples |
| --- | ---: | ---: | ---: |
| Four single requests | 2,738.386 ms | 4,209.713 ms | 10 |
| One batch request | 1,182.949 ms | 1,374.298 ms | 10 |

The 2.315x group speed ratio includes process-context checks and evidence writes;
the separately recorded client-call measurements exclude the evidence writes.
This is a same-save frozen-query benchmark, not the requested tenfold full-Watch
speedup. The remaining gap between native work and client latency has not been
causally assigned to queueing, scheduling or transport. OGAS-017 request-phase
telemetry is still needed.

## Remaining Boundaries

1. The old `pread` relation queries remain in use. Only the new qualified
   consumer methods use this plane; it has not replaced the whole World API.
2. Token-named rendering, current-state offers, native-bound plan facts and the
   open-objective Agent rerun remain OGAS-017 item 5 work. Binary prefixes are
   not LLM tools or semantic state facts.
3. Full serialization is generated before truncation. The 16 MiB result check
   is after native allocation, not a native allocation cap. Country cost grows
   with state size. No streaming-allocation guarantee is claimed.
4. These reads reuse the existing research grant, including its lifetime and
   Post-budget context checks. Long-lived production read authorization is not
   separately implemented in this stage.
5. Windows-native profile qualification and getter/predicate signature families
   beyond the measured profiles remain open. No live Windows test was run.
6. Generic member-diff attribution, automatic incident continuation and native
   request-phase telemetry remain separate unfinished tasks. This stage does
   not create dispatch or effect-verification evidence for any Command.
