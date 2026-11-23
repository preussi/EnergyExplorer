"""Symmetric k-way clique score from the exact Möbius dividends: for a set U of k levers,
clique(U) = mean over y in U of m_y(U minus {y})  — the pure (k-1)-way synergy the other members of U
exert on each member, averaged. Reuses orders.py's LP machinery (20 s on 9 cores)."""
import json, itertools, numpy as np
from multiprocessing import Pool
import orders
from orders import widths_for, ax, n, pts
if __name__ == "__main__":
    with Pool(9) as pool: res = pool.map(widths_for, range(n))
    M = {}   # (y, S) -> (mean, se)
    for y, W in res:
        det = {S: 1 - W[S] for S in W}
        for S in det:
            acc = np.zeros(len(pts))
            for r in range(len(S)+1):
                for T in itertools.combinations(S, r): acc += (-1)**(len(S)-len(T)) * det[T]
            M[(y, S)] = (float(acc.mean()), float(acc.std(ddof=1)/np.sqrt(len(pts))))
    out = {}
    for k in range(2, 8):
        rows = []
        for U in itertools.combinations(range(n), k):
            vals = [M[(y, tuple(s for s in U if s != y))] for y in U]
            rows.append({"set": [ax[u] for u in U], "clique": float(np.mean([v[0] for v in vals])),
                         "min_member": float(min(v[0] for v in vals)), "se": float(np.sqrt(np.mean([v[1]**2 for v in vals])))})
        rows.sort(key=lambda r: -r["clique"]); out[k] = rows
    json.dump(out, open("cliques.json", "w"), indent=1); print("DONE")
