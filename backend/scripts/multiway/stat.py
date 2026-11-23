"""Statistical lenses on the near-optimal cloud (and the cost-free technical body)."""
import json, time, itertools, numpy as np
from common import *
from common import _dc, _uc
from scipy.spatial import ConvexHull
from scipy.optimize import linprog

t0 = time.perf_counter()
ds = load(20000); ax = ds.axes; n = len(ax); S = [SHORT[a] for a in ax]
out = {"axes": ax, "short": S}
Xn = ds.get_samples(space="norm")
rng = np.random.default_rng(1)
sub = np.sort(rng.choice(len(Xn), 1500, replace=False)); X = Xn[sub]

# ---- project's own pairwise metrics ----
dep = G.dependence(ds, "chrrt"); out["dcor"] = dep["dcor"]; out["pearson"] = dep["pearson"]; out["mi"] = dep["mi"]
G.shadow_pairs(ds, budget_s=120); out["geom"] = G.geometric_coupling(ds)
out["shapes"] = {f"{s['x']}|{s['y']}": s["shape"] for s in ds.cache["shadow_pairs"]}
print("pairwise done %.0fs" % (time.perf_counter()-t0), flush=True)

# ---- multivariate dCor: axis vs all others, group vs group, group vs rest ----
Z = (X - X.mean(0)) / X.std(0)
DC = {k: _dc(Z[:, [k]]) for k in range(n)}
def dcset(idx): return _dc(Z[:, idx])
out["dcor_vs_rest"] = {ax[k]: dcor(DC[k], dcset([j for j in range(n) if j != k])) for k in range(n)}
gi = {g: [ax.index(a) for a in m] for g, m in GROUPS.items()}
out["dcor_group_vs_rest"] = {g: dcor(dcset(i), dcset([j for j in range(n) if j not in i])) for g, i in gi.items()}
out["dcor_group_group"] = {f"{g}|{h}": dcor(dcset(gi[g]), dcset(gi[h])) for g, h in itertools.combinations(GROUPS, 2)}
# each axis vs each group it is not in
out["dcor_axis_group"] = {f"{ax[k]}|{g}": dcor(DC[k], dcset(i)) for k in range(n) for g, i in gi.items() if k not in i}
print("multivariate dcor done %.0fs" % (time.perf_counter()-t0), flush=True)

# ---- partial dCor: pair given each third ----
U = [_uc(Z[:, [k]]) for k in range(n)]
pd = []
for i, j in itertools.combinations(range(n), 2):
    row = {"x": ax[i], "y": ax[j]}
    for k in range(n):
        if k in (i, j): continue
        p, r = pdcor(U[i], U[j], U[k]); row[ax[k]] = p; row["raw"] = r
    pd.append(row)
out["pdcor"] = pd
# pair given ALL other seven (multivariate z)
pd_all = []
for i, j in itertools.combinations(range(n), 2):
    rest = [k for k in range(n) if k not in (i, j)]
    p, r = pdcor(U[i], U[j], _uc(Z[:, rest])); pd_all.append({"x": ax[i], "y": ax[j], "raw": r, "given_rest": p})
out["pdcor_rest"] = pd_all
print("partial dcor done %.0fs" % (time.perf_counter()-t0), flush=True)

# ---- nonlinear predictability: R² of each axis from the others, and greedy subsets ----
from sklearn.ensemble import ExtraTreesRegressor
from sklearn.neighbors import KNeighborsRegressor
from sklearn.model_selection import cross_val_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
sub2 = np.sort(rng.choice(len(Xn), 6000, replace=False)); X2 = Xn[sub2]
pred = {}
for k in range(n):
    others = [j for j in range(n) if j != k]
    et = ExtraTreesRegressor(n_estimators=150, min_samples_leaf=5, random_state=0, n_jobs=-1)
    r2_all = cross_val_score(et, X2[:, others], X2[:, k], cv=5, scoring="r2").mean()
    r2_lin = cross_val_score(make_pipeline(StandardScaler(), __import__("sklearn.linear_model", fromlist=["LinearRegression"]).LinearRegression()),
                             X2[:, others], X2[:, k], cv=5, scoring="r2").mean()
    # greedy forward selection with kNN (standardised)
    chosen, path = [], []
    for step in range(4):
        best = None
        for j in others:
            if j in chosen: continue
            m = make_pipeline(StandardScaler(), KNeighborsRegressor(n_neighbors=25))
            r2 = cross_val_score(m, X2[:, chosen+[j]], X2[:, k], cv=3, scoring="r2").mean()
            if best is None or r2 > best[1]: best = (j, r2)
        chosen.append(best[0]); path.append({"add": ax[best[0]], "r2": float(best[1])})
    pred[ax[k]] = {"r2_all_trees": float(r2_all), "r2_all_linear": float(r2_lin), "greedy": path}
    print(" pred", ax[k], "%.2f lin %.2f" % (r2_all, r2_lin), [(p["add"], round(p["r2"],2)) for p in path], flush=True)
