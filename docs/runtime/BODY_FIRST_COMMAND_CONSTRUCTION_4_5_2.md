# Body-First Command Construction: Phase-One Engineering

This document records the OGAS-007 research implementation under OGAS-009.
It is not a decision to switch production construction or expose binary bodies
to an Application or LLM. The Chief Architect's full acceptance criteria remain
authoritative in the shared coordination tasks.

## Scope and Identity

The exact Linux ELF Build ID is
`121ecb516cbc5f1d39917fbcc36620534384e2c2`; its SHA-256 is
`1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b`.
The experimental SDK fingerprint is
`6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4`.

The earlier three-type Writer/Reader experiment bootstrapped bytes from an
already populated Factory object. The new capture instead takes the bytes
produced by the real game's Writer at the `CDummyServer::Post` boundary.

## Implementation

- `research/command_probe.cpp`: an optional exact-build hook on
  `CreateCommand(bytes,size)` RVA `0x3c9fe00`, restricted to the native
  DummyServer return address `0x3d525c2` while the original Session Post is in
  scope. It forwards the original call exactly once.
- `serialized_body` records copy at most2560 bytes before Reader construction.
  Oversized bodies are explicitly incomplete, never silently truncated into
  replayable inputs. `reader_constructed` records bind the returned allocation
  to the original posted allocation. Inline memory snapshots are separate.
- Each event remains below `PIPE_BUF` (3840 bytes in the first live capture).
  The existing nonblocking pipe, counters, rotation and bounded writer remain.
  The requested pipe reserve is1MiB; failure retains the existing capacity.
- `tools/command_bodies.py` validates build, SDK, token/type/vtable, world and
  exact boundary provenance. It stores body SHA-256, raw-line SHA-256, offsets,
  prefix hashes and full Country references where the inline SDK field exists.
  Actorless or ambiguous cases remain unknown. Other callers are not assumed UI.
- The recovered AI posting return address `0x26fddc5` positively identifies AI
  producer stacks. Unknown sources are retained as unknown.
- `serialization_probe.cpp`, `research_session.cpp` and the existing Runtime
  request lane provide `inspect_serialized_command`: native Reader, native
  Writer, optional current IsValid and native destruction, with no Post/Execute
  path and no capability promotion.

The diagnostic requires an explicitly armed Runtime, the exact frozen
single-player research grant, SDK, instance, world and date. It returns typed
`NativeBodyInspection` evidence, including byte identity and a body hash.
Admission grades and existing Factory-image evidence are not silently changed.

## Startup Options

The existing Headless launcher supports `--capture-command-bodies` and
`--serialized-body-research`, respectively requiring an explicit Probe and
Runtime library. Neither option arms an already running process. The validation
CLI forwards these flags for owned launches; normal scenario restarts retain
only the options recorded in the prior owned session manifest. Missing flags
remain disabled. No new launcher, Broker, Registry or execution queue is used.

## Verified Capture

The source72 UNE capture used the preserved real UNE save, not a new day-zero
world. Its corrected controller completed30 single-day steps and native saves.
In `ROOT/evidence/body-72-une-02`, where
`ROOT=/home/nostalgia/ogas-p2d-20261022`, it recorded:

| Observation | Count |
|---|---:|
| Session Post |367|
| Complete Writer bodies |367|
| Native Reader construction records |367|
| Session accepted |367|
| Execute dispatch records |365|
| SDK Command types with bodies |39|
| Architect gameplay-construction-gap types represented |14|
| Current-process capture drops |0|

This is not39 newly executable production types. Some captured types are
session/internal types and are excluded from replay candidate selection.
The gameplay-gap classification is the Architect's static census, not a claim
that all14 were previously unavailable through every OGAS Provider.

Examples include `create_or_update_ship_design` (1098 bytes),
`create_species_mod_and_start_special_project`, `queue_fleet_order_command`,
`queue_fleets_order_command`, `hire_and_assign_leader` and `set_country_flag_command`.
These bodies came from real native producers. No nested memory adapter was
added to obtain them. Country identity is an invocation value, not capability
identity.

