"""The coupling staircase: the tightest combination of every size, grown one lever
at a time, so the matrix can draw multi-way coupling as nested brackets.

The matrix reads the body two levers at a time. This reads it k at a time along ONE
path: start from the tightest pair (largest `geom`, the share of the pair's box
that no feasible design reaches), then repeatedly add the lever that makes the
combination's box share largest. Each step is the tightest combination of its size
among those extending the previous one, and the steps nest — which is what lets the
matrix, once its axes are put in *joining order*, frame them as brackets growing
from one corner. Measured on v13 the greedy path IS the global optimum at every
size (checked against the exhaustive sweep in scripts/multiway/exact).

Per step, all on the normalised body `ds.A x <= ds.b` and the exact per-lever ranges:

  share    1 − vol(projection onto S) / vol(box of S): the app's `geom`, extended to
           k levers. Exact for the pair (it is the cached shadow). Monte Carlo above
           that — uniform points in the box, each tested by an exact LP ("does a
           feasible design with these k values exist?") — with the standard error
           reported. Points that a cached pair facet already rules out skip the LP.
  reach    the k-way reach: what the combination adds BEYOND its parts. Take the
           looser shape implied by its (k−1)-sub-combinations (each completable on
           its own: one LP over k stitched copies of the system, no facets needed)
           and measure how far it extends past the real projection, as a share of
           the real width, in the worst of a fixed family of directions. Same
           recipe at every size; 0 means the smaller combinations already said it.
  sum_max  "at most sum_max of k at full size": the largest sum of the levers'
           normalised values the body allows (k would mean independent).
  common   "all k at `common` at once": the largest common fraction of their
           ranges all k levers can hold simultaneously.

A SECOND staircase: among the consecutive blocks of the joining order that are not
prefixes (those are the core) and reach past its solid part, the block with the
largest reach — drawn as its own staircase anchored at its last lever. On v13 that
is the renewables (PV + wind-on, then wind-off), bridged to the core by wind-off.

Runs in a daemon thread per dataset — about a minute on v13, the matrix draws each
step as it lands — with its state in `ds.cache["staircase"]`, never in module state.
"""
from __future__ import annotations

import copy
import itertools
import threading
import time

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import block_diag, csr_matrix, hstack

from .generate import geometric_coupling

# A step at or above this reach is "solid": the lever changes the picture. Below
# it the bracket is a hairline, and the second staircase is looked for beyond it.
REACH_SOLID = 0.20
N_SCORE = 2000     # Monte-Carlo points per candidate while choosing the next lever
N_LABEL = 6000     # points behind every number that is drawn (s.e. ≈ ±0.4 points)
REACH_MAX_K = 12   # the stitched LP has k copies of the system; past this, skip
SECOND_MAX_K = 4   # the second staircase is looked for among blocks of 2..4 levers
MIN_AXES = 3
# Guards only the CREATION of a dataset's state (two first requests at once). The
# state itself lives in ds.cache, per dataset, like every other polytope result.
_START = threading.Lock()


def staircase(ds) -> dict:
    """This dataset's staircase, starting the sweep on first call. Returns a
    snapshot — `status` is running / done / error / unavailable, and `steps`
    grows while running, so the caller can poll and draw what exists."""
    st = ds.cache.get("staircase")
    if st is None:
        with _START:
            st = ds.cache.get("staircase")
            if st is None:
                st = _new_state(ds)
                ds.cache["staircase"] = st
                if st["status"] == "running":
                    threading.Thread(target=_run, args=(ds, st), name="staircase",
                                     daemon=True).start()
    return copy.deepcopy(st)


def _new_state(ds) -> dict:
    n = len(ds.axes)
    st = {"status": "running", "phase": "starting", "progress": 0.0,
          "axes": list(ds.axes), "order": [], "steps": [], "second": None,
          "second_note": None, "reach_solid": REACH_SOLID, "n_label": N_LABEL,
          "seconds": None, "error": None, "reason": None}
    if n < MIN_AXES:
        st["status"] = "unavailable"
        st["reason"] = f"needs at least {MIN_AXES} axes"
    return st


