# Historical Design Reference

This chapter preserves the semantic content of Claude's `DESIGN.md`, the
historical contract and the surviving design data. It does not prescribe a
future visual solution. Product requirements, creator choices, implementation
facts and unresolved differences are labelled separately. [S01-S03, S10-S12]

The current continuation retains Claude's existing Bridge code, visual assets,
design documents, logic and tests as available development foundations. The
operator expressly authorizes Opus to read, modify and extend all of
`apps/desktop/bridge/**`; the historical clean-room separation concerns the
Legacy Renderer at `apps/desktop/renderer/**`, not this independently developed
Bridge work. This is a current operator ruling, not an attributed historical
Claude decision. It does not require a new design or a restart. [S17]

## Historical product requirements

The semantic contract reserved visual and interaction decisions for the frontend
creator. It required truthful data and evidence distinctions; player-viewpoint
maps; no fabricated readiness; a save/identity entry flow; skippable startup
bound to real progress; read-only lost-link behavior; separate event read and
acknowledgement; data-only theme/cinematic packs; localization; and bounded
background rendering. These requirements predate this audit. [S01]

## Two interface eras and information architecture

**Historical Design Decision [S02 sections 1-2].** The Terminal is a stern,
monochrome central computer for login and startup. The Bridge is a lit command
deck. A celestial body outside the hull supplies the direction, temperature,
reflections and rhythm of the theme. The startup cinematic is the transition
between the two eras.

Design principles were truth before ornament, distinct evidence tiers, stable
page geography, slow asynchronous ambience and visible reasons for disabled
controls. Decorative stars belong behind the hull, not inside the real-data map.

The Crown top band contains empire, game date, posture, connection/last sync,
celestial switch, events and communications. A left Helm rail contains Overview,
AI Command, Military, conditional Diplomacy, Modules and Settings. The main
viewport is routed. Comms and events occupy right-hand sheets; toasts sit at
bottom-right. A dimming veil represents connection loss.

Historical routes are overview, command with optional role, military, diplomacy
with optional tab, modules, settings with optional section, and events. Settings
sections are appearance, cinematic, sound, overlay, performance, empires,
session, language and advanced. Developer Mode was off by default.

Overview uses a stable grid: brief across the upper-left/middle, assets at left,
map in the middle, attention at upper-right and government below it. The brief
shows posture, wars, date, freshness and governance. Assets show resources,
research, military and territory. Peace expands economy and compacts military;
war reverses emphasis without reordering. Government stations show department
state, model and plan progress. Attention is severity-ordered and linked.

AI Command was designed as roster, conversation and PlanBook/evidence, sharing
conversation state with the drawer. Military was a roster, pan/zoom theatre map
and inspector/planner. Its proposed interaction traversed start, objective,
observed-lane route, flanks, power/weights, groups and preview/confirmation.
Diplomacy used counterparts and Correspondence/Meetings/Joint documents/Archive,
with kind, recipients, content and preview/confirmation in the composer.
These are documented design decisions, not implemented-page claims.

## Celestial themes

**Historical Design Decision [S02 section 3].**

| Property | Blue-White Star | Yellow Star | Black Hole |
|---|---|---|---|
| Described direction | Upper-right, 300 degrees | Lower-left, 145 degrees | Radial/lensed ring |
| Temperature | About 9500 K | About 5200 K | About 3000 K |
| Character | Cold white/cyan | Warm gold | Ember on near-black |
| Reflection | High/crisp | Medium/soft | Very low/slow |
| Shadow | Short/hard/down-left | Long/warm/up-right | Deep/centered vignette |
| Atmosphere | Sparse bright stars/thin cyan nebula | Dusty amber nebula/more stars | Few stars/accretion ring/gravitational vignette |
| Sheen / breath | 14 s / 24 s | 18 s / 30 s | 40 s / 60 s |
| Sound | Airy high pad | Warm low pad | Almost-silent sub drone |

Light-related tokens describe a vector, color, reflectivity and shadow length.
The design associates lit edges with the light direction and shadows with the
opposite direction. It is not a requirement for a new component architecture.

**Verified Current Fact [S12].** Three builtin theme manifests and content files
exist, with schemas `ogas.theme/1`. Their data groups are celestial, light,
palette, surface, atmosphere, motion and sound. Actual light angles are 40 and
225 degrees, not the prose table's 300 and 145. Black Hole is radial with null
from_deg. Actual reflections are 0.62/0.42/0.18; shadow lengths 16/22/28; blur
12/12/10; radii 3. Temperatures and sheen/breath periods match the table. Palette
data separately represents text, signal, success, caution, alert, uncertain,
recorded and pending states. No judgment about which angle convention is right
is established here.

