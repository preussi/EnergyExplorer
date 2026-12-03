// Typed wrappers around the backend REST API.

export interface DatasetInfo {
  name: string;
  is_default: boolean;
  /** session id — persist it to come back to this dataset after a refresh */
  id: string | null;
}

export interface Meta {
  axes: string[]; // 9 technologies (cost is not a design axis)
  units?: string[]; // physical unit per axis, aligned with `axes`
  axis_members?: Record<string, string[]>; // axes that lump several technologies
  methods: string[];
  spaces: string[];
  n_samples: number;
  // u_star = the optimum, techs only. c_star/cost_unit describe the cost budget
  // the near-optimal body is built around (cost ≤ (1+epsilon)·c_star).
  optimum: {
    u_star: number[]; epsilon: number; norm: number[];
    c_star?: number; cost_unit?: string;
  };
  // Cost is a DERIVED readout (the cheapest realization of a mix), never an
  // axis: `available` is false for a polytope that shipped no epigraph rows, and
  // every cost surface hides itself when it is.
  cost?: {
    available: boolean;
    c_star: number;
    epsilon: number;
    unit: string;
  };
  diagnostics: { method: string; rhat: number[]; ess: number[] };
  dataset: DatasetInfo; // which data is currently loaded (default vs uploaded)
}

export interface Projection {
  method: string;
  sampler: string;
  dims: number;
  points: number[][]; // (n, dims)
  index: number[];
  optimum: number[] | null; // projected cost-optimum [x, y] (all methods)
  explained_variance: number[] | null;
  components: number[][] | null; // PCA loadings (dims x n_tech); null otherwise
  feature_names: string[]; // technology axis names matching `components`
  cached: boolean;
}

export interface SamplesData {
  fields: string[];
  values: number[][]; // (n, fields)
  index: number[];
  /** cheapest realization of each returned design, in the dataset's cost unit */
  cost?: number[];
  /** the same, as a fraction of the epsilon band: 0 = optimal, 1 = the cap */
  cost_premium?: number[];
}

export interface Cluster {
  x: number; // centroid in projection space
  y: number;
  count: number;
  top: { name: string; z: number; value: number }[];
}

export interface ClustersData {
  method: string;
  sampler: string;
  k: number;
  clusters: Cluster[];
}

export interface ColorData {
  field: string;
  values: number[];
  min: number;
  max: number;
  categorical: boolean;
}

// ---- dataset session ----
// Which dataset this browser is looking at. The backend keeps one per session
// (see backend/app/sessions.py), so every request has to say which one it means
// — otherwise a second user's build would swap the first user's data out. Sent
// as a header rather than a query param so it can't be lost by a caller
// assembling a URL by hand; the backend also accepts `?ds=` for shareable links.
const DS_KEY = "ee.datasetId";
let datasetId: string | null = null;

export function setDatasetId(id: string | null): void {
  datasetId = id;
  try {
    if (id) localStorage.setItem(DS_KEY, id);
    else localStorage.removeItem(DS_KEY);
  } catch {
    /* private mode / storage disabled — the id still works for this page view */
  }
}

export function getDatasetId(): string | null {
  return datasetId;
}

/** The id to boot with: an explicit `?ds=` in the URL wins over what this
 *  browser used last, so a shared link always opens the dataset it names. */
export function storedDatasetId(): string | null {
  const fromUrl = new URLSearchParams(location.search).get("ds");
  if (fromUrl) return fromUrl;
  try {
    return localStorage.getItem(DS_KEY);
  } catch {
    return null;
  }
}

/** Thrown-away marker: the backend no longer knows this session (404). */
export class UnknownDataset extends Error {}

// Retry only when fetch() itself rejects — a network-level blip ("Failed to
// fetch": server restart, dropped/aborted connection). HTTP errors (4xx/5xx)
// resolve and are handled by the callers, so a real 425/400 is never retried.
async function fetchRetry(url: string, init?: RequestInit, retries = 1): Promise<Response> {
  try {
    const headers = new Headers(init?.headers);
    if (datasetId) headers.set("X-Dataset-Id", datasetId);
    return await fetch(url, { ...init, headers });
  } catch (e) {
    if (retries > 0) {
      await new Promise((r) => setTimeout(r, 400));
      return fetchRetry(url, init, retries - 1);
    }
    throw e;
  }
}

