"""ONE exact number for every combination S of levers, same definition at every size k.

pure_kway(S) = how far the shape implied by S's (k-1)-sub-combinations reaches beyond the
real shape of S, as a share of the real shape's width, maximised over a fixed family of
directions.  Needs no facets: the support of the cylinder intersection
C_S = { x_S : every (k-1)-subvector of x_S has SOME feasible completion in P } in direction u
is one LP over k stitched copies of the 9-D system (copy j must agree with x on S minus j).

Direction family (identical recipe for every S): all 2^(k-1) diagonal sign patterns,
the 9-D body's own facet normals restricted to S (those with full support on S), and 200
seeded random full-support directions.  Each value is exact; the max over the family is a
lower bound on the true maximum over all directions.

Also total(S) = 1 - boxiness where the exact volume exists (k <= 6), and a width-based
box shortfall over the same family for every k.

Usage: uniform.py [shard nshards]   -> uniform_shard{i}.json
"""
import sys, json, time, itertools, numpy as np
from scipy.optimize import linprog
from scipy.sparse import block_diag, csr_matrix, vstack, hstack, eye
import os; SC = os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "out/"))
AX = ["nuclear", "photovoltaics", "wind_offshore", "wind_onshore", "electrolysis", "DAC", "battery", "ccs_lump", "biomass"]
d = np.load(SC + "verts.npz"); A, b = d["A"], d["b"]; m, n = A.shape
NRAND = 200

def support_P(u, S):
    c = np.zeros(n); c[S] = -u
    r = linprog(c, A_ub=A, b_ub=b, bounds=[(None, None)] * n, method="highs"); return -r.fun

def cyl_system(S):
    """Variables: x_S (k) then k copies y^1..y^k of the 9-D design.  Constraints:
    A y^j <= b for all j;  y^j_i = x_i for i in S, i != S[j]  (copy j may differ from x only in lever S[j])."""
    k = len(S)
    Aub = block_diag([csr_matrix(A)] * k, format="csr")
    Aub = hstack([csr_matrix((m * k, k)), Aub], format="csr"); bub = np.tile(b, k)
    rows, cols, vals = [], [], []
    r = 0
    for j in range(k):
        for a, i in enumerate(S):
            if a == j: continue
            rows += [r, r]; cols += [a, k + j * n + i]; vals += [1.0, -1.0]; r += 1
    Aeq = csr_matrix((vals, (rows, cols)), shape=(r, k + k * n)); beq = np.zeros(r)
    return Aub, bub, Aeq, beq

def support_C(u, sysC, k):
    Aub, bub, Aeq, beq = sysC
    c = np.zeros(k + k * n); c[:k] = -u
    r = linprog(c, A_ub=Aub, b_ub=bub, A_eq=Aeq, b_eq=beq, bounds=[(None, None)] * (k + k * n), method="highs")
    return -r.fun if r.success else np.nan

def directions(S, rng):
    k = len(S); U = []
    for sg in itertools.product([1, -1], repeat=k - 1): U.append(np.array((1,) + sg) / np.sqrt(k))
    F = A[:, S]; F = F[np.all(np.abs(F) > 1e-6, axis=1)]
    for f in F: U.append(f / np.linalg.norm(f))
    R = rng.standard_normal((NRAND, k)); R[np.abs(R) < 0.05] = 0.05
    U += list(R / np.linalg.norm(R, axis=1, keepdims=True))
    return np.array(U), len(F)

def one(S):
    t = time.perf_counter(); k = len(S); S = list(S)
    sysC = cyl_system(S); U, nf = directions(S, np.random.default_rng(0))
    lo = np.array([-support_P(-np.eye(k)[a], S) for a in range(k)]); hi = np.array([support_P(np.eye(k)[a], S) for a in range(k)])
    depth, short = [], []
    for u in U:
        hP = support_P(u, S); hPm = support_P(-u, S); w = hP + hPm
        hC = support_C(u, sysC, k)
        hB = np.sum(np.where(u > 0, u * hi, u * lo))         # support of the bounding box
        if w > 1e-9:
            depth.append((hC - hP) / w); short.append((hB - hP) / w)
    depth, short = np.array(depth), np.array(short)
    nd = 2 ** (k - 1)
    return {"set": ",".join(AX[i] for i in S), "k": k, "n_dirs": int(len(U)), "n_body_facet_dirs": int(nf),
            "pure_max": float(np.nanmax(depth)), "pure_mean": float(np.nanmean(depth)),
            "pure_diag_max": float(np.nanmax(depth[:nd])), "pure_facetdir_max": float(np.nanmax(depth[nd:nd + nf])) if nf else None,
            "pure_rand_max": float(np.nanmax(depth[nd + nf:])),
            "shortfall_max": float(np.nanmax(short)), "shortfall_mean": float(np.nanmean(short)),
            "secs": round(time.perf_counter() - t, 1)}

if __name__ == "__main__":
    shard = int(sys.argv[1]) if len(sys.argv) > 1 else 0; nsh = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    subs = [S for k in range(2, 9) for S in itertools.combinations(range(9), k)][shard::nsh]
    out = {}
    for S in subs:
        r = one(S); out[r["set"]] = r; print("  done", r["set"], r["k"], "pure_max %.3f" % r["pure_max"], r["secs"], "s", flush=True)
    json.dump(out, open(SC + f"uniform_shard{shard}.json", "w"))
    print("DONE", len(out))
