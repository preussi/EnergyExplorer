"""Exact 8-D projections by Fourier-Motzkin elimination of one variable + LP redundancy
removal, using the exact vertex set to certify facets: a candidate row is a facet of
proj_S iff the projected vertices tight on it span 7 dimensions."""
import os; OUT=os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)),"out/"))
import json, time, itertools, numpy as np
from scipy.optimize import linprog
SC=OUT
AX=["nuclear","photovoltaics","wind_offshore","wind_onshore","electrolysis","DAC","battery","ccs_lump","biomass"]
d=np.load(SC+"verts.npz"); V,A,b=d["V"],d["A"],d["b"]; n=9
def fm_once(A,b,j):
    aj=A[:,j]; pos,neg,zer=np.where(aj>1e-12)[0],np.where(aj<-1e-12)[0],np.where(np.abs(aj)<=1e-12)[0]
    rows=[np.hstack([A[zer],b[zer,None]])]
    for p in pos:
        for q in neg:
            r=A[p]*(-aj[q])+A[q]*aj[p]; c=b[p]*(-aj[q])+b[q]*aj[p]; rows.append(np.hstack([r,c])[None,:])
    R=np.vstack(rows); R=np.delete(R,j,axis=1)   # columns: the 8 kept coords + rhs
    nr=np.linalg.norm(R[:,:-1],axis=1); R=R[nr>1e-12]; R=R/np.linalg.norm(R[:,:-1],axis=1,keepdims=True)
    return np.unique(np.round(R,10),axis=0)
out={}
for j in range(n):
    t=time.perf_counter(); S=[i for i in range(n) if i!=j]; R=fm_once(A,b,j); W,c=R[:,:-1],R[:,-1]
    VS=V[:,S]
    # certify facets with the vertex set: tight vertices must span 7 dims
    print(f"  {AX[j]}: {len(W)} candidates",flush=True)
    facets=[]
    for s0 in range(0,len(W),100):
        G=VS@W[s0:s0+100].T-c[None,s0:s0+100]; tight=np.abs(G)<1e-7; cnt=tight.sum(0)
        for r in np.where(cnt>=8)[0]:
            idx=np.where(tight[:,r])[0]; Q=VS[idx]-VS[idx[0]]
            if np.linalg.matrix_rank(Q,tol=1e-7)>=7: facets.append(s0+r)
    F=R[facets]; full=[f for f in F if np.all(np.abs(f[:-1])>1e-6)]
    supp=[int(np.sum(np.abs(f[:-1])>1e-6)) for f in F]
    out[",".join(AX[i] for i in S)]={"k":8,"n_facets":len(F),"n_full_support_facets":len(full),"support_hist":{str(s):supp.count(s) for s in sorted(set(supp))},
        "full_support_facets":[{"w":{AX[S[a]]:round(float(f[a]),4) for a in range(8)},"c":round(float(f[-1]),4)} for f in full],
        "candidates":int(len(W)),"secs":round(time.perf_counter()-t,1),"H":F.tolist(),"S":S}
    print(f"drop {AX[j]:14s} candidates {len(W):6d} facets {len(F):5d} full-support {len(full):4d} support hist {out[','.join(AX[i] for i in S)]['support_hist']} {time.perf_counter()-t:.0f}s",flush=True)
json.dump(out,open(SC+"exact_8.json","w"),indent=1)
