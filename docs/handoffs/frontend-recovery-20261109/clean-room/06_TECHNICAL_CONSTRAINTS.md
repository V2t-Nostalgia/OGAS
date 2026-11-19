# Technical Constraints

This chapter attributes existing constraints; it establishes no new architecture
or implementation mandate for the resumed work.

## Historical constraints

The 2026-10-26 contract specified Electron 45, sandboxed renderer, context
isolation, no Node access and privileged operations through preload. The Bridge
web root was served through ogas://app, with relative asset URLs. It specified
plain JavaScript ES modules/HTML/CSS, no renderer build step, npm dependencies,
CDN or external renderer network access. Desktop packaging dependencies are
distinct from that renderer restriction. Windows was primary and Linux was a
development target. [S01 section 3]

The contract specified localized strings, complete English and core Simplified
Chinese with English fallback; backend messages retained their actual text.
It specified strict script CSP, no eval/inline scripts/event attributes, with
inline styles allowed. Fonts were local or system. [S01 section 3]

Player observation was limited by identity and fog of war. Other managed
empires' configuration did not authorize private inspection. API keys were
write-only. Execution required grants and native authority; session
administration belonged to the authenticated desktop operator rather than AI
models. Truth tiers and unknown-outcome non-replay were explicit constraints.
[S01 sections 1-2, 5]

The original creator's ownership boundary was bridge/**, while Main/Preload and
Python belonged to the parent integrator. This describes the old collaboration,
not an assignment or directory mandate from this audit for a new session.
[S01 section 11]

The operator's current source-access ruling supersedes any reading of that
historical ownership split as a current Codex permission boundary. Opus is
authorized to read, modify, extend and continue all of `apps/desktop/bridge/**`.
Reading and interface inspection of `apps/desktop/src/**` are permitted; whether
modification is needed depends on the actual integration boundary. Related
Backend Bridge and Python interfaces may be read to understand actual contracts.
Only `apps/desktop/renderer/**` is the isolated Legacy Renderer, excluded as a
design or implementation reference for this continuation. These are the
operator's permissions, not new Codex requirements or implementation choices.
The work continues the October 26 Bridge reconstruction rather than restarting
clean-room reconstruction. [S17]

## Current runtime facts

Electron settings enable contextIsolation/sandbox/webSecurity and disable
nodeIntegration, webviewTag and insecure content. New-window requests are denied.
Permission requests/checks are denied by Main. Static serving checks the custom
scheme/host and path containment; user packs have script-src none. [S06]

Current CSP is self-origin by default, script self, style self plus inline,
image/media self plus data/blob, font self plus data, connect self, worker self
plus blob, object none, base-uri none, form-action none and frame-ancestors none.
These inspected settings are not a penetration-test result. [S06 security.js]

Backend startup uses a JSON ready handshake; Main holds the bearer token.
Development launches Python, packaged mode searches for the bundled backend
executable. Main's ordinary startup timeout is 120 seconds with maxRestarts=3;
request timeout is separately bounded. Backend normal startup starts the
scheduler unless --no-scheduler. Creating PlatformService can create directories,
stores and activate modules. It is not a purely read-only validation action.
[S06-S09]

Current native composition accepts an explicit native-play config or one in the
platform data directory. Main does not pass an explicit native-play path in its
ordinary launch arguments; the default data-directory lookup remains relevant.
The presence of these mechanisms is not proof of a configured live session.
[S06 backendCommand; S09 constructor]

GameDate uses twelve 30-day months. Session/timeline, country identity,
authorization, candidate legality, submitted intent and verified effect remain
separate concepts. Historical game execution and internal-domain recording are
not interchangeable. [S01 section 5.7; S08; S14]

## Packs and platform limits

The existing container is ogas-pack/1: kind theme/cinematic; id, name, version,
optional author/description and relative entry. Manager bounds are 64 MiB and
2000 entries. Allowed pack files are JSON, CSS, common raster/SVG images, audio,
fonts, TXT and Markdown, not JavaScript. User packs live under userData/packs;
builtin packs live under the Bridge pack directory. Main's picker accepts ZIP
or a directory's manifest.json; the latter represents a folder install.
[S01 section 4.5; S12; S06 packs.js]

The desktop configuration targets Windows x64 NSIS, includes Bridge assets and
expects prebuilt backend/optional-module resources in dist. Presence of build
configuration does not establish that those resources are fresh or complete.
[S06 package.json]
