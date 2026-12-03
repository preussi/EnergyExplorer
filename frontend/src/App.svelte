<script lang="ts">
  import {
    getMeta, getProjection, getColor, getSamples, getClusters, getExtremes, generate,
    getFlexibility, getDependence, getShadowPairs, getMarginals, getOutline, getTriples,
    getStaircase,
    getFrameDensity, getDesignAt, type DensityGrid,
    type Triple, type Staircase,
    type Meta, type Projection, type ColorData, type SamplesData, type ClustersData,
    type GenerateResult, type ConstraintInput, type ExtremeDesign, type FlexRange,
    type Dependence, type DependenceMetric, type ShadowPair, type Marginals,
    type Price,
    setDatasetId, storedDatasetId, UnknownDataset,
  } from "./lib/api";
  import { onMount, tick, untrack } from "svelte";
  import { fly } from "svelte/transition";
  import { cubicOut } from "svelte/easing";
  import Landing from "./lib/Landing.svelte";
  import ScatterGL from "./lib/ScatterGL.svelte";
  import ParallelCoords from "./lib/ParallelCoords.svelte";
  import RadarGlyph from "./lib/RadarGlyph.svelte";
  import FacetView from "./lib/FacetView.svelte";
  import ConsequenceStrip from "./lib/ConsequenceStrip.svelte";
  import StarWheel from "./lib/StarWheel.svelte";
  import DependenceMatrix from "./lib/DependenceMatrix.svelte";
  import Tour from "./lib/Tour.svelte";
  import { clusterOrder } from "./lib/cluster";
  import { markGradient, pinColor, PIN_SLOTS, setColorTheme, shortUnit } from "./lib/colors";
  import { getShadow, type CornerGaps } from "./lib/api";
  import { CAT, classifyFacet, GAP_EPS_DEFAULT } from "./lib/facets";

  // The big payloads are `$state.raw`: they are only ever REPLACED, never mutated
  // in place, and a deep proxy over 20k x 9 numbers makes every read in a hot
  // loop (violin binning, row filtering, the facet scatter) go through a trap.
  let meta = $state<Meta | null>(null);
  let proj = $state.raw<Projection | null>(null);
  let colorData = $state.raw<ColorData | null>(null);
  let samples = $state.raw<SamplesData | null>(null);
  let clustersData = $state<ClustersData | null>(null);
  let extremesData = $state.raw<ExtremeDesign[]>([]);

  // Cap how many designs are rendered. The 20k full set is visually overwhelming;
  // the backend downsamples deterministically (seeded), and color / parallel-coords
  // / normalized-tech are all gathered through proj.index so the views stay aligned.
  const DISPLAY_N = 50000;

  let method = $state("pca");
  const sampler = "chrrt"; // sampler choice removed from UI; chrrt is the default view
  let field = $state(""); // "" = no color encoding (default)
  // ONE flag for the cost optimum everywhere it is drawn: the tick on each
  // Profiles row, the dot on the facet, the ◯ on the Map. There were two (rail
  // and Map), and the facet obeyed neither — so the "optimum" checkbox beside
  // the facet visibly did nothing to it.
  let showOptimum = $state(true);
  let showClusters = $state(true);

  // visual-analytics overlays
  // How the cloud is drawn. "density" is the default: 20,000 dots answer "is
  // there a design here" 20,000 times and nothing else, while a density says how
  // MANY complete designs land on each spot — how much freedom is left there —
  // and leaves the canvas free for a click to mean "give me a design here".
  // "points" keeps the classic scatter (hover a sample, pin it, lasso).
  let mapDisplay = $state<"density" | "points">("density");
  let showCoast = $state(true);
  let showRings = $state(true);
  let showCompass = $state(false);
  let showSpokes = $state(false);
  let walkOn = $state(false);

  let loading = $state(false);
  let error = $state<string | null>(null);
  let scatter = $state<ScatterGL>();
  let pcoords = $state<ParallelCoords>();

  // hover state
  let hoverIdx = $state<number | null>(null);
  let mouse = $state<[number, number]>([0, 0]);

  // linked selection (row indices; identity between scatter & parallel coords)
  let selected = $state.raw<number[] | null>(null);
  let mode = $state<"pan" | "select">("pan");

  // ---- view mode: the coupling matrix vs the projection map ----
  // The exact facet view has no tab of its own: it is reached by clicking a cell
  // in the Coupling matrix, which docks it beside the matrix (and ⛶ maximizes it).
  // Parallel coords have no tab either — they are the bottom strip in both views.
  let viewMode = $state<"map" | "coupling">("coupling");
  // pairwise dependence for the Coupling matrix. It opens on signed PEARSON: on
  // both shipped datasets it ranks the pairs like distance correlation does (rank
  // agreement 0.97 / 0.95), it is the one experts called intuitive, and it is the
  // only cloud metric with a sign. dCor / MI / geom / price are a click away.
  const DEFAULT_METRIC: DependenceMetric = "pearson";
  let depData = $state.raw<Dependence | null>(null);
  let depMetric = $state<DependenceMetric>(DEFAULT_METRIC);
  let shadowPairs = $state.raw<ShadowPair[]>([]);   // boxiness per pair (facet fallback order)
  // a pair to draw in the facet panel (set by clicking a heatmap cell); one-shot,
  // FacetView consumes and clears it (see onconsumepair).
  let facetSel = $state<{ x: string; y: string } | null>(null);
  // whether the Coupling view's docked Facet panel is open (persists across the
  // one-shot facetSel so re-clicking cells doesn't close it). null = closed.
  let couplingPair = $state<{ x: string; y: string } | null>(null);
  // ⛶ full view: the docked facet takes the whole coupling region (matrix hidden)
  let couplingFull = $state(false);
  // the pair (or triple) under the cursor in the matrix — lights up its Profiles rows
  let hotAxes = $state<string[]>([]);
  // ---- three-way structure ----
  // A third axis contoured over the docked facet (see FacetView), and the ranked
  // list of triples no pairwise cell can show. The list is the cubic term, so it
  // is fetched lazily AFTER the tool is open, never as part of the build.
  let facetThird = $state<string | null>(null);
  let triplesData = $state.raw<Triple[] | null>(null);
  let triplesFor: string | null = null;      // dataset id the list belongs to
  $effect(() => {
    const id = meta?.dataset.id ?? null;
    if (!started || !id || !shadowPairs.length || triplesFor === id) return;
    triplesFor = id;
    triplesData = null;
    getTriples()
      .then((r) => { if (triplesFor === id) triplesData = r.triples; })
      .catch(() => { if (triplesFor === id) triplesData = []; });
  });
  // ---- the coupling staircase ----
  // The tightest combination of every size, grown one lever at a time (see
  // backend/app/staircase.py). Its sweep runs in the backend for about a minute,
  // so it is polled: every answer carries the steps found so far and the matrix
  // draws each bracket as it lands. Started once the triples are in, so the two
  // lazy sweeps do not compete for the same core.
  let stairsData = $state.raw<Staircase | null>(null);
  let showStairs = $state(false);
  let stairsFor: string | null = null;
  $effect(() => {
    const id = meta?.dataset.id ?? null;
    if (!started || !id || triplesData === null || stairsFor === id) return;
    stairsFor = id;
    stairsData = null;
    let failures = 0;
    const poll = () => {
      if (stairsFor !== id) return;
      getStaircase()
        .then((r) => {
          if (stairsFor !== id) return;
          stairsData = r;
          if (r.status === "running") setTimeout(poll, 1500);
        })
        .catch(() => { if (stairsFor === id && ++failures < 4) setTimeout(poll, 4000); });
    };
    poll();
  });
  /** merge a 2-D cut from the facet into the row brushes (null = clear the pair's) */
  function onFacetBox(cuts: { axis: string; min: number; max: number }[] | null, pair: string[]) {
    const keep = brushConstraints.filter((c) => !pair.includes(c.axis));
    simPin = null;
    if (!cuts && !keep.length) { clearSelection(); return; }
    pcoords?.setBrushes([...keep, ...(cuts ?? [])]);
  }

  // ---- star coordinates (user-steered linear projection) ----
  const isStar = $derived(method === "star");
  let normTech = $state.raw<number[][] | null>(null); // (≤ DISPLAY_N) x 9, normalized tech values
  let starAnchors = $state<[number, number][]>([]);
  let touring = $state(false);
  let tourTimer: ReturnType<typeof setInterval> | null = null;
  let tourTarget: [number, number][] = [];

  async function ensureNormTech() {
    if (normTech || !meta) return;
    const s = sampler; // discard the response if the sampler changed mid-flight
    const tech = meta.axes; // all 9 axes are technologies
    try {
      const r = await getSamples(s, tech, "norm", DISPLAY_N);
      if (s === sampler) normTech = r.values;
    } catch (e) { console.warn("normTech load failed:", e); }
  }
  function pcaAnchors(): [number, number][] {
    if (!proj?.components) return circleAnchors();
    const c = proj.components;
    const maxN = Math.max(...c[0].map((_, j) => Math.hypot(c[0][j], c[1][j]))) || 1;
    return c[0].map((_, j) => [(c[0][j] / maxN) * 0.85, (c[1][j] / maxN) * 0.85]);
  }
  function circleAnchors(): [number, number][] {
    // one anchor per axis. This read `axes.length - 1`, left over from when cost
    // was a tenth axis — so the LAST technology had no anchor and star mode
    // silently projected without it.
    const n = meta?.axes.length ?? 9;
    return Array.from({ length: n }, (_, j) => {
      const a = (j / n) * 2 * Math.PI;
      return [0.7 * Math.cos(a), 0.7 * Math.sin(a)] as [number, number];
    });
  }
  function randomFrame(): [number, number][] {
    const n = starAnchors.length || 9;
    const u = Array.from({ length: n }, () => Math.random() * 2 - 1);
    const v = Array.from({ length: n }, () => Math.random() * 2 - 1);
    const nu = Math.hypot(...u) || 1;
    const un = u.map((x) => x / nu);
    const dot = v.reduce((s, x, j) => s + x * un[j], 0);
    const vo = v.map((x, j) => x - dot * un[j]);
    const nv = Math.hypot(...vo) || 1;
    const vn = vo.map((x) => x / nv);
    const maxN = Math.max(...un.map((_, j) => Math.hypot(un[j], vn[j]))) || 1;
    return un.map((_, j) => [(un[j] / maxN) * 0.85, (vn[j] / maxN) * 0.85]);
  }
  // Gram-Schmidt the two columns (x-/y-components across axes) of the anchor
  // frame back to orthonormal, then rescale to a 0.85 radius. Keeps every toured
  // frame *area-true* (a real grand tour) instead of squishing through the linear
  // interpolation between two orthonormal frames.
  function orthonormalizeAnchors(anchors: [number, number][]): [number, number][] {
    const n = anchors.length;
    let f1 = anchors.map((a) => a[0]);
    let f2 = anchors.map((a) => a[1]);
    const dot = (u: number[], v: number[]) => u.reduce((s, x, j) => s + x * v[j], 0);
    const nrm = (v: number[]) => Math.sqrt(dot(v, v)) || 1;
    f1 = f1.map((x) => x / nrm(f1));
    const d = dot(f2, f1);
    f2 = f2.map((x, j) => x - d * f1[j]);
    f2 = f2.map((x) => x / nrm(f2));
    const anc = Array.from({ length: n }, (_, j) => [f1[j], f2[j]] as [number, number]);
    const maxN = Math.max(...anc.map((a) => Math.hypot(a[0], a[1]))) || 1;
    return anc.map((a) => [(a[0] / maxN) * 0.85, (a[1] / maxN) * 0.85] as [number, number]);
  }
  function toggleTour() {
    if (touring) {
      touring = false;
      if (tourTimer) { clearInterval(tourTimer); tourTimer = null; }
      return;
    }
    touring = true;
    tourTarget = randomFrame();
    tourTimer = setInterval(() => {
      const lerped = starAnchors.map((a, j) => {
        const t = tourTarget[j] ?? a;
        return [a[0] + (t[0] - a[0]) * 0.045, a[1] + (t[1] - a[1]) * 0.045] as [number, number];
      });
      starAnchors = orthonormalizeAnchors(lerped);
      let maxd = 0;
      for (let j = 0; j < starAnchors.length; j++) {
        const t = tourTarget[j] ?? starAnchors[j];
        maxd = Math.max(maxd, Math.hypot(t[0] - starAnchors[j][0], t[1] - starAnchors[j][1]));
      }
      if (maxd < 0.02) tourTarget = randomFrame();
    }, 50);
  }
  // Direct manipulation: drag a design (a pin or the optimum) and rotate the
  // whole projection so that design moves toward the cursor — the Grand Tour's
  // "data-point mode". We nudge each frame column by a multiple of the dragged
  // design's tech vector, then re-orthonormalize (keeps it area-true).
  function rotateFrameToward(t: number[], qx: number, qy: number) {
    if (!starAnchors.length) return;
    const tn = Math.hypot(...t);
    if (tn < 1e-6) return;
    const tu = t.map((x) => x / tn);
    let f1 = starAnchors.map((a) => a[0]);
    let f2 = starAnchors.map((a) => a[1]);
    const cur1 = f1.reduce((s, x, j) => s + x * t[j], 0);
    const cur2 = f2.reduce((s, x, j) => s + x * t[j], 0);
    const DAMP = 0.5; // ease toward the cursor so the drag feels smooth
    const a = ((cur1 + (qx - cur1) * DAMP) - cur1) / tn;
    const b = ((cur2 + (qy - cur2) * DAMP) - cur2) / tn;
    f1 = f1.map((x, j) => x + a * tu[j]);
    f2 = f2.map((x, j) => x + b * tu[j]);
    starAnchors = orthonormalizeAnchors(
      Array.from({ length: f1.length }, (_, j) => [f1[j], f2[j]] as [number, number]),
    );
  }
  function onMarkerDrag(kind: string, id: number, qx: number, qy: number) {
    if (!isStar || !starAnchors.length || !meta) return;
    if (touring) toggleTour(); // a manual grab pauses the auto-tour
    let t: number[] | null = null;
    if (kind === "optimum") {
      t = meta.optimum.norm; // 9-D, technologies only
    } else {
      t = pins.find((p) => p.id === id)?.normTech ?? null;
    }
    if (t) rotateFrameToward(t, qx, qy);
  }
  // initialize anchors the first time star mode is ready (circle layout: every
  // handle is grabbable; PCA loadings would bunch most anchors at the center)
  $effect(() => {
    if (isStar && starAnchors.length === 0 && meta) {
      starAnchors = circleAnchors();
    }
  });
  const starPoints = $derived.by(() => {
    if (!isStar || !dispNormTech || !starAnchors.length) return [];
    const A = starAnchors;
    return dispNormTech.map((row) => {
      let x = 0, y = 0;
      for (let j = 0; j < A.length; j++) { x += row[j] * A[j][0]; y += row[j] * A[j][1]; }
      return [x, y];
    });
  });
  const starOptimum = $derived.by(() => {
    if (!isStar || !meta || !starAnchors.length) return null;
    const tech = meta.optimum.norm; // 9-D, technologies only
    let x = 0, y = 0;
    for (let j = 0; j < starAnchors.length; j++) {
      x += tech[j] * starAnchors[j][0];
      y += tech[j] * starAnchors[j][1];
    }
    return [x, y];
  });

  // ---- the Map's exact geometry ---------------------------------------------
  // A uniform sample of a convex body has no clusters and no edge, so its 2-D
  // projection is a blob. What IS exact about it is the body's shadow under the
  // same linear map — and every Map projection is a linear map of the normalized
  // axes (PCA loadings, star anchors). So the Map gets what the facets have: an
  // LP outline, nested "reachable within +X%" cost contours, and the outline of
  // the current question. See generate.outline.
  const RING_LEVELS = [0.1, 0.25, 0.5, 0.75];   // fractions of the epsilon band
  /** the current projection as two weight rows + offset, or null when unknown */
  const mapFrame = $derived.by(() => {
    if (!meta) return null;
    if (isStar) {
      if (!starAnchors.length) return null;
      return { w1: starAnchors.map((a) => a[0]), w2: starAnchors.map((a) => a[1]), off: [0, 0] };
    }
    const C = proj?.components, o = proj?.optimum, z = meta.optimum.norm;
    if (!C || !o || C[0].length !== z.length) return null;
    // PCA centres on the sample mean, which the API does not ship — but it does
    // ship where the optimum lands, and that pins the same offset
    const dot = (w: number[]) => w.reduce((t, v, j) => t + v * z[j], 0);
    return { w1: C[0], w2: C[1], off: [o[0] - dot(C[0]), o[1] - dot(C[1])] };
  });
  type MapGeom = { coast: number[][]; rings: { level: number; poly: number[][] }[] };
  let mapGeom = $state.raw<MapGeom | null>(null);
  let mapRegion = $state.raw<number[][] | null>(null);
  const shift = (poly: number[][], off: number[]) => poly.map((q) => [q[0] + off[0], q[1] + off[1]]);
  // The body and its contours: once per frame. Cleared at once when the frame
  // moves (a stale outline over re-projected points is simply wrong), and
  // debounced, which is also what hides it while a star tour is in motion.
  let geomSeq = 0;
  $effect(() => {
    const f = mapFrame;
    const my = ++geomSeq;
    mapGeom = null;
    if (!f) return;
    const t = setTimeout(async () => {
      try {
        const r = await getOutline(f.w1, f.w2, [], null, RING_LEVELS);
        if (my !== geomSeq || !r.feasible) return;
        mapGeom = {
          coast: shift(r.polygon, f.off),
          rings: r.rings.map((g) => ({ level: g.level, poly: shift(g.polygon, f.off) })),
        };
      } catch { /* the Map still works as a plain scatter */ }
    }, 220);
    return () => clearTimeout(t);
  });
  // The current question's outline — only fetched while the Map is on screen.
  let regionSeq = 0;
  $effect(() => {
    const f = mapFrame, cons = allConstraints, bud = budgetArg, on = viewMode === "map";
    const my = ++regionSeq;
    mapRegion = null;
    if (!f || !on || (!cons.length && bud == null)) return;
    const t = setTimeout(async () => {
      try {
        const r = await getOutline(f.w1, f.w2, cons, bud);
        if (my === regionSeq && r.feasible) mapRegion = shift(r.polygon, f.off);
      } catch { /* keep the dimmed points as the only cue */ }
    }, 300);
    return () => clearTimeout(t);
  });
  // ---- the Map's density -----------------------------------------------------
  // Estimated on the server from hit-and-run CHORDS inside the body being asked
  // about (generate.density_grid) — not from the drawn points, and never from a
  // filtered base cloud: under a +2.5% budget that leaves 49 dots, and drawn
  // dimmed, 15,570 over-budget ones sat inside the budget outline.
  // The pristine density is fetched as soon as the frame is known and kept per
  // frame, so clearing a question restores it instantly; a question's density is
  // only fetched while the Map is showing it.
  const shiftGrid = (g: DensityGrid, off: number[]): DensityGrid =>
    ({ ...g, x: [g.x[0] + off[0], g.x[1] + off[0]], y: [g.y[0] + off[1], g.y[1] + off[1]] });
  let baseDensity = $state.raw<{ frame: object; grid: DensityGrid } | null>(null);
  let baseDensSeq = 0;
  $effect(() => {
    const f = mapFrame;
    const my = ++baseDensSeq;
    if (!f) return;
    const t = setTimeout(async () => {
      try {
        const r = await getFrameDensity(f.w1, f.w2);
        if (my === baseDensSeq && r.feasible) baseDensity = { frame: f, grid: shiftGrid(r, f.off) };
      } catch { /* the Map falls back to an empty density; points mode still works */ }
    }, 240);
    return () => clearTimeout(t);
  });
  let questionDensity = $state.raw<DensityGrid | null>(null);
  let regionBusy = $state(false);
  let qDensSeq = 0;
  $effect(() => {
    const f = mapFrame, cons = allConstraints, bud = budgetArg;
    const on = viewMode === "map" && mapDisplay === "density";
    const my = ++qDensSeq;
    questionDensity = null;
    if (!f || !on || (!cons.length && bud == null)) { regionBusy = false; return; }
    regionBusy = true;
    const t = setTimeout(async () => {
      try {
        const r = await getFrameDensity(f.w1, f.w2, cons, bud);
        if (my === qDensSeq && r.feasible) questionDensity = shiftGrid(r, f.off);
      } catch { /* keep the region outline as the only cue */ }
      finally { if (my === qDensSeq) regionBusy = false; }
    }, 320);
    return () => clearTimeout(t);
  });
  const questionSet = $derived.by(() => allConstraints.length > 0 || budgetArg != null);
  /** what the Map draws: the question's density while one is set (nothing while
   *  it is in flight — the pristine one must not stand in for it) */
  const mapDensity = $derived(
    questionSet ? questionDensity
      : baseDensity && baseDensity.frame === mapFrame ? baseDensity.grid : null);

  // ---- click the Map: a real design at that spot --------------------------------
  // Every design projecting onto one position is a whole slice of the body, so
  // the backend picks by rule — the CHEAPEST one there. It is pinned like any
  // other design, so it shows up in the rail, the facets and the CSV.
  let mapNote = $state<string | null>(null);
  let mapNoteTimer: ReturnType<typeof setTimeout> | undefined;
  function flashNote(msg: string) {
    mapNote = msg;
    clearTimeout(mapNoteTimer);
    mapNoteTimer = setTimeout(() => (mapNote = null), 2600);
  }
  let spotSeq = 0;
  async function designAt(x: number, y: number) {
    const f = mapFrame;
    if (!f || !meta) return;
    if (pins.length >= 6) { flashNote("six designs are pinned — remove one first"); return; }
    try {
      const d = await getDesignAt(f.w1, f.w2, [x - f.off[0], y - f.off[1]], allConstraints, budgetArg);
      if (!d.feasible || !d.values) {
        flashNote(allConstraints.length || budgetOn
          ? "no design can be built there under your constraints"
          : "no near-optimal design lands there — it is outside the boundary");
        return;
      }
      const note = d.rule === "cheapest" && d.premium_pct != null
        ? `cheapest design here · +${d.premium_pct.toFixed(2)}%`
        : "a central design here";
      addPin(`spot ${++spotSeq}`, d.values, [x, y], d.norm, note);
    } catch (e) { flashNote((e as Error).message); }
  }

  const mapOutlines = $derived.by(() => {
    const g = mapGeom;
    if (!g) return [];
    const eps = costMeta?.epsilon ?? 0.1;
    const out: { key: string; kind: "coast" | "ring" | "region"; poly: number[][];
                 label?: string; level?: number; active?: boolean }[] = [];
    if (showCoast) out.push({ key: "coast", kind: "coast", poly: g.coast });
    if (showRings && hasCost)
      for (const r of g.rings)
        out.push({ key: `ring${r.level}`, kind: "ring", poly: r.poly, level: r.level,
                   label: `+${+(100 * eps * r.level).toFixed(2)}%`,
                   active: budgetOn && Math.abs(budget - r.level) < 1e-6 });
    if (mapRegion) out.push({ key: "region", kind: "region", poly: mapRegion });
    return out;
  });

  // ---- cost: a derived readout and a ceiling, never a tenth row -------------
  // `budget` is a cost CEILING on the epsilon band (1 = the dataset's own
  // epsilon, i.e. off). It is a CONSTRAINT, not a display filter: it goes to
  // every LP, so the amber bands, the facet and generation all shrink with it.
  // There is deliberately no floor — `cost >= t` is the complement of a convex
  // sublevel set and cannot be a polytope (see Dataset.budget_rows).
  let budget = $state(1);
  const costMeta = $derived(meta?.cost ?? null);
  const hasCost = $derived(!!costMeta?.available);
  const budgetOn = $derived(hasCost && budget < 1 - 1e-9);
  /** the ceiling as a percentage over the optimum (epsilon is the full band) */
  const budgetPct = $derived(100 * (costMeta?.epsilon ?? 0.1) * budget);
  /** null when off, so every request/cache key sees "no ceiling" as absent */
  const budgetArg = $derived<number | null>(budgetOn ? budget : null);
  /** price of the current question — cheapest design that still satisfies it */
  let price = $state<Price | null>(null);

  // ---- remaining flexibility (exact LP ranges under current constraints) ----
  let flexBase = $state<FlexRange[]>([]);
  let flexCur = $state<FlexRange[]>([]);
  let flexFeasible = $state(true);
  let flexBusy = $state(false);
  let flexTimer: ReturnType<typeof setTimeout> | null = null;

  // ---- pinned designs & A→B morphing ----
  interface Pin {
    id: number;
    label: string;
    values: number[]; // physical, all 10 axes
    point: [number, number]; // projection coords at pin time
    normTech?: number[]; // normalized tech values (lets star mode re-project live)
    /** palette SLOT, not a resolved colour: the pin palette is theme-dependent
     *  (dark pastels are 1.2-1.6:1 on white), and a colour baked in at pin time
     *  would keep the old theme's value after a flip. */
    slot: number;
    /** how a generated pin was chosen ("cheapest design at this spot · +1.2%") */
    note?: string;
  }
  let pins = $state<Pin[]>([]);
  let pinSeq = 0;
  let morphT = $state(0);
  let morphPlaying = $state(false);
  let morphTimer: ReturnType<typeof setInterval> | null = null;
  let hoverPin = $state<number | null>(null); // index into pins
  let simPin = $state<number | null>(null); // pin id whose "find similar" highlight is active

  function addPin(label: string, values: number[], point: [number, number], normVals?: number[],
                  note?: string) {
    if (pins.length >= 6) return;
    if (pins.some((p) => p.label === label)) return;
    // Pick the first palette color not already in use, so removing a pin and
    // adding another doesn't collide with a surviving pin's color.
    const used = new Set(pins.map((p) => p.slot));
    let slot = 0;
    while (slot < PIN_SLOTS && used.has(slot)) slot++;
    if (slot >= PIN_SLOTS) slot = pins.length % PIN_SLOTS;
    pins = [...pins, {
      id: pinSeq++, label, values, point, normTech: normVals, slot, note,
    }];
    trayTab = "pins";          // show what was just pinned
    morphT = 0;
  }
  function pinRow(i: number) {
    if (!dispValues[i] || !dispPoints[i]) return;
    addPin(
      `${inCandidates ? "cand" : "#"}${i}`,
      dispValues[i],
      dispPoints[i] as [number, number],
      !inCandidates ? dispNormTech?.[i] : undefined,
    );
  }
  function pinOptimum() {
    if (!dispOptimum || !meta) return;
    addPin("optimum", [...meta.optimum.u_star], dispOptimum as [number, number],
      meta.optimum.norm);
  }
  // pins re-projected live in star mode (anchors move under them)
  function starProject(t: number[]): [number, number] {
    let x = 0, y = 0;
    for (let j = 0; j < starAnchors.length; j++) { x += t[j] * starAnchors[j][0]; y += t[j] * starAnchors[j][1]; }
    return [x, y];
  }
  const pinColors = $derived(pins.map((p) => pinColor(p.slot, theme)));
  const pinPoints = $derived(
    pins.map((p) =>
      isStar && p.normTech && starAnchors.length ? starProject(p.normTech) : p.point,
    ),
  );
  function pinExtreme(key: string) {
    const e = extremesData.find((x) => `${x.kind}-${x.axis}` === key);
    if (!e) return;
    addPin(`${e.kind} ${short(e.axis)}`, e.values, e.point as [number, number]);
  }
  function removePin(i: number) {
    pins = pins.filter((_, j) => j !== i);
    stopMorph(); morphT = 0; hoverPin = null;
  }
  function stopMorph() {
    morphPlaying = false;
    if (morphTimer) { clearInterval(morphTimer); morphTimer = null; }
  }
  function toggleMorph() {
    if (morphPlaying) { stopMorph(); return; }
    if (morphT >= 1) morphT = 0;
    morphPlaying = true;
    morphTimer = setInterval(() => {
      morphT = Math.min(1, morphT + 0.012);
      if (morphT >= 1) stopMorph();
    }, 30);
  }
  const lerp = (a: number[], b: number[], t: number) => a.map((v, i) => v + (b[i] - v) * t);

  // highlight ~250 designs most similar to a pin (normalized distance over technologies)
  function findSimilar(p: Pin) {
    if (simPin === p.id) { clearSelection(); return; } // clicking again clears it
    if (!dispValues.length || !techRanges.length) return;
    if (brushConstraints.length) pcoords?.clearBrushes();
    const tech = dispFields.map((_, j) => j).filter((j) => dispFields[j] !== "net_present_cost");
    const span = tech.map((j) => {
      const rg = techRanges[techIdxOf(j)] ?? { min: 0, max: 1 };
      return rg.max - rg.min || 1;
    });
    const d = dispValues.map((row, r) => {
      let s = 0;
      tech.forEach((j, k) => {
        const dv = (row[j] - p.values[j]) / span[k];
        s += dv * dv;
      });
      return [s, r] as [number, number];
    });
    d.sort((a, b) => a[0] - b[0]);
    selected = d.slice(0, 250).map((x) => x[1]);
    simPin = p.id;
  }
  function techIdxOf(fieldIdx: number): number {
    // maps a dispFields index to the 0..8 technology index (cost excluded)
    let k = 0;
    for (let j = 0; j < dispFields.length; j++) {
      if (dispFields[j] === "net_present_cost") continue;
      if (j === fieldIdx) return k;
      k++;
    }
    return -1;
  }

  // A gesture on the Map. A lasso is its own question, so it REPLACES the brushes
  // — visibly: this used to clear the constraints but leave the brush rectangles
  // on their rows, describing a question that was no longer being asked. An empty
  // click is not a question at all, so it must not wipe a brushed one; it only
  // clears a selection that came from the Map (a lasso, or "similar").
  function onMapSelect(idx: number[]) {
    if (idx.length) {
      if (brushConstraints.length) pcoords?.clearBrushes();
      selected = idx; simPin = null;
    } else if (!brushConstraints.length) {
      selected = null; simPin = null;
    }
  }

  function clearSelection() {
    selected = null;
    simPin = null;
    // clear the constraints here too: clearBrushes only does it via its callback,
    // which never fires if the parallel coords aren't mounted.
    clearBrushConstraints();
    pcoords?.clearBrushes();
  }

  // ---- Phase 3: steering / generation ----
  let candidates = $state.raw<GenerateResult | null>(null);
  let generating = $state(false);
  let genMsg = $state<string | null>(null);
  // Constraints come from ONE place: dragging along a row. A separate typed
  // min/max entry used to exist alongside brushing and the two never composed
  // legibly — a typed limit and a brush on the same axis both narrowed it with
  // no way to see which did what. Brushing is the whole vocabulary now.
  let brushConstraints = $state<{ axis: string; min: number; max: number }[]>([]);
  let genN = $state(2000);

  const allConstraints = $derived<ConstraintInput[]>(brushConstraints);

  function clearBrushConstraints() { brushConstraints = []; }

  // refresh the exact remaining-flexibility ranges when constraints change.
  // Debounced + sequence-guarded: clearTimeout can't cancel an in-flight fetch,
  // so an out-of-order response must not clobber newer state.
  let flexSeq = 0;
  $effect(() => {
    const cons = allConstraints;
    const bud = budgetArg;              // a ceiling is a constraint: refetch on it
    const my = ++flexSeq; // invalidates any in-flight response, incl. on clear
    if (!cons.length && bud == null) {
      flexCur = flexBase; flexFeasible = true; flexBusy = false; price = null;
      return;
    }
    flexBusy = true;
    flexTimer = setTimeout(async () => {
      try {
        const r = await getFlexibility(cons, bud);
        if (my !== flexSeq) return;
        flexFeasible = r.feasible;
        flexCur = r.feasible ? r.ranges : flexCur;
        price = r.price ?? null;
      } catch { /* keep last */ }
      finally { if (my === flexSeq) flexBusy = false; }
    }, 350);
    return () => { if (flexTimer) clearTimeout(flexTimer); };
  });

  async function generateNow() {
    if (!proj) return;
    generating = true; genMsg = null;
    try {
      if (method !== "pca") {
        // same teardown as a manual method switch: pins/tour belong to the old space
        if (touring) toggleTour();
        pins = []; stopMorph(); morphT = 0;
        method = "pca";
        await loadProjection(); loadClusters();
      }
      const res = await generate({ sampler, n: genN, constraints: allConstraints,
                                    budget: budgetArg });
      if (!res.feasible || res.n === 0) {
        candidates = null;
        genMsg = "No feasible designs under these constraints — try relaxing them.";
      } else {
        candBudget = budgetArg;
        candidates = res;
        selected = null;
      }
    } catch (e) {
      genMsg = (e as Error).message;
    } finally {
      generating = false;
    }
  }
  // Candidates are a sample of the body AS IT WAS when they were generated. The
  // brushes cannot change under them (leaving candidate mode clears those), but
  // the budget can — and a set generated at +5% is simply wrong at +1%: nothing
  // dimmed, while the topbar chip asserted the tighter ceiling. So a budget change
  // drops back to the base cloud, keeping the brushes and re-deriving their rows.
  let candBudget: number | null = null;
  $effect(() => {
    const b = budgetArg;
    if (!untrack(() => candidates) || b === candBudget) return;
    candidates = null; genMsg = null;
    tick().then(() => pcoords?.reapply());
  });
  function backToFull() {
    candidates = null; genMsg = null; selected = null;
    pcoords?.clearBrushes();
  }

  const SHORT: Record<string, string> = {
    photovoltaics: "PV", wind_offshore: "wind-off", wind_onshore: "wind-on",
    electrolysis: "electro", net_present_cost: "cost",
  };
  const short = (s: string) => SHORT[s] ?? s;

  // star mode is computed client-side on top of the PCA fetch (for loadings/optimum)
  const fetchMethod = $derived(method === "star" ? "pca" : method);

  async function loadProjection() {
    loading = true; error = null;
    try { proj = await getProjection(fetchMethod, sampler, 2, DISPLAY_N); }
    catch (e) { error = (e as Error).message; proj = null; }
    finally { loading = false; }
  }
  async function loadColor() {
    if (!field) { colorData = null; return; } // no encoding → uniform color everywhere
    // Color is always fetched in physical units. (Color is min-max normalized,
    // and phys = scale*norm + offset per axis, so normalized vs physical produce
    // identical colors — only the legend's numeric bounds would differ. Physical
    // shows real magnitudes, so there's no separate unit toggle.)
    // A secondary fetch: a transient failure shouldn't blank the whole view with
    // a blocking error (the scatter still renders). Only the projection/meta do.
    try { colorData = await getColor(sampler, field, "phys"); }
    catch (e) { console.warn("color load failed:", e); }
  }
  async function loadSamples() {
    if (!meta) return;
    try { samples = await getSamples(sampler, meta.axes, "phys", DISPLAY_N); }
    catch (e) { console.warn("samples load failed:", e); }
  }
  async function loadClusters() {
    try { clustersData = await getClusters(fetchMethod, sampler, clusterK); }
    catch { clustersData = null; }
  }
  async function loadExtremes() {
    try { extremesData = (await getExtremes(sampler)).extremes; }
    catch { extremesData = []; }
  }
  async function loadDependence() {
    const s = sampler;
    try { const r = await getDependence(s); if (s === sampler) depData = r; }
    catch { depData = null; }
  }

  function onMethodChange() {
    selected = null;
    candidates = null; genMsg = null;
    pins = []; stopMorph(); morphT = 0; // pin coords live in the previous projection space
    if (touring) toggleTour();
    normTech = null; starAnchors = []; // projection changed; refetch/reinit lazily
    if (method === "star") ensureNormTech();
    loadProjection(); loadColor(); loadSamples(); loadClusters(); loadExtremes();
    // `selected` was dropped above but the brushes were not: without this the
    // rail kept its brush rectangles while nothing was selected any more
    tick().then(() => pcoords?.reapply());
  }

  // dependence depends only on the sampler — (re)load when it changes
  $effect(() => {
    sampler;
    if (meta) loadDependence();
  });
  // shadow-pair boxiness is sampler-independent (static polytope) — fetch once
  $effect(() => {
    if (meta && !shadowPairs.length) getShadowPairs().then((r) => (shadowPairs = r.pairs)).catch(() => {});
  });

  const clusterMarkers = $derived(
    (clustersData?.clusters ?? []).map((c) => {
      const lab = (z: number, n: string) => `${z >= 0 ? "↑" : "↓"}${short(n)}`;
      const [t1, t2] = c.top;
      const label =
        lab(t1.z, t1.name) +
        (t2 && Math.abs(t2.z) > 0.5 ? " " + lab(t2.z, t2.name) : "");
      return { x: c.x, y: c.y, label, count: c.count };
    }),
  );

  // stop intervals when the component is destroyed (incl. HMR replacement)
  $effect(() => {
    return () => {
      stopMorph();
      if (tourTimer) clearInterval(tourTimer);
    };
  });

  // (Re)load everything for the currently-active backend dataset. Called once on
  // mount and again after a dataset upload/reset, so it also tears down interaction
  // state that belonged to the previous dataset (pins, tour, constraints…).
  async function reloadAll() {
    selected = null; candidates = null; genMsg = null;
    // A ceiling is meaningless across datasets — epsilon and c* both change, and
    // a carried-over budget would silently restrict a body the user never capped.
    budget = 1; price = null;
    pins = []; stopMorph(); morphT = 0;
    if (touring) toggleTour();
    normTech = null; starAnchors = [];
    brushConstraints = [];
    facetSel = null; couplingPair = null; couplingFull = false; facetThird = null;
    shadowPairs = []; depData = null; // force the dependence/shadow-pair effects to refetch
    depMetric = DEFAULT_METRIC;       // `geom` / `price` may not exist on the next dataset
    try {
      const m = await getMeta();
      meta = m;
      dimEnabled = Object.fromEntries(m.axes.map((a) => [a, true])); // all on for a new dataset
      // an uploaded dataset may not carry the previously-selected axis names
      // ("" is the valid no-encoding choice, so leave it alone)
      if (field && !m.axes.includes(field)) field = m.axes[0];
      loadProjection(); loadColor(); loadSamples(); loadClusters(); loadExtremes();
      const r = await getFlexibility([]);
      flexBase = r.ranges;
      // don't clobber a constrained result that may have landed meanwhile
      if (!allConstraints.length) flexCur = r.ranges;
    } catch (e) {
      error = (e as Error).message;
    }
  }
  // Landing gate: the tool boots only after the landing page has built a dataset
  // (generated its samples + precomputed views). `onready` hands us the fresh meta;
  // reloadAll() then fetches the (now cache-warm) views. "change dataset" flips this
  // back to false to return to the landing page.
  let started = $state(false);
  let restoring = $state(true);   // checking for a previous session before deciding

  // The session id is the whole persistence story: the dataset lives on the
  // backend keyed by it, so remembering the id is enough to come back to the same
  // cloud after a refresh — and putting it in the URL makes that link shareable.
  function adoptSession(m: Meta) {
    const id = m.dataset.id;
    setDatasetId(id);
    const url = new URL(location.href);
    if (id) url.searchParams.set("ds", id);
    else url.searchParams.delete("ds");
    history.replaceState(null, "", url);
  }

  function onLandingReady(m: Meta) {
    resumeMeta = null;          // the old session is no longer what we'd go back to
    adoptSession(m);
    meta = m;
    started = true;
    reloadAll();
  }

  // Going back to the landing page must not destroy the session. It used to call
  // setDatasetId(null) and clear ?ds= immediately, which made "change dataset" a
  // ONE-WAY DOOR: the id was the only handle on the built cloud, so backing out
  // meant regenerating it. Now the id is left alone until a new dataset is
  // actually built (`adoptSession` overwrites it), and the landing page offers a
  // way back for as long as `resumeMeta` holds the session we stepped away from.
  let resumeMeta = $state<Meta | null>(null);
  function changeDataset() {
    resumeMeta = meta;
    started = false;
  }
  function resumeSession() {
    if (!resumeMeta) return;
    meta = resumeMeta;
    resumeMeta = null;
    started = true;
  }

  // Boot: if this browser (or the link that was opened) names a dataset, go
  // straight back into it instead of the landing page. A 404 means the session is
  // gone — forget it and let the user build a new one.
  onMount(async () => {
    const id = storedDatasetId();
    if (!id) { restoring = false; return; }
    setDatasetId(id);
    try {
      const m = await getMeta();
      adoptSession(m);
      meta = m;
      started = true;
      reloadAll();
    } catch (e) {
      if (!(e instanceof UnknownDataset)) console.warn("session restore failed:", e);
      setDatasetId(null);
      const url = new URL(location.href);
      url.searchParams.delete("ds");
      history.replaceState(null, "", url);
    } finally {
      restoring = false;
    }
  });

  // ---- guided tour ----
  // Walks a concrete question ("what if we build no offshore wind?") rather than
  // labelling controls in the abstract: each step sets the app up for what it is
  // about to explain, so the user watches the real views react.
  let tourOpen = $state(false);
  let tourStep = $state(0);
  const TOUR_SEEN = "ee.tourSeen";

  // The scenario needs a lever to rule out and one to contrast it against. Prefer
  // the wind pair (the interesting case in the shipped polytope: capping offshore
  // wind forces nothing, capping onshore wind pushes most other levers), but fall
  // back to whatever axes an uploaded polytope actually has.
  const demoAxis = $derived(
    (meta?.axes ?? []).includes("wind_offshore") ? "wind_offshore" : (meta?.axes ?? [])[0] ?? "",
  );
  const demoAxis2 = $derived(
    (meta?.axes ?? []).includes("wind_onshore") ? "wind_onshore"
      : (meta?.axes ?? []).find((a) => a !== demoAxis) ?? "",
  );
  /** cap `axis` at a small share of its own feasible maximum ≈ "essentially none".
   *  Drives a real brush on the row, so the demo shows the same thing the user
   *  would do by hand rather than a constraint materialising invisibly. */
  function capLever(axis: string, share = 0.05) {
    const r = flexBase.find((f) => f.axis === axis);
    if (!r || r.max == null || r.min == null) return;
    pcoords?.setBrush(axis, r.min, +(r.max * share).toPrecision(2));
  }
  function clearScenario() {
    brushConstraints = [];
    pcoords?.clearBrushes();
  }

  const tourSteps = $derived([
    {
      title: "A space of answers, not one answer",
      body: [
        `Every design in here costs within a few % of the cost-optimal system, so none of them is "wrong". The tool is for seeing what that freedom actually buys you.`,
        `This guide walks one question end to end: what happens if we build essentially no ${short(demoAxis)}?`,
      ],
      next: "Start",
      setup: "reset",
    },
    {
      target: '[data-tour="views"]',
      title: "Two views",
      body: [
        "Coupling shows how the levers constrain each other. Map lays every design out in 2-D inside the exact boundary of the space, with contours of what each extra % of cost makes reachable.",
        "The exact trade-off boundaries live inside Coupling — click a cell to open one.",
      ],
      setup: "reset",
    },
    {
      target: '[data-tour="matrix"]',
      title: "Which levers move together",
      body: [
        "Rows and columns are technologies, ordered by hierarchical clustering so the strongly-coupled ones sit next to each other.",
        "Lower-left is the dependence value; upper-right is that pair's exact 2-D boundary. Click any cell to open it full size.",
      ],
      setup: "reset",
    },
    {
      target: '[data-tour="full-view"]',
      title: "The exact trade-off boundary",
      body: [
        `This is the true ${short(demoAxis)} × ${short(demoAxis2)} facet. The dots are sampled designs, but the white outline around them is exact — computed by linear programs on the polytope, not traced from the dots.`,
        "⛶ full view expands it over the matrix; ✕ closes it.",
      ],
      setup: "facet",
    },
    {
      target: '[data-tour="pcoords"]',
      title: "Every lever at once",
      body: [
        "Each horizontal row is one technology; the violin is how the designs are distributed along it, and the numbers tucked under its two ends are its exact feasible range.",
        "Drag sideways along any row to keep only the designs in that band — that is how you pose a question. Click a row again to clear it; hover a row for its exact numbers.",
      ],
      setup: "clear",
    },
    {
      target: '[data-tour="flex"]',
      title: `Ruling out ${short(demoAxis)}`,
      body: [
        `We just brushed it for you: ${short(demoAxis)} held near zero. That teal band on its row is the constraint — drag one yourself on any row, and click a row to clear it.`,
        "Everything else on screen has already updated to this question.",
      ],
      setup: "cap-demo",
    },
    {
      target: '[data-tour="consequences"]',
      title: "Does anything survive?",
      body: [
        "The verdict on your constraints. Whether any feasible design survives at all is decided by a linear program on the polytope — not by whether sampled designs happened to land there — so it is exact however hard you squeeze.",
        "Squeeze hard enough and the sampled cloud gets too thin to describe your region honestly. It says so here when that happens, and Settings offers to resample — a fresh run inside your constraints — rather than draw a distribution out of a handful of dots.",
      ],
      setup: "cap-demo",
    },
    {
      target: '[data-tour="flex"]',
      title: "What it forces",
      body: [
        "Each axis now carries its exact remaining range: an amber band inside a grey track showing what you started with, the surviving span in numbers under the row, and the share of the range still left beside the axis name. This is the interesting part: giving something up does not automatically force anything else.",
        `Look at the amber bands on the other axes. If they still fill their grey tracks, ruling out ${short(demoAxis)} costs you options but forces no other decision — it is a free choice.`,
      ],
      next: "Now try the contrast",
      setup: "cap-demo",
    },
    {
      target: '[data-tour="flex"]',
      title: `…and now without ${short(demoAxis2)}`,
      body: [
        `Same question, different lever: we swapped the constraint to ${short(demoAxis2)}.`,
        "Compare the axes with the previous step. Where an amber band has lifted off the bottom of its grey track, that lever now has a floor — the system has to make up for what you removed. That difference between the two cases is the point of the whole tool.",
      ],
      setup: "cap-contrast",
    },
    {
      title: "Your turn",
      body: [
        "Drag along any row to constrain it; click it again to clear.",
        "Then read the axes for what is forced, and the strip underneath for whether anything survives at all. We have cleared the demo constraint — reopen this guide any time with ? in the top bar.",
      ],
      next: "Explore",
      setup: "clear",
    },
  ]);

  // Each step sets up the app for what it explains, keyed off an explicit `setup`
  // tag. (Deriving it from the target selector or the title looks tidier but two
  // steps share the flex panel, and matching on prose breaks the moment the text
  // or an axis name changes.) Runs on entry, and re-runs when stepping back.
  function applyTourStep(i: number) {
    switch (tourSteps[i]?.setup) {
      case "reset":
        viewMode = "coupling";
        couplingPair = null; couplingFull = false;
        clearScenario();
        break;
      case "facet":
        viewMode = "coupling";
        if (demoAxis && demoAxis2) {
          facetSel = { x: demoAxis, y: demoAxis2 };
          couplingPair = { x: demoAxis, y: demoAxis2 };
        }
        break;
      case "cap-demo":
        couplingPair = null; couplingFull = false;
        capLever(demoAxis);
        break;
      case "cap-contrast":
        capLever(demoAxis2);
        break;
      case "clear":
        couplingPair = null; couplingFull = false;
        clearScenario();
        break;
    }
  }

  function startTour() {
    tourStep = 0;
    tourOpen = true;
    applyTourStep(0);
    try { localStorage.setItem(TOUR_SEEN, "1"); } catch { /* storage disabled */ }
  }
  function gotoTourStep(i: number) {
    tourStep = i;
    applyTourStep(i);
  }
  function endTour() {
    tourOpen = false;
    clearScenario();
    couplingPair = null; couplingFull = false;
  }
  // First visit only: offer the walkthrough once the tool has real data in it.
  // `autoOffered` is a plain let, not state: it must gate this effect without
  // re-triggering it, and it is what stops the tour reopening on every close when
  // localStorage is unavailable (there `seen` would stay empty forever).
  let autoOffered = false;
  $effect(() => {
    if (!started || !meta || !flexBase.length || tourOpen || autoOffered) return;
    let seen = "1";
    try { seen = localStorage.getItem(TOUR_SEEN) ?? ""; } catch { /* storage disabled */ }
    autoOffered = true;
    // someone who opened a shared question came for that question — the tour
    // resets the whole view to tell its own story
    if (!seen && !pendingShare && !location.hash) startTour();
  });

  // ---- a shareable question -------------------------------------------------
  // `?ds=` already names the CLOUD; the hash names the QUESTION being asked of it
  // — view, cuts, budget, hidden axes, colour, metric, open facet. Everything in
  // it is an input, never a result, so a link reproduces the screen by re-asking
  // rather than by trusting numbers someone else's session computed.
  interface Share {
    view?: "map" | "coupling";
    cuts?: { axis: string; min: number; max: number }[];
    budget?: number;
    hide?: string[];
    color?: string;
    metric?: DependenceMetric;
    pair?: { x: string; y: string };
    third?: string;
    stairs?: boolean;
  }
  const num = (v: number) => String(+v.toPrecision(6));
  function encodeShare(): string {
    // built by hand rather than with URLSearchParams.toString(): that escapes the
    // ":" ";" "~" separators, and a link people paste into chat should be legible
    const enc = encodeURIComponent;
    const q: string[] = [];
    if (viewMode !== "coupling") q.push(`view=${viewMode}`);
    if (brushConstraints.length)
      q.push("cut=" + brushConstraints
        .map((c) => `${enc(c.axis)}:${num(c.min)}:${num(c.max)}`).join(";"));
    if (budgetOn) q.push(`budget=${num(budget)}`);
    const hidden = (meta?.axes ?? []).filter((a) => dimEnabled[a] === false);
    if (hidden.length) q.push("hide=" + hidden.map(enc).join(","));
    if (field) q.push(`color=${enc(field)}`);
    if (depMetric !== DEFAULT_METRIC) q.push(`metric=${depMetric}`);
    if (couplingPair) q.push(`pair=${enc(couplingPair.x)}~${enc(couplingPair.y)}`);
    if (couplingPair && facetThird) q.push(`third=${enc(facetThird)}`);
    if (showStairs) q.push("stairs=1");
    return q.join("&");
  }
  function parseShare(hash: string): Share | null {
    const q = new URLSearchParams(hash.replace(/^#/, ""));
    if (![...q.keys()].length) return null;
    const sh: Share = {};
    const v = q.get("view");
    if (v === "map" || v === "coupling") sh.view = v;
    const cuts = (q.get("cut") ?? "").split(";").map((t) => t.split(":"))
      .filter((t) => t.length === 3 && Number.isFinite(+t[1]) && Number.isFinite(+t[2]))
      .map((t) => ({ axis: t[0], min: +t[1], max: +t[2] }));
    if (cuts.length) sh.cuts = cuts;
    const b = Number(q.get("budget"));
    if (q.has("budget") && b > 0 && b < 1) sh.budget = b;
    if (q.get("hide")) sh.hide = q.get("hide")!.split(",");
    if (q.get("color")) sh.color = q.get("color")!;
    const m = q.get("metric");
    if (m === "dcor" || m === "mi" || m === "pearson" || m === "geom" || m === "price") sh.metric = m;
    const pr = (q.get("pair") ?? "").split("~");
    if (pr.length === 2 && pr[0] && pr[1]) sh.pair = { x: pr[0], y: pr[1] };
    if (q.get("third")) sh.third = q.get("third")!;
    if (q.get("stairs") === "1") sh.stairs = true;
    return sh;
  }
  /** Re-ask a shared question. Everything is validated against THIS dataset's
   *  axes — the hash is user-editable, and a link can outlive the polytope. */
  async function applyShare(sh: Share) {
    const axes = new Set(meta?.axes ?? []);
    if (sh.view) viewMode = sh.view;
    if (sh.metric) depMetric = sh.metric;
    if (sh.stairs) showStairs = true;
    if (sh.budget != null && hasCost) budget = sh.budget;
    if (sh.hide) {
      const hide = sh.hide.filter((a) => axes.has(a));
      if (axes.size - hide.length >= 2)
        dimEnabled = Object.fromEntries([...axes].map((a) => [a, !hide.includes(a)]));
    }
    if (sh.color && (axes.has(sh.color) || (sh.color === "net_present_cost" && hasCost))) {
      field = sh.color; loadColor();
    }
    if (sh.pair && axes.has(sh.pair.x) && axes.has(sh.pair.y) && sh.pair.x !== sh.pair.y) {
      facetSel = { ...sh.pair }; couplingPair = { ...sh.pair };
      if (sh.third && axes.has(sh.third)) facetThird = sh.third;
    }
    const cuts = (sh.cuts ?? []).filter((c) => axes.has(c.axis));
    if (cuts.length) {
      await tick();              // the rows must exist (and reflect `hide`) first
      pcoords?.setBrushes(cuts);
    }
  }
  // Captured before anything rewrites the URL; applied once the tool has data.
  let pendingShare: Share | null =
    typeof location === "undefined" ? null : parseShare(location.hash);
  let shareReady = $state(false);
  $effect(() => {
    if (!started || !meta || !samples || !pcoords || !flexBase.length) return;
    if (untrack(() => shareReady)) return;
    const sh = pendingShare; pendingShare = null;
    if (sh) untrack(() => { applyShare(sh); });
    shareReady = true;
  });
  // keep the address bar on the current question (debounced: brushing is a stream)
  $effect(() => {
    if (!started || !shareReady) return;
    const h = encodeShare();
    const t = setTimeout(() => {
      const url = new URL(location.href);
      url.hash = h;
      history.replaceState(null, "", url);
    }, 250);
    return () => clearTimeout(t);
  });
  let linkCopied = $state(false);
  async function copyLink() {
    const url = new URL(location.href);
    url.hash = encodeShare();          // not the debounced one — it may be stale
    history.replaceState(null, "", url);
    try { await navigator.clipboard.writeText(url.toString()); }
    catch { /* no clipboard permission: the address bar already carries it */ }
    linkCopied = true;
    setTimeout(() => (linkCopied = false), 1600);
  }

  // ---- take designs away: CSV -------------------------------------------------
  // The tool ends in a decision made somewhere else — a spreadsheet, a model run,
  // a slide. Without an export the only way out was reading numbers off a tooltip.
  function downloadCSV(name: string, header: string[], rows: (string | number)[][]) {
    const esc = (v: string | number) => {
      const t = String(v);
      return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
    };
    const csv = [header, ...rows].map((r) => r.map(esc).join(",")).join("\n") + "\n";
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  /** six significant figures: the upstream data does not carry sixteen */
  const sig = (v: number) => +v.toPrecision(6);
  const csvHeader = (lead: string) => {
    const eps = costMeta?.epsilon ?? 0.1;
    const cols = dispFields.map((f) => unitsByAxis[f] ? `${f} [${shortUnit(unitsByAxis[f])}]` : f);
    return { eps, header: [lead, ...cols,
      ...(hasCost ? [`cost [${shortUnit(costMeta?.unit ?? "")}]`, "cost premium [%]"] : [])] };
  };
  const fileStem = () =>
    (meta?.dataset.name ?? "designs").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  /** the designs the views currently highlight (or all drawn ones) */
  function exportSelection() {
    const rows = viewSelected ?? dispValues.map((_, i) => i);
    const { eps, header } = csvHeader("design");
    downloadCSV(`${fileStem()}-${rows.length}-designs.csv`, header, rows.map((r) => [
      inCandidates ? `cand${r}` : (subIndex ? subIndex[r] : r),
      ...dispValues[r].map(sig),
      ...(hasCost && dispCost[r] != null ? [sig(dispCost[r]), +(100 * eps * dispPremium[r]).toFixed(4)] : hasCost ? ["", ""] : []),
    ]));
  }
  function exportPins() {
    const { header } = csvHeader("pin");
    // a pin's cost is not stored with it (the optimum and LP extremes are not
    // rows of the cloud), so those two columns are left out rather than guessed
    const h = hasCost ? header.slice(0, -2) : header;
    downloadCSV(`${fileStem()}-pinned.csv`, h,
      pins.map((p, i) => [`${String.fromCharCode(65 + i)} ${p.label}`, ...p.values.map(sig)]));
  }

  // ---- keyboard ---------------------------------------------------------------
  // Esc peels back one layer at a time; 1 / 2 switch views. Never while typing,
  // and never under the guided tour (it owns the screen while it is open).
  function onKey(e: KeyboardEvent) {
    const t = e.target as HTMLElement | null;
    if (!started || tourOpen || e.metaKey || e.ctrlKey || e.altKey) return;
    if (t && (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA")) {
      if (e.key === "Escape") t.blur();
      return;
    }
    if (e.key === "Escape") {
      if (showSettings) showSettings = false;
      else if (couplingFull) couplingFull = false;
      else if (couplingPair) couplingPair = null;
      else if (selected || brushConstraints.length) clearSelection();
      else return;
      e.preventDefault();
    } else if (e.key === "1") viewMode = "coupling";
    else if (e.key === "2") viewMode = "map";
  }

  // ---- what separates A from B ------------------------------------------------
  // The radar shows two shapes; this says which levers actually differ, largest
  // first, as a share of each lever's own near-optimal range.
  const abDiff = $derived.by(() => {
    if (pins.length < 2) return [];
    const [a, b] = pins;
    const baseBy = new Map(flexBase.map((r) => [r.axis, r]));
    return dispFields.map((f, j) => {
      const r = baseBy.get(f);
      const span = r && r.min != null && r.max != null ? r.max - r.min : 0;
      const d = (b.values[j] ?? 0) - (a.values[j] ?? 0);
      return { axis: f, d, rel: span > 0 ? Math.abs(d) / span : 0 };
    }).filter((x) => x.rel >= 0.02).sort((x, y) => y.rel - x.rel).slice(0, 4);
  });

  // ---- settings ----
  /** 20000 -> "20k". The chip is a glance, not a readout — the exact count is in
   *  its tooltip and in Settings. */
  const compactN = (n: number) =>
    n >= 1000 ? `${(n / 1000).toFixed(n % 1000 === 0 || n >= 10000 ? 0 : 1)}k` : `${n}`;

  // What the floating panels cover of the full-bleed map canvas. Mirrors the
  // layout custom properties on `.stage` — keep the two in step, or the cloud
  // will centre on the wrong window.
  const RAIL_W = 348, EDGE = 16, BAR_H = 60, TRAY_W = 264;
  // the side panel is always there on the Map now, so the cloud centres on the
  // window BETWEEN the rail and it instead of running under it
  const mapInset = { left: RAIL_W + EDGE * 2, top: BAR_H + EDGE, right: TRAY_W + EDGE * 2, bottom: EDGE };

  let showSettings = $state(false);

  // ---- theme ----
  // Dark default. The OS preference only supplies the initial value; once the
  // user picks, that choice wins in both directions and persists. `data-theme` on
  // <html> is what the token sheet and the canvas readers key off.
  const THEME_KEY = "ee.theme";
  let theme = $state<"dark" | "light">("dark");
  // Canvas components take this as a prop purely as a redraw trigger (canvases
  // hold baked pixels, so CSS cannot restyle them). It is DERIVED from the theme,
  // not incremented: `themeTick++` inside the effect below read and wrote the same
  // state, which is the self-referencing-effect infinite loop CLAUDE.md warns
  // about — it froze the app, and neither `check` nor `build` can catch it.
  const themeTick = $derived(theme === "light" ? 1 : 0);
  onMount(() => {
    let t: string | null = null;
    try { t = localStorage.getItem(THEME_KEY); } catch { /* storage disabled */ }
    if (t !== "light" && t !== "dark")
      t = window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark";
    theme = t as "dark" | "light";
  });
  // $effect.pre, NOT $effect. The canvases read their colours off the live CSS
  // variables (colors.ts:canvasTokens), and their render effects also depend on
  // `theme`. Svelte does not order sibling effects, so with a plain $effect the
  // canvas could repaint BEFORE this one wrote `data-theme` — baking the previous
  // theme's values in, with nothing left to re-trigger it. The symptom was a rail
  // stuck exactly one theme behind until you happened to brush it. Pre-effects
  // run before every render effect in the flush, so the attribute (and hence
  // getComputedStyle) is always current by the time a canvas reads it.
  $effect.pre(() => {
    document.documentElement.setAttribute("data-theme", theme);
    setColorTheme(theme);   // ramps + categorical palette follow the theme
    try { localStorage.setItem(THEME_KEY, theme); } catch { /* storage disabled */ }
  });
  // Map overlay/projection popover. Mutually exclusive with Settings — both
  // anchor to the same top-left corner now that the graph is full-width.
  // which half of the Map's side panel is showing
  let trayTab = $state<"pins" | "layers">("pins");
  // per-dimension on/off (keyed by axis name; missing/true = enabled). Disabled
  // dimensions are hidden from the parallel coords, the Coupling matrix, the facet, and the color
  // pickers. The Map (PCA) projection always uses all technologies.
  let dimEnabled = $state<Record<string, boolean>>({});
  let reduceMotion = $state(false);
  let clusterK = $state(6);
  const activeAxes = $derived((meta?.axes ?? []).filter((a) => dimEnabled[a] !== false));
  const nActive = $derived(activeAxes.length);
  function toggleDim(a: string) {
    // keep at least 2 dimensions on (pairwise views need a pair)
    if (dimEnabled[a] !== false && nActive <= 2) return;
    dimEnabled = { ...dimEnabled, [a]: dimEnabled[a] === false };
  }
  function setAllDims(on: boolean) {
    dimEnabled = Object.fromEntries((meta?.axes ?? []).map((a) => [a, on]));
  }
  // If the colored axis gets disabled, fall back gracefully.
  // Converges in one step: each guard's condition is false once it has fired.
  $effect(() => {
    if (field && dimEnabled[field] === false) { field = ""; loadColor(); }
    // The docked coupling facet must not outlive its axes: without this it keeps
    // captioning a dimension the user just switched off, and — since the split is
    // what hides the validation scatter — leaves it hidden with no cell selected.
    const dropped = (p: { x: string; y: string } | null) =>
      !!p && (dimEnabled[p.x] === false || dimEnabled[p.y] === false);
    if (dropped(couplingPair)) { couplingPair = null; couplingFull = false; }
    if (dropped(facetSel)) facetSel = null;
  });
  // Coupling view honours the toggles: subset the dependence matrices to the active
  // axes only (the DependenceMatrix re-clusters whatever it's given). FacetView does
  // its own filtering from `activeAxes`, so the pair list is passed through whole.
  const depView = $derived.by(() => {
    const dp = depData;
    if (!dp) return null;
    if (activeAxes.length === dp.axes.length) return dp; // all on → pass through
    const idx = dp.axes.map((a, i) => (dimEnabled[a] !== false ? i : -1)).filter((i) => i >= 0);
    const sub = (M: number[][]) => idx.map((i) => idx.map((j) => M[i][j]));
    return {
      ...dp,
      axes: idx.map((i) => dp.axes[i]),
      dcor: sub(dp.dcor), mi: sub(dp.mi), pearson: sub(dp.pearson),
      geom: dp.geom ? sub(dp.geom) : dp.geom,
      // a price is a statement about the BODY, so hiding an axis only drops its
      // row and column — the surviving numbers do not change
      price: dp.price ? {
        ...dp.price,
        solo: dp.price.solo.map((s) => idx.map((i) => s[i])),
        pair: dp.price.pair.map((P) => idx.map((i) => idx.map((j) => P[i][j]))),
      } : dp.price,
    };
  });

  // `geom` is null when the facets it reads are not all computed. The matrix used
  // to fall back to dCor VALUES while the legend and caption still said "excluded
  // area" — so the fallback is made here, on the metric itself, label included.
  // Same for `price`, which is null on a polytope without cost data.
  const effMetric = $derived<DependenceMetric>(
    (depMetric === "geom" && !depView?.geom) || (depMetric === "price" && !depView?.price)
      ? DEFAULT_METRIC : depMetric);

  // ---- axis captions ----
  function topTechs(comp: number[], names: string[], k = 2): string {
    return comp
      .map((w, i) => ({ w, n: names[i] }))
      .sort((a, b) => Math.abs(b.w) - Math.abs(a.w))
      .slice(0, k)
      .map(({ w, n }) => `${w >= 0 ? "↑" : "↓"}${short(n)}`)
      .join(" ");
  }
  function axisLabel(axis: 0 | 1): string {
    if (isStar) return axis === 0 ? "star x · your linear combo (drag anchors)" : "star y";
    if (!proj) return "";
    if (proj.method === "pca" && proj.components && proj.explained_variance) {
      const pct = (proj.explained_variance[axis] * 100).toFixed(1);
      return `PC${axis + 1} · ${pct}% var · ${topTechs(proj.components[axis], proj.feature_names)}`;
    }
    return `${proj.method.toUpperCase()} ${axis + 1}`;
  }
  const isMetric = $derived(method === "pca" || isStar);

  // ---- what the views currently display (candidates / star / full space) ----
  const inCandidates = $derived(!!candidates);
  // Row ids of the rendered subset (full-space view only; candidates carry their
  // own arrays). The full-set arrays (samples / color / normTech) are gathered
  // through this, so dispPoints[i] / dispValues[i] / dispColorValues[i] /
  // dispNormTech[i] all refer to the same design i — selection stays positional.
  const subIndex = $derived(!candidates && proj ? proj.index : null);
  // (same DISPLAY_N-subset-or-gather rule as dispValues below)
  const dispNormTech = $derived.by(() => {
    const nt = normTech;
    if (!subIndex || !nt) return nt;
    return nt.length === subIndex.length ? nt : subIndex.map((r) => nt[r]);
  });
  const dispPoints = $derived(
    candidates ? candidates.points : isStar ? starPoints : (proj?.points ?? []),
  );
  const dispOptimum = $derived(
    !candidates && isStar ? starOptimum : (proj?.optimum ?? null),
  );
  const dispFields = $derived(candidates ? candidates.fields : (samples?.fields ?? []));
  const dispValues = $derived.by(() => {
    if (candidates) return candidates.values;
    const v = samples?.values ?? [];
    if (!subIndex || !v.length) return v;
    // /api/samples is fetched with the same DISPLAY_N as the projection, so it
    // already returns exactly the displayed rows, in order. Only gather by global
    // row id when it handed back the full cloud (no/ignored `sample=`).
    return v.length === subIndex.length ? v : subIndex.map((r) => v[r]);
  });

  const colorIdx = $derived(
    dispFields.indexOf(field === "chain" ? "net_present_cost" : field),
  );
  const dispColorValues = $derived.by(() => {
    if (!candidates) {
      const v = colorData?.values ?? [];
      return subIndex && v.length ? subIndex.map((r) => v[r]) : v;
    }
    if (colorIdx < 0) return [];
    return candidates.values.map((r) => r[colorIdx]);
  });
  const dispCategorical = $derived(!candidates && (colorData?.categorical ?? false));
  const dispColorMin = $derived(
    candidates ? (dispColorValues.length ? Math.min(...dispColorValues) : 0) : (colorData?.min ?? 0),
  );
  const dispColorMax = $derived(
    candidates ? (dispColorValues.length ? Math.max(...dispColorValues) : 1) : (colorData?.max ?? 1),
  );

  // ---- derived data for the analytics overlays / tray ----
  // (gated on the user-chosen method, not proj.method — star fetches PCA internally)
  const compassArrows = $derived(
    method === "pca" && proj?.components
      ? proj.feature_names.map((n, j) => ({
          dx: proj!.components![0][j],
          dy: proj!.components![1][j],
          label: short(n),
        }))
      : null,
  );
  const spokeMarkers = $derived(
    method === "pca" && !inCandidates
      ? extremesData.map((e) => ({
          key: `${e.kind}-${e.axis}`,
          x: e.point[0], y: e.point[1],
          label: `${e.kind} ${short(e.axis)}`,
        }))
      : [],
  );
  const techLabels = $derived(
    (samples?.fields ?? []).filter((f) => f !== "net_present_cost").map(short),
  );
  // per-technology ranges over the served cloud — a stable reference for radar
  // glyphs / kNN that doesn't move with brushes or the candidate set
  const techRanges = $derived.by(() => {
    if (!samples) return [];
    const idx = samples.fields.map((_, j) => j).filter((j) => samples!.fields[j] !== "net_present_cost");
    return idx.map((j) => {
      let lo = Infinity, hi = -Infinity;
      for (const row of samples!.values) {
        if (row[j] < lo) lo = row[j];
        if (row[j] > hi) hi = row[j];
      }
      return { min: lo, max: hi };
    });
  });
  const techValues = (p: Pin) => p.values; // all axes are technologies now

  // Interpolated A→B design (9 technologies) for the morph radar glyph.
  // Mirrors the white parallel-coords overlay.
  const morphValues = $derived(
    pins.length >= 2 ? lerp(pins[0].values, pins[1].values, morphT) : null,
  );
  const morphTechValues = $derived(morphValues ?? []);

  // morph state shown on map & parallel coords (uses live-projected pin points)
  const morphPath = $derived(
    pins.length >= 2 ? { a: pinPoints[0], b: pinPoints[1], t: morphT } : null,
  );
  const pcOverlay = $derived.by(() => {
    if (hoverPin !== null && pins[hoverPin]) return pins[hoverPin].values;
    // the design under the cursor on the Map, traced through every row: the
    // tooltip gives its numbers, this shows where each sits in its own range
    if (hoverIdx !== null && dispValues[hoverIdx]) return dispValues[hoverIdx];
    if (pins.length >= 2 && morphT > 0) return lerp(pins[0].values, pins[1].values, morphT);
    if (pins.length >= 1 && pins.length < 2) return pins[0].values;
    return null;
  });
  // null => ParallelCoords falls back to --tick, i.e. a mark that reads against
  // the CURRENT surface. This used to be a literal "#ffffff", which made the
  // A->B sweep line invisible on a light panel.
  const pcOverlayColor = $derived(
    hoverPin !== null && pins[hoverPin] ? pinColors[hoverPin] : null,
  );
  // The two interpolation endpoints, drawn statically in their pin colors on the
  // parallel coordinates while the white overlay sweeps between them.
  const pcStatic = $derived(
    pins.length >= 2
      ? [
          { values: pins[0].values, color: pinColors[0] },
          { values: pins[1].values, color: pinColors[1] },
        ]
      : [],
  );
  // Pinned designs (e.g. extremes) can lie outside the sampled range; pass their
  // values so the parallel-coords axes widen to keep their lines inside the plot.
  const pcDomainExtra = $derived(pins.map((p) => p.values));

  // ---- coupling-ordered axes (§3) ----
  // Order the parallel-coords axes so strongly-coupled ones (high distance
  // correlation) sit next to each other, making trade-offs read between neighbors.
  let couplingAxes = $state(true);
  // optimum tick on each Profiles row. Distinct from `showOptimum`, which is the
  // Map's ◯ overlay — the rows are in both views, so they need their own flag.

  // Same hierarchical clustering the Coupling matrix uses (see cluster.ts), so the
  // two views agree on what "next to each other" means.
  // Permutation of dispFields column indices; [] means canonical order.
  const axisOrder = $derived.by(() => {
    if (!couplingAxes || !depData?.dcor?.length || !dispFields.length) return [];
    const idx = dispFields.map((f) => depData!.axes.indexOf(f));
    if (idx.some((i) => i < 0)) return [];
    const n = dispFields.length;
    const D = Array.from({ length: n }, (_, i) =>
      Array.from({ length: n }, (_, j) => depData!.dcor[idx[i]][idx[j]] ?? 0));
    return clusterOrder(D);
  });
  function reorder<T>(arr: T[], ord: number[]): T[] { return ord.map((i) => arr[i]); }
  // Column order+filter for ONLY the parallel-coords props: the coupling seriation
  // (or canonical identity) with settings-disabled dimensions dropped. dispFields/
  // dispValues and every other consumer stay canonical & full-width (they index
  // columns by axis name and rows by design id). flexRanges match by axis name.
  const pcCols = $derived.by(() => {
    const base = axisOrder.length ? axisOrder : dispFields.map((_, i) => i);
    return base.filter((i) => dimEnabled[dispFields[i]] !== false);
  });
  const pcFields = $derived(reorder(dispFields, pcCols));
  const pcValues = $derived.by(() => dispValues.map((row) => reorder(row, pcCols)));
  const pcOverlayOrd = $derived(pcOverlay ? reorder(pcOverlay, pcCols) : pcOverlay);
  const pcStaticOrd = $derived(pcStatic.map((s) => ({ values: reorder(s.values, pcCols), color: s.color })));
  const pcDomainExtraOrd = $derived(pcDomainExtra.map((row) => reorder(row, pcCols)));
  // Optimum keyed by axis NAME so it survives the pcCols permutation and the
  // candidate-set field list — no reorder() needed, which is the point.
  // physical unit per axis name, from the polytope file (see /api/meta)
  const unitsByAxis = $derived(
    Object.fromEntries((meta?.axes ?? []).map((a, i) => [a, meta?.units?.[i] ?? ""])));
  // ---- facet shape taxonomy controls (Settings) ----
  let showShapes = $state(true);
  let gapEps = $state(GAP_EPS_DEFAULT);

  // Shape verdict for the docked facet — the plain-language payoff for the
  // outline you are looking at ("ccs_lump at scale requires biomass").
  let pairGaps = $state<CornerGaps | null>(null);
  let shapeSeq = 0;
  $effect(() => {
    const p = couplingPair;
    const my = ++shapeSeq;
    if (!p) { pairGaps = null; return; }
    getShadow(p.x, p.y, []).then((s) => {
      if (my === shapeSeq) pairGaps = s.corner_gaps ?? null;
    }).catch(() => { if (my === shapeSeq) pairGaps = null; });
  });
  // classified here, with the same threshold the matrix uses
  const pairShape = $derived(
    couplingPair && pairGaps
      ? classifyFacet(pairGaps, short(couplingPair.x), short(couplingPair.y), gapEps)
      : null);


  const optimumByAxis = $derived(
    (meta?.axes ?? []).map((a, i) => ({ axis: a, value: meta!.optimum.u_star[i] })));

  // ---- hover tooltip ----
  // hoverIdx is the position within the rendered arrays; dispValues / dispPoints
  // are aligned to it, so the tooltip indexes by hoverRow directly. The original
  // design id (for the label) is recovered via subIndex.
  const hoverRow = $derived(hoverIdx);
  // stage size, so the tooltip can flip to the other side of the cursor instead
  // of running off the right/bottom edge (or under the pinned-designs tray)
  let stageW = $state(0), stageH = $state(0);
  function onMove(e: MouseEvent) {
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect();
    mouse = [e.clientX - r.left, e.clientY - r.top];
  }
  const fmt = (v: number) =>
    Math.abs(v) >= 1000 ? v.toLocaleString(undefined, { maximumFractionDigits: 0 })
    : Math.abs(v) >= 1 ? v.toFixed(1) : v.toFixed(3);
  // percentage formatter that keeps small values legible (0.02%, not 0.0%)
  const pct = (v: number) =>
    v >= 10 ? v.toFixed(0) : v >= 1 ? v.toFixed(1) : v >= 0.01 ? v.toFixed(2) : v.toFixed(3);
  // ---- constraint → consequence readout (§4) ----
  // Synthesizes the exact-LP flexibility (flexBase vs flexCur) into decision terms:
  // which technology levers the current constraints force up or cap / which options
  // they foreclose.
  type Consequence = { axis: string; kind: "force" | "include" | "limit"; text: string; mag: number };
  const consequences = $derived.by(() => {
    // A cost ceiling is a constraint like any other: it genuinely tightens the
    // exact ranges (flexCur already carries them), so gating this on brushed
    // constraints alone left a budget-only view saying nothing — and, because the
    // limits strip renders inside this block, suppressed the `price` line too.
    if ((!allConstraints.length && !budgetOn) || !meta || !flexBase.length) return null;
    if (!flexFeasible) return { infeasible: true, items: [] as Consequence[] };
    const baseBy = new Map(flexBase.map((r) => [r.axis, r]));
    // "PV capped ≤ 5,483" under a brush on PV is the question read back, not a
    // consequence of it — and it used to take the top slots, pushing what the cut
    // actually forces elsewhere out of the strip.
    const own = new Set(allConstraints.map((c) => c.axis));
    const items: Consequence[] = [];
    for (const cur of flexCur) {
      if (own.has(cur.axis)) continue;
      if (cur.min == null || cur.max == null) continue;
      const base = baseBy.get(cur.axis);
      if (!base || base.min == null || base.max == null) continue;
      const span = base.max - base.min || 1;
      const rose = cur.min - base.min;   // feasible floor lifted → forced up
      const fell = base.max - cur.max;   // feasible ceiling dropped → capped
      if (rose > 0.03 * span) {
        const excludable = base.min <= 0.001 * span; // could be ~0 before
        items.push(excludable
          ? { axis: cur.axis, kind: "include", mag: rose / span, text: `must build ${short(cur.axis)} ≥ ${fmt(cur.min)}` }
          : { axis: cur.axis, kind: "force", mag: rose / span, text: `${short(cur.axis)} forced ≥ ${fmt(cur.min)}` });
      }
      if (fell > 0.03 * span) {
        items.push({ axis: cur.axis, kind: "limit", mag: fell / span, text: `${short(cur.axis)} capped ≤ ${fmt(cur.max)}` });
      }
    }
    items.sort((a, b) => b.mag - a.mag);
    return { infeasible: false, items: items.slice(0, 6) };
  });

  // ---- profile marginals measured in the SHOWN space (worldview B) ----
  // Reading the full-space cloud along an axis weights every combination of the
  // shown axes by how many ways the HIDDEN axes can realize it, so hiding an
  // axis left every violin pixel-identical — the geometric no-op. Worldview B
  // instead treats the shown axes as the design space: uniform over pi_S(P), the
  // reachable combinations, each counted once. Under B, disabling an axis
  // genuinely reshapes the remaining distributions.
  //
  // Only fetched for a STRICT subset: with everything shown pi_S(P) = P and the
  // base cloud already is the answer (and is far larger than we could sample).
  // In candidate mode the plot is showing designs generated inside the region,
  // which is its own distribution and must not be overwritten.
  // Debounced + sequence-guarded: axis toggles arrive in bursts and the sweep
  // costs ~3.5 ms/sample, so out-of-order replies would clobber newer state.
  const subsetActive = $derived(nActive > 0 && nActive < (meta?.axes.length ?? 0));
  let marginals = $state.raw<Marginals | null>(null);
  let marginalBusy = $state(false);
  // The violins fall back to the full-space cloud when this fetch fails. That is
  // a DIFFERENT distribution, not a degraded one, so it has to be said out loud
  // rather than silently drawn as if it were the projection.
  let marginalFailed = $state(false);
  let marginalSeq = 0;
  let marginalTimer: ReturnType<typeof setTimeout> | undefined;
  $effect(() => {
    const axes = activeAxes, sub = subsetActive, cand = inCandidates;
    const bud = budgetArg;                 // a tighter body is a different projection
    const my = ++marginalSeq;
    if (!sub || cand || !axes.length) {
      marginals = null; marginalBusy = false; marginalFailed = false;
      return;
    }
    // Drop the previous axis set's sample immediately. `pcMarginals` maps by axis
    // NAME, so after hiding one more axis the old sample still has every column
    // it asks for and would render happily — a projection onto the WRONG set of
    // axes, shown as if it were the answer, for as long as the refetch takes.
    // Falling back to the full-space marginal meanwhile is at least a real
    // distribution, and the header says it is being recomputed.
    marginals = null;
    marginalBusy = true;
    marginalTimer = setTimeout(async () => {
      try {
        const r = await getMarginals(axes, 1500, bud);
        if (my === marginalSeq) { marginals = r; marginalFailed = false; }
      } catch {
        if (my === marginalSeq) { marginals = null; marginalFailed = true; }
      } finally { if (my === marginalSeq) marginalBusy = false; }
    }, 350);
    return () => { if (marginalTimer) clearTimeout(marginalTimer); };
  });

  // Permute the projected sample's columns onto `pcFields`. Keyed by axis NAME:
  // pcFields carries the coupling seriation, so an index-keyed map would put a
  // distribution on the wrong row.
  const pcMarginals = $derived.by(() => {
    const m = marginals;
    if (!m || !m.values.length) return null;
    const cols = pcFields.map((f) => m.axes.indexOf(f));
    if (cols.some((c) => c < 0)) return null;   // stale reply for another axis set
    return m.values.map((row) => cols.map((c) => row[c]));
  });

  // ---- how many sampled designs land inside the constraints ----
  // This is a statement about the CLOUD, not about the space: it decides whether
  // the sample is dense enough here to be worth drawing, and nothing else.
  //
  // A "% of the space left" headline used to live here — a Monte-Carlo volume
  // ratio, plus a projected variant (worldview B) for when axes were hidden.
  // Both were removed: the two disagreed in both directions, the projected one
  // was not monotone under hiding an axis, and a single percentage implied a
  // precision the estimate did not have. What the UI still says about a
  // constraint is exact: the LP feasibility verdict and the per-axis ranges.
  //
  // ALWAYS counted against the uniform base cloud, never `dispValues`. In
  // candidate mode dispValues IS the constrained region (hit-and-run run inside
  // it), so every row satisfies the constraints and the count is meaningless.
  const VOL_TRUST_K = 200; // below this many in-region samples, offer a resample
  // Cheapest realization of each DISPLAYED design, as a fraction of the epsilon
  // band. Candidates carry their own (the backend computes it for them exactly
  // as it does for the base cloud), so they keep a hover cost too.
  const dispPremium = $derived<number[]>(
    candidates ? (candidates.cost_premium ?? []) : (samples?.cost_premium ?? []),
  );
  const dispCost = $derived<number[]>(
    candidates ? (candidates.cost ?? []) : (samples?.cost ?? []));
  /** rows the budget can afford — null when it is off (i.e. "everything") */
  const affordable = $derived.by(() => {
    if (!budgetOn || !dispPremium.length) return null;
    const rows: number[] = [];
    for (let i = 0; i < dispPremium.length; i++)
      if (dispPremium[i] <= budget + 1e-12) rows.push(i);
    return rows;
  });
  /** What the Map and the Profiles highlight. A ceiling reads exactly like a
   *  lasso over the designs you can afford, so it goes through the same channel
   *  — and combines with a real selection by intersection rather than replacing
   *  it (two questions asked at once must not answer only the newer one). */
  const viewSelected = $derived.by(() => {
    const aff = affordable;
    if (!aff) return selected;
    if (!selected) return aff;
    const keep = new Set(aff);
    return selected.filter((i) => keep.has(i));
  });

  const inRegion = $derived.by(() => {
    const cons = allConstraints;
    const rows = samples?.values ?? [];
    const flds = samples?.fields ?? [];
    // the BASE cloud's premiums, like the rows: `dispPremium` is the candidates'
    // in candidate mode, which would index the wrong set of designs
    const prem = samples?.cost_premium ?? [], cap = budgetOn ? budget : Infinity;
    const n = rows.length;
    if ((!cons.length && !budgetOn) || !n) return null;
    const cols = cons
      .map((c) => ({ j: flds.indexOf(c.axis), min: c.min, max: c.max }))
      .filter((c) => c.j >= 0);
    if (!cols.length && !budgetOn) return null;
    let k = 0;
    for (let r = 0; r < rows.length; r++) {
      const row = rows[r];
      let ok = cap === Infinity || (prem[r] ?? 0) <= cap + 1e-12;
      if (!ok) continue;
      for (const c of cols) {
        const v = row[c.j];
        if (c.min != null && v < c.min) { ok = false; break; }
        if (c.max != null && v > c.max) { ok = false; break; }
      }
      if (ok) k++;
    }
    return { k, n };
  });

  /** the cloud is too sparse to describe the current region — the one case the
   *  base sample genuinely cannot show, and the only reason to generate. Derived
   *  here rather than inside the strip because the ACTION lives in Settings now. */
  const underSampled = $derived(
    !!inRegion && inRegion.k < VOL_TRUST_K && !consequences?.infeasible
    && !inCandidates);

</script>

<svelte:window onkeydown={onKey} />

{#if restoring}
  <div class="restoring">restoring your dataset…</div>
{:else if !started}
  <Landing onready={onLandingReady}
           oncancel={resumeMeta ? resumeSession : null}
           currentName={resumeMeta?.dataset.name ?? null} />
{:else}
<div class="stage" role="presentation" onmousemove={onMove}
     bind:clientWidth={stageW} bind:clientHeight={stageH}>
  <!-- top bar -->
  <header class="hud panel topbar">
    <!-- Left = who you are and what is loaded. This used to be the wordmark plus
         THREE identically-styled word pills, which gave the rarest and most
         disruptive action (rebuilding the session on a new dataset) the most
         prominent slot and left the loaded dataset's name visible only inside
         Settings. Now the name IS the control. -->
    <div class="brand">
      <h1>Energy Explorer</h1>
      <button class="ds-chip" onclick={changeDataset}
              title="{meta?.dataset.name ?? 'dataset'} · {meta?.n_samples.toLocaleString() ?? '—'} designs · {meta?.axes.length ?? '—'} technologies — click to pick or upload another">
        <span class="ds-name">{meta?.dataset.name ?? "—"}</span>
        {#if meta}<span class="ds-n">{compactN(meta.n_samples)}</span>{/if}
      </button>
    </div>
    <div class="seg view-seg" data-tour="views">
      <button class:active={viewMode === "coupling"} title="how the levers constrain each other (1)"
              onclick={() => (viewMode = "coupling")}>Coupling</button>
      <button class:active={viewMode === "map"} title="the design cloud, projected (2)"
              onclick={() => (viewMode = "map")}>Map</button>
    </div>
    <!-- Right = the view's own context, then the two global actions. The Map's
         gestures are invisible affordances on a WebGL canvas, so a short reminder
         earns its place; the Coupling sentence was deleted — the matrix already
         carries its own title, metric toggle, colour legend and per-pair caption,
         so it was a paragraph restating the panel below it. -->
    <div class="bar-right">
      <!-- A tightened budget changes what every view below means, so it cannot
           live only inside Settings: this chip is the standing reminder, and it
           is the way back to the control. -->
      {#if budgetOn}
        <button class="budget-chip" onclick={() => (showSettings = true)}
                title="a cost ceiling is active — every exact range, facet and generated design is computed on this smaller body. Click to change it.">
          budget +{budgetPct.toFixed(1)}%
        </button>
      {/if}
      {#if proj && viewMode === "map"}
        <span class="topbar-hint">
          {mapDisplay === "density" ? "scroll zoom · drag pan · click for a design there"
            : mode === "select" ? "drag to lasso-select" : "scroll zoom · drag pan · click to pin"}{#if isStar} · drag ◯ to rotate{/if}{#if !isMetric} · {method.toUpperCase()} is non-metric{/if}
        </span>
      {/if}
      <button class="share-btn" class:done={linkCopied} onclick={copyLink}
              title="copy a link to this exact question — view, cuts, budget and hidden axes. Whoever opens it sees what you see.">
        {linkCopied ? "✓ link copied" : "share"}
      </button>
      <button class="icon-btn" class:on={showSettings} title="settings"
              aria-label="settings"
              onclick={() => (showSettings = !showSettings)}>⚙</button>
      <button class="icon-btn" class:on={tourOpen} title="guided walkthrough"
              aria-label="guided walkthrough" onclick={startTour}>?</button>
    </div>
  </header>

  {#if showSettings}
    <!-- Ordered by how often it is touched, and SCOPED to the current view: the
         facet threshold means nothing on the Map and the cluster count means
         nothing in Coupling, so showing both everywhere made a six-section wall
         of which two sections were always inert. Appearance absorbed the orphan
         "Reduce motion" checkbox, which used to sit at the bottom under no
         heading at all. -->
    <div class="settings-pop hud panel">
      <div class="settings-head">
        <span>Settings</span>
        <button class="cpl-close" aria-label="close settings" onclick={() => (showSettings = false)}>✕</button>
      </div>

      {#if hasCost}
        <!-- Cost is a derived readout, so it gets a control rather than a row:
             the ceiling is a CONSTRAINT (it shrinks the body every LP solves
             over), which is why it sits above the display settings. Only a
             ceiling is offered — a cost floor is not convex-representable. -->
        <div class="set-sect">
          <div class="set-label">
            <span>Budget</span>
            <span class="set-actions">
              <button class="link" onclick={() => (budget = 1)} disabled={!budgetOn}>reset</button>
            </span>
          </div>
          <label class="range-row" title="cap the cost of the designs you explore. This is a real constraint: the exact ranges, the facet and generated designs all shrink with it.">
            <input type="range" min="0.02" max="1" step="0.02" bind:value={budget} />
            <span class="range-val">+{budgetPct.toFixed(1)}%</span>
          </label>
          <span class="muted small">
            {#if budgetOn}
              keeping designs within <strong>+{budgetPct.toFixed(1)}%</strong> of the
              cost optimum{#if affordable}, <strong>{affordable.length.toLocaleString()}</strong>
              of {dispPremium.length.toLocaleString()} drawn designs{/if}. Every exact
              range and facet is recomputed on the smaller body.
            {:else}
              the whole near-optimal space: everything within
              <strong>+{(100 * (costMeta?.epsilon ?? 0.1)).toFixed(0)}%</strong> of the
              cheapest system. Drag to spend less.
            {/if}
          </span>
          <!-- Squeezing the budget is the fastest way to leave the cloud behind
               (the optimum is a single point no sample lands on), so the offer to
               resample belongs here rather than under a rule in the rail, where it
               was nearly invisible. -->
          {#if underSampled}
            <button class="wide resample" onclick={generateNow} disabled={generating}>
              {generating ? "sampling…"
                : `only ${inRegion!.k.toLocaleString()} designs land here — resample the region`}
            </button>
            <span class="muted small">
              runs a fresh hit-and-run inside your constraints, so the distributions
              describe the region instead of the handful of designs that fell in it.
            </span>
          {/if}
          {#if genMsg}<span class="muted small warn-text">⚠ {genMsg}</span>{/if}
        </div>
      {/if}

      <div class="set-sect">
        <div class="set-label"><span>Color by</span></div>
        <select bind:value={field} onchange={loadColor}>
          <option value="">— none —</option>
          {#each activeAxes as a}<option value={a}>{short(a)}</option>{/each}
          {#if hasCost}<option value="net_present_cost">cost</option>{/if}
        </select>
        <span class="muted small">encodes one technology as colour across every view.</span>
      </div>

      <div class="set-sect">
        <div class="set-label">
          <span>Visible axes</span>
          <span class="set-actions">
            <button class="link" onclick={() => setAllDims(true)} disabled={nActive === (meta?.axes.length ?? 0)}>show all</button>
          </span>
        </div>
        {#each meta?.axes ?? [] as a}
          <label class="check dim">
            <input type="checkbox" checked={dimEnabled[a] !== false}
                   disabled={dimEnabled[a] !== false && nActive <= 2}
                   onchange={() => toggleDim(a)} />
            {short(a)}
          </label>
        {/each}
        <!-- This paragraph used to say hiding was "display only" and that the
             violins were "already marginals over the full space". Both stopped
             being true when the violins moved into the projection — see
             PROCESSES.md §4b. Getting this wrong is exactly the hide-vs-constrain
             confusion the docs warn about, so it is worth the words. -->
        <span class="muted small">
          {nActive} of {meta?.axes.length ?? 0} shown. Hiding an axis does
          <strong>not</strong> narrow the space — it still constrains every other one, and
          nothing here can make an infeasible set feasible. What it does change is the
          question the <strong>Profiles</strong> distributions answer: they are re-measured
          over the combinations of the axes you kept, so the violins reshape.
          Coupling values, facets and the Map are unaffected. To actually narrow the
          space, drag along a row.
        </span>
      </div>

      {#if viewMode === "coupling"}
        <div class="set-sect">
          <div class="set-label"><span>Facet shapes</span></div>
          <label class="check"><input type="checkbox" bind:checked={showShapes} /> colour the matrix by category</label>
          {#if showShapes}
            <label class="range-row" title="how much of a corner must be cut before it is reported — a materiality choice, not a measurement limit">
              <input type="range" min="0.05" max="0.35" step="0.01" bind:value={gapEps} />
              <span class="range-val">{gapEps.toFixed(2)}</span>
            </label>
            <span class="muted small">
              threshold on the corner gap. The gaps are exact to ~1e-3, so this only sets
              what counts as worth reporting — slide it to see which calls are borderline.
            </span>
          {/if}
        </div>
      {:else}
        <div class="set-sect">
          <div class="set-label"><span>Map clusters</span></div>
          <label class="range-row">
            <input type="range" min="2" max="12" step="1" bind:value={clusterK} onchange={loadClusters} />
            <span class="range-val">{clusterK}</span>
          </label>
          <span class="muted small">number of k-means groups labelled on the Map.</span>
        </div>
      {/if}

      <div class="set-sect">
        <div class="set-label"><span>Appearance</span></div>
        <div class="seg">
          <button class:active={theme === "dark"} onclick={() => (theme = "dark")}>Dark</button>
          <button class:active={theme === "light"} onclick={() => (theme = "light")}>Light</button>
        </div>
        <label class="check"><input type="checkbox" bind:checked={reduceMotion} /> Reduce motion</label>
        <span class="muted small">disable the facet slide-in and other animations.</span>
      </div>

      <div class="set-sect">
        <div class="set-label"><span>Dataset</span></div>
        <div class="data-name" title={meta?.dataset.name}>{meta?.dataset.name ?? "—"}</div>
        {#if meta}
          <span class="muted small">
            <strong>{Math.min(DISPLAY_N, meta.n_samples).toLocaleString()}</strong> of
            {meta.n_samples.toLocaleString()} designs shown · {meta.axes.length} technologies{#if proj} ·
            {proj.method.toUpperCase()}{/if}
          </span>
        {/if}
        <span class="muted small">click the dataset name in the top bar to pick or upload another polytope.</span>
      </div>
    </div>
  {/if}

  <!-- borderless graph between the panels -->
  {#if viewMode === "coupling"}
    <div class="graph-region coupling-split" class:split={couplingPair} class:facet-full={couplingPair && couplingFull}>
      <div class="cpl-matrix" data-tour="matrix">
        <DependenceMatrix
          dep={depView}
          pairs={shadowPairs}
          metric={effMetric}
          {showShapes}
          {gapEps}
          activePair={couplingPair}
          onhoverpair={(p) => (hotAxes = p ?? [])}
          onmetric={(m) => (depMetric = m)}
          onpair={(x, y) => { facetSel = { x, y }; couplingPair = { x, y }; facetThird = null; }}
          triples={triplesData}
          activeThird={facetThird}
          ontriple={(t) => { facetSel = { x: t.x, y: t.y }; couplingPair = { x: t.x, y: t.y }; facetThird = t.z; }}
          staircase={stairsData}
          {showStairs}
          {reduceMotion}
          {theme}
          onstairs={(v) => {
            showStairs = v;
            // the brackets' numbers are the geometric measure extended to k levers,
            // so the cells switch to `geom` with the layer: one measure in one picture
            if (v && depView?.geom) depMetric = "geom";
          }}
        />
      </div>
      {#if couplingPair}
        <div class="cpl-facet" transition:fly={{ x: 60, duration: reduceMotion ? 0 : 280, easing: cubicOut }}>
          <div class="cpl-facet-head">
            <span class="cpl-facet-title">
              exact facet · {short(couplingPair.x)} × {short(couplingPair.y)}
              {#if pairShape}
                <span class="shape-tag" style="--c:{CAT[pairShape.category].color}">
                  {CAT[pairShape.category].label}{#if pairShape.borderline} ?{/if}
                </span>
              {/if}
            </span>
            <button class="cpl-full" data-tour="full-view" title={couplingFull ? "back to the matrix" : "expand the facet over the matrix"}
                    onclick={() => (couplingFull = !couplingFull)}>
              {couplingFull ? "⛶ exit full view" : "⛶ full view"}
            </button>
            <button class="cpl-close" title="close facet panel" aria-label="close facet panel"
                    onclick={() => { couplingPair = null; couplingFull = false; }}>✕</button>
          </div>
          {#if pairShape?.detail}
            <p class="shape-detail">
              {pairShape.detail}{#if pairShape.category !== "independent"}{" · "}{(pairShape.strength * 100).toFixed(0)}% of the corner is ruled out{/if}
            </p>
          {/if}
          {#if dispFields.length}
            <div class="cpl-facet-body">
              <FacetView
                fields={dispFields}
                values={dispValues}
                activeFields={activeAxes}
                colorValues={dispColorValues}
                colorCategorical={dispCategorical}
                theme={theme}
                colorMin={dispColorMin}
                colorMax={dispColorMax}
                constraints={allConstraints}
                budget={budgetArg}
                selected={candidates ? null : viewSelected}
                selectPair={facetSel}
                {shadowPairs}
                units={unitsByAxis}
                {showOptimum}
                third={facetThird}
                onthird={(z) => (facetThird = z)}
                oncut={(cut) => onFacetBox([cut], [cut.axis])}
                onbox={(cuts) => couplingPair && onFacetBox(cuts, cuts ? cuts.map((c) => c.axis) : [couplingPair.x, couplingPair.y])}
                pins={inCandidates ? [] : pins.map((p, i) => ({ letter: String.fromCharCode(65 + i), color: pinColors[i], values: p.values }))}
                onconsumepair={() => (facetSel = null)}
              />
            </div>
          {/if}
        </div>
      {/if}
    </div>
  {:else if viewMode === "map" && proj}
    <!-- Full-bleed: the canvas runs under the top bar and the Profiles rail so
         there is no strip of page showing between them. `inset` keeps the DATA
         inside the visible window — without it the cloud centres on the whole
         canvas and a fifth of it hides behind the rail. -->
    <div class="graph-region bleed">
      <ScatterGL
        inset={mapInset}
        bind:this={scatter}
        frame={mapGeom?.coast ?? null}
        outlines={mapOutlines}
        display={mapDisplay}
        densityGrid={mapDensity}
        visible={budgetOn && !inCandidates ? affordable : null}
        onprobe={designAt}
        onring={(lv) => (budget = budgetOn && Math.abs(budget - lv) < 1e-6 ? 1 : lv)}
        {themeTick}
        points={dispPoints}
        color={dispColorValues}
        categorical={dispCategorical}
        optimum={dispOptimum}
        {showOptimum}
        clusters={inCandidates || isStar ? [] : clusterMarkers}
        showClusters={showClusters && !inCandidates && !isStar}
        compass={compassArrows}
        showCompass={showCompass && !isStar}
        showDensity={mapDisplay === "density"}
        spokes={spokeMarkers}
        {showSpokes}
        pins={pins.map((p, i) => ({ id: p.id, letter: String.fromCharCode(65 + i), point: pinPoints[i], color: pinColors[i] }))}
        path={morphPath}
        walkChains={inCandidates ? 0 : 4}
        walkActive={walkOn && !inCandidates}
        selected={viewSelected}
        mode={mapDisplay === "density" ? "pan" : mode}
        onhover={(i) => (hoverIdx = i)}
        onselect={onMapSelect}
        onpin={pinRow}
        onspoke={pinExtreme}
        draggableMarkers={isStar && !inCandidates}
        onmarkerdrag={onMarkerDrag}
      />
    </div>
    <!-- outside the bleeding region, so the axis names stay clear of the panels -->
    <div class="map-labels">
      <div class="ylabel">{axisLabel(1)}</div>
      <div class="xlabel">{axisLabel(0)}</div>
      <!-- Key for the exact polygons. Only what is currently drawn gets an entry,
           and the swatches are the marks themselves (solid / dashed / filled). -->
      {#if mapOutlines.length}
        <div class="map-key">
          {#if mapDisplay === "density"}
            <span title="how many complete designs land on each spot{questionSet ? ' — estimated inside your constraints, so nothing drawn violates them' : ''}. Dense = many ways to build it; faint = few.">
              <svg viewBox="0 0 20 8" aria-hidden="true">
                <rect x="1" y="1" width="6" height="6" fill="var(--accent)" fill-opacity="0.15" />
                <rect x="7" y="1" width="6" height="6" fill="var(--accent)" fill-opacity="0.35" />
                <rect x="13" y="1" width="6" height="6" fill="var(--accent)" fill-opacity="0.6" />
              </svg>{regionBusy ? "sampling your region…" : questionSet ? "designs within your region" : mapDensity ? "density of designs" : "estimating density…"}
            </span>
          {/if}
          {#if showCoast}
            <span title="computed by linear programs on the polytope — the dots thin out before they reach it">
              <svg viewBox="0 0 20 8" aria-hidden="true"><line x1="1" y1="4" x2="19" y2="4" stroke="var(--tick)" stroke-width="1.5" /></svg>exact boundary
            </span>
          {/if}
          {#if showRings && hasCost && mapGeom?.rings.length}
            <span title="outside a contour, no design at all can be built for that money; inside, some design can. Click a label to make it your budget.">
              <svg viewBox="0 0 20 8" aria-hidden="true"><line x1="1" y1="4" x2="19" y2="4" stroke="var(--amber-line)" stroke-dasharray="4 3" /></svg>reachable within +x%
            </span>
          {/if}
          {#if mapRegion}
            <span title="the exact outline of the space under your constraints{budgetOn ? ' and budget' : ''}">
              <svg viewBox="0 0 20 8" aria-hidden="true"><rect x="1" y="1" width="18" height="6" rx="1" fill="color-mix(in srgb, var(--accent) 18%, transparent)" stroke="var(--accent)" /></svg>your region
            </span>
          {/if}
        </div>
      {/if}
    </div>
    <!-- The region is drawn exactly, so a thin cloud inside it is visibly a gap in
         the SAMPLE, not in the space — and the fix belongs next to the gap. (The
         same action stays in Settings › Budget for the Coupling view.) -->
    {#if mapNote}
      <div class="hud panel fill-banner note">{mapNote}</div>
    {:else if mapDisplay === "points" && underSampled && inRegion}
      <div class="hud panel fill-banner">
        <span>only <strong>{inRegion.k.toLocaleString()}</strong> sampled
          {inRegion.k === 1 ? "design lands" : "designs land"} in your region</span>
        <button class="link" onclick={generateNow} disabled={generating}>
          {generating ? "sampling…" : "fill it with fresh designs"}
        </button>
      </div>
    {/if}
  {/if}

  <!-- shown in every view: it carries the only way back out of candidate mode -->
  {#if inCandidates && candidates}
    <div class="hud gen-banner panel">
      <span><span class="dot"></span><strong>{candidates.n.toLocaleString()}</strong> generated candidates</span>
      <button class="link" onclick={backToFull}>← back to full space</button>
    </div>
  {/if}

  {#if loading}
    <div class="overlay">Computing projection…</div>
  {:else if error}
    <div class="overlay err">⚠ {error}</div>
  {/if}

  <!-- tooltip floats above every panel -->
  {#if hoverRow !== null && dispValues[hoverRow]}
    <div class="tooltip" class:flip-x={mouse[0] > stageW - 250} class:flip-y={mouse[1] > stageH - 250}
         style="left:{mouse[0]}px; top:{mouse[1]}px">
      <div class="tt-title">{inCandidates ? "candidate" : "design"} #{!inCandidates && subIndex ? subIndex[hoverRow] : hoverRow}</div>
      {#each dispFields as f, j}
        <div class="tt-row">
          <span>{short(f)}</span>
          <span>{fmt(dispValues[hoverRow][j])} <em>{shortUnit(unitsByAxis[f])}</em></span>
        </div>
      {/each}
      <!-- Cost last and ruled off: it is not one of the nine choices, it is what
           the cheapest way of building them comes to. -->
      {#if dispCost[hoverRow] != null}
        <div class="tt-row cost">
          <span>cost</span>
          <span>+{(100 * (costMeta?.epsilon ?? 0.1) * dispPremium[hoverRow]).toFixed(2)}%
            <em>{fmt(dispCost[hoverRow])} {shortUnit(costMeta?.unit ?? "")}</em></span>
        </div>
      {/if}
    </div>
  {/if}



  <!-- The Map's ONE side panel: what you pinned, and how the map is drawn. They
       were a floating "layers" button in one corner and a tray in the other,
       offset by 40px for a button that had since moved — two boxes, neither
       aligned with anything. One box, top-aligned with the Profiles rail. -->
  {#if viewMode === "map"}
    <section class="hud panel tray">
      <div class="seg tray-tabs">
        <button class:active={trayTab === "pins"} onclick={() => (trayTab = "pins")}>
          Pinned{pins.length ? ` · ${pins.length}` : ""}
        </button>
        <button class:active={trayTab === "layers"} onclick={() => (trayTab = "layers")}>Layers</button>
      </div>

      {#if trayTab === "layers"}
        <div class="set-sect">
        <label class="row-label">Projection
          <select bind:value={method} onchange={onMethodChange}>
            {#each meta?.methods ?? ["pca"] as m}<option value={m}>{m.toUpperCase()}</option>{/each}
            <option value="star">STAR ✦ (drag anchors)</option>
          </select>
        </label>
        {#if isStar}
          <div class="star-box">
            {#if normTech && starAnchors.length}
              <StarWheel
                anchors={starAnchors}
                labels={techLabels}
                {touring}
                onchange={(a) => (starAnchors = a)}
                ontour={toggleTour}
                onresetPca={() => (starAnchors = pcaAnchors())}
                onresetCircle={() => (starAnchors = circleAnchors())}
              />
            {:else}
              <span class="muted small">loading normalized samples…</span>
            {/if}
          </div>
        {/if}
      </div>

      <div class="set-sect">
        <div class="set-label"><span>Show designs as</span></div>
        <div class="seg">
          <button class:active={mapDisplay === "density"} onclick={() => { mapDisplay = "density"; mode = "pan"; }}
                  title="how many complete designs land on each spot. Click anywhere to get a real design there.">Density</button>
          <button class:active={mapDisplay === "points"} onclick={() => (mapDisplay = "points")}
                  title="every sampled design as a dot: hover for its values, click to pin it, lasso to select">Points</button>
        </div>
        <span class="muted small">
          {#if mapDisplay === "density"}
            darker = more complete designs land there, i.e. more freedom left in the
            other levers. Click the map to get the cheapest design at that spot.
          {:else}
            the sampled designs themselves. Hover one for its values, click to pin it.
          {/if}
        </span>
      </div>

      <div class="set-sect">
        <div class="set-label"><span>Overlays</span></div>
        <label class="check"><input type="checkbox" bind:checked={showOptimum} /> cost optimum ◯</label>
        <label class="check"><input type="checkbox" bind:checked={showClusters} /> region labels</label>
        <label class="check" title="the exact edge of the near-optimal space in this projection — computed by linear programs, not traced from the dots">
          <input type="checkbox" bind:checked={showCoast} /> exact boundary</label>
        {#if hasCost}
          <label class="check" title="nested outlines of what is reachable within a cost ceiling. Click a contour's label to make it your budget.">
            <input type="checkbox" bind:checked={showRings} /> cost contours</label>
        {/if}

        <label class="check" class:dis={method !== "pca"}>
          <input type="checkbox" bind:checked={showCompass} disabled={method !== "pca"} /> tech compass
        </label>
        <label class="check" class:dis={method !== "pca" || inCandidates}>
          <input type="checkbox" bind:checked={showSpokes} disabled={method !== "pca" || inCandidates} /> extreme designs
        </label>
        <label class="check" class:dis={inCandidates}>
          <input type="checkbox" bind:checked={walkOn} disabled={inCandidates} /> sampler walk
        </label>
      </div>

      <div class="set-sect">
        <!-- a lasso selects DOTS, so it only exists where dots are drawn -->
        {#if mapDisplay === "points"}
          <div class="set-label"><span>Drag mode</span></div>
          <div class="seg">
            <button class:active={mode === "pan"} onclick={() => (mode = "pan")}>Pan</button>
            <button class:active={mode === "select"} onclick={() => (mode = "select")}>Select</button>
          </div>
        {/if}
        <button class="wide" onclick={() => scatter?.reset()}>Reset view</button>
      </div>
      {:else}
        <div class="tray-head">
          <!-- a how-to while the board is empty, a count once it is not -->
          <span class="muted small">
            {#if pins.length}{pins.length} of 6 pinned
            {:else if mapDisplay === "density"}click the map for a design at that spot
            {:else}click a point (or an extreme ◇) to pin it{/if}
          </span>
          <span class="tray-actions">
            {#if pins.length}
              <button class="link" onclick={exportPins} title="download the pinned designs as CSV">csv</button>
            {/if}
            <button class="link" onclick={pinOptimum} title="pin the cost optimum">+ optimum</button>
          </span>
        </div>

      {#each pins as p, i (p.id)}
        <div
          class="card"
          role="group"
          style="--pc:{pinColors[i]}"
          onmouseenter={() => (hoverPin = i)}
          onmouseleave={() => (hoverPin = null)}
        >
          <div class="card-head">
            <span class="badge">{String.fromCharCode(65 + i)}</span>
            <span class="card-label">{p.label}</span>
            <!-- in the head, not under the radar: a row of its own per card is
                 what pushed the A→B block off the bottom of the tray -->
            <button class="mini" class:active={simPin === p.id} onclick={() => findSimilar(p)}
                    title="highlight the 250 designs closest to this one">
              {simPin === p.id ? "clear similar" : "similar"}
            </button>
            <button class="x" aria-label="unpin" onclick={() => removePin(i)}>×</button>
          </div>
          {#if p.note}<div class="card-note">{p.note}</div>{/if}
          <div class="card-body">
            <RadarGlyph
              values={techValues(p)}
              ranges={techRanges}
              labels={techLabels}
              color={pinColors[i]}
              size={92}
            />
          </div>
        </div>
      {/each}

      {#if pins.length >= 2}
        <div class="morph">
          <div class="morph-head">
            <span>path <strong>A → B</strong></span>
            <button class="mini" onclick={toggleMorph}>{morphPlaying ? "⏸" : "▶"}</button>
          </div>
          <input type="range" min="0" max="1" step="0.01" bind:value={morphT} />
          {#if morphTechValues.length}
            <div class="morph-glyph">
              <RadarGlyph
                values={morphTechValues}
                ranges={techRanges}
                labels={techLabels}
                color="var(--tick)"
                size={108}
              />
              <span class="morph-cap muted small">
                interpolated · t={morphT.toFixed(2)}
              </span>
            </div>
          {/if}
          {#if abDiff.length}
            <div class="ab-diff" title="the levers that differ most between A and B, as a share of each lever's own near-optimal range">
              <div class="ab-lead">going from A to B</div>
              {#each abDiff as d}
                <div class="ab-row">
                  <span class="ab-axis">{short(d.axis)}</span>
                  <span class="ab-bar"><i class:neg={d.d < 0} style="width:{Math.min(100, d.rel * 100).toFixed(0)}%"></i></span>
                  <span class="ab-val">{d.d > 0 ? "+" : "−"}{fmt(Math.abs(d.d))} <em>{shortUnit(unitsByAxis[d.axis])}</em></span>
                </div>
              {/each}
            </div>
          {/if}
          <span class="muted small">every point on this path is a feasible near-optimal design (convexity ✓)</span>
        </div>
      {/if}
      {/if}
    </section>
  {/if}

  <!-- Profiles: one horizontal row per technology (the rail of every view) -->
  {#if dispValues.length}
    <section class="hud panel pc-panel" data-tour="pcoords">
      <div class="pc-head">
        <span class="pc-title" title="drag along a row to filter · click it again to clear · hover for its exact range">
          Profiles · {pcFields.length} axes
          {#if inCandidates}<span class="muted">· generated</span>
          {:else if subsetActive && marginalBusy}
            <span class="busy-tag" class:still={reduceMotion}
                  title="the distributions are being re-measured over the {nActive} axes you kept — this runs on the server and takes a few seconds">
              <span class="busy-dot" aria-hidden="true"></span>recomputing distributions
            </span>
          {:else if subsetActive && marginalFailed}<span class="muted"
            title="the distribution over the {nActive} shown axes could not be measured, so these are the full-space marginals — the same shape you would see with every axis on">· full-space marginals</span>
          {/if}
        </span>
        {#if colorData}
          <!-- inline, not a floating chip: in the Coupling view a chip over the
               graph lands on the dependence matrix's own legend -->
          <span class="pc-legend" title="colored by {short(colorData.field)}">
            <span class="ramp" style="background:{markGradient(theme)}"></span>
            <span class="ramp-ends">{fmt(colorData.min)}–{fmt(colorData.max)}</span>
          </span>
        {/if}
        <span class="head-opts">
          <label class="check small" title="order rows so strongly-coupled ones (distance correlation) are adjacent">
            <input type="checkbox" bind:checked={couplingAxes} /> coupled order
          </label>
          <label class="check small" title="mark the cost optimum: a tick on each row, the dot on the facet, ◯ on the Map">
            <input type="checkbox" bind:checked={showOptimum} /> optimum
          </label>
        </span>
      </div>

      <!-- #2: the headline sits above the rows it describes, not buried below -->
      <div class="vol-slot" data-tour="consequences">
        <ConsequenceStrip
          variant="headline"
          {consequences}
          {inRegion}
          {flexBusy}
          resampling={generating}
          error={genMsg}
          {inCandidates}
          trustK={VOL_TRUST_K}
          onresample={generateNow}
          selectedCount={viewSelected?.length ?? null}
          selectionClearable={selected != null}
          budgetNote={budgetOn ? `within +${budgetPct.toFixed(1)}% of optimal` : null}
          onclearselection={clearSelection}
          onexport={exportSelection}
        />
      </div>


      <div class="pc-body" data-tour="flex">
        <ParallelCoords
          bind:this={pcoords}
          fields={pcFields}
          values={pcValues}
          colorValues={dispColorValues}
          colorCategorical={dispCategorical}
          colorMin={dispColorMin}
          colorMax={dispColorMax}
          overlay={pcOverlayOrd}
          overlayColor={pcOverlayColor}
          staticLines={pcStaticOrd}
          domainExtra={pcDomainExtraOrd}
          showViolins={true}
          flexRanges={flexCur.length ? flexCur : flexBase}
          {flexBase}
          optimum={optimumByAxis}
          units={unitsByAxis}
          {showOptimum}
          {flexFeasible}
          {flexBusy}
          marginalValues={pcMarginals}
          {marginalBusy}
          {theme}
          hotAxes={viewMode === "coupling" ? hotAxes : []}
          selected={viewSelected}
          onbrush={(rows, cons) => { selected = rows; brushConstraints = cons; simPin = null; }}
        />
      </div>

      <!-- Directly under the rows it annotates, ABOVE the key. It used to sit at
           the very bottom, below a static legend — which buried the one block
           here that responds to what you just did. -->
      <div class="lim-slot">
        <ConsequenceStrip variant="limits" {consequences} {flexBusy}
                          {price} costUnit={costMeta?.unit ?? ""} />
      </div>

      <!-- Key for the marks drawn on each row. Swatches are mini-SVGs of the real
           marks, not colour chips, because the marks differ in shape as well as
           hue (a band, a tick and a density blob read differently).
           ONE LINE, always — including with the optimum tick on, which is the
           widest case. It is `nowrap`, and the swatch/gap sizes below are set so
           all four entries fit the fixed 348 px rail; adding a fifth, or a longer
           label, will silently clip rather than wrap. The violin had a "designs"
           entry here and it was removed: it is the row's primary mark and needs no
           legend, and dropping it is what buys the optimum entry its space. -->
      <div class="pc-key">
        <span class="k" title="exact feasible range under your constraints (LP on the polytope)">
          <svg viewBox="0 0 22 10" aria-hidden="true">
            <rect x="3" y="2" width="16" height="6" fill="var(--amber-soft)" />
            <line x1="3" y1="1.5" x2="3" y2="8.5" stroke="var(--amber-line)" stroke-width="1.2" />
            <line x1="19" y1="1.5" x2="19" y2="8.5" stroke="var(--amber-line)" stroke-width="1.2" />
          </svg>feasible
        </span>
        <span class="k" title="the full near-optimal range before your constraints — only drawn once they differ">
          <svg viewBox="0 0 22 10" aria-hidden="true">
            <rect x="1" y="2" width="20" height="6" fill="var(--neutral-fill)" />
            <line x1="1" y1="1.5" x2="1" y2="8.5" stroke="var(--neutral-line)" />
            <line x1="21" y1="1.5" x2="21" y2="8.5" stroke="var(--neutral-line)" />
          </svg>full range
        </span>
        <span class="k" title="the band you dragged, and the resulting subset's distribution">
          <svg viewBox="0 0 22 10" aria-hidden="true">
            <rect x="6" y="1" width="10" height="8" rx="1"
                  fill="color-mix(in srgb, var(--accent) 18%, transparent)" stroke="var(--accent)" />
          </svg>your cut
        </span>
        {#if showOptimum}
          <span class="k" title="the cost-optimal value for this technology">
            <svg viewBox="0 0 22 10" aria-hidden="true">
              <line x1="11" y1="0.5" x2="11" y2="9.5" stroke="var(--tick)" stroke-width="2" opacity="0.85" />
            </svg>optimum
          </span>
        {/if}
      </div>

    </section>
  {/if}

  {#if tourOpen}
    <Tour steps={tourSteps} step={tourStep} onstep={gotoTourStep} onclose={endTour} />
  {/if}
</div>
{/if}

<style>
  /* Two bands: a full-width graph over a full-width Profiles panel. These four
     numbers are the whole layout — they used to be copy-pasted into .graph-region
     and .pc-panel separately (and drifted). --graph-top = topbar 16+48+16. */
  /* Profiles rail left, graph right. These four numbers are the whole layout —
     they used to be copy-pasted per rule and drifted. --graph-top = 16+48+16. */
  .stage {
    position: relative; flex: 1; min-height: 0; overflow: hidden;
    --edge: 16px; --bar-h: 60px; --graph-top: calc(var(--bar-h) + var(--edge));
    --rail-w: 348px;
    --graph-left: calc(var(--rail-w) + var(--edge) * 2);
  }

  .hud { position: absolute; z-index: 2; }
  /* Frosted glass, no cast shadow. With the drop shadow gone the only things
     separating a panel from what is behind it are the blur, the wash and the
     border — so the blur is heavy and the border does real work. `saturate` is
     what makes it read as frost rather than as a grey veil: it keeps the colour
     of whatever is underneath alive instead of washing it to neutral. */
  .panel {
    background: var(--panel-glass);
    border: 1px solid var(--b-12);
    border-radius: 16px;
    backdrop-filter: blur(22px) saturate(180%);
    -webkit-backdrop-filter: blur(22px) saturate(180%);
  }

  /* Pinned flush to the top edge and square: it is chrome, not a floating card,
     and a rounded panel inset by 16px left a strip of page showing above it that
     read as a gap once the background went flat. Overrides .panel's radius. */
  .topbar {
    top: 0; left: 0; right: 0; height: var(--bar-h); z-index: 4;
    display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 20px;
    padding: 0 22px;
    border-radius: 0;
    border-width: 0 0 1px;
  }
  .bar-right {
    display: flex; align-items: center; justify-content: flex-end; gap: 8px; min-width: 0;
  }
  /* center column keeps the view selector fixed regardless of the side text widths */
  .view-seg { flex: none; justify-self: center; }
  .view-seg button { padding: 6px 20px; font-size: 12.5px; }
  .star-box {
    display: flex; justify-content: center; padding: 4px 0;
    border: 1px dashed color-mix(in srgb, var(--accent) 25%, transparent); border-radius: 12px;
  }
  h1 { font-size: 19px; margin: 0; font-weight: 600; flex: none; letter-spacing: -0.01em; }
  .brand { display: flex; align-items: center; gap: 14px; min-width: 0; }
  /* the only thing here allowed to shrink: an uploaded polytope can have a long
     name, and it must not push the icon buttons off the bar */
  .ds-chip {
    display: flex; align-items: center; gap: 8px; min-width: 0;
    font-size: 11.5px; padding: 5px 11px; border-radius: 8px;
    background: var(--s-05); border: 1px solid var(--b-12);
    color: var(--muted); cursor: pointer; backdrop-filter: blur(6px);
  }
  .ds-chip:hover { background: var(--s-09); color: var(--fg); border-color: var(--accent); }
  .ds-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 26ch; }
  .ds-n {
    flex: none; font-variant-numeric: tabular-nums; font-size: 10px;
    padding: 0 5px; border-radius: 999px;
    background: var(--s-09); color: var(--muted);
  }
  /* subordinate to the chip on purpose — square, icon-only, no border until hover */
  .icon-btn {
    flex: none; width: 32px; height: 32px; padding: 0; border-radius: 9px;
    display: grid; place-items: center; font-size: 16px; line-height: 1;
    background: var(--s-05); border: 1px solid transparent;
    color: var(--muted); cursor: pointer;
  }
  .icon-btn:hover { background: var(--s-09); color: var(--fg); border-color: var(--b-20); }
  /* a word, not an icon: there is no glyph for "copy a link to this question"
     that reads at 16px, and it is the one bar action whose result is invisible */
  .share-btn {
    flex: none; height: 32px; padding: 0 12px; border-radius: 9px;
    font-size: 11.5px; line-height: 1; white-space: nowrap;
    background: var(--s-05); border: 1px solid transparent;
    color: var(--muted); cursor: pointer;
  }
  .share-btn:hover { background: var(--s-09); color: var(--fg); border-color: var(--b-20); }
  .share-btn.done { color: var(--accent); border-color: color-mix(in srgb, var(--accent) 50%, transparent); }
  .icon-btn.on { border-color: var(--accent); color: var(--accent); background: var(--s-05); }

  /* Anchored under its own button at the bar's right end. On the Map it opens
     over the side panel (same width, same corner) — fine for a transient panel
     the user just asked for. */
  .settings-pop {
    top: calc(var(--bar-h) + 8px); right: var(--edge); width: 264px; z-index: 7;
    display: flex; flex-direction: column; gap: 14px; padding: 14px 16px;
    max-height: calc(100% - var(--bar-h) - 24px); overflow-y: auto;
  }
  .settings-head {
    display: flex; align-items: center; justify-content: space-between;
    font-size: 13px; color: var(--fg);
  }
  .set-sect { display: flex; flex-direction: column; gap: 6px;
    border-top: 1px solid var(--rule); padding-top: 12px; }
  .set-sect:first-of-type { border-top: none; padding-top: 0; }
  .set-label { display: flex; align-items: center; justify-content: space-between;
    font-size: 10px; letter-spacing: 0.12em; text-transform: uppercase; color: var(--muted); }
  .set-actions { display: flex; gap: 8px; }
  .check.dim { font-variant-numeric: tabular-nums; }
  .range-row { flex-direction: row; align-items: center; gap: 10px; }
  .range-row input { flex: 1; accent-color: var(--accent); }
  .range-val { font-size: 12px; color: var(--fg); min-width: 16px; text-align: right; }
  .topbar-hint {
    color: var(--muted); font-size: 11.5px; text-align: right; min-width: 0;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }

  .graph-region {
    position: absolute; z-index: 1;
    top: var(--graph-top); left: var(--graph-left); right: var(--edge); bottom: var(--edge);
  }
  /* Map only: edge to edge, under the bar and the rail. The Coupling matrix must
     NOT do this — it is discrete cells, and half a column behind a panel is
     unreadable in a way a point cloud is not. */
  .graph-region.bleed { top: 0; left: 0; right: 0; bottom: 0; }
  .map-labels {
    position: absolute; z-index: 2; pointer-events: none;
    top: var(--graph-top); left: var(--graph-left); right: var(--edge); bottom: var(--edge);
  }
  /* Coupling view: matrix alone by default; when a cell is clicked the facet
     panel docks into the right half and the matrix keeps the left half. */
  .coupling-split { display: flex; gap: 14px; min-height: 0; overflow: hidden; }
  .coupling-split .cpl-matrix { flex: 1 1 100%; min-width: 0; min-height: 0; }
  .coupling-split.split .cpl-matrix { flex: 1 1 50%; }
  /* ⛶ full view: the facet takes the whole region and the matrix steps aside. */
  .coupling-split.facet-full .cpl-matrix { display: none; }
  .coupling-split.facet-full .cpl-facet { border-left: none; padding-left: 0; }
  /* facet panel: a header row (title + full view + close) above the FacetView, so
     the buttons never overlap FacetView's own controls (e.g. ⇄ swap axes). */
  .cpl-facet {
    flex: 1 1 50%; min-width: 0; min-height: 0;
    display: flex; flex-direction: column; gap: 6px;
    border-left: 1px solid var(--b-08); padding-left: 14px;
  }
  .cpl-facet-head { flex: none; display: flex; align-items: center; gap: 8px; }
  .cpl-facet-title {
    flex: 1; min-width: 0;
    font-size: 10px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--muted);
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .cpl-full {
    flex: none; font-size: 11px; padding: 3px 9px; border-radius: 7px; line-height: 1.3;
    background: var(--s-05); border: 1px solid var(--b-12);
    color: var(--muted); cursor: pointer; white-space: nowrap;
  }
  .cpl-full:hover { background: var(--s-09); border-color: var(--accent); color: var(--fg); }
  .cpl-facet-body { flex: 1; min-height: 0; position: relative; }
  /* facet shape verdict — the taxonomy's plain-language payoff, next to the
     outline it describes (see generate.py `classify_facet`) */
  .shape-tag {
    display: inline-block; margin-left: 6px; padding: 1px 7px; border-radius: 999px;
    font-size: 9.5px; letter-spacing: 0.04em; text-transform: none;
    color: var(--c); background: color-mix(in srgb, var(--c) 18%, transparent);
    border: 1px solid color-mix(in srgb, var(--c) 55%, transparent);
  }
  .shape-detail { flex: none; margin: 0; font-size: 11.5px; color: var(--fg); }
  .cpl-close {
    flex: none; display: flex; align-items: center; justify-content: center;
    width: 22px; height: 22px; border-radius: 6px; padding: 0; font-size: 12px; line-height: 1;
    background: var(--s-05); border: 1px solid var(--b-12);
    color: var(--muted); cursor: pointer;
  }
  .cpl-close:hover { background: var(--s-09); color: var(--fg); }
  .ylabel {
    text-shadow: 0 1px 6px var(--shadow-text);
    position: absolute; left: 0; top: 50%;
    transform: translateY(-50%) rotate(180deg); writing-mode: vertical-rl;
    font-size: 12px; color: var(--accent); white-space: nowrap; pointer-events: none;
  }
  .xlabel {
    text-shadow: 0 1px 6px var(--shadow-text);
    position: absolute; bottom: 0; left: 50%; transform: translateX(-50%);
    font-size: 12px; color: var(--accent); white-space: nowrap; pointer-events: none;
  }

  .tray .wide { width: 100%; margin-top: 2px; }
  /* the region resample: accent, because it is the one control in Settings that
     changes what the data IS rather than how it is shown */
  .settings-pop .wide.resample {
    width: 100%; margin-top: 4px; padding: 6px 8px; border-radius: 7px;
    font-size: 11px; line-height: 1.3; text-align: left; cursor: pointer;
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent);
    color: var(--accent);
  }
  .settings-pop .wide.resample:hover:not(:disabled) {
    background: color-mix(in srgb, var(--accent) 20%, transparent);
  }
  .settings-pop .wide.resample:disabled { opacity: 0.6; cursor: default; }
  .warn-text { color: var(--warn); }
  .row-label { gap: 6px; font-size: 11px; color: var(--muted); }
  .check { flex-direction: row; align-items: center; gap: 6px; color: var(--fg); }
  .check.dis { opacity: 0.45; }
  .data-name {
    font-size: 11px; color: var(--fg); line-height: 1.3;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .muted { color: var(--muted); }

  .seg { display: flex; }
  .seg button { flex: 1; border-radius: 0; }
  .seg button:first-child { border-radius: 6px 0 0 6px; }
  .seg button:last-child { border-radius: 0 6px 6px 0; border-left: none; }
  .seg button.active { background: var(--accent); color: var(--on-accent); border-color: var(--accent); font-weight: 600; }
  .link { background: none; border: none; color: var(--accent); cursor: pointer; padding: 0; text-decoration: underline; }

  .small { font-size: 11px; }

  .gen-banner {
    /* centred on the GRAPH, not the window — the rail takes the left third */
    top: 76px; left: calc((var(--graph-left) + 100% - var(--edge)) / 2);
    transform: translateX(-50%); z-index: 5;
    display: flex; align-items: center; gap: 14px; padding: 8px 14px; font-size: 13px;
  }
  .fill-banner {
    bottom: 44px; left: calc((var(--graph-left) + 100% - 264px - var(--edge) * 2) / 2);
    transform: translateX(-50%); z-index: 5;
    display: flex; align-items: center; gap: 12px; padding: 7px 14px;
    font-size: 12px; white-space: nowrap; border-radius: 999px;
  }
  .map-key {
    position: absolute; left: 22px; bottom: 0;
    display: flex; flex-direction: column; gap: 3px;
    font-size: 10.5px; color: var(--muted); pointer-events: auto;
    /* opaque: it sits over the boundary and contour lines in the corner */
    background: var(--panel-solid); border: 1px solid var(--b-08);
    border-radius: 8px; padding: 5px 9px;
  }
  .map-key span { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
  .map-key svg { width: 20px; height: 8px; flex: none; overflow: visible; }
  .gen-banner .dot {
    display: inline-block; width: 8px; height: 8px; border-radius: 50%;
    background: var(--accent); margin-right: 7px; box-shadow: 0 0 8px var(--accent);
  }

  /* Top-aligned with the Profiles rail and the same width as Settings, which
     opens over it. `App.TRAY_W` mirrors the width for the map inset. */
  .tray {
    top: var(--graph-top); right: var(--edge); width: 264px;
    max-height: calc(100% - var(--graph-top) - var(--edge));
    overflow-y: auto; z-index: 3;
    display: flex; flex-direction: column; gap: 12px; padding: 14px 16px;
  }
  .tray-tabs { flex: none; }
  .tray-tabs button { padding: 5px 0; font-size: 12px; }
  .tray-head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; }
  .tray-head .muted { line-height: 1.3; }
  .card {
    border: 1px solid var(--b-08); border-left: 3px solid var(--pc);
    border-radius: 10px; padding: 8px 10px;
    background: var(--s-02);
  }
  .card:hover { background: var(--s-05); }
  .card-head { display: flex; align-items: center; gap: 7px; font-size: 12px; }
  .badge {
    width: 17px; height: 17px; border-radius: 50%; background: var(--pc);
    color: var(--on-accent); font-size: 10px; font-weight: 800; line-height: 17px; text-align: center; flex: none;
  }
  .card-label { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .x { background: none; border: none; color: var(--muted); cursor: pointer; font-size: 14px; padding: 0 2px; }
  .x:hover { color: var(--danger); }
  /* the labelled radar takes the card's full width */
  .card-body { display: flex; justify-content: center; margin-top: 2px; }
  .mini {
    font-size: 11px; padding: 3px 8px; border-radius: 6px;
  }
  .mini.active { background: var(--accent); color: var(--on-accent); border-color: var(--accent); }
  .morph { display: flex; flex-direction: column; gap: 6px; border-top: 1px solid var(--rule); padding-top: 8px; }
  .morph-head { display: flex; justify-content: space-between; align-items: center; font-size: 12px; }
  .morph input[type="range"] { width: 100%; accent-color: var(--accent); }
  .morph-glyph { display: flex; flex-direction: column; align-items: center; gap: 2px; }
  .morph-cap { text-align: center; }
  .card-note { font-size: 10px; color: var(--amber); margin: 3px 0 0 24px; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .fill-banner.note { color: var(--warn); }
  .tray-actions { flex: none; display: flex; gap: 10px; font-weight: 400; font-size: 11px; white-space: nowrap; }
  .ab-diff { display: flex; flex-direction: column; gap: 3px; font-size: 10.5px; }
  .ab-lead { font-size: 9px; letter-spacing: 0.1em; text-transform: uppercase; color: var(--muted); }
  .ab-row { display: grid; grid-template-columns: 56px 1fr auto; align-items: center; gap: 7px; }
  .ab-axis { color: var(--fg); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .ab-bar { height: 5px; border-radius: 3px; background: var(--s-09); overflow: hidden; }
  .ab-bar i { display: block; height: 100%; border-radius: 3px; background: var(--accent); }
  .ab-bar i.neg { background: var(--limit); margin-left: auto; }
  .ab-val { font-variant-numeric: tabular-nums; color: var(--fg); white-space: nowrap; }
  .ab-val em { color: var(--muted); font-style: normal; font-size: 9.5px; }

  /* Profiles rail: head · constraints block · rows · consequence strip. Only the
     rows flex — everything else is intrinsic, so the plot absorbs the slack. */
  .pc-panel {
    top: var(--graph-top); left: var(--edge); bottom: var(--edge); width: var(--rail-w);
    display: flex; flex-direction: column; gap: 6px;
    padding: 14px 16px 10px;
  }
  .pc-head {
    flex: none; height: 34px; overflow: hidden;
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px;
    font-size: 11.5px; color: var(--fg);
  }
  /* The rows are the point of this panel, so everything else is trimmed to the
     smallest fixed height that still holds its content, and .pc-body takes the
     rest. The fixed heights are load-bearing — see the note below. */
  .pc-body { flex: 1; min-height: 120px; }
  /* FIXED heights, not just `flex: none`. Anything here that grows when you
     select or constrain steals height from .pc-body, which resizes the canvas and
     makes every violin jump. Overflow is handled inside each block. */
  .vol-slot {
    flex: none; height: 38px; overflow: hidden; position: relative;
    border-bottom: 1px solid var(--rule); padding-bottom: 2px;
  }
  /* No rule above it: it belongs to the rows, and a full-width border made it
     look like a separate footer block. It is indented to the rows' label gutter
     instead, which ties it to them without drawing a line. */
  .lim-slot {
    flex: none; height: 38px; overflow-y: auto; overflow-x: hidden;
    padding-left: 2px;
  }
  .lim-slot { scrollbar-width: none; }
  .lim-slot::-webkit-scrollbar { display: none; }
  /* mark key, directly under the rows it describes */
  .pc-key {
    flex: none; height: 26px; overflow: hidden;
    display: flex; flex-wrap: nowrap; align-items: center;
    gap: 9px; font-size: 10px; color: var(--muted);
    border-top: 1px solid var(--rule); padding-top: 6px;
  }
  .pc-key .k { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; flex: none; }
  .pc-key svg { width: 18px; height: 10px; flex: none; overflow: visible; }

  .pc-key {
    flex: none; height: 26px; overflow: hidden;
    display: flex; flex-wrap: nowrap; align-items: center;
    gap: 9px; font-size: 10px; color: var(--muted);
    border-top: 1px solid var(--rule); padding-top: 6px;
  }
  .pc-key .k { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; flex: none; }
  .pc-key svg { width: 18px; height: 10px; flex: none; overflow: visible; }

  .pc-title { display: flex; align-items: center; gap: 5px; min-width: 0; }
  .pc-legend { display: flex; align-items: center; gap: 5px; color: var(--muted); }
  .pc-legend .ramp { width: 44px; height: 8px; }
  .ramp-ends { font-size: 10px; font-variant-numeric: tabular-nums; }
  /* the two view options share one line and take the head's full width, so the
     head settles at two lines instead of four in a 320px rail */
  .head-opts { flex-basis: 100%; display: flex; gap: 12px; }

  /* shown for the one round-trip that checks whether a stored session is still
     alive — without it the landing page flashes before the dataset comes back */
  .restoring {
    position: fixed; inset: 0;
    display: grid; place-items: center; color: var(--muted); font-size: 14px;
  }
  .overlay {
    position: absolute; inset: 0; z-index: 1;
    display: grid; place-items: center; color: var(--muted); font-size: 14px;
  }
  .overlay.err { color: var(--danger); }

  /* OPAQUE, both themes. This read `background: var(--on-accent)f2` — token
     concatenation, which is fragile (it only parses at all because both values
     happen to be 6-digit hex) and semantically wrong: --on-accent is the *text*
     colour for accent fills, so in dark mode the tooltip was a dark GREEN card at
     95%, sitting over a dense teal point cloud that showed straight through it.
     --panel-solid is the token that actually means "an opaque panel per theme". */
  .tooltip {
    box-shadow: var(--shadow-md);
    position: absolute; pointer-events: none; z-index: 50;
    background: var(--panel-solid); border: 1px solid var(--b-20); border-radius: 8px;
    padding: 8px 10px; font-size: 11px; min-width: 150px;
    backdrop-filter: blur(3px);   /* --panel-solid is 97/98%, not 100 */
    transform: translate(14px, 14px);
    font-variant-numeric: tabular-nums;
  }
  .tooltip.flip-x { transform: translate(calc(-100% - 14px), 14px); }
  .tooltip.flip-y { transform: translate(14px, calc(-100% - 14px)); }
  .tooltip.flip-x.flip-y { transform: translate(calc(-100% - 14px), calc(-100% - 14px)); }
  .tt-title { color: var(--accent); font-weight: 600; margin-bottom: 4px; }
  .tt-row { display: flex; justify-content: space-between; gap: 14px; color: var(--fg); }
  .tt-row span:first-child { color: var(--muted); }
  /* amber, not accent: it is the same "you have limited something" language the
     flexibility bands speak, and it must not read as a view toggle */
  .budget-chip {
    flex: none; font-size: 11.5px; line-height: 1; padding: 6px 10px; border-radius: 999px;
    background: var(--amber-soft); border: 1px solid var(--amber-line);
    color: var(--amber); cursor: pointer; white-space: nowrap;
    font-variant-numeric: tabular-nums;
  }
  .budget-chip:hover { background: color-mix(in srgb, var(--amber) 22%, transparent); }
  .tt-row em { color: var(--muted); font-style: normal; font-size: 10px; }
  /* cost is a readout, not a tenth choice — ruled off from the nine above it */
  .tt-row.cost {
    margin-top: 4px; padding-top: 4px; border-top: 1px solid var(--rule);
    color: var(--amber);
  }
  .tt-row.cost span:first-child { color: var(--amber); }
  .tt-row.cost em { color: var(--muted); }

  .ramp { height: 12px; border-radius: 3px; }
</style>
