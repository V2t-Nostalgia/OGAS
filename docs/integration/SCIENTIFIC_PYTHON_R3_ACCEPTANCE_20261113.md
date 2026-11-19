# R3 Scientific Python acceptance

## Scope and implementation

Stage 1's regression and real zero-expert inquiry acceptance preceded R3. See
`HIMA_ZERO_EXPERT_ACCEPTANCE_20261113.md`. No game, Qwopus, Native writes, frontend,
Bridge/localization edits, production model configuration changes or Push occurred.

The existing Harness accepts an optional trusted `scientific_executor` dependency.
Without it, behavior and tool availability are unchanged. With it, the existing
MilitaryRuntimeProvider registers `fleet_operations__run_scientific_python` through
the same responsibility-filtered Registry. It accepts binding, selected semantic
variables and model-authored code. Monty remains available unchanged.

Only registered fields from the existing authorized MilitaryBinding tables are
exported. `state(variable)` returns private row copies; `describe(variable)` returns
field definitions, units, types, sources and quality. `metadata` retains binding,
date and relative source coverage. The model does not upload the full data, choose
a world/country, mount a file, name an image, or receive credentials. Snapshot and
grant checks run before execution and before returning results. Mining/research
station records remain excluded. All exported tables were checked against the
frozen authorized source in `scientific/quantitative-audit.json`.

Programs execute in fresh CPython 3.12 containers with NumPy 2.2.6, SciPy 1.15.3,
NetworkX 3.4.2 and Pandas 2.2.3. The model may implement algorithms, inspect errors,
revise and run again; there is no algorithm whitelist or additional Agent Harness.
No live mutable kernel or peer workspace is shared. Computation is never an action.

Full code, exported data, definitions, backend image identity, errors and results
are retained in the existing SemanticPresentation/HarnessStore audit. Model-facing
receipts use `S<binding>/computation/<sequence>`; `MilitaryBinding.resolve_computation`
resolves these only within their binding. They are deliberately not verified-game-rule
E facts. Handoffs label results as model-program computations, preserve errors and
do not copy an expert's private code into another expert's context.

## Isolation choice and measurements

