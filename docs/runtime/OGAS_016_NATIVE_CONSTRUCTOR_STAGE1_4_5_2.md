# OGAS-016 Native Constructor Qualification, Stage 1

## Scope

This is an incremental implementation of OGAS-016 item 1, not completion of
the six-item task. Typed native constructors are a private qualification lane;
they are not an unconditionally callable Action, a new registry, or permission
to skip native legality or actor authorization. The existing flat Builder and
captured-native Reader route remain intact.

`tools/sdk_recovery/typed_constructor_plans.py` joins exact-ELF complete-object
constructors, demangled parameter ASTs, SDK command metadata and verified
Producer callsites. It emits one C++ thunk for each supported signature class.
Overloads have explicit constructor-RVA identities; selecting the first class
or function-name match is not allowed. The generated header binds the SDK
fingerprint, constructor bytes and primary Itanium value destructor.

The initial binder covers full `TPdxRef<T>` values and const references,
current resolved object const pointers/references, native `CString const&`,
booleans and signed 32-bit integers. Enums without an underlying-ABI proof,
arrays, dates and composite owning arguments remain explicit gaps. Integer ABI
support does not prove an arbitrary integer's gameplay semantics.

## Runtime Path

The existing Idle validation protocol selects only compiled, advertised
constructor profiles. A caller cannot supply an arbitrary function pointer.
The Linux 4.5.2 exact-build, SDK, opt-in research flag, single-player, paused
world/date and full-generation reference checks are retained.

The first qualification adapter reuses the Builder's native Factory allocation,
destroys the known-safe default value using its primary value destructor, then
calls the native typed constructor in the same allocation. It verifies the
resulting vtable/token, calls native `IsValid(CString*)`, and only on true runs
the existing native Writer/Reader round trip. It finally uses the native
deleting destructor. An exceptional/unknown lifetime is quarantined, not
assumed safe to delete or retry.

This still requires the existing safe default lifecycle. It is not yet the
proposed raw-native-allocator path and does not unlock unsafe Factory defaults.
The result model is separate from a promotable populated candidate. No Post,
ownership transfer, Action registration or effect grade is reachable from this
qualification method.

## Evidence and Activation

Immutable source111 contains 440 source/SDK inputs. Its generated inventory has
352 constructor overloads and 157 supported signature plans; these are static
ABI plans, not 157 newly recovered or executable Command types.

Linux Runtime111/revision18 built successfully with five CTests. Library SHA:
`e40fa3bdd2ca6b2cdb888fa3b116bb022f2072a4f1a4b8d3b4ccb9681e2e8192`.
The independently built Windows fixture also passed five CTests, including the
generated ABI fixture. This tests generated call conventions, not a live
Windows game. Two explicit Python/C++ wire tests and 11 subtests passed against
the new fixture (`d0ce7a59389b8e5d0818ffaef9099090c48f0b6095de47491bd24ac13fddbc74`).

The current local Python regression passed 886 tests and 865 subtests; nine
fixtures/tests skipped and are not counted as passed. Exact commands, hashes,
initial failures and corrected runs are retained in
`.runtime-evidence/phase2-4.5.2-20261021-01/architect-20261024-01/`.

The bounded native qualification uses current-world references, not historical
candidate IDs. Targets are the five named in OGAS-016. The diplomacy command's
integer argument currently has no recovered Producer literal; it must be
reported as a parameter-source gap instead of silently substituting zero.
Caller-provided CString probes demonstrate construction/serialization only;
they are not evidence that a real fleet has that flag or variable.

Actual native results and the normal exact-save acquisition handoff are
recorded in the corresponding shared `deliveries/OGAS-016/` stage. Source109's
GCC warning, the first source111 Python-path failure, and preflight interpreter
and SHA transcription failures made no new gameplay Post or Step. They remain
retained rather than overwritten.

## Remaining Boundaries

Production constructor selection, captured-body promotion for the M9 family,
the in-process state query plane, the single relation-constrained domain
service, generic post-execute state witness and migration of the special
research/build providers are not established by this ABI stage. They remain
OGAS-016 work. Historical registered contracts, current executable instances,
dispatches and effects must continue to be measured separately.

## Actual Qualification And Corrected Deployment

The successful run is `acquisition-113-02`, source113 / Runtime113 revision18,
SHA `1c885299278aefcfb3f5e3b57dfea5601f8157ed8aeae61db36958a85c3e1570`.
It completed 17 constructor calls and 17 native destructions over four types.
Nine tuples across prepare-war (boolean false only), clear-fleet-flag and
remove-fleet-variable passed IsValid; all nine Reader validators passed and
all nine full Writer bodies were byte-identical. The independently recomputed
member hashes agree. Eight Fleet-orbit tuples, split between the Planet and
Starbase overloads, were native false and did not call Writer. The diplomacy
integer-source gap was not filled with a guessed value. There was no Post,
Step, constructor Action or gameplay effect from this qualification.

An initial rollout exposed an existing legacy-array codec defect: the generator
echoed the first array ID in its numeric field as well as its actual ID list.
The shared strict codec correctly refused it. The generator now emits numeric
zero, retaining the complete reference list; no codec check was relaxed.
Source112's initial regression fixture mixed in an unrelated unsupported text
source. The final source113 native and wire fixtures pass with that case scoped
correctly. The final wire fixture SHA is
`c7a5436b130312c67c5efff483ff1a92551d638f6fd8cf01fe6f853518fa1312`.

Python bootstrap model omissions were retained as separate planning failures,
with zero typed-constructor calls or gameplay Posts/Steps. An offline preflight
now checks all 316 bindings in the 157 supported profiles before starting an
engine. Only paired planning failures with unchanged world/date/Post counters
can be skipped; native incidents remain isolating failures.

The main acquisition loop resumed from the exact 2389.05.19 save, preserving
uncertain intents. At 11:32 UTC its separate discovery had registered three
log-tracking Token specializations: 119 types/121 contracts and 117 implemented
public submission paths. That was a historical snapshot, not the final count.
At 12:11 UTC the read-only Store/public Provider audit measured 129 types/131
contracts, with 118 implemented promoted submission paths. Twelve missing target
reference queries and the old auto-design quarantine are explicit. The thirteen
new types relative to the 116-type baseline are not constructor promotions;
several are log/UI operations, not new empire-governance capabilities.

At 12:10 UTC the new process had completed eight full all-351 assessments and
eight confirmed one-day advances, dispatching seventeen existing types with
effects for two existing types. It had no pending requests at that observation.
Neither registration nor the static manifest proves current-tuple legality.
See the English OGAS-016 stage delivery and its raw evidence index.
