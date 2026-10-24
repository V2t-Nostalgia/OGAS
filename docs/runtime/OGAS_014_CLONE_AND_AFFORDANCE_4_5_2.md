# OGAS-014: Clone Attribution and Two Affordance Families

This stage implements `tasks/pending/OGAS-014.md` and its referenced reviews.
It starts at commit `5288e80cd807edf5d7737e87af834516992a94bc`. Evidence uses
2026-10-24 UTC timestamps; the operator's local date is 2026-10-23.

## Execution Identity

The corrected single-player chain is:

```text
submitted S -> native Writer -> CreateCommand input -> Reader R
  -> session_accepted -> CDummyServer::Update Clone(R) = C
  -> first ProcessSynchronousCommands pass -> IsValid(C) -> Execute(C)
```

The Probe observes `(R, C)` at the Clone return site `0x3d52427`, using RBX
and RAX. The original virtual Clone call remains in the game text. A second
relay observes AL at the native dispatcher's IsValid return `0x3ca841f`.
The original IsValid call and its branches remain native. Synthetic executable
relay fixtures check displaced instructions, both validity branches and pass
scope restoration. The body-enabled event remains exactly 3,840 bytes.

`body_reader_identity` now requires independent Runtime pre-Post Writer member
SHA A equal to Creator-input member SHA B, R equal to Clone input, and C equal
to Execute's R12. The order is Reader, acceptance, Clone, dispatch, Execute,
with one thread, world, type and date. A per-game-thread dispatcher counter
bounds execution to precisely the first pass after Clone, not an arbitrary
number of later frames. The overall entry-to-Execute budget remains 30 seconds.
Other Creator returns reusing R inside its link, other Clone outputs reusing C
inside its link, multiple complete chains, partial data and ambiguous matches
are rejected. Cross-type identity records are retained for these reuse checks.

Submitted S equal to Execute is never evidence. New regressions cover that
allocator-reuse case without a Clone chain, wrong Clone input/output, reuse
inside either link, two chains and a later dispatcher pass. Optional IsValid(C)
is diagnostic, not another admission gate. Existing ownership, full-reference,
SDK, pause, lifecycle, single-player and native validity checks remain intact.

### New Eight-Type Experiment

`/home/nostalgia/ogas-p2d-20261022/evidence/ogas-014-chain-88-01/` contains eight
fresh Broker operations on a newly restored disposable process, with current
resolver parameters, zero Steps and no historical request replay. Input save:

`9bd5f9a30b29d4c133be37d1c24678b3a57d52be07e58032ba8b1a25d7f350fb`

| Command | Post / Body / Reader / Accepted / Clone / Pass / IsValid / Execute Sequence |
| --- | --- |
| cancel_fleets_contract_command | 47 / 48 / 49 / 50 / 51 / 52 / 53 / 54 |
| fleet_cancel_orders | 55 / 56 / 57 / 58 / 59 / 60 / 61 / 62 |
| set_planets_display_order_command | 63 / 64 / 65 / 66 / 67 / 68 / 69 / 70 |
| deactivate_cloaking | 71 / 72 / 73 / 74 / 75 / 76 / 77 / 78 |
| disband_army_command | 79 / 80 / 81 / 82 / 83 / 84 / 85 / 86 |
| disband_ships_command | 87 / 88 / 89 / 90 / 91 / 92 / 93 / 94 |
| disband_fleets_command | 95 / 96 / 97 / 98 / 99 / 100 / 101 / 102 |
| mia_command | 103 / 104 / 105 / 106 / 107 / 108 / 109 / 110 |

All eight obtained `execution_observed`, complete independent body/Reader/Clone
chains and dispatcher IsValid(C)=true. S coincidentally equaled C in four cases.
Removing Clone observations from these same new receipts leaves all eight
unverified in an offline ablation. This is a classifier comparison, not an
assertion that the new requests temporally passed through eight stored uncertain
phases. Final new `accepted_unverified` is zero. All 221 historical receipts,
including 25 uncertain ones, remain byte-for-byte unchanged. No new live effect
or Command type is claimed. Capture drops stayed zero within this new run.

The independent audit is `evidence/ogas-014-chain-audit-88-02.json`. Its correction
retains the first audit and fixes a misleading field alias: pre-Post sdk_probe
validates Factory S, not queued Reader R. This relay observes IsValid(C); it
does not itself invoke or measure IsValid(R).

## Qualified Static Tier

`research/qualify_availability_graph.py` layers a versioned exclusion and
signature/conditional-use tier onto the unchanged source83 association artifact.
It excludes 42 runtime, primitive, table-size and GUI-receiver functions, with
per-function association-edge and root-call-edge counts. It handles both
supported demangler const spellings and reference-valued explicit subjects.
Conditional use requires an actual return-value test and branch without an
intervening return-register clobber. No English intent name grants qualification.

| Tier | Functions | Associated Gameplay Types | Associated Gap Types |
| --- | ---: | ---: | ---: |
| A | 718 | 202 | 54 |
| B | 292 | 198 | 49 |
| C | 239 | 158 | 43 |

These overlapping type counts are associations, not callable capability counts.
Conditional-only coverage is recorded separately. The top 30 Tier A entries,
roots, exclusions and same-Command IsValid/producer overlaps are in
`evidence/ogas-014-qualified-90-01/qualification.json`. The initial source89
output remains preserved; source90 corrects const/reference feature parsing and
distinguishes raw associations from conditional-use associations.

## Two Dynamic Families

