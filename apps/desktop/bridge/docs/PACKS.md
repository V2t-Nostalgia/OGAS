# OGAS packs — celestial themes and startup sequences

A **pack** is a folder of data — JSON, images, sounds, fonts and optional CSS.
Packs never contain code: scripts are never loaded from a pack, and every value
is validated before use. The three official themes and the official startup
sequence are ordinary packs (`bridge/packs/`), loaded by the same code as
community packs.

There are two independent kinds of pack:

| Kind | What it changes | Chosen in |
|---|---|---|
| `theme` | The celestial body lighting the bridge: palette, light direction, reflections, shadows, starfield, nebulae, ambient rhythm, interface sounds | Celestial icon (top-right corner of the bridge) and **Settings › Appearance & themes** |
| `cinematic` | The startup sequence after you confirm your empire: terminal style, text, tones, images, sounds | **Settings › Startup** |

A theme and a startup sequence are chosen separately, so any theme can be
paired with any startup sequence.

## Installing, switching, removing

1. **Settings › Appearance & themes › Install a theme…** (or **Settings ›
   Startup › Install a startup sequence…**).
2. Choose either a `.zip` of the pack or the `manifest.json` inside a pack
   folder. A zip can hold the files at its root or inside a single top-level
   folder.
3. The pack shows up straight away, with no restart. **Apply** switches to it
   now; **Make default** applies it at every launch. The celestial icon in the
   top-right corner of the bridge switches between installed themes at any
   time. The in-game overlay follows whichever theme the bridge is showing.
4. **Remove** deletes a community pack. Official packs cannot be removed.

A pack that fails validation is listed with the reason (e.g. *Cannot be used:
manifest.version*) and cannot be applied. Limits: 64 MiB and 2,000 files per
pack.

## Folder layout

```
my-red-giant/
  manifest.json        required
  theme.json           the entry named by the manifest
  extra.css            optional (themes only)
  sounds/hum.ogg       optional assets referenced by relative path
```

Allowed file types: `.json .css .png .jpg .jpeg .webp .svg .gif .ogg .mp3 .wav
.woff2 .woff .ttf .otf .txt .md`. Paths inside a pack are relative and use `/`;
they may not start with `/`, contain `..` or name a URL scheme.

## manifest.json

```json
{
  "format": "ogas-pack/1",
  "kind": "theme",
  "id": "red-giant",
  "name": "Red Giant",
  "version": "1.0.0",
  "author": "Your name",
  "description": "A swollen red giant filling the starboard view: low, heavy, ember light.",
  "entry": "theme.json"
}
```

| Field | Rule |
|---|---|
| `format` | exactly `ogas-pack/1` |
| `kind` | `theme` or `cinematic` |
| `id` | 3–64 characters: lowercase letters, digits and hyphens; starts and ends with a letter or digit. Installing a pack with the id of an installed community pack replaces it; the ids of official packs cannot be reused. |
| `name` | up to 80 characters, shown in Settings |
| `version` | semantic version, e.g. `1.0.0` |
| `author`, `description` | optional text |
| `entry` | relative path to the `.json` content file |

## Theme content (`"schema": "ogas.theme/1"`)

Every section is optional. A missing or invalid value falls back to the
default (shown in brackets) and is reported as a warning. Only a wrong
`schema` or an unsafe `css` path makes a theme unusable.

Colours accept `#rgb`, `#rrggbb`, `#rrggbbaa`, `rgb()/rgba()` and
`hsl()/hsla()` with plain numbers only (no `var()`, `url()` or expressions).

### `celestial` — what is out there
| Key | Values |
|---|---|
| `body` | `star`, `blackhole`, `custom` [`star`] |
| `icon` | corner icon: `star`, `sun`, `blackhole`, `ring`, `dot` [`star`] |
| `hue` | colour used for the icon and preview swatch |

### `light` — how it lights the bridge
| Key | Values |
|---|---|
| `from_deg` | direction the light comes from, 0–360° clockwise from the top of the screen [40]; `null` = radial light from all around (used by Black Hole) |
| `color` | colour of the light on edges, reflections and nebula illumination [`#dceeff`] |
| `temperature_k` | 1000–40000 [9000]; descriptive, used by sound and future effects |
| `intensity` | 0–2 [1] |

### `palette` — interface colours
`void`, `void_2` (deep background), `hull`, `hull_strong` (glass surfaces),
`edge` (hairlines), `ink`, `ink_2`, `ink_3` (text, strongest to quietest),
`signal`, `signal_2` (interactive accent), and the truth colours `ok`,
`caution`, `alert`, `uncertain`, `recorded`, `pending`.