def _run(ds, st) -> None:
    t0 = time.perf_counter()
    try:
        _sweep(ds, st)
        st["status"] = "done"
        st["phase"] = "done"
        st["progress"] = 1.0
    except Exception as e:  # noqa: BLE001 — surfaced to the client as status=error
        st["status"] = "error"
        st["error"] = f"{type(e).__name__}: {e}"
    st["seconds"] = round(time.perf_counter() - t0, 1)


# ---- the sweep ---------------------------------------------------------------

def _sweep(ds, st) -> None:
    A, b = np.asarray(ds.A, float), np.asarray(ds.b, float)
    n = len(ds.axes)
    lo, hi = _ranges(A, b)
    if np.any(hi - lo <= 1e-9):
        st["status"] = "unavailable"
        fixed = [ds.axes[i] for i in np.flatnonzero(hi - lo <= 1e-9)]
        st["reason"] = "a lever with no range has no box: " + ", ".join(fixed)
        return
    G = geometric_coupling(ds)
    if G is None:
        # the facets are not all cached (a very wide polytope): measure the pairs
        # the same way as everything else
        G = [[0.0] * n for _ in range(n)]
        polys = {}
    else:
        polys = _pair_polys(ds, lo, hi)
    ctx = _Ctx(A, b, lo, hi, polys)
    est: dict[tuple, dict] = {}

    # the start: the tightest pair, its more-coupled lever first
    best = max(((G[i][j], i, j) for i in range(n) for j in range(i + 1, n)))
    if best[0] <= 0 and not polys:
        # no facet sweep at all: score the pairs by Monte Carlo instead
        for i in range(n):
            for j in range(i + 1, n):
                G[i][j] = G[j][i] = _share(ctx, est, (i, j), N_LABEL)[0]
        best = max(((G[i][j], i, j) for i in range(n) for j in range(i + 1, n)))
    _, i, j = best
    mean_i, mean_j = np.mean(G[i]), np.mean(G[j])
    S = [i, j] if mean_i >= mean_j else [j, i]
    st["order"] = [ds.axes[a] for a in S]
    st["phase"] = "the tightest pair"
    step = _describe(ctx, ds, S, share=(float(G[i][j]), 0.0, True),
                     joined=None, margin=None, candidates=None)
    st["steps"].append(step)

    # grow: at every size, the lever whose joining leaves the least of the box
    n_steps = n - 1
    for k in range(3, n + 1):
        st["phase"] = f"the tightest combination of {k}"
        st["progress"] = 0.85 * (k - 2) / n_steps
        cands = []
        for a in range(n):
            if a in S:
                continue
            sh, se, _ = _share(ctx, est, tuple(S + [a]), N_SCORE)
            cands.append([sh, se, a])
        cands.sort(key=lambda c: -c[0])
        # a close call is resolved with more points before it is decided: every
        # candidate within three standard errors of the leader gets the full count
        # (not just the runner-up — with 2,000 points the true winner can sit third)
        close = [c for c in cands[1:]
                 if cands[0][0] - c[0] < 3.0 * np.hypot(cands[0][1], c[1])]
        if close:
            for c in [cands[0]] + close:
                c[0], c[1], _ = _share(ctx, est, tuple(S + [c[2]]), N_LABEL)
        cands.sort(key=lambda c: -c[0])
        a = cands[0][2]
        S = S + [a]
        sh, se, _ = _share(ctx, est, tuple(S), N_LABEL)
        margin = None
        if len(cands) > 1:
            margin = {"value": float(sh - cands[1][0]),
                      "se": float(np.hypot(se, cands[1][1])),
                      "runner_up": ds.axes[cands[1][2]]}
        step = _describe(ctx, ds, S, share=(sh, se, False), joined=ds.axes[a],
                         margin=margin,
                         candidates=[{"axis": ds.axes[c[2]], "share": float(c[0]),
                                      "se": float(c[1])} for c in cands])
        st["order"] = [ds.axes[x] for x in S]
        st["steps"].append(step)

    # the second staircase
    st["phase"] = "looking for a second family"
    st["progress"] = 0.9
    _second(ctx, ds, st, est)


class _Ctx:
    def __init__(self, A, b, lo, hi, polys):
        self.A, self.b, self.lo, self.hi, self.polys = A, b, lo, hi, polys
        self.n = A.shape[1]
        self.bounds = [(None, None)] * self.n
        self.rng = np.random.default_rng(7)