async function getJSON<T>(url: string): Promise<T> {
  const res = await fetchRetry(url);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body.detail ?? `${res.status} ${res.statusText}`;
    // 404 on a request that carried an id = that session is gone (swept, or the
    // link came from another deployment). Callers use this to offer a rebuild.
    if (res.status === 404 && datasetId) throw new UnknownDataset(detail);
    throw new Error(detail);
  }
  return res.json();
}

async function postJSON<T>(url: string, body: unknown): Promise<T> {
  const res = await fetchRetry(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    throw new Error((b as { detail?: string }).detail ?? `${res.status} ${res.statusText}`);
  }
  return res.json();
}

export const getMeta = () => getJSON<Meta>("/api/meta");

// ---- landing page: pick a preloaded polytope or upload one, then build ----
export interface PreloadedDataset {
  id: string;
  name: string;
  n_axes: number;
  /** the one an id-less request resolves to — the landing page preselects it */
  default?: boolean;
}

export interface DatasetList {
  datasets: PreloadedDataset[];
  /** hard ceiling on technology axes (uploads above this are a 422) */
  max_axes?: number;
  /** above this a build is slow enough to be worth predicting up front */
  warn_axes?: number;
}

export function getDatasets(): Promise<DatasetList> {
  return getJSON<DatasetList>("/api/datasets");
}

// Build the active dataset from a preloaded polytope: the backend generates
// `nSamples` samples over it and precomputes every view, then returns meta.
export function buildPreloaded(datasetId: string, nSamples: number): Promise<Meta> {
  return postJSON<Meta>("/api/build/preloaded", { dataset_id: datasetId, n_samples: nSamples });
}

// Same, from an uploaded polytope .npz. Surfaces the backend's per-key
// validation errors (422) as a single joined message.
export async function buildUpload(polytope: File, nSamples: number): Promise<Meta> {
  const fd = new FormData();
  fd.append("polytope", polytope);
  fd.append("n_samples", String(nSamples));
  const res = await fetchRetry("/api/build/upload", { method: "POST", body: fd });
  if (!res.ok) {
    const b = await res.json().catch(() => ({}));
    const d = (b as { detail?: unknown }).detail;
    let msg: string;
    if (d && typeof d === "object" && Array.isArray((d as { errors?: string[] }).errors)) {
      msg = (d as { errors: string[] }).errors.join(" · ");
    } else {
      msg = typeof d === "string" ? d : `${res.status} ${res.statusText}`;
    }
    throw new Error(msg);
  }
  return res.json();
}

export function getProjection(
  method: string,
  sampler: string,
  dims = 2,
  sample?: number,
): Promise<Projection> {
  const p = new URLSearchParams({ method, sampler, dims: String(dims) });
  if (sample) p.set("sample", String(sample));
  return getJSON<Projection>(`/api/projection?${p}`);
}

export function getColor(
  sampler: string,
  field: string,
  space = "phys",
): Promise<ColorData> {
  const p = new URLSearchParams({ sampler, field, space });
  return getJSON<ColorData>(`/api/color?${p}`);
}

export function getSamples(
  sampler: string,
  fields: string[],
  space = "phys",
  sample?: number,
): Promise<SamplesData> {
  const p = new URLSearchParams({ sampler, space, fields: fields.join(",") });
  // same N as getProjection → the backend serves the same seeded subset, so the
  // rows line up with the projected points (and we don't ship 100k unused rows).
  if (sample != null) p.set("sample", String(sample));
  return getJSON<SamplesData>(`/api/samples?${p}`);
}

export function getClusters(
  method: string,
  sampler: string,
  k = 6,
): Promise<ClustersData> {
  const p = new URLSearchParams({ method, sampler, k: String(k) });
  return getJSON<ClustersData>(`/api/clusters?${p}`);
}

export interface ExtremeDesign {
  axis: string;
  kind: "min" | "max";
  values: number[]; // physical, 9 technologies
  point: number[]; // base-PCA coordinates
}

export function getExtremes(sampler: string): Promise<{ sampler: string; extremes: ExtremeDesign[] }> {
  return getJSON(`/api/extremes?${new URLSearchParams({ sampler })}`);
}

export interface ConstraintInput {
  axis: string;
  min?: number | null;
  max?: number | null;
}

/** Which bounding-box corners a facet cannot reach, normalized to the unit
 *  square. 0 = that corner is attainable. See generate.py `corner_gaps`. */
export interface CornerGaps { LL: number; LR: number; UL: number; UR: number }

