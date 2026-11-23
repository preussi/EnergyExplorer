"""Exact k-way cut depth, no volumes: for each full-support facet w·x <= c of proj_S(P),
how much further the (k-1)-cylinder intersection C_S = ∩_j lift(proj_{S minus j}) reaches in
direction w than the body does, relative to the body's width in that direction:
depth(w) = (h_C(w) - c) / (c - min_P w·x).   depth(S) = max and mean over facets.
Also the same on the 2^(k-1) diagonal directions (±1,...,±1)/sqrt(k).
Usage: depth_k.py K [procs]   (reads exact_K.json and exact_{K-1}.json)"""
import os; OUT=os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)),"out/"))
import sys, json, time, itertools, os, numpy as np
from multiprocessing import Pool
from scipy.optimize import linprog
SC=OUT
AX=["nuclear","photovoltaics","wind_offshore","wind_onshore","electrolysis","DAC","battery","ccs_lump","biomass"]
K=int(sys.argv[1]); PROCS=int(sys.argv[2]) if len(sys.argv)>2 else 1; MAXF=int(sys.argv[3]) if len(sys.argv)>3 else 400
d=np.load(SC+"verts.npz"); A,b=d["A"],d["b"]
import os
def load_level(k):
    """facet arrays per set: from facets_k.npz (compact) when present, else from the JSON ("facets" or FM "H")."""
    if os.path.exists(SC+f"facets_{k}.npz"):
        z=np.load(SC+f"facets_{k}.npz"); return {n.replace("|",","):z[n] for n in z.files}
    d=json.load(open(SC+f"exact_{k}.json")); out={}
    for s,r in d.items():
        if r.get("facets") is not None: out[s]=np.array(r["facets"])
        else: F=np.array(r["H"]); F[:,-1]*=-1; out[s]=F   # FM rows are [A | b] (A x <= b); qhull convention is [n | off] (n x + off <= 0)
    return out
CURF=load_level(K); PREVF=load_level(K-1)
cur=json.load(open(SC+(f"exact_{K}_light.json" if os.path.exists(SC+f"exact_{K}_light.json") else f"exact_{K}.json")))
for s in cur: cur[s].pop("facets",None); cur[s].pop("H",None)
def facets_of(level,s): return CURF[s] if level=="cur" else PREVF[s]
def idx(s): return [AX.index(a) for a in s.split(",")]
def hP(u,S):  # max u·x_S over P
    c=np.zeros(9); c[S]=-u; r=linprog(c,A_ub=A,b_ub=b,bounds=[(None,None)]*9,method="highs"); return -r.fun
def one(s):
    t=time.perf_counter(); S=idx(s); k=len(S); rec=cur[s]
    H=[]
    for j in range(k):
        sub=",".join(AX[i] for a,i in enumerate(S) if a!=j); F=facets_of("prev",sub); lift=np.zeros((len(F),k+1)); lift[:,[a for a in range(k) if a!=j]]=F[:,:-1]; lift[:,-1]=F[:,-1]; H.append(lift)
    H=np.vstack(H); Hc,hb=H[:,:-1],-H[:,-1]   # Hc x <= hb
    big=len(H)>60000
    rng=np.random.default_rng(0); work=np.unique(np.concatenate([np.where((np.abs(Hc)>1e-6).sum(1)==1)[0], rng.choice(len(H),min(2000,len(H)),replace=False)]))
    def hC(u):
        if not big:
            r=linprog(-u,A_ub=Hc,b_ub=hb,bounds=[(None,None)]*k,method="highs"); return -r.fun if r.success else np.nan
        # exact constraint generation: solve on a working set, add the most violated rows, repeat until none violated
        nonlocal_work=[work]
        for it in range(80):
            W=nonlocal_work[0]; r=linprog(-u,A_ub=Hc[W],b_ub=hb[W],bounds=[(-5,5)]*k,method="highs")
            if not r.success: return np.nan
            viol=Hc@r.x-hb; bad=np.where(viol>1e-9)[0]
            if len(bad)==0: return -r.fun
            add=bad[np.argsort(-viol[bad])[:300]]; nonlocal_work[0]=np.unique(np.concatenate([W,add]))
        return np.nan
    F=facets_of("cur",s); full=F[np.all(np.abs(F[:,:-1])>1e-6,axis=1)]
    if len(full)>MAXF: full=full[np.random.default_rng(0).choice(len(full),MAXF,replace=False)]
    dep=[]
    for f in full:
        w,c=f[:-1],-f[-1]; top=hC(w); lo=-hP(-w,S); wd=c-lo
        if wd>1e-9: dep.append((top-c)/wd)
    dep=np.array(dep)
    diag=[]
    for sg in itertools.product([1,-1],repeat=k-1):
        u=np.array((1,)+sg)/np.sqrt(k); top=hC(u); hi=hP(u,S); lo=-hP(-u,S); diag.append((top-hi)/(hi-lo))
    diag=np.array(diag)
    return {"set":s,"k":k,"n_full":int(len(full)),"depth_max":float(np.nanmax(dep)) if len(dep) else 0.0,"depth_mean":float(np.nanmean(dep)) if len(dep) else 0.0,
            "diag_max":float(np.nanmax(diag)),"diag_mean":float(np.nanmean(diag)),"cyl_rows":int(len(H)),"secs":round(time.perf_counter()-t,1)}
if __name__=="__main__":
    keys=list(cur.keys()); t0=time.perf_counter()
    res=Pool(PROCS).map(one,keys,chunksize=1) if PROCS>1 else [one(s) for s in keys]
    for r in res: cur[r["set"]]["depth"]={k:v for k,v in r.items() if k not in ("set","k")}
    json.dump(cur,open(SC+f"exact_{K}_light.json","w"))
    print(f"k={K}: {len(res)} sets, {time.perf_counter()-t0:.0f}s, max secs {max(r['secs'] for r in res)}")
    for r in sorted(res,key=lambda r:-r["depth_max"])[:8]: print(f"  {r['set']:60s} depth max {r['depth_max']:.3f} mean {r['depth_mean']:.3f}  diag max {r['diag_max']:.3f}  facets {r['n_full']}  rows {r['cyl_rows']}")
