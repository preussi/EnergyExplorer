"""Constraint-based candidate generation: add user constraints to the polytope
and draw fresh uniform samples from the constrained near-optimal region.

Self-contained (numpy + scipy) so there is no native sampler build dependency.
Sampling is uniform hit-and-run; feasibility / a starting interior point come
from the Chebyshev center LP.
"""
from __future__ import annotations

import time
from functools import lru_cache

import numpy as np
from scipy.optimize import linprog


def chebyshev_center(A: np.ndarray, b: np.ndarray):
    """Deepest interior point of {x : A x <= b} and its inscribed-ball radius.
    Returns (x, r); r <= 0 (or None) means the polytope has no interior."""
    m, n = A.shape
    norms = np.linalg.norm(A, axis=1)
    # maximize r s.t. a_i . x + ||a_i|| r <= b_i, r >= 0
    A_ub = np.hstack([A, norms.reshape(-1, 1)])
    c = np.zeros(n + 1)
    c[-1] = -1.0
    bounds = [(None, None)] * n + [(0.0, None)]
    res = linprog(c, A_ub=A_ub, b_ub=b, bounds=bounds, method="highs")
    if not res.success:
        return None, 0.0
    return res.x[:n], float(res.x[n])


def hit_and_run(
    A: np.ndarray, b: np.ndarray, n_samples: int, x0: np.ndarray,
    seed: int = 42, burn: int = 250, thin: int = 8,
) -> np.ndarray:
    """Uniform hit-and-run over {x : A x <= b}, starting from interior point x0."""
    rng = np.random.default_rng(seed)
    n = A.shape[1]
    x = np.asarray(x0, dtype=float).copy()
    out = np.empty((n_samples, n))
    got = 0
    k = 0
    max_iter = burn + n_samples * thin + 2000
    while got < n_samples and k < max_iter:
        k += 1
        d = rng.standard_normal(n)
        d /= np.linalg.norm(d) + 1e-12
        Ad = A @ d
        resid = np.maximum(b - A @ x, 0.0)  # distance to each face (>= 0 inside)
        tmax, tmin = np.inf, -np.inf
        pos = Ad > 1e-12
        neg = Ad < -1e-12
        if pos.any():
            tmax = float(np.min(resid[pos] / Ad[pos]))
        if neg.any():
            tmin = float(np.max(resid[neg] / Ad[neg]))
        if not (tmax - tmin > 1e-12):
            continue  # degenerate direction; skip
        x = x + rng.uniform(tmin, tmax) * d
        if k > burn and (k - burn) % thin == 0:
            out[got] = x
            got += 1
    return out[:got]


def build_constraints(ds, constraints):
    """Translate physical-unit {axis, min, max} constraints into extra rows of the
    normalized polytope. A linear bound phys_i = s_i*norm_i + o_i <= hi becomes the
    row (s_i * e_i) . norm <= hi - o_i (sign handled by keeping s_i in the row)."""
    rows, bnds = [], []
    n = len(ds.axes)
    for c in constraints:
        axis = c.get("axis")
        if axis not in ds.axes:
            continue
        i = ds.axes.index(axis)
        s = float(ds._scale[i])
        o = float(ds._offset[i])
        hi = c.get("max", None)
        lo = c.get("min", None)
        if hi is not None:
            r = np.zeros(n); r[i] = s
            rows.append(r); bnds.append(hi - o)
        if lo is not None:
            r = np.zeros(n); r[i] = -s
            rows.append(r); bnds.append(-(lo - o))
    return rows, bnds


def _constrained_system(ds, constraints, budget=None):
    """Base polytope plus the user's physical-unit constraints as extra rows, and
    optionally a cost CEILING.

    `budget` is a premium on the same 0..1 band the epigraph uses (1.0 = the
    dataset's own epsilon, i.e. no extra limit). It becomes one halfspace per
    envelope piece, so the near-optimal body stays a polytope and every LP below
    keeps working unchanged. Only a ceiling is expressible: `cost >= t` is the
    complement of a convex sublevel set — see Dataset.budget_rows.
    """
    A, b = ds.A, ds.b
    rows, bnds = build_constraints(ds, constraints or [])
    if rows:
        A = np.vstack([A, np.array(rows)])
        b = np.concatenate([b, np.array(bnds)])
    if _budget_active(ds, budget):
        bA, bb = ds.budget_rows(budget)
        A = np.vstack([A, bA])
        b = np.concatenate([b, bb])
    return A, b


def _budget_active(ds, budget) -> bool:
    """A budget only bites when the dataset can price and it is under the cap."""
    return (budget is not None and getattr(ds, "has_cost", False)
            and float(budget) < 1.0 - 1e-12)


def price(ds, constraints=None, budget=None):
    """Cheapest design satisfying the current constraints — the price of the
    question the user just asked.

    Solved in the LIFTED space: minimizing the envelope `max_r (a_r·x - b_r)/k_r`
    is a minimax, so we reintroduce the epigraph variable t, keep the pieces as
    `a_r·x - k_r·t <= b_r`, and minimize t. One LP, exact, and it is the only
    honest direction to ask in — the most expensive design in a region is a
    convex MAXIMIZATION and is not answerable this way.
    """
    if not getattr(ds, "has_cost", False):
        return None
    A, b = _constrained_system(ds, constraints, budget)
    n = A.shape[1]
    # [A | 0] (x,t) <= b   and   [a_r | -k_r] (x,t) <= b_r
    A_lift = np.vstack([
        np.hstack([A, np.zeros((A.shape[0], 1))]),
        np.hstack([ds._cost_A, -ds._cost_k[:, None]]),
    ])
    b_lift = np.concatenate([b, ds._cost_b])
    c = np.zeros(n + 1)
    c[n] = 1.0
    res = linprog(c, A_ub=A_lift, b_ub=b_lift,
                  bounds=[(None, None)] * n + [(0.0, 1.0)], method="highs")
    if not res.success:
        return {"feasible": False, "premium": None, "cost": None, "delta": None}
    t = float(np.clip(res.x[n], 0.0, 1.0))
    cost = float(ds.c_star * (1.0 + ds.epsilon * t))
    return {"feasible": True, "premium": t,
            "premium_pct": float(100.0 * ds.epsilon * t),
            "cost": cost, "delta": float(cost - ds.c_star)}


# Every cache below is keyed to *its* dataset (`ds.cache`), not to module state:
# each user's session holds a different polytope, and a global cache would serve
# one user's LP results to another. A fresh Dataset starts with empty caches, so
# nothing ever needs invalidating.
def _slot(ds, key: str, default):
    """Get-or-create this dataset's cache bucket for `key`."""
    return ds.cache.setdefault(key, default)


# ---- facet shape taxonomy -------------------------------------------------
# A facet is an orthogonal projection of a convex body, so it is ALWAYS convex:
# no holes, no reflex vertices. Its bounding box is tight, so it touches all four
# sides. The only structural freedom left is therefore *which corners of the box
# it cannot reach* — which makes this classification complete rather than ad hoc.
#
# Normalizing by the facet's own bounding box makes the measure scale-free, so a
# GW x GW pair and a GW x ktCO2/h pair are directly comparable.
#
#   g_UR > 0  can't both be HIGH        -> trade-off
#   g_LL > 0  can't both be LOW         -> at least one is required
#   g_LR > 0  x high with y low is out  -> x REQUIRES y   (directional!)
#   g_UL > 0  y high with x low is out  -> y REQUIRES x
#
# The diagonals say different things: {LL,UR} constrains the sum, {UL,LR} the
# difference.
CORNERS = {"LL": (0.0, 0.0), "LR": (1.0, 0.0), "UL": (0.0, 1.0), "UR": (1.0, 1.0)}
# Below this a cut corner is not visually distinguishable from a box. Calibrated
# on polytope_13: the near-box pairs top out at 0.11, the trade-offs start at 0.25.
GAP_EPS = 0.15


