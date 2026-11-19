# Questions from the frontend creator

Each question has an id. Code relying on the conservative assumption is
marked `// ASSUMPTION(Qn)`.

## Q1 — builtin packs when `packs.list` is unavailable
Does `packs.list()` include the builtin packs under `bridge/packs/` (with a
`base_url` like `packs/themes/blue-white-star/`)? Assumption: yes. If
`ogasDesktop.packs` is missing, the bridge fetches the three builtin theme
manifests and the official cinematic manifest by relative URL and runs them
through the same validator; install/remove are shown as unavailable.

## Q2 — military map coordinates
`military/{id}.map.systems[].x/y`: same raw save coordinates as
`bridge/galaxy` (so the same `screen_x = -x` mirroring applies)?
Assumption: yes. The military page prefers `bridge/galaxy` anyway and only
falls back to `military.map` when `bridge/galaxy` is unavailable.

## Q3 — routing from the overlay (`app.focusMain(route)`)
How does the main window learn the route passed by `focusMain(route)`?
Assumption: the main process sets `location.hash` of the main window to the
route (e.g. `#/command`), or calls an `app.onRoute(fn)` subscription if one
exists. The bridge supports both (hashchange listener + optional onRoute).

## Q4 — `preferences` absent
Assumption: if `ogasDesktop.preferences` is missing, preferences are kept in
`localStorage` of the `ogas://app` origin (shared by the main and overlay
windows) and the Settings page says so.

## Q5 — resuming a confirmed identity
When `GET identity` returns a confirmed, `verified` identity at launch, the
bridge offers "resume" without calling `identity/confirm` again. Is that
correct, or should resume re-confirm?

## Q6 — overlay window API surface
Assumption: the overlay window gets the same `window.ogasDesktop` (including
`backend.request`, `preferences`, `packs`, `overlay`, `app.focusMain`).

## Q7 — event read semantics
The bridge marks an event read only when the player explicitly opens it in
the event center or presses "mark read"/"mark all read"; acknowledging is a
separate explicit button. Toast expiry/retraction never calls either route.
Confirm this matches the backend's intended meaning of `read`.

---
## Answers received from the parent
- Q1: yes — packs.list includes builtin packs (`packs/<kind>s/<id>/`); user packs at `user-packs/<kinds>/<id>/`. Fallback kept.
- Q2: yes — same galactic_object coordinates; mirror x.
- Q3: `app.onRoute(fn)` added to preload; hashchange fallback kept.
- Q4: preferences exist; localStorage fallback kept.
- Q5: resume without re-confirm when verified; if not verified show reason → identity flow.
- Q6: yes — same preload API in the overlay.
- Q7: confirmed.

## Q8 — note content length
No limit given for `mail_send.content`. Client bound 8000 chars (backend validates).

## Q9 — war_goal_id placement
Assumption: `war_goal_id` is sent inside `payload.parameters` alongside `ultimatum_id`.

## Q10 — create_group flagship membership
Assumption: `member_fleet_ids` includes the flagship fleet id.
