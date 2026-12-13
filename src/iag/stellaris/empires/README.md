# `iag.stellaris.empires` — configured empires, Phase 1 (Headless)

Route A + D1 of `R-T-015`: write `user_empire_designs_v3.4.txt` with
`spawn_enabled=always` into an isolated Headless HOME, put the player design in
the player slot with `HEADLESS_NG_EMPIRE`, and identify every configured empire
in the opening save by fingerprint.

- `models.py` — `ConfiguredEmpireSpec`, `ConfiguredCampaignSpec`,
  `GalaxySetupSpec` (`ogas.configured_campaign.v1`). Designs only; no model
  routing or secrets. Only fields exercised by the T-015 4.5.4 experiments.
- `serializer.py` — the 4.5.4 design file and Headless `settings.txt`;
  byte-identical to the hand-written T-015 `e1b` file (tests).
- `validator.py` — offline pre-validation through `iag.rules.RuleService`
  (ethics, authorities, government types, civics, origins, species classes,
  defines, scripted triggers) plus `map/setup_scenarios` and
  `prescripted_countries` read from the same load plan with the same CWTools
  parser. Undecidable checks are listed in `unchecked`.
- `fingerprint.py` — design fingerprint, 4.5.4 save country profiles and the
  hard-field / drift comparison (drift = R-T-015 ruling 5 normalisations).
- `resolver.py` — `resolve_campaign(campaign, save)` → immutable
  `spec_id → country_id` bound to the save SHA-256 and a content world hash
  (`ogas.configured_empire_bindings.v1`). Any miss or collision fails the whole
  resolution and yields no mapping.

The Headless driver is
`services/stellaris_native_runtime/tools/configured_campaign.py`
(`prevalidate` / `generate` / `resolve`). Phase 2 (Platform, Harness, native
claim) and the Windows desktop design-file coexistence are not implemented.