def _cheb_to_segment(p, q, c) -> float:
    """min over the segment p->q of the Chebyshev distance to point c.

    Convex in the segment parameter, so ternary search converges to machine
    precision in a fixed number of steps (no sampling artefacts)."""
    def f(t: float) -> float:
        return max(abs(p[0] + (q[0] - p[0]) * t - c[0]),
                   abs(p[1] + (q[1] - p[1]) * t - c[1]))
    lo, hi = 0.0, 1.0
    for _ in range(80):
        m1, m2 = lo + (hi - lo) / 3.0, hi - (hi - lo) / 3.0
        if f(m1) < f(m2):
            hi = m2
        else:
            lo = m1
    return float(f((lo + hi) / 2.0))


def _inside(pt, poly) -> bool:
    """Ray-cast point-in-polygon (the polygon is convex and closed)."""
    x, y = pt
    inside = False
    n = len(poly)
    for k in range(n):
        x1, y1 = poly[k]
        x2, y2 = poly[(k + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                inside = not inside
    return inside


def corner_gaps(poly) -> dict[str, float] | None:
    """Chebyshev gap from each bounding-box corner to the facet, on the facet
    normalized into the unit square. 0 = that corner is attainable."""
    if poly is None or len(poly) < 3:
        return None
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 - x0 <= 0 or y1 - y0 <= 0:
        return None
    N = [((p[0] - x0) / (x1 - x0), (p[1] - y0) / (y1 - y0)) for p in poly]
    out = {}
    for name, c in CORNERS.items():
        if _inside(c, N):
            out[name] = 0.0
        else:
            out[name] = min(_cheb_to_segment(N[k], N[(k + 1) % len(N)], c)
                            for k in range(len(N)))
    return out


def classify_facet(gaps, x_axis: str, y_axis: str) -> dict:
    """Label a facet from its corner gaps. `band` and `locked` do not occur in
    polytope_13 (epsilon=0.1 is generous) but are detected so a tighter or
    uploaded polytope isn't mislabelled as one of the simple cases."""
    if not gaps:
        return {"category": "unknown", "strength": 0.0, "cut": [], "detail": ""}
    hot = {k: v for k, v in gaps.items() if v >= GAP_EPS}
    strength = max(hot.values()) if hot else 0.0
    cut = sorted(hot, key=lambda k: -hot[k])
    sx, sy = x_axis, y_axis
    if not hot:
        return {"category": "independent", "strength": 0.0, "cut": [],
                "detail": f"{sx} and {sy} can be chosen independently"}
    if "LL" in hot and "UR" in hot:
        return {"category": "band", "strength": strength, "cut": cut,
                "detail": f"{sx} and {sy} substitute one-for-one — their total is pinned"}
    if "LR" in hot and "UL" in hot:
        return {"category": "locked", "strength": strength, "cut": cut,
                "detail": f"{sx} and {sy} have to move together"}
    top = cut[0]
    if top == "UR":
        return {"category": "tradeoff", "strength": strength, "cut": cut,
                "detail": f"{sx} and {sy} cannot both be large"}
    if top == "LL":
        return {"category": "at_least_one", "strength": strength, "cut": cut,
                "detail": f"{sx} and {sy} cannot both be small — at least one is required"}
    # dependency is DIRECTIONAL: which one needs the other is the useful part
    needs, needed = (sx, sy) if top == "LR" else (sy, sx)
    return {"category": "dependency", "strength": strength, "cut": cut,
            "needs": needs, "needed": needed,
            "detail": f"{needs} at scale requires {needed}"}


def shadow(ds, x_axis: str, y_axis: str, constraints=None, n_dirs: int = 72,
           budget=None):
    """Exact 2-D shadow (orthogonal projection) of the (optionally constrained)
    polytope onto two axes, via support-function LPs: for each direction theta,
    maximize cos(t)*x_i + sin(t)*x_j over the polytope; the maximizers' (x_i, x_j)
    trace the shadow polygon. Returned in physical units."""
    if x_axis not in ds.axes or y_axis not in ds.axes:
        raise KeyError(f"unknown axis {x_axis!r}/{y_axis!r}")
    i, j = ds.axes.index(x_axis), ds.axes.index(y_axis)
    cons = constraints or []
    # only the pristine facet is cached: a constrained or budgeted one is a
    # different body, and caching it under (i, j) would serve it as the base
    key = (i, j) if not cons and not _budget_active(ds, budget) else None
    shadows = _slot(ds, "shadow", {})   # (i, j) -> unconstrained shadow result
    if key is not None and key in shadows:
        return shadows[key]

    A, b = _constrained_system(ds, cons, budget)
    n = len(ds.axes)
    bounds = [(None, None)] * n
    pts = []
    for th in np.linspace(0.0, 2.0 * np.pi, n_dirs, endpoint=False):
        c = np.zeros(n)
        c[i] = -np.cos(th)
        c[j] = -np.sin(th)
        res = linprog(c, A_ub=A, b_ub=b, bounds=bounds, method="highs")
        if res.success:
            pts.append((float(res.x[i]), float(res.x[j])))

    opt_phys = [
        float(ds.optimum_norm[i] * ds._scale[i] + ds._offset[i]),
        float(ds.optimum_norm[j] * ds._scale[j] + ds._offset[j]),
    ]
    base = {"x": x_axis, "y": y_axis, "optimum": opt_phys}

    if not pts:
        result = {**base, "feasible": False, "polygon": [], "boxiness": None}
        return result

    P = np.unique(np.round(np.array(pts), 9), axis=0)
    if P.shape[0] >= 3:
        try:
            from scipy.spatial import ConvexHull, QhullError
            hull = ConvexHull(P)
            poly = P[hull.vertices]
            area = float(hull.volume)  # 2-D: volume == area
        except QhullError:
            # collinear: order along the dominant direction -> segment
            d = P - P.mean(0)
            order = np.argsort(d @ d.std(0))
            poly = P[order][[0, -1]]
            area = 0.0
    else:
        poly = P
        area = 0.0

    w = float(P[:, 0].max() - P[:, 0].min())
    h = float(P[:, 1].max() - P[:, 1].min())
    boxiness = float(area / (w * h)) if w > 0 and h > 0 else 0.0
    poly_phys = [
        [float(p[0] * ds._scale[i] + ds._offset[i]), float(p[1] * ds._scale[j] + ds._offset[j])]
        for p in poly
    ]
    gaps = corner_gaps(poly_phys)
    shape = classify_facet(gaps, x_axis, y_axis)
    result = {**base, "feasible": True, "polygon": poly_phys, "boxiness": boxiness,
              "corner_gaps": gaps, "shape": shape}
    if key is not None:
        shadows[key] = result
    return result


def _support_polygon(A, b, w1, w2, n_dirs: int):
    """Shadow of {x : A x <= b} under the linear map x -> (w1.x, w2.x), by
    support-function LPs. Returns the hull vertices in order, or [] if empty."""
    n = A.shape[1]
    bounds = [(None, None)] * n
    pts = []
    for th in np.linspace(0.0, 2.0 * np.pi, n_dirs, endpoint=False):
        c = -(np.cos(th) * w1 + np.sin(th) * w2)
        res = linprog(c, A_ub=A, b_ub=b, bounds=bounds, method="highs")
        if res.success:
            pts.append((float(w1 @ res.x), float(w2 @ res.x)))
    if not pts:
        return []
    P = np.unique(np.round(np.array(pts), 9), axis=0)
    if P.shape[0] < 3:
        return P.tolist()
    try:
        from scipy.spatial import ConvexHull, QhullError
        return P[ConvexHull(P).vertices].tolist()
    except QhullError:
        return P.tolist()


def outline(ds, w1, w2, constraints=None, budget=None, levels=(), n_dirs: int = 64):
    """The exact outline of the near-optimal body under ANY linear 2-D projection
    of the normalized axes — which is what every Map projection is (PCA loadings,
    star-coordinate anchors). `shadow()` is the special case w = unit vectors.

    A projected sample cloud is a blob with no edge: hit-and-run thins out toward
    the boundary, so where the dots stop says nothing about where the body stops.
    This is the real edge, and it is what makes the Map readable as a map.

    `levels` adds one polygon per cost ceiling (same 0..1 band as `budget`) on the
    UNCONSTRAINED body: nested contours of "reachable within this budget". Each
    one is exact in the direction that matters — a position outside it cannot be
    built for that money by ANY design. Inside means some design there can, not
    that the dot drawn there does.

    Not cached: the frame is a request parameter (star anchors move under the
    user's hand) and it is ~64 LPs, a few tens of ms.
    """
    n = len(ds.axes)
    w1 = np.asarray(w1, dtype=float)
    w2 = np.asarray(w2, dtype=float)
    if w1.shape != (n,) or w2.shape != (n,):
        raise KeyError(f"projection weights must have {n} entries (one per axis)")
    A, b = _constrained_system(ds, constraints or [], budget)
    poly = _support_polygon(A, b, w1, w2, n_dirs)
    rings = []
    if getattr(ds, "has_cost", False):
        for lv in levels:
            lv = float(lv)
            if not (0.0 < lv < 1.0):
                continue
            rA, rb = _constrained_system(ds, [], lv)
            rp = _support_polygon(rA, rb, w1, w2, max(24, n_dirs // 2))
            if len(rp) >= 3:
                rings.append({"level": lv, "polygon": rp})
    return {"feasible": len(poly) >= 3, "polygon": poly, "rings": rings}


def hit_and_run_chords(A, b, n_iter: int, x0, seed: int = 42, burn: int = 250, L=None):
    """Hit-and-run that keeps every CHORD, not just the point drawn on it.

    Returns (X, D, T0, T1): at step k the walk stood at X[k], drew direction
    D[k], and the body's chord through it was X[k] + t·D[k], t in [T0[k], T1[k]].
    The next point is uniform on that chord — a distribution we know exactly, so
    an estimator can integrate along it instead of using the one sampled point.

    `L` (n x n) shapes the directions: d = L·z instead of isotropic z. Any
    full-support symmetric direction law keeps the uniform distribution
    stationary; choosing L as a square root of the body's covariance ("rounding")
    makes the walk step as far along the body's long axes as its short ones.
    """
    rng = np.random.default_rng(seed)
    n = A.shape[1]
    x = np.asarray(x0, dtype=float).copy()
    X = np.empty((n_iter, n)); D = np.empty((n_iter, n))
    T0 = np.empty(n_iter); T1 = np.empty(n_iter)
    got, k, max_iter = 0, 0, burn + n_iter + 2000
    while got < n_iter and k < max_iter:
        k += 1
        d = rng.standard_normal(n)
        if L is not None:
            d = L @ d
        d /= np.linalg.norm(d) + 1e-12
        Ad = A @ d
        resid = np.maximum(b - A @ x, 0.0)
        tmax, tmin = np.inf, -np.inf
        pos = Ad > 1e-12
        neg = Ad < -1e-12
        if pos.any():
            tmax = float(np.min(resid[pos] / Ad[pos]))
        if neg.any():
            tmin = float(np.max(resid[neg] / Ad[neg]))
        if not (tmax - tmin > 1e-12) or not np.isfinite(tmax - tmin):
            continue
        if k > burn:
            X[got] = x; D[got] = d; T0[got] = tmin; T1[got] = tmax
            got += 1
        x = x + rng.uniform(tmin, tmax) * d
    return X[:got], D[:got], T0[:got], T1[:got]


def _round_L(ds):
    """Square root of the base cloud's covariance, for shaping walk directions.
    Free (the cloud exists) and cached per dataset. Used for constrained bodies
    too: any L keeps the walk correct, a roughly-right one keeps it fast."""
    L = ds.cache.get("round_L")
    if L is None:
        X = ds.get_samples(None, "norm")
        L = np.linalg.cholesky(np.cov(X.T) + 1e-9 * np.eye(X.shape[1]))
        ds.cache["round_L"] = L
    return L


def density_grid(ds, w1, w2, constraints=None, budget=None, grid: int = 64,
                 n_iter: int | None = None, strata: int = 16, seed: int = 42):
    """The density of designs under a linear 2-D projection, on a grid — the
    Rao-Blackwellised way.

    Binning sampled POINTS spends one deposit per design and throws away what the
    sampler knew: each hit-and-run step draws a whole chord through the body, and
    the next design is uniform along it. Depositing the chord itself (here as
    `strata` jittered points per chord, i.e. the conditional expectation by
    stratified quadrature) uses every step of the walk — no thinning — and
    spreads each over many cells. The walk's directions are also shaped by the
    cloud's covariance (`_round_L`), which is where most of the gain comes from:
    the residual error of a chord estimate is the walk's mixing, not bin noise.

    Measured on v13's PCA frame, L1 error of the (lightly smoothed) density
    against a 600k-step reference, whose own noise floor is ~0.04:
        4,000 thinned points (32k steps, 0.40 s)   0.308
        20,000 thinned points (160k steps, 2.0 s)  0.122   <- the base cloud
        chords, isotropic, 40k steps (0.56 s)      0.144
        chords, rounded,   40k steps (0.56 s)      0.084   <- a question
        chords, rounded,  100k steps (1.4 s)       0.057   <- the pristine body

    Honours the current constraints and budget: it is the density of the body
    being asked about, so nothing in it can violate the question.

    Returns `values` row-major (iy * grid + ix), scaled so the densest cell is 1,
    over the exact extent of the projection (four LPs), in w·x over NORMALIZED x.
    """
    k = len(ds.axes)
    w1 = np.asarray(w1, dtype=float)
    w2 = np.asarray(w2, dtype=float)
    if w1.shape != (k,) or w2.shape != (k,):
        raise KeyError(f"projection weights must have {k} entries (one per axis)")
    grid = int(max(16, min(grid, 128)))
    A, b = _constrained_system(ds, constraints or [], budget)
    x0, radius = chebyshev_center(A, b)
    if x0 is None or radius < 1e-7:
        return {"feasible": False}
    ext = []
    for w in (w1, w2):
        lo = linprog(w, A_ub=A, b_ub=b, bounds=[(None, None)] * k, method="highs")
        hi = linprog(-w, A_ub=A, b_ub=b, bounds=[(None, None)] * k, method="highs")
        if not (lo.success and hi.success) or not (-hi.fun - lo.fun > 1e-12):
            return {"feasible": False}
        ext.append([float(lo.fun), float(-hi.fun)])
    # the pristine body is asked for once and cached, so it gets the long walk
    if n_iter is None:
        n_iter = 40000 if (constraints or _budget_active(ds, budget)) else 100000
    X, D, T0, T1 = hit_and_run_chords(A, b, int(max(2000, min(n_iter, 200000))), x0,
                                      seed=seed, L=_round_L(ds))
    rng = np.random.default_rng(seed + 1)
    # stratified positions along each chord: one jittered point per stratum
    S = (np.arange(strata)[None, :] + rng.random((len(T0), strata))) / strata
    T = T0[:, None] + (T1 - T0)[:, None] * S
    U = (X @ w1)[:, None] + T * (D @ w1)[:, None]
    V = (X @ w2)[:, None] + T * (D @ w2)[:, None]
    H, _, _ = np.histogram2d(U.ravel(), V.ravel(), bins=grid, range=ext)
    H = H.T                                   # histogram2d is [x, y]; we want rows = y
    m = float(H.max())
    if m <= 0:
        return {"feasible": False}
    return {"feasible": True, "grid": grid, "x": ext[0], "y": ext[1],
            "values": np.round(H / m, 4).ravel().tolist(), "chords": int(len(T0))}


def pair_density(ds, x_axis: str, y_axis: str, constraints=None, budget=None):
    """`density_grid` for one axis pair, in PHYSICAL units — the facet's density.
    The pristine one is cached per pair (it is what every facet opens on)."""
    if x_axis not in ds.axes or y_axis not in ds.axes:
        raise KeyError(f"unknown axis {x_axis!r}/{y_axis!r}")
    i, j = ds.axes.index(x_axis), ds.axes.index(y_axis)
    cons = constraints or []
    key = (i, j) if not cons and not _budget_active(ds, budget) else None
    cache = _slot(ds, "pair_density", {})
    if key is not None and key in cache:
        return cache[key]
    k = len(ds.axes)
    w1 = np.zeros(k); w1[i] = ds._scale[i]
    w2 = np.zeros(k); w2[j] = ds._scale[j]
    out = density_grid(ds, w1, w2, cons, budget)
    if out.get("feasible"):
        out["x"] = [v + float(ds._offset[i]) for v in out["x"]]
        out["y"] = [v + float(ds._offset[j]) for v in out["y"]]
    out = {**out, "x_axis": x_axis, "y_axis": y_axis}
    if key is not None:
        cache[key] = out
    return out


def design_at(ds, w1, w2, p, constraints=None, budget=None):
    """A real design that lands exactly on a clicked Map position.

    The designs projecting to one point form a whole (n-2)-dimensional slice of
    the body, so "the design here" needs a rule. With cost information it is the
    CHEAPEST one there (one LP in the lifted space, like `price`) — deterministic,
    and the one a decision-maker would ask for first. Without cost it is the mean
    of the slice's per-axis extreme designs, a central point of it.

    Honours the current constraints and budget, so a click outside the region
    comes back infeasible rather than quietly returning something else.
    """
    k = len(ds.axes)
    w1 = np.asarray(w1, dtype=float)
    w2 = np.asarray(w2, dtype=float)
    if w1.shape != (k,) or w2.shape != (k,) or len(p) != 2:
        raise KeyError(f"projection weights must have {k} entries and p two")
    A, b = _constrained_system(ds, constraints or [], budget)
    Aeq, beq = np.vstack([w1, w2]), np.asarray(p, dtype=float)
    free = [(None, None)] * k
    x = None
    if getattr(ds, "has_cost", False):
        A_lift = np.vstack([
            np.hstack([A, np.zeros((A.shape[0], 1))]),
            np.hstack([ds._cost_A, -ds._cost_k[:, None]]),
        ])
        c = np.zeros(k + 1)
        c[k] = 1.0
        res = linprog(c, A_ub=A_lift, b_ub=np.concatenate([b, ds._cost_b]),
                      A_eq=np.hstack([Aeq, np.zeros((2, 1))]), b_eq=beq,
                      bounds=free + [(0.0, 1.0)], method="highs")
        if res.success:
            x = res.x[:k]
    else:
        xs = []
        for i in range(k):
            for sgn in (1.0, -1.0):
                c = np.zeros(k)
                c[i] = sgn
                res = linprog(c, A_ub=A, b_ub=b, A_eq=Aeq, b_eq=beq, bounds=free, method="highs")
                if res.success:
                    xs.append(res.x)
        if xs:
            x = np.mean(xs, axis=0)
    if x is None:
        return {"feasible": False}
    out = {"feasible": True, "norm": x.astype(float).tolist(),
           "values": (x * ds._scale + ds._offset).astype(float).tolist(),
           "rule": "cheapest" if getattr(ds, "has_cost", False) else "central"}
    if getattr(ds, "has_cost", False):
        t = float(ds.cost_norm(x[None, :])[0])
        out["cost_premium"] = t
        out["premium_pct"] = float(100.0 * ds.epsilon * t)
        out["cost"] = float(ds.cost_phys(x[None, :])[0])
    return out


# ---- three-way structure: what a THIRD lever does to a pair's facet -----------
# The matrix reads the body two axes at a time, and a pairwise view is blind to a
# constraint that only binds three at once: in the unit cube, `x + y + z <= 2`
# leaves every pairwise shadow a full square. What does show it is CONDITIONING —
# hold z in its upper (or lower) half and look at the x-y facet again.
#
# Two things can then shrink the facet, and they must be told apart:
#   * z narrows x's range, or y's, on its own. That is pairwise coupling (the x-z
#     and y-z facets already say it), and it clips the facet with a RECTANGLE:
#     the bounding box of the conditioned facet, i.e. the two exact ranges.
#   * z removes COMBINATIONS of x and y that each still allows separately. That is
#     the part no pair of axes can show.
# So:  total = 1 - area(cond) / area(base)
#      joint = 1 - area(cond) / area(base ∩ bbox(cond))
# `joint` is 0 for any body whose constraints touch two axes at a time, and all
# of it is exact up to the polygon resolution (areas of LP shadows — no samples).
def _area(poly) -> float:
    P = np.asarray(poly, dtype=float)
    if P.ndim != 2 or len(P) < 3:
        return 0.0
    x, y = P[:, 0], P[:, 1]
    return 0.5 * abs(float(x @ np.roll(y, -1) - y @ np.roll(x, -1)))


def _clip_rect(poly, x0, x1, y0, y1):
    """Sutherland-Hodgman clip of a convex polygon to an axis-aligned rectangle."""
    out = [tuple(p) for p in poly]
    for axis, bound, keep_le in ((0, x1, True), (0, x0, False), (1, y1, True), (1, y0, False)):
        if not out:
            break
        src, out = out, []
        inside = (lambda p: p[axis] <= bound + 1e-12) if keep_le else (lambda p: p[axis] >= bound - 1e-12)
        for k in range(len(src)):
            a, b = src[k], src[(k + 1) % len(src)]
            ia, ib = inside(a), inside(b)
            if ia:
                out.append(a)
            if ia != ib:
                t = (bound - a[axis]) / ((b[axis] - a[axis]) or 1e-300)
                out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
    return out


def _axis_range(ds, axis: str, constraints=None, budget=None):
    for r in flexibility(ds, constraints or [], budget)["ranges"]:
        if r["axis"] == axis:
            return r["min"], r["max"]
    return None, None


def _joint_effect(base_poly, cond_poly):
    """(total, joint) for one conditioned facet — see the block comment above."""
    a0, a1 = _area(base_poly), _area(cond_poly)
    if a0 <= 0:
        return 0.0, 0.0
    if a1 <= 0:
        return 1.0, 0.0            # nothing survives: no combination to speak of
    C = np.asarray(cond_poly, dtype=float)
    box = _clip_rect(base_poly, C[:, 0].min(), C[:, 0].max(), C[:, 1].min(), C[:, 1].max())
    ab = _area(box)
    total = max(0.0, 1.0 - a1 / a0)
    joint = max(0.0, 1.0 - a1 / ab) if ab > 0 else 0.0
    return total, joint


def _joint_levers(ds, x_axis: str, y_axis: str, n_dirs: int = 36):
    """For one pair, how every OTHER axis reshapes its facet when held in its
    upper or lower half. Sorted by `joint`, strongest first. Cached per pair
    (base body only). Feeds `triples` — the DISCOVERY of three-way structure.
    The facet's own chips use `third_levers` below, which answers a different,
    decision-shaped question."""
    if x_axis not in ds.axes or y_axis not in ds.axes:
        raise KeyError(f"unknown axis {x_axis!r}/{y_axis!r}")
    cache = _slot(ds, "joint_levers", {})
    key = (x_axis, y_axis)
    if key in cache:
        return cache[key]
    base = shadow(ds, x_axis, y_axis)["polygon"]
    out = []
    for z in ds.axes:
        if z in (x_axis, y_axis):
            continue
        lo, hi = _axis_range(ds, z)
        if lo is None or hi is None or hi - lo <= 0:
            continue
        mid = lo + 0.5 * (hi - lo)
        best = None
        for side, con in (("high", {"axis": z, "min": mid}), ("low", {"axis": z, "max": mid})):
            s_ = shadow(ds, x_axis, y_axis, [con], n_dirs=n_dirs)
            total, joint = _joint_effect(base, s_.get("polygon") or [])
            if best is None or joint > best["joint"]:
                best = {"axis": z, "side": side, "threshold": float(mid),
                        "total": float(total), "joint": float(joint)}
        out.append(best)
    out.sort(key=lambda e: -e["joint"])
    cache[key] = out
    return out


def third_levers(ds, x_axis: str, y_axis: str):
    """For one pair: how much each OTHER lever's room depends on where you stand
    in the pair's facet. This is what ranks the facet's "this choice also limits"
    chips.

    For a third lever z, `zmax(x, y)` is the most z still possible at a point of
    the facet and `zmin(x, y)` the least. Both are evaluated (two LPs each) on a
    lattice of points inside the facet, and

        swing_high = mean over the facet of (hi - zmax) / (hi - lo)
        swing_low  = mean over the facet of (zmin - lo) / (hi - lo)

    i.e. the share of z's own range that standing somewhere in this facet takes
    away ON AVERAGE, from the top or from the bottom. `swing` is the larger.

    The WORST corner was tried first (zmax is concave, so its minimum sits at a
    facet vertex and is exact) and rejected as a ranking: on v13 it reads 72-99%
    for every lever of every pair, because an extreme corner of any facet spends
    the whole cost allowance. It is still returned (`ceil_min`, `floor_max`) for
    the tooltip, where "at worst" is a fair thing to say.

    (`joint`, used for the three-way list, asks something else — whether the
    effect is beyond what the pairwise facets already imply. That is the right
    question for discovery and the wrong one for a decision: someone choosing a
    point here wants to know what it costs them elsewhere, whatever the cause.)
    """
    if x_axis not in ds.axes or y_axis not in ds.axes:
        raise KeyError(f"unknown axis {x_axis!r}/{y_axis!r}")
    cache = _slot(ds, "third_levers", {})
    key = (x_axis, y_axis)
    if key in cache:
        return cache[key]
    P = np.asarray(shadow(ds, x_axis, y_axis)["polygon"], dtype=float)
    out = []
    if len(P) >= 3:
        # an 8x8 lattice over the bounding box, kept where it falls inside the
        # facet — plus the vertices pulled a hair inward for the worst case
        (x0, y0), (x1, y1) = P.min(axis=0), P.max(axis=0)
        gx = x0 + (np.arange(8) + 0.5) / 8 * (x1 - x0)
        gy = y0 + (np.arange(8) + 0.5) / 8 * (y1 - y0)
        inner = [(a, b) for a in gx for b in gy if _inside((a, b), P.tolist())]
        verts = (P + 0.005 * (P.mean(axis=0) - P)).tolist()
        for z in ds.axes:
            if z in (x_axis, y_axis):
                continue
            lo, hi = _axis_range(ds, z)
            if lo is None or hi is None or hi - lo <= 0:
                continue
            span = hi - lo
            ups, downs = [], []
            for a, b in inner:
                r = range_at(ds, x_axis, y_axis, z, float(a), float(b))
                if r.get("feasible"):
                    ups.append((hi - r["max"]) / span)
                    downs.append((r["min"] - lo) / span)
            ceil_min, floor_max = hi, lo
            for a, b in verts:
                r = range_at(ds, x_axis, y_axis, z, float(a), float(b))
                if r.get("feasible"):
                    ceil_min = min(ceil_min, r["max"])
                    floor_max = max(floor_max, r["min"])
            up = float(np.clip(np.mean(ups), 0, 1)) if ups else 0.0
            down = float(np.clip(np.mean(downs), 0, 1)) if downs else 0.0
            out.append({"axis": z, "lo": float(lo), "hi": float(hi),
                        "ceil_min": float(ceil_min), "floor_max": float(floor_max),
                        "swing_high": up, "swing_low": down, "swing": max(up, down),
                        "side": "high" if up >= down else "low"})
    out.sort(key=lambda e: -e["swing"])
    cache[key] = out
    return out


def _nice_ticks(lo: float, hi: float, n: int = 7) -> list[float]:
    """Round values strictly inside (lo, hi), about `n` of them — steps of
    1/2/2.5/5 x 10^k, like an axis. The contours sit on these so their values can
    be read (and remembered) instead of being arbitrary fractions of a range."""
    span = hi - lo
    if not (span > 0):
        return []
    raw = span / max(1, n + 1)
    mag = 10.0 ** np.floor(np.log10(raw))
    step = next((m * mag for m in (1.0, 2.0, 2.5, 5.0, 10.0) if m * mag >= raw), 10.0 * mag)
    first = np.ceil((lo + 1e-9 * span) / step) * step
    ticks = np.arange(first, hi - 1e-9 * span, step)
    return [float(t) for t in ticks if lo < t < hi]


def conditional_facet(ds, x_axis: str, y_axis: str, z_axis: str,
                      n_levels: int = 10, constraints=None, budget=None):
    """Nested contours of a third lever over a pair's facet.

    `floor[i]` is the exact x-y facet of the designs with z >= t_i, `ceiling[i]`
    of those with z <= t_i. Read as a topographic map: z's highest feasible value
    is a CONCAVE function over the facet and `floor` are its level sets (nested,
    shrinking as t rises); `ceiling` are the level sets of its lowest feasible
    value. If z were independent of the pair every contour would coincide with
    the facet's own outline — the distance between them IS the dependence.

    The levels are round values of z (`_nice_ticks`), about `n_levels` of them.
    Nothing dictates the count — it used to be a hard-coded three at 25/50/75% of
    the range, which was both too coarse to read a gradient from and landed on
    values like 1,344.03. Each contour is one 48-LP shadow (~40 ms), so the count
    is a legibility choice, not a cost one.

    Honours the current constraints and budget, so it stays the facet of the
    question being asked.
    """
    for a in (x_axis, y_axis, z_axis):
        if a not in ds.axes:
            raise KeyError(f"unknown axis {a!r}")
    if len({x_axis, y_axis, z_axis}) < 3:
        raise KeyError("x, y and z must be three different axes")
    cons = list(constraints or [])
    lo, hi = _axis_range(ds, z_axis, cons, budget)
    base = {"x": x_axis, "y": y_axis, "z": z_axis, "range": [lo, hi],
            "floor": [], "ceiling": []}
    if lo is None or hi is None or hi - lo <= 0:
        return base
    for t in _nice_ticks(lo, hi, int(max(2, min(n_levels, 14)))):
        for name, con in (("floor", {"axis": z_axis, "min": t}),
                          ("ceiling", {"axis": z_axis, "max": t})):
            s_ = shadow(ds, x_axis, y_axis, cons + [con], n_dirs=48, budget=budget)
            if s_.get("feasible") and len(s_["polygon"]) >= 3 and _area(s_["polygon"]) > 0:
                base[name].append({"t": float(t), "polygon": s_["polygon"]})
    return base


def range_at(ds, x_axis: str, y_axis: str, z_axis: str, px: float, py: float,
             constraints=None, budget=None):
    """The exact interval a third lever has to land in at ONE point of a facet:
    min and max of z over the designs with x = px and y = py (two LPs), under the
    current constraints and budget. This is what the facet's hover readout shows —
    the contours only bracket it."""
    for a in (x_axis, y_axis, z_axis):
        if a not in ds.axes:
            raise KeyError(f"unknown axis {a!r}")
    if len({x_axis, y_axis, z_axis}) < 3:
        raise KeyError("x, y and z must be three different axes")
    A, b = _constrained_system(ds, constraints or [], budget)
    k = len(ds.axes)
    i, j, z = ds.axes.index(x_axis), ds.axes.index(y_axis), ds.axes.index(z_axis)
    Aeq = np.zeros((2, k))
    Aeq[0, i] = 1.0
    Aeq[1, j] = 1.0
    beq = np.array([(px - ds._offset[i]) / ds._scale[i], (py - ds._offset[j]) / ds._scale[j]])
    c = np.zeros(k)
    c[z] = 1.0
    out = []
    for sgn in (1.0, -1.0):
        res = linprog(sgn * c, A_ub=A, b_ub=b, A_eq=Aeq, b_eq=beq,
                      bounds=[(None, None)] * k, method="highs")
        if not res.success:
            return {"feasible": False}
        out.append(float(res.x[z] * ds._scale[z] + ds._offset[z]))
    return {"feasible": True, "min": min(out), "max": max(out)}


def triples(ds, budget_s: float = 20.0):
    """Every triple with structure no pair shows, strongest first.

    Sweeps `third_levers` over the pairs, most-coupled first, until `budget_s` is
    spent (C(n,2)·(n-2)·2 shadows — the cubic term). Each triple is reported once,
    in the role assignment (which two form the facet, which one conditions it)
    where the effect is largest. Only a COMPLETE sweep is cached.
    """
    cached = ds.cache.get("triples")
    if cached is not None:
        return cached
    n = len(ds.axes)
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n)]
    dep = ds.cache.get("dependence", {}).get("chrrt")
    if dep and dep.get("dcor"):
        D = dep["dcor"]
        pairs.sort(key=lambda ij: -D[ij[0]][ij[1]])
    best: dict[frozenset, dict] = {}
    t0, done = time.perf_counter(), 0
    for i, j in pairs:
        if time.perf_counter() - t0 > budget_s:
            break
        x, y = ds.axes[i], ds.axes[j]
        for e in _joint_levers(ds, x, y, n_dirs=24):
            k = frozenset((x, y, e["axis"]))
            if k not in best or e["joint"] > best[k]["joint"]:
                best[k] = {"x": x, "y": y, "z": e["axis"], "side": e["side"],
                           "threshold": e["threshold"], "joint": e["joint"],
                           "total": e["total"]}
        done += 1
    items = sorted(best.values(), key=lambda e: -e["joint"])
    out = {"triples": items, "complete": done == len(pairs),
           "pairs_done": done, "pairs_total": len(pairs)}
    if out["complete"]:
        ds.cache["triples"] = out
    return out


def shadow_pairs(ds, budget_s: float = 25.0):
    """Every axis pair (C(n,2)) with its exact shadow: boxiness, corner gaps, shape
    and the polygon itself.

    The polygon rides along so the matrix can draw all its mini-outlines from ONE
    response. It used to fetch them per pair — 36 requests at 9 axes, but 276 at the
    24-axis cap, which is a request storm for data we already have here.

    **Bounded.** This is the quadratic term of a build: 36 pairs ≈ 2.4 s, but 276
    ≈ 47 s. Pairs are computed most-coupled-first (so the interesting ones are
    ready) until `budget_s` is spent; the rest come back `pending` and are filled in
    on demand by `/api/shadow`, which caches into the same slot.
    """
    cached = ds.cache.get("shadow_pairs")
    if cached is not None:
        return cached

    n = len(ds.axes)
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n)]
    # most-coupled first, when dependence is already warm (it is: _warm runs it first)
    dep = ds.cache.get("dependence", {}).get("chrrt")
    if dep and dep.get("dcor"):
        D = dep["dcor"]
        pairs.sort(key=lambda ij: -D[ij[0]][ij[1]])

    out, t0, spent = [], time.perf_counter(), False
    for i, j in pairs:
        x, y = ds.axes[i], ds.axes[j]
        if spent:
            out.append({"x": x, "y": y, "boxiness": None, "corner_gaps": None,
                        "shape": None, "polygon": None, "pending": True})
            continue
        s_ = shadow(ds, x, y)
        out.append({"x": x, "y": y, "boxiness": s_["boxiness"],
                    "corner_gaps": s_.get("corner_gaps"), "shape": s_.get("shape"),
                    "polygon": s_.get("polygon"), "pending": False})
        if time.perf_counter() - t0 > budget_s:
            spent = True
    out.sort(key=lambda e: e["boxiness"] if e["boxiness"] is not None else 1.0)
    # only cache a COMPLETE sweep: a truncated one would freeze the pending pairs
    if not spent:
        ds.cache["shadow_pairs"] = out
    return out


