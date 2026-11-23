"""Boxiness of the 7- and 8-lever shapes by Monte Carlo with an EXACT feasibility test:
uniform points in the box of per-lever ranges, each tested by one LP (does a feasible
completion exist?).  No sample cloud; the only error is binomial.  Usage: mc78.py shard nshards"""
import sys, json, time, itertools, numpy as np
from scipy.optimize import linprog
SC = "/private/tmp/claude-501/-Users-uzeyir-Documents-ETH-Semesterpro/adbd32fb-bdf9-48f3-9f42-15d73f629edc/scratchpad/mfd/"
AX = ["nuclear", "photovoltaics", "wind_offshore", "wind_onshore", "electrolysis", "DAC", "battery", "ccs_lump", "biomass"]
d = np.load(SC + "verts.npz"); V, A, b = d["V"], d["A"], d["b"]; n = 9
lo, hi = V.min(0), V.max(0); N = 10000
shard = int(sys.argv[1]); nsh = int(sys.argv[2])
subs = [S for k in (7, 8) for S in itertools.combinations(range(9), k)][shard::nsh]
out = {}
for S in subs:
    t = time.perf_counter(); rng = np.random.default_rng(hash(S) % (2**32)); S = list(S)
    P = lo[S] + rng.random((N, len(S))) * (hi[S] - lo[S]); inside = 0
    for p in P:
        bounds = [(None, None)] * n
        for a, i in enumerate(S): bounds[i] = (p[a], p[a])
        r = linprog(np.zeros(n), A_ub=A, b_ub=b, bounds=bounds, method="highs")
        inside += (r.status == 0)
    ph = inside / N; se = (ph * (1 - ph) / N) ** 0.5
    key = ",".join(AX[i] for i in S)
    out[key] = {"k": len(S), "boxiness": ph, "se": se, "n": N}
    print(f"  done {key} boxiness {ph:.4f} ± {se:.4f} {time.perf_counter()-t:.0f}s", flush=True)
json.dump(out, open(SC + f"mc78_shard{shard}.json", "w"))
