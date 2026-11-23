"""Exact (to Monte-Carlo noise) three-way excess: membership in the 3-D projection by LP feasibility,
cylinders from the exact 2-D shadow polygons. Replaces the hull-numerator version in stat.py (biased up)."""
import json, itertools, numpy as np
from multiprocessing import Pool
from scipy.optimize import linprog
from common import load
from app import generate as G
ds = load(20000); ax = ds.axes; n = len(ds.axes); A, b = ds.A, ds.b; Xp = ds.get_samples(space="phys")
G.shadow_pairs(ds, budget_s=120); SH = ds.cache["shadow"]
def poly(i, j): s = SH.get((i, j)); return s["polygon"] if s else [[p[1], p[0]] for p in SH[(j, i)]["polygon"]]
def in_poly(P, poly):
    poly = np.asarray(poly); m = len(poly); ok = np.ones(len(P), bool)
    area2 = sum((poly[k][0]-poly[k-1][0])*(poly[k][1]+poly[k-1][1]) for k in range(m)); sgn = -1 if area2 > 0 else 1
    for k in range(m):
        p, q = poly[k], poly[(k+1) % m]; cr = (q[0]-p[0])*(P[:, 1]-p[1]) - (q[1]-p[1])*(P[:, 0]-p[0]); ok &= (sgn*cr >= -1e-9)
    return ok
def feas(S, q):
    bounds = [(None, None)] * n
    for s, v in zip(S, q): bounds[s] = (v / ds._scale[s], v / ds._scale[s])
    return linprog(np.zeros(n), A_ub=A, b_ub=b, bounds=bounds, method="highs").status == 0
def one(T):
    i, j, k = T; S = [i, j, k]; rng = np.random.default_rng(100 + i*81 + j*9 + k)
    lo, hi = Xp[:, S].min(0), Xp[:, S].max(0); m = 2500; Q = lo + rng.random((m, 3)) * (hi - lo)
    cyl = in_poly(Q[:, [0, 1]], poly(i, j)) & in_poly(Q[:, [0, 2]], poly(i, k)) & in_poly(Q[:, [1, 2]], poly(j, k))
    # only points inside the cylinders can be inside the projection — saves LPs
    idx = np.where(cyl)[0]; inP = np.zeros(m, bool); inP[idx] = [feas(S, Q[t]) for t in idx]
    pP, pC = inP.mean(), cyl.mean(); ex = 1 - pP / pC
    se = np.sqrt(pP*(1-pP)/m) / pC
    return {"axes": [ax[i], ax[j], ax[k]], "boxiness3": float(pP), "cyl_frac": float(pC), "excess3": float(ex), "se": float(se)}
if __name__ == "__main__":
    with Pool(9) as pool: rows = pool.map(one, list(itertools.combinations(range(n), 3)))
    rows.sort(key=lambda r: -r["excess3"]); json.dump(rows, open("tri3_exact.json", "w"), indent=1)
    old = {tuple(t["axes"]): t["excess3"] for t in json.load(open("stat.json"))["tri3"]}
    print("exact 3-way excess: max %.3f median %.3f (hull-numerator version: max %.3f median %.3f)" % (
        rows[0]["excess3"], np.median([r["excess3"] for r in rows]), max(old.values()), np.median(list(old.values()))))
    for r in rows[:8]: print("  ", "+".join(r["axes"]), "exact %.3f ± %.3f   old %.3f" % (r["excess3"], r["se"], old[tuple(r["axes"])]))
    from scipy.stats import spearmanr
    print("rank agreement old vs exact: Spearman %.2f" % spearmanr([old[tuple(r["axes"])] for r in rows], [r["excess3"] for r in rows])[0])
