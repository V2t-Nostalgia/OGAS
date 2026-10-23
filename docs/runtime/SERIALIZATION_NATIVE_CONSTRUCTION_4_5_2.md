# Serialization-Driven Native Command Construction: 4.5.2

## Status

The native Reader path exists and has now been called in a real, isolated 4.5.2
Headless engine. Three Command types completed native Writer -> native Reader ->
native Writer round trips with byte-identical output and native destruction.
Two also returned IsValid=true on both paths. This is **construction evidence**,
not a new gameplay effect, a new production Action, or a solution for all complex
Command layouts. No previously unconstructible type has been unlocked yet.

The experiment is incremental to [Phase II](PHASE_II_DYNAMIC_VALIDATION_4_5_2.md).
It does not replace the Factory/Populate builder, the public capability store,
the Execution Broker, or the UNE/CoM mission. Production 4.5.2
`serialized_command.create_command_from_bytes` remains disabled. Old 4.4.6
capture bodies are not enabled or replayed by this work.

## Exact Inputs

- Linux ELF Build ID: `121ecb516cbc5f1d39917fbcc36620534384e2c2`.
- ELF SHA-256: `1c4c79a0ef8af7b984b797606373eb68b60fe421e4ef54c20e12e4a9398ba86b`.
- SDK fingerprint: `6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4`.
- Git base: `c8140fb2b50d0df5b9fcf9e34e62c796644ccde2`, with uncommitted Phase II work.
- Actual experiment source: `sources-58-serialization-offline.json`, 377 files,
  archive SHA `0ee1cf2dc021eda25f924a7a0772c4c9aed8baeeaad9e6404600b3ef34ae4cf2`.
- Actually loaded experiment Runtime: revision 13,
  SHA `a2291c7978176f8ea14e823dd8532932652080bda60c1a3d5de95781fd6e6b17`.
- Probe: unchanged Probe43, loaded once into the new isolated process.

`offline` in a frozen source/build directory describes its creation time, not
whether it was subsequently tested in a game. This Runtime was loaded **only**
in the temporary comparison engine, not into either primary track. The temporary
game used the preserved UNE start fixture, remained at 2200.01.01, and exited
after the bounded experiment. The controller made no gameplay Post or time step.
Natural loading/UI commands are not counted as experimental submissions.

## Recovered Native Path

| Function | 4.5.2 RVA | Observed Role |
|---|---:|---|
| `CreateCommand(unsigned char const*, unsigned int)` | `0x3c9fe00` | Owns memory-file/Lexer/Reader wrappers; reads token, invokes factory, then Reader |
| `CreateCommand(int)` | `0x3c9fb70` | Token -> registered native Factory dispatch |
| `CReader::Read(CPersistent&)` | `0x42e8830` | Dispatches the object's native Read virtual slot at `0x20` |
| `CDummyServer::Post(CCommand*)` | `0x3d524a0` | Serializes and deserializes Command copies for native single-player session delivery |
| `CBlob` constructor/destructor | `0x421bc20` / `0x421bc90` | Native buffer ownership |
| `CMemoryFile(CBlob*,...)` / destructor | `0x4234990` / `0x4234a70` | Native memory-file wrapper |
| `CWriter(CFile*,bool)` / destructor | `0x42f0e40` / `0x42f0e70` | Native binary Writer wrapper |
| `CWriter::Write(int,CPersistent*)` | `0x42f16c0` | Writes the actual Command token and virtual members |

`CCommand::WriteMembers` writes the common header and Command body, then calls
the type's WriteCommandMembers at virtual slot `0xa8`. ReadMember dispatches
Command payload fields through slot `0xb0`. The round-trip Reader uses this same
native type dispatch rather than an OGAS reimplementation of nested layouts.

The prototype reuses `NativeCommandBuilder` for path A and uses a live native
Writer to obtain path B's bytes. Stack storage sizes follow the actual
`CDummyServer::Post` callsite: CBlob `0x18`, CMemoryFile `0xa0`, Writer storage
bounded by `0x48`. Native wrappers do not own the caller's CBlob. Native Writer
and file destruction precede copying the Blob's data, and native Blob destruction
releases its own allocation. No owning C++ value is memcpy-cloned.

Every explicit comparison checks the exact build and eight instruction prefixes,
a paused fixture, single-player idler identity, the SDK Factory/VTable/token,
and the existing lifecycle gate. It does not invoke Execute or transfer either
object to Session. Reader output must have the expected VTable, is reserialized,
and is destroyed through the native deleting destructor. Binary output is bounded
to 8 KiB; native exceptions stop the experiment rather than become rule failures.
Successful destruction here means the exact native deleting destructor returned;
allocator-level leak freedom and malformed-input exception paths are not verified.

## Capture Formats

Existing 4.5.2 `command_probe.v4` events contain bounded **object-memory** copies:
`common_header_hex`, `known_command_hex`, and the specifically recovered ordinary
Buildable snapshot. They contain VTables/pointers and are not CBin input. They
must not be passed to CreateCommand(bytes,size).

The old [4.4.6 capture-backed path](CAPTURE_BACKED_NATIVE_ACTIONS_4_4_6.md) receives
the Command-object CBin body after excluding a reliable-stream envelope. Neither
the old entry RVA nor its version-bound tokens authorize reuse in 4.5.2.