export type FacetCategory =
  | "independent"    // no corner cut — decide the two separately
  | "tradeoff"       // UR cut — cannot both be large
  | "dependency"     // LR/UL cut — one at scale requires the other (directional)
  | "at_least_one"   // LL cut — cannot both be small
  | "band"           // LL+UR — substitute one-for-one, total pinned
  | "locked"         // UL+LR — must move together
  | "unknown";

export interface FacetShape {
  category: FacetCategory;
  strength: number;   // size of the largest corner gap, 0..1
  cut: string[];      // which corners, strongest first
  detail: string;     // plain-language statement
  needs?: string;     // dependency only: the axis that requires…
  needed?: string;    // …this one
  /** the deciding gap is close enough to the threshold that the label could flip */
  borderline?: boolean;
}

export interface ShadowPair {
  x: string;
  y: string;
  boxiness: number | null;
  corner_gaps?: CornerGaps | null;
  shape?: FacetShape;
  /** the shadow outline, so the matrix draws all its minis from ONE response */
  polygon?: number[][] | null;
  /** true when the build's facet budget ran out before reaching this pair —
   *  fetch it individually via getShadow */
  pending?: boolean;
}

export interface Shadow {
  x: string;
  y: string;
  feasible: boolean;
  polygon: number[][]; // physical units, hull-ordered
  boxiness: number | null;
  optimum: [number, number];
  corner_gaps?: CornerGaps | null;
  shape?: FacetShape;
}

export interface FlexRange {
  axis: string;
  min: number | null;
  max: number | null;
}

/** What the current question costs: the cheapest design that still satisfies it.
 *  `premium` is on the epsilon band (0..1), `premium_pct` is the percentage over
 *  the optimum, `delta` the absolute difference in the dataset's cost unit. */
export interface Price {
  feasible: boolean;
  premium: number | null;
  premium_pct?: number;
  cost: number | null;
  delta: number | null;
}

export interface Flexibility {
  feasible: boolean;
  ranges: FlexRange[];
  /** null when the polytope carries no cost information */
  price?: Price | null;
}

export function getShadowPairs(): Promise<{ pairs: ShadowPair[] }> {
  return getJSON("/api/shadow_pairs");
}

/** Transpose a facet: the API returns each pair once, in canonical axis order,
 *  but the matrix may need it as (column, row). LL/UR are fixed under transpose;
 *  LR and UL swap. */
export function flipGaps(g: CornerGaps): CornerGaps {
  return { LL: g.LL, UR: g.UR, LR: g.UL, UL: g.LR };
}

/** `geom` is not measured on the cloud at all: it is 1 - boxiness of the exact
 *  facet, i.e. the fraction of the rectangle of individually-possible pairs that
 *  is not jointly possible. Deterministic and sample-free, but it answers a
 *  different question — see generate.geometric_coupling. */
export type DependenceMetric = "dcor" | "mi" | "pearson" | "geom" | "price";

/** What scaling levers up COSTS, alone and two at a time (generate.pair_prices):
 *  the cheapest design with a lever — or two — at or above `levels[l]` of its exact
 *  range, as the share of the cost allowance used (0..1); null = cannot be done at
 *  any allowed cost. `slack_pct` is the whole allowance as a cost premium (10 on
 *  v13), so `value * slack_pct` is the premium in percent. Exact LPs, no sampling. */
export interface PairPrice {
  levels: number[];
  slack_pct: number;
  solo: (number | null)[][];          // [level][axis]
  pair: (number | null)[][][];        // [level][axis][axis], diagonal = solo
}

export interface Dependence {
  sampler: string;
  axes: string[];
  n: number;
  dcor: number[][];    // distance correlation, [0,1], 0 iff independent
  mi: number[][];      // mutual information (nats), k-NN estimate
  pearson: number[][]; // linear, signed, [-1,1] — the matrix's default
  /** 1 - boxiness of the exact facet; null if the facet sweep is unavailable */
  geom?: number[][] | null;
  /** null when the dataset carries no cost data */
  price?: PairPrice | null;
  /** what every cell would read on a body with nothing to find — n identical
   *  levers under ONE shared budget (generate.one_budget_baseline). The legend's
   *  reference mark. */
  baseline?: Partial<Record<"dcor" | "mi" | "pearson" | "geom", number>> | null;
}

