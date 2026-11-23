# Multi-way dependence search (v13), 2026-10-15

Exploratory scripts behind the "Nine levers, one budget" findings. Run from
`backend/` with the venv (`.venv/bin/python scripts/multiway/stat.py`, etc.);
each writes a JSON next to itself. `results_v13.json` is the bundle the
prototype page (claude.ai artifact "v13 Coupling Web") was built from.

| script | what it measures | runtime |
|---|---|---|
| `stat.py` | pairwise dCor/geom/Pearson/shapes (project code), multivariate dCor (axis vs rest, group vs group), partial dCor (pair given each third and given all seven), nonlinear predictability R² + greedy predictor paths, the project's full `triples` sweep, 3-D boxiness and excess three-way volume | ~30 s |
| `geom.py` | exact fibre widths: `det(y|S) = 1 − E[width of y's interval with x_S pinned] / range(y)` for all S of size 1–3 and 8, on the near-optimal body and on the cost-free "technical" body (first 153 rows); row redundancy; pairwise geom on both bodies | ~70 s |
| `ladder.py` | greedy room-left ladder per lever (pin the lever that removes most, 1 → 8); `ladder.py [n_designs] [out]`, default 400 designs (`ladder_v13_n400.json`) | ~210 s at 400, ~25 s at 40 |
| `orders.py` | `det(y|S)` for ALL 255 pinning sets per lever (exact LPs, 40 common designs, 9 processes) and its Möbius transform: pure order-k contributions with standard errors | ~20 s |
| `cliques.py` | symmetric clique score per k-set (mean Harsanyi dividend its members exert on each other), k = 2…7 | ~20 s |
| `excess3_exact.py` | all 84 three-way excess volumes with LP-exact membership (2,500 MC points each); `stat.py`'s `tri3` used a sample hull for the numerator and is biased UP (median 0.26 vs 0.09 exact, Spearman 0.87) — use this one | ~40 s |
| `counterfactuals.py` | counterfactual designs (Molnar ch. 15 on a polytope): for 8 start designs × 9 requirements, the closest feasible design by L1 (sparse), L∞ (balanced) and the cheapest one, plus an exact Shapley split of the cost change over the 9 lever moves (2^9 cost evaluations). Feeds the artifact "v13 Design Counterfactuals" | ~10 s |
| `kvol.py` | volume lens for k = 4, 5: boxiness_k and pure k-way excess vs the intersection of (k−1)-face cylinders, from sample hulls; includes an LP-exact bias check | ~90 s |

Headline numbers (v13, ε = 0.1): no lever is a function of the others (all 8
pinned leaves 36–51 % of the range open; biomass 69 %, nuclear 87 %; 400-design ladder); the
{battery, electrolysis, DAC, CCS} block has pairwise geom 0.31–0.36 and holds 11
of the 12 strongest triples; renewables are pairwise trade-offs (geom 0.20–0.22,
PV×wind-on dCor 0.32) but their total spans 0.7–11.5 TW (70 % of the sum of
ranges) and the trio is the group least coupled to the rest (dCor 0.23); biomass
is `needed` in all four directional dependencies; partial dCor given the other
seven equals raw dCor for every pair (no mediation); the explicit cost rows add
+0.02 mean geom, most on electrolysis×DAC (+0.10) and CCS×biomass (+0.10).

Higher orders (2026-10-15, `orders.py`/`cliques.py`/`kvol.py`): pure k-way structure
falls off fast. Largest clique score 0.071 at k=3 (ely+DAC+CCS), 0.026 at k=4,
0.050 at k=5 (one standout: wOff+ely+DAC+bat+CCS), 0.014 at k=6, nothing at k=7.
Volume excess (exact at k=3): max 0.28 / median 0.09 (k=3), 0.12 (k=4, hull/hull), 0.10 (k=5, hull/hull, same five-set). The order
sums of the Möbius transform alternate in sign (saturation / inclusion–exclusion),
so read the per-set dividends, not the sums. Hull-based volumes under-fill a projection by 13 % (3-D), 20 % (4-D), 18 % (5-D);
when BOTH numerator and denominator come from hulls the excess ratio is within 0.01 of
LP-exact, when only one does (old `tri3`) it is badly biased.

What is exact vs sampled: `geom`, `joint`, every room-left / Möbius / clique number is an
exact LP per design, averaged over 40 common uniform designs (s.e. reported: ±0.02–0.04 on
room-left-with-8-pinned, ±0.007–0.011 on clique scores). dCor / MI / R² are statistics of
the cloud by nature (1,500 / 6,000-design subsamples).

Why 40 designs, and the 400-design check (2026-10-26): 40 was a runtime choice (the
255-subset Möbius sweep is 9 × 255 × 40 × 2 ≈ 184k LPs ≈ 20 s; 400 would be ~3.5 min per
script). Re-running the ladder at 400 designs (`ladder_v13_n400.json`, now the bundle's
`ladder`/`det_all`; the 40-design run is kept as `ladder_40`/`det_all_40`) moved every
room-left HEIGHT by ≤ 0.03 (s.e. ±0.01 at 400) but swapped the FIRST pin for 3 of 9 levers
(PV, DAC, battery) and reordered later steps for most, because first-step
candidates typically sit within 0.01–0.04 of each other. Read the ladder's heights, not
its order, unless the gap at that step is well above 0.03. The per-design spread is large
(p10–p90 of the open share with 8 pinned ≈ 0.2–0.65), which is the case for a per-design
"room ICE" view (see `docs/MULTIWAY_VIZ_IDEAS.md` §2.2).

## Exact, sample-free version (2026-10-31)

See `exact/README.md`: vertex enumeration of the 9-D body (207 facets, 346,174 vertices) and exact projections of every group of 2–8 levers (501 groups): boxiness to order 6, volume excess to order 4, cut depth at orders 3/4/5/8, facet structure at orders 7/8. Results in `exact/exact_v13.json`; page "v13 Exact Coupling Lattice" (https://claude.ai/artifact/6CtNp7JfcB4aJenVJeyot5).