R730 has Docker/runc and bubblewrap, but no installed gVisor runtime. A restricted
CPython container is the smallest available scientific prototype. Plain host exec
was not used; Pyodide would add a new JavaScript capability boundary without a
demonstrated need. Docker's default seccomp is retained, not disabled. This is
shared-kernel container isolation, **not** a gVisor or microVM security claim.
See [Docker isolation and run controls](https://docs.docker.com/engine/containers/run/)
and [default seccomp limits](https://docs.docker.com/engine/security/seccomp/).

Final image: `sha256:b03b2fa1e3a1e0f1c7f7c9dddae592519b12ddba2bf2ceb5efcffec86f68d959`.
No automatic pulls during execution; operator configuration must pin a local image ID.
Build logs retain the base digest and resolved dependency versions. The host's existing
Docker Hub mirror stalled at metadata; that build was explicitly cancelled and the
official Python image was obtained from its public ECR mirror without changing daemon
configuration. All subsequent executions use the pinned final image, not a mutable tag.

Boundary: non-root UID 65534, no network, read-only root, no host mounts/devices/GPU,
all capabilities dropped, no-new-privileges, default seccomp, private PID/IPC namespaces,
512MiB memory with no extra swap, one CPU quota, 32 processes, 15 CPU seconds **per
process**, 30 seconds wall, bounded scratch (64MiB workspace + 16MiB temporary space),
8MiB file limit and 32KiB captured output per stream. The image also contains its own
30-second watchdog; the host kills/removes the exact owned container on completion,
error or timeout. An empty Docker client config prevents proxy credentials from being
implicitly injected. No unrelated service was stopped or reconfigured.

Nine real boundary probes passed on the final image: four libraries import; network,
host files, Docker socket and root writes denied; private scratch works and is absent
in the next worker; program error/revision; output flood cut off; 1GiB allocation OOM
at the 512MiB cap; CPU loop terminated around 15 CPU seconds; sleep terminated at the
30-second wall limit. Raw records remain under `scientific/boundary-attempt-*`.
These probes validate the configured boundaries, not freedom from kernel vulnerabilities.

Normal model-authored programs: sampled startup 0.486-0.507s, container wall 1.498-1.871s,
sampled CPU 0.908-1.293s, cgroup memory peak 31.5-39.4MiB, sampled aggregate process RSS
53.8-61.7MiB. Cgroup memory includes cache; aggregate RSS can double-count shared pages.
Sampling may miss final short-lived CPU/RSS changes. SSH transport including execution
was 13.76-16.08s per call and is reported separately, not hidden inside inference cost.

## Real model comparison

Evidence root: `.runtime-evidence/hima-r3-20261113/scientific/`. DeepSeek Flash low,
same frozen real state and native fixtures as R2, default zero experts. No native tuple
was queried in these analytical runs. The task was a hypothetical equal-hop two-site
minimax problem on the largest recorded bidirectional hyperlane component, with explicit
mean/ID tie-breaks and p95. It did not supply an answer or select a program algorithm.

| Arm | Requests | Tool calls | Input | Output | Total | Uncached input | Cached input | Wall s | Sum model s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Reasoning only | 1 | 1 | 22980 | 3485 | 26465 | 22724 | 256 | 20.42 | 20.41 |
| Existing Monty + R2 | 7 | 8 | 227112 | 8358 | 235470 | 36648 | 190464 | 57.16 | 56.45 |
| Scientific + R2 | 5 | 8 | 147675 | 3505 | 151180 | 32091 | 115584 | 74.42 | 29.39 |

All include finalization calls. Scientific reduced total tokens **35.80%** and uncached
input **12.44%**, but end-to-end latency **increased 30.19%** with the Windows-to-R730 SSH
transport. Input cache hit fractions were 1.11%, 83.86%, 78.27%. No statistical claim from
one sample per arm. The pure arm intentionally withheld callable tools and explicitly
told the model this restriction; it is a capability baseline, not an identical tool surface.

Monty authored four programs (three successful, one genuine result-wrapper KeyError),
with 29 recorded nested callback calls across them plus its direct query. It eventually
computed the optimum correctly. Scientific authored three programs: inspect data shape,
NetworkX/NumPy exhaustive search, then independently recomputed statistics and checked
facilities. All three succeeded without copying the full data through LLM messages.
The successful final assessment explicitly incorporates their numerical results.

Independent standard-library BFS/enumeration oracle: 366 known systems, 445 edges,
components 364/1/1; 64 owned systems, 62 eligible; 1,891 pairs; optimum **43, 340**;
worst **16**, mean **11.209677419354838**, p95 **15.0**; excluded owned isolates **309, 534**.
Both computed arms match every named numerical result and both selected sites have no
recorded asset row. Pure reasoning correctly abstained from an uncomputed optimum,
but guessed about 330 edges instead of 445. All three returned accepted empty-task
assessments, not rejected plans or executed military actions.

Residual interpretation errors remain: Monty says the radius-16 systems receive no
coverage despite computing their finite distances, and ambiguously calls heavy assets
repair nodes. Scientific attributes the large geometric radius to where fortifications
sit, although fortification was not part of the objective, and occasionally says
unfortified where only no recorded asset is established. Python proves the stated
arithmetic, not these strategic interpretations or any passage/repair/game rule.

## Actual model repair

A separate controlled arm deliberately changed the prior model's `e['target']` to
`e['destination']`, executed it, and preserved the actual KeyError. The real model
received the faulty draft and traceback, not the correct result. It diagnosed the
field, inspected actual rows and rewrote/reran the program successfully. During its
own follow-up it spontaneously supplied NumPy percentile's method as positional axis,
received a real TypeError, and corrected it to `method='linear'` on the next program.
Both corrections succeeded; injected and spontaneous failures are separately retained.

Repair arm: 4 model calls, 120298 total tokens, 28147 uncached input, 83.05s. Three
model-authored execution attempts, two successful; the extra injected failed execution
is outside these three and outside the main A/B timing. Final numbers again match the
oracle. Combined normal and repair arms: 5/6 successful model-authored programs, 2/2
completed correct numerical assessments; this is a small targeted sample, not a general
programming reliability rate.

## Integration and remaining work

- `contracts.py`, `storage.py`, `runtime.py`, `planner.py`: zero-expert default and single-use consultation; runtime/planner accept the opt-in executor.
- `military_state.py`, `tools.py`: scoped scientific tool, authorized export, computation receipts and labeled handoff.
- `scientific_python.py`, `services/scientific_python/`: bounded host driver and fixed container bootstrap/image.
- Targeted tests and frozen benchmark/audit scripts preserve failed and successful attempts.
- Broad Harness/Platform regression: 434 passed before the final additional revocation/reference assertions; focused final tests 32 passed, then 4 reference tests passed. FTL/starbase/state regression: 144 passed. Protected Bridge tests remain outside this change as documented in Stage 1.
- Final scoped Ruff check passed with worker-only `S102` and `BLE001` exceptions: executing the submitted program and reporting all program exits are intentional inside the container, not host-side sandboxing. The initial unsuppressed check reported those two findings; an initial PowerShell comma-separated exception argument was rejected, then separate per-file arguments succeeded. No runtime source was changed to silence these checks.

Enable only in an explicitly configured Linux backend composition, for example
`AgentHarness(..., scientific_executor=ContainerPythonExecutor(pinned_image_id))`.
The benchmark uses a trusted SSH transport around the same driver; model code never
receives that transport or its credentials. No automatic production activation or
frontend configuration was added. No new model service was launched. Final Docker
inspection found **zero** remaining `ogas.scientific=true` containers; image/source and
audit evidence remain for reproduction.

R3 controlled prototype acceptance is met. Remaining limits: shared-kernel isolation;
sampled resource accounting; fresh-worker repeated imports/calculation; SSH experiment
latency; a single frozen optimization task rather than campaign-level quality evidence;
model semantic overclaims; no automatic proof of arbitrary algorithm correctness.
Next useful validation is a broader frozen task set and a colocated driver latency
comparison, not removal of Monty or automatic game deployment.
