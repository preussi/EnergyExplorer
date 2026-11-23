"""Volume lens for k = 4, 5: boxiness_k = vol(proj_S P)/box, and the pure k-way excess
excess_k = 1 - vol(proj_S P) / vol(intersection of the k cylinders over its (k-1)-faces).
Volumes from convex hulls of the 20k-sample cloud (inner approximation); a bias check against
LP-exact membership is done for the top set."""
import json, itertools, time, numpy as np
from scipy.spatial import ConvexHull
from scipy.optimize import linprog
from common import load
t0=time.perf_counter(); ds=load(20000); ax=ds.axes; n=len(ax); Xp=ds.get_samples(space="phys"); A,b=ds.A,ds.b
hulls={}
def hull(S):
    if S not in hulls: hulls[S]=ConvexHull(Xp[:,list(S)])
    return hulls[S]
def inside(H, Q):  # Q (m, d) -> bool
    E=H.equations; return np.all(Q@E[:,:-1].T + E[:,-1] <= 1e-9, axis=1)
rng=np.random.default_rng(11); out={}
for k in (4,5):
    rows=[]
    for S in itertools.combinations(range(n),k):
        H=hull(S); lo,hi=Xp[:,list(S)].min(0),Xp[:,list(S)].max(0); box=float(np.prod(hi-lo))
        Q=lo+rng.random((40000,k))*(hi-lo); ok=np.ones(len(Q),bool)
        for i in range(k):
            F=tuple(s for j,s in enumerate(S) if j!=i); cols=[j for j in range(k) if j!=i]
            ok &= inside(hull(F), Q[:,cols])
        vcyl=box*ok.mean(); v=H.volume
        rows.append({"set":[ax[s] for s in S],"boxiness":v/box,"cyl_frac":vcyl/box,"excess":max(0.0,1-v/vcyl) if vcyl>0 else None})
    rows.sort(key=lambda r:-(r["excess"] or 0)); out[k]=rows
    print(f"k={k} done %.0fs"%(time.perf_counter()-t0), flush=True)
# bias check on the top k=4 set: exact membership by LP feasibility
top=out[4][0]["set"]; S=[ax.index(a) for a in top]; lo,hi=Xp[:,S].min(0),Xp[:,S].max(0)
Q=lo+rng.random((1500,4))*(hi-lo); sc=ds._scale[S]
def feas(fix_idx, q):
    bounds=[(None,None)]*n
    for s,v in zip(fix_idx,q): bounds[s]=(v/ds._scale[s],v/ds._scale[s])
    return linprog(np.zeros(n),A_ub=A,b_ub=b,bounds=bounds,method="highs").status==0
inP=np.array([feas(S,q) for q in Q]); inC=np.array([all(feas([s for j,s in enumerate(S) if j!=i],[v for j,v in enumerate(q) if j!=i]) for i in range(4)) for q in Q])
ex_exact=1-inP.mean()/inC.mean(); 
H=hull(tuple(S)); okh=inside(H,Q); okc=np.ones(len(Q),bool)
for i in range(4):
    F=tuple(s for j,s in enumerate(S) if j!=i); cols=[j for j in range(4) if j!=i]; okc&=inside(hull(F),Q[:,cols])
out["bias_check"]={"set":top,"exact_excess":float(ex_exact),"hull_excess_same_points":float(1-okh.mean()/okc.mean()),
                   "exact_in_proj":float(inP.mean()),"hull_in_proj":float(okh.mean()),"exact_in_cyl":float(inC.mean()),"hull_in_cyl":float(okc.mean())}
print("bias check", out["bias_check"], flush=True)
json.dump(out,open("kvol.json","w"),indent=1); print("DONE %.0fs"%(time.perf_counter()-t0))
