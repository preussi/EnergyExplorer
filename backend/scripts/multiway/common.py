import sys, numpy as np
import pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from app.data import Dataset
from app import generate as G

SHORT = {"nuclear":"nuc","photovoltaics":"PV","wind_offshore":"wOff","wind_onshore":"wOn",
         "electrolysis":"ely","DAC":"DAC","battery":"bat","ccs_lump":"CCS","biomass":"bio"}
GROUPS = {"renewables":["photovoltaics","wind_offshore","wind_onshore"],
          "firm":["nuclear","biomass"],
          "flex":["battery","electrolysis"],
          "carbon":["DAC","ccs_lump"]}

def load(n=20000):
    p = np.load(str(pathlib.Path(__file__).resolve().parents[2] / "data" / "polytope_13.npz"), allow_pickle=True)
    return Dataset(p, name="v13", n_samples=n)

def tech_rows(ds):
    """Rows of ds.A that did NOT come from the cost epigraph (FM puts zero-cost rows first)."""
    n_tech = ds.A.shape[0] - ds._cost_A.shape[0]
    # sanity: the remaining rows are the cost pieces combined with t<=1
    CA, Cb = ds.budget_rows(1.0)
    sc = ds.b[n_tech:] / Cb
    assert np.allclose(ds.A[n_tech:], CA * sc[:, None]) and np.allclose(sc, sc[0]), "cost rows not where expected"
    return n_tech

# ---- distance correlation for vector-valued variables ------------------------
def _dc(X):
    X = np.atleast_2d(X.T).T if X.ndim == 1 else X
    D = np.sqrt(((X[:, None, :] - X[None, :, :])**2).sum(-1))
    return D - D.mean(0, keepdims=True) - D.mean(1, keepdims=True) + D.mean()

def dcor(A, B):
    """A, B already double-centred."""
    v = (A*B).mean(); va = (A*A).mean(); vb = (B*B).mean()
    return float(np.sqrt(max(v, 0) / np.sqrt(va*vb))) if va > 0 and vb > 0 else 0.0

def _uc(X):
    """U-centred distance matrix (Székely & Rizzo 2014)."""
    X = np.atleast_2d(X.T).T if X.ndim == 1 else X
    D = np.sqrt(((X[:, None, :] - X[None, :, :])**2).sum(-1))
    n = len(D)
    r = D.sum(1, keepdims=True); c = D.sum(0, keepdims=True); t = D.sum()
    U = D - r/(n-2) - c/(n-2) + t/((n-1)*(n-2))
    np.fill_diagonal(U, 0.0)
    return U

def uinner(A, B):
    n = len(A); return (A*B).sum() / (n*(n-3))

def pdcor(Ux, Uy, Uz):
    """partial distance correlation R*(x,y|z); also returns bias-corrected R*(x,y)."""
    def R(U, V):
        d = np.sqrt(uinner(U,U)*uinner(V,V)); return uinner(U,V)/d if d > 0 else 0.0
    rxy, rxz, ryz = R(Ux,Uy), R(Ux,Uz), R(Uy,Uz)
    den = np.sqrt(max(1-rxz**2, 1e-12)*max(1-ryz**2, 1e-12))
    return (rxy - rxz*ryz)/den, rxy
