<script lang="ts">
  import { rampColor, divColor, darkInkOn } from "./colors";
  import { flipGaps, getShadow, type CornerGaps, type Dependence,
           type DependenceMetric, type FacetCategory, type ShadowPair, type Triple,
           type Staircase, type StairStep, type StairBlock } from "./api";
  import { draw } from "svelte/transition";
  import { cubicOut } from "svelte/easing";
  import { CAT, CATEGORIES, DASHED, classifyFacet, GAP_EPS_DEFAULT } from "./facets";
  import { clusterOrder } from "./cluster";

  // Pairwise dependence heatmap over the technology axes. Five readings of a pair:
  // signed Pearson (the default), distance correlation and mutual information from
  // the sampled cloud; `geom` from the exact facets; `price` from exact cost LPs.
  //
  // The COLOUR SCALE IS FIXED per metric, not stretched to the strongest cell: it
  // used to run 0..max, so a weakly coupled body (v13, max 0.34) looked exactly as
  // dramatic as a strongly coupled one (the demo, 0.90). The legend carries two
  // marks instead — the range this dataset actually covers, and what a body with
  // nothing to find (one shared budget) would read in every cell.
  //
  // A strip to the right gives each lever's own number (its average over its
  // pairs, or its solo price): on v13 those averages alone account for 89% of the
  // `geom` matrix, i.e. it reads almost as a list, and the view should say so.
  //
  // The matrix is symmetric, so instead of mirroring the numbers we use the two
  // triangles for two different reads of the same pair: the lower-left holds the
  // dependence value (color + number), the upper-right holds the exact 2-D facet
  // outline (LP shadow) — statistical coupling on one side, geometric shape on the
  // other. Axes are ordered by hierarchical clustering on the coupling values, so
  // coupled groups read as blocks on the diagonal. Click a cell to open that pair as an exact Facet —
  // this matrix is the only way into the facet view.
  let {
    dep = null,
    pairs = [],
    metric = "dcor",
    showShapes = true,
    gapEps = GAP_EPS_DEFAULT,
    activePair = null,
    triples = null,
    activeThird = null,
    staircase = null,
    showStairs = false,
    reduceMotion = false,
    theme = "dark",
    onstairs,
    ontriple,
    onpair,
    onmetric,
    onhoverpair,
  }: {
    dep?: Dependence | null;
    /** every pair with its polygon + gaps, from ONE request */
    pairs?: ShadowPair[];
    metric?: DependenceMetric;
    /** colour the upper triangle by facet shape category */
    showShapes?: boolean;
    /** materiality threshold on the corner gaps — a live control, because the
     *  classification is arithmetic over cached gaps (see facets.ts) */
    gapEps?: number;
    /** the pair whose facet is docked beside the matrix — both of its cells
     *  stay outlined, so the open facet can be traced back to where it came from */
    activePair?: { x: string; y: string } | null;
    /** three-way structure no cell of a pairwise matrix can show: null while the
     *  (lazy, cubic) sweep is still running */
    triples?: Triple[] | null;
    activeThird?: string | null;
    /** the coupling staircase (backend/app/staircase.py): null until the first
     *  poll answers; `steps` grows while its sweep runs, and the matrix draws
     *  each bracket as it lands */
    staircase?: Staircase | null;
    /** the staircase layer: axes in joining order + one bracket per size. It is a
     *  path over ALL the dataset's axes, so it is drawable only while every one
     *  of them is shown — hide an axis and the nesting breaks. */
    showStairs?: boolean;
    reduceMotion?: boolean;
    /** only the diverging ramp's NEUTRAL follows it (see colors.ts:divColor) */
    theme?: "dark" | "light";
    onstairs?: (on: boolean) => void;
    ontriple?: (t: Triple) => void;
    onpair?: (x: string, y: string) => void;
    /** the pair under the cursor (or null), so the host can light up the two
     *  matching Profiles rows */
    onhoverpair?: (pair: string[] | null) => void;
    onmetric?: (m: DependenceMetric) => void;
  } = $props();

  const SHORT: Record<string, string> = {
    photovoltaics: "PV", wind_offshore: "wind-off", wind_onshore: "wind-on",
    electrolysis: "electro", net_present_cost: "cost",
  };
  const short = (s: string) => SHORT[s] ?? s;

  const LABELS: Record<DependenceMetric, string> = {
    pearson: "Pearson correlation", dcor: "distance correlation", mi: "mutual information",
    geom: "excluded area (exact)", price: "extra cost together (exact)",
  };

  const rawAxes = $derived(dep?.axes ?? []);
  // `geom` is absent on an older backend, and null when the facet sweep was
  // truncated; `price` is null without cost data — the button simply is not offered.
  const metricsAvailable = $derived<DependenceMetric[]>([
    "pearson", "dcor", "mi",
    ...(dep?.geom ? ["geom" as const] : []),
    ...(dep?.price ? ["price" as const] : []),
  ]);

  // ---- price: what scaling levers up costs (generate.pair_prices) ----
  // The diagonal carries each lever's SOLO price and a cell the REMAINDER: what
  // the two cost together beyond what they cost apart. In shares of the cost
  // allowance here; shown as points of cost premium (× slack).
  let priceLevel = $state(1);
  const price = $derived(dep?.price ?? null);
  const lvl = $derived(price ? Math.min(priceLevel, price.levels.length - 1) : 0);
  const slack = $derived(price?.slack_pct ?? 0);
  const lvlPct = $derived(price ? Math.round(price.levels[lvl] * 100) : 0);
  const priceInter = $derived.by<number[][]>(() => {
    if (!price) return [];
    const S = price.solo[lvl], P = price.pair[lvl];
    return P.map((row, i) => row.map((pv, j) => {
      const a = S[i], b = S[j];
      return i === j ? 0 : pv == null || a == null || b == null ? NaN : pv - a - b;
    }));
  });

  const rawMatrix = $derived<number[][]>(
    !dep ? [] : metric === "price" ? priceInter
      : (dep[metric as Exclude<DependenceMetric, "price">] ?? dep.pearson));
  // Pearson and price carry a SIGN; their size is the magnitude. NaN is a pair
  // that cannot be had together at all (price only).
  const signed = $derived(metric === "pearson" || metric === "price");
  const mag = (v: number) => (signed ? Math.abs(v) : v);
  // for ORDERING the axes an impossible pair counts as the strongest there is
  const strength = (v: number) => (Number.isNaN(v) ? 1 : mag(v));

  // How Pearson and distance correlation rank this dataset's pairs against each
  // other (Spearman of |r| vs dCor). The Pearson tooltip used to say "near-useless
  // here"; measured, the two agree at 0.97 on v13 and 0.95 on the demo. It is
  // computed live so an uploaded polytope gets ITS answer, not v13's.
  const rankAgree = $derived.by<number | null>(() => {
    if (!dep || dep.axes.length < 4) return null;
    const a: number[] = [], b: number[] = [];
    for (let i = 0; i < dep.axes.length; i++)
      for (let j = i + 1; j < dep.axes.length; j++) {
        a.push(Math.abs(dep.pearson[i][j])); b.push(dep.dcor[i][j]);
      }
    const rank = (x: number[]) => {
      const o = x.map((v, i) => [v, i]).sort((p, q) => p[0] - q[0]);
      const r = new Array<number>(x.length);
      o.forEach(([, i], k) => (r[i] = k));
      return r;
    };
    const ra = rank(a), rb = rank(b), m = (a.length - 1) / 2;
    let num = 0, da = 0, db = 0;
    for (let k = 0; k < a.length; k++) {
      num += (ra[k] - m) * (rb[k] - m); da += (ra[k] - m) ** 2; db += (rb[k] - m) ** 2;
    }
    return da && db ? num / Math.sqrt(da * db) : null;
  });
  // What each metric is measured ON, and what its colours mean. The exact ones
  // are a different KIND of claim, not a different estimator, so the toggle says so.
  const metricHint = (m: DependenceMetric): string => {
    if (m === "pearson") {
      const r = rankAgree;
      return "measured on the sampled cloud · linear, and the only cloud metric with a sign: "
        + "blue = more of one goes with less of the other, orange = they move together."
        + (r == null ? "" : r >= 0.8
          ? ` On this dataset it ranks the pairs like distance correlation does (rank agreement ${r.toFixed(2)}).`
          : ` On this dataset it and distance correlation rank the pairs differently (rank agreement ${r.toFixed(2)}) — check dcor for coupling a straight line misses.`);
    }
    if (m === "dcor") return "measured on the sampled cloud · 0 iff independent, also catches coupling a straight line misses · no sign";
    if (m === "mi") return "measured on the sampled cloud · k-NN estimate in nats, unbounded, so its scale ends at this dataset's strongest pair";
    if (m === "geom") return "computed from the exact facets, no sampling · the share of the two axes' "
      + "possible combinations that is ruled out. A different question from the cloud "
      + "metrics: it asks what is POSSIBLE, they ask how the designs are DISTRIBUTED.";
    return "exact cost LPs, no sampling · what it costs to hold levers at or above a share of their "
      + "range. Diagonal: one lever alone. Cells: what two cost together BEYOND what they cost "
      + "apart (blue) or less than that (orange); ✕ = not possible together at any allowed cost. "
      + "Raising only — what it costs to LOWER a lever is not shown.";
  };

  // ---- the coupling staircase ----
  // The tightest combination of every size, grown one lever at a time (see
  // backend/app/staircase.py). With the layer on, the axes go into JOINING order
  // and every step is framed by a bracket growing from the top-left corner.
  const stairsUsable = $derived.by(() => {
    const st = staircase;
    if (!st || st.status === "unavailable" || st.status === "error") return false;
    if (st.axes.length !== rawAxes.length) return false;
    const on = new Set(rawAxes);
    return st.axes.every((a) => on.has(a));
  });
  const stairsOn = $derived(showStairs && stairsUsable);
  const stairSteps = $derived<StairStep[]>(stairsOn && staircase ? staircase.steps : []);
  const stairSecond = $derived(stairsOn && staircase ? staircase.second : null);
  const stairsTitle = $derived.by(() => {
    const st = staircase;
    if (!st) return "the coupling staircase is being prepared…";
    if (st.status === "unavailable") return `no staircase: ${st.reason ?? "unavailable"}`;
    if (st.status === "error") return `the staircase sweep failed: ${st.error ?? "error"}`;
    if (!stairsUsable) return "show every axis to draw the staircase — it is a path over all of them";
    const base = "the tightest combination of each size, grown one lever at a time — "
      + "axes in joining order, one bracket per size";
    return st.status === "running"
      ? `${base} · still building (${st.steps.length} of ${st.axes.length - 1} brackets)` : base;
  });

  // Axis order: hierarchical clustering on the coupling values (see cluster.ts).
  // Keyed on the currently-shown metric, so the matrix re-clusters when you switch
  // dcor/MI/Pearson, and on the enabled axes, so it re-clusters on a toggle.
  // With the staircase on it is the joining order instead: the levers the sweep
  // has placed so far, then the rest in cluster order — so while the sweep runs
  // the matrix visibly re-sorts itself as each lever joins the core.
  const order = $derived.by(() => {
    const cl = clusterOrder(rawMatrix.map((row) => row.map(strength)));
    if (!stairsOn || !staircase) return cl;
    const placed = staircase.order.map((a) => rawAxes.indexOf(a)).filter((i) => i >= 0);
    const seen = new Set(placed);
    return [...placed, ...cl.filter((i) => !seen.has(i))];
  });
  const axes = $derived(order.map((i) => rawAxes[i]));
  const matrix = $derived.by(() => order.map((i) => order.map((j) => rawMatrix[i][j])));
  // ---- the colour scale: FIXED per metric, never stretched to the data ----
  // Every bounded metric is drawn on its whole theoretical range (0..1, or −1..+1
  // for the signed ones), so a colour means the same value on every dataset. Only
  // MI, which has no upper bound, still ends at the strongest pair (and says so).
  // A square-root position spreads the weak end, where real matrices live — on a
  // linear 0..1 scale v13's 0.00–0.36 would be eight shades of purple — and the
  // legend is drawn linear in VALUE, so the compression is visible, not hidden.
  const GAMMA = 0.5;
  const offDiag = $derived.by(() => {
    const out: number[] = [];
    for (let i = 0; i < matrix.length; i++)
      for (let j = 0; j < matrix.length; j++)
        if (i !== j && Number.isFinite(matrix[i][j])) out.push(matrix[i][j]);
    return out;
  });
  const dataLo = $derived(offDiag.length ? Math.min(...offDiag) : 0);
  const dataHi = $derived(offDiag.length ? Math.max(...offDiag) : 0);
  const domHi = $derived(metric === "mi" ? (Math.max(dataHi, 0) || 1) : 1);
  const domLo = $derived(signed ? -domHi : 0);
  /** position on the ramp: 0..1, or −1..+1 for a signed metric */
  const pos = (v: number) => {
    const u = Math.max(-1, Math.min(1, v / domHi));
    return Math.sign(u) * Math.pow(Math.abs(u), GAMMA);
  };
  // Blue = the two COMPETE, orange = they GO TOGETHER (colors.ts:divColor takes
  // negative = compete). A negative correlation competes; so does a pair that
  // costs MORE together, hence the flipped sign for price.
  const NA_FILL = "var(--s-05)";
  // Below this a signed value has no sign worth colouring, and the cell takes the
  // neutral midpoint. For Pearson it is the sampling noise of the estimate (two
  // standard errors, 2/√n): the square-root scale would otherwise paint a +0.01
  // and a −0.01 in opposite hues, i.e. draw noise as structure. For price (exact)
  // it is the rounding of the number printed in the cell, which reads "0".
  const quiet = $derived(metric === "pearson" ? (dep?.n ? 2 / Math.sqrt(dep.n) : 0)
    : metric === "price" ? 0.05 / (slack || 1) : 0);
  const fillOf = (v: number): string =>
    Number.isNaN(v) ? NA_FILL
      : signed && Math.abs(v) < quiet ? divColor(0, theme)
      : metric === "price" ? divColor(-pos(v), theme)
      : metric === "pearson" ? divColor(pos(v), theme)
      : rampColor(pos(v));
  const legendGradient = $derived.by(() => {
    const N = 24, cols: string[] = [];
    for (let k = 0; k <= N; k++) cols.push(fillOf(domLo + ((domHi - domLo) * k) / N));
    return `linear-gradient(90deg, ${cols.join(", ")})`;
  });
  /** where a value sits along the legend, in percent (the legend is linear) */
  const lx = (v: number) => Math.max(0, Math.min(1, (v - domLo) / (domHi - domLo))) * 100;
  // the reference mark: one shared budget alone (for price: the two simply add)
  const baseline = $derived<number | null>(
    metric === "price" ? 0 : (dep?.baseline?.[metric] ?? null));
  const legendLo = $derived(metric === "price" ? `−${+slack.toFixed(1)}` : signed ? "−1" : "0");
  const legendHi = $derived(metric === "price" ? `+${+slack.toFixed(1)} pts`
    : signed ? "+1" : domHi === 1 ? "1" : domHi.toFixed(2));
  const legendTitle = $derived(
    `${LABELS[metric]} · the scale is fixed${metric === "mi" ? " at this dataset's strongest pair (MI has no upper bound)" : ", the same on every dataset"}`
    + ` · the bar under it is the range this dataset covers (${fmtAny(dataLo)} to ${fmtAny(dataHi)})`
    + (baseline == null ? "" : metric === "price"
      ? " · the tick is where two prices simply add"
      : ` · the tick (${fmtAny(baseline)}) is what one shared budget alone would give every pair`));

  // ---- one number per lever, in a strip to the right of the matrix ----
  // The average of a lever's cells over its pairs — or, for price, its solo price.
  const lever = $derived.by<number[]>(() => axes.map((_, i) => {
    if (metric === "price") return price?.solo[lvl][order[i]] ?? NaN;
    let sum = 0, k = 0;
    for (let j = 0; j < matrix.length; j++)
      if (j !== i && Number.isFinite(matrix[i][j])) { sum += mag(matrix[i][j]); k++; }
    return k ? sum / k : NaN;
  }));
  const leverMax = $derived(Math.max(0, ...lever.filter(Number.isFinite)) || 1);
  // How much of the matrix those per-lever numbers account for on their own: R² of
  // the best fit cell ≈ score(row) + score(column) (closed form on a complete
  // matrix). Near 1 the matrix is really a LIST; low, and it is genuinely pairwise.
  const explained = $derived.by<number | null>(() => {
    const n = matrix.length;
    if (metric === "price" || n < 4) return null;
    const M = matrix.map((row) => row.map(mag));
    const r = M.map((row, i) => row.reduce((acc, v, j) => (j === i ? acc : acc + v), 0));
    const A = r.reduce((x, y) => x + y, 0) / (2 * n - 2);
    const a = r.map((ri) => (ri - A) / (n - 2));
    let sse = 0, sst = 0, mean = 0, cnt = 0;
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) { mean += M[i][j]; cnt++; }
    mean /= cnt;
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      sse += (M[i][j] - a[i] - a[j]) ** 2; sst += (M[i][j] - mean) ** 2;
    }
    return sst > 1e-12 ? Math.max(0, 1 - sse / sst) : null;
  });
  // Keep the sign at the top of the range: with Pearson selected, -0.997 must not
  // print as "1" (a perfect trade-off read as a perfect co-movement).
  const fmt = (v: number) =>
    Math.abs(v) >= 0.995
      ? (v < 0 ? "-1" : "1")
      : v.toFixed(2).replace(/^0/, "").replace(/^-0/, "-");
  // for prose (legend tooltip, captions): a plain signed number
  function fmtAny(v: number): string {
    if (metric === "price") return pts(v);
    return v.toFixed(2).replace("-", "−");
  }
  // price: a share of the allowance as points of cost premium, signed
  const pts = (share: number) => {
    const x = share * slack;
    return Math.abs(x) < 0.05 ? "0" : (x > 0 ? "+" : "−") + Math.abs(x).toFixed(1);
  };
  const premium = (share: number | null | undefined) => {
    if (share == null || Number.isNaN(share)) return "✕";
    const x = share * slack;
    return x < 0.05 ? "0%" : `${x.toFixed(x >= 9.95 ? 0 : 1)}%`;
  };
  /** the text inside a lower-triangle cell */
  const cellText = (v: number) => (metric === "price" ? (Number.isNaN(v) ? "✕" : pts(v)) : fmt(v));

  // Only triples whose three axes are all shown, and only the ones that matter:
  // below ~5% the effect is within what a 24-direction polygon can resolve.
  const TRIPLE_MIN = 0.05, TRIPLE_SHOWN = 5;
  const shownTriples = $derived.by(() => {
    if (!triples) return null;
    const on = new Set(rawAxes);
    return triples.filter((t) => t.joint >= TRIPLE_MIN && on.has(t.x) && on.has(t.y) && on.has(t.z));
  });
  const tripleOpen = (t: Triple) => isOpen(t.x, t.y) && activeThird === t.z;

  let hover = $state<{ i: number; j: number } | null>(null);
  function setHover(h: { i: number; j: number } | null) {
    hover = h;
    onhoverpair?.(h && h.i !== h.j ? [axes[h.i], axes[h.j]] : null);
  }
  // a lever on its own: a bar of the strip under the cursor, or (price) its
  // diagonal cell, which holds the same lever's solo price
  let stripHover = $state<number | null>(null);
  function setStripHover(i: number | null) {
    stripHover = i;
    onhoverpair?.(i == null ? null : [axes[i]]);
  }
  const leverFocus = $derived<number | null>(
    stripHover ?? (metric === "price" && hover && hover.i === hover.j ? hover.i : null));
  const isOpen = (a: string, b: string) =>
    !!activePair && ((activePair.x === a && activePair.y === b)
                  || (activePair.x === b && activePair.y === a));

  // A bracket under the cursor (or pinned by a click): the square it frames is
  // lit, everything outside it recedes, and its levers light up in the Profiles
  // rail through the same channel a hovered cell uses.
  type StairPick = { kind: "step" | "block"; i: number };
  const pick = (kind: "step" | "block", i: number): StairPick => ({ kind, i });
  const samePick = (a: StairPick | null, b: StairPick | null) =>
    !!a && !!b && a.kind === b.kind && a.i === b.i;
  let stairHover = $state<StairPick | null>(null);
  let stairPin = $state<StairPick | null>(null);
  const stairFocus = $derived(stairHover ?? stairPin);
  const stairSq = $derived.by(() => {
    const f = stairFocus;
    if (!f) return null;
    if (f.kind === "step") {
      const st = stairSteps[f.i];
      return st ? { lo: 0, hi: st.size - 1, set: st.set } : null;
    }
    const bl = stairSecond?.steps[f.i];
    return bl ? { lo: bl.lo, hi: bl.hi, set: bl.set } : null;
  });
  function setStairHover(h: StairPick | null) {
    stairHover = h;
    const f = h ?? stairPin;
    const st = f ? (f.kind === "step" ? stairSteps[f.i] : stairSecond?.steps[f.i]) : null;
    onhoverpair?.(st ? st.set : null);
  }
  const dimCell = (i: number, j: number) =>
    !!stairSq && !(i >= stairSq.lo && i <= stairSq.hi && j >= stairSq.lo && j <= stairSq.hi);
  const hotLever = (a: string) => !!stairSq && stairSq.set.includes(a);
  // the layer off (or the dataset swapped under it): nothing stays pinned
  $effect(() => { if (!stairsOn) { stairPin = null; stairHover = null; } });

  const pct = (v: number) => Math.round(v * 100) + "%";
  // the number in a diagonal cell: the share of the box of all levers from the
  // corner down to this one that no feasible design reaches (step p−1 ends here)
  const diagLabel = (p: number): string | null => {
    const st = stairSteps[p - 1];
    return st && st.size === p + 1 ? pct(st.share) : null;
  };
  const stairAria = (st: StairStep | StairBlock) =>
    `${st.set.map(short).join(", ")}: ${pct(st.share)} of their box unreachable`;
  // the two caption lines: the focused bracket's numbers, else the layer's state
  const stairText = $derived.by(() => {
    const stc = staircase;
    if (!stairsOn || !stc) return null;
    const f = stairFocus;
    if (f) {
      const st = f.kind === "step" ? stairSteps[f.i] : stairSecond?.steps[f.i];
      if (!st) return null;
      const k = st.size;
      const se = st.exact ? "" : ` (±${(st.share_se * 100).toFixed(1)})`;
      const tail = ` · ${pct(st.share)} of their box unreachable${se}`
        + (st.reach != null ? ` · beyond its parts ${st.reach.toFixed(2)}` : " · beyond its parts: not measured");
      const parts = [`at most ${st.sum_max.toFixed(1)} of ${k} at full scale`,
                     `all ${k} at ${pct(st.common)} at once`];
      if ("margin" in st && st.margin && st.joined) {
        const m = st.margin;
        const tone = m.value >= 0.03 && m.value >= 3 * m.se ? "clear"
          : m.value >= 0.01 && m.value >= 2 * m.se ? "narrow" : "a coin toss";
        parts.push(`${short(st.joined)} joined by ${(m.value * 100).toFixed(1)} points over ${short(m.runner_up)} (${tone})`);
      } else if (f.kind === "block") {
        parts.push(`the second staircase, anchored at ${short(stairSecond?.anchor ?? "")}`);
      }
      return { head: st.set.map(short).join(" + "), tail, l2: parts.join(" · ") };
    }
    if (stc.status === "running")
      return { head: "staircase", tail: ` · building: ${stc.phase}…`,
               l2: `${stc.steps.length} of ${stc.axes.length - 1} brackets placed · hover a bracket for its numbers` };
    const sec = stc.second
      ? `second staircase: ${stc.second.steps[stc.second.steps.length - 1].set.map(short).join(" + ")}`
      : (stc.second_note ?? "");
    return { head: "staircase", tail: " · the tightest combination of each size, grown one lever at a time · hover a bracket",
             l2: `heavier bracket = the newest lever adds more beyond its parts · ${sec}` };
  });

  // ---- heatmap geometry ----
  // GUT is the label gutter on the left/top. The SAME gutter is added on the right
  // and bottom so the cell block is centred inside the viewBox — without it the
  // block sits off to the right of centre by half the gutter, which reads as the
  // whole matrix being pushed sideways in its panel.
  const CELL = 34;
  const GUT = 48;
  const cx = (j: number) => GUT + j * CELL;   // cell left edge
  const size = $derived(GUT * 2 + axes.length * CELL);
  // the per-lever strip lives in the right gutter (which exists anyway, to keep
  // the cell block centred): a bar, then its number — or, for price, a bar in a
  // track as long as the whole cost allowance
  const LV_X = 5;
  const lvW = $derived(metric === "price" ? GUT - 12 : 20);
  const barW = (i: number) => {
    const v = lever[i];
    if (!Number.isFinite(v) || v <= 0) return 0;
    return Math.max(1, lvW * Math.min(1, metric === "price" ? v : v / leverMax));
  };
  // A bracket runs along the 1 px gap between cells. `edge(k)` is the line
  // between cell k−1 and cell k; the core step of size k is the L from the top
  // edge down the right side of the k×k block and back along its bottom, and a
  // block of the second staircase is the mirror L anchored at its far corner.
  const edge = (k: number) => cx(k) - 0.5;
  const stepPath = (k: number) =>
    `M${edge(k)},${edge(0)} L${edge(k)},${edge(k)} L${edge(0)},${edge(k)}`;
  const blockPath = (lo: number, hi: number) =>
    `M${edge(lo)},${edge(hi + 1)} L${edge(lo)},${edge(lo)} L${edge(hi + 1)},${edge(lo)}`;
  // weight = what the newest lever adds beyond its parts; unmeasured = a hairline
  const bw = (reach: number | null) => (reach == null ? 1.2 : 1 + 4.5 * Math.min(1, reach));

  // ---- upper-right triangle: exact 2-D facet outlines (LP shadows) ----
  // Fetch each pair's shadow polygon once and scale it into a local 0..27 box so
  // it can be positioned with a translate (independent of where the axes end up if
  // the seriation reorders them). Keyed by axis-pair name, not cell index, so a
  // reorder reuses cached shapes instead of drawing them in the wrong cell.
  function miniPath(poly: number[][], lo: number, hi: number): string {
    const xs = poly.map((q) => q[0]), ys = poly.map((q) => q[1]);
    const mnx = Math.min(...xs), mxx = Math.max(...xs);
    const mny = Math.min(...ys), mxy = Math.max(...ys);
    const px = (v: number) => (mxx === mnx ? (lo + hi) / 2 : lo + ((v - mnx) / (mxx - mnx)) * (hi - lo));
    const py = (v: number) => (mxy === mny ? (lo + hi) / 2 : hi - ((v - mny) / (mxy - mny)) * (hi - lo));
    return "M" + poly.map((q) => `${px(q[0]).toFixed(1)},${py(q[1]).toFixed(1)}`).join("L") + "Z";
  }
  // Everything below is derived from the ONE batched `pairs` response. The matrix
  // used to fire a getShadow per pair — 36 requests at 9 axes, 276 at the 24-axis
  // cap. `pending` pairs (build budget ran out) are the only ones fetched singly.
  //
  // The API returns each pair once in canonical axis order; a cell may need it as
  // (column, row), so the polygon is transposed and LR/UL swapped when it does.
  const byPair = $derived.by(() => {
    const m = new Map<string, { poly: number[][] | null; gaps: CornerGaps | null }>();
    for (const p of pairs) {
      if (p.polygon) m.set(`${p.x}|${p.y}`, { poly: p.polygon, gaps: p.corner_gaps ?? null });
      if (p.polygon) {
        m.set(`${p.y}|${p.x}`, {
          poly: p.polygon.map((q) => [q[1], q[0]]),
          gaps: p.corner_gaps ? flipGaps(p.corner_gaps) : null,
        });
      }
    }
    return m;
  });

  let lateGaps = $state<Record<string, CornerGaps>>({});
  let latePaths = $state<Record<string, string>>({});
  const facetGaps = $derived.by(() => {
    const out: Record<string, CornerGaps> = { ...lateGaps };
    for (const [k, v] of byPair) if (v.gaps) out[k] = v.gaps;
    return out;
  });
  const facetPaths = $derived.by(() => {
    const out: Record<string, string> = { ...latePaths };
    for (const [k, v] of byPair) if (v.poly) out[k] = miniPath(v.poly, 4, 29);
    return out;
  });

  // fallback for pairs the build budget didn't reach
  const lateReq = new Set<string>();
  $effect(() => {
    for (const p of pairs) {
      if (!p.pending) continue;
      const key = `${p.x}|${p.y}`;
      if (lateReq.has(key)) continue;
      lateReq.add(key);
      getShadow(p.x, p.y, [])
        .then((sh) => {
          if (!sh.polygon?.length) return;
          const flip = sh.polygon.map((q) => [q[1], q[0]]);
          latePaths = { ...latePaths, [key]: miniPath(sh.polygon, 4, 29),
                        [`${p.y}|${p.x}`]: miniPath(flip, 4, 29) };
          if (sh.corner_gaps) {
            lateGaps = { ...lateGaps, [key]: sh.corner_gaps,
                         [`${p.y}|${p.x}`]: flipGaps(sh.corner_gaps) };
          }
        })
        .catch(() => lateReq.delete(key));
    }
  });

  // ---- shape taxonomy ----
  // Labels are derived here from the cached gaps rather than taken from the
  // backend, so moving the threshold re-classifies instantly with no refetch.
  const shapeOf = (x: string, y: string) =>
    classifyFacet(facetGaps[`${x}|${y}`], x, y, gapEps);
  const CAT_ORDER = CATEGORIES;
  const catCounts = $derived.by(() => {
    const c = {} as Record<string, number>;
    for (const k of Object.keys(facetGaps)) {
      const [x, y] = k.split("|");
      // each unordered pair is keyed both ways; count it once
      if (x > y) continue;
      c[classifyFacet(facetGaps[k], x, y, gapEps).category] =
        (c[classifyFacet(facetGaps[k], x, y, gapEps).category] ?? 0) + 1;
    }
    return c;
  });
  const isDashed = (c: string) => DASHED.includes(c as never);
  // The four hued categories always get a key (the taxonomy should be legible
  // even where a category happens not to occur); the two dashed ones appear only
  // when the current threshold actually produces them, so v13 — where neither
  // ever occurs — keeps the legend it had.
  const shownCats = $derived(
    CAT_ORDER.filter((c) => !isDashed(c) || (catCounts[c] ?? 0) > 0));

  // click a legend chip to isolate that category; click again to clear
  let focusCat = $state<FacetCategory | null>(null);
  let explain = $state(false);
  // Each diagram is the unit square with the named corner(s) cut off — the same
  // geometry the classifier measures, so the picture IS the definition.
  const DIAGRAM: Record<string, string> = {
    tradeoff:     "M2,22 L2,2 L14,2 L22,12 L22,22 Z",
    dependency:   "M2,22 L2,2 L22,2 L22,12 L12,22 Z",
    at_least_one: "M2,12 L2,2 L22,2 L22,22 L12,22 Z",
    independent:  "M2,22 L2,2 L22,2 L22,22 Z",
    // the diagonals: band cuts LL+UR (sum pinned), locked cuts UL+LR (difference)
    band:         "M2,2 L12,2 L22,12 L22,22 L12,22 L2,12 Z",
    locked:       "M12,2 L22,2 L22,12 L12,22 L2,22 L2,12 Z",
  };
