import sys, time, numpy as np
sys.path.insert(0,"scripts/multiway")
from common import load
from scipy.optimize import linprog
from scipy.spatial import HalfspaceIntersection
ds=load(2000); A,b=ds.A.copy(),ds.b.copy(); m,n=A.shape; t0=time.perf_counter()
# normalise rows
nr=np.linalg.norm(A,axis=1); nz=nr>1e-12; print("zero rows dropped",(~nz).sum()); A,b,nr=A[nz],b[nz],nr[nz]; A=A/nr[:,None]; b=b/nr; m=len(A)
# drop redundant rows: row r redundant if max a_r x s.t. others <= b_r
keep=np.ones(m,bool)
for r in range(m):
    mask=keep.copy(); mask[r]=False
    res=linprog(-A[r],A_ub=A[mask],b_ub=b[mask],bounds=[(None,None)]*n,method="highs")
    if res.success and -res.fun <= b[r]+1e-9: keep[r]=False
A,b=A[keep],b[keep]; print("non-redundant rows",keep.sum(),"of",m,"%.1fs"%(time.perf_counter()-t0))
# chebyshev centre
c=np.zeros(n+1); c[-1]=-1
res=linprog(c,A_ub=np.hstack([A,np.ones((len(A),1))]),b_ub=b,bounds=[(None,None)]*n+[(0,None)],method="highs")
x0=res.x[:n]; print("cheb radius",res.x[-1])
hs=HalfspaceIntersection(np.hstack([A,-b[:,None]]),x0,qhull_options="Qt")
V=np.unique(np.round(hs.intersections,9),axis=0)
print("vertices",len(V),"%.1fs"%(time.perf_counter()-t0))
viol=(A@V.T-b[:,None]).max(); print("max violation",viol)
import os; OUT=os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)),"out/")); os.makedirs(OUT,exist_ok=True); np.savez(OUT+"verts.npz",V=V,A=A,b=b)
