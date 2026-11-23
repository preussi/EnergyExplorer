"""Exact k-way decomposition of coupling.
For lever y and pinning set S, det(y|S) = 1 - E[width of y's interval with x_S pinned]/range(y).
det is a set function on the 8 other levers; its Möbius transform m(S) is the PURE |S|-way contribution
(Harsanyi dividend). Sum of m over all S = det(y|all 8). Per-point widths are exact LPs, the 40 points
are common to every subset, so m is a per-point alternating sum averaged afterwards (and gets a std error)."""
import json, time, itertools, sys, numpy as np
from multiprocessing import Pool
from common import load
from scipy.optimize import linprog
ds = load(20000); ax = ds.axes; n = len(ax); A, b = ds.A, ds.b
rng = np.random.default_rng(3); pts = ds.get_samples(space="norm")[rng.choice(20000, 40, replace=False)]

def widths_for(y):
    others = [j for j in range(n) if j != y]
    out = {}
    for sz in range(0, n):
        for S in itertools.combinations(others, sz):
            w = np.empty(len(pts))
            for pi, p in enumerate(pts):
                bounds = [(None, None)] * n
                for f in S: bounds[f] = (p[f], p[f])
                c = np.zeros(n); c[y] = 1
                lo = linprog(c, A_ub=A, b_ub=b, bounds=bounds, method="highs")
                hi = linprog(-c, A_ub=A, b_ub=b, bounds=bounds, method="highs")
                w[pi] = (hi.x[y] - lo.x[y]) if lo.success and hi.success else np.nan
            out[S] = w
    return y, out

if __name__ == "__main__":
    t0 = time.perf_counter()
    with Pool(9) as pool:
        res = pool.map(widths_for, range(n))
    print("LPs done %.0fs" % (time.perf_counter() - t0), flush=True)
    result = {"axes": ax, "orders": {}, "top": {}, "per_lever": {}}
    for y, W in res:
        others = [j for j in range(n) if j != y]
        det = {S: 1 - W[S] for S in W}                       # per-point det, range is [0,1] normalised
        # Möbius transform per point
        m = {}
        for S in det:
            acc = np.zeros(len(pts))
            for r in range(len(S) + 1):
                for T in itertools.combinations(S, r):
                    acc += (-1) ** (len(S) - len(T)) * det[T]
            m[S] = acc
        by_order = {}
        for k in range(1, n):
            Ss = [S for S in m if len(S) == k]
            tot = np.sum([m[S] for S in Ss], axis=0)        # per-point sum of order-k dividends
            by_order[k] = {"sum": float(tot.mean()), "se": float(tot.std(ddof=1) / np.sqrt(len(pts))),
                           "mean_abs": float(np.mean([abs(m[S].mean()) for S in Ss])),
                           "max": float(max(m[S].mean() for S in Ss)), "n_sets": len(Ss)}
        result["per_lever"][ax[y]] = {"det_all": float(det[tuple(others)].mean()), "by_order": by_order}
        top = sorted(((m[S].mean(), m[S].std(ddof=1) / np.sqrt(len(pts)), S) for S in m if len(S) >= 4), reverse=True)[:5]
        result["top"][ax[y]] = [{"set": [ax[s] for s in S], "m": float(v), "se": float(se)} for v, se, S in top]
        # also the top 3-way for comparison
        top3 = sorted(((m[S].mean(), S) for S in m if len(S) == 3), reverse=True)[:3]
        result["top"][ax[y] + "_3"] = [{"set": [ax[s] for s in S], "m": float(v)} for v, S in top3]
    # aggregate over levers
    for k in range(1, n):
        result["orders"][k] = {"sum": float(np.mean([result["per_lever"][a]["by_order"][k]["sum"] for a in ax])),
                               "max": float(max(result["per_lever"][a]["by_order"][k]["max"] for a in ax))}
    json.dump(result, open("orders.json", "w"), indent=1)
    print("DONE %.0fs" % (time.perf_counter() - t0))