The indexed raw corpus is
`ROOT/evidence/body-72-index-20261023T111520Z.json`. Its initial association scan
found367 Reader-return associations; the stricter lifecycle association needed
for a production execution receipt is not implemented by that analysis script.
It does not relax the existing Broker's owning-payload correlation rules.

The mean/P95 interval from body-record timestamp through native Reader return
was45.585/95.969 microseconds. This includes capture and the real Reader and is
not a measurement of isolated probe overhead. An equivalent on/off benchmark
is still required. Historical GUI and earlier Headless losses remain retained.

## Corrections and Boundaries

The first capture driver successfully stepped one day, then requested native
status with the old date. It exited with `research_stale_identity_or_date`.
The successful step and bodies were retained. Its actual resulting world was
saved and verified before a normal new-parent continuation. The corrected
driver uses the existing `HeadlessDayOperator.status()` freshness mechanism;
the old step was not replayed.

Source74's first Reader diagnostic rejected31 types before construction because
its exact `CreateCommand` entry signature collided with the new passive hook.
These are deployment-compatibility rejections, not evidence that captured
bodies fail to deserialize. All62 request responses are preserved.

Source75 adds a tightly checked owned-probe original-entry resolver. It accepts
neither a foreign jump nor an arbitrary trampoline: it verifies the exact build,
entry address, original instructions, untouched suffix, current rel32 relay,
handler, trampoline continuation, original function identity and ready state.
Runtime preserves all other exact Writer/Reader anchors. Both libraries must
be loaded together only in a new isolated process. No live unpatch/repatch is
performed.

## Native Reader Results

The corrected source75 experiment restored the exact post-capture save, SHA-256
`b61434a67d0b66042fe696c85fc79a4973d8d4cbcfbb547aa0933d19d6fd4b6b`.
It completed62 non-submitting requests across31 gameplay/empire types. Every
type reconstructed, reserialized byte-identically and was natively destroyed.
Eighteen current-state predicates returned true, including nine types in the
Architect's gameplay-gap census. These are diagnostic positives, not new Store
contracts or effects. Thirteen returned false in the post-effect saved state;
an exact pre-Post replay comparison and specific predicate reasons are not yet
available. This result cannot be reported as a95% determinism measurement.

The nested `create_or_update_ship_design` (1098 bytes) and
`create_species_mod_and_start_special_project` (959 bytes) both reconstructed
and rewrote exactly; their current-state predicates were false. Fleet-order
containers and `hire_and_assign_leader` additionally had positive predicates.
No new nested offset/assignment adapter was used. Both native saved `gamestate`
members, before and after these62 requests, were byte-identical:61094582 bytes,
SHA-256 `eaeb2175e542cfe2101c2ea3a3b86bf840751a4b23755583a3436a7424a4aeb5`.
This is evidence about serialized state, not every transient allocator or cache.

## Malformed-Body NO-GO

The subsequent disposable-instance test rejected a foreign command-token pair
before Reader. A four-byte truncation (`eb3d0100`) of the Buildable command was
not safe: Reader returned a type-matching but incomplete object, and the
diagnostic's native re-Write faulted in
`CItemFactory<CBuildableBase>::Write(...)+0x19`. The native SIGSEGV escaped the
C++ exception boundary. IsValid was not requested; there was no experimental
Session Post or date step. A non-null Reader result and matching vtable therefore
do not establish a safely populated object.

The original exception is under
`ROOT/work/body-75-reader-02/home/.local/share/Paradox Interactive/Stellaris/crashes/stellaris_20261023_201032/exception.txt`,
SHA-256 `7c1e565c3926eae712272e41f3057056dce5d16afbcf1b49d64683321061df8e`.
The completed31-type evidence, safe native save and malformed request history
are preserved. The affected native instance was isolated without retrying the
request. This failure is distinct from source74's preflight rejection.

