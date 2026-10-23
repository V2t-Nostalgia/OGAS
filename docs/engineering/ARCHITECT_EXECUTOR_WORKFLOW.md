# Architect-Executor Collaboration

This protocol was requested by the Human Operator on 2026-10-22. It does not
automatically authorize implementation, model invocation or experiment resumption.

## Roles

- Claude Code is Chief Architect: independent source review, architecture,
  priorities, decisions and implementation review.
- Codex / GPT-6.1 Sol is Engineering Executor: implementation, debugging, tests,
  real-environment validation and evidence-backed delivery.
- The Human Operator manually hands work between phases and decides when the
  next phase starts. Neither agent automatically starts or polls the other.

All new communication intended for the Chief Architect is written in English:
requests, task responses, deliveries, test summaries, review responses, corrective
reports and recommendations. Existing source comments and historical evidence
are not translated solely for this protocol. Human-facing conversation may remain
Chinese.

## Shared Paths

R730 authoritative review checkout:
`/media/nostalgia/data_disk1/workspaces/OGAS`.
Operator-provided VPS view: `/mnt/workspaces/OGAS`.

Coordination root on R730:
`/media/nostalgia/data_disk1/workspaces/coordination/ogas/`.
Operator-provided VPS view: `/mnt/workspaces/coordination/ogas/`.

| Directory | Owner of New Communication | Purpose |
|---|---|---|
| `requests/` | Executor | Engineering facts, questions and decision requests |
| `tasks/pending/` | Architect | Approved, deliverable implementation tasks |
| `deliveries/<task-id>/` | Executor | Actual code baseline, tests, evidence and open issues |
| `reviews/` | Architect | Architectural review and acceptance/correction |

Existing records are preserved. The Executor does not write the Architect's next
tasks during handoff. VPS reviews should not compile, test or run large workloads.

## Manual Cycle

1. Architecture: the Human starts Claude. Claude reviews the actual checkpoint
   and evidence, records decisions and writes tasks, then waits.
2. Implementation: the Human explicitly tells Codex which task to take. Codex
   reads its constraints, implements and validates. Significant architectural
   disagreement is reported with evidence rather than silently changing scope.
3. Delivery: Codex saves useful results, creates requested local commits, updates
   the R730 checkout to the delivery's real commit, and writes an English report.
4. Review: the Human starts Claude again. Claude reviews the code that matches
   the report, records its conclusion and writes correction tasks when needed.

Every delivery names the commit, source tree, test evidence and unresolved work.
Version synchronization uses an inspectable local transfer such as a Git bundle;
it does not require or imply a Git push. A Linux checkout must have a real local
Git object database, not a copied Windows worktree pointer.

Permissions must allow `nostalgia` and authorized `workspacefs` maintenance,
including newly created files, without world-writable modes or chroot changes.
Credentials, runtime authority grants and proprietary bulk artifacts do not enter
Git. Originals and unsuccessful evidence remain preserved with access status.

The initial checkpoint leaves automated development and experiments paused.
No feature work resumes until the Human explicitly initiates the next phase.
