# Energy Explorer — CLAUDE.md

Interactive exploration of **near-optimal energy-system designs** (MGA /
"Modelling to Generate Alternatives" space). ETH semester project with Energy and
Process Systems Engineering (EPSE). The point is to give decision-makers *agency*: instead of one
"optimal" answer, let experts **see / filter / steer** the space of designs within
a few % of cost-optimal.

See `DESIGN.md` (architecture + roadmap), `PROCESSES.md` (the math behind every
process — read this before touching projections, sampling, or generation), and
`README.md` (quickstart). `docs/OPTIMUM_DATA_ISSUE.md` documents a known upstream
data problem (see below).

## Architecture

Two containers (Postgres planned, not yet present):

```
frontend (nginx)  Svelte 5 + Vite + regl-scatterplot
   WebGL scatter of 20k designs · parallel coords · radar glyphs · overlays
   /api/* proxied to backend
backend (FastAPI)  numpy + scikit-learn + scipy
   loads the polytope · GENERATES the sample cloud (hit-and-run) at build time ·
   PCA live (only projection) · clusters · extremes (LP) · generation
```
The app opens on a **landing page**: pick a preloaded polytope (or upload one) +
a sample count → a "Generate & Explore" button builds the dataset (generates the
cloud + precomputes every view) and enters the tool. There are two tabs:
**Coupling** (default, the dependence matrix) and **Map**. The exact facet view
has no tab — clicking a matrix cell docks it beside the matrix, and ⛶ full view
expands it over the matrix; the **Profiles rail** (parallel coords / violins) has
no tab either — it is the **left rail** of both views. Projections offered: **PCA** +
**STAR** (star coordinates, frontend). t-SNE/UMAP were removed.

**The old control sidebar is gone** (removed 2026-08). The screen is
Profiles-rail-left, graph-right. Everything the sidebar held now sits next to what
it affects — see *Where the controls live* below. **Slicing was removed too**:
dragging along a row does the same job, so the slider was a second way to say it.

## Layout

- `backend/app/` — `main.py` (routes), `data.py` (`Dataset`, polytope loading,
  **sample generation**, norm↔phys), `projections.py` (PCA only, live),
  `generate.py` (hit-and-run + LPs: sampling, steering, shadows, extremes, flex).
- `backend/data/` — `polytope_NN.npz` only (versioned; currently **v13**). The
  loader (`data.py:_resolve`) auto-picks the newest suffix. **No samples file** —
  the cloud is generated from the polytope at build time (see Data below).
- `frontend/src/lib/` — `Landing` (entry page), `ScatterGL`, `ParallelCoords`,
  `FacetView`, `DependenceMatrix`, `RadarGlyph`, `StarWheel`, `ConsequenceStrip`,
  `Tour` (guided walkthrough), `api.ts`, `cluster.ts` (axis ordering), `colors.ts`.

### Where the controls live

The layout numbers are custom properties on `.stage` (`--edge`, `--graph-top`,
`--rail-w`, `--graph-left`) — `.graph-region`, `.pc-panel`, `.tray`,
`.settings-pop`, `.map-tool` and `.layers-pop` all derive from them. They used to
be copy-pasted and drifted. **Grep for a stale `var(--…)` after changing these**: a
`calc()` naming a dropped property silently voids the whole declaration.

- **`ParallelCoords` is ROTATED**: each axis is a horizontal **row**, not a vertical
  column, so it fits the rail. `scales[a]` maps value → **x**; `yPos[a]` is the
  BAND centre (not the slot centre — the numbers sit below it), `rowHalf` the
  band's half-thickness and `rowH` the pitch. A design is still one polyline, running top-to-bottom.
  Brushing drags **sideways**; `nearestAxis` matches on **clientY**. If you touch the
  drawing code, remember violin density is thickness in **y** and extent in **x**.
- **Profiles rail** (`.pc-panel`): `.pc-head` · `.pc-bar` (the typed-limit entry,
  nothing else) · `.pc-body` (the rows, the only flexing child) · `ConsequenceStrip`.
  **Render the strip unconditionally** — one that appears with the first constraint
  resizes the canvas and rebuilds every axis scale mid-interaction.
- **Brushing a row is the ONLY way to constrain.** A typed min/max entry existed
  alongside it and was removed: a typed limit and a brush on the same axis both
  narrowed it with no way to see which did what. `allConstraints === brushConstraints`.
  The guided tour drives its demo through `pcoords.setBrush()` so the demo constraint
  is a real, visible brush rather than one materialising from nowhere.
- **Don't re-add a constraint chip list or a per-lever "forced/capped" list.** Both
  existed and both were deleted as duplicates: a constraint is already legible on
  its row (amber band, brush rect, "% left"), and in a rail they truncated.
- **The rail's fixed heights are load-bearing.**
  `.pc-head` / `.vol-slot` / `.lim-slot` / `.pc-key` are all `flex: none` with a
  FIXED height so that constraining something cannot steal height from `.pc-body` —
  that would resize the canvas and re-pitch every violin mid-drag. (Verified:
  `.pc-body` is the same height idle and constrained.) The corollary is that those
  slots are reserved space, so keep them as small as their content allows.
- **A row is a BLOCK — band + its own min/max/unit line — and the rows are PACKED,
  not centred in an even slot.** `buildLayout` gives every row `2·half + NUM_ZONE`
  and turns the leftover into the gaps *between* rows (the last row needs no
  trailing gap), so `half` is whatever the panel height has left:
  `half = clamp((avail − n·NUM_ZONE − (n−1)·ROW_GAP) / 2n, 5, 34)` and the pitch
  `rh` then lands the bottom row's numbers exactly on the bottom margin. The old
  even-slot version left ~20 px of dead rail under the last violin and drew each
  band as a thin ribbon adrift in its slot; a flat cap of 22 wasted the rest on a
  tall window (a 9-axis rail at 806 px now draws a 59 px band, not 44). The floor
  of 5 is where a violin stops being a shape, and is what sets `MAX_AXES`; past it
  the pitch just crowds rather than overflowing.
- **The min/max numbers sit UNDER their own band, and only the spacing says so.**
  They are `NUM_GAP` px below their band (`numY = y + half + BAND_PAD + NUM_GAP`)
  and a whole `ROW_GAP` above the next one — that asymmetry is the entire cue for
  which row a "12.4 GW" belongs to, which is why every leftover pixel goes into the
  between-row gap and never under a band. They were tried ABOVE the row (on the
  axis-name baseline) and equidistant between two rows; both made ownership
  genuinely ambiguous. The unit rides on the max only. Keep `NUM_GAP` well under
  `ROW_GAP`, and keep `numY` clear of `BAND_PAD` — the flex band overshoots the
  violin by that much, so a smaller offset lands the numbers *inside* it.
- **The label gutter is CENTRED on the band** (name at `y − 1`, "% left" at
  `y + 10`), so it reads as belonging to the band beside it rather than to the
  clear air above it.
- **The per-lever consequences sit directly under the rows, above the key.** They
  used to be at the very bottom, below a static legend, which buried the one block
  in the rail that responds to what you just did. The idle text was also deleted:
  the headline already says "whole space · drag along a row to narrow it", so
  "nothing constrained yet" underneath it was a second placeholder saying the same
  thing.
- **Per-axis flexibility is drawn on the row**, not in a side panel (`FlexBars` is
  gone). `ParallelCoords` takes `flexRanges` (current) + `flexBase` (unconstrained)
  + `optimum`, and renders an amber band inside a grey track, the surviving
  `min`/`max` under the row's two ends, "% left" in the label gutter, and a white
  optimum tick. Grey track and % appear only once the two ranges differ, so an
  unconstrained view stays clean. **All keyed by axis NAME**: columns are permuted by
  `pcCols` and can come from a candidate set, so index-keying lands on the wrong row.
- The gutter stacks the name and "% left" on **two lines**. They were on one axis
  head originally and overlapped.
