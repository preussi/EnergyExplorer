"""Exact geometry: how much of a lever's range survives once a SUBSET of the others is fixed
(fibre width), on the near-optimal body and on the cost-free technical body."""
import json, time, itertools, numpy as np
from common import *
from common import _dc, _uc
from scipy.optimize import linprog

t0 = time.perf_counter()
ds = load(20000); ax = ds.axes; n = len(ax)
n_tech = tech_rows(ds)
out = {"axes": ax, "n_tech_rows": n_tech}

def ranges(A, b):
    R = []
    for k in range(n):
        lo = linprog(np.eye(n)[k], A_ub=A, b_ub=b, bounds=[(None,None)]*n, method="highs")
        hi = linprog(-np.eye(n)[k], A_ub=A, b_ub=b, bounds=[(None,None)]*n, method="highs")
        R.append((lo.x[k] if lo.success else None, hi.x[k] if hi.success else None))
    return R

bodies = {"near_optimal": (ds.A, ds.b)}
At, bt = ds.A[:n_tech], ds.b[:n_tech]
Rt = ranges(At, bt)
out["technical_bounded"] = all(r[0] is not None and r[1] is not None for r in Rt)
print("technical body bounded:", out["technical_bounded"], Rt, flush=True)
if out["technical_bounded"]:
    bodies["technical"] = (At, bt)

# redundancy of every row of the near-optimal body
slack = []
for r in range(ds.A.shape[0]):
    mask = np.arange(ds.A.shape[0]) != r
    res = linprog(-ds.A[r], A_ub=ds.A[mask], b_ub=ds.b[mask], bounds=[(None,None)]*n, method="highs")
    slack.append(float(ds.b[r] + res.fun) if res.success else None)   # b_r - max a_r x  (<0 ⇒ non-redundant)
slack = np.array(slack, float)
out["rows"] = {"total": int(ds.A.shape[0]), "tech": n_tech, "nonredundant_tech": int((slack[:n_tech] < -1e-9).sum()),
               "nonredundant_cost": int((slack[n_tech:] < -1e-9).sum())}
# supports of the non-redundant technical rows (normalised coefficients)
An = ds.A / np.abs(ds.A).max(1, keepdims=True)
supp = [[ax[j] for j in range(n) if abs(An[r, j]) > 0.05] for r in range(n_tech) if slack[r] < -1e-9]
out["nonredundant_tech_supports"] = supp
print("rows:", out["rows"], flush=True)

Xn = ds.get_samples(space="norm")
rng = np.random.default_rng(3)
K = 40
pts = Xn[rng.choice(len(Xn), K, replace=False)]

def fibre(A, b, y, fixed, p):
    """[min,max] of axis y when axes in `fixed` are pinned to p's values."""
    bounds = [(None, None)] * n
    for f in fixed: bounds[f] = (p[f], p[f])
    c = np.zeros(n); c[y] = 1
    lo = linprog(c, A_ub=A, b_ub=b, bounds=bounds, method="highs")
    hi = linprog(-c, A_ub=A, b_ub=b, bounds=bounds, method="highs")
    if not (lo.success and hi.success): return None
    return hi.x[y] - lo.x[y]

for body, (A, b) in bodies.items():
    R = ranges(A, b); span = np.array([r[1]-r[0] for r in R])
    # for the technical body, the sample points may lie outside?? no: near-optimal ⊂ technical. fine.
    det = {}
    sizes = [1, 2, 3, n-1] if body == "near_optimal" else [1, n-1]
    for y in range(n):
        others = [j for j in range(n) if j != y]
        for sz in sizes:
            for Sset in itertools.combinations(others, sz):
                ws = [fibre(A, b, y, Sset, p) for p in pts]
                ws = [w for w in ws if w is not None]
                det[f"{ax[y]}|" + ",".join(ax[s] for s in Sset)] = float(1 - np.mean(ws)/span[y]) if ws else None
        print(f" {body} {ax[y]} done %.0fs" % (time.perf_counter()-t0), flush=True)
    out[body] = {"ranges": {ax[k]: [float(R[k][0]*ds._scale[k]), float(R[k][1]*ds._scale[k])] for k in range(n)}, "det": det}
    # pairwise geometric coupling on this body (1 - boxiness from support polygons)
    geom = {}
    for i, j in itertools.combinations(range(n), 2):
        pts2 = []
        for th in np.linspace(0, 2*np.pi, 48, endpoint=False):
            c = np.zeros(n); c[i] = -np.cos(th); c[j] = -np.sin(th)
            r = linprog(c, A_ub=A, b_ub=b, bounds=[(None,None)]*n, method="highs")
            if r.success: pts2.append((r.x[i], r.x[j]))
        P = np.unique(np.round(np.array(pts2), 9), axis=0)
        from scipy.spatial import ConvexHull
        try: area = ConvexHull(P).volume
        except Exception: area = 0.0
        w = np.ptp(P[:,0]); h = np.ptp(P[:,1])
        geom[f"{ax[i]}|{ax[j]}"] = float(1 - area/(w*h)) if w > 0 and h > 0 else None
    out[body]["geom"] = geom
    print(f"{body} geom done %.0fs" % (time.perf_counter()-t0), flush=True)

json.dump(out, open("geom.json", "w"), indent=1)
print("ALL DONE %.0fs" % (time.perf_counter()-t0))
