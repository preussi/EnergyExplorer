"""Counterfactual designs on the near-optimal polytope.
Start design x0, requirement R (a lever bound or a cost ceiling). Find the closest feasible design satisfying R:
  sparse   : min sum_i |x_i - x0_i|        (L1 in normalised units -> few levers move)
  balanced : min max_i |x_i - x0_i|        (L-inf -> everyone moves a little)
  cheapest : min cost  s.t. R               (ignores distance; shows what proximity costs)
Plus a Shapley attribution of the cost change between x0 and the counterfactual over the 9 levers (exact, 2^9 evaluations
of the convex piecewise-linear cost)."""
import json, itertools, numpy as np
from scipy.optimize import linprog
from common import load
from app import generate as G
ds = load(20000); ax = ds.axes; n = len(ax); A, b = ds.A, ds.b; sc = ds._scale
Xn = ds.get_samples(space="norm"); cost = ds.sample_cost("norm")
flex = {r["axis"]: (r["min"], r["max"]) for r in G.flexibility(ds)["ranges"]}

def cheb():
    x0, r = G.chebyshev_center(A, b); return x0
def extreme(axis, sign):
    c = np.zeros(n); c[ax.index(axis)] = -sign
    return linprog(c, A_ub=A, b_ub=b, bounds=[(None, None)]*n, method="highs").x
rng = np.random.default_rng(21)
anchors = [
  ("cost optimum", ds.optimum_norm, "the cheapest design of all"),
  ("most flexible", cheb(), "Chebyshev centre: farthest from every constraint"),
  ("most PV", extreme("photovoltaics", +1), "the near-optimal design with the most photovoltaics"),
  ("most nuclear", extreme("nuclear", +1), "the near-optimal design with the most nuclear"),
  ("most wind offshore", extreme("wind_offshore", +1), "the near-optimal design with the most offshore wind"),
]
for k, name in enumerate(["sample A", "sample B", "sample C"]):
    anchors.append((name, Xn[rng.integers(len(Xn))], "a uniformly drawn near-optimal design"))

def pct_range(axis, v_phys):  # position in the lever's range
    lo, hi = flex[axis]; return (v_phys - lo) / (hi - lo)
def mk(axis, kind, frac):
    lo, hi = flex[axis]; v = lo + frac*(hi - lo); return {"axis": axis, kind: float(v)}
questions = [
  {"id": "no_dac", "label": "no DAC at all", "con": {"axis": "DAC", "max": 0.0}},
  {"id": "no_ccs", "label": "no CCS", "con": {"axis": "ccs_lump", "max": 0.0}},
  {"id": "low_bio", "label": "biomass in the lowest fifth of its range", "con": mk("biomass", "max", 0.2)},
  {"id": "high_nuc", "label": "nuclear at ≥ 90 % of its range", "con": mk("nuclear", "min", 0.9)},
  {"id": "pv_cap", "label": "photovoltaics capped at 3 TW", "con": {"axis": "photovoltaics", "max": 3000.0}},
  {"id": "woff_min", "label": "wind offshore ≥ 800 GW", "con": {"axis": "wind_offshore", "min": 800.0}},
  {"id": "bat_cap", "label": "battery capped at 1 TWh", "con": {"axis": "battery", "max": 1000.0}},
  {"id": "cost2", "label": "cost premium ≤ 2 %", "budget": 0.2},
  {"id": "cost5", "label": "cost premium ≤ 5 %", "budget": 0.5},
]
def system(q):
    cons = [q["con"]] if "con" in q else []
    return G._constrained_system(ds, cons, q.get("budget"))
def satisfied(q, x):
    Aq, bq = system(q); return bool(np.all(Aq @ x <= bq + 1e-7))

def solve(q, x0, mode):
    Aq, bq = system(q); m = Aq.shape[0]
    if mode == "sparse":   # vars: x (n), d (n) with d >= |x - x0|
        c = np.r_[np.zeros(n), np.ones(n)]
        Aub = np.block([[Aq, np.zeros((m, n))], [np.eye(n), -np.eye(n)], [-np.eye(n), -np.eye(n)]])
        bub = np.r_[bq, x0, -x0]
        r = linprog(c, A_ub=Aub, b_ub=bub, bounds=[(None, None)]*n + [(0, None)]*n, method="highs")
        return r.x[:n] if r.success else None
    if mode == "balanced":  # vars: x (n), t with t >= |x_i - x0_i|
        c = np.r_[np.zeros(n), 1.0]
        Aub = np.block([[Aq, np.zeros((m, 1))], [np.eye(n), -np.ones((n, 1))], [-np.eye(n), -np.ones((n, 1))]])
        bub = np.r_[bq, x0, -x0]
        r = linprog(c, A_ub=Aub, b_ub=bub, bounds=[(None, None)]*n + [(0, None)], method="highs")
        return r.x[:n] if r.success else None
    if mode == "cheapest":  # vars: x (n), t (cost epigraph): cost_A x - k t <= cost_b
        c = np.r_[np.zeros(n), 1.0]
        Aub = np.block([[Aq, np.zeros((m, 1))], [ds._cost_A, -ds._cost_k[:, None]]])
        bub = np.r_[bq, ds._cost_b]
        r = linprog(c, A_ub=Aub, b_ub=bub, bounds=[(None, None)]*n + [(0, 1)], method="highs")
        return r.x[:n] if r.success else None

def shapley_cost(x0, x1):
    """Shapley split of cost(x1) - cost(x0) over levers (exact, 2^n coalitions)."""
    f = {}
    for mask in range(1 << n):
        x = x0.copy()
        for i in range(n):
            if mask >> i & 1: x[i] = x1[i]
        f[mask] = float(ds.cost_norm(x)[0])
    from math import factorial
    phi = np.zeros(n)
    for i in range(n):
        for mask in range(1 << n):
            if mask >> i & 1: continue
            s = bin(mask).count("1"); w = factorial(s) * factorial(n - s - 1) / factorial(n)
            phi[i] += w * (f[mask | (1 << i)] - f[mask])
    return phi

def pack(x):
    return {"norm": [float(v) for v in x], "phys": [float(v*s) for v, s in zip(x, sc)], "cost": float(ds.cost_norm(x)[0])}
out = {"axes": ax, "units": ds.units, "ranges": {a: list(flex[a]) for a in ax}, "epsilon": ds.epsilon, "c_star": ds.c_star,
       "anchors": [{"name": nm, "note": note, **pack(x)} for nm, x, note in anchors], "questions": [{"id": q["id"], "label": q["label"]} for q in questions], "results": {}}
for ai, (nm, x0, _) in enumerate(anchors):
    for q in questions:
        key = f"{ai}|{q['id']}"
        if satisfied(q, x0):
            out["results"][key] = {"already": True}; continue
        res = {"already": False, "variants": {}}
        for mode in ("sparse", "balanced", "cheapest"):
            x1 = solve(q, x0, mode)
            if x1 is None: res["variants"][mode] = None; continue
            d = x1 - x0
            res["variants"][mode] = {**pack(x1), "delta_norm": [float(v) for v in d], "l1": float(np.abs(d).sum()), "linf": float(np.abs(d).max()),
                                     "n_changed": int((np.abs(d) > 0.01).sum()), "shapley": [float(v) for v in shapley_cost(x0, x1)]}
        out["results"][key] = res
    print(nm, "done", flush=True)
json.dump(out, open("cf_data.json", "w"), separators=(",", ":"))