This experiment obtains real CBin bodies directly from the current engine's
Writer. Original input and reserialized bytes are saved as separate `.bin`
files, with SHA-256 and exact request/source records. These are not network frames.

## Actual Comparison Results

| Command | A | B | Qualification |
|---|---|---|---|
| `set_autopick_leader_traits_command` | Populated, IsValid=true | Correct type, identical 78-byte body, native destruction, IsValid=true | Simple control |
| `research_technology_command` | Current native Provider, IsValid=true | Correct type, identical 108-byte body, native destruction, IsValid=true | Additional definition-key control |
| `add_buildable_to_queue_command` | Current Provider, populated, IsValid=false | Nested Buildable recovered; identical 147-byte body; native destruction | Construction only; B IsValid was not invoked after A's rejection |
| `spawn_cosmic_storm_command` | Factory lifecycle available; complete path/type population unavailable | Not called with unsafe defaults | Parameter-source gap |
| `set_fleet_automation_default_command` | Factory lifecycle available; complete key-container population unavailable | Not called with unsafe defaults | Parameter-source gap |
| `create_or_update_ship_design` | Existing lifecycle proof incomplete | Not called | Factory/lifecycle gate retained |
| `set_default_species_right_command` | Existing lifecycle proof incomplete | Not called | Factory/lifecycle gate retained |

The last five rows are the selected complex representatives. They are not five
successful B experiments. The building predicate's precise rejection reason
remains unclassified; it is not evidence of a Reader defect. No comparison
produced a Session acceptance, execution, postcondition or live promotion.

The successful bodies have SHA-256:

- Autopick: `bb4bb0b36d3183a557abef845c89ae88f3db02be269655824dc62691f946c47e`.
- Research: `09491d10fb93fd437d4735b97fe3e7663e4a88c4ac21bc860a1c05d496cdf428`.
- Building: `f85facb5f486b17a4ac544a3a0073f26c3930349838523a00b5216c9dd126122`.

## Evidence and Validation

Private server evidence root:
`/home/nostalgia/ogas-p2d-20261022/evidence/serialization-4.5.2-20261022-01/`.
Local mirror is under `.runtime-evidence/phase2-4.5.2-20261021-01/pipeline-20261021-01/`.
These paths are private research storage, not a claim of public download access.

- `elf-inventory-55.json`: exact ELF symbols, callsites, code hashes, assembly.
- `abi-and-samples-56.json`, `members-57.json`: wrappers, virtual dispatch,
  selected types, Writer/Reader/member/Factory/destructor evidence.
- `acceptance-58/`: seven immutable started/response/completed records and six
  binary bodies; the actual session manifest and independent clock readbacks.
- `archive-60-manifest.json`: independent re-read of all raw body hashes,
  type/destructor results and no-transfer/frozen-date assertions, without new
  native calls or Posts.
- `archive-60.tar.gz`: complete comparison/static/build/raw-capture evidence;
  SHA `63351a0c92702eaf0fc201522d04e1763b38171e3c212a5f0c9987f254bc9d42`.

Linux58 CMake/build and four CTests passed. The follow-up source60 removes
unnecessary 16-byte wrapper alignment, retaining callsite-proven 8-byte alignment;
it also checkpoints daily Watch worlds before advancing. Windows four CTests
and the two explicitly enabled Python/C++ wire tests pass. The earlier missing
Ninja path and MSVC padding warning failures are preserved, not counted as game
faults. Source60 has been built and tested offline, not loaded in a game.

## What This Does Not Solve

The bootstrap B data currently comes from a validly populated A object. This
proves Reader construction and nested ownership for those samples, but cannot
by itself eliminate the need to recover a complex candidate's parameter source.
Reader still invokes a native Factory; it is not a reason to ignore an unresolved
Factory/lifecycle proof. IsValid=true likewise does not prove an execution role
for a global object such as a cosmic storm.

There is also a concrete non-serialized-state question. The exact Storm Factory
initializes a full ref at `+0x60` to `0xffffffff`; Execute resolves that field
through the SDK-confirmed CCountry database at `0x5732588` (null `0x572d218`).
Its WriteCommandMembers/ReadCommandMember handle type, path and immediate, but
not that field. The constructor signature independently includes a Country ref.
Producer/framework handling of this input still needs tracing, including whether
it is required or optional. This
is not proof of Country ownership or a game defect, and no guessed Country is
written. It demonstrates why byte-identical reserialization alone is insufficient
to qualify all Execute-consumed state. The static local proof is
`serialization-nonserialized-field-60.json`, with the explicit scope correction
in `serialization-nonserialized-field-61-correction.json`; neither performs native calls.

The highest-value next step is bounded capture of the real byte input to this
exact CreateCommand entry in a **new** isolated Probe load. Native Producers can
then supply complex examples without constructing their owning fields manually.
Typed generation can follow recovered Write/Read field semantics, including
native container construction and exact current references. A second submitting
Builder backend should be admitted only after it genuinely unlocks such a case
and shares the existing invocation, ownership, IsValid, Post and effect gates.
The experiment does not justify enabling arbitrary LLM-supplied hex.