out["predictability"] = pred

# ---- the project's three-way sweep (joint) ----
tr = G.triples(ds, budget_s=120); out["triples"] = tr["triples"]; out["triples_complete"] = tr["complete"]
print("triples done %.0fs complete=%s" % (time.perf_counter()-t0, tr["complete"]), flush=True)

# ---- 3-D boxiness + excess three-way (hull of samples vs pairwise cylinders) ----
def in_convex_poly(P, poly):
    poly = np.asarray(poly); m = len(poly); ok = np.ones(len(P), bool)
    sgn = None
    for a in range(m):
        p, q = poly[a], poly[(a+1) % m]
        cr = (q[0]-p[0])*(P[:,1]-p[1]) - (q[1]-p[1])*(P[:,0]-p[0])
        if sgn is None:
            # orientation of polygon
            s_all = sum((poly[b][0]-poly[b-1][0])*(poly[b][1]+poly[b-1][1]) for b in range(m)); sgn = -1 if s_all > 0 else 1
        ok &= (sgn*cr >= -1e-9)
    return ok
Xp = ds.get_samples(space="phys"); shadows = ds.cache["shadow"]
tri3 = []
mc = np.random.default_rng(7)
for i, j, k in itertools.combinations(range(n), 3):
    P3 = Xp[:, [i, j, k]]
    try: v3 = ConvexHull(P3).volume
    except Exception: continue
    lo, hi = P3.min(0), P3.max(0)
    box = np.prod(hi - lo)
    Q = lo + mc.random((60000, 3)) * (hi - lo)
    inside = np.ones(len(Q), bool)
    for (a, b), (ca, cb) in (((i, j), (0, 1)), ((i, k), (0, 2)), ((j, k), (1, 2))):
        s_ = shadows.get((a, b)) or shadows.get((b, a))
        poly = s_["polygon"] if (a, b) in shadows else [[p[1], p[0]] for p in s_["polygon"]]
        inside &= in_convex_poly(Q[:, [ca, cb]], poly)
    vcyl = box * inside.mean()
    tri3.append({"axes": [ax[i], ax[j], ax[k]], "boxiness3": float(v3/box), "cyl_frac": float(vcyl/box),
                 "excess3": float(max(0.0, 1 - v3/vcyl)) if vcyl > 0 else None})
out["tri3"] = tri3
print("3-D done %.0fs" % (time.perf_counter()-t0), flush=True)

# ---- renewables focus ----
R = gi["renewables"]; flex = G.flexibility(ds)["ranges"]; rng_ = {r["axis"]: (r["min"], r["max"]) for r in flex}
out["ranges"] = rng_
tot = Xp[:, R].sum(1)
# exact range of the total via LP
A, b = ds.A, ds.b; c = np.zeros(n); 
for a in R: c[a] = ds._scale[a]
lo = linprog(c, A_ub=A, b_ub=b, bounds=[(None,None)]*n, method="highs").fun
hi = -linprog(-c, A_ub=A, b_ub=b, bounds=[(None,None)]*n, method="highs").fun
out["renewables_total"] = {"min": float(lo), "max": float(hi), "sum_of_ranges": float(sum(rng_[a][1]-rng_[a][0] for a in GROUPS["renewables"])),
                           "sample_p05": float(np.percentile(tot, 5)), "sample_p95": float(np.percentile(tot, 95)),
                           "sample_cv": float(tot.std()/tot.mean())}
# per-axis share of total variance explained by the total vs by composition
out["renewables_pairs_dcor"] = {f"{a}|{b}": out["dcor"][ax.index(a)][ax.index(b)] for a, b in itertools.combinations(GROUPS["renewables"], 2)}
# PCA effective dimensionality of the whole cloud
Zf = (Xn - Xn.mean(0)) / Xn.std(0); ev = np.linalg.eigvalsh(np.cov(Zf.T))[::-1]; out["pca_var_frac"] = (ev/ev.sum()).tolist()
# cost correlation: how much of each axis is explained by cost premium
cost = ds.sample_cost("norm"); out["dcor_cost"] = {ax[k]: dcor(_dc(Z[:, [k]]), _dc(((cost[sub]-cost.mean())/cost.std())[:, None])) for k in range(n)}
out["dcor_renew_total_vs_rest"] = dcor(_dc(((tot[sub]-tot.mean())/tot.std())[:, None]), dcset([j for j in range(n) if j not in R]))

json.dump(out, open("stat.json", "w"), indent=1)
print("ALL DONE %.0fs" % (time.perf_counter()-t0))