def _describe(ctx, ds, S, share, joined, margin, candidates) -> dict:
    sh, se, exact = share
    k = len(S)
    reach = _reach(ctx, S) if k <= REACH_MAX_K else None
    sum_max, common = _allowance(ctx, S)
    return {"size": k, "set": [ds.axes[a] for a in S], "joined": joined,
            "share": float(sh), "share_se": float(se), "exact": bool(exact),
            "margin": margin, "candidates": candidates,
            "reach": None if reach is None else float(reach[0]),
            "reach_mean": None if reach is None else float(reach[1]),
            "sum_max": float(sum_max), "common": float(common)}


def _second(ctx, ds, st, est) -> None:
    """The second staircase, built like the first but anchored at the far end:
    start from the pair of consecutive levers beyond the solid core that adds the
    most beyond its parts, then extend it toward the corner one lever at a time
    for as long as the extended block itself stays solid (reach ≥ REACH_SOLID).
    Comparing blocks of different sizes by raw reach would always pick a pair —
    reach falls with size — so growth, not a maximum, decides the length."""
    steps = st["steps"]
    n = len(ds.axes)
    order = [ds.axes.index(a) for a in st["order"]]
    # the solid part of the core: the last step whose bracket is heavy
    solid_end = 1
    for s_i, s in enumerate(steps):
        if s["reach"] is not None and s["reach"] >= REACH_SOLID:
            solid_end = s_i + 1          # step s_i covers positions 0..s_i+1
    pairs = {}
    for hi_p in range(solid_end + 1, n):
        pairs[(hi_p - 1, hi_p)] = _reach(ctx, order[hi_p - 1:hi_p + 1])[0]
    if not pairs:
        st["second_note"] = "no room beyond the core for a second staircase"
        return
    (lo_p, hi_p), r = max(pairs.items(), key=lambda kv: kv[1])
    if r < REACH_SOLID:
        st["second_note"] = (f"no pair of consecutive levers outside the core adds more "
                             f"than {REACH_SOLID:.2f} beyond its parts")
        return
    blocks = {(lo_p, hi_p): r}
    while lo_p - 1 >= 1 and hi_p - lo_p + 2 <= SECOND_MAX_K:   # never down to a prefix
        r = _reach(ctx, order[lo_p - 1:hi_p + 1])[0]
        if r < REACH_SOLID:
            break
        lo_p -= 1
        blocks[(lo_p, hi_p)] = r
    out = []
    for size in range(2, hi_p - lo_p + 2):
        l_p = hi_p - size + 1
        S = order[l_p:hi_p + 1]
        if size == 2:
            G = geometric_coupling(ds)
            sh = (float(G[S[0]][S[1]]), 0.0, True) if G else _share(ctx, est, tuple(S), N_LABEL)[:2] + (False,)
        else:
            s_, se_, _ = _share(ctx, est, tuple(S), N_LABEL)
            sh = (s_, se_, False)
        rr = blocks.get((l_p, hi_p))
        if rr is None:
            rr = _reach(ctx, S)[0]
        sum_max, common = _allowance(ctx, S)
        out.append({"size": size, "lo": l_p, "hi": hi_p, "set": [ds.axes[a] for a in S],
                    "share": float(sh[0]), "share_se": float(sh[1]), "exact": bool(sh[2]),
                    "reach": float(rr), "sum_max": float(sum_max), "common": float(common)})
    st["second"] = {"anchor": ds.axes[order[hi_p]], "lo": lo_p, "hi": hi_p, "steps": out,
                    "solid_end": solid_end}


# ---- exact helpers -----------------------------------------------------------

def _ranges(A, b):
    """Exact per-lever [min, max] over the body (two LPs per lever)."""
    n = A.shape[1]
    lo, hi = np.zeros(n), np.zeros(n)
    bounds = [(None, None)] * n
    for i in range(n):
        c = np.zeros(n)
        c[i] = 1.0
        lo[i] = linprog(c, A_ub=A, b_ub=b, bounds=bounds, method="highs").fun
        c[i] = -1.0
        hi[i] = -linprog(c, A_ub=A, b_ub=b, bounds=bounds, method="highs").fun
    return lo, hi