export function getDependence(sampler: string): Promise<Dependence> {
  return getJSON<Dependence>(`/api/dependence?${new URLSearchParams({ sampler })}`);
}

/** `budget` is a cost CEILING on the same 0..1 band as `cost_premium`: null (or
 *  1) leaves the dataset's own epsilon in place, 0.2 means "within a fifth of the
 *  epsilon band", i.e. +2% of optimal when epsilon = 0.1. It is a constraint like
 *  a brush — it genuinely shrinks the body every LP below solves over. There is
 *  no floor: `cost >= t` is not convex-representable. */
export function getShadow(
  x: string,
  y: string,
  constraints: ConstraintInput[] = [],
  budget: number | null = null,
): Promise<Shadow> {
  return postJSON<Shadow>("/api/shadow", { x, y, constraints, budget });
}

/** How much one other lever's room depends on where you stand in a pair's
 *  facet. `ceil_min` is the lowest its ceiling gets anywhere in the facet,
 *  `floor_max` the highest its floor gets; `swing` is the larger loss as a share
 *  of the lever's own range (`lo`..`hi`), and `side` says which end moves. */
export interface ThirdLever {
  axis: string;
  side: "high" | "low";
  lo: number;
  hi: number;
  ceil_min: number;
  floor_max: number;
  swing_high: number;
  swing_low: number;
  swing: number;
}
export function getThirdLevers(x: string, y: string): Promise<{ x: string; y: string; levers: ThirdLever[] }> {
  return postJSON("/api/third_levers", { x, y });
}

export interface ConditionalFacet {
  x: string; y: string; z: string;
  range: [number | null, number | null];
  /** facet of the designs with z >= t, at round values of t (nested, shrinking
   *  as t rises) */
  floor: { t: number; polygon: number[][] }[];
  /** facet of the designs with z <= t */
  ceiling: { t: number; polygon: number[][] }[];
}

/** The exact interval a third lever has to land in at one point (px, py) of the
 *  x–y facet, under the current constraints and budget. */
export function getRangeAt(
  x: string, y: string, z: string, px: number, py: number,
  constraints: ConstraintInput[] = [], budget: number | null = null,
): Promise<{ feasible: boolean; min?: number; max?: number }> {
  return postJSON("/api/range_at", { x, y, z, px, py, constraints, budget });
}
export function getConditional(
  x: string, y: string, z: string,
  constraints: ConstraintInput[] = [], budget: number | null = null,
): Promise<ConditionalFacet> {
  return postJSON<ConditionalFacet>("/api/conditional", { x, y, z, constraints, budget });
}

export interface Triple {
  x: string; y: string; z: string;
  side: "high" | "low";
  threshold: number;
  joint: number;
  total: number;
}
export function getTriples(): Promise<{ triples: Triple[]; complete: boolean }> {
  return getJSON("/api/triples");
}

/** One step of the coupling staircase: the tightest combination of `size` levers
 *  that extends the previous step (see backend/app/staircase.py). `share` is the
 *  app's `geom` for k levers — the share of the combination's box no design
 *  reaches — exact for the pair, Monte Carlo (± `share_se`) above it. `reach` is
 *  what the combination adds BEYOND its parts: how far the shape its sub-
 *  combinations allow extends past the real one, as a share of the real width;
 *  null where it was not measured. `sum_max` / `common`: "at most sum_max of
 *  size at full scale" and "all of them at `common` of their ranges at once". */
export interface StairStep {
  size: number;
  set: string[];
  joined: string | null;
  share: number;
  share_se: number;
  exact: boolean;
  margin: { value: number; se: number; runner_up: string } | null;
  candidates: { axis: string; share: number; se: number }[] | null;
  reach: number | null;
  reach_mean: number | null;
  sum_max: number;
  common: number;
}
export interface StairBlock extends Omit<StairStep, "joined" | "margin" | "candidates" | "reach_mean"> {
  lo: number;   // positions in `order`, inclusive
  hi: number;
  reach: number;
}
export interface Staircase {
  status: "running" | "done" | "error" | "unavailable";
  phase: string;
  progress: number;
  axes: string[];
  /** joining order — grows while the sweep runs (the first two are the pair) */
  order: string[];
  steps: StairStep[];
  /** the strongest block of consecutive levers beyond the core, as its own
   *  staircase anchored at `anchor` (its last lever); null when none qualifies */
  second: { anchor: string; lo: number; hi: number; solid_end: number; steps: StairBlock[] } | null;
  second_note: string | null;
  reach_solid: number;
  n_label: number;
  seconds: number | null;
  error: string | null;
  reason: string | null;
}
/** Starts the sweep on first call; poll while `status === "running"`. */
export function getStaircase(): Promise<Staircase> {
  return getJSON("/api/staircase");
}