**Decision: NO-GO for synthesized or untrusted bodies at this stage.** Continue
only with proven native-Writer/captured provenance in isolated experiments.
Hex/token/size checks are not a grammar or mandatory-field validator. The
explicitly armed research diagnostic is not fault isolation and must never be
exposed as an ordinary Broker/Application raw-bytes tool. The required review
must resolve structural/schema completeness and safe handling before synthesis
or Phase2 admission. No speculative token-suffix guard is presented as a fix.

## Remaining Phase-One Work

The capture and non-submitting inspection facilities are implemented. The full
GO decision still requires exact pre-Post replay results, explained state alignment,
predicate-backed mutations (including nested/container families), malformed-body
behavior, a controlled overhead comparison and the existing-contract A/B table.

In particular, an after-capture save is not an exact pre-Post checkpoint. A
current-state predicate failure after the original natural effect cannot be
counted as a replay-determinism failure without that distinction. Native Writer
byte identity alone does not establish parameter provenance or gameplay effects.

No body-first production backend, raw-body Broker tool, automatic live promotion
or overall OGAS-007 acceptance is claimed by this initial phase-one record.

## OGAS-010 Review Correction (2026-10-23)

The Chief Architect's `reviews/OGAS-007.md` supersedes the preceding Phase-One
criteria. The original malformed result remains preserved: its immediate fault
was the diagnostic's **Writer-before-IsValid**, not a demonstrated Reader fault.
Exact pre-Post replay success is no longer an admission criterion. The revised
fidelity metric is byte equality across distinct captured gameplay bodies;
current-world re-qualification is measured separately, not required to be95%.
Mutation, on/off capture cost and ordering characterization are still required.

Runtime revision15 enforces explicit provenance in the research request.
Untrusted bytes require `read_validate`; the native sequence is Creator,
vtable/token verification, IsValid, then destruction on false without Writer.
Native-Writer-provenance bodies may be rewritten for fidelity even when their
current predicate is false. A captured-body request supplies its SHA-256, which
the Runtime independently recomputes; a same-request `Write(image)` round trip
has its own native provenance. These digest checks bind bytes, not an external
cryptographic attestation: the authorized research coordinator must retain the
original capture record and its hash. No raw-byte production tool is introduced.
Each diagnostic emits request-linked Reader/identity/IsValid/Writer/destructor
stage records, without installing a signal recovery handler.

The isolated `body-78-order-01` experiment restored the safe source75 native save
(`600909056d19e2e1dbfb7b7f59afec8dfc96adaa0ea27e16a83a9b73b010406a`).
The exact four-byte Buildable truncation now returns IsValid=false,
writer_invoked=false and destroyed=true. The engine survived. The same run
completed31 captured-type inspections with31 byte-identical rewrites and18
current-state positive predicates. All32 requests paired; no Post or Step was
issued, and no capability was promoted. This is not the required five-type
top-level-token truncation matrix.

The subsequent `body-78-fidelity-01` census consumed all345 distinct bodies
across31 types selected from the bounded body72 index after its recorded
session/script exclusions. All345 rewrote byte-identically;265 bodies across20
types re-qualified in the restored current world. The Architect's explicitly
classified gameplay-gap subset accounts for205 bodies across14 types, all
byte-identical. The broader31-type sample includes AI bookkeeping and types
still awaiting the semantic classification required by OGAS-008/012; it is not
a count of31 player affordances. All345 requests paired, capture drops remained
zero within this experiment, and the isolated engine was safely stopped after
the census. Historical losses, uncertain requests and capability grades remain
unchanged. Neither current predicate failure nor successful fidelity is treated
as replay authorization or an effect verdict.

The body/Reader correlation classifier now requires an **independent submitted
request Writer digest** as well as Creator-body SHA, exact SDK, type, world,
date, thread, unique bounded Post window and Reader-allocation/Execute equality.
The Store recognizes the new kind only when the native request payload also
contains that digest, preserving every existing tuple and capture guard.
Current submission transport does not yet supply this independent digest or
measure Session-header restamping. Consequently this path has not reclassified
any historical uncertain request; the old correlation paths remain unchanged
when no independent request proof is supplied.