def _pair_polys(ds, lo, hi) -> dict:
    """Cached pair facets as CCW polygons in normalised coordinates, keyed both
    ways. They are what lets a Monte-Carlo point skip the LP: a point outside the
    x–y facet has no feasible completion whatever the other levers do."""
    out = {}
    for (i, j), s_ in ds.cache.get("shadow", {}).items():
        poly = s_.get("polygon")
        if not poly or len(poly) < 3:
            continue
        P = np.asarray(poly, float)
        P = np.column_stack([(P[:, 0] - ds._offset[i]) / ds._scale[i],
                             (P[:, 1] - ds._offset[j]) / ds._scale[j]])
        out[(i, j)] = P
        out[(j, i)] = P[:, ::-1].copy()
    return out


def _inside(P, x, y, eps=0.01):
    """Points within `eps` (normalised units) of a CCW convex polygon. The facet
    polygon is an inner approximation (support points of 72 directions), so the
    margin keeps a point near the true boundary in the LP's hands."""
    ok = np.ones(len(x), bool)
    Q = np.roll(P, -1, axis=0)
    for (px, py), (qx, qy) in zip(P, Q):
        ex, ey = qx - px, qy - py
        L = np.hypot(ex, ey)
        if L <= 1e-12:
            continue
        cross = ex * (y - py) - ey * (x - px)
        ok &= cross >= -eps * L
    return ok


def _share(ctx, est, S: tuple, n_target: int):
    """Monte-Carlo share of S's box that is unreachable, topped up to `n_target`
    points. Returns (share, standard error, points). Reproducible: each set draws
    from its own seeded stream, whatever order the sets are asked in."""
    key = tuple(sorted(S))
    e = est.get(key)
    if e is None:
        seed = sum(1 << a for a in key) * 2654435761 % (2 ** 32)
        e = est[key] = {"feas": 0, "n": 0, "lp": 0, "rng": np.random.default_rng(seed)}
    if e["n"] < n_target:
        _mc(ctx, e, list(key), n_target - e["n"])
    p = e["feas"] / e["n"]
    se = float(np.sqrt(p * (1 - p) / e["n"]))
    return 1.0 - p, se, e["n"]


def _mc(ctx, e, S, n_new) -> None:
    A, b, lo, hi = ctx.A, ctx.b, ctx.lo, ctx.hi
    k = len(S)
    X = lo[S] + e["rng"].random((n_new, k)) * (hi[S] - lo[S])
    alive = np.ones(n_new, bool)
    for a_, b_ in itertools.combinations(range(k), 2):
        P = ctx.polys.get((S[a_], S[b_]))
        if P is not None:
            alive &= _inside(P, X[:, a_], X[:, b_])
    idx = np.flatnonzero(alive)
    free = [i for i in range(ctx.n) if i not in S]
    if len(idx) == 0:
        feas = 0
    elif len(free) == 0:
        feas = int(np.all(X[idx] @ A[:, S].T <= b + 1e-9, axis=1).sum())
    elif len(free) == 1:
        # one free lever: its feasible interval is an intersection of half-lines
        R = b[None, :] - X[idx] @ A[:, S].T
        a = A[:, free[0]]
        pos, neg, zer = a > 1e-12, a < -1e-12, np.abs(a) <= 1e-12
        up = np.min(np.where(pos, R / np.where(pos, a, 1.0), np.inf), axis=1)
        dn = np.max(np.where(neg, R / np.where(neg, a, 1.0), -np.inf), axis=1)
        ok = (dn <= up + 1e-9) & np.all(R[:, zer] >= -1e-9, axis=1)
        feas = int(ok.sum())
    else:
        Af = A[:, free]
        AS = A[:, S]
        c0 = np.zeros(len(free))
        bnd = [(None, None)] * len(free)
        feas = 0
        for r in idx:
            res = linprog(c0, A_ub=Af, b_ub=b - AS @ X[r], bounds=bnd, method="highs")
            feas += int(res.status == 0)
        e["lp"] += len(idx)
    e["feas"] += feas
    e["n"] += n_new