Keep the truth colours distinct from each other and readable on `void`:
players tell *accepted* from *verified* and *failed* by them. Keep `ink` at a
contrast of at least 7:1 against `void`, and `ink_3` at 4.5:1 or more.

### `surface` — glass and metal
| Key | Range [default] |
|---|---|
| `reflection` | 0–1 [0.5] strength of reflections and edge highlights |
| `sheen_s` | 4–240 s [16] period of the slow light sweep across consoles |
| `blur_px` | 0–40 [12] background blur behind glass |
| `shadow_len` | 0–80 px [16] shadow length, cast away from the light |
| `shadow` | shadow colour [`rgba(0,3,10,0.55)`] |
| `radius_px` | 0–16 [3] corner radius |

### `atmosphere` — the space beyond the glass
| Key | Range [default] |
|---|---|
| `stars.density` | 0–2 [0.6] |
| `stars.brightness` | 0–1.5 [0.9] |
| `stars.twinkle_s` | `[min, max]` seconds per twinkle [3, 9]; stars twinkle independently |
| `stars.tint` | up to 6 colours [`["#ffffff"]`] |
| `nebulae` | up to 6 `{x, y, r, color, alpha}`; `x`/`y` in screen fractions (−1…2), `r` 0.02–2, `alpha` 0–1 |
| `body` | the visible celestial body, or omit it to keep the source off-screen (see below) |
| `vignette` | 0–1 [0.3] |
| `breath_s` | 4–300 s [26] period of the slow nebula breathing |

`body` for a star: `{"type": "star", x, y, radius (0.005–0.5), color, halo,
halo_r (0.05–3), intensity (0–2)}`.
`body` for a black hole: `{"type": "blackhole", x, y, radius (0.01–0.5), disk,
lensing, tilt (0.05–1), rotation_s (20–3600), intensity (0–2)}`.

### `motion`
`tempo` 0.25–3 [1]: values below 1 slow down every ambient rhythm (Black Hole
uses about 0.6).

### `sound`
| Key | Values |
|---|---|
| `ambience` | synthesized drone: `root_hz` 20–880 [98], `spread` 0–1, `brightness` 0–1, `gain` 0–1 |
| `ui` | interface cues: `timbre` `glass`, `warm` or `deep`; `pitch` 0.25–4 [1] |
| `files` | optional recorded sounds replacing synthesized interface cues, e.g. `{"confirm": "sounds/ok.ogg", "alert": "sounds/alarm.ogg"}`. Cue names: `tap`, `hover`, `open`, `close`, `confirm`, `deny`, `toast`, `retract`, `alert`, `dim`, `restore`, `awaken`. Files: `.ogg`, `.mp3` or `.wav`. The ambient drone itself is always synthesized from `ambience`. |

Sound always respects the player's volume settings and pauses while the window
is hidden.

### `css` and `fonts` (advanced)
`"css": "extra.css"` adds a stylesheet after the theme's custom properties are
set. It may refine surfaces, but must not hide information or change layout;
packs that do so may break with future bridge versions.

`"fonts": [{"family": "Orbitron Pack", "src": "fonts/display.woff2", "weight":
"400", "role": "display"}]`: up to 6 fonts; `role` is `ui`, `display` or `mono`.
A pack font goes first in that role's font stack, with the system fonts after
it as fallbacks.

### Worked example: *Red Giant*

`manifest.json` as above, and `theme.json`:

```json
{
  "schema": "ogas.theme/1",
  "celestial": { "body": "star", "icon": "sun", "hue": "#ff7a4a" },
  "light": { "from_deg": 110, "color": "#ff9a6a", "temperature_k": 3400, "intensity": 0.95 },
  "palette": {
    "void": "#080303", "void_2": "#1a0906",
    "hull": "rgba(34, 12, 8, 0.7)", "hull_strong": "rgba(48, 18, 12, 0.93)", "edge": "rgba(255, 150, 120, 0.17)",
    "ink": "#fff0ea", "ink_2": "#e2b8a8", "ink_3": "#b08a7c",
    "signal": "#ff9a6a", "signal_2": "#ffd2b8",
    "ok": "#9fe39a", "caution": "#ffc35a", "alert": "#ff5f6d", "uncertain": "#d3a8ff", "recorded": "#a3c4ff", "pending": "#f0c8b4"
  },
  "surface": { "reflection": 0.38, "sheen_s": 22, "shadow_len": 26, "shadow": "rgba(14, 2, 0, 0.62)" },
  "atmosphere": {
    "stars": { "density": 0.5, "brightness": 0.8, "twinkle_s": [5, 12], "tint": ["#ffe8e0", "#ffffff"] },
    "nebulae": [ { "x": 1.0, "y": 0.5, "r": 0.9, "color": "#b5321a", "alpha": 0.22 } ],
    "body": { "type": "star", "x": 1.12, "y": 0.42, "radius": 0.22, "color": "#ffb08a", "halo": "#ff5a2a", "halo_r": 1.4, "intensity": 0.9 },
    "vignette": 0.34,
    "breath_s": 40
  },
  "motion": { "tempo": 0.75 },
  "sound": { "ambience": { "root_hz": 65, "spread": 0.35, "brightness": 0.3, "gain": 0.5 }, "ui": { "timbre": "warm", "pitch": 0.85 } }
}
```