# dependence matrices are computed once per sampler on a subsample (ds.cache)
_DEPENDENCE_N = 1500   # subsample size: distance correlation is O(n^2) in memory


def _double_centered(x: np.ndarray) -> np.ndarray:
    """Double-centered pairwise-distance matrix of a 1-D variable (for dCov)."""
    D = np.abs(x[:, None] - x[None, :])
    return D - D.mean(0, keepdims=True) - D.mean(1, keepdims=True) + D.mean()


def dependence(ds, sampler: str, n: int = _DEPENDENCE_N) -> dict:
    """Pairwise statistical dependence between the 9 technology axes, three ways:

    - **distance correlation** (dcor): 0 iff independent, [0,1], catches nonlinear /
      non-monotonic coupling. The statistical analogue of the geometric facet
      'boxiness' — what actually trades off in the uniform near-optimal cloud.
    - **mutual information** (mi): k-NN (KSG-style) estimate, no binning; raw nats.
    - **pearson**: the linear baseline, and the only one of the three with a SIGN.
      Measured on both shipped datasets it ranks the pairs almost exactly as dcor
      does (Spearman of |pearson| vs dcor: 0.97 on v13, 0.95 on the demo), so the
      matrix now opens on it; an earlier version of this line called it
      "near-useless here", which the numbers do not support.

    All three are affine-invariant per axis, so normalized vs physical units give
    identical results; computed on a deterministic subsample (dCor is O(n^2)).
    Cached per sampler (the samples are static)."""
    dep_cache = _slot(ds, "dependence", {})       # sampler -> matrices
    if sampler in dep_cache:
        return dep_cache[sampler]

    X_full = ds.get_samples(sampler, "norm")          # (N, 10)
    N, d = X_full.shape
    rng = np.random.default_rng(42)
    idx = np.sort(rng.choice(N, size=min(n, N), replace=False))
    X = X_full[idx]                                   # (n, 10)

    # ---- distance correlation: one double-centered matrix per axis, then every
    # pair is a cheap elementwise-product mean (dCov^2). ----
    A = [_double_centered(X[:, k]) for k in range(d)]
    dvar2 = np.array([float((A[k] * A[k]).mean()) for k in range(d)])
    dcor = np.eye(d)
    for i in range(d):
        for j in range(i + 1, d):
            dcov2 = float((A[i] * A[j]).mean())
            denom = np.sqrt(dvar2[i] * dvar2[j])
            v = np.sqrt(max(dcov2, 0.0) / denom) if denom > 0 else 0.0
            dcor[i, j] = dcor[j, i] = v

    # ---- mutual information: k-NN estimator, per target column ----
    from sklearn.feature_selection import mutual_info_regression
    mi = np.zeros((d, d))
    for k in range(d):
        col = mutual_info_regression(X, X[:, k], discrete_features=False,
                                     n_neighbors=3, random_state=42)
        mi[k] = col
    mi = (mi + mi.T) / 2.0           # symmetrize the estimator
    np.fill_diagonal(mi, 0.0)        # self-MI (entropy) is not comparable; drop it

    # ---- pearson (linear baseline) ----
    pearson = np.corrcoef(X, rowvar=False)

    result = {
        "sampler": sampler,
        "axes": ds.axes,
        "n": int(X.shape[0]),
        "dcor": dcor.tolist(),
        "mi": mi.tolist(),
        "pearson": pearson.tolist(),
    }
    dep_cache[sampler] = result
    return result