Synthesis remains NO-GO pending the per-type mandatory-token/schema/encoder and
InitPostRead requirements in OGAS-010. Native-Writer experiments have partial GO;
this order correction alone does not establish full Phase-One or Phase-Two
acceptance. See `deliveries/OGAS-010/` for stage-specific raw evidence and gaps.

## OGAS-013: Member Digest Transport and Allocation Discrepancy

This section supersedes the preceding statement that submission transport has
no independent Writer digest. Runtime revision16 supplies `submission_writer`
from the submitted object on the game thread, after authority and fresh IsValid
checks and immediately before ownership transfer/Post. The Probe independently
digests the complete native Creator input. This is an attribution facility, not
a new body-construction backend or admission bypass.

The scope `command_token_and_complete_0x41_block.v1` is byte-preserving:

1. Decode two-byte little-endian CBin token IDs. Consume literal payloads before
   interpreting subsequent tokens: `0x0c/0x0d/0x14` have four payload bytes,
   `0x0e` one, `0x167/0x29c/0x414` eight, and `0x0f/0x17` a two-byte length
   followed by that many bytes.
2. Require one Command root `token = { ... }`, exactly one complete `0x1f3`
   header block and one complete `0x41` member block, no unknown root blocks,
   no duplicates and no trailing tokens. Incomplete or over-budget framing is
   rejected. Literal payload bytes are not searched for brace values.
3. Concatenate the original two Command-token bytes with the original complete
   `0x41 = { ... }` byte range, including its key, assignment, braces and nested
   values. Do not re-encode, reorder or normalize any member. Exclude the entire
   `0x1f3` range, not selected header fields. SHA-256 covers only this result.

Python and the compiled C++ canonicalizer agreed on all345 previously captured
bodies across31 types. This was an offline parity check, not another native
Reader census. The research-only captured-provenance exception is retained;
the separate production Reader policy always evaluates IsValid before Writer
and destroys on false, regardless of provenance. No production Reader backend
is activated by that policy entry point.

A new disposable experiment restored the verified2305.12.30 native save and
resolved fresh current-country parameters for the eight formerly uncertain
types. All eight passed current native validation and received new Broker
Posts. Side A/Side B member hashes matched8/8. Nothing outside `0x1f3` changed;
the changed header token paths were `0x1f3/0x240`, `/0xc7` and `/0xdb` in all
eight cases. Full bodies, raw offsets/hashes and field-level differences are
retained separately from the member digest.

**No attribution or effect upgrade resulted.** In all eight raw chains, the
Probe's Execute allocation differed from the Creator return, and the recorded
Session acceptance preceded Execute. For example, the first chain is Post31,
body32, Reader33, accepted34, Execute35. The existing classifier's ordering and
OGAS-013's explicit Reader-return/Execute-equality condition therefore remain
unsatisfied. Added diagnostics report these differences without relaxing the
guards. The same eight receipts are uncertain with and without the independent
digest; this is a classifier ablation, not a second set of Posts. All213 prior
receipts are unchanged, including17 historical accepted-unverified requests.
The eight new requests add eight uncertain receipts, not eight live types.

The experiment made no Step or captured-body replay, saved its post-experiment
world, and stopped its game, parent and Xvfb. Another disposable read-only run
confirmed the federation null singleton's anonymous `r--p` mapping, expected
vptr and const `GetShipDesigns(1) == singleton + 0xa8`. Its Python driver later
misread the response envelope; the successful native response and failure are
both preserved. No Execute/setter was used for that observation, and the
original auto-design quarantine remains unchanged.

The English stage deliveries and the allocation/order question are under
`deliveries/OGAS-010/20261023-member-digest-transport/`,
`deliveries/OGAS-013/20261023-null-object-observation-census/` and
`requests/20261023-reader-execute-identity-discrepancy.md` in the shared
coordination directory. The other OGAS-010 malformed matrices, mutations,
contract divergence and controlled overhead measurements remain outstanding.
Synthesis and general production body-first admission remain NO-GO.