def _reach(ctx, S, n_rand: int = 40, max_diag: int = 32):
    """k-way reach of S: max over a fixed direction family of
    (support of the sub-combination shape − support of the body) / body width.
    The sub-combination shape's support is one LP over k stitched copies of the
    system: copy j is a feasible design agreeing with the candidate point on every
    lever of S except the j-th. Returns (max, mean, n_directions)."""
    A, b, n = ctx.A, ctx.b, ctx.n
    k = len(S)
    m = A.shape[0]
    Aub = hstack([csr_matrix((m * k, k)), block_diag([csr_matrix(A)] * k, format="csr")],
                 format="csr")
    bub = np.tile(b, k)
    rows, cols, vals = [], [], []
    r = 0
    for j in range(k):
        for a_, i in enumerate(S):
            if a_ == j:
                continue
            rows += [r, r]
            cols += [a_, k + j * n + i]
            vals += [1.0, -1.0]
            r += 1
    Aeq = csr_matrix((vals, (rows, cols)), shape=(r, k + k * n))
    beq = np.zeros(r)
    big = [(None, None)] * (k + k * n)
    # directions: diagonal sign patterns, the body's own constraint directions on
    # S (full support), and a few random ones — the same recipe at every size
    U = []
    if k - 1 <= 5:
        U += [np.array((1,) + sg, float) / np.sqrt(k)
              for sg in itertools.product([1, -1], repeat=k - 1)]
    else:
        U.append(np.ones(k) / np.sqrt(k))
        sg = ctx.rng.choice([1.0, -1.0], size=(max_diag - 1, k - 1))
        U += [np.concatenate([[1.0], s]) / np.sqrt(k) for s in sg]
    F = A[:, S]
    F = F[np.all(np.abs(F) > 1e-6, axis=1)]
    if len(F):
        F = np.unique(np.round(F / np.linalg.norm(F, axis=1, keepdims=True), 6), axis=0)
        U += list(F)
    R = ctx.rng.standard_normal((n_rand, k))
    R[np.abs(R) < 0.05] = 0.05
    U += list(R / np.linalg.norm(R, axis=1, keepdims=True))
    vals_ = []
    c = np.zeros(n)
    cc = np.zeros(k + k * n)
    for u in U:
        c[:] = 0.0
        c[S] = -u
        hP = -linprog(c, A_ub=A, b_ub=b, bounds=ctx.bounds, method="highs").fun
        c[S] = u
        hPm = -linprog(c, A_ub=A, b_ub=b, bounds=ctx.bounds, method="highs").fun
        w = hP + hPm
        if w <= 1e-9:
            continue
        cc[:k] = -u
        res = linprog(cc, A_ub=Aub, b_ub=bub, A_eq=Aeq, b_eq=beq, bounds=big, method="highs")
        if not res.success:
            continue
        vals_.append(max(0.0, (-res.fun - hP) / w))
    if not vals_:
        return 0.0, 0.0, 0
    return float(max(vals_)), float(np.mean(vals_)), len(vals_)


def _allowance(ctx, S):
    """(sum_max, common): the most of all of S at once, two ways. Normalised by the
    exact ranges, so a lever at its own maximum counts 1."""
    A, b, lo, hi, n = ctx.A, ctx.b, ctx.lo, ctx.hi, ctx.n
    rng_ = hi - lo
    c = np.zeros(n)
    c[S] = -1.0 / rng_[S]
    res = linprog(c, A_ub=A, b_ub=b, bounds=ctx.bounds, method="highs")
    sum_max = float(-res.fun - np.sum(lo[S] / rng_[S])) if res.success else float("nan")
    # max t s.t. (x_i − lo_i)/range_i ≥ t  ⇔  −x_i + range_i·t ≤ −lo_i
    k = len(S)
    rows = np.zeros((k, n + 1))
    for r_, i in enumerate(S):
        rows[r_, i] = -1.0
        rows[r_, n] = rng_[i]
    Aub = np.vstack([np.hstack([A, np.zeros((A.shape[0], 1))]), rows])
    bub = np.concatenate([b, -lo[S]])
    c2 = np.zeros(n + 1)
    c2[n] = -1.0
    res = linprog(c2, A_ub=Aub, b_ub=bub, bounds=ctx.bounds + [(0.0, None)], method="highs")
    common = float(-res.fun) if res.success else float("nan")
    return sum_max, min(common, 1.0)
