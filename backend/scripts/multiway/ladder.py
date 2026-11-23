"""Greedy room-left ladder: for each lever y, add the other lever that removes the most of y's
remaining range (exact fibre width, averaged over N sampled designs), one at a time to 8.
Usage: ladder.py [n_designs=400] [out=ladder.json]. 400 designs take ~210 s; 40 take ~25 s but the
greedy ORDER is then noise-sensitive (first pin swapped for 3 of 9 levers vs 400), the heights are not (±3 pts)."""
import json, sys, time, numpy as np
from common import load
from scipy.optimize import linprog
t0=time.perf_counter(); ds=load(20000); ax=ds.axes; n=len(ax); A,b=ds.A,ds.b
ND=int(sys.argv[1]) if len(sys.argv)>1 else 400; OUT=sys.argv[2] if len(sys.argv)>2 else "ladder.json"
rng=np.random.default_rng(3); pts=ds.get_samples(space="norm")[rng.choice(20000,ND,replace=False)]
def width(y, fixed, p):
    bounds=[(None,None)]*n
    for f in fixed: bounds[f]=(p[f],p[f])
    c=np.zeros(n); c[y]=1
    lo=linprog(c,A_ub=A,b_ub=b,bounds=bounds,method="highs"); hi=linprog(-c,A_ub=A,b_ub=b,bounds=bounds,method="highs")
    return (hi.x[y]-lo.x[y]) if lo.success and hi.success else np.nan
def det(y, fixed): return float(1-np.nanmean([width(y,fixed,p) for p in pts]))  # ranges are [0,1] normalised
out={}
for y in range(n):
    chosen=[]; path=[{"k":0,"det":0.0,"add":None}]
    while len(chosen)<n-1:
        best=None
        for z in range(n):
            if z==y or z in chosen: continue
            d=det(y,chosen+[z])
            if best is None or d>best[0]: best=(d,z)
        chosen.append(best[1]); path.append({"k":len(chosen),"det":best[0],"add":ax[best[1]]})
    out[ax[y]]=path; print(ax[y],[(p["add"],round(p["det"],2)) for p in path[1:]], "%.0fs"%(time.perf_counter()-t0), flush=True)
json.dump({"n_designs":ND,"seed":3,"ladder":out},open(OUT,"w"),indent=1); print("DONE")
