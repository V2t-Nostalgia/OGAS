# OGAS Bridge — Design System

The bridge is the player's command deck for one empire. It is built as a
lit physical space: a celestial body outside the hull lights every console,
and that light — its direction, temperature, reflections and rhythm — is the
theme. Two eras exist and never mix: the **Terminal** (login + startup,
stern monochrome central computer) and the **Bridge** (everyday futuristic
workspace). The startup cinematic is the only place where one becomes the
other.

## 1. Principles

1. **Truth before ornament.** Every number, map point, lamp and receipt comes
   from a contract route. Missing data is shown as missing (`—`, "not in
   save", "route unavailable"), never filled. The galaxy map draws only what
   `bridge/galaxy` returns. Decorative background stars are clearly ambient
   (tiny, faint, behind the hull) and never appear inside a map frame.
2. **Truth tiers are visual tiers.** Response → Proposal → Submitted →
   Accepted → Verified / Recorded, plus Uncertain and Failed, each have a
   distinct glyph + word + color. "Accepted" is never drawn with the success
   color.
3. **Stable geography.** Pages never rearrange themselves; emphasis changes
   by expanding/compacting sections in place.
4. **Alive, not noisy.** Ambient motion is slow (10–90 s cycles), asynchronous
   and stops entirely when the window is hidden.
5. **Authority is visible.** Any disabled control says why (no live session,
   empire not delegated, model not configured, not the chairman, …).
   Read-only planning mode is a global caution chip in the crown (reason →
   Settings › Launch Stellaris); actions that reach the live game (`live` /
   `game` action classes) are disabled with that reason.

## 2. Information architecture

```
Login terminal ─► Startup sequence ─► Bridge
                                      ├─ Crown (top band): empire · game date · posture ·
                                      │   link lamp + last sync · celestial switch · events · comms
                                      ├─ Helm rail (left): Overview · AI Command · Military ·
                                      │   Diplomacy (only when counterparts exist) · Modules · Settings
                                      ├─ Viewport (routed page)
                                      ├─ Comms drawer (right, summonable: Ctrl+J / crown button)
                                      ├─ Event center (right sheet) + toast stack (bottom right)
                                      └─ Link veil (dimming + read-only banner when lost)
```

Routes (hash): `#/overview`, `#/command[/role]`, `#/military`,
`#/diplomacy[/tab]`, `#/modules`, `#/settings[/section]`, `#/events`.
Settings sections: appearance, cinematic, sound, overlay, performance,
empires, session, launch (Launch Stellaris: session mode, preflight, launch outcome),
playsets (Mod playsets: list, load-order editor, Launcher import, dlc_load.json restore),
language, advanced (Developer Mode lives here, off by
default; when enabled it adds capability catalog, rules query, raw ledger,
backend logs and raw payload inspection).

### Overview (empire-first)
Grid with fixed areas:
```
 brief   brief   attention
 assets  map     attention
 assets  map     government
```
1. **Brief** — posture (peace/war/unknown), wars + opponents, game date,
   observation freshness, governance (delegated / autonomy / execution
   authority).
2. **Assets** — economy (stockpile + monthly net), research fields,
   military (power, fleets), territory. In peace the economy block is
   expanded and military compact; in war the reverse. Order never changes.
3. **Map** — the empire's known space (`bridge/galaxy`), owned systems lit,
   fleets as chevrons, hostile fleets in alert color.
4. **Government** — departments as stations: state lamp, model, active plan
   progress, last activity; Research shown as a deterministic system.
5. **Attention** — `overview.attention` items, sorted by severity, each
   linking to its route.

### AI Command
Department roster | conversation | PlanBook & evidence. The side drawer is
a second view of the same conversation store (`js/logic/conversation.js`).
A job's tick result is rendered as an outcome card split by truth tier.

### Military
Operations / army groups / fleets | pan-zoom theatre map | inspector &
planner. Operation drafting: start system → objective → spearhead route
auto-routed along observed hyperlanes (waypoints adjustable) → left/right
flank systems → power and weights → army groups → preview → confirm.
Truth ladder legend: *planned → accepted → arrived → controlled* ("accepted
is not arrived; arrival is not control; control is not victory").

### Diplomacy
Counterparts | Correspondence · Meetings · Joint documents · Archive |
detail / composer. Composer is a 4-step flow (kind → recipients → content
→ preview & confirm). Private notes fan out into one bilateral note per
recipient, stated explicitly in the recipient step and preview.

## 3. Light model per celestial body

Each theme defines a light source outside the hull:

| Token | Blue-White Star | Yellow Star | Black Hole |
|---|---|---|---|
| light direction (from) | upper-right, 300° | lower-left, 145° | none: lensed ring, light pulled toward center |
| color temperature | ~9 500 K, cold white-cyan | ~5 200 K, warm gold | ~3 000 K ember on near-black |
| panel reflection | high, crisp sheen | medium, soft sheen | very low, slow |
| shadows | short, hard, cast down-left | long, warm, cast up-right | deep, centered (vignette) |
| atmosphere | sparse bright stars, thin cyan nebula | dusty amber nebula, more stars | very few stars, accretion ring, gravitational vignette |
| rhythm | sheen 14 s, breath 24 s | sheen 18 s, breath 30 s | sheen 40 s, breath 60 s |
| ambience sound | airy high pad | warm low pad | sub drone, almost silent |

CSS receives the light as `--light-x / --light-y` (unit vector toward the
light), `--light` (color), `--reflect` (0–1), `--shadow-len`. Panel edges
use a gradient whose angle follows the light, so the lit edge of every
console moves with the theme; shadows are cast away from the light.

## 4. Typography

- UI: `Bahnschrift, "Segoe UI Variable Text", "Segoe UI", Inter, "Noto Sans",
  system-ui` + CJK fallbacks (`Microsoft YaHei`, `PingFang SC`,
  `Noto Sans CJK SC`). System fonts only — nothing bundled.
- Display (page titles, section labels): same family, condensed stretch,
  uppercase, +0.14em tracking, small sizes. Titles are quiet; data is loud.
- Data: `"Cascadia Mono", "JetBrains Mono", Consolas, "DejaVu Sans Mono"`,
  tabular numerals for dates, quantities and ids.
- Terminal era: monospace only, no color other than phosphor. The startup cinematic
  is uppercase; the start console (continue / new game / empire designer) is sentence
  case so file and empire names read as written. Its primary action is the inverted block.
- Scale: root size `clamp(13px, 0.55vw + 7px, 17px)`; all spacing in rem.

## 5. Components

- **Console** (panel): translucent hull fill, 1 px lit edge following the
  light angle, cast shadow, slow light sheen pseudo-element (paused when the
  ambience is paused or quality is low). Header = label with a short light
  bar on the light side.
- **Lamp**: 8 px status light (ok / caution / alert / uncertain / idle / off).
- **Tier chip**: glyph + word: `◇ response`, `▣ plan`, `↗ submitted`,
  `◐ accepted`, `● verified`, `◆ recorded`, `? uncertain`, `✕ failed`.
- **Meter**: thin progress bar with numeric label (plan done/total, research).
- **Field**: underline inputs on hull; focus = light edge; errors inline.
- **Stepper**: numbered flow for composers/planners.
- **Sheet**: right side panel (events, drawer).
- **Toast**: compact card, countdown bar, retracts into the event button.
- **Empty / loading / unavailable / error** states are explicit components:
  loading = scanning hairline; unavailable = dashed frame with reason;
  error = alert edge with verbatim backend message.

## 6. Motion

- Ambient: star twinkle (asynchronous per-star periods 3–11 s), nebula
  breathing (opacity/scale on the compositor), panel sheen sweep, black-hole
  disk rotation (CSS transform, compositor). All stop when the window is
  hidden/minimized; reduced to 10 fps when unfocused.
- Interaction: 120–180 ms ease-out for hovers, 240–320 ms for sheets,
  `cubic-bezier(.2,.7,.1,1)`.
- Link dimming: `--illum` (registered custom property) transitions over 3 s
  from 1 → 0.38; ambient motion amplitude follows; restore over 2.4 s.
- Startup: silence → beep → cursor → typed lines (real progress) →
  awakening (phosphor blooms into light, terminal dissolves, bridge fades in
  from the light direction).
- `prefers-reduced-motion` (or the preference override) removes ambient
  motion and replaces transitions with fades.

## 7. Sound

Synthesized with Web Audio; theme packs may supply files per cue.
- Terminal era: square-wave beep (880 Hz), relay ticks (filtered noise
  bursts) per printed line, status tones per startup step state.
- Bridge era: glassy sine/FM cues — `tap`, `confirm`, `deny`, `toast`,
  `retract`, `alert`, `open`, `close`, `dim`, `restore`; theme ambience pad.
- Volumes: master / interface / ambience; muted state; the AudioContext is
  suspended when hidden.

## 8. Performance

- One ambience canvas for stars (dirty-rect twinkle), one static
  low-resolution canvas for nebula/celestial body, compositor-only CSS
  animations for breathing/rotation/sheen.
- Galaxy map renders on demand only (no idle rAF): geometry cached by
  `geometry_key`, static layer re-rendered only on view transform change.
- Quality levels: auto / high / medium / low; animated background switch.
- Data polling uses timers independent of animation frames; hidden windows
  slow polling by 1.5× only.

## 9. Accessibility

Keyboard: every control is a native button/input; helm rail is a
`nav` list; `g o / g c / g m / g d / g s` go-to shortcuts; Esc closes sheets;
Ctrl+J toggles the comms drawer; map supports arrows / + / − / 0. Visible
focus ring in the light color. Contrast: text tokens ≥ 4.5:1 on hull in all
three themes (Black Hole uses a raised ink level to stay readable).
