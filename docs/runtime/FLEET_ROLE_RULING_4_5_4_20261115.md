# Fleet Role Qualification: Stellaris 4.5.4 Linux

## Identity And Evidence

This ruling applies only to ELF Build ID
`d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46`, ELF SHA-256
`a34b6c817c70214462180498aef9be0276740b8600c8114229db6e52368e1068`
and recovered SDK `779c3710a44e8a8b41d594de9fef15461b7a2849d6116c8abe0b726cbaf590b3`.
It does not replace or extend the separate 4.5.2 ruling.

The independent Headless `fleet22` test loaded the unchanged late-game fixture
SHA-256 `f59c96044569f0286db32798c44fa8b54c1c6cb3cabe656be5c2e67dd053cffa`.
Its paused save SHA-256 is
`ea741cb5cbdc0fd69b309a11bc88b9c9ca0d7eda74eeb1926a5dbf1c29e4c93c`.
The saved Country fleet-manager records were compared with the Native Writer
records; same-Idle owner/controller getters and reciprocal Ship/Fleet relations
were collected separately for actors 0, 16777224 and 83886162.

Raw evidence lives under
`/media/nostalgia/data_disk1/experiments/ogas-native454-full-20261115/evidence/fleet22`.
The summary SHA-256 is
`a643c3d24f684180874e69fbb7414ce5fb46efbeebd6eeb8fb6887ccc2817eb6`.
The relation schema SHA-256 is
`110606d93617f7eb2220dd9363104fdf918a037ea2df3a27d1db0f1346d9de98`.

## Qualified Interpretation

- Fleet owner getter: RVA 25129056 (`0x17f7060`), field `0x44c`.
- Fleet current controller getter: RVA 25123968 (`0x17f5c80`), field `0x448`.
- The owning Country's intact manager record establishes the membership witness.
- Missing ownership-status token denotes the ordinary record shape. Its expected
  controller is its owner; a differing live getter makes that witness unqualified.
- Token `0x41c6` is serialized as `lost_control`, not `leased_out`.
- Token `0x41a1` is serialized as `leased_out`.
- Both recorded delegated-control shapes use the debtor reference (`0x41a0`) as
  expected controller. The live controller getter must match; the record alone
  never grants authority. Other status tokens remain unqualified.

Observed examples:

| Fleet | Status | Owner | Recorded debtor | Live controller |
| --- | --- | ---: | ---: | ---: |
| 100664924 | lost_control | 16777225 | 0 | 0 |
| 2944 | leased_out | 83886162 | 16777224 | 16777224 |

Fleet 2944 was independently observed from both owner and debtor contexts.
Actor 0 included 220 ordinary getter pairs and one lost-control pair; actor
16777224 included 24 ordinary pairs and the leased fleet; actor 83886162 included
one ordinary pair and the same leased fleet. Ordinary pairs matched their owners.

## Runtime Requirements

Every qualification still requires the exact build's getter addresses, matching
World/Runtime/date/actor/SDK, complete before-and-after Country enumeration,
intact manager records, generation-bearing references, resolved objects and the
same-Idle owner/controller values. Missing scans, unknown status, conflicting
records, changed identities or mismatched getters remain explicit coverage gaps.
Ship roles additionally require complete fleet membership and reciprocal backlinks.

This qualifies evidence interpretation, not an action. Recipes retain exact
version evidence and execution still requires current authorization and Native
IsValid through Broker/Session. The audit issued zero action Posts and zero Steps;
it is not an execution or arrival receipt. Five successive save acknowledgements
also had immediately readable, identical saved bytes after the Headless ACK fix.