</script>

<div class="dep">
  <div class="grid-wrap">
    <div class="head">
      <span class="title">pairwise dependence</span>
      <!-- legend inline, not in a side column: a rail beside the matrix pushed it
           off-centre, and it only ever held this one ramp -->
      <!-- A FIXED scale, with two marks: the stretch of it this dataset actually
           covers (the bar underneath) and what one shared budget alone would give
           every pair (the tick). Without them a weakly coupled matrix and a
           strongly coupled one look the same. -->
      <span class="legend" title={legendTitle}>
        <span class="muted small">{legendLo}</span>
        <span class="ramp" style="background:{legendGradient}">
          {#if offDiag.length}
            <i class="lg-range" style="left:{lx(dataLo)}%; width:{Math.max(1.5, lx(dataHi) - lx(dataLo))}%"></i>
          {/if}
          {#if baseline != null}<i class="lg-tick" style="left:{lx(baseline)}%"></i>{/if}
        </span>
        <span class="muted small">{legendHi}</span>
      </span>
      <span class="metric-toggle">
        {#each metricsAvailable as m}
          <button class:active={metric === m} title={metricHint(m)}
                  onclick={() => onmetric?.(m)}>{m}</button>
        {/each}
      </span>
      {#if metric === "price" && price}
        <!-- how far each lever is scaled up: at or above this share of its range -->
        <span class="metric-toggle" role="group" aria-label="how far each lever is scaled up"
              title="price each lever at or above this share of its own exact range">
          {#each price.levels as f, li}
            <button class:active={lvl === li} onclick={() => (priceLevel = li)}>≥{Math.round(f * 100)}%</button>
          {/each}
        </span>
      {/if}
      <!-- the staircase layer: joining order + one bracket per size. Disabled while
           an axis is hidden (the staircase is a path over all of them) and until
           the sweep has answered at least once. -->
      <button class="stairs" class:active={stairsOn} class:still={reduceMotion}
              disabled={!stairsUsable} title={stairsTitle} aria-pressed={stairsOn}
              onclick={() => onstairs?.(!showStairs)}>
        <span class="stairs-glyph" aria-hidden="true"></span>staircase{#if staircase?.status === "running"}<i class="dot" aria-hidden="true"></i>{/if}
      </button>
    </div>

    {#if dep && matrix.length}
      <svg class="heat" viewBox="0 0 {size} {size}" preserveAspectRatio="xMidYMid meet">
        {#each axes as a, i (a)}
          <!-- column labels (top, rotated) and row labels. Each sits in a moving
               group keyed by its axis, so a re-order — a metric switch, the staircase
               going on or off, a new step landing — slides the label to its new slot
               instead of swapping the text in place. -->
          <g class="mv" transform="translate({cx(i)}, 0)">
            <text class="lab" class:hot={hover?.j === i || hotLever(a)} x="17" y={GUT - 8} transform="rotate(-45 17 {GUT - 8})">{short(a)}</text>
          </g>
          <g class="mv" transform="translate(0, {cx(i)})">
            <text class="lab row" class:hot={hover?.i === i || hotLever(a)} x={GUT - 6} y="21">{short(a)}</text>
          </g>
        {/each}
        {#each axes as a, i (a)}
          {#each axes as b, j (b)}
            {@const v = matrix[i][j]}
            {@const isDiag = i === j}
            {@const isUpper = i < j}
            {@const dim = dimCell(i, j)}
            {@const fill = isDiag || isUpper ? "" : fillOf(v)}
            <g class="mv" transform="translate({cx(j)}, {cx(i)})">
              <rect
                x="0" y="0" width={CELL - 1} height={CELL - 1} rx="3"
                class="cell" class:diag={isDiag} class:hot={hover && hover.i === i && hover.j === j}
                class:open={!isDiag && isOpen(a, b)}
                fill={isDiag ? "var(--s-03)"
                  : isUpper ? (showShapes ? CAT[shapeOf(b, a).category].color + "1f"
                                          : "var(--s-02)")
                  : fill}
                class:faded={dim || (showShapes && isUpper && focusCat !== null
                  && shapeOf(b, a).category !== focusCat)}
                role="button" tabindex="-1"
                aria-label="{short(a)} vs {short(b)}"
                onpointerenter={() => setHover({ i, j })}
                onpointerleave={() => setHover(null)}
                onclick={() => !isDiag && onpair?.(b, a)}
                onkeydown={(e) => { if (!isDiag && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onpair?.(b, a); } }}
              ></rect>
              {#if isDiag}
                {#if stairsOn && diagLabel(i)}
                  <!-- the staircase's number: the share of the box of every lever
                       from the corner down to this one that no design reaches -->
                  <text class="stair-lab" class:faded={dim} x="16.5" y="21" pointer-events="none">{diagLabel(i)}</text>
                {:else if metric === "price" && !stairsOn}
                  <!-- the lever's own price: the cost premium of holding it at the
                       chosen level, alone. The cells are what is left after it. -->
                  <text class="stair-lab" class:faded={dim} x="16.5" y="21" pointer-events="none">{premium(lever[i])}</text>
                {/if}
              {:else if isUpper}
                {#if facetPaths[`${b}|${a}`]}
                  {@const cat = showShapes ? shapeOf(b, a).category : "unknown"}
                  <path d={facetPaths[`${b}|${a}`]}
                        class="facet-mini"
                        class:dashed={cat === "band" || cat === "locked"}
                        class:faded={dim || (showShapes && focusCat !== null && cat !== focusCat)}
                        fill="{showShapes ? CAT[cat].color : '#2dd4bf'}26"
                        stroke={showShapes ? CAT[cat].color : '#2dd4bf'}
                        pointer-events="none" />
                {/if}
              {:else}
                <text class="val" class:dark={darkInkOn(fill)} class:na={Number.isNaN(v)} class:faded={dim}
                      x="16.5" y="21" pointer-events="none">{cellText(v)}</text>
              {/if}
            </g>
          {/each}
        {/each}
        <!-- One number per lever: its average over its pairs (or its solo price).
             Each bar rides the same moving group as its row, so it follows a
             re-order; the wide transparent rect is the hover target. -->
        <text class="lab lv-head" x={cx(axes.length) + LV_X + 12} y={GUT - 8}
              transform="rotate(-45 {cx(axes.length) + LV_X + 12} {GUT - 8})">{metric === "price" ? "alone" : "average"}</text>
        {#each axes as a, i (a)}
          <g class="mv" transform="translate({cx(axes.length) + LV_X}, {cx(i)})">
            {#if metric === "price"}<rect class="lv-track" x="0" y="12" width={lvW} height="9" rx="2" />{/if}
            <rect class="lv-bar" class:cost={metric === "price"} class:hot={leverFocus === i}
                  x="0" y="12" width={barW(i)} height="9" rx="2" />
            {#if metric !== "price" && Number.isFinite(lever[i])}
              <text class="lv-num" class:hot={leverFocus === i} x={barW(i) + 3} y="20">{fmt(lever[i])}</text>
            {/if}
            <rect class="lv-hit" x={-LV_X + 1} y="0" width={GUT - 2} height={CELL - 1}
                  role="img" aria-label="{short(a)}: {metric === 'price' ? `alone ${premium(lever[i])}` : `average ${fmt(lever[i])}`}"
                  onpointerenter={() => setStripHover(i)} onpointerleave={() => setStripHover(null)} />
          </g>
        {/each}
        {#if explained != null}
          <!-- how much of the matrix the strip accounts for on its own -->
          <text class="lv-foot" x={cx(axes.length) + LV_X} y={cx(axes.length) + 10}>explains</text>
          <text class="lv-foot strong" x={cx(axes.length) + LV_X} y={cx(axes.length) + 21}>{pct(explained)}</text>
        {/if}
        {#if stairsOn}
          <!-- The staircase. Each bracket frames the levers from the top-left corner
               down to the one at its elbow — the tightest combination of that size —
               and its weight is what the newest lever adds beyond its parts. Brackets
               are drawn in one per step, as the backend's sweep lands them; the second
               staircase is the mirror image, anchored at its last lever. -->
          {#if stairSq}
            <rect class="stair-glow" x={cx(stairSq.lo)} y={cx(stairSq.lo)}
                  width={(stairSq.hi - stairSq.lo + 1) * CELL - 1} height={(stairSq.hi - stairSq.lo + 1) * CELL - 1}
                  rx="4" pointer-events="none" />
          {/if}
          {#each stairSteps as st, si (st.size)}
            {@const d = stepPath(st.size)}
            {@const w = bw(st.reach)}
            <g class="stair" class:dimmed={stairFocus !== null && !samePick(stairFocus, pick("step", si))}>
              <path class="stair-halo" {d} stroke-width={w + 2.5}
                    in:draw={{ duration: reduceMotion ? 0 : 650, delay: reduceMotion ? 0 : si * 70, easing: cubicOut }} />
              <path class="stair-line" {d} stroke-width={w}
                    in:draw={{ duration: reduceMotion ? 0 : 650, delay: reduceMotion ? 0 : si * 70, easing: cubicOut }} />
              <path class="stair-hit" {d} role="button" tabindex="0" aria-label={stairAria(st)}
                    onpointerenter={() => setStairHover(pick("step", si))} onpointerleave={() => setStairHover(null)}
                    onfocus={() => setStairHover(pick("step", si))} onblur={() => setStairHover(null)}
                    onclick={() => (stairPin = samePick(stairPin, pick("step", si)) ? null : pick("step", si))}
                    onkeydown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); stairPin = samePick(stairPin, pick("step", si)) ? null : pick("step", si); } }} />
            </g>
          {/each}
          {#if stairSecond}
            {#each stairSecond.steps as bl, bi (bl.size)}
              {@const d = blockPath(bl.lo, bl.hi)}
              {@const w = bw(bl.reach)}
              {@const px = (edge(bl.lo) + edge(bl.hi + 1)) / 2}
              <g class="stair" class:dimmed={stairFocus !== null && !samePick(stairFocus, pick("block", bi))}>
                <path class="stair-halo" {d} stroke-width={w + 2.5}
                      in:draw={{ duration: reduceMotion ? 0 : 650, delay: reduceMotion ? 0 : (stairSteps.length + bi) * 70, easing: cubicOut }} />
                <path class="stair-line" {d} stroke-width={w}
                      in:draw={{ duration: reduceMotion ? 0 : 650, delay: reduceMotion ? 0 : (stairSteps.length + bi) * 70, easing: cubicOut }} />
                <!-- its number rides the top edge: the diagonal cells belong to the core -->
                <rect class="stair-pill" x={px - 13} y={edge(bl.lo) - 6} width="26" height="12" rx="6" pointer-events="none" />
                <text class="stair-pilltxt" x={px} y={edge(bl.lo) + 3} pointer-events="none">{pct(bl.share)}</text>
                <path class="stair-hit" {d} role="button" tabindex="0" aria-label={stairAria(bl)}
                      onpointerenter={() => setStairHover(pick("block", bi))} onpointerleave={() => setStairHover(null)}
                      onfocus={() => setStairHover(pick("block", bi))} onblur={() => setStairHover(null)}
                      onclick={() => (stairPin = samePick(stairPin, pick("block", bi)) ? null : pick("block", bi))}
                      onkeydown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); stairPin = samePick(stairPin, pick("block", bi)) ? null : pick("block", bi); } }} />
              </g>
            {/each}
          {/if}
        {/if}
      </svg>
      <!-- Two FIXED lines. The first answers the cursor; the second is a standing
           key to the scale's marks and colours (or the staircase's second line), so
           nothing below the matrix moves as the cursor does. -->
      {#snippet scaleNote()}
        <span class="cap-line muted">
          {#if metric === "price"}
            each lever at ≥ {lvlPct}% of its range · diagonal: its cost alone · cells: extra cost of both together
            (<span class="k-sw" style="background:{divColor(-0.5, theme)}"></span> blue) or a saving
            (<span class="k-sw" style="background:{divColor(0.5, theme)}"></span> orange) · ✕ not possible together
          {:else}
            {#if metric === "pearson"}<span class="k-sw" style="background:{divColor(-0.5, theme)}"></span> more of one, less of the other ·
              <span class="k-sw" style="background:{divColor(0.5, theme)}"></span> move together ·{" "}{/if}<i class="k-range"></i> this dataset's range ·
            <i class="k-tick"></i> one shared budget alone{#if explained != null}{" "}· averages at right explain {pct(explained)} of the matrix{/if}
          {/if}
        </span>
      {/snippet}
      <p class="caption two">
        {#if hover && hover.i !== hover.j}
          {@const hs = hover.i < hover.j ? shapeOf(axes[hover.j], axes[hover.i]) : null}
          {@const hv = matrix[hover.i][hover.j]}
          <span class="cap-line">
            <strong>{short(axes[hover.i])} × {short(axes[hover.j])}</strong> ·
            {#if hs && showShapes}
              <span style="color:{CAT[hs.category].color}">{CAT[hs.category].label}</span> — {hs.detail}{#if hs.borderline} <em>(borderline)</em>{/if}
            {:else if metric === "price" && price}
              {@const sa = price.solo[lvl][order[hover.i]]}
              {@const sb = price.solo[lvl][order[hover.j]]}
              {@const both = price.pair[lvl][order[hover.i]][order[hover.j]]}
              at ≥ {lvlPct}% · {short(axes[hover.i])} alone +{premium(sa)} · {short(axes[hover.j])} alone +{premium(sb)} ·
              {#if both == null}together: not possible at any allowed cost
              {:else}both +{premium(both)} — {Math.abs(hv * slack) < 0.05 ? "the two prices simply add"
                : `${Math.abs(hv * slack).toFixed(1)} pts ${hv > 0 ? "more" : "less"} than the two apart`}{/if}
            {:else if metric === "pearson"}
              Pearson = {hv.toFixed(3).replace("-", "−")} · {Math.abs(hv) < quiet ? `within sampling noise (±${quiet.toFixed(2)}), no sign to read`
                : hv < 0 ? "more of one goes with less of the other" : "the two move together"} · click → open facet
            {:else}
              {LABELS[metric]} = {hv.toFixed(3)} · click → open facet
            {/if}
          </span>
          {#if stairsOn}<span class="cap-line muted">click → open its facet · leave the cell for the staircase's numbers</span>
          {:else}{@render scaleNote()}{/if}
        {:else if leverFocus != null && !stairsOn}
          <span class="cap-line">
            <strong>{short(axes[leverFocus])}</strong> ·
            {#if metric === "price"}
              {#if Number.isFinite(lever[leverFocus])}alone at ≥ {lvlPct}% of its range: +{premium(lever[leverFocus])} cost — {pct(lever[leverFocus])} of the whole allowance
              {:else}cannot be held at ≥ {lvlPct}% of its range at any allowed cost{/if}
            {:else}
              average {fmt(lever[leverFocus])} over its {axes.length - 1} pairs{#if explained != null}{" "}· these averages alone account for {pct(explained)} of the matrix{explained >= 0.7 ? ": it reads almost as a list" : ", so most of it is genuinely pairwise"}{/if}
            {/if}
          </span>
          {@render scaleNote()}
        {:else if stairsOn && stairText}
          <!-- two fixed lines: the focused bracket's numbers, else the layer's state -->
          <span class="cap-line">
            {#if !stairFocus}<button class="info sm" class:on={explain} aria-label="how to read this matrix"
                    title="how to read this" onclick={() => (explain = !explain)}>i</button>{/if}
            <strong>{stairText.head}</strong>{stairText.tail}
          </span>
          <span class="cap-line">{stairText.l2}</span>
        {:else}
          <span class="cap-line">
            <button class="info sm" class:on={explain} aria-label="how to read this matrix"
                    title="how to read this" onclick={() => (explain = !explain)}>i</button>
            <span class="hint-lead">hover a cell · click to open its facet</span>
          </span>
          {@render scaleNote()}
        {/if}
      </p>
      {#if showShapes}
      <div class="shape-key" role="group" aria-label="facet shape categories">
        {#each shownCats as c}
          <button class="key" class:on={focusCat === c} class:off={focusCat !== null && focusCat !== c}
                  title="{CAT[c].hint} — click to isolate"
                  onclick={() => (focusCat = focusCat === c ? null : c)}>
            <span class="sw" class:dashed={isDashed(c)}
                  style="background:{CAT[c].color}33; border-color:{CAT[c].color}"></span>
            {CAT[c].label}<span class="key-n">{catCounts[c] ?? 0}</span>
          </button>
        {/each}
      </div>
      {/if}

      <!-- Three-way structure. A matrix is pairs by construction, so this cannot be
           a cell: it is a ranked list, and each entry opens the facet it lives in
           with the third lever contoured over it. FIXED height — it fills in
           after the tool opens (the sweep is lazy), and must not move the matrix. -->
      <div class="triples" role="group" aria-label="three-way dependencies">
        <span class="tri-lead" title="pairs of levers that a THIRD one reshapes: holding it high (or low) removes combinations of the pair that each of the two would still allow on its own. No cell of the matrix can show this. The % is the share of such combinations removed.">three-way</span>
        {#if shownTriples === null}
          <span class="muted">looking for constraints that bind three levers at once…</span>
        {:else if !shownTriples.length}
          <span class="muted">none above {TRIPLE_MIN * 100}% — the pairs tell the whole story here</span>
        {:else}
          {#each shownTriples.slice(0, TRIPLE_SHOWN) as t}
            <button class="tri" class:on={tripleOpen(t)}
                    title="holding {short(t.z)} {t.side} removes {(t.joint * 100).toFixed(0)}% of the {short(t.x)} × {short(t.y)} combinations that each of the two would still allow on its own — click to see it"
                    onpointerenter={() => onhoverpair?.([t.x, t.y, t.z])}
                    onpointerleave={() => onhoverpair?.(null)}
                    onclick={() => ontriple?.(t)}>
              {short(t.x)} × {short(t.y)} <span class="tri-z">| {short(t.z)} {t.side === "high" ? "↑" : "↓"}</span>
              <span class="key-n">{(t.joint * 100).toFixed(0)}%</span>
            </button>
          {/each}
        {/if}
      </div>

      {#if explain}
        <div class="explain">
          <p class="ex-lead">
            {#if stairsOn}Axes are in <strong>joining order</strong> (see the staircase
            note below).{:else}Axes are ordered by hierarchical clustering on the coupling values, so
            coupled groups read as blocks on the diagonal.{/if} <strong>Lower-left</strong>
            is the dependence value; <strong>upper-right</strong> is that pair's exact
            2-D facet outline. Click any cell to open it. n = {dep.n} samples.
          </p>
          <p class="ex-lead">
            <strong>The colour scale is fixed</strong>{#if metric === "mi"} at this dataset's strongest
            pair (mutual information has no upper bound){:else}, the same on every dataset{/if}: a
            weakly coupled matrix looks pale because it is. The bar under the scale is the stretch
            this dataset covers. {#if metric === "price"}The tick marks where two prices simply add.
            {:else}The tick is a reference body with nothing to find — as many identical levers under
            <em>one shared budget</em>: a cell at or below it shows no more than that budget would.{/if}
            {#if metric !== "price"}The strip at the right is each lever's average over its pairs{#if explained != null};
            those averages alone account for {pct(explained)} of this matrix{/if}.{/if}
          </p>
          {#if metric === "price" && price}
          <p class="ex-lead">
            <strong>Price.</strong> The diagonal is what it costs to hold one lever at or above
            {lvlPct}% of its range — the cheapest such design, as a premium over the optimum (the whole
            allowance is {+slack.toFixed(1)}%). A cell is what two levers cost together <em>beyond</em> what they
            cost apart: near zero, they only compete for the same money; blue, they cost more together
            than apart; orange, less. ✕ means no design within the allowance has both. Exact, no
            sampling; raising only — what it costs to lower a lever is not shown.
          </p>
          {/if}
          {#if stairsOn && staircase}
          <p class="ex-lead">
            <strong>Staircase.</strong> Start from the tightest pair, then add, each
            time, the lever that leaves the least of the combination's box reachable.
            Every bracket frames the levers from the corner down to the one at its
            elbow, and the number in that lever's diagonal cell is the share of the
            combination's box no feasible design reaches — the pair cells' measure,
            one lever at a time (exact for the pair, Monte Carlo above it,
            {staircase.n_label.toLocaleString()} points per number). A heavy bracket is a
            lever that changes the picture; a hairline adds nothing the smaller
            combinations did not already say — <em>beyond its parts</em> is how far
            the shape its sub-combinations allow reaches past the real one.
            {#if staircase.second}The second staircase, anchored at
            {short(staircase.second.anchor)}, is the strongest block of consecutive
            levers outside the core.{:else if staircase.second_note}No second staircase: {staircase.second_note}.{/if}
            {#if staircase.seconds != null}Computed in {staircase.seconds} s.{/if}
          </p>
          {/if}
          {#if showShapes}
          <p class="ex-lead">
            A facet is a projection of a convex body, so it is always convex and always
            touches all four sides of its own bounding box. The only thing left to vary
            is <strong>which corners it cannot reach</strong> — which is what these
            six labels name, and why there are exactly six. The number beside each is how far, as a share of both
            ranges at once, you must move off that corner to reach a feasible design.
          </p>
          {#each CAT_ORDER as c}
            <div class="ex-row">
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <rect x="2" y="2" width="20" height="20" rx="1" class="ex-box" />
                <path d={DIAGRAM[c]} fill="{CAT[c].color}33" stroke={CAT[c].color}
                      stroke-dasharray={isDashed(c) ? "3 2" : "none"} />
              </svg>
              <div>
                <span style="color:{CAT[c].color}">{CAT[c].label}</span>
                <small>{CAT[c].hint}</small>
              </div>
            </div>
          {/each}
          <p class="ex-foot">
            A label flips at a threshold ({gapEps.toFixed(2)} of the range, adjustable in
            Settings), so borderline calls are marked as such. It is a reporting choice,
            not a measurement limit — the gaps themselves are exact to ~1e-3.
          </p>
          {/if}
        </div>
      {/if}
    {:else}
      <span class="muted small">computing dependence…</span>
    {/if}
  </div>

</div>

<style>
  /* single column: the matrix gets the full width and stays centred whether or
     not the facet panel is docked beside it */
  .dep { display: flex; width: 100%; height: 100%; min-height: 0; padding: 4px; }
  .grid-wrap { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  /* wraps: with the facet docked the matrix is half-width and the head (legend,
     five metrics, the price level, the staircase) no longer fits on one row */
  .head { display: flex; flex-wrap: wrap; align-items: center; margin-bottom: 6px; gap: 6px 12px; }
  .title { font-size: 13px; color: var(--fg); }
  .metric-toggle { display: flex; gap: 4px; }
  .metric-toggle button {
    font-size: 11px; padding: 2px 9px; border-radius: 6px;
    background: var(--s-03); border: 1px solid var(--s-09); color: var(--muted);
  }
  .metric-toggle button.active { background: var(--accent); color: var(--on-accent); border-color: var(--accent); }
  .stairs {
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 11px; padding: 2px 9px; border-radius: 6px; cursor: pointer;
    background: var(--s-03); border: 1px solid var(--s-09); color: var(--muted);
  }
  .stairs:disabled { opacity: 0.45; cursor: not-allowed; }
  .stairs.active { background: var(--accent); color: var(--on-accent); border-color: var(--accent); }
  /* the glyph IS the mark: two nested brackets */
  .stairs-glyph {
    position: relative; flex: none; width: 10px; height: 10px;
    border-right: 2px solid currentColor; border-bottom: 2px solid currentColor;
  }
  .stairs-glyph::after {
    content: ""; position: absolute; left: 0; top: 0; width: 5px; height: 5px;
    border-right: 2px solid currentColor; border-bottom: 2px solid currentColor;
  }
  .stairs .dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; animation: stair-pulse 1.2s ease-in-out infinite; }
  .stairs.still .dot { animation: none; }
  @media (prefers-reduced-motion: reduce) { .stairs .dot { animation: none; } }
  @keyframes stair-pulse { 0%, 100% { opacity: 0.25; } 50% { opacity: 1; } }
  /* brackets: a halo in the gap colour lifts the accent line off the cells */
  .stair-halo { fill: none; stroke: var(--panel); stroke-linejoin: round; stroke-linecap: round; }
  .stair-line {
    fill: none; stroke: var(--accent); stroke-linejoin: round; stroke-linecap: round;
    opacity: 0.95; transition: opacity 0.15s, stroke-width 0.3s;
  }
  .stair.dimmed .stair-line { opacity: 0.28; }
  .stair-hit { fill: none; stroke: transparent; stroke-width: 12; cursor: pointer; }
  .stair-hit:focus-visible { outline: none; stroke: color-mix(in srgb, var(--accent) 35%, transparent); }
  .stair-glow { fill: var(--accent); opacity: 0.1; }
  .stair-lab {
    font-size: 9.5px; font-weight: 600; fill: var(--fg); text-anchor: middle;
    font-variant-numeric: tabular-nums; transition: opacity 0.15s;
  }
  .stair-lab.faded { opacity: 0.2; }
  .stair-pill { fill: var(--panel-solid); stroke: var(--accent); stroke-width: 1; }
  .stair-pilltxt { font-size: 8.5px; font-weight: 600; fill: var(--fg); text-anchor: middle; font-variant-numeric: tabular-nums; }

  .heat { flex: 1; min-height: 0; max-height: 100%; overflow: visible; }
  /* a re-order slides cells and labels to their new slot (a transform presentation
     attribute transitions like the CSS property); stilled under reduce-motion */
  .mv { transition: transform 0.55s cubic-bezier(0.2, 0.7, 0.2, 1); }
  @media (prefers-reduced-motion: reduce) { .mv { transition: none; } }
  /* --panel, not --panel-glass: the glass is translucent now, and a see-through
     gap let neighbouring cell fills bleed into each other. */
  .cell { stroke: var(--panel); stroke-width: 1; cursor: pointer; }
  .cell.diag { cursor: default; }
  .cell.open { stroke: var(--accent); stroke-width: 2; }
  .cell.hot { stroke: var(--tick); stroke-width: 2; }
  /* Literals, not theme tokens: these sit ON a ramp cell whose colour does not
     depend on the theme, so the readable ink does not either. Which of the two
     inks a cell gets is computed from its fill (colors.ts:darkInkOn) — on viridis
     that switches at t = 0.475, where both sit at ~4.4:1. */
  .val { font-size: 10px; fill: #ffffff; text-anchor: middle; opacity: 0.92; }
  .val.dark { fill: #10151c; opacity: 1; }
  /* a pair that cannot be had together sits on a theme scrim, not on the ramp,
     so its mark takes a theme ink */
  .val.na { fill: var(--muted); opacity: 1; }
  .val.faded { opacity: 0.15; }
  /* the per-lever strip */
  .lv-bar { fill: var(--muted); opacity: 0.75; transition: width 0.3s, opacity 0.15s; }
  .lv-bar.cost { fill: var(--amber); opacity: 0.9; }   /* amber is cost, app-wide */
  .lv-bar.hot { opacity: 1; fill: var(--fg); }
  .lv-bar.cost.hot { fill: var(--amber); }
  .lv-track { fill: var(--s-05); stroke: var(--b-12); stroke-width: 0.5; }
  .lv-num { font-size: 8.5px; fill: var(--muted); font-variant-numeric: tabular-nums; }
  .lv-num.hot { fill: var(--fg); font-weight: 600; }
  .lv-hit { fill: transparent; cursor: default; }
  .lv-head { font-style: italic; }
  .lv-foot { font-size: 8px; fill: var(--muted); }
  .lv-foot.strong { font-size: 9.5px; font-weight: 600; fill: var(--fg); }
  .facet-mini { stroke-width: 1.2; stroke-linejoin: round; transition: opacity 0.15s; }
  .facet-mini.dashed { stroke-dasharray: 3 2; }
  /* isolate-a-category: non-matching cells recede rather than disappear, so the
     matrix keeps its shape and you can still see what you filtered out */
  .facet-mini.faded { opacity: 0.12; }
  .cell.faded { opacity: 0.25; }

  .shape-key {
    display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px;
    margin-top: 6px; font-size: 10.5px;
  }
  .hint-lead { color: var(--muted); }
  .triples {
    /* wrap + a one-line height: a chip that does not fit drops out whole rather
       than being cut mid-word (the matrix is half-width when a facet is docked) */
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 6px;
    height: 20px; overflow: hidden; white-space: nowrap; font-size: 10.5px;
  }
  .tri-lead {
    flex: none; font-size: 9px; letter-spacing: 0.1em; text-transform: uppercase;
    color: var(--muted); cursor: help; margin-right: 2px;
  }
  .tri {
    flex: none; display: inline-flex; align-items: center; gap: 5px;
    padding: 1px 8px; border-radius: 999px; font-size: 10.5px; cursor: pointer;
    background: var(--s-03); border: 1px solid var(--s-09); color: var(--fg);
  }
  .tri:hover { border-color: var(--limit); }
  .tri.on { border-color: var(--limit); background: color-mix(in srgb, var(--limit) 18%, transparent); }
  .tri-z { color: var(--limit); }
  .key {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 1px 7px 1px 5px; border-radius: 999px; font-size: 10.5px;
    background: var(--s-03); border: 1px solid var(--s-09);
    color: var(--fg); cursor: pointer;
  }
  .key.on { border-color: var(--b-20); background: var(--s-09); }
  .key.off { opacity: 0.45; }
  .sw { width: 10px; height: 10px; border-radius: 3px; border: 1px solid; flex: none; }
  .key-n { color: var(--muted); font-variant-numeric: tabular-nums; }
  /* mirrors .facet-mini.dashed — the swatch must look like the mark it explains */
  .sw.dashed { border-style: dashed; }
  .info.sm { vertical-align: middle; margin-right: 4px; }
  .info {
    width: 15px; height: 15px; flex: none; padding: 0; border-radius: 50%;
    font-size: 9.5px; font-style: italic; font-weight: 700; line-height: 1;
    background: var(--s-05); border: 1px solid var(--b-20);
    color: var(--muted); cursor: pointer;
  }
  .info.on { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }

  .explain {
    margin-top: 8px; padding: 10px 12px; border-radius: 10px;
    background: var(--s-03); border: 1px solid var(--s-09);
  }
  .ex-lead, .ex-foot { font-size: 10.5px; color: var(--muted); line-height: 1.45; margin: 0 0 8px; }
  .ex-foot { margin: 8px 0 0; }
  .ex-row { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; font-size: 11px; }
  .ex-row svg { width: 24px; height: 24px; flex: none; }
  .ex-box { fill: none; stroke: var(--b-12); stroke-dasharray: 2 2; }
  .ex-row small { color: var(--muted); font-size: 10px; margin-left: 5px; }
  /* sized to fit GUT (48): the longest short label is "wind-off" ≈ 40px at 9.5 */
  .lab { fill: var(--muted); font-size: 9.5px; }
  .lab.row { text-anchor: end; }
  .lab.hot { fill: var(--fg); font-weight: 600; }
  /* FIXED height + no wrapping. The hover text is longer than the idle text, and
     any reflow here changes .heat's flex height, which visibly shifts the matrix
     as you move across cells. */
  .caption {
    font-size: 11px; color: var(--muted); margin: 6px 0 0;
    height: 16px; line-height: 16px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  /* with the staircase on the caption is two fixed lines — a mode, not a hover,
     so the matrix does not shift as the cursor moves */
  .caption.two { height: 32px; white-space: normal; }
  /* the standing key under the caption: small copies of the legend's own marks */
  .k-sw { display: inline-block; width: 8px; height: 8px; border-radius: 2px; vertical-align: -1px; }
  .k-tick { display: inline-block; width: 1.5px; height: 11px; background: var(--fg); vertical-align: -2px; margin: 0 2px; }
  .k-range { display: inline-block; width: 12px; height: 2px; background: var(--fg); opacity: 0.75; vertical-align: 3px; margin-right: 2px; }
  .cap-line { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  .legend { display: flex; align-items: center; gap: 5px; margin-left: auto; }
  .ramp { position: relative; width: 120px; height: 9px; border-radius: 3px; flex: none; margin-bottom: 3px; }
  /* what one shared budget alone would give: a tick through the ramp, haloed in
     the panel colour so it reads on any stretch of it */
  .lg-tick {
    position: absolute; top: -4px; bottom: -4px; width: 1.5px; margin-left: -0.75px;
    background: var(--fg); box-shadow: 0 0 0 1px var(--panel);
  }
  /* the stretch of the scale this dataset covers */
  .lg-range { position: absolute; top: calc(100% + 2px); height: 2px; border-radius: 1px; background: var(--fg); opacity: 0.75; }
  .muted { color: var(--muted); }
  .small { font-size: 11px; }
</style>