## Typography, components and evidence styling

**Historical Design Decision [S02 sections 4-5].** System UI typography uses
Bahnschrift, Segoe UI Variable Text/Segoe UI, Inter/Noto Sans and system fallbacks;
CJK fallback includes Microsoft YaHei, PingFang SC and Noto Sans CJK SC. Data uses
Cascadia Mono, JetBrains Mono, Consolas or DejaVu Sans Mono with tabular numbers.
No bundled fonts were selected. Display labels are condensed, uppercase and
tracked at 0.14em; quiet titles contrast with prominent data. Terminal text is
monospace/phosphor. Root sizing was clamp(13px, 0.55vw + 7px, 17px), spacing in rem.

Components include translucent consoles with directional edges/shadows/sheens;
8-pixel status lamps; glyph-plus-word evidence chips; numeric progress meters;
underlined fields with inline errors; composer steppers; right-hand sheets;
countdown toasts; and explicit loading, empty, unavailable and error states.
The documented chips distinguish response (diamond), plan (square), submitted
(outward arrow), accepted (half circle), verified (filled circle), recorded
(filled diamond), uncertain (question mark) and failed (cross). Accepted was
explicitly excluded from the visual success category.

**Current fact [S10].** Overview uses raw research points, not a percentage
meter. Research's generic mention in the original Meter design does not supply
a verified research denominator.

## Motion and sound

**Historical Design Decision [S02 sections 6-7].** Slow ambience has 10-90 second
cycles, stars twinkle asynchronously in roughly 3-11 seconds, nebulae breathe,
console sheens sweep and the black-hole disk rotates. Hovers use 120-180 ms,
sheets 240-320 ms and easing cubic-bezier(.2,.7,.1,1). Lost-link illumination
transitions from 1 to 0.38 in 3 seconds and restores over 2.4 seconds. Reduced
motion removes ambience and substitutes fades. Startup progresses from silence,
beep, cursor and real typed progress to the awakening transition.

Web Audio synthesis was selected: an 880 Hz square-wave terminal beep, filtered
noise relay ticks and step-status tones; Bridge glass-like sine/FM tap, confirm,
deny, toast, retract, alert, open, close, dim and restore cues. Volumes are master,
interface and ambience plus mute. Packs may supply cue files.

**Verified Current Fact [S12].** The official cinematic uses `ogas.cinematic/1`:
600 ms silence, 160 ms 880 Hz tone, 420 ms cursor, identity/save/date text, three
log lines, a progress step waiting for ready, and a 1400 ms awakening transition.
The progress dependency is distinct from decorative duration. These data files
exist; cinematic behavior was not graphically replayed in this audit.

## Performance, accessibility and layout

**Historical requirements/decisions [S01 sections 3, 8; S02 sections 8-9].**
The target included Windows and Linux development, 1280x720 through 1440p/4K,
scaling 1-3 and multiple monitors. Design called for on-demand map rendering,
geometry caching, a star canvas and low-resolution celestial background,
quality auto/high/medium/low, an animated-background switch and reduced-motion
support. Data polling is independent of animation; hidden polling slows by
1.5 times, rather than stopping governance observation.

Keyboard design includes native controls, nav semantics, visible focus,
g-o/g-c/g-m/g-d/g-s navigation, Escape dismissal, Ctrl+J communications and
map arrows/plus/minus/zero. The design states a 4.5:1 text contrast target.
No new measured contrast, screen-reader or multi-monitor acceptance is claimed.

Current ambience code caps high/medium/low at 30/20/12 FPS, uses 8 FPS unfocused
(the design says 10), and stops its animation loop when hidden. Current sound
suspends after a hidden transition. The cinematic still has a hidden timer;
these mechanisms are not a measured near-zero whole-application CPU result.
Current main-window minimum dimensions are 1000x640. [S06, S11]

## Surviving assets and undecided details

The tree contains terminal.css, bridge.css, English and core Simplified Chinese
catalogs, SVG/icon definitions within the reconstructed code, synthesized sound
logic, three theme data packs and one official cinematic pack. No old renderer
code or copied assets are embedded in this package. The historical originals
remain in the repository. [S10-S12]

The absent page/overlay implementations and missing PACKS.md do not acquire
design completion merely from matching CSS or localization keys. Q8-Q10 in
QUESTIONS remain assumptions. The original clean-room brief is represented by
the contract's explicit independence from earlier visuals; a complete original
conversation archive was not established. Code, recovery archives and screenshots
were not bundled with this reference package; that packaging fact does not
restrict Opus's authorized access to the existing Bridge. The latest operator
ruling distinguishes that Bridge from the isolated Legacy Renderer. [S17]