- **Axis-name menu** (click a row's name): clear constraint / hide. Its handler
  must `stopPropagation` — the SVG beneath treats a click as "clear brush".
- **The Map camera is bounded** so you can't pan the cloud off-screen or zoom into
  nothingness. regl-scatterplot builds its camera itself and never forwards
  `scaleBounds`/`translationBounds`, so `ScatterGL.applyCameraBounds()` reaches
  through `scatter.get("camera")` (a dom-2d-camera, which does support them). Points
  are normalized to clip space `[-1,1]·(1-PAD)`, so the bounds are projection-
  independent. Re-apply after `reset()` — it re-runs `initCamera`.
- **Generate is contextual**, not a standing panel, and it lives in **Settings ›
  Budget**: the offer appears only when in-region samples < `VOL_TRUST_K` (200),
  the one case the base cloud genuinely can't show. The button used to sit in the
  headline strip, where it fell under the rule closing that block and was all but
  invisible; the strip keeps the *fact* ("only N of M designs land here") and
  Settings holds the *action*. `underSampled` is derived in `App` (not in the
  strip) because the two now live in different components.
- **`inRegion` must count the base cloud (`samples`), never `dispValues`.**
  In candidate mode `dispValues` *is* the constrained region (hit-and-run run inside
  it), so every row passes and the count is meaningless. It is a statement about the
  CLOUD (is the sample dense enough to draw?), never about the size of the space —
  that is the whole reason the percentage below is gone.
- **There is no "% of the space left" readout, and don't re-add one.** Two
  defensible measures existed and both were removed (2026-08-23). **A** = what
  fraction of *designs* survive (count the cloud). **B** = what fraction of reachable
  *combinations of the shown axes* survive (re-based on `π_S(P)`). A weights a value
  by how many ways it can be realized; B only asks whether it can be. They disagree
  in **both** directions — on v13, capping `wind_onshore` into its top 20% gives
  A = 0.34% but B = 10.34%, so B is **not monotone** under hiding axes (correct, not
  a bug). What sank the readout was not the math: one headline percentage implied a
  precision a Monte-Carlo volume over a 9-D body does not have, and it changed
  meaning when a *display* toggle changed which axes were shown. What the strip says
  now is only what is exact — the LP feasibility verdict. `POST /api/volume`,
  `volume_ratio` and `projected_volume_ratio` are deleted. **PROCESSES.md §4b.**
- **The Profiles violins ship worldview B: they are measured in the PROJECTION onto
  the shown axes.** This is what makes hiding an axis reshape them instead of being
  a no-op — see the "hiding ≠ constraining ≠ marginalizing" note below, which still
  holds for everything else. `POST /api/marginals` returns a uniform sample of
  `π_S(P)` (`generate.py:projected_marginals`, hit-and-run whose chord comes from an
  LP in the lifted space — the projection is never constructed, Fourier–Motzkin OOMs
  here). ~3.5 ms/sample, so it is debounced 350 ms and cached per **axis set**
  (order-independent, so reordering rows is free). Verified for `|S| = 2` against a
  uniform sample of the exact shadow polygon: KS 0.009 (the full-space cloud scores
  0.218 against the same reference).
  - **A violin is drawn only over its own support.** `drawViolins` used to run all
    44 bins across the whole axis, so every empty bin contributed a zero-thickness
    vertex and the polygon degenerated into a hairline running to both ends of the
    row — a brushed subset looked like it "bled" past its own limits and past the
    exact amber band. It now finds the first/last occupied bin, closes at the
    empirical min/max with zero thickness, and clamps every vertex into that span
    (bin *centres* otherwise overshoot the extreme value by up to half a bin).
  - `ParallelCoords` takes `marginalValues` and uses it for the ghost violin **and**
    the brushed conditional one, so both come from the same distribution. `selected`
    still indexes the base cloud and still drives the polylines and the count —
    don't reuse it to index the projected sample, they are different row sets.
  - **Clear `marginals` when the axis set changes.** `pcMarginals` maps by axis
    NAME, so after hiding one *more* axis the previous sample still has every
    column it asks for and renders happily — a projection onto the WRONG axis set,
    shown as if it were the answer for the several seconds the refetch takes.
    Falling back to the full-space marginal meanwhile is at least a real
    distribution, and the header says it is recomputing.
  - The wait is visible: an accent "recomputing distributions" tag with a pulsing
    dot (stilled by *Reduce motion*) in the Profiles header, and the violins dim
    to 45% while in flight. It is a server round-trip of a few seconds, so a
    silent stale-looking rail reads as a bug.
  - With every axis shown `π_S(P) = P`, so the frontend skips the request entirely
    and the base cloud is used. On a failed fetch it falls back to A and **says so**
    in the Profiles header — a silent fallback here draws a different distribution
    under the same label.
  - Still A, deliberately: the dependence matrix. The facet outlines and flexibility
    bands are *invariant* under projection, so they are not inconsistent at all.
- **Topbar: identity left, view centre, actions right.** It is **pinned flush to
  the top, full width, square** (`border-radius: 0`, bottom border only) — it is
  chrome, not a floating card, and once the page background went flat a rounded
  bar inset by 16 px left a strip of page above it that read as a gap. Left is the
  wordmark + a **dataset chip** (name + compact count; clicking it is "change
  dataset"); right is the Map's gesture hint, then `?`, then `⚙`. It used to be
  the wordmark plus three identically-styled word pills on the LEFT, which gave
  the rarest and most disruptive action the most prominent slot and left the
  loaded dataset's name visible only inside Settings.
  `--bar-h` (60 px) is the single source of truth: `--graph-top`, `.settings-pop`
  and the map inset all derive from it — **including `App.mapInset`'s `BAR_H`,
  which is a JS mirror and will not follow the CSS on its own.** Order at the right
  end is `⚙` then `?`.
- **The right cell of the topbar is Map-only** (besides the buttons). The Coupling
  sentence was deleted — the matrix already has a title, a metric toggle, a colour
  legend and a per-pair caption, so it was a paragraph restating the panel below
  it. The hint ellipsises rather than wrapping; the bar is a fixed height and
  wrapping text resized it.
- **The Map's two floating controls take one corner each**: `▤ layers` at the
  graph's top-**left** (`left: var(--graph-left)`, just inside the Profiles rail)
  with `.layers-pop` opening under it, and the **Pinned designs** tray at the
  top-right. They were both on the right for a while, stacked in one column, which
  also put them under `.settings-pop` — three things opening into one corner. The
  open popover covers the PC2 label; that is fine for a transient menu.
- **`.settings-pop` anchors top-RIGHT**, under its button. It no longer shares a
  corner with `.layers-pop` (which moved left), but `showSettings`/`showLayers` are
  still mutually exclusive and should stay that way — two popovers open at once
  over a scatter is noise, not power.
- **Settings is ordered by frequency and SCOPED to the view**: Color by → Visible
  axes → (Facet shapes *in Coupling* | Map clusters *on the Map*) → Appearance
  (theme + reduce motion) → Dataset. Two of the six sections used to be inert in
  whichever view you were in. The "visible axes" paragraph must describe worldview
  B — it used to say hiding was "display only" and the violins were "already
  marginals over the full space", which stopped being true (see above).
- **The Map canvas is FULL-BLEED and the data is not.** `.graph-region.bleed` is
  `inset: 0`, so the cloud runs under the top bar and the Profiles rail with no
  seam; `ScatterGL`'s `inset` prop then biases the normalizers so the cloud still
  centres on the *visible* window. Without it a fifth of the cloud hides behind the
  rail. Bias the NORMALIZERS, not the camera: points, contours, pins, overlays and
  the hit-test all go through `nx`/`ny`, so one change keeps them consistent —
  `invScales` and the camera's `translationBounds` have to follow (both do).
  Because the normalizers now depend on the container size, a resize must
  `redraw()`, not just reposition overlays. The Coupling matrix deliberately does
  **not** bleed: half a cell behind a panel is unreadable in a way a point cloud
  is not. `App.mapInset` mirrors the `.stage` custom properties — keep them in step.
- **What the `▤ layers` popover holds**: projection, StarWheel, overlays, drag
  mode, reset. For *where* it sits, the two-corners bullet above is authoritative
  and this one used to contradict it — the CSS is the tiebreak:
  `.map-tool`/`.layers-pop` are `left: var(--graph-left)` (top-LEFT), `.tray` and
  `.settings-pop` are `right: var(--edge)` (top-RIGHT). `showLayers` and
  `showSettings` are mutually exclusive.
- **Settings** holds what is global: visible axes, Color by, cluster k, reduce
  motion, dataset readout.

## Linked views, sharing, export (2026-10-03)

- **Never hand app state to `scatter.select()`.** regl-scatterplot keeps the array
  it is given and empties it in place. `selected` went through it, so a brush made
  in Coupling drained to "0 selected" the moment the Map mounted while the brush
  rect stayed on its row. `ScatterGL.applySelection()` always passes a copy, and
  re-applies after every draw (a draw resets the library's own selection).
- **`ScatterGL.redraw()` is serialized** (`drawing` / `drawQueued`). Several
  effects request a draw in one flush and the library drops any issued mid-draw
  ("Ignoring draw call…") — the dropped one could be the newest.
- **Selected points are the same size, with no outline ring** (`pointSizeSelected:
  0`, `pointOutlineWidth: 0`). A selection is usually thousands of designs; the
  library default fuses them into a solid blob.
- **The big payloads are `$state.raw`** (`samples`, `proj`, `selected`,
  `candidates`, …). They are only ever replaced; a deep proxy put every read in the
  violin/filter loops through a trap. Don't mutate them in place.
- **Map gestures vs brushes** (`App.onMapSelect`): a lasso *replaces* the brushes
  via `pcoords.clearBrushes()` (it used to clear the constraints and leave the
  rects); an empty click only clears a Map-made selection, never a brushed one.
- **Consequences skip the axes you constrained yourself.** "PV capped ≤ 5,483"
  under a brush on PV is the question read back, and it took the top slots. The
  limits strip shows the two largest on one line + "+N more" (full list on hover) —
  the slot is a fixed 38 px and six stacked lines were silently clipped.
- **Candidates are dropped when the budget changes** (`candBudget`), keeping the
  brushes and re-deriving their rows with `pcoords.reapply()`. `/api/generate`
  ships `cost`/`cost_premium`, so candidates keep a hover cost.
- **The URL hash is the QUESTION** (`encodeShare`/`applyShare`): view, cuts,
  budget, hidden axes, colour, metric, open facet — inputs only, validated against
  the dataset's axes on restore. `?ds=` names the cloud. The first-visit tour is
  skipped when a hash is present (it resets the view). The **share** button in the
  topbar copies the link.
- **CSV export**: `csv` beside the selection count (the highlighted designs, with
  cost) and in the pinned tray. Pins carry no cost column — the optimum and LP
  extremes are not rows of the cloud.
- **Keyboard**: `1`/`2` switch views; `Esc` peels one layer (settings → layers →
  full facet → facet → selection). Inert while typing or during the tour.
- **Hover links**: a matrix cell lights up its two Profiles rows (`hotAxes`); a
  Map point is traced through the rail (`pcOverlay`); the docked pair's two cells
  stay outlined (`activePair`).
- **FacetView** carries units and the rail's number format (no exponents), a
  dashed bounding box (what the pair could reach if independent), the user's own
  cut on either drawn axis as a shaded strip, pinned designs as lettered markers,
  and a hover readout that says whether the point is possible / ruled out.
- **Pinned cards**: `similar` lives in the card head; the A→B block lists the
  levers that differ most (`abDiff`, as a share of each lever's exact range).
- `/api/datasets` flags the `default` polytope; the landing page preselects it
  (the demo sorts first on purpose, so "first in the list" was the demo).

## The Map draws exact geometry, not just dots (2026-10-03)

A uniform sample of a convex body has no clusters and no edge, so its projection
is a blob — and where the dots stop says nothing about where the body stops
(hit-and-run thins out before the boundary). What IS exact is the body's shadow
under the same linear map, and **every Map projection is a linear map of the
normalized axes** (PCA loadings, star anchors). So the Map gets what the facets
have:

- **`POST /api/outline {w1, w2, constraints, budget, levels}`**
  (`generate.outline`) — support-function LPs for the shadow of the body under
  `x → (w1·x, w2·x)`; `shadow()` is the special case of unit vectors. ~64 LPs,
  0.2 s with four contours. **Not cached**: the frame is a request parameter (star
  anchors move under the user's hand). Verified on v13: 0 of 20,000 samples fall
  outside the boundary, and every affordable sample is inside its contour.
- **Three polygons** (`ScatterGL.outlines`): `coast` (the whole body, `--tick`),
  `ring` (reachable within a cost ceiling, dashed amber, at `RING_LEVELS` =
  10/25/50/75% of the ε band) and `region` (the body under the current
  constraints + budget, accent). Same colour language as the facet view.
- **A contour is exact in one direction only**: outside it, NO design can be built
  for that money; inside, *some* design can — not necessarily the dot drawn there.
  The tooltips say this; don't reword them into "these designs cost ≤ X".
- **Clicking a contour's label sets the budget to it** (again to clear). The
  active one is drawn solid.
- **PCA's offset comes from the optimum**: `/api/projection` ships the loadings
  but not the sample mean, so `App.mapFrame` recovers the centring from where the
  optimum lands (`off = proj.optimum − C·z_norm`).
- **`frame` (the coast) joins `ScatterGL`'s normalizers**, otherwise the view is
  framed on the points and clips the very edge it is there to show. `mapGeom` is
  fetched as soon as the projection loads — not when the Map opens — so the cloud
  does not rescale after the first paint.
- **The outlines are cleared the moment the frame changes** and refetched after a
  debounce, which is also what hides them while a star tour is moving. A stale
  outline over re-projected points is simply wrong.
- **`fill it with fresh designs`** appears on the Map when the region is
  under-sampled: with the region drawn exactly, a thin cloud inside it is visibly
  a gap in the *sample*. Same action as Settings › Budget (kept for Coupling).
- The old stroke-only KDE overlay ("option topography" / "sample density") was
  replaced by the density display — see the next section.
- **Star mode had one anchor too few** (`circleAnchors` used `axes.length − 1`,
  left over from when cost was a tenth axis), so it silently projected without the
  last technology. The outline endpoint's length check is what surfaced it.

## The Map shows DENSITY by default, and a click makes a design (2026-10-05)

- **Dimming over-budget dots was wrong, not just ugly.** A projection stacks
  expensive designs on top of cheap ones, so "inside the budget outline" never
  meant "this dot is within budget": measured on v13 at +2.5%, **15,570 of the
  15,619 base-cloud dots inside the budget outline are over the limit**. The
  outline was right (some design at each spot is affordable); the dots under it
  were the wrong population. Two rules follow:
  - in **points** mode, rows a budget rules out are *removed*
    (`ScatterGL.visible` → `scatter.filter`), never dimmed;
  - in **density** mode nothing from the base cloud is drawn once a question is
    set — see next bullet.
- **The density is estimated from the body being asked about, by CHORDS**
  (`POST /api/density`, `generate.density_grid`; superseded the short-lived
  `/api/region_sample`). Binning sampled points spends one deposit per design and
  discards what the sampler knew: every hit-and-run step draws a whole chord, and
  the next design is uniform along it. Depositing the chord (16 jittered strata)
  uses every step — no thinning. The walk's directions are also shaped by the
  cloud's covariance (`_round_L`, cached), and that is where most of the gain is:
  a chord estimate's residual error is the walk's *mixing*, not bin noise.
  Measured on v13's PCA frame, L1 error of the smoothed density against a
  600k-step reference (own noise floor ~0.04):

  | estimate | cost | error |
  |---|---|---|
  | 4,000 thinned points (what the Map drew at first) | 0.40 s | 0.308 |
  | 20,000 thinned points (the base cloud) | 2.0 s | 0.122 |
  | chords, isotropic, 40k steps | 0.56 s | 0.144 |
  | **chords, rounded, 40k steps** — a question | 0.56 s | **0.084** |
  | **chords, rounded, 100k steps** — the pristine body | 1.4 s | **0.057** |

  The server picks the walk length: 100k when there is no constraint/budget (asked
  once; a facet's is cached per pair in `ds.cache["pair_density"]`, the Map's per
  frame in `App.baseDensity`), 40k for a question. Don't "optimise" by binning the
  drawn points instead — that is the 0.308 row.
- **One renderer, two views** (`lib/density.ts`): `densityBands()` smooths the
  64×64 grid and contours it (`d3-contour`'s `contours`) into nine filled bands at
  9% accent each; `gridTransform()` places them with one affine map. `ScatterGL`
  and `FacetView` both use it, clipped to the exact outline (region if present,
  else the body).
- **The smoothing is boundary-corrected**: a plain blur averages the hard zeros
  outside the body in, so the estimate sags along the edge — exactly where the
  shape is read. `smooth()` blurs the support mask the same way and divides by it.
  Six passes (σ ≈ 1.2 cells); with two, a near-flat density contoured into
  blotches.
- **While a question's density is in flight nothing is drawn** (`mapDensity` is
  null) — the pristine one must not stand in for it.
- **The facet is a density too.** Dots are drawn there only when they carry what
  a density cannot: a colour encoding, or a selection made on the Map (lasso /
  "similar" — a set of designs, not a region). The constrained polygon lost its
  own fill so it does not double up with the density under it.
- **In density mode the dots are still in the scene, just not painted**
  (`.wrap.density canvas.pts { opacity: 0 }`): the camera and its scales live on
  that canvas, so removing the points would take pan/zoom with them. Their hover
  and click-to-pin events are suppressed, and the lasso is not offered (it
  selects dots).
- **A click asks for a design at that position** (`ScatterGL.onprobe` →
  `App.designAt` → `POST /api/design_at`). All designs projecting to one point
  form an (n−2)-D slice, so there is a rule: the **cheapest** one there (one LP in
  the lifted space, with `W·x = p` as equalities), or — with no cost data — the
  mean of the slice's per-axis extreme designs. It honours the current
  constraints and budget, so a click outside the region says so instead of
  returning something else. Verified: lands on the clicked point to 1e-16, and
  its cost is below a contour's level just inside it and above just outside.
- The result is **pinned like any design** (`spot N`, with a `note` such as
  "cheapest design here · +1.63%"), so it reaches the rail, the facets and the
  CSV. A click is told from a pan by pointer travel (≤ 4 px).
- **The Profiles rail still filters the base cloud** under a budget (its "only N
  of M designs land here" line and Settings › resample are that path). The Map
  and the rail therefore draw from different samples while a tight question is
  set — a known inconsistency, not yet unified.
- Fixed in passing: switching projection cleared `selected` but left the brushes.

## One Map panel, one optimum flag (2026-10-05)

- **`.tray` is the Map's single side panel**: two tabs, `Pinned · n` and
  `Layers` (`trayTab`). It replaced a floating `▤ layers` button + popover in the
  top-left and a pinned tray in the top-right that was still offset 40 px for a
  button that had moved. Top-aligned with the Profiles rail, 264 px like Settings
  (which opens over it). **This supersedes the "two corners" bullets under *Where
  the controls live*** — `.map-tool`, `.layers-pop` and `showLayers` are gone.
- `App.mapInset.right` is now `TRAY_W + 2·EDGE`: the panel is always there, so
  the cloud centres on the window between the rail and it. `TRAY_W` mirrors the
  CSS width — keep them in step, like `RAIL_W`.
- Pinning switches the panel to `Pinned`; the head shows a how-to while the board
  is empty and "n of 6 pinned" once it is not.
- **`showOptimum` is ONE flag** for the rail's ticks, the facet's dot and the
  Map's ◯ (default on). There were two — `showOptTicks` for the rail and
  `showOptimum` for the Map — and the facet obeyed neither, so the "optimum"
  checkbox beside it did nothing to it. Don't split it again.

## Three-way structure: what a third lever does to a pair (2026-10-03)

The matrix reads the body two axes at a time, and a pairwise view is blind to a
constraint that binds three at once — in the unit cube, `x + y + z ≤ 2` leaves
every pairwise shadow a full square. What shows it is **conditioning**: hold `z`
in its upper (or lower) half and take the x–y facet again.

- **`joint`, not `total`, is the three-way number** (`generate._joint_effect`).
  `total = 1 − area(cond)/area(base)` also counts plain pairwise coupling (z
  narrows x's range on its own — the x–z facet already says so), and that clips
  the facet with a *rectangle*: the conditioned facet's bounding box, i.e. the two
  exact ranges. `joint = 1 − area(cond)/area(base ∩ bbox(cond))` is what is left:
  combinations each axis still allows separately but not together. It is 0 for a
  body whose constraints touch two axes at a time (unit-tested on both cases), and
  stable in the polygon resolution: 0.457 / 0.448 / 0.448 at 24 / 72 / 180 dirs.
- **Measured**: v13 has 53 of 84 triples above 10%, top `DAC × ccs_lump |
  electrolysis high` = **46%**; the demo has 21 of 56, top `retrofit × housing |
  heat_mw high` = 41%. These are shared-budget effects — three levers competing
  for the same money — which is why no pair shows them.
- **A 3-D volume ratio was tried first and rejected**: `vol(π_xyz P) / vol(∩ of the
  three pairwise cylinders)` from 120 support directions had inner/outer bounds
  that *crossed* (−0.08…0.30), i.e. the noise was the size of the effect.
- **Endpoints**: `POST /api/third_levers {x,y}` (per pair, cached, ~0.5 s),
  `POST /api/conditional {x,y,z,constraints,budget}` (nested contours, 0.1–0.3 s),
  `GET /api/triples` (the cubic sweep: 13 s on v13, 4 s on the demo;
  time-bounded at 20 s, most-coupled pairs first, cached only when complete).
  **`/api/triples` is deliberately NOT in `_warm`** — the tool opens without it
  and the list fills in.
- **Where it shows**: a fixed-height `three-way` row under the matrix legend
  (top 5 above 5%; each opens its facet with the third lever selected), and in the
  facet a row of `a third lever` chips ranked by `joint`. Selecting one contours
  it over the facet in **blue (`--limit`)** — amber is cost, teal is "your cut".
- **The contours are level sets**: z's highest feasible value is a concave
  function over the facet, and `floor` (z ≥ t) are its level sets — nested,
  shrinking as t rises. `ceiling` (z ≤ t) are the level sets of its lowest value.
  If z did not care about the pair, every contour would sit on the facet outline.
  `⇅` flips between the two; the default is whichever side has the larger `joint`.
- **In the FACET the third lever is a decision aid, not a discovery metric**
  (2026-10-05, after "I don't understand how the lines should make a decision"):
  - **Chips are ranked by `swing`, not `joint`** (`generate.third_levers`): the
    share of a lever's own range that standing in this facet takes away, averaged
    over an 8×8 lattice of points inside it (two LPs each; ~1 s per pair, cached).
    `joint` asks whether an effect goes beyond what the pairwise facets imply —
    right for the three-way LIST (`_joint_levers` → `triples`), wrong for someone
    choosing a point, who wants to know what it costs elsewhere whatever the
    cause. The WORST corner was tried as the ranking and rejected: it reads
    72–99% for every lever of every pair on v13 (an extreme corner of any facet
    spends the whole cost allowance); the average spreads to 4–58%. The worst
    case is still in the chip's tooltip (`ceil_min` / `floor_max`).
  - **It is drawn as a shaded SURFACE with the value written on each line**
    (`isoFills`, `isoLabels`): darker = more of the lever, in a `--limit` ramp
    mixed into `--page`, with a ramp swatch in the legend. Unlabelled lines could
    not be read at all. The fills are SOLID in painter's order — alpha stacking
    cannot lighten, and the "least forced" side needs inner polygons lighter than
    outer ones. The density is hidden while a lever is shaded: one encoding at a
    time.
  - **Two readings, flipped with `⇅`**: "most z possible" (`floor` polygons,
    z ≥ t) and "least z forced" (`ceiling`, z ≤ t). The default is whichever
    side `third_levers` found larger.
  - **The tooltip names the bound that matters** (`boundText`): `up to 690`,
    `at least 120`, `anything`, or `a – b` only when both ends bind. Most levers'
    floor is their range minimum everywhere, so "0 – 690" hid the one number that
    carries information behind one that never changes.
  - **Clicking a line's label requires it** (`oncut` → a brush on that lever's
    row, e.g. `ccs_lump ≥ 300`). That is what makes the surface a decision
    surface: the contour you click becomes the teal outline you then live in.
  - Labels sit on the longest ON-SCREEN stretch of each contour that is not on
    the facet's own outline (Liang–Barsky clip to the view), so they survive a
    zoom.
- **The facet zooms and pans** like the Map: scroll zooms about the cursor (up to
  60×), drag pans, double-click or `reset zoom` restores. `zoom` is the visible
  window in data units and everything is drawn through `sx`/`sy`, inside a square
  clip. Zoomed, the ticks show the window's ends at the square's corners instead
  of the facet's min/max at its edges. The wheel listener is registered by hand
  with `{ passive: false }`. **The rectangle cut moved to shift-drag** — a plain
  drag cannot mean both "pan" and "cut"; a plain click still clears the pair's
  cuts.
- **The contours sit on ROUND values of z, about ten of them**
  (`generate._nice_ticks`: steps of 1/2/2.5/5 × 10^k strictly inside the range).
  They were a hard-coded three at 25/50/75% — nothing dictated that; it was too
  coarse to read a gradient from and landed on values like 1,344.03. Each contour
  is one 48-LP shadow (~40 ms), so the count is a legibility choice, not a cost
  one. The legend is a range and a step ("250 → 2,500 GW · a line every 250"),
  not a list, and the contours are lines only — a per-contour fill stacked into a
  blue wash over the density.
- **The hover readout gives the third lever's EXACT interval at that point**
  (`POST /api/range_at`, two LPs with `x = px, y = py` as equalities), as one more
  row in the tooltip: `electro 0 – 1,096 GW`. It used to be a sentence derived
  from the contours ("can be ≥ 672, not ≥ 1,344"), which only bracketed the
  answer. Keyed by cursor position and shown as "…" while in flight, so an
  interval for an older position is never displayed as this point's. Both the
  contours and the interval honour ALL current constraints, a cut on z included.
- **Both rows are fixed-height and wrap with `overflow: hidden`**, so a chip that
  does not fit drops out whole instead of being sliced mid-word — and neither row
  can resize the matrix or the plot when it fills in.
- **Dragging a rectangle on the facet cuts both axes at once** (`onFacetBox` →
  `pcoords.setBrushes`, merged with the other rows' brushes); a plain click clears
  those two cuts. It is the same constraint as two row brushes — the rail shows
  them — so "brushing a row is the only way to constrain" still holds in spirit:
  there is one constraint vocabulary, now with a 2-D gesture for it.
- The hash carries `third=`; hovering a three-way chip lights up all three rows.

## The coupling staircase: k-way coupling drawn on the matrix (2026-11-23)

The matrix reads the body two levers at a time and the three-way row three at a
time; the **staircase** reads it k at a time along ONE path. `backend/app/staircase.py`,
`GET /api/staircase`, the `staircase` toggle in the matrix head (`DependenceMatrix`),
`stairsData` / `showStairs` in `App`, `stairs=1` in the share hash. Prototype and the
exhaustive study it was checked against: `backend/scripts/multiway/exact/README.md`.

- **What it is.** Start from the tightest pair (largest `geom`), then add, at every
  size, the lever that leaves the least of the combination's box reachable. Each step
  is the tightest combination of its size among those extending the previous one, so
  the steps NEST; with the axes in *joining order* every step is the k×k block at the
  top-left corner, framed by an L-bracket. The number in the diagonal cell of the
  lever that joined is the step's `share`: 1 − vol(projection) / vol(box of the exact
  per-lever ranges), i.e. the pair cells' `geom` extended to k levers. On v13 the
  greedy path reproduces the exhaustive exact search (the tightest combination at
  every size, within Monte-Carlo error): electro+DAC 36 % → +ccs 71 % → +battery
  87 % → +wind-off 94 % → 97 / 98 / 99 / 99 %.
- **Bracket weight = k-way reach, "beyond its parts".** The sub-combination shape
  (every (k−1)-subvector completable on its own; its support is ONE LP over k
  stitched copies of the system, no facets needed) extends past the real projection
  by this share of the real width, in the worst of a fixed direction family
  (2^(k−1) diagonal sign patterns, capped at 32; the body's own facet normals with
  full support on S; 40 seeded random). 0.73 → 0.45 → 0.28 → 0.25 → ≤ 0.05 on v13:
  the structure thins out after wind offshore and the brackets go to hairlines.
  `REACH_SOLID = 0.2` separates solid from thin.
- **The share above pairs is Monte Carlo**: uniform points in the box, each tested by
  an exact LP (does a design with these k values exist?). A point a cached pair facet
  already rules out skips the LP — most of them beyond size 3 — one free lever is an
  interval test, none is a direct check. 2,000 points per candidate while choosing;
  every candidate within 3 s.e. of the leader is refined to 6,000 (with 2,000 the
  true winner can sit third); 6,000 behind every drawn number (s.e. ≈ ±0.4 points,
  shipped as `share_se`). v13: 22 s, the demo: 8 s, serial — HiGHS does not release
  the GIL, so threads buy nothing, but the main thread stays responsive meanwhile.
- **Margins are reported, not hidden.** `margin` = the share gap to the runner-up
  ± s.e.; the caption says *clear / narrow / a coin toss*. On v13 steps 3–5 are
  decided (0.044, 0.034, 0.011) and steps 6–8 are coin tosses (≤ 0.005): the order
  after wind offshore is arbitrary, and the thin brackets say so visually. Don't
  "fix" a different order on a re-run; it is within noise.
- **A second staircase**, mirror-anchored at its last lever: the pair of consecutive
  levers beyond the solid core with the largest reach, extended toward the corner
  while the extended block stays solid (never down to a prefix — that is a core
  bracket). A max of reach over blocks of DIFFERENT sizes always picks a pair (reach
  falls with size), so growth decides the length, not a maximum. v13: PV+wind-on →
  +wind-off → +battery (22 / 53 / 74 %), the renewables, bridged to the core by wind
  offshore; demo: tram+cycle → +metro. Its numbers ride pills on the block's top
  edge, because the diagonal cells belong to the core.
- **Allowance, in plain words**: `sum_max` ("at most 1.4 of 4 at full scale", the
  largest sum of normalised lever values the body allows; k would be independent)
  and `common` ("all 4 at 34 % at once"), one LP each; shown in the caption on hover.
- **Runs in a daemon thread per dataset**, state in `ds.cache["staircase"]`, never
  module state (`_START` guards only the creation of the state). The first
  `GET /api/staircase` starts it and every call returns a deepcopy snapshot; `steps`
  grows while `status === "running"`. **Not in `_warm`** and not started by the
  build: `App` polls it every 1.5 s once the triples are in, so the two lazy sweeps do
  not compete for one core. The matrix draws each bracket as it lands (`in:draw`,
  staggered, stilled under reduce-motion) and cells and labels slide to their new slot
  (`.mv`: a transition on the transform attribute, keyed each blocks by axis name) —
  while the sweep runs the matrix visibly re-sorts itself as each lever joins.
- **The layer is a path over ALL axes.** With an axis hidden `stairsUsable` is false
  and the toggle is disabled with a title saying so. Switching it on also switches the
  metric to `geom` (when available): one measure, cells and brackets. Hovering a
  bracket lights its block, fades the rest, lights its levers' Profiles rows
  (`onhoverpair` with the whole set) and writes two caption lines; a click pins it;
  brackets are focusable (Enter pins). With the layer on the caption is two FIXED
  lines — a mode switch, not a hover, so the matrix does not shift under the cursor.
- **Not drawn**: combinations that are not consecutive in the joining order (on v13
  e.g. electro+battery+biomass). The exact study keeps all 501; this view is the
  path, not the lattice.

## The matrix: fixed scale, signed Pearson, a per-lever strip, price (2026-11-30)

Four changes to `DependenceMatrix`, each answering a measured weakness of the
matrix as it stood. Backend: `generate.pair_prices`, `generate.one_budget_baseline`;
both ride on `GET /api/dependence` as `price` and `baseline`.

- **The colour scale is FIXED per metric, never stretched to the strongest cell.**
  It ran 0..max, so v13 (max dCor 0.34) looked exactly as dramatic as the demo
  (0.90). Now dcor / geom are drawn on 0..1 and Pearson / price on −1..+1, the same
  on every dataset; only MI, which has no upper bound, still ends at the data's
  maximum (and its tooltip says so). The ramp position is `(v/max)^0.5` (`GAMMA`):
  on a linear 0..1 scale v13's whole matrix is eight shades of purple. The legend
  is drawn linear in VALUE, so the compression is visible rather than hidden.
- **The legend carries two marks** (`.lg-range`, `.lg-tick`), keyed in the caption's
  second line: the stretch of the scale this dataset covers, and the **one-shared-
  budget baseline** — what every pair reads on a body with nothing to find, n
  identical levers under `sum(x) <= 1`. Uniform on that body is Dirichlet(1,…,1), so
  Pearson is exactly −1/n and `geom` exactly 0.5; dcor and MI are measured once per
  n on a seeded sample (n = 9: dcor ≈ 0.11). About 20 of v13's 36 dCor cells are at
  or below it, and every v13 `geom` cell is below 0.5. Depends only on n, so its
  `lru_cache` is NOT a violation of "never cache polytope results in a global".
- **The matrix opens on signed Pearson** (`App.DEFAULT_METRIC`), on a diverging
  ramp. dCor ranks the pairs almost exactly as |Pearson| does — Spearman 0.97 on
  v13, 0.95 on the demo — so the old tooltip ("near-useless here") was wrong, the
  experts' own note was "Pearson is the most intuitive", and Pearson has a sign.
  The rank agreement is computed live (`rankAgree`) and written into the tooltip,
  so an uploaded polytope gets its own answer; below 0.8 the tooltip sends the
  reader to dcor instead. dcor and mi are still one click away.
- **Blue = the two COMPETE, orange = they GO TOGETHER, everywhere**
  (`colors.ts:divColor`). The poles are the facet-category hues (`tradeoff` blue,
  `dependency` orange), so a trade-off outline, a negative correlation and a pair
  that costs more together than apart are one colour. That is why price passes
  `-pos(v)`: a POSITIVE remainder competes.
- **The diverging ramp's NEUTRAL follows the theme; its hues do not.** The one
  exception to "the heatmap ramp is theme-independent". With a single dark neutral,
  the light matrix's blackest cells were the pairs with no correlation at all. Each
  theme's midpoint now sits near its own surface and both arms pass through the
  same pole at mid-arm. The matrix takes a `theme` prop for this. Viridis is
  unchanged.
- **A signed value inside the noise gets the neutral colour** (`quiet`): for
  Pearson, two standard errors of the estimate (2/√n, 0.05 at n = 1,500); for price,
  the rounding of the printed number. The square-root scale otherwise paints +0.01
  and −0.01 in opposite hues. The number is still printed and the caption says
  "within sampling noise".
- **The in-cell ink is computed from the fill** (`colors.ts:darkInkOn`), replacing
  the hand-measured `VAL_INK_AT` — it lands on the same 0.475 crossover for viridis
  and works for the diverging ramp in both themes.
- **The per-lever strip** in the right gutter (which existed anyway, for centring):
  each lever's average over its pairs, as a bar and a number, and under it
  `explains N%` — the R² of the best fit `cell ≈ score(row) + score(column)`
  (closed form, `explained`). **On v13 the `geom` matrix is 89 % a list**; dcor is
  29 %, Pearson 31 %; on the demo `geom` is 19 %, dcor 17 %, Pearson 16 %. The
  strip says which matrix you are looking at. Hovering a bar lights that lever's Profiles row.
- **`price` — what scaling levers up costs.** `pair_prices` solves, for levels
  25 / 50 / 75 % of each lever's exact range, the cheapest design with one lever at
  or above the level (`solo`) and with two (`pair`): one lifted LP each, the same
  one `price()` solves, floors as variable bounds (v13: 135 LPs, 0.15 s; warmed at
  build; null without cost data, and then the button is not offered). The DIAGONAL
  shows the solo price, the strip the same as a bar in a track as long as the whole
  allowance, and a CELL the remainder `pair − solo_i − solo_j` in points of cost
  premium; ✕ = no design within the allowance has both. It separates two causes
  that `geom` mixes:
  - *each is expensive* — v13's electrolysis / DAC / CCS / battery cost 4.0 / 4.6 /
    4.1 / 3.3 % alone at half scale and their remainders are within ±1.2 pts. The
    staircase's joining order is, on v13, this price list.
  - *cheap alone, dear together* — PV + onshore wind: 0.4 % and 0 % alone, 3.1 %
    together. On the demo the top pair (retrofit + housing, +1.4 pts) is of this
    kind, and there the joining order is NOT the price list.
  The sum of the solo prices is a reference, not a bound (cost is convex, not
  additive). **Raising only**: biomass at or below a quarter of its range costs
  3.2 % and no floor shows it. Not live under the user's brushes or budget — like
  every other matrix metric it describes the unconstrained body.
- **The caption is always two fixed lines** now (it was two only with the staircase
  on): the first answers the cursor, the second is the standing key. `.head` wraps,
  because with a facet docked five metrics + the level selector no longer fit.
- `metric=` in the share hash is written only when it differs from the default, so
  **links made before this date carry no metric and now open on Pearson**, not dcor.

## Data — 9 axes = 9 technologies (cost is NOT a design axis)

**Units** (shipped in the npz as `units`, surfaced via `/api/meta`, abbreviated by
`colors.ts:shortUnit`):

| axes | quantity | unit |
|---|---|---|
| nuclear · photovoltaics · wind_offshore · wind_onshore · electrolysis | installed power capacity | **GW** |
| battery · biomass | energy capacity | **GWh** |
| DAC · ccs_lump | capture-rate capacity | **ktCO₂eq/h** |
| net_present_cost (not an axis) | total system cost | **MEur** — `c_star` ≈ 1.259e6 MEur (~€1.26 tn), `epsilon` = **0.1** |

`ccs_lump` is a **lumped** axis over six technologies (`BF_BOF_CCS`,
`biomass_plant_CCS`, `cement_post_comb`, `natural_gas_turbine_CCS`, `NG_DRI_CCS`,
`SMR_CCS`) — `/api/meta.axis_members` carries the membership. Note `epsilon` is 0.1
in v13, i.e. designs within **+10%** of cost-optimal; PROCESSES.md §1 still says 0.05.

Axes: `nuclear, photovoltaics, wind_offshore, wind_onshore, electrolysis, DAC,
battery, ccs_lump, biomass`.

- `polytope_NN.npz` — `A`(m,10), `b`, `X`, `name_list` (10, last = cost). At load,
  `data.py` **Fourier–Motzkin projects cost out** → a clean **9-D** technology
  polytope `{x : A·x ≤ b}` (~219 rows) with near-optimality (`cost ≤ (1+ε)c*`)
  baked in. **`z_star`** = the cost optimum (9-D techs); **`u_star`** = per-axis
  fmax normalization maxima (`phys = norm × u_star`), **NOT** the optimum.
- **Samples are generated, not shipped** (2026-07 migration; the old
  `polytope_samples_NN.npz` was dropped). `Dataset.__init__` runs uniform
  **hit-and-run** (`generate.hit_and_run` from the Chebyshev center) over the 9-D
  polytope to produce the normalized cloud. The count is chosen on the landing
  page (default **20k**; outside **1k–100k** the build endpoints reject with 422 —
  they do not clamp), seeded (42) for reproducibility.
  A single generated chain → `diagnostics.rhat`/`ess` are **empty** (not
  meaningful); the file-based default (`load_default`) generates `DEFAULT_N_SAMPLES`
  (env, 20k) lazily. `Dataset` still accepts a `samp` npz mapping for back-compat.
- **Display payload cap.** The cloud may be 100k designs, so `/api/projection` and
  `/api/samples` both take `sample=N` and serve the **same** seeded subset
  (`_display_subset`, rng 42, sorted). The frontend passes one `DISPLAY_N` (50k) to
  both, which is why projected points and raw rows line up positionally — change
  one call site and you must change the other.

## Demo dataset (synthetic, for workshops)

`backend/data/polytope_0_infrastructure_demo.npz` — "Riverside city plan (demo)",
**8 axes**, built by `backend/scripts/make_demo_polytope.py`. A municipal capital
plan (metro/tram/cycle/bus, housing, retrofit, district heating, flood defence)
hitting four statutory targets under three shared resource limits; `c*` ≈ €10.1 bn,
ε = 0.1, builds in ~3 s at 20k. **Every number in it is invented** — a disclaimer
key travels inside the npz, and the friendly name carries "(demo)".

- **It exists because the taxonomy is only half-demonstrable on v13.** `band` and
  `locked` never occur there at ε = 0.1; this body has 3 bands, plus an
  `at_least_one`, and dCor reaches 0.90 vs v13's 0.33.
- **The stem sorts BEFORE `polytope_13` on purpose.** `data.py:_resolve` takes the
  *last* glob match, so a name like `polytope_demo` would silently become the
  shipped default for id-less requests. Verified: the default still resolves to
  `polytope_13.npz`.
- **The axis ORDER is load-bearing.** The guided tour has no dataset-specific
  knowledge — it caps `axes[0]` to show "costs options, forces nothing" and
  `axes[1]` for the opposite. Measured here: `heat_mw` forces nothing, `retrofit`
  forces housing ≥ 8.9k and flood ≥ 20.1 km. They lead the list for that reason.
- Cost is written as an **epigraph column** exactly like the upstream file (one
  row `c_norm·x − ε·c*·t ≤ c*`, plus `0 ≤ t ≤ 1`), so `_eliminate` recovers
  `c·x ≤ (1+ε)c*` at load. `A` acts on **normalised** coordinates
  (`phys = norm × u_star`); `u_star` is the per-axis LP max over the near-optimal
  body, `z_star` the physical optimum. `X` is optional and omitted.
- Run of show + the numbers: **`docs/WORKSHOP_DEMO.md`**.

## API (backend/app/main.py)

`/api/health`, `/api/meta`, `/api/projection`, `/api/color` (accepts
`net_present_cost`), `/api/samples` (ships `cost`/`cost_premium`),
`/api/extremes`, `/api/dependence` (pearson / dcor / mi + `geom`, `price`, `baseline`), `/api/shadow_pairs`, `POST /api/shadow`, `POST /api/outline`, `POST /api/density`,
`POST /api/design_at`, `POST /api/third_levers`,
`POST /api/conditional`, `POST /api/range_at`, `/api/triples`, `/api/staircase`,
`POST /api/flexibility` (also returns the constraints' `price`), `POST /api/marginals`,
`POST /api/generate` (ships `cost`/`cost_premium` per candidate), `/api/clusters`,
`/api/datasets` (list preloaded polytopes), `POST /api/build/preloaded`
(`{dataset_id, n_samples}`), `POST /api/build/upload` (multipart polytope-only
`.npz` + `n_samples` form field). Every body that solves over the polytope takes an
optional `budget` — a cost ceiling on the 0..1 epsilon band; see *Cost* below.

**Dataset building.** The landing page builds a dataset before the tool loads.
Both build endpoints: validate (`validate_polytope`, 422 on mismatch) →
`sessions.create` (constructs the `Dataset`, which **generates the sample cloud**,
and writes the recipe) → **eagerly warm** dependence/shadow_pairs/extremes/flex so
views open instantly → return the `/api/meta` payload **carrying the session id**.
`n_samples` outside 1k–100k is a 422 (`_require_n`), **not** clamped.
Frontend `reloadAll()` re-fetches every view. Uploads are polytope-only (~tens of
KB); the build request itself can take ~30s at 100k samples + eager LPs, so nginx
keeps a long `proxy_read_timeout`.

## Sessions — multi-tenant + persistent (`backend/app/sessions.py`)

There is **no "active dataset"**. Each build mints a session id; every request
names the dataset it wants via the **`X-Dataset-Id` header** (set once in
`api.ts`'s `fetchRetry`) or **`?ds=`** (so links are shareable and curl / `/docs`
work). Requests with no id get the shipped default. Resolution happens in the
`current_dataset` FastAPI dependency — endpoints take `ds: Dataset =
Depends(current_dataset)` and never reach for module state.

- **Persistence is a recipe, not a snapshot.** `SESSION_DIR/<id>/session.json`
  stores `{source, stem, n_samples, seed, name}` (+ `polytope.npz` for uploads,
  ~46 KB). Hit-and-run is seeded, so replaying the recipe regenerates the *same*
  cloud — verified byte-identical across a container restart. A session is a few
  KB on disk instead of 1.4–7 MB.
- **Memory is bounded.** Only the `MAX_SESSIONS` (env, default 8) most recently
  used stay resident, LRU. Evicted ids still resolve — they just cost a rebuild
  (~5 s at 20k, ~13 s at 100k). A per-id lock keeps concurrent requests from
  regenerating the same cloud N times.
- **Caches are per dataset.** Shadows/dependence/extremes/flex live in `ds.cache`
  (see `generate._slot`). They used to be module globals, which silently made the
  backend single-tenant: a second user's build served the first user's LP results.
- **Frontend.** The id is kept in `localStorage` *and* the URL; on boot `App`
  tries `getMeta()` with it, entering the tool directly on success and falling
  back to the landing page on 404 (`UnknownDataset`). Clicking the **dataset chip**
  returns to the landing page but **does not clear the id** — it used to, which
  made it a one-way door: the id was the only handle on the built cloud, so backing
  out meant regenerating it. `App.resumeMeta` holds the session you stepped away
  from and the landing page shows "← keep exploring <name>" for as long as it does;
  `adoptSession` overwrites the id only when a new dataset is actually built. Recipes older than `SESSION_TTL_DAYS` (env, default 30) are swept at
  startup.
- `docker-compose.yml` mounts `./backend/sessions`, so `up --build` doesn't send
  everyone back to the landing page. On Kubernetes without a PVC, sessions live
  only as long as the pod — the id still resolves for as long as it does.

## Dev / commands

```bash
docker compose up --build                 # frontend :5173 · backend :8000 (/docs)

# local hot-reload
cd backend && DATA_DIR=./data uvicorn app.main:app --reload --port 8000
cd frontend && npm run dev                # Vite proxies /api → 127.0.0.1:8000

# quality gates (run before pushing)
cd frontend && npm run check && npm run build
```

Deploys to ETH IVIA via `helm/` (see commit history / CI). No projection cache /
PVC anymore (PCA is live).

## Gotchas (learned the hard way — see PROCESSES.md §14)

- **The demo scenario in the guided tour is a two-parter on purpose.** Capping
  offshore wind leaves 11.7% of the space but forces *nothing* (this polytope is a
  weakly-coupled box); capping onshore wind leaves 2.5% and puts a floor under PV.
  Showing only the first case makes the tool look inert — the contrast is the
  lesson. Don't "fix" the tour by dropping the second half, and don't write step
  text asserting numbers: an uploaded polytope has its own (PROCESSES §10.14).

- **Never cache polytope-derived results in a module global.** Every user holds a
  different dataset; a global cache serves one user's LPs to another. Hang it off
  `ds.cache` (`generate._slot`). Same rule for "the current dataset" — it is a
  request parameter, not module state.

- **PCA is the only backend projection, computed live.** t-SNE/UMAP removed; STAR
  is a frontend linear projection. No cache, no HTTP 425.
- **fmax normalization.** `phys = norm × u_star` for the 9 techs (offset 0). Use
  `*_norm` for projection/distance, `*_phys` for display.
- **Docker images are immutable** — edits need `docker compose build <svc> &&
  up -d <svc>`; "my changes vanished" = stale image.
- **Vite proxy targets `127.0.0.1`, not `localhost`** (Node ≥17 IPv6 `::1` vs
  IPv4-only uvicorn).
- **The `data-theme` write MUST be an `$effect.pre`.** Canvases read their colours
  off the live CSS variables (`canvasTokens()`) and their render effects also
  depend on `theme`. Svelte does not order sibling effects, so with a plain
  `$effect` the canvas could repaint *before* `<html data-theme>` was updated,
  baking the previous theme's values in with nothing left to re-trigger it — the
  rail sat exactly one theme behind until you happened to brush it. Pre-effects
  run before every render effect in the flush. Measured: the baked amber now
  matches the theme immediately instead of inverting.
- **Svelte 5 `$effect`**: never write state an effect also reads (infinite loop).
  Layout effects write scales; render effects only read.
- **regl-scatterplot**: color value in the 3rd tuple slot (`valueA`), normalized
  to [0,1]; set `zDataType` explicitly.
- **Debounce ≠ cancellation**: every debounced fetch that writes state needs a
  sequence token or response-identity check, or out-of-order responses clobber
  newer state.
- **Hiding an axis ≠ constraining one ≠ marginalizing one.** Keep the three apart;
  conflating them is the single most confusing thing the UI can do.
  - *Hide* (the axis-label menu; the list in Settings is only the un-hide) does not
    shrink the body: a hidden axis still constrains every other one, and dropping it
    from the view can never make an infeasible set feasible. What it DOES change is
    which space the distributions are read in — **the violins re-measure in the
    projection onto the axes you kept** (worldview B, `POST /api/marginals`), so
    hiding an axis reshapes them. This used to be a pure no-op with zero network
    traffic; it no longer is. Everything else still ignores it: **dCor values, the
    facets, the flexibility bands, Map (PCA), StarWheel and the radar glyphs** — the
    middle two because projection genuinely leaves them invariant, the rest because
    a subset would need a refit.
  - *Constrain* (drag along a row, or a typed limit) adds halfspaces and genuinely
    shrinks the body. This is what `allConstraints` drives; `min == max` is valid
    for `/api/flexibility` but `generate()` needs a thin band (`radius >= 1e-7`).
  - *Marginalize* is exact for pairs via `shadow()`; there is no k-D endpoint.
- **Self-generated samples = a single hit-and-run chain**, so `meta.diagnostics`
  rhat/ess are empty — don't surface convergence stats as if from the old
  multi-chain file.
- **`net_present_cost` is a readout, not an axis.** It is not in `ds.axes` and
  never gets a Profiles row, but `/api/color` accepts it and `/api/samples` ships
  `cost`/`cost_premium` beside the rows. See *Cost* below.

## Cost: a derived readout and a ceiling, never a tenth axis (2026-08-30)

`data.py:_eliminate` still FM-projects cost out — the 9-D body is unchanged — but
the **epigraph rows are kept** (`_cost_A`, `_cost_k`, `_cost_b`), because cost was
never a coordinate. In the file it is an epigraph variable: 1 row caps it (`t ≤ 1`)
and **66** read `a_r·x − k_r·t ≤ b_r`, i.e. `t ≥ (a_r·x − b_r)/k_r`. Their upper
envelope is the *cheapest realization* of a mix:

```
cost_norm(x) = max_r (a_r·x − b_r)/k_r      cost_phys = c_star·(1 + ε·cost_norm)
```

FM eliminated `t` by asserting **∃t**, which is exactly `envelope ≤ 1` — so the
projection kept the affordability test and threw away the value. Keeping the
pieces gives the value back for one matmul. Measured on v13: 66 interior stored
vertices reproduce their recorded cost to **4.3e-09**; the 135 on the ceiling sit
0.035–0.42 *above* the envelope, exactly as an epigraph implies (they are recorded
at the cap, not at their own cheapest realization).

- **`Dataset.cost_norm/cost_phys/sample_cost`** — vectorized, no LP. Every design's
  cost is computed once at build (`_cost`), which is what makes colour-by-cost, the
  hover readout and the budget filter free on the frontend. `has_cost` is false for
  a polytope with no epigraph rows (or no `c_star`) and every cost surface hides.
- **The ceiling is a CONSTRAINT, not a filter.** `budget` is a premium on the same
  0..1 band (1/null = off) and becomes one halfspace per envelope piece
  (`Dataset.budget_rows`), appended in **`generate._constrained_system`** — the one
  choke point, so flexibility, shadow, generate and marginals all inherit it.
  Verified: at +0.5% the exact nuclear ceiling drops 110 → 96 GW, and the
  `wind_onshore × photovoltaics` facet's area falls 3.3e7 → 4.0e6 (boxiness
  0.78 → 0.67 — a tighter budget makes technologies *more* coupled).
- **There is no cost FLOOR and there must never be one.** `cost ≤ t` is convex
  (a sublevel set of a convex function); `cost ≥ t` is its complement and is not a
  polytope. The UI offers a ceiling that slides down, never a two-handled band.
- **`POST /api/flexibility` also returns `price`** — `generate.price()`, the
  cheapest design satisfying the current constraints, solved in the LIFTED space
  (reintroduce `t`, keep the pieces, minimize `t`). It rides on the call the rail
  was already making, so the ranges and their price are always from the same body.
  The *most expensive* design in a region is a convex maximization — don't add it.
- **Frontend.** `budget` lives in `App`, `budgetArg` is null when off (so caches
  never see a no-op key), and it is reset on dataset change (ε and c* both move).
  The affordable rows go through the **existing selection channel** (`viewSelected`
  = affordable ∩ user selection): a ceiling reads exactly like a lasso over what
  you can afford, so the Map dims and the violins re-shape with no new plumbing.
  `inRegion` counts affordable rows too — a tight ceiling is precisely when the
  cloud stops being able to describe the region and resampling should be offered.
- **Where it surfaces**: Settings → *Budget* (first section — it reframes
  everything under it), an amber `budget +N%` chip in the topbar whenever it is
  tightened (the standing reminder, and the way back), the price on the **lead
  line** of the limits strip (`costs +0.35% (4,428 M€) · forces`) rather than a
  line of its own — `.lim-slot` is fixed-height, so a second line clips, and
  growing it re-pitches every violin. Plus `net_present_cost` in *Color by* and a
  ruled-off cost row in the hover tooltip. **`net_present_cost` is no longer dead
  code** — `/api/color` serves it and `/api/samples` ships `cost`/`cost_premium`
  alongside the rows.
- The v13 cloud's **median premium is +7.81%** — designs on screen differ by
  ~€110 bn, so "they all cost the same" is the single most valuable misreading to
  correct. **Quote the median, never the span.** Min and max are extreme order
  statistics and walk toward the band ends as you sample more: measured at seed 42,
  the minimum is **+1.31% at 2k, +0.43% at 20k, +0.046% at 50k** while the median
  holds to three decimals. An earlier version of this line quoted "+1.13% to
  +9.99%" as a property of the dataset; it was a property of one cloud.
- **A budget empties the CLOUD long before it empties the BODY**, because the
  optimum is a single point no sample lands on. At the default 20k the resample
  offer appears at a ceiling of **+3.37%**, where the affordable count crosses
  `VOL_TRUST_K` (200) — not at ~+1.2%, which leaves **three rows** (+2.0% leaves
  20, +1.0% leaves one). That is the under-sampled path, not a bug. Lead with the
  premium, not the absolute: the upstream cost data is provisional.

## Theming (light/dark)

Tokens live in `app.css` under `:root` (dark) and `:root[data-theme="light"]`.
**Light is a selected set, not an inversion** — every value was contrast-checked,
and both themes are audited in full (see below). **A white-on-dark wash and a
black-on-white wash at the same alpha do NOT read the same**: light-on-dark blooms,
dark-on-light does not, so the light `--s-*`/`--b-*` scrims are ~1.4x their dark
counterparts and the fixed greys (`--rule`, `--field-border`, `--axis-line`) are a
step darker. Copying a dark alpha straight into light is the single most common way
this theme loses its structure. `App` writes `data-theme` on
`<html>`; the OS preference only supplies the *initial* value, after which the
user's choice wins in both directions and persists to `localStorage`.

- **Use the tokens, never a literal.** The workhorses are the neutral scrims
  `--s-02/03/05/09` (surfaces) and `--b-08/12/20` (borders): the chrome is a white
  wash over a dark panel, and those become black washes over a white one. Also
  `--panel-glass`, `--halo` (marker outlines), `--tick` (white-on-dark marks),
  `--rule`, `--axis-line`, `--amber`, `--warn`, `--danger`, `--extreme`, `--limit`.
  Accent washes are `color-mix(in srgb, var(--accent) N%, transparent)`.
- **`--grid` is for chart scaffolding** (radar rings and spokes), NOT the `--s-*`
  scrims. The scrims are surface washes; asked to draw a hairline at their alpha
  the radar web came out at ~1.08:1 on white — completely invisible in light mode.
  `--grid` is tuned per theme (0.17 white / 0.22 black).
- **Pins store a palette SLOT, never a resolved colour** (`Pin.slot` →
  `colors.ts:pinColor(slot, theme)`). The pin palette is theme-dependent: dark
  keeps the airy pastels, which suit big filled marks on a dark panel but are
  1.2–1.6:1 on white, so light borrows the contrast-checked categorical steps.
  A colour baked in at pin time would keep the old theme's value after a flip.
- **Any "white mark" default is a light-mode bug.** `ParallelCoords.overlayColor`
  defaults to `null` = `--tick`, and the interpolated `RadarGlyph` takes
  `var(--tick)`; both were literal `#ffffff` and vanished on a light panel. Pass a
  colour only when it *means* something (a pin's identity).
- **A canvas holds baked pixels — CSS cannot restyle it.** `ParallelCoords`
  (violins, flex bands) and `ScatterGL` read live token values via
  `colors.ts:canvasTokens()/themeToken()` and repaint when the **`themeTick`**
  prop changes. Any new canvas colour must go through those, and its render
  `$effect` must read `themeTick`, or it will stay the old theme's colour.
- **The facet-category palette is theme-independent.** `#3987e5 / #d95926 /
  #199e70` was validated on *both* surfaces (all-pairs: CVD ΔE 10.2, normal 20.9,
  contrast 4.46:1 dark and 3.23:1 light), so `facets.ts` needs no light variant —
  one palette, nothing to drift. The reference light steps were tried and rejected:
  aqua `#1baf7a` is only 2.82:1 on white.
- **The heatmap ramp is theme-independent, on purpose.** The dependence matrix uses
  viridis in *both* themes (`colors.ts:ramp()` takes no theme argument, so a call
  site cannot reintroduce the drift). It used to switch to a single-hue teal ramp on
  light, on the argument that a sequential ramp's low end should recede into ITS
  surface — but the matrix is a legend-read value encoding, and a cell that changes
  hue when you flip the theme reads as a different VALUE. What flips instead is only
  what is *not* carrying the value: the 1px gap between cells (`--panel-glass`) and
  the labels. The in-cell number is chosen against the **cell**, not the theme —
  `.val` is white below `VAL_INK_AT` and `#10151c` above it, a deliberate pair of
  literals, because the surface it sits on no longer depends on the theme. The
  crossover of the two contrast curves is t = 0.475, where both land at ~4.4:1 (the
  old 0.55 threshold left a 3.37:1 worst case). **Since 2026-11-30 the ink is
  computed from the fill (`darkInkOn`) and the signed metrics use a diverging ramp
  whose NEUTRAL does follow the theme — see *The matrix: fixed scale…* above.**
  The MARK ramp (scatter points, PC lines, facet dots) is still theme-dependent —
  those sit on the surface and have to stay visible against it.
- **Frost, not shadow.** `--shadow-md/lg` are `none`; panels are separated from
  what is behind them by `--panel-glass` (62% dark / 72% light) + `backdrop-filter:
  blur(22px) saturate(180%)` + a `--b-12` border. The `saturate` is what makes it
  read as *frost* rather than a grey veil — it keeps the colour of what is
  underneath alive. With no cast shadow the border does real work, so don't drop
  it. The tokens are kept rather than deleted so a component reaching for
  `--shadow-lg` gets `none` instead of an invalid declaration voiding its rule.
- **Panels floating on the map must be OPAQUE, not glass.** `--panel-glass` is
  72/88%, and a 20k-point cloud reads straight through it — the hover tooltip and
  the cluster labels were both unreadable over dense regions. They use
  `--panel-solid` + a small blur. The tooltip also had `background:
  var(--on-accent)f2`, i.e. token-string concatenation: it only parsed because
  both values happen to be 6-digit hex, and `--on-accent` is the *text* colour for
  accent fills, so in dark mode the tooltip was a dark green card. **Never
  concatenate onto a var().**
- **Light mode gives the violins a cool blue** (`--violin-fill/-line`), not the
  neutral grey dark mode uses. On white a mid-grey outline reads as a drop shadow
  of the row rather than as a mark, and it went muddy where it crossed the warm
  amber flexibility band. ~4.2:1 on white, ~4:1 over the band.
- **The Profiles legend swatches are mini-SVGs and must use the TOKENS.** They were
  drawn with the dark theme's literal `rgba(139,148,158,…)` / `rgba(244,180,60,…)`,
  so in light mode the key showed different colours from the marks it explains.
- **The BACKGROUND is flat; the panels above it are not** (2026-08-23). `--page`
  is one solid colour per theme — it used to be a pair of radial gradients, and
  that fade is gone for good, on the landing page too. Everything sitting *on* it
  keeps its glass: `.panel` is translucent `--panel-glass` + `backdrop-filter:
  blur(10px)` + `--shadow-lg`, and the marker glows / text shadows are intact.
  Flattening the panels as well was tried for about an hour and reverted — with a
  flat ground *and* flat panels there is nothing left to separate a floating
  popover from the chart behind it. If you flatten again, flatten one layer only.

## Scale limits (measured)

Build 2.2 s (20k hit-and-run) · one facet shadow 71 ms · all 36 pairs 2.4 s ·
dependence 0.7 s. The **facet sweep is the quadratic term**: C(n,2) shadows, so
16 axes ≈ 15 s, 20 ≈ 30 s, 24 ≈ 47 s, 40 ≈ 245 s.

- **`MAX_AXES = 24`, `WARN_AXES = 16`** (`data.py`), enforced in
  `validate_polytope` (422). Both walls land at ~24: the facet warm above, and the
  Profiles rail, whose rows hit the 5 px violin floor around there.
- **`shadow_pairs` is time-bounded** (`budget_s`, default 25 s) and computes
  most-coupled-first, so the interesting pairs are ready even when it truncates.
  Truncated sweeps are **not cached** — the leftovers come back `pending` and the
  matrix fetches them singly. Don't remove that fallback.
- **`shadow_pairs` carries the polygons**, so the matrix draws every mini-outline
  from ONE response (~19 KB). It used to fire one request per pair: 36 at 9 axes,
  276 at the cap. The API returns each pair once in canonical order, so a cell
  needing (column, row) transposes the polygon and swaps LR/UL (`api.ts:flipGaps`)
  — LL and UR are fixed under transpose.

## Facet shape taxonomy (`generate.py`)

A facet is an orthogonal projection of a convex body, so it is **always convex** —
no holes, no reflex vertices — and its bounding box is tight, so it touches all
four sides. The only structural freedom left is **which corners of the box it
cannot reach**, which makes the classification complete rather than ad hoc.

`corner_gaps(poly)` normalizes the facet into the unit square (scale-free, so
GW×GW and GW×ktCO₂/h pairs compare) and returns the Chebyshev gap from each
corner; `classify_facet` labels it. Both ride along on `/api/shadow` and
`/api/shadow_pairs` as `corner_gaps` + `shape`.

| gap cut | category | statement |
|---|---|---|
| none | `independent` | choose the two separately |
| UR | `tradeoff` | cannot both be large |
| LL | `at_least_one` | cannot both be small |
| LR / UL | `dependency` | **directional** — `needs` at scale requires `needed` |
| LL+UR | `band` | substitute one-for-one; total pinned |
| UL+LR | `locked` | must move together |

**A fourth metric reads the coupling off the FACETS, not the cloud**
(`generate.geometric_coupling`, `/api/dependence.geom`, the `geom` button):
`1 − boxiness` per pair — the share of the rectangle of individually-possible
combinations that is *not* jointly possible. The shadow's bounding box IS the pair
of exact per-axis LP ranges (verified against `flexibility`), so it is scale-free
and comparable across pairs; it is deterministic, sample-free, and free to compute
(it reads the shadows the build already did). **It is not a better estimator of
the same thing — it is a different question.** Geometry asks whether a combination
is *possible* (counting excluded area); dCor asks how the designs *distribute*
(weighting each combination by how many complete designs realize it). Measured on
v13 they rank differently — Spearman **0.62** — and in both directions:
`DAC × biomass` is nearly a full box (geom rank 25) yet second strongest by dCor,
while `electrolysis × ccs_lump` is geom rank 3 and dCor rank 22. The matrix
re-clusters per metric, so `geom` also re-orders the axes: nuclear drops out as
geometrically independent of everything (.00–.04) and DAC/ccs_lump/battery/electro
form one block (.31–.36). `geom` is **null unless every pair's facet is cached** — a missing pair used to be
zero-filled, and a cell reading 0 is a claim ("geometrically independent"), not an
absence of data. `geometric_coupling` reads `ds.cache["shadow"]` directly and never
goes through `shadow_pairs` on its own above 16 axes (a truncated sweep is not
cached, so `/api/dependence` re-entered the 25 s budget on every request). The
button is not offered when `geom` is null, and `App.effMetric` falls back to dCor
**as the metric** — the matrix used to show dCor values under the geom label.

**The threshold is a live control, not a constant.** `generate.py` classifies at
the default for API consumers, but the frontend re-classifies from the raw gaps
(`lib/facets.ts`) so the Settings slider re-labels with no refetch — the two
implementations are verified to agree on all 36 pairs, `needs` included. A
data-driven θ was **tried and rejected**: the largest jump in v13's sorted gaps
falls at 0.216, which reclassifies `DAC × biomass` (the only `at_least_one`) and
`photovoltaics × biomass` as independent. The distribution is dominated by the 21
trade-offs at 0.25–0.42, so any break-finder tracks that cluster and swallows the
rare categories. Categories are not separable by gap magnitude — only materiality
is. See PROCESSES.md §10b.

`GAP_EPS = 0.15` is calibrated on v13: near-box pairs top out at 0.11, trade-offs
start at 0.25. On v13 the split is **21 tradeoff · 10 independent · 4 dependency ·
1 at_least_one**; `band`/`locked` do not occur (ε=0.1 is generous) but are detected
so a tighter or uploaded polytope isn't mislabelled. Verified against independent
LPs: pinning nuclear to its lowest *or* highest 2% leaves PV's range untouched;
maxing ccs_lump lifts biomass's floor to 89% of its range; pinning DAC low forces
biomass to 61% of its.

**Palette** (matrix upper triangle + facet header): validated with the dataviz
skill's checker on the **all-pairs** pairlist against this app's panel (`#141b24`)
— a matrix puts any two categories side by side, so adjacent-only validation is
not enough. `tradeoff #3987e5 · dependency #d95926 · at_least_one #199e70`, with
`independent` deliberately neutral so structure is what pops. **Three hues is the
cap** — every 4th candidate failed the normal-vision floor — so `band`/`locked`
share the neutral fill and are told apart by a dashed outline plus their label.
Identity is never colour-alone: the mini outline *is* the shape, the legend is
always present, and the caption spells out the sentence.

**All six categories get a legend key** (`facets.ts:CATEGORIES`); the two `DASHED`
ones appear only when the current threshold actually produces them, so v13 — where
neither ever occurs — is unchanged. They used to be collapsed into a non-clickable
`+ N band/locked` overflow label, which was fine while they never happened and
badly wrong once they did: on the Riverside demo the **two most strongly coupled
pairs in the whole matrix** (dCor 0.91 and 0.90) are bands, and because the legend
keys are also the category *filters*, they were the only pairs you could not
isolate. Don't re-collapse them. The key's swatch is dashed to match
`.facet-mini.dashed`, and the `i` explainer lists all six, because the taxonomy is
complete — four labels describe a different taxonomy than the matrix draws.

## Optimum: `z_star`, not `u_star` (data issue RESOLVED)

`docs/OPTIMUM_DATA_ISSUE.md`: the old "optimum outside the polytope" was a misread.
**`u_star` is the per-axis normalization maxima** (→ unit corner `[1,…,1,0]`), not
the optimum. The **real optimum is `z_star`** (v08+), verified *inside* the polytope
(`A·z_star ≤ b`, 0 violations). `data.py` loads the optimum from `z_star`;
`self.u_star` is a back-compat alias holding the optimum so `/api/meta` and the
"u* optimum" pin stay correct. Caveat: the upstream data is **provisional** (the
producer is fixing an algorithm-accuracy flaw), so treat absolute magnitudes as
indicative. Nothing is precomputed from it — PCA runs live on every request, so a
new `polytope_NN.npz` needs no rebuild step, just a fresh dataset build.
