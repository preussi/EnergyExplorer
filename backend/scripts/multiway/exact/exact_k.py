"""Exhaustive, sample-free k-way coupling from the exact vertex set of the 9-D polytope.
For every subset S of size k: proj_S(P) = conv(V[:,S]) (exact), its volume, boxiness
vol/box, the (k-1)-cylinder intersection C_S = ∩_j lift(proj_{S minus j}) and the pure k-way
excess 1 - vol(proj_S)/vol(C_S), plus the facets of proj_S whose normal has full support
(genuinely k-way constraints).  Usage: exact_k.py K [procs]  (needs exact_{K-1}.json for K>=3)."""
import os; OUT=os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)),"out/"))
import sys, json, time, itertools, os, numpy as np
from multiprocessing import Pool
from scipy.spatial import ConvexHull, HalfspaceIntersection
SC=OUT
AX=["nuclear","photovoltaics","wind_offshore","wind_onshore","electrolysis","DAC","battery","ccs_lump","biomass"]
K=int(sys.argv[1]); PROCS=int(sys.argv[2]) if len(sys.argv)>2 else 1
V=np.load(SC+"verts.npz")["V"]; X0=V.mean(0)
prev=json.load(open(SC+f"exact_{K-1}.json")) if 3<=K<=4 else None  # 5-D cylinder intersections take >15 min each in qhull
def key(S): return ",".join(AX[i] for i in S)
def dedupe_eq(E):
    E=E/np.linalg.norm(E[:,:-1],axis=1,keepdims=True); return np.unique(np.round(E,8),axis=0)
def hull(P):
    for o in (("QJ",) if P.shape[1]>=6 else ("Q12","QJ")):
        try: return ConvexHull(P,qhull_options=o), o
        except Exception: pass
    raise RuntimeError("hull failed")
def one(S):
    t=time.perf_counter(); P=np.unique(np.round(V[:,S],7),axis=0)
    h,o1=hull(P)
    lo,hi=P.min(0),P.max(0); box=float(np.prod(hi-lo)); vol=float(h.volume)
    if len(S)>=6:   # joggled hull: millions of simplicial facets, not the true facets -> volume only
        return {"set":key(S),"k":len(S),"vol":vol,"box":box,"boxiness":vol/box,"n_facets":None,"n_full_support_facets":None,
                "n_hull_vertices":int(len(h.vertices)),"n_simplices":int(len(h.simplices)),"qhull":[o1],
                "ranges":{AX[i]:[float(lo[a]),float(hi[a])] for a,i in enumerate(S)},"secs":round(time.perf_counter()-t,1)}
    E=dedupe_eq(h.equations)
    full=[e for e in E if np.all(np.abs(e[:-1])>1e-6)]
    out={"set":key(S),"k":len(S),"vol":vol,"box":box,"boxiness":vol/box,"n_facets":int(len(E)),"n_full_support_facets":len(full),
         "ranges":{AX[i]:[float(lo[a]),float(hi[a])] for a,i in enumerate(S)},
         "facets":[[float(x) for x in e] for e in E] if len(S)<=5 else None}
    # genuinely k-way facets in physical-ish words: normal over the set's axes + offset (normalised coords)
    out["full_support_facets"]=[{"w":{AX[S[a]]:round(float(e[a]),4) for a in range(len(S))},"c":round(float(-e[-1]),4)} for e in full[:12]]
    if prev is not None:
        H=[]
        for j in range(len(S)):
            sub=tuple(x for a,x in enumerate(S) if a!=j); F=np.array(prev[key(sub)]["facets"])
            lift=np.zeros((len(F),len(S)+1)); lift[:,[a for a in range(len(S)) if a!=j]]=F[:,:-1]; lift[:,-1]=F[:,-1]; H.append(lift)
        H=np.vstack(H); hs=HalfspaceIntersection(H,X0[list(S)],qhull_options="Q12")
        C=np.unique(np.round(hs.intersections,7),axis=0); hc,o2=hull(C); cvol=float(hc.volume); out["qhull"]=[o1,o2]
        out["cyl_vol"]=cvol; out["excess"]=1-vol/cvol
    out["secs"]=round(time.perf_counter()-t,1); return out
if __name__=="__main__":
    subs=list(itertools.combinations(range(9),K)); t0=time.perf_counter()
    shard=int(sys.argv[3]) if len(sys.argv)>3 else None; nsh=int(sys.argv[4]) if len(sys.argv)>4 else 1
    if shard is not None: subs=subs[shard::nsh]   # robust sharding: one serial process per shard, no Pool
    res=[one(S) for S in subs] if (PROCS==1 or shard is not None) else Pool(PROCS).map(one,subs,chunksize=1)
    for r in res: print("  done",r["set"],r["secs"],"s",flush=True)
    json.dump({r["set"]:r for r in res},open(SC+(f"exact_{K}_shard{shard}.json" if shard is not None else f"exact_{K}.json"),"w"))
    print(f"k={K}: {len(res)} subsets in {time.perf_counter()-t0:.0f}s; max secs/subset {max(r['secs'] for r in res)}")
    for r in sorted(res,key=lambda r:-r.get("excess",1-r["boxiness"]))[:8]:
        print(f"  {r['set']:55s} boxiness {r['boxiness']:.3f}  excess {r.get('excess',float('nan')):.3f}  k-way facets {r['n_full_support_facets']}/{r['n_facets']}")
