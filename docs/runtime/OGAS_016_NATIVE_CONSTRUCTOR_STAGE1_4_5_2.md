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