_GEOM_SWEEP_MAX_AXES = 16   # C(16,2) shadows ~ 15 s, inside shadow_pairs' 25 s budget


def geometric_coupling(ds):
    """Coupling read off the exact FACETS instead of the sample cloud.

    `1 - boxiness` per pair: the fraction of the rectangle of individually
    possible combinations that is NOT jointly possible. The shadow's bounding box
    IS the pair of exact per-axis feasible ranges (verified against
    `flexibility`), so this is scale-free and comparable across pairs.

    Deterministic and sample-free — but it answers a different question from
    distance correlation, and the two disagree in both directions (Spearman 0.62
    on v13). Geometry asks whether a combination is POSSIBLE, counting excluded
    area; dCor asks how the designs actually DISTRIBUTE, weighting each
    combination by how many complete designs realize it. Neither is the "true"
    one: `DAC x biomass` is nearly a full box (rank 25 here) yet the second
    strongest statistically, and `electrolysis x ccs_lump` is the reverse.

    Free: it reads the shadows the build already computed — and ONLY those. It
    never starts a sweep of its own: `/api/dependence` calls this on every
    request, and a truncated sweep is not cached, so going through
    `shadow_pairs` re-entered the 25 s budget each time on a 16+-axis polytope.

    Returns None unless EVERY pair's facet is in the cache. A missing pair used
    to be left at 0.0, and a cell reading 0 is a claim ("geometrically
    independent"), not an absence of data — on a truncated sweep that was most of
    the matrix. The metric is simply not offered until the facets exist (the
    matrix fetches the pending ones singly, into this same cache).
    """
    n = len(ds.axes)
    # A session rebuilt from its recipe (eviction, restart) has cold caches. Where
    # the whole sweep fits its budget, run it — it completes and is cached, so
    # this happens once. Past that size it would truncate, so don't start it.
    if "shadow_pairs" not in ds.cache and n <= _GEOM_SWEEP_MAX_AXES:
        shadow_pairs(ds)
    shadows = ds.cache.get("shadow", {})
    M = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            s_ = shadows.get((i, j)) or shadows.get((j, i))
            if not s_ or s_.get("boxiness") is None:
                return None
            v = max(0.0, min(1.0, 1.0 - float(s_["boxiness"])))
            M[i][j] = M[j][i] = v
    return M


