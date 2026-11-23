# Exact k-way coupling of every lever group (v13), 2026-10-31

Sample-free version of the multi-way search in `..`: every number here comes from the
exact vertex set of the 9-D near-optimal body, not from the hit-and-run cloud.
Results for all 501 groups of 2–8 levers are in `exact_v13.json` (300 kB, no facet
lists). Page: claude.ai artifact "v13 Exact Coupling Lattice"
(https://claude.ai/artifact/6CtNp7JfcB4aJenVJeyot5).

## Pipeline

Run from `backend/` with the venv; `MFD_OUT` (default `exact/out/`) holds the large
intermediate files (the order-5 JSON with facet lists is 3 GB; keep it out of git).

| step | script | what | cost (M3 Max, 14 cores) |
|---|---|---|---|
| 1 | `verts.py` | drop zero/redundant rows (218 → 207 facets), Chebyshev centre, qhull halfspace intersection → `verts.npz` (346,174 vertices, max violation 1e-9) | 21 s |
| 2 | `exact_k.py K [procs] [shard nshards]` | for every K-subset: hull of the projected vertices → exact volume, boxiness = vol/box, facet equations (orders ≤ 5, merged facets `Q12`), volume excess vs the intersection of (K−1)-cylinders (orders 3–4), full-support facet count. Order 6 is volume-only (`QJ`, 7 M simplicial facets per hull). Run orders ≥ 5 as independent shard processes, not a `Pool` | k=2–4: 30 s · k=5: 80 min · k=6: 60 min on 8 shards |
| 3 | `fm8.py` | order-8 projections by one Fourier–Motzkin elimination; each candidate row certified as a facet by the vertex set (tight vertices must span 7 dims) | 50 s |
| 4 | `fm7.py [procs]` | order-7 projections by a second elimination from the smaller order-8 parent, certified likewise (rank ≥ 6) | 2.2 h on 6 procs |
| 5 | `depth_k.py K [procs] [max_facets]` | cut depth: for each full-support facet normal w of proj_S, (support of the (K−1)-cylinder intersection − facet offset) / body width, by LPs (constraint generation above 60 k rows). Also the 2^(K−1) diagonal directions. Orders 3, 4, 5, 8 | k=3: 20 s · k=4: 2 min · k=5: 25 min · k=8: ~1 h serial |
| 6 | `uniform.py [shard nshards]` | the k-way reach for every combination at every size (see next section) | 5 min on 4 shards |
| 7 | `mobius.py`, `compact.py` | summary tables, Möbius transform of −log boxiness, the compact JSON | seconds |

## The single-column version: geometric coupling of every combination (2026-11-05)

`codependency_v13.json` + page "v13 Codependency List"
(https://claude.ai/artifact/HsyHUZwBhDiT6Er6SnQHdd): one number per combination, the
app's `geom` = 1 − boxiness extended to k levers. Exact (hull volume) for sizes 2–6;
sizes 7–8 by `mc78.py`: 10,000 uniform points in the box per combination, each tested
by an exact LP (feasible completion exists?), binomial s.e. ≤ 0.003; every estimate lies
0.003–0.027 above its exact lower bound (max over 6-subsets). Medians by size: 0.21 ·
0.44 · 0.66 · 0.82 · 0.91 · 0.95 · 0.98. The page's "gain" column is geom(S) minus the
best (k−1)-sub-combination, the simplest "more than its parts" reading.

## One number, same definition, every combination, every size: the k-way reach

`uniform.py` (2026-11-04). For a combination S of k levers, the *sub-combination shape*
is the set of settings of S whose every (k−1)-subset can be completed to a feasible design
on its own; the *real shape* is the set that can be completed all at once (the exact
projection). The real shape sits inside the sub-combination shape. Reach(u) = how far the
outer shape extends beyond the inner one in direction u, divided by the inner shape's
width in u. The sub-combination shape's support is ONE LP over k stitched copies of the
9-D system (copy j must agree with the candidate point on every lever but the j-th), so no
facet enumeration is needed at any size; it agrees with the facet-built cylinders of
sizes 3–4 to 1e-7 and reproduces every earlier cut-depth value. Direction family, same
recipe for every S: all 2^(k−1) diagonal sign patterns + the body's own facet normals
restricted to S (full support only) + 200 seeded random directions. `pure_max` is the
maximum (a lower bound on the true maximum; in every checked case attained on a body
facet normal), `pure_mean` the mean. 1–3 s per combination; 501 in ~5 min on 4 shards.
Results: `uniform.json`, merged into `exact_v13.json` as `reach*`.

| size | n | max reach | median | strongest combination |
|---|---|---|---|---|
| 2 | 36 | 0.734 | 0.416 | ely + DAC |
| 3 | 84 | 0.445 | 0.205 | ely + DAC + CCS (PV + wOff + wOn second, 0.395) |
| 4 | 126 | 0.284 | 0.100 | ely + DAC + bat + CCS |
| 5 | 126 | 0.250 | 0.040 | wOff + ely + DAC + bat + CCS |
| 6 | 84 | 0.174 | 0.013 | PV + wOff + wOn + ely + bat + bio |
| 7 | 36 | 0.057 | 0.007 | nuc + wOff + wOn + ely + DAC + bat + CCS |
| 8 | 9 | 0.056 | 0.006 | all but PV |

For a pair the sub-combination shape is its bounding box, so size-2 reach is a
width-based cousin of 1 − boxiness (`geom`).

## What is exact at which order (the earlier, size-specific measures)

| order | volume / boxiness | volume excess | cut depth | facets |
|---|---|---|---|---|
| 2 | ✓ | (= 1 − boxiness) | – | ✓ |
| 3 | ✓ | ✓ | ✓ | ✓ |
| 4 | ✓ | ✓ | ✓ | ✓ |
| 5 | ✓ | ✗ (cylinder vertices > 15 min each) | ✓ | ✓ (23 k–544 k) |
| 6 | ✓ (joggled, reproducible to 2e-4) | ✗ | ✗ | ✗ |
| 7 | ✗ | ✗ | ✗ | ✓ (574–653,941 per projection) |
| 8 | ✗ | ✗ | ✓ (max 0.027–0.058) | ✓ (255–5,006) |

Cut depth tracks volume excess where both exist (Spearman 0.94 at order 3, 0.87 at
order 4). It uses up to 150 facet normals per group (40 at order 8), so the maximum is a
lower bound; the diagonal-direction value is exact.

## Headline numbers

- The 9-D body's 207 facets by number of levers touched: 1:17 · 2:3 · 3:21 · 4:45 ·
  5:63 · 6:46 · 7:9 · 8:2 · 9:1. The constraints are mid-order.
- Genuinely k-way facets exist at every order to 8 (order 7: 72–24,799 per projection;
  order 8: 12–81).
- Pure k-way size decays: volume excess max 0.281 (ely+DAC+CCS, order 3; the sampled
  LP-MC value was 0.28) and 0.153 (ely+DAC+bat+CCS, order 4); cut depth max 0.445 →
  0.284 → 0.250 at orders 3 → 4 → 5 (order-5 leader wOff+ely+DAC+bat+CCS, the same
  five-set the sampled Möbius sweep found) and 0.058 at order 8 (all nine 8-sets between
  0.027 and 0.058, mean depth ≤ 0.024, diagonal directions 0.000): pure 8-way structure
  exists but is an order of magnitude below the 3-way peak.
- Least boxy group per order nests: ely+DAC → +CCS → +bat → +wOff → +wOn (boxiness
  0.640 → 0.283 → 0.126 → 0.058 → 0.033).
- Median 1 − boxiness: 0.21 (pairs), 0.65 (four levers), 0.91 (six levers): saturation,
  not new high-order cuts.
- Renewables PV+wOff+wOn: order-3 excess 0.171, rank 7 of 84.
- Nuclear is free pairwise (every pair ≥ 95 % of its box) but nuc+DAC+CCS has order-3
  excess 0.108.

## Pitfalls met (so they are not met twice)

- A facet of a k-D polytope is (k−1)-dimensional: the vertex-certification rank test must
  be ≥ k−1 (the first order-7 run demanded k and lost almost every facet).
- FM rows are `[A | b]` (A x ≤ b); qhull equations are `[n | off]` (n·x + off ≤ 0).
- `multiprocessing.Pool` deadlocked twice (macOS, Python 3.14); independent shard
  processes were reliable.
- Parsing the 3 GB order-5 JSON in four workers at once swapped the machine; use the
  `facets_K.npz` extracts.
- The Möbius transform of −log boxiness alternates in sign inside a saturated block
  (the tight 4-block's triples come out negative): report cut depth / volume excess for
  "pure k-way", not that transform.
