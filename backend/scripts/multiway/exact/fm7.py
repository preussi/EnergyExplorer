"""Exact 7-D projections: FM-eliminate a second variable from the exact 8-D H-rep (the
smaller parent), certify each candidate as a facet with the exact vertex set (tight
vertices must span 6 dims). Saves facet H-reps for the depth step."""
import os; OUT=os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)),"out/"))
import json, time, itertools, numpy as np, sys
from multiprocessing import Pool
SC=OUT
AX=["nuclear","photovoltaics","wind_offshore","wind_onshore","electrolysis","DAC","battery","ccs_lump","biomass"]
V=np.load(SC+"verts.npz")["V"]; E8=json.load(open(SC+"exact_8.json"))
def fm_once(A,b,j):
    aj=A[:,j]; pos,neg,zer=np.where(aj>1e-12)[0],np.where(aj<-1e-12)[0],np.where(np.abs(aj)<=1e-12)[0]
    R=[np.hstack([A[zer],b[zer,None]])]
    if len(pos) and len(neg):
        P=np.hstack([A[pos],b[pos,None]]); N=np.hstack([A[neg],b[neg,None]])
        comb=(P[:,None,:]*(-aj[neg])[None,:,None]+N[None,:,:]*aj[pos][:,None,None]).reshape(-1,A.shape[1]+1); R.append(comb)
    R=np.vstack(R); R=np.delete(R,j,axis=1); nr=np.linalg.norm(R[:,:-1],axis=1); R=R[nr>1e-12]; R=R/np.linalg.norm(R[:,:-1],axis=1,keepdims=True)
    return np.unique(np.round(R,10),axis=0)
def certify(R,VS,dim):
    W,c=R[:,:-1],R[:,-1]; keep=[]
    for s0 in range(0,len(W),300):
        G=VS@W[s0:s0+300].T-c[None,s0:s0+300]; tight=np.abs(G)<1e-7; cnt=tight.sum(0)
        for r in np.where(cnt>=dim+1)[0]:
            idx=np.where(tight[:,r])[0]; Q=VS[idx]-VS[idx[0]]
            if np.linalg.matrix_rank(Q,tol=1e-7)>=dim: keep.append(s0+r)
    return R[keep]
def one(S):
    t=time.perf_counter(); drop=[j for j in range(9) if j not in S]
    # parent: the 8-D projection with fewer facets
    par=min(drop,key=lambda j:E8[",".join(AX[i] for i in range(9) if i!=j)]["n_facets"]); other=[j for j in drop if j!=par][0]
    e=E8[",".join(AX[i] for i in range(9) if i!=par)]; H=np.array(e["H"]); S8=e["S"]; jj=S8.index(other)
    R=fm_once(H[:,:-1],H[:,-1],jj); F=certify(R,V[:,list(S)],6)  # a facet of a 7-D polytope is 6-dimensional
    supp=[int(np.sum(np.abs(f[:-1])>1e-6)) for f in F]; full=[f for f in F if np.all(np.abs(f[:-1])>1e-6)]
    return {"set":",".join(AX[i] for i in S),"k":7,"S":list(S),"n_facets":len(F),"n_full_support_facets":len(full),"candidates":int(len(R)),
            "support_hist":{str(s):supp.count(s) for s in sorted(set(supp))},
            "full_support_facets":[{"w":{AX[S[a]]:round(float(f[a]),4) for a in range(7)},"c":round(float(f[-1]),4)} for f in full],
            "H":F.tolist(),"secs":round(time.perf_counter()-t,1)}
if __name__=="__main__":
    subs=list(itertools.combinations(range(9),7)); t0=time.perf_counter()
    res=Pool(int(sys.argv[1]) if len(sys.argv)>1 else 4).map(one,subs,chunksize=1)
    json.dump({r["set"]:r for r in res},open(SC+"exact_7.json","w"))
    for r in sorted(res,key=lambda r:-r["n_full_support_facets"]): print(f"{r['set']:90s} cand {r['candidates']:7d} facets {r['n_facets']:6d} full {r['n_full_support_facets']:4d} {r['secs']}s",flush=True)
    print(f"k=7 done in {time.perf_counter()-t0:.0f}s")