@lru_cache(maxsize=64)
def one_budget_baseline(n: int) -> dict:
    """What every pair of the matrix would read on a body with NO structure to
    find: `n` identical levers under one shared budget (x >= 0, sum(x) <= 1).

    A uniform sample of that body is Dirichlet(1, ..., 1) on n+1 parts, so:
    pearson is exactly -1/n, `geom` is exactly 0.5 (every pair's facet is the
    triangle that fills half its box), and dcor / mi are measured once on a seeded
    sample with the same estimators the matrix uses. It is the legend's reference
    mark: a cell at or below it shows no more than a single shared budget would.
    Depends only on n, never on a dataset, so a module-level cache is safe here.
    """
    if n < 2:
        return {}
    rng = np.random.default_rng(0)
    X = rng.dirichlet(np.ones(n + 1), size=2000)[:, :n]
    A0, A1 = _double_centered(X[:, 0]), _double_centered(X[:, 1])
    dcor = float(np.sqrt(max(float((A0 * A1).mean()), 0.0)
                         / np.sqrt(float((A0 * A0).mean()) * float((A1 * A1).mean()))))
    from sklearn.feature_selection import mutual_info_regression
    mi = float(np.mean([
        mutual_info_regression(X[:, [1]], X[:, 0], n_neighbors=3, random_state=42)[0],
        mutual_info_regression(X[:, [0]], X[:, 1], n_neighbors=3, random_state=42)[0],
    ]))
    return {"dcor": dcor, "mi": mi, "pearson": -1.0 / n, "geom": 0.5}