Zip the folder (or choose its `manifest.json`) and install it from **Settings
› Appearance & themes**. The star sits just off the right edge of the screen
(`x` 1.12), so its glow and the light from 110° reach the bridge while the disc
itself stays out of view.

## Startup sequence content (`"schema": "ogas.cinematic/1"`)

Print steps may include an optional `text_key` referencing a Bridge message
catalog key. The official sequence uses this for English/Chinese localization;
`text` remains the fallback for unsupported keys/languages. Existing community
packs need no changes. Game variables are substituted after translation, and
the same timing/readiness validation applies.

The startup sequence plays after you confirm your empire. It is cosmetic: the
application owns the real connection and readiness. A sequence **cannot fake
progress or delay startup**:

* The `progress` step waits for the platform's real initialization events and
  prints them. If the platform cannot report them, it says so; it never prints
  *READY* before the platform is ready. A sequence without a `progress` step
  gets one added automatically, and only one is allowed.
* Decorative time (silences, tones, typing, images, the final transition)
  is limited to 5 seconds in total. Longer sequences are rejected.
* The `transition` step must come last (one is added if missing).
* Players can skip the sequence at any time with **Esc**, or turn it off in
  **Settings › Startup**. Real connection errors are always shown plainly
  instead of the sequence.

### `style`
`background`, `foreground`, `dim`, `alert` (colours), `glow` 0–1, `scanlines`
0–0.5, `uppercase` (true/false), `font` `mono` or `sans`.

### `steps` (1–64, played in order)
| Type | Fields |
|---|---|
| `silence` | `ms` 0–3000 |
| `tone` | `wave` (`sine`, `square`, `triangle`, `sawtooth`), `hz` 20–8000, `ms` 10–1500, `gain` 0–1, `sweep_to` (hz, optional), `wait` (true: the next step waits for the tone) |
| `sound` | `src` (`.ogg/.mp3/.wav` in the pack), `ms` time to wait 0–3000, `gain` |
| `cursor` | `ms` 0–2000, `blink_ms` 120–1200 |
| `print` | `text` ≤ 240 characters, `cps` characters per second 20–4000, `sound` `tick`/`none`, `style` `title`/`normal`/`dim` |
| `image` | `src` (`.png/.jpg/.webp/.svg/.gif`), `ms` 0–3000, `alt` |
| `clear` | clears the screen |
| `log` | `lines` 1–12: shows the latest real platform log lines |
| `progress` | `until` `ready` (default) or `settled`; `sound` true/false; `format` (optional line template) |
| `transition` | `style` `awaken`, `fade` or `cut`; `ms` 0–2500 |

`print` text may use these placeholders, filled from the confirmed identity:
`{empire}`, `{save}`, `{game_date}`, `{version}`, `{country_id}`,
`{campaign}`. A value that is not known yet prints as `—`; it is never
invented.

### Worked example: a quiet sequence with an image

```json
{
  "schema": "ogas.cinematic/1",
  "style": { "background": "#000000", "foreground": "#e6e6e6", "dim": "#777777", "glow": 0.2, "scanlines": 0, "uppercase": false, "font": "sans" },
  "steps": [
    { "type": "image", "src": "crest.png", "ms": 900, "alt": "Crest of the Directorate" },
    { "type": "clear" },
    { "type": "print", "text": "Directorate systems for {empire}", "cps": 200, "style": "title" },
    { "type": "progress", "until": "ready", "sound": false },
    { "type": "transition", "style": "fade", "ms": 900 }
  ]
}
```

with a manifest whose `"kind"` is `"cinematic"` and `"entry"` is the file
above.

## Checking a pack

The validators are `validateManifest`, `validateTheme` and
`validateCinematic` in `bridge/js/logic/packs.js` (no DOM; they run under
Node). The bridge runs the same checks when it lists packs, so a pack that
installs and shows no *Cannot be used* note is valid.