/** Density of designs under a 2-D projection: `values` is row-major
 *  (iy * grid + ix), 1 at the densest cell, over the exact extent `x` × `y`.
 *  Estimated from hit-and-run chords inside the body being asked about — see
 *  generate.density_grid. */
export interface DensityGrid {
  feasible: boolean;
  grid: number;
  x: [number, number];
  y: [number, number];
  values: number[];
}
/** For the Map: a frame over the normalized axes (coordinates are w·x). */
export function getFrameDensity(
  w1: number[], w2: number[],
  constraints: ConstraintInput[] = [], budget: number | null = null,
): Promise<DensityGrid> {
  return postJSON<DensityGrid>("/api/density", { w1, w2, constraints, budget });
}
/** For a facet: two axis names, physical units. */
export function getPairDensity(
  x: string, y: string,
  constraints: ConstraintInput[] = [], budget: number | null = null,
): Promise<DensityGrid> {
  return postJSON<DensityGrid>("/api/density", { x, y, constraints, budget });
}

export interface DesignAt {
  feasible: boolean;
  values?: number[];        // physical, all axes
  norm?: number[];
  /** how the one design was chosen among all that land on the spot */
  rule?: "cheapest" | "central";
  cost?: number;
  cost_premium?: number;
  premium_pct?: number;
}
/** A real design landing exactly on a Map position `p` (in w·x coordinates). */
export function getDesignAt(
  w1: number[], w2: number[], p: number[],
  constraints: ConstraintInput[] = [], budget: number | null = null,
): Promise<DesignAt> {
  return postJSON<DesignAt>("/api/design_at", { w1, w2, p, constraints, budget });
}

export interface Outline {
  feasible: boolean;
  /** hull of the body under the projection, in w·x over normalized x */
  polygon: number[][];
  /** one per requested cost ceiling, on the unconstrained body */
  rings: { level: number; polygon: number[][] }[];
}

/** Exact outline of the body under a linear 2-D projection (`w1`, `w2` over the
 *  normalized axes), optionally constrained, plus nested cost contours. */
export function getOutline(
  w1: number[], w2: number[],
  constraints: ConstraintInput[] = [],
  budget: number | null = null,
  levels: number[] = [],
): Promise<Outline> {
  return postJSON<Outline>("/api/outline", { w1, w2, constraints, budget, levels });
}

export function getFlexibility(
  constraints: ConstraintInput[] = [],
  budget: number | null = null,
): Promise<Flexibility> {
  return postJSON<Flexibility>("/api/flexibility", { constraints, budget });
}

export interface Marginals {
  /** the axes the projection was taken onto, in the order the values follow */
  axes: string[];
  /** uniform sample of pi_S(P), physical units */
  values: number[][];
  n: number;
  method: "base_cloud" | "hit_and_run_projection" | "degenerate" | "stalled" | "empty";
}

/** Distribution the Profiles violins draw, measured in the PROJECTION onto the
 *  shown axes (worldview B): reachable combinations of those axes, each counted
 *  once, rather than the full-space cloud read along one axis (which weights a
 *  combination by how many ways the hidden axes realize it — and so is identical
 *  whether or not an axis is hidden). Costs ~3.5 ms/sample, hence the debounce.
 *  With every axis shown the backend returns the base cloud unchanged. */
export function getMarginals(
  axes: string[], n = 1500, budget: number | null = null,
): Promise<Marginals> {
  return postJSON<Marginals>("/api/marginals", { axes, n, budget });
}

export interface GenerateResult {
  feasible: boolean;
  n: number;
  points: number[][]; // PCA-projected candidates
  values: number[][]; // physical units, all axes
  fields: string[];
  radius: number;
  /** cheapest realization of each candidate, like `/api/samples` ships for the
   *  base cloud (absent on a polytope with no cost epigraph) */
  cost?: number[];
  cost_premium?: number[];
}

export function generate(body: {
  sampler: string;
  n: number;
  seed?: number;
  constraints: ConstraintInput[];
  budget?: number | null;
}): Promise<GenerateResult> {
  return postJSON<GenerateResult>("/api/generate", body);
}