PRICE_LEVELS = (0.25, 0.5, 0.75)


def pair_prices(ds, levels=PRICE_LEVELS):
    """What it COSTS to scale levers up, alone and two at a time — the matrix's
    `price` metric.

    For a level f, a lever is "at f" when it sits at or above `min + f*(max-min)`
    of its exact range. `solo[l][i]` is the cheapest design with lever i at
    levels[l]; `pair[l][i][j]` the cheapest with both. Each is one LP in the lifted
    space (the same one `price()` solves: reintroduce the epigraph variable t, keep
    the cost pieces, minimise t), with the floors as variable bounds. Values are the
    premium on the 0..1 epsilon band — the share of the cost allowance used; None
    means it cannot be done at any allowed cost.

    The matrix draws `pair - solo_i - solo_j`: what the two cost together beyond
    what they cost apart. That splits a coupling into its two causes, which the
    excluded-area number (`geom`) mixes: levers that are each expensive (large solo,
    remainder near zero — v13's electrolysis/DAC/CCS/battery) and levers that are
    cheap alone but dear together (v13's PV + onshore wind: 0.04 + 0.00 alone, 0.31
    together at f = 0.5). The sum of the solo prices is a REFERENCE, not a bound:
    cost is convex, not additive, so the remainder can have either sign.

    Raising only. A lever whose optimum is high costs money to LOWER (v13: biomass
    at or below a quarter of its range costs 0.32) and no floor can show that.
    Exact and sample-free; ~1 ms per LP (v13: 135 LPs, 0.15 s). Cached per dataset.
    """
    if not getattr(ds, "has_cost", False):
        return None
    cached = ds.cache.get("pair_price")
    if cached is not None:
        return cached
    flex = flexibility(ds, [])
    if not flex.get("feasible"):
        return None
    n = len(ds.axes)
    lo, hi = np.zeros(n), np.zeros(n)
    for k, r in enumerate(flex["ranges"]):
        if r["min"] is None or r["max"] is None:
            return None
        lo[k] = (r["min"] - ds._offset[k]) / ds._scale[k]
        hi[k] = (r["max"] - ds._offset[k]) / ds._scale[k]
    A, b = np.asarray(ds.A, float), np.asarray(ds.b, float)
    A_lift = np.vstack([
        np.hstack([A, np.zeros((A.shape[0], 1))]),
        np.hstack([ds._cost_A, -ds._cost_k[:, None]]),
    ])
    b_lift = np.concatenate([b, ds._cost_b])
    c = np.zeros(n + 1)
    c[n] = 1.0

    def cheapest(idx, f):
        bounds = [(None, None)] * n + [(0.0, 1.0)]
        for i in idx:
            # a hair inside the range: a floor exactly at the maximum is feasible
            # on paper and infeasible to a solver's tolerance
            bounds[i] = (lo[i] + f * (hi[i] - lo[i]) - 1e-9, None)
        res = linprog(c, A_ub=A_lift, b_ub=b_lift, bounds=bounds, method="highs")
        return float(np.clip(res.x[n], 0.0, 1.0)) if res.success else None

    solo, pair = [], []
    for f in levels:
        s_ = [cheapest([i], f) for i in range(n)]
        P = [[None] * n for _ in range(n)]
        for i in range(n):
            P[i][i] = s_[i]
            for j in range(i + 1, n):
                P[i][j] = P[j][i] = cheapest([i, j], f)
        solo.append(s_)
        pair.append(P)
    out = {"levels": [float(f) for f in levels],
           "slack_pct": float(100.0 * ds.epsilon),
           "solo": solo, "pair": pair}
    ds.cache["pair_price"] = out
    return out