Only these staged Tier A families are invoked:

- `CEconomyCountryModule::CanBuyResource(CStrategicResource const&, CString*) const`,
  RVA `0x24edb00`, reached from the market-buy validator and its verified producers.
- `CTraditionType::IsPossible(CCountry const*, CString*) const`, RVA `0x20f04c0`,
  reached from the tradition validator and its verified producers.

Both have explicit subject/country inputs, native reasons and established typed
databases. Unlike the higher-ranked general rules family, neither needs an
unrecovered enum argument or a caller-built EventScope. ABI, callsites and the
economy receiver getter `CCountry::GetEconomy` are retained in the qualified
artifact's `two-family-call-abi.json` and `economy-receiver-getter.json`.

Runtime17 extends the existing, explicitly armed `inspect_serialized_command`
research lane with an optional two-family selector. There is no new Broker,
Registry, queue, Post path or arbitrary native-call API. It uses the current
owned Reader copy, exact SDK field kinds/offsets, full Country references,
current typed definition membership and exact function signatures. Native
CString construction/destruction reuses the existing `NativeReason` recipe.
The selector is unavailable on old mapped revisions. Measurements never grant
native_valid, execution or effect grades.

### Parameter-Domain Correction

The first tradition matrix selected ascension-perk keys from merged
CTraditionType pools. Its Reader returned the null definition, so all 64
predicate attempts were safely refused. This is preserved in run93, not counted
as 64 tradition calls. The exact `ReadCommandMember` at `0x22af7d0` selects
`CTraditionTypeDatabase` global `0x572efe0` for token `0x41`, then assigns +0x20.
Run95 selects current keys from that Reader-specific namespace. No Runtime was
changed or hot-replaced to bypass the guard. The cancelled run94 startup had an
overescaped Python regex, zero diagnostic requests and no native incident.

### Results

Each successful family has 16 distinct Country x definition cases, across
current Country full references 0 and 1, with four repeated read-only samples
per case. All 128 actual native calls have independent Runtime responses and
enter/return log witnesses. Each family's before/after gamestate is byte-identical
(46,989,265 bytes), SHA-256
`546fb4891e737ebca11c7868763611e738a593f408d30cf37360ee15763e7cf1`.
`random_seed=-580733259` and `random_count=1686722299` are unchanged. There was
no Post, Step or capability promotion. All 229 shared request rows are unchanged.

P is the family predicate; V is IsValid on the same owned Reader copy. Counts
below use unique cases, not the four repeated timing samples.

| Family | P=false,V=false | P=false,V=true | P=true,V=false | P=true,V=true |
| --- | ---: | ---: | ---: | ---: |
| Economy | 0 | 0 | 10 | 6 |
| Tradition | 13 | 0 | 3 | 0 |

| Cost | Economy Mean / P95 | Tradition Mean / P95 |
| --- | ---: | ---: |
| Native predicate | 0.232 / 0.330 us | 7.992 / 29.561 us |
| Reader IsValid | 13.356 / 39.330 us | 8.811 / 27.586 us |
| Entire inspection request | 0.543 / 1.237 s | 0.515 / 1.079 s |

P95 is nearest-rank over 64 samples per family. Entire request latency includes
the existing Runtime/Headless scheduling and protocol, not just predicate cost.
Four distinct native tradition reason strings are retained verbatim as UTF-8
hex and decoded in the audit. Economy's reason outputs were empty in this set.
No native necessity/sufficiency claim follows from this small frozen matrix.
In particular, a true leaf predicate is plainly insufficient for full Command
legality; it must not become an admission gate or a complete tool-availability
answer by itself.

Independent audit: `evidence/ogas-014-affordance-audit-96-01.json`. The complete
run93 namespace refusal, corrected run95 parameters, original bodies,
responses, native reasons, saved-state hashes and timings remain available.

## Tests, Deployment and Limits

- Probe88: exact-Linux build and two CTests passed, including actual relay fixtures.
- Runtime93/revision17: Linux and Windows builds and four CTests each passed.
- Python regression: 728 passed, 9 skipped, 838 subtests passed. The two default
  wire skips were separately enabled against the new Windows fixture: two passed,
  11 subtests passed. Remaining external-fixture skips are not claimed verified.
- Ruff error checks and Git whitespace checks passed.
- Runtime93 SHA-256:
  `e32e53b7e8b7f96a48e4bc821086bf394a0e2b44066b2ab6989b2bc666ee5468`.
- Probe88 SHA-256:
  `1cc21b9d12b8bfc2a32063c65f820ab463b384ba90d3422089edf7301fb6c477`.
- Exact Build ID remains `121ecb516cbc5f1d39917fbcc36620534384e2c2` and SDK
  `6a8f371d3b2753d35532ef013a841a8032701f31052b5965a7c4f3e97e155ea4`.

Every library was loaded once into a new isolated owned process. The comparison,
both qualification runs and the cancelled startup have stopped receipts; games,
parents and Xvfb are checked absent before handoff. No ongoing UNE/CoM engine is
claimed. Original saves, receipts, failed diagnostics and corrected evidence
remain append-only. No old request is replayed or reclassified.

Broader OGAS-010 malformed/mutation/divergence/overhead acceptance, production
Reader construction, the remaining OGAS-012 domains and ordinary Application/LLM
availability integration remain open. Synthesized/untrusted body production is
still NO-GO, and auto_ship_design quarantine is unchanged. These two native
families establish a measurement method, not general game-logic coverage.
