<script lang="ts">
  import { onMount } from "svelte";
  import { scaleLinear } from "d3-scale";
  import { getShadow, getThirdLevers, getConditional, getPairDensity, getRangeAt, type Shadow,
           type ShadowPair, type ConstraintInput, type ThirdLever, type ConditionalFacet,
           type DensityGrid } from "./api";
  import { densityBands, gridTransform } from "./density";
  import { colorFor, shortUnit, themeToken } from "./colors";

  // Facet view: the exact 2-D shadow (orthogonal projection) of the near-optimal
  // polytope for one axis pair — boundary computed by LPs on the backend, samples
  // drawn inside for density. The MGA-standard way to read trade-off facets.
  // Which pair is shown is the caller's business: the Coupling matrix drives it
  // through `selectPair`, so there is no picker or ranked list in here.
  let {
    fields = [],
    values = [],
    activeFields = [],
    colorValues = [],
    colorCategorical = false,
    theme = "dark",
    colorMin = 0,
    colorMax = 1,
    constraints = [],
    selected = null,
    selectPair = null,
    shadowPairs = [],
    budget = null,
    units = {},
    pins = [],
    showOptimum = true,
    third = null,
    onthird,
    onbox,
    oncut,
    onconsumepair,
  }: {
    fields: string[];
    values: number[][]; // physical, all axes (sample rows)
    activeFields?: string[];            // dimensions enabled in Settings ([] = all)
    colorValues?: number[];
    colorCategorical?: boolean;
    /** selects the mark ramp and forces a canvas repaint */
    theme?: "dark" | "light";
    colorMin?: number;
    colorMax?: number;
    constraints?: ConstraintInput[];
    selected?: number[] | null;
    selectPair?: { x: string; y: string } | null;  // one-shot drill-down from the heatmap
    /** boxiness-ranked pairs the parent already holds. Only used to fall back to a
        still-valid pair if the drawn one's axes get disabled — we never fetch them
        ourselves (the matrix that drives us is built from the same payload). */
    shadowPairs?: ShadowPair[];
    /** cost ceiling on the epsilon band, or null. It is a constraint like a
     *  brush — the highlighted polygon is the facet of the budgeted body. */
    budget?: number | null;
    /** physical unit per axis name — the ticks carry it, like the Profiles rows */
    units?: Record<string, string>;
    /** pinned designs (values aligned to `fields`), drawn as lettered markers so
     *  a design pinned on the Map can be located on any facet */
    pins?: { letter: string; color: string; values: number[] }[];
    /** draw the cost optimum (the same flag as the rail's ticks and the Map's ◯) */
    showOptimum?: boolean;
    /** a THIRD axis whose effect on this facet is contoured over it (controlled
     *  by the host, so a three-way chip in the matrix can open it directly) */
    third?: string | null;
    onthird?: (axis: string | null) => void;
    /** a rectangle dragged on the facet = a cut on BOTH drawn axes at once;
     *  null = a plain click, asking to clear those two cuts */
    onbox?: (box: { axis: string; min: number; max: number }[] | null) => void;
    /** a contour of the third lever was clicked: require that much of it */
    oncut?: (cut: { axis: string; min: number; max: number }) => void;
    onconsumepair?: () => void;         // ask the parent to clear selectPair once applied
  } = $props();

  // A pair is selectable only when both of its axes are enabled in Settings.
  const activeSet = $derived(new Set(activeFields));
  const pairActive = (p: { x: string; y: string }) =>
    activeFields.length === 0 || (activeSet.has(p.x) && activeSet.has(p.y));

  const SHORT: Record<string, string> = {
    photovoltaics: "PV", wind_offshore: "wind-off", wind_onshore: "wind-on",
    electrolysis: "electro", net_present_cost: "cost",
  };
  const short = (s: string) => SHORT[s] ?? s;
  // Same numbers the Profiles rail prints for the same LP extents: thousands
  // separators, never an exponent ("1.8e+4" beside the rail's "18,286 GWh" read
  // as two different quantities).
  const fmt = (v: number) =>
    Math.abs(v) >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 0 })
    : Math.abs(v) >= 100 ? v.toFixed(0)
    : Math.abs(v) >= 1 ? v.toFixed(1)
    : Math.abs(v) < 5e-3 ? "0" : v.toFixed(2);
  const unitOf = (axis: string) => shortUnit(units[axis]);

  let sel = $state<{ x: string; y: string } | null>(null);

  // Still-drawable pairs, most structured (lowest boxiness) first — the fallback
  // order when the drawn pair stops being valid.
  const activePairs = $derived(
    shadowPairs.filter(pairActive).sort((a, b) => (a.boxiness ?? 1) - (b.boxiness ?? 1)),
  );

  // drill-down: a pair picked in the Coupling heatmap selects it here. selectPair
  // is a one-shot command — apply it, then ask the parent to clear it. Critically,
  // this effect depends only on selectPair (it never reads `sel`), so clicking
  // other facet cards afterwards is NOT overridden back to the drilled pair.
  $effect(() => {
    const p = selectPair;
    if (p) { sel = { x: p.x, y: p.y }; onconsumepair?.(); }
  });
  let baseShadow = $state<Shadow | null>(null);
  let consShadow = $state<Shadow | null>(null);
  let err = $state<string | null>(null);

  let plotEl: HTMLDivElement;
  let ptsCanvas: HTMLCanvasElement;
  let W = $state(0), H = $state(0);

  const M = { top: 14, right: 16, bottom: 38, left: 64 };

  onMount(() => {
    const ro = new ResizeObserver(() => {
      if (!plotEl) return;
      W = plotEl.clientWidth;
      H = plotEl.clientHeight;
    });
    ro.observe(plotEl);
    // registered by hand: it must be NON-passive to stop the page scrolling
    // under a zoom, and a declarative handler does not guarantee that
    plotEl.addEventListener("wheel", onWheel, { passive: false });
    return () => { ro.disconnect(); plotEl?.removeEventListener("wheel", onWheel); };
  });

  // If the selected pair's axes get disabled in Settings (or none is chosen yet),
  // fall back to the top still-active pair so the plot never shows a hidden axis.
  // Converges in one step: once sel is an active pair the condition is false.
  $effect(() => {
    if (!shadowPairs.length) return;
    if ((sel && !pairActive(sel)) || (!sel && activePairs.length)) {
      sel = activePairs.length ? { x: activePairs[0].x, y: activePairs[0].y } : null;
    }
  });

  // load the base (cached) shadow for the selected pair. Responses carry their
  // pair identity (r.x/r.y) — only accept the one matching the live selection,
  // so rapid pair-clicks with out-of-order responses can't desync the plot.
  $effect(() => {
    const s = sel;
    if (!s) return;
    getShadow(s.x, s.y, [])
      .then((r) => { if (sel && r.x === sel.x && r.y === sel.y) baseShadow = r; })
      .catch((e) => (err = (e as Error).message));
  });

  // load the constrained shadow (debounced; brushing fires rapidly). The old
  // constrained polygon is cleared immediately on any pair/constraint change —
  // it must never be drawn against another pair's scales — and a sequence token
  // discards stale responses (clearTimeout can't cancel an in-flight fetch).
  let consTimer: ReturnType<typeof setTimeout> | null = null;
  let consSeq = 0;
  $effect(() => {
    const s = sel;
    const cons = constraints;
    const bud = budget;
    const my = ++consSeq;
    consShadow = null;
    if (!s || (!cons.length && bud == null)) return;
    consTimer = setTimeout(() => {
      getShadow(s.x, s.y, cons, bud)
        .then((r) => { if (my === consSeq && r.x === s.x && r.y === s.y) consShadow = r; })
        .catch(() => { if (my === consSeq) consShadow = null; });
    }, 300);
    return () => { if (consTimer) clearTimeout(consTimer); };
  });

  // ---- the density of designs over the facet ----------------------------------
  // Estimated on the server from hit-and-run chords inside the body being asked
  // about (see generate.density_grid): the pristine facet's is cached there per
  // pair, a constrained/budgeted one is a fresh half-second estimate. Dots said
  // "a design exists here" a few thousand times; this says how MANY do.
  let density = $state.raw<DensityGrid | null>(null);
  let densBusy = $state(false);
  let densSeq = 0;
  $effect(() => {
    const s = sel, cons = constraints, bud = budget;
    const my = ++densSeq;
    density = null;
    if (!s) { densBusy = false; return; }
    densBusy = true;
    const t = setTimeout(() => {
      getPairDensity(s.x, s.y, cons, bud)
        .then((r) => { if (my === densSeq) density = r.feasible ? r : null; })
        .catch(() => {})
        .finally(() => { if (my === densSeq) densBusy = false; });
    }, cons.length || bud != null ? 300 : 0);
    return () => clearTimeout(t);
  });
  const bands = $derived(densityBands(density));
  const uid = Math.random().toString(36).slice(2, 8);
  // Dots are only drawn when they carry something the density cannot: a colour
  // encoding (one value per design), or a selection made on the Map (a lasso or
  // "similar" — a set of designs, not a region of the space).
  const mapSelection = $derived(
    !!selected?.length && !constraints.length && budget == null);
  const showDots = $derived(colorValues.length > 0 || mapSelection);

  // scales over the base shadow's bounding box (padded)
  const xi = $derived(sel ? fields.indexOf(sel.x) : -1);
  const yi = $derived(sel ? fields.indexOf(sel.y) : -1);
  // True feasible extent of the shadow (exact LP min/max of each axis over the
  // polytope) — this is what the violins below use as their axis domain too, so
  // the tick labels must show *these* numbers, not the padded drawing domain.
  const extent = $derived.by(() => {
    if (!baseShadow?.polygon.length) return null;
    const xs = baseShadow.polygon.map((p) => p[0]);
    const ys = baseShadow.polygon.map((p) => p[1]);
    return {
      x: [Math.min(...xs), Math.max(...xs)] as [number, number],
      y: [Math.min(...ys), Math.max(...ys)] as [number, number],
    };
  });
  // Drawing domain: pad 6% so the polygon isn't flush against the axes. Padding
  // never leaks into the labels, and we never pad *below* a true 0 (technology
  // capacities are non-negative — a padded −6.6 would be nonsensical).
  const domain = $derived.by(() => {
    if (!extent) return null;
    const pad = ([lo, hi]: [number, number]): [number, number] => {
      const d = (hi - lo) * 0.06 || 1;
      return [lo - (lo <= 0 ? 0 : d), hi + d];
    };
    return { x: pad(extent.x), y: pad(extent.y) };
  });
  // snap numerical −0 / floating-point dust (e.g. LP min = −1e−12) to a clean 0
  const tickFmt = (v: number, span: number) => fmt(Math.abs(v) < 1e-6 * (span || 1) ? 0 : v);
  // Square plotting box: both axes get the same pixel length, so the shadow's
  // shape isn't stretched by the panel's aspect ratio. Largest square that fits
  // inside the margins, centered in whatever space is left over.
  const geo = $derived.by(() => {
    const innerW = Math.max(0, W - M.left - M.right);
    const innerH = Math.max(0, H - M.top - M.bottom);
    const S = Math.min(innerW, innerH);
    const x0 = M.left + (innerW - S) / 2;
    const y1 = M.top + (innerH - S) / 2;      // top edge
    return { S, x0, x1: x0 + S, y1, y0: y1 + S };
  });
  // ---- zoom & pan --------------------------------------------------------------
  // `zoom` is the visible window in data units, null = the whole facet. Everything
  // is drawn through sx/sy, so it all follows. Same gestures as the Map: scroll
  // zooms about the cursor, drag pans, double-click resets. (Cutting both axes
  // with a rectangle moved to shift-drag — a plain drag cannot mean two things.)
  let zoom = $state<{ x: [number, number]; y: [number, number] } | null>(null);
  $effect(() => { sel; zoom = null; });       // a new pair starts unzoomed
  const view = $derived(zoom ?? domain);
  const MAX_ZOOM = 60;
  /** keep a window of the given span inside the full domain */
  const fit = (lo: number, span: number, [A, B]: [number, number]): [number, number] => {
    const a = Math.max(A, Math.min(B - span, lo));
    return [a, a + span];
  };
  function onWheel(e: WheelEvent) {
    if (!sx || !sy || !domain || !view) return;
    const r = plotEl.getBoundingClientRect();
    const px = e.clientX - r.left, py = e.clientY - r.top;
    if (!inSquare(px, py)) return;
    e.preventDefault();
    const f = Math.exp(-e.deltaY * 0.0015);
    const axis = (cur: [number, number], full: [number, number], at: number): [number, number] => {
      const fullSpan = full[1] - full[0];
      const span = Math.max(fullSpan / MAX_ZOOM, Math.min(fullSpan, (cur[1] - cur[0]) / f));
      const frac = (at - cur[0]) / (cur[1] - cur[0]);
      return fit(at - frac * span, span, full);
    };
    const nx = axis(view.x, domain.x, sx.invert(px)), ny = axis(view.y, domain.y, sy.invert(py));
    const whole = nx[1] - nx[0] >= (domain.x[1] - domain.x[0]) * 0.999;
    zoom = whole ? null : { x: nx, y: ny };
  }
  let pan: { px: number; py: number; x: [number, number]; y: [number, number]; moved: boolean } | null = null;

  const sx = $derived(view && geo.S > 0 ? scaleLinear().domain(view.x).range([geo.x0, geo.x1]) : null);
  const sy = $derived(view && geo.S > 0 ? scaleLinear().domain(view.y).range([geo.y0, geo.y1]) : null);

  // The user's own cut on either drawn axis, as a window across the plot — the
  // same band they dragged on that Profiles row. Without it the constrained
  // polygon just looks clipped by an invisible edge.
  const cutX = $derived(sel ? constraints.find((c) => c.axis === sel!.x) ?? null : null);
  const cutY = $derived(sel ? constraints.find((c) => c.axis === sel!.y) ?? null : null);
  const clampTo = (v: number | null | undefined, lo: number, hi: number, dflt: number) =>
    v == null ? dflt : Math.max(lo, Math.min(hi, v));

  // ---- hover readout: the values under the cursor, and whether they are possible
  let cursor = $state<{ px: number; py: number } | null>(null);
  function inPoly(x: number, y: number, poly: number[][]): boolean {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi_, yi_] = poly[i], [xj, yj] = poly[j];
      if ((yi_ > y) !== (yj > y) && x < ((xj - xi_) * (y - yi_)) / (yj - yi_) + xi_) inside = !inside;
    }
    return inside;
  }
  const probe = $derived.by(() => {
    if (!cursor || !sx || !sy || !baseShadow || !extent) return null;
    const { px, py } = cursor;
    if (px < geo.x0 || px > geo.x1 || py < geo.y1 || py > geo.y0) return null;
    const x = Math.max(extent.x[0], Math.min(extent.x[1], sx.invert(px)));
    const y = Math.max(extent.y[0], Math.min(extent.y[1], sy.invert(py)));
    const possible = inPoly(x, y, baseShadow.polygon);
    const allowed = possible && consShadow?.feasible && consShadow.polygon.length
      ? inPoly(x, y, consShadow.polygon) : possible && !consShadow;
    return { px, py, x, y, possible, allowed };
  });
  function onPlotMove(e: PointerEvent) {
    const r = plotEl.getBoundingClientRect();
    cursor = { px: e.clientX - r.left, py: e.clientY - r.top };
    if (box) {
      box = { ...box, x1: Math.max(geo.x0, Math.min(geo.x1, cursor.px)),
                      y1: Math.max(geo.y1, Math.min(geo.y0, cursor.py)) };
      if (Math.abs(box.x1 - box.x0) > 4 || Math.abs(box.y1 - box.y0) > 4) boxMoved = true;
    } else if (pan && domain) {
      const dx = cursor.px - pan.px, dy = cursor.py - pan.py;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) pan.moved = true;
      if (pan.moved && zoom) {
        const spanX = pan.x[1] - pan.x[0], spanY = pan.y[1] - pan.y[0];
        zoom = {
          x: fit(pan.x[0] - (dx / geo.S) * spanX, spanX, domain.x),
          y: fit(pan.y[0] + (dy / geo.S) * spanY, spanY, domain.y),   // screen y runs down
        };
      }
    }
  }

  // ---- a third lever, contoured over the facet --------------------------------
  // The facet shows two axes; the body has more. Holding a third one high (or
  // low) and re-taking the facet gives nested exact outlines — a topographic map
  // of how much of that third lever is still possible at each point of the pair.
  // If the third lever did not care about the pair, every contour would sit on
  // the facet's own outline. See generate.conditional_facet.
  let levers = $state.raw<ThirdLever[]>([]);
  $effect(() => {
    const s = sel;
    levers = [];
    if (!s) return;
    getThirdLevers(s.x, s.y)
      .then((r) => { if (sel && r.x === sel.x && r.y === sel.y) levers = r.levers; })
      .catch(() => {});
  });
  const shownLevers = $derived(
    levers.filter((l) => activeFields.length === 0 || activeSet.has(l.axis)).slice(0, 8));
  const thirdAxis = $derived(
    third && sel && third !== sel.x && third !== sel.y && fields.includes(third)
      && (activeFields.length === 0 || activeSet.has(third)) ? third : null);
  // which half the third lever is held in: the stronger one unless the user flips it
  let sideOverride = $state<"high" | "low" | null>(null);
  $effect(() => { thirdAxis; sel; sideOverride = null; });
  const side = $derived<"high" | "low">(
    sideOverride ?? levers.find((l) => l.axis === thirdAxis)?.side ?? "high");

  let cond = $state.raw<ConditionalFacet | null>(null);
  let condSeq = 0;
  $effect(() => {
    const s = sel, z = thirdAxis, cons = constraints, bud = budget;
    const my = ++condSeq;
    cond = null;
    if (!s || !z) return;
    const t = setTimeout(() => {
      getConditional(s.x, s.y, z, cons, bud)
        .then((r) => { if (my === condSeq) cond = r; })
        .catch(() => {});
    }, 200);
    return () => clearTimeout(t);
  });
  // The third lever is drawn as a SURFACE over the facet, in ascending t:
  //   "high": the most z still possible at each point. `floor[i]` is where z can
  //           reach t_i, so the polygons shrink as t rises.
  //   "low":  the least z you are forced to build. `ceiling[i]` is where z can be
  //           as low as t_i, so the polygons grow with t.
  // Either way the area between two neighbouring contours is where the value
  // lies between their two labels — which is what the shading encodes.
  const contours = $derived.by(() => {
    if (!cond) return [];
    return side === "high" ? cond.floor : cond.ceiling;
  });
  /** Painter's order with SOLID fills (alpha stacking cannot lighten, and "low"
   *  needs the inner polygons lighter than the outer). level 0 = lightest. */
  const isoFills = $derived.by(() => {
    const n = contours.length;
    if (!n) return [] as { polygon: number[][]; pct: number }[];
    const pct = (level: number) => 8 + 62 * (level / n);
    if (side === "high")
      return contours.map((c, i) => ({ polygon: c.polygon, pct: pct(i + 1) }));
    // "low": everything outside the largest polygon is above the top label
    const outer = consShadow?.feasible && consShadow.polygon.length
      ? consShadow.polygon : baseShadow?.polygon ?? [];
    return [{ polygon: outer, pct: pct(n) },
            ...[...contours].reverse().map((c, k) => ({ polygon: c.polygon, pct: pct(n - 1 - k) }))];
  });
  /** Where to write a contour's value: the middle of its longest edge that is
   *  NOT lying on the facet's own outline (those edges say nothing about z). */
  const isoLabels = $derived.by(() => {
    if (!extent || !contours.length || !baseShadow) return [];
    const outer = consShadow?.feasible && consShadow.polygon.length
      ? consShadow.polygon : baseShadow.polygon;
    const wx = extent.x[1] - extent.x[0] || 1, wy = extent.y[1] - extent.y[0] || 1;
    const nrm = (q: number[]) => [(q[0] - extent.x[0]) / wx, (q[1] - extent.y[0]) / wy];
    const O = outer.map(nrm);
    const distToOutline = (m: number[]) => {
      let best = Infinity;
      for (let i = 0; i < O.length; i++) {
        const a = O[i], b = O[(i + 1) % O.length];
        const vx = b[0] - a[0], vy = b[1] - a[1];
        const t = Math.max(0, Math.min(1, ((m[0] - a[0]) * vx + (m[1] - a[1]) * vy) / (vx * vx + vy * vy || 1)));
        best = Math.min(best, Math.hypot(m[0] - a[0] - t * vx, m[1] - a[1] - t * vy));
      }
      return best;
    };
    // Only the part of an edge that is ON SCREEN counts: zoomed in, a label
    // parked at the middle of a long edge would sit outside the window and the
    // contours would be anonymous again. (Liang-Barsky clip to the view box.)
    const vw = view ?? { x: extent.x, y: extent.y };
    const V = { x0: nrm([vw.x[0], vw.y[0]])[0], x1: nrm([vw.x[1], vw.y[1]])[0],
                y0: nrm([vw.x[0], vw.y[0]])[1], y1: nrm([vw.x[1], vw.y[1]])[1] };
    const clipSeg = (a: number[], b: number[]): [number[], number[]] | null => {
      let t0 = 0, t1 = 1;
      const dx = b[0] - a[0], dy = b[1] - a[1];
      for (const [p, q] of [[-dx, a[0] - V.x0], [dx, V.x1 - a[0]], [-dy, a[1] - V.y0], [dy, V.y1 - a[1]]]) {
        if (p === 0) { if (q < 0) return null; continue; }
        const r = q / p;
        if (p < 0) { if (r > t1) return null; if (r > t0) t0 = r; }
        else { if (r < t0) return null; if (r < t1) t1 = r; }
      }
      return [[a[0] + t0 * dx, a[1] + t0 * dy], [a[0] + t1 * dx, a[1] + t1 * dy]];
    };
    const out: { t: number; x: number; y: number }[] = [];
    for (const c of contours) {
      const P = c.polygon.map(nrm);
      let best: number[] | null = null, len = 0;
      for (let i = 0; i < P.length; i++) {
        const seg = clipSeg(P[i], P[(i + 1) % P.length]);
        if (!seg) continue;
        const mid = [(seg[0][0] + seg[1][0]) / 2, (seg[0][1] + seg[1][1]) / 2];
        const l = Math.hypot(seg[1][0] - seg[0][0], seg[1][1] - seg[0][1]);
        if (l > len && distToOutline(mid) > 0.02 * Math.min(1, V.x1 - V.x0)) { len = l; best = mid; }
      }
      if (best) out.push({ t: c.t, x: extent.x[0] + best[0] * wx, y: extent.y[0] + best[1] * wy });
    }
    return out;
  });
  /** the third lever at one point, as the BOUND that matters there. Most levers'
   *  floor is their range minimum everywhere, so "0 – 412" buried the one number
   *  that carries information behind one that never changes. */
  function boundText(min: number, max: number): string {
    const [lo, hi] = cond?.range ?? [null, null];
    if (lo == null || hi == null) return `${fmt(min)} – ${fmt(max)}`;
    const eps = 0.01 * (hi - lo);
    const loFree = min - lo <= eps, hiFree = hi - max <= eps;
    if (loFree && hiFree) return "anything";
    if (loFree) return `up to ${fmt(max)}`;
    if (hiFree) return `at least ${fmt(min)}`;
    return `${fmt(min)} – ${fmt(max)}`;
  }
  function requireContour(t: number) {
    const [lo, hi] = cond?.range ?? [null, null];
    if (!thirdAxis || lo == null || hi == null) return;
    oncut?.(side === "high" ? { axis: thirdAxis, min: t, max: hi }
                            : { axis: thirdAxis, min: lo, max: t });
  }
  // The interval the third lever has to land in AT the hovered point — exact (two
  // LPs on the server), not read off the contours, which only bracket it.
  // Debounced, and keyed so an answer for an older cursor position is dropped.
  let zAt = $state<{ key: string; min: number; max: number } | null>(null);
  const zKey = $derived(
    thirdAxis && sel && probe?.allowed
      ? `${sel.x}|${sel.y}|${thirdAxis}|${probe.x.toPrecision(5)}|${probe.y.toPrecision(5)}` : null);
  $effect(() => {
    const key = zKey, s = sel, z = thirdAxis, pr = probe, cons = constraints, bud = budget;
    if (!key || !s || !z || !pr) return;
    const t = setTimeout(() => {
      getRangeAt(s.x, s.y, z, pr.x, pr.y, cons, bud)
        .then((r) => {
          if (key === zKey && r.feasible && r.min != null && r.max != null)
            zAt = { key, min: r.min, max: r.max };
        })
        .catch(() => {});
    }, 60);
    return () => clearTimeout(t);
  });
  // ---- 2-D brush: drag a rectangle to cut both axes at once -------------------
  let box = $state<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  let boxMoved = false;
  const inSquare = (px: number, py: number) =>
    px >= geo.x0 && px <= geo.x1 && py >= geo.y1 && py <= geo.y0;
  function onPlotDown(e: PointerEvent) {
    if (!sx || !sy || !view || (e.target as Element).closest("button, .iso-label")) return;
    const r = plotEl.getBoundingClientRect();
    const px = e.clientX - r.left, py = e.clientY - r.top;
    if (!inSquare(px, py)) return;
    if (e.shiftKey && onbox) {
      box = { x0: px, y0: py, x1: px, y1: py };
      boxMoved = false;
    } else {
      pan = { px, py, x: [...view.x], y: [...view.y], moved: false };
    }
    plotEl.setPointerCapture?.(e.pointerId);
  }
  function onPlotUp() {
    const b = box, p = pan;
    box = null; pan = null;
    // a plain click (no travel) clears the pair's own cuts, as it always did
    if (p) { if (!p.moved && (cutX || cutY)) onbox?.(null); return; }
    if (!b || !sx || !sy || !sel || !extent) return;
    if (!boxMoved) return;
    const cl = (v: number, [lo, hi]: [number, number]) => Math.max(lo, Math.min(hi, v));
    const xs = [sx.invert(b.x0), sx.invert(b.x1)].map((v) => cl(v, extent.x)).sort((p, q) => p - q);
    const ys = [sy.invert(b.y0), sy.invert(b.y1)].map((v) => cl(v, extent.y)).sort((p, q) => p - q);
    onbox?.([
      { axis: sel.x, min: xs[0], max: xs[1] },
      { axis: sel.y, min: ys[0], max: ys[1] },
    ]);
  }

  function polyPath(poly: number[][]): string {
    if (!sx || !sy || !poly.length) return "";
    return "M" + poly.map((p) => `${sx!(p[0]).toFixed(1)},${sy!(p[1]).toFixed(1)}`).join("L") + "Z";
  }

  // sample points on a canvas (subsampled), colored like the map
  $effect(() => {
    const c = ptsCanvas, w = W, h = H;
    const _sx = sx, _sy = sy, xj = xi, yj = yi, sel_ = selected;
    const dots = showDots, onlySel = mapSelection && !colorValues.length;
    if (!c || !w || !h) return;
    if (!dots || !_sx || !_sy || xj < 0 || yj < 0 || !values.length) {
      c.getContext("2d")?.clearRect(0, 0, c.width, c.height);
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    c.width = w * dpr; c.height = h * dpr;
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const selSet = sel_ && sel_.length ? new Set(sel_) : null;
    theme;                                    // repaint on a theme flip
    const dotInk = themeToken("--muted", "#8b949e");
    const step = Math.max(1, Math.floor(values.length / 7000));
    ctx.save();
    ctx.beginPath();
    ctx.rect(geo.x0, geo.y1, geo.S, geo.S);   // zoomed: nothing outside the square
    ctx.clip();
    for (let r = 0; r < values.length; r += step) {
      const x = _sx(values[r][xj]), y = _sy(values[r][yj]);
      const isSel = !selSet || selSet.has(r);
      if (onlySel && !isSel) continue;        // the density already shows the rest
      ctx.globalAlpha = isSel ? 0.5 : 0.06;
      ctx.fillStyle = colorValues.length
        ? colorFor(colorValues[r], colorMin, colorMax, colorCategorical, theme)
        : dotInk;
      ctx.fillRect(x - 1.1, y - 1.1, 2.2, 2.2);
    }
    ctx.restore();
    ctx.globalAlpha = 1;
  });

  let howto = $state(false);
</script>

<div class="facets">
  <div class="main">
    {#if sel && shownLevers.length}
      <!-- FIXED height: the contour legend replaces the hint in the same line, so
           picking a lever never resizes the plot under the cursor -->
      <div class="third">
        <div class="third-row">
          <span class="third-lead" title="where you stand in this facet also decides how much room the OTHER levers have. The % is the share of a lever's own range that this choice takes away, averaged over the facet — 0% means it never matters.">this choice also limits</span>
          {#each shownLevers as l}
            <button class="chip" class:on={thirdAxis === l.axis} class:weak={l.swing < 0.05}
                    title="averaged over this facet, the choice of {short(sel.x)} and {short(sel.y)} takes away {(l.swing * 100).toFixed(0)}% of {short(l.axis)}'s range ({l.side === 'high' ? `its ceiling drops as low as ${fmt(l.ceil_min)} of ${fmt(l.hi)}` : `its floor rises as high as ${fmt(l.floor_max)}`} {unitOf(l.axis)} in the worst corner)"
                    onclick={() => onthird?.(thirdAxis === l.axis ? null : l.axis)}>
              {short(l.axis)}<span class="chip-n">{(l.swing * 100).toFixed(0)}%</span>
            </button>
          {/each}
        </div>
        <div class="third-legend">
          {#if thirdAxis}
            <button class="flip" onclick={() => (sideOverride = side === "high" ? "low" : "high")}
                    title="switch between the most {short(thirdAxis)} you can still have and the least you are forced to build">
              {side === "high" ? "most" : "least"} {short(thirdAxis)} {side === "high" ? "possible" : "forced"} ⇅
            </button>
            {#if contours.length}
              <span class="iso-key">{fmt(contours[0].t)}<i></i>{fmt(contours[contours.length - 1].t)}</span>
              <span class="muted">{unitOf(thirdAxis)}{" · "}click a line to require it</span>
            {:else if cond}<span class="muted">the same everywhere in this facet</span>
            {:else}<span class="muted">computing…</span>{/if}
          {:else}
            <span class="muted">pick one to shade it · scroll zooms · drag pans · shift-drag cuts both axes</span>
          {/if}
        </div>
      </div>
    {/if}
    <div class="plot" class:zoomed={!!zoom} bind:this={plotEl} role="presentation"
         onpointerdown={onPlotDown} onpointerup={onPlotUp}
         ondblclick={() => (zoom = null)}
         onpointermove={onPlotMove} onpointerleave={() => (cursor = null)}>
      <canvas bind:this={ptsCanvas}></canvas>
      {#if zoom}
        <button class="swap unzoom" onclick={() => (zoom = null)} title="back to the whole facet (or double-click)">reset zoom</button>
      {/if}
      {#if sel}
        <button class="swap" onclick={() => sel && (sel = { x: sel.y, y: sel.x })}
                title="swap the x and y axes">⇄ swap axes</button>
      {/if}
      {#if sx && sy && baseShadow}
        <svg>
          <!-- the box of individually-possible values: what the pair could reach
               if the two were independent. The gap between it and the outline
               IS the coupling. -->
          <rect x={geo.x0} y={geo.y1} width={geo.S} height={geo.S} class="frame" />
          <clipPath id="sq-{uid}"><rect x={geo.x0} y={geo.y1} width={geo.S} height={geo.S} /></clipPath>
          <g clip-path="url(#sq-{uid})">
          {#if extent}
            <rect x={sx(extent.x[0])} y={sy(extent.y[1])}
                  width={sx(extent.x[1]) - sx(extent.x[0])}
                  height={sy(extent.y[0]) - sy(extent.y[1])} class="bbox" />
          {/if}
          <!-- your cut on either drawn axis -->
          {#if cutX && extent}
            {@const a = sx(clampTo(cutX.min, domain!.x[0], domain!.x[1], domain!.x[0]))}
            {@const b = sx(clampTo(cutX.max, domain!.x[0], domain!.x[1], domain!.x[1]))}
            <!-- spans the facet's own extent, not the padded drawing square -->
            <rect x={a} y={sy(extent.y[1])} width={Math.max(1, b - a)}
                  height={sy(extent.y[0]) - sy(extent.y[1])} class="cut" />
          {/if}
          {#if cutY && extent}
            {@const a = sy(clampTo(cutY.max, domain!.y[0], domain!.y[1], domain!.y[1]))}
            {@const b = sy(clampTo(cutY.min, domain!.y[0], domain!.y[1], domain!.y[0]))}
            <rect x={sx(extent.x[0])} y={a} width={sx(extent.x[1]) - sx(extent.x[0])}
                  height={Math.max(1, b - a)} class="cut" />
          {/if}
          <!-- density of designs, clipped to the exact outline of the question -->
          {#if bands.length && density && !(thirdAxis && contours.length)}
            {@const clipPoly = consShadow?.feasible && consShadow.polygon.length ? consShadow.polygon : baseShadow.polygon}
            <clipPath id="fclip-{uid}"><path d={polyPath(clipPoly)} /></clipPath>
            <g clip-path="url(#fclip-{uid})">
              <g transform={gridTransform(density, sx, sy)}>
                {#each bands as b}
                  <path d={b.d} class="band" style="stroke-opacity:{0.12 + 0.25 * b.level}"
                        vector-effect="non-scaling-stroke" />
                {/each}
              </g>
            </g>
          {/if}
          <!-- base shadow boundary -->
          <path d={polyPath(baseShadow.polygon)} class="base-poly" class:ghost={!!consShadow?.feasible} />
          <!-- constrained shadow -->
          {#if consShadow}
            {#if consShadow.feasible && consShadow.polygon.length}
              <path d={polyPath(consShadow.polygon)} class="cons-poly" />
            {/if}
          {/if}
          <!-- The third lever as a shaded surface (it replaces the density while
               selected: one encoding at a time), then its contour lines. -->
          {#each isoFills as f}
            <path d={polyPath(f.polygon)} class="iso-fill"
                  style="fill: color-mix(in srgb, var(--limit) {f.pct.toFixed(0)}%, var(--page))" />
          {/each}
          {#each contours as c}
            <path d={polyPath(c.polygon)} class="iso" />
          {/each}
          {#if thirdAxis && contours.length}
            <!-- redrawn over the shading so the facet's own edge stays crisp -->
            <path d={polyPath(baseShadow.polygon)} class="base-poly ghost" />
            {#if consShadow?.feasible && consShadow.polygon.length}
              <path d={polyPath(consShadow.polygon)} class="cons-poly" />
            {/if}
          {/if}
          {#if box}
            <rect class="box" x={Math.min(box.x0, box.x1)} y={Math.min(box.y0, box.y1)}
                  width={Math.abs(box.x1 - box.x0)} height={Math.abs(box.y1 - box.y0)} />
          {/if}
          <!-- optimum -->
          {#if showOptimum}
            <circle cx={sx(baseShadow.optimum[0])} cy={sy(baseShadow.optimum[1])} r="5.5" class="opt">
              <title>cost optimum</title>
            </circle>
          {/if}
          <!-- pinned designs -->
          {#each pins as p}
            {#if xi >= 0 && yi >= 0 && p.values[xi] != null && p.values[yi] != null}
              <g transform="translate({sx(p.values[xi])}, {sy(p.values[yi])})">
                <circle r="8.5" fill={p.color} class="pin-dot" />
                <text class="pin-letter" y="3.4">{p.letter}</text>
              </g>
            {/if}
          {/each}
          </g>
          <!-- every contour says its own value; a click requires that much -->
          {#each isoLabels as l}
            {@const lx = sx(l.x)}{@const ly = sy(l.y)}
            {#if lx > geo.x0 + 14 && lx < geo.x1 - 14 && ly > geo.y1 + 8 && ly < geo.y0 - 8}
              <text class="iso-label" x={lx} y={ly} role="button" tabindex="-1"
                    onclick={() => requireContour(l.t)}
                    onkeydown={(e) => e.key === "Enter" && requireContour(l.t)}>
                {fmt(l.t)}<title>require {short(thirdAxis ?? "")} {side === "high" ? "≥" : "≤"} {fmt(l.t)} {unitOf(thirdAxis ?? "")} — click</title>
              </text>
            {/if}
          {/each}
          <!-- crosshair + readout -->
          {#if probe}
            <line x1={probe.px} x2={probe.px} y1={geo.y1} y2={geo.y0} class="cross" />
            <line x1={geo.x0} x2={geo.x1} y1={probe.py} y2={probe.py} class="cross" />
          {/if}
          <!-- axis ticks: the true feasible min/max (LP extent), placed at the
               polygon edges — matches the violin axes below -->
          {#if extent && view}
            <!-- unzoomed: the facet's true min/max, at its edges. Zoomed: the ends
                 of the visible window, at the square's corners. -->
            {@const tx = zoom ? view.x : extent.x}
            {@const ty = zoom ? view.y : extent.y}
            <text x={sx(tx[0])} y={geo.y0 + 16} class="tick">{tickFmt(tx[0], extent.x[1] - extent.x[0])}</text>
            <text x={sx(tx[1])} y={geo.y0 + 16} class="tick end">{tickFmt(tx[1], extent.x[1] - extent.x[0])} {unitOf(baseShadow.x)}</text>
            <text x={geo.x0 - 6} y={sy(ty[0])} class="tick end">{tickFmt(ty[0], extent.y[1] - extent.y[0])}</text>
            <text x={geo.x0 - 6} y={sy(ty[1]) + 8} class="tick end">{tickFmt(ty[1], extent.y[1] - extent.y[0])}</text>
            <text x={geo.x0 - 6} y={sy(ty[1]) + 19} class="tick end unit">{unitOf(baseShadow.y)}</text>
          {/if}
          <!-- axis titles, aligned to the square box -->
          <text class="axis-lbl" x={(geo.x0 + geo.x1) / 2} y={geo.y0 + 32} text-anchor="middle">{short(baseShadow.x)} →</text>
          <text class="axis-lbl"
                transform="rotate(-90 {geo.x0 - 48} {(geo.y0 + geo.y1) / 2})"
                x={geo.x0 - 48} y={(geo.y0 + geo.y1) / 2} text-anchor="middle">{short(baseShadow.y)} →</text>
        </svg>
        {#if probe}
          <div class="probe" class:off={!probe.possible}
               style="left:{Math.min(probe.px + 12, W - 170)}px; top:{Math.max(probe.py - 58, 4)}px">
            <div><span>{short(baseShadow.x)}</span><b>{fmt(probe.x)}</b> <em>{unitOf(baseShadow.x)}</em></div>
            <div><span>{short(baseShadow.y)}</span><b>{fmt(probe.y)}</b> <em>{unitOf(baseShadow.y)}</em></div>
            <div class="verdict">
              {#if !probe.possible}✕ not possible together
              {:else if consShadow?.feasible && !probe.allowed}ruled out by your constraints
              {:else}✓ possible{/if}
            </div>
            <!-- the third lever as one more row: the interval it has to land in
                 here. "…" while the two LPs are out, so a stale interval from the
                 previous cursor position is never shown as this point's. -->
            {#if thirdAxis && probe.allowed}
              <div class="third-at">
                <span>{short(thirdAxis)}</span>
                {#if zAt && zAt.key === zKey}
                  <b>{boundText(zAt.min, zAt.max)}</b> <em>{unitOf(thirdAxis)}</em>
                {:else}<b>…</b>{/if}
              </div>
            {/if}
          </div>
        {/if}
        {#if consShadow && !consShadow.feasible}
          <div class="empty-note">⚠ constraints make this region empty</div>
        {/if}
      {:else if err}
        <div class="empty-note">⚠ {err}</div>
      {/if}
    </div>
    <p class="caption muted">
      <button class="info" class:on={howto} aria-label="how to read this facet"
              title="how to read this" onclick={() => (howto = !howto)}>i</button>
      {#if howto}
        solid outline = exact boundary of the near-optimal space (LP shadow) · dashed
        box = what the two could reach if they were independent, so the missing
        corners are the coupling · shading = how many complete designs land there
        (darker = more ways to build it; it thins toward the corners) · teal =
        under your constraints · shaded strip = your own
        cut on that axis · ● = optimum · hover for exact values · scroll to zoom,
        drag to pan, double-click to reset · shift-drag a rectangle to cut both axes
        at once (click to clear) · pick a lever above to shade the facet by how much
        of it is still possible at each point (darker = more); each line carries
        its value, and clicking one requires it
      {/if}
    </p>
  </div>

</div>

<style>
  .info {
    width: 15px; height: 15px; padding: 0; border-radius: 50%; vertical-align: middle;
    font-size: 9.5px; font-style: italic; font-weight: 700; line-height: 1;
    background: var(--s-05); border: 1px solid var(--b-20); color: var(--muted); cursor: pointer;
  }
  .info.on { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
  .facets { display: flex; width: 100%; height: 100%; min-height: 0; }
  .main { display: flex; flex-direction: column; flex: 1; min-width: 0; min-height: 0; }
  .plot { position: relative; flex: 1; min-height: 0; }
  .plot canvas, .plot svg { position: absolute; inset: 0; width: 100%; height: 100%; }
  .plot svg { overflow: visible; pointer-events: none; }

  .swap {
    position: absolute; top: 8px; right: 8px; z-index: 2;
    font-size: 11px; padding: 3px 9px; border-radius: 7px;
    background: var(--s-05); border: 1px solid var(--b-12);
    color: var(--fg); cursor: pointer;
  }
  .swap:hover { background: var(--s-09); border-color: var(--accent); }

  .base-poly {
    fill: var(--s-02);
    stroke: var(--tick); stroke-width: 1.6;
  }
  /* same ink as the Map's density: nine bands at 9% stack to ~57% at the mode */
  .band { fill: var(--accent); fill-opacity: 0.09; stroke: var(--accent); stroke-width: 0.6; }
  /* once a constrained facet is drawn, the full one steps back to an outline */
  .base-poly.ghost { fill: none; stroke-opacity: 0.45; stroke-width: 1.2; }
  .frame { fill: none; stroke: none; }
  .bbox { fill: none; stroke: var(--b-20); stroke-dasharray: 3 4; }
  .cut { fill: color-mix(in srgb, var(--accent) 9%, transparent); }
  .cross { stroke: var(--b-20); stroke-width: 1; }
  .pin-dot { stroke: var(--halo); stroke-width: 2; }
  .pin-letter { fill: var(--on-accent); font-size: 10px; font-weight: 800; text-anchor: middle; }
  .probe {
    position: absolute; z-index: 3; pointer-events: none; min-width: 128px;
    background: var(--panel-solid); border: 1px solid var(--b-20); border-radius: 8px;
    padding: 6px 9px; font-size: 11px; line-height: 1.45;
    font-variant-numeric: tabular-nums;
  }
  .probe div { display: flex; gap: 6px; align-items: baseline; }
  .probe span { color: var(--muted); flex: 1; }
  .probe b { font-weight: 600; color: var(--fg); }
  .probe em { color: var(--muted); font-style: normal; font-size: 10px; min-width: 34px; }
  .probe .verdict { color: var(--accent); font-size: 10.5px; margin-top: 2px; }
  .probe.off .verdict { color: var(--warn); }
  .tick.unit { font-size: 9px; }
  /* the third lever speaks blue (--limit): amber is cost, teal is "your cut" */
  /* lines only: with ~8 nested contours a per-contour fill stacked into a blue
     wash over the density underneath */
  .iso { fill: none; stroke: var(--limit); stroke-width: 0.9; stroke-opacity: 0.75; stroke-linejoin: round; }
  .iso-fill { stroke: none; }
  /* the value ON the line: haloed in the page colour so it reads over any shade */
  .iso-label {
    font-size: 9.5px; font-weight: 600; text-anchor: middle; dominant-baseline: central;
    fill: var(--fg); paint-order: stroke; stroke: var(--page); stroke-width: 3px;
    stroke-linejoin: round; font-variant-numeric: tabular-nums;
    pointer-events: all; cursor: pointer;
  }
  .iso-label:hover { fill: var(--limit); }
  .swap.unzoom { right: auto; left: 8px; }
  .box { fill: color-mix(in srgb, var(--accent) 14%, transparent); stroke: var(--accent); stroke-dasharray: 4 3; }
  .third { flex: none; height: 46px; overflow: hidden; display: flex; flex-direction: column; gap: 5px; font-size: 10.5px; }
  /* wrap + a one-line height: a chip that does not fit drops to the hidden second
     line whole, instead of being sliced mid-word at the panel edge */
  .third-row, .third-legend { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; min-width: 0; white-space: nowrap; overflow: hidden; height: 20px; }
  .third-lead { color: var(--muted); font-size: 9px; letter-spacing: 0.1em; text-transform: uppercase; margin-right: 3px; cursor: help; flex: none; }
  .chip {
    flex: none; display: inline-flex; align-items: center; gap: 5px;
    padding: 1px 7px; border-radius: 999px; font-size: 10.5px; cursor: pointer;
    background: var(--s-03); border: 1px solid var(--s-09); color: var(--fg);
  }
  .chip:hover { border-color: var(--limit); }
  .chip.on { background: var(--limit); border-color: var(--limit); color: var(--on-accent); }
  .chip.weak { color: var(--muted); }
  .chip.on.weak { color: var(--on-accent); }
  .chip-n { font-variant-numeric: tabular-nums; opacity: 0.75; }
  .flip {
    flex: none; padding: 1px 7px; border-radius: 6px; font-size: 10.5px; cursor: pointer;
    background: none; border: 1px solid var(--limit); color: var(--limit);
  }
  .iso-key { display: inline-flex; align-items: center; gap: 4px; font-variant-numeric: tabular-nums; color: var(--fg); }
  /* the same ramp the surface is painted with: light = little, dark = a lot */
  .iso-key i {
    width: 54px; height: 8px; border-radius: 2px; margin: 0 2px;
    background: linear-gradient(90deg,
      color-mix(in srgb, var(--limit) 8%, var(--page)),
      color-mix(in srgb, var(--limit) 70%, var(--page)));
    border: 1px solid var(--b-12);
  }
  .probe .third-at { margin-top: 2px; padding-top: 2px; border-top: 1px solid var(--rule); }
  .probe .third-at span, .probe .third-at b { color: var(--limit); }
  .plot { cursor: crosshair; touch-action: none; user-select: none; -webkit-user-select: none; }
  .plot.zoomed { cursor: grab; }
  .plot.zoomed:active { cursor: grabbing; }
  .cons-poly {
    filter: drop-shadow(0 0 6px color-mix(in srgb, var(--accent) 50%, transparent));
    fill: none;
    stroke: var(--accent); stroke-width: 1.8;
  }
  .opt {
    filter: drop-shadow(0 0 5px var(--tick)); fill: var(--tick); stroke: var(--halo); stroke-width: 1.5; }
  .tick { fill: var(--muted); font-size: 10px; }
  .tick.end { text-anchor: end; }
  .axis-lbl { fill: var(--accent); font-size: 12px; }
  .empty-note {
    position: absolute; top: 12px; left: 50%; transform: translateX(-50%);
    color: var(--warn); font-size: 12px; background: var(--panel-glass);
    border-radius: 8px; padding: 4px 10px;
  }
  .caption { font-size: 11px; margin: 6px 0 0; text-align: center; }
  .muted { color: var(--muted); }

</style>
