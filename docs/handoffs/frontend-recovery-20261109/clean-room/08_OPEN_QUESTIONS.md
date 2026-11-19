# Open Questions

This is an uncertainty register, not a work allocation or proposed sequence.

## Resolved source-access question

The earlier audit left disclosure of original materials unresolved. The operator
has now explicitly settled the development boundary: this is continuation of the
October 26, 2026 Claude Bridge reconstruction, not a second clean-room effort.
Opus may read, modify, extend and continue all of `apps/desktop/bridge/**`,
including assets, documents, logic and tests. `apps/desktop/renderer/**` alone is
the Legacy Renderer excluded as a design/implementation reference. Electron
integration sources may be read and checked, with modification needs determined
by the actual integration boundary; related Backend Bridge/Python interfaces
may be read. Package contents are not source-access restrictions. [S17]

This records a subsequent operator ruling; it does not change the historical
record or dictate Opus's implementation choices.

## Remaining questions

| Question | Evidence and present boundary |
|---|---|
| What caused the original interruption? | Recovery establishes saved bytes, not crash causality. No proving crash log was identified. |
| Are the old no-build/no-renderer-dependency constraints still the operator's intended constraints for resumed work? | They exist in the historical contract. No new adoption or replacement is inferred. |
| How does Research appear when model-mode Economy manages it? | Current Harness supports that mode; Bridge emits a deterministic Research row unconditionally. |
| Which light-angle convention expresses the original intent? | DESIGN says 300/145 degrees; asset data says 40/225. No reconciliation is assumed. |
| What does complete current privacy enforcement cover? | Named guards exist, but absent/unverified identity, unqualified ledger, job results and explicit event IDs have the exceptions documented in Interface Contracts. Dynamic exposure is untested. |
| Are all projected metrics and operational indicators accurate for current save versions? | Source fields exist; current real-save end-to-end validation was not performed. Research points are explicitly raw, not percentage. |
| What are the completed current packaging and graphics results? | Historical notes and configurations exist; fresh NSIS, overlay and full GUI results are absent from this audit. |
| Are Q8-Q10 resolved? | QUESTIONS records an 8000-character note assumption, war-goal payload placement and flagship inclusion assumption; it has no parent-answer entries for these. This audit does not claim exhaustive downstream validation. |
| Are existing old operator surfaces part of the new player product? | Integration notes explicitly leave control_center/game_overlay retirement separate. No additional feature scope is inferred from their existence. |

Q1-Q7 have recorded parent answers: builtin packs included; coordinates shared;
onRoute added; preferences available; verified resume does not reconfirm; overlay
shares preload; read/ack explicit. Current source corroborates key desktop
mechanisms, but those answers do not constitute full live workflow acceptance.
[S03, S06, S08, S10]
