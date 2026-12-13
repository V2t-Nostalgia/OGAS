# OGAS Diplomacy Dispute

This companion content adds one script-granted casus belli and one ordinary war
goal:

- `cb_ogas_diplomatic_dispute`
- `wg_ogas_enforce_demands`

The definitions target Stellaris 4.5.2 and the `0.6.0-alpha.5` integration. They
do not create a CB through normal diplomacy, claims, rivalry, ethics, or AI
eligibility. The fixed hidden-event bridge below is the only grant route.

## Fixed event bridge

The Runtime invokes these fixed country events synchronously within one
already-authorized game-thread request. The numbered calls document the order;
they do not switch the
selected player or country:

```text
event ogas_diplomatic_dispute.12 <target_country_id>
event ogas_diplomatic_dispute.10 <target_country_id>
event ogas_diplomatic_dispute.11 <actor_country_id>
```

Event `.10` runs on target B. It clears every old
`ogas_diplomatic_dispute_target_staged` country flag and marks B with that flag
for one day.

Event `.11` runs on actor A. It looks for exactly one staged ordinary target,
saves that country as `event_target:ogas_diplomatic_dispute_target`, calls the
reusable effect, and clears all staging flags regardless of whether the grant
guard succeeds. A missing, duplicate, self, or non-default target is rejected.

Event `.12` clears the target's stale flag before staging. It can also be used
for cleanup after an interrupted request; `.10` independently clears stale
flags and `.11` performs unconditional cleanup.

The reusable effect is:

```text
ogas_grant_diplomatic_dispute_cb_effect = yes
```

Its current country scope is actor A and its target is
`event_target:ogas_diplomatic_dispute_target` (B). The CB duration is fixed at
`360` game days, the agreed one-year value for Stellaris' 360-day calendar. A
different duration is not accepted by this integration; an initial cap must
reject other values instead of passing them into the mod. The effect accepts
ordinary actors, including OGAS-managed AI countries, and rejects duplicate
grants, missing or invalid targets, absent communications, and a current war.

The effect contains no interpolated diagnostic `log` statements. It grants no
broad or automatic CB and does not declare war by itself.

## AI and war goal

The native `declare_war` request supplies the exact
`wg_ogas_enforce_demands` key, so its explicit selection does not depend on the
war goal's `ai_weight`. That weight remains zero to gate vanilla autonomous AI
goal selection. There is no `is_ai = no` condition, no on_action grant, and no
monthly or automatic declaration path.

The interface sprite `GFX_wg_ogas_enforce_demands` references the installed
vanilla `diplomacy_opinion.dds` texture; no graphics asset is copied into the
companion. The goal definition has no unsupported `icon` rule field.
It uses ordinary war declaration,
exhaustion, occupation, and peace offers. It is not a total war, has no
peace-offer lock, and performs no custom territory or resource transfer on
acceptance.

## Packaging boundary

The checked-in `stellaris_mod` directory is the existing legacy construction
carrier development tree, not the new diplomacy companion distribution. Its
descriptor and carrier content remain unrelated legacy files. Do not distribute
the raw directory as `OGAS Diplomacy Runtime`.

`scripts/release/build_diplomacy_mod.py` builds the companion from an explicit
allowlist containing:

- `common/casus_belli/00_ogas_diplomatic_dispute.txt`
- `common/war_goals/00_ogas_diplomatic_dispute.txt`
- `common/scripted_effects/ogas_diplomatic_dispute_effects.txt`
- `events/ogas_diplomatic_dispute_events.txt`
- `interface/ogas_diplomatic_dispute.gfx`
- `localisation/english/ogas_diplomatic_dispute_l_english.yml`
- `localisation/simp_chinese/ogas_diplomatic_dispute_l_simp_chinese.yml`
- a newly generated descriptor

The fresh descriptor must use the companion name `OGAS Diplomacy Runtime`,
`version="<OGAS release version>"` (from `iag.__version__`, currently `0.6.0-alpha.5`), and `supported_version="4.5.*"`. The helper must not
copy the legacy carrier events, edicts, on_actions, static modifiers, solar
system initializers, or carrier effects into the companion package.

## Validation and limits

Offline tests parse the definitions with the repository's local CWTools bridge
and check the event structure, fixed 360-day grant, managed-AI-compatible actor
scope, zero AI weight, vanilla icon reference, peace settings, localization
keys, packaging boundary, and absence of automatic declaration hooks. Syntax
and contract tests cannot prove that the installed game accepts a live grant,
CB expiry, declaration UI, exhaustion, or peace flow. Separate real 4.5.2 Linux
Headless runs on 2026-10-23 have confirmed the targeted 360-day CB and exact war
goal for both a player actor and a managed AI actor, with the selected player
unchanged. The pinned evidence and full integration scenario are documented in
`docs/runtime/NATIVE_DIPLOMACY_WAR_BOUNDED_4_5_2.md` in the OGAS source checkout.
The launcher installs the packaged companion into an isolated HOME before the
engine starts. The offline MOD tests themselves launch no game.