def flexibility(ds, constraints=None, budget=None):
    """Exact remaining feasible [min, max] of every axis under the user's
    constraints (two LPs per axis), in physical units. The MGA 'how far can each
    lever still go' question, answered on the polytope rather than the sample."""
    cons = constraints or []
    pristine = not cons and not _budget_active(ds, budget)
    if pristine and ds.cache.get("flex_base") is not None:
        return ds.cache["flex_base"]

    A, b = _constrained_system(ds, cons, budget)
    # Feasibility only requires non-emptiness (the Chebyshev LP is infeasible iff
    # {Ax<=b} is empty). A zero radius just means no interior — e.g. an equality
    # pin min==max — which is perfectly valid here, unlike in generate() where
    # hit-and-run genuinely needs an interior point.
    x0, _radius = chebyshev_center(A, b)
    if x0 is None:
        return {"feasible": False, "ranges": []}

    n = len(ds.axes)
    bounds = [(None, None)] * n
    ranges = []
    for k in range(n):
        lohi = []
        for sign in (1.0, -1.0):
            c = np.zeros(n)
            c[k] = sign
            res = linprog(c, A_ub=A, b_ub=b, bounds=bounds, method="highs")
            lohi.append(float(res.x[k]) if res.success else None)
        lo, hi = lohi
        s, o = float(ds._scale[k]), float(ds._offset[k])
        ranges.append({
            "axis": ds.axes[k],
            "min": lo * s + o if lo is not None else None,
            "max": hi * s + o if hi is not None else None,
        })
    result = {"feasible": True, "ranges": ranges}
    if pristine:
        ds.cache["flex_base"] = result
    return result


def extremes(ds, sampler: str):
    """For every technology, the designs with its minimum / maximum value over the
    near-optimal polytope (one LP per direction) — the classic MGA extreme
    alternatives. Returns physical values + position in the base PCA space."""
    ext_cache = _slot(ds, "extremes", {})         # sampler -> extreme designs
    if sampler in ext_cache:
        return ext_cache[sampler]
    from sklearn.decomposition import PCA

    base = ds.get_samples(sampler, "norm")[:, ds.tech_idx]
    model = PCA(n_components=2, random_state=42).fit(base)

    n = len(ds.axes)
    bounds = [(None, None)] * n
    out = []
    for i in ds.tech_idx:
        for kind, sign in (("min", 1.0), ("max", -1.0)):
            c = np.zeros(n)
            c[i] = sign
            res = linprog(c, A_ub=ds.A, b_ub=ds.b, bounds=bounds, method="highs")
            if not res.success:
                continue
            x = res.x
            phys = x * ds._scale + ds._offset
            pt = model.transform(x[ds.tech_idx].reshape(1, -1))[0]
            out.append({
                "axis": ds.axes[i],
                "kind": kind,
                "values": phys.tolist(),
                "point": pt.astype(float).tolist(),
            })
    ext_cache[sampler] = out
    return out


