# Non-Native Integration Worklog

## Scope and Ownership

This integration starts from unified-platform-integration commit
`e1989a2b2d33d2d2539c25bdafebcc777c314275`.
The main workspace contains another executor's active, uncommitted native work.
This task does not own that work or any running validation process.
No process has been inspected, stopped, restarted, or otherwise controlled here.
Do not stage unrelated changes or replace the shared workspace wholesale.

All Native Runtime, SDK recovery, Command construction/validation, Headless,
and OGAS-019/020 implementation is excluded. Application adapters must conform
to the current main interfaces without modifying those implementations.

## Review Findings

- A whole-tree merge would delete the current native Harness/application tools,
  native execution modules, runtime documents, and receipt-tier safeguards.
  These deletions and downgrades are rejected.
- The old branch's application-plan and contract differences remove current
  dispatched/indeterminate handling. They are not migration candidates.
- The desktop diplomacy view is not feature-complete: its composer selects
  one recipient and largely displays meetings/documents as records rather
  than exposing their full workflows.
- The source diplomacy domain already implements invitations, revisions,
  independent signatures, rejection/withdrawal, publication and archival.
  The imported meeting/service.py was compared to the current external
  astrbotStellaris file with git diff --no-index: no content difference.
- External AstrBot hosting and bridge transports are explicitly outside V1.
  They were not imported. The application adapter rejects both old mode names.

## Implemented So Far

- Responses transcript adapter and existing model-client integration:
  function-call identity, opaque reasoning replay, tool results, and explicit
  incomplete-response failure.
- Galaxy Meeting domain, persistence, direct transport boundary, workflow and
  formal-war outbox tests. Chinese inline comments were removed from the
  inherited note models; user-facing messages and protocol fields remain.
- OGAS-owned application adapter and diplomacy model-trigger glue.
  External service/bridge branches and corresponding external-only tests
  were excluded, rather than importing AstrBot runtime dependencies.

## Validation

Commands executed in the main workspace with C:/Python313/python.exe:

- pytest src/iag/infrastructure/llm/tests -q:
  38 passed.
- pytest src/iag/diplomacy/tests modules/galaxy_meeting/tests
  src/iag/infrastructure/llm/tests/test_model_client.py -q:
  51 passed, 2 subtests passed. This includes 19 model-client tests;
  do not add the overlapping count to the previous result.

Initial collection exposed the old package initializer's eager companion
import. Removing that export, and separating local war tests from external
bridge tests, fixed collection. The local formal-war model-contract test
then exposed its missing adapter import; importing and adapting the actual
application boundary resolved it. No tests were marked skipped to hide these
failures.

These are local domain and mocked transport tests, not live game or desktop
acceptance evidence.

## Remaining Work (Not Accepted or Delivered)

- Built-in durable local communication and identity setup without requiring
  Matrix or AstrBot installation. The memory transport is a test transport,
  not a production durability solution.
- Full reference-project workflow comparison, including confirmation and all
  GUI actions; application authorization and persistence restart tests.
- Selective desktop/platform, military, rule-query, module-management and
  packaging migration, with current main interface adaptation.
- Review remaining Harness/model routing changes. Preserve the current
  src/iag/harness/native.py and src/iag/applications/native_tools.py.
- Packaging must include built-in diplomacy; current source module still has
  its separate package layout and is not yet installed by the main package.
- Full integration tests and frontend behavior verification.
- R730 source synchronization, diplomacy reference availability, dual-user
  permissions verification and English coordination handoff.

No commit, signature, push, tag, release or server synchronization has been
performed by this integration task yet. This worklog is not a completion
report or a request to accept partial functionality.

## Continuation: Integrated Non-Native Baseline (2026-10-26)

This section supersedes the earlier remaining-work inventory; the earlier
entry is retained as history, not as the current delivery status.

Selective imports now include Electron, the authenticated platform backend,
military planning and provenance, rule/content parsing, module installation,
release scripts, model routing, and the built-in diplomacy domain. Existing
mainline Harness contracts, receipt tiers, native tools and native adapters
were retained. No old native implementation was imported.

Diplomacy defaults to the durable OGAS-local room transport. It needs neither
AstrBot nor a Matrix server. The main wheel includes its package. Desktop
development and frozen-backend discovery include the same package. Direct
Matrix remains an optional transport, not an AstrBot integration mode.

The desktop exposes multirecipient public/private notes, structured formal
documents, preview/confirmation, invitation acceptance/rejection, rooms,
joint statements and meeting communiques, revisions, independent signatures,
rejection/cancellation, publication, completion and archives. Structured
formal payload fields remain a JSON editor in this baseline; a dedicated
schema-driven form is a frontend usability improvement, not a new protocol.
Ad-hoc two-party communiques and chairman speech limits use the existing
domain. Settings/session termination require authenticated operator access;
country model actions cannot acquire that authority. Unknown mail outcomes
are reconciled, never blindly retried. Durable UI intent IDs survive reload
until confirmation. Drafts and local room deliveries survive service restart.

The app-only NativePorts composes existing caller-owned NativeHarnessAdapter
instances, namespaces queries by Application, and retains current server-issued
instance IDs and receipt semantics. It does not manufacture native authority
from a ledger path. A bare desktop socket connection cannot grant write
authority: its standalone legacy connection view fails closed until a trusted
mainline live service is supplied. No original Headless or GUI process was
used to claim new gameplay verification. This integration boundary requires
the active native executor's live composition/configuration, not replacement
of its Runtime, Builder, Provider, or Broker.

Validation: 240 Python tests passed, 1 skipped, 14 subtests passed across the
platform, military, diplomacy, LLM, Harness, rules and diplomatic mod suites.
The skipped rule fixture remains unverified. Node unit tests: 12 passed.
Electron smoke exercised sandbox isolation, seven-empire configuration,
military editor, diplomacy, modules, rules and settings using a fake backend;
it is not real game execution. Wheel build succeeded and includes diplomacy.
Full installer creation, actual external Matrix delivery, and live gameplay
were not performed in this fork. Existing military vendored algorithms retain
their source hashes and record normalized imported hashes; their inherited
style warnings are not represented as a clean full-tree lint run.

The authoritative final test files, synchronization verification and exact
checkpoint SHA are recorded in the English coordination delivery. The local
working tree deliberately retains the original executor's unrelated native
changes. They are not part of this integration checkpoint. No push is allowed.

### Exported-Commit Portability Follow-up

The signed integration commit `5cb039c70e313fc2388cb248e8182309a054b06e`
was fast-forwarded to R730 and all 844 tracked blobs were checked. A second
test run against an exported commit, rather than the shared dirty workspace,
found a raw-byte provenance hash sensitive to Git newline normalization and
CWTools first-build diagnostics on the JSON stream. The follow-up normalizes
vendored hashes to UTF-8/LF and builds development parser projects in an
isolated temporary copy before starting the protocol executable. It does not
modify the existing parser implementation or another worker's build outputs.
The original failing exported test XML is retained. The overly long initial
export path also exceeded a Windows/.NET file mapping limit; the independent
checkpoint test uses a short temporary path. Tests and final synchronization
for the follow-up are recorded separately in the coordination delivery.