def generate(ds, sampler: str, n: int, constraints, seed: int = 42, budget=None):
    """Return dict with feasibility + generated candidates (phys values) + their
    PCA projection in the base sampler's PCA space."""
    from sklearn.decomposition import PCA

    A, b = _constrained_system(ds, constraints, budget)

    x0, radius = chebyshev_center(A, b)
    if x0 is None or radius < 1e-7:
        return {"feasible": False, "n": 0, "points": [], "values": [],
                "fields": ds.axes, "radius": float(radius)}

    n = max(1, min(int(n), 5000))
    samp = hit_and_run(A, b, n, x0, seed=seed)
    phys = samp * ds._scale + ds._offset

    base = ds.get_samples(sampler, "norm")[:, ds.tech_idx]
    model = PCA(n_components=2, random_state=42).fit(base)
    pts = model.transform(samp[:, ds.tech_idx])

    out = {
        "feasible": True,
        "n": int(samp.shape[0]),
        "points": pts.astype(float).tolist(),
        "values": phys.astype(float).tolist(),
        "fields": ds.axes,
        "radius": float(radius),
    }
    # Cost rides along exactly as it does for the base cloud (`/api/samples`), so a
    # candidate has a hover cost and can be re-tested against a budget that is
    # tightened AFTER it was generated.
    if ds.has_cost:
        out["cost"] = ds.cost_phys(samp).astype(float).tolist()
        out["cost_premium"] = ds.cost_norm(samp).astype(float).tolist()
    return out


# ---- marginals inside the projection onto the shown axes -------------------
# Hiding an axis is a geometric no-op for the FULL-space marginals: the density
# of a uniform cloud on P, read along axis a, is the same whether or not some
# other axis is drawn. That is worldview A, and it is what the violins used to
# show — so disabling an axis changed nothing on screen.
#
# Worldview B instead treats the shown axes AS the design space: it asks for the
# uniform distribution on the projection pi_S(P), i.e. over the reachable
# COMBINATIONS of the axes you kept, each counted once regardless of how many
# ways the hidden axes can realize it. Under B, hiding an axis genuinely reshapes
# the remaining violins, because the fibre weighting disappears.
#
# pi_S(P) has no cheap H-description (Fourier-Motzkin over 219 rows blows up), so
# we sample it directly: hit-and-run in R^k where the chord along a direction is
# found by LP in the LIFTED space. y + t d is in pi_S(P) iff some x in P has
# x_S = y + t d, so
#
#     max / min  t   s.t.  A x <= b,  x_S - t d = y
#
# gives the exact chord endpoints in two LPs per step. Each axis's own range is
# preserved by projection, so these samples share the base cloud's scales.
_BASE_CLOUD_CAP = 20000


def _projection_chord(A, b, idx, y, d):
    """[t_lo, t_hi] such that y + t*d lies in the projection of {Ax<=b} onto idx.

    Variables are (x, t); the equalities pin the projected coordinates to the
    ray. Returns None if the ray misses the projection (should not happen from
    an interior point, but a stalled LP must not be mistaken for a chord)."""
    n = A.shape[1]
    k = len(idx)
    A_ub = np.hstack([A, np.zeros((A.shape[0], 1))])
    A_eq = np.zeros((k, n + 1))
    for p, i in enumerate(idx):
        A_eq[p, i] = 1.0
        A_eq[p, n] = -float(d[p])
    bounds = [(None, None)] * (n + 1)
    out = []
    for sign in (-1.0, 1.0):                     # max t, then min t
        c = np.zeros(n + 1)
        c[n] = sign
        res = linprog(c, A_ub=A_ub, b_ub=b, A_eq=A_eq, b_eq=np.asarray(y, float),
                      bounds=bounds, method="highs")
        if not res.success:
            return None
        out.append(float(res.x[n]))
    t_hi, t_lo = out
    return (t_lo, t_hi) if t_hi - t_lo > 1e-12 else None


def projected_marginals(ds, axes, n: int = 1200, seed: int = 42,
                        burn: int = 40, thin: int = 2, budget=None):
    """Uniform sample of pi_S(P) restricted to `axes`, in PHYSICAL units.

    Cached per axis SET (order-independent): the caller re-asks on every toggle,
    and toggling an axis back should not pay for the sweep twice."""
    idx = [ds.axes.index(a) for a in axes if a in ds.axes]
    k = len(idx)
    if k == 0:
        return {"axes": [], "values": [], "n": 0, "method": "empty"}

    names = [ds.axes[i] for i in idx]
    # Every axis shown => pi_S(P) == P, so the base cloud already IS the answer,
    # and no projection sampling is needed. Capped and seeded on the way out: the
    # cloud runs to 100k designs and a caller asking for a DISTRIBUTION does not
    # need (or want to transfer) all of them. The frontend never takes this path
    # — it already holds the cloud and skips the request entirely — so this is
    # here for direct API/`/docs` callers.
    if k == len(ds.axes):
        vals = ds.get_samples(None, "phys")[:, idx]
        enough = True
        if _budget_active(ds, budget):
            # pi_S(P) == P still holds, but P is the BUDGETED body now and the
            # cloud was drawn from the full one. Rejection-filtering a uniform
            # sample of a superset IS uniform on the subset, so keeping only the
            # affordable rows stays exact and costs nothing — but only while
            # enough of them survive. A tight ceiling empties the CLOUD long
            # before it empties the BODY (the optimum is a single point no sample
            # lands on), and returning those few rows — or none — would answer
            # "no distribution" for a perfectly non-empty body, purely because
            # the caller asked for every axis instead of a subset. Below the
            # threshold fall through to hit-and-run on the budgeted body, which
            # is what the subset branch below has always done.
            vals = vals[ds.sample_cost("norm") <= float(budget) + 1e-12]
            enough = len(vals) >= n
        if enough:
            if len(vals) > _BASE_CLOUD_CAP:
                pick = np.random.default_rng(seed).choice(
                    len(vals), _BASE_CLOUD_CAP, replace=False)
                vals = vals[np.sort(pick)]
            return {"axes": names, "values": vals.tolist(), "n": int(len(vals)),
                    "method": "base_cloud"}

    cache = _slot(ds, "proj_marginals", {})
    # the budget is part of the key: a tighter ceiling is a different body, and
    # serving the roomier sample under the same axis set would draw the wrong
    # distribution under the right label
    key = (tuple(sorted(idx)), int(n), int(seed),
           round(float(budget), 6) if _budget_active(ds, budget) else None)
    if key in cache:
        hit = cache[key]
        order = [hit["axes"].index(a) for a in names]
        vals = np.asarray(hit["values"])[:, order]
        return {"axes": names, "values": vals.tolist(), "n": hit["n"],
                "method": hit["method"]}

    A, b = _constrained_system(ds, [], budget)
    x0, radius = chebyshev_center(A, b)
    if x0 is None or radius <= 0:
        return {"axes": names, "values": [], "n": 0, "method": "degenerate"}

    rng = np.random.default_rng(seed)
    y = np.asarray(x0, float)[idx]               # projection of an interior point
    out = np.empty((n, k))
    got = 0
    step = 0
    max_iter = burn + n * thin + 500
    while got < n and step < max_iter:
        step += 1
        d = rng.standard_normal(k)
        d /= np.linalg.norm(d) + 1e-12
        chord = _projection_chord(A, b, idx, y, d)
        if chord is None:
            continue                             # degenerate direction; redraw
        t_lo, t_hi = chord
        y = y + rng.uniform(t_lo, t_hi) * d
        if step > burn and (step - burn) % thin == 0:
            out[got] = y
            got += 1

    vals = out[:got] * ds._scale[idx] + ds._offset[idx]
    method = "hit_and_run_projection" if got else "stalled"
    res = {"axes": names, "values": vals.tolist(), "n": int(got), "method": method}
    cache[key] = res
    return res
