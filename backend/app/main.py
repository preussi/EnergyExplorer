"""FastAPI app: serves metadata, projections and raw sample values."""
from __future__ import annotations

import io
from contextlib import asynccontextmanager

import numpy as np
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import sessions
from .data import (
    COST_AXIS,
    DATA_DIR,
    MAX_AXES,
    SPACES,
    WARN_AXES,
    Dataset,
    friendly_name,
    get_dataset,
    list_polytopes,
    validate_polytope,
)
from .generate import dependence as run_dependence
from .generate import extremes as run_extremes
from .generate import flexibility as run_flexibility
from .generate import projected_marginals as run_marginals
from .generate import generate as run_generate
from .generate import price as run_price
from .generate import geometric_coupling as run_geometric
from .generate import one_budget_baseline, pair_prices as run_pair_prices
from .generate import shadow as run_shadow
from .generate import outline as run_outline
from .generate import density_grid as run_density_grid
from .generate import pair_density as run_pair_density
from .generate import design_at as run_design_at
from .generate import conditional_facet as run_conditional
from .generate import range_at as run_range_at
from .generate import third_levers as run_third_levers
from .generate import triples as run_triples
from .generate import shadow_pairs as run_shadow_pairs
from .staircase import staircase as run_staircase
from .projections import METHODS, project

app = FastAPI(title="Energy Explorer API", version="0.1.0")

# Allow the Vite dev server (and others) during development. In the Docker
# setup nginx proxies /api to the backend, so requests are same-origin there.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"status": "ok", "sessions": sessions.stats()}


# ---- per-request dataset resolution (multi-tenancy) ----
# Every endpoint reads *the dataset named by this request*, never module state:
# that is what lets two users hold two different polytopes at the same time. The
# id rides along as the `X-Dataset-Id` header (set once in the frontend's fetch
# wrapper) or as `?ds=` so a URL can be shared and curl/`/docs` stay usable.
# Id-less requests get the shipped default, which keeps the API explorable.
def current_id(
    ds: str | None = Query(None, alias="ds", description="dataset session id"),
    x_dataset_id: str | None = Header(None, alias="X-Dataset-Id"),
) -> str | None:
    return ds or x_dataset_id or None


def current_dataset(sid: str | None = Depends(current_id)) -> Dataset:
    if not sid:
        return get_dataset()
    try:
        return sessions.get(sid)
    except sessions.UnknownSession:
        # 404 is the signal the frontend uses to fall back to the landing page
        raise HTTPException(status_code=404,
                            detail=f"unknown or expired dataset session {sid!r}")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    sessions.SESSION_DIR.mkdir(parents=True, exist_ok=True)
    sessions.sweep()          # drop recipes past SESSION_TTL_DAYS
    yield


app.router.lifespan_context = _lifespan


def _meta_dict(ds, sid: str | None = None) -> dict:
    return {
        "axes": ds.axes,
        # physical unit per axis, aligned with `axes` (GW / GWh / ktCO2eq per hour)
        "units": getattr(ds, "units", [""] * len(ds.axes)),
        # axes that lump several technologies together → their members
        "axis_members": getattr(ds, "axis_members", {}),
        "methods": list(METHODS),
        "spaces": list(SPACES),
        "n_samples": ds.n_samples,
        "optimum": {
            "u_star": ds.u_star.tolist(),   # the cost optimum, technologies only
            "epsilon": ds.epsilon,
            "norm": ds.optimum_norm.tolist(),
            "c_star": ds.c_star,
            "cost_unit": getattr(ds, "cost_unit", ""),
        },
        # Cost is a derived readout, not an axis: `available` says whether the
        # polytope carried the epigraph rows we price from. `epsilon` is the full
        # width of the band a budget can be set inside.
        "cost": {
            "available": bool(getattr(ds, "has_cost", False)),
            "c_star": ds.c_star,
            "epsilon": ds.epsilon,
            "unit": getattr(ds, "cost_unit", ""),
        },
        "diagnostics": ds.diagnostics,
        # `id` is what the frontend persists (URL + localStorage) to come back to
        # this exact dataset after a refresh; absent for the shipped default.
        "dataset": {"name": ds.name, "is_default": sid is None, "id": sid},
    }


@app.get("/api/meta")
def meta(ds: Dataset = Depends(current_dataset), sid: str | None = Depends(current_id)):
    return _meta_dict(ds, sid)


def _load_npz_upload(file: UploadFile, kind: str, raw: bytes | None = None):
    """Read an uploaded .npz into memory, or raise a 400 with a clear message."""
    if not file.filename or not file.filename.lower().endswith(".npz"):
        raise HTTPException(status_code=400, detail=f"{kind} file must be a .npz")
    try:
        return np.load(io.BytesIO(raw if raw is not None else file.file.read()),
                       allow_pickle=True)
    except Exception as e:  # noqa: BLE001 — surface any npz read failure to the user
        raise HTTPException(status_code=400, detail=f"could not read {kind} .npz: {e}")


# Bounds on the user-requested sample count (mirrored on the landing-page UI).
N_MIN, N_MAX = 1000, 100000


def _require_n(n: int) -> int:
    """Reject an out-of-range sample count (422) rather than silently clamping it —
    a caller asking for 200k should learn it didn't get 200k."""
    if not (N_MIN <= int(n) <= N_MAX):
        raise HTTPException(status_code=422,
                            detail=f"n_samples must be between {N_MIN} and {N_MAX}")
    return int(n)


def _warm(ds: Dataset, sid: str) -> dict:
    """Eagerly precompute the heavy views (dependence, facet shadows, extremes,
    base flexibility) into this dataset's own caches, so every view opens
    instantly. Returns the meta payload carrying the session id."""
    run_dependence(ds, "chrrt")
    run_shadow_pairs(ds)       # also fills the per-pair shadow cache
    run_pair_prices(ds)        # the matrix's price metric (None without cost data)
    run_extremes(ds, "chrrt")
    run_flexibility(ds, [])
    return _meta_dict(ds, sid)


@app.get("/api/datasets")
def datasets():
    """Preloaded polytopes available to build from (landing-page picker), plus the
    axis limits so the page can warn about a slow build before it starts rather
    than after."""
    return {"datasets": list_polytopes(), "max_axes": MAX_AXES, "warn_axes": WARN_AXES}


class BuildPreloadedRequest(BaseModel):
    dataset_id: str
    n_samples: int = 20000


@app.post("/api/build/preloaded")
def build_preloaded(req: BuildPreloadedRequest):
    """Build the active dataset from a preloaded polytope: generate `n_samples`
    hit-and-run samples over it, then precompute every view."""
    n = _require_n(req.n_samples)
    stem = req.dataset_id
    path = DATA_DIR / f"{stem}.npz"
    if "/" in stem or ".." in stem or not path.exists():
        raise HTTPException(status_code=404, detail=f"unknown dataset {stem!r}")
    # Same guards as the upload path: a corrupt or off-schema shipped .npz should
    # reach the landing page as a readable 422, not an opaque 500 from np.load.
    try:
        poly = np.load(path, allow_pickle=True)
    except Exception as e:  # noqa: BLE001 — surface any npz read failure to the user
        raise HTTPException(status_code=422, detail=f"could not read dataset {stem!r}: {e}")
    problems = validate_polytope(poly)
    if problems:
        raise HTTPException(status_code=422, detail={"errors": problems})
    try:
        sid, ds = sessions.create(poly, source="preloaded", stem=stem,
                                  n_samples=n, name=friendly_name(stem))
    except Exception as e:  # noqa: BLE001 — construction failures → 422 with context
        raise HTTPException(status_code=422, detail=f"failed to build dataset: {e}")
    return _warm(ds, sid)


@app.post("/api/build/upload")
def build_upload(polytope: UploadFile = File(...), n_samples: int = Form(20000)):
    """Build a dataset from an uploaded polytope .npz (technologies + cost, same
    schema as the shipped polytope), generating `n_samples` samples."""
    n = _require_n(n_samples)
    raw = polytope.file.read() if polytope.file else b""
    poly = _load_npz_upload(polytope, "polytope", raw)
    problems = validate_polytope(poly)
    if problems:
        raise HTTPException(status_code=422, detail={"errors": problems})
    try:
        # the uploaded polytope exists nowhere else — store it so the session can
        # be rebuilt after a restart
        sid, ds = sessions.create(poly, source="upload", poly_bytes=raw, n_samples=n,
                                  name=polytope.filename or "uploaded polytope")
    except Exception as e:  # noqa: BLE001 — construction failures → 422 with context
        raise HTTPException(status_code=422, detail=f"failed to build dataset: {e}")
    return _warm(ds, sid)


def _display_subset(n: int, sample: int | None) -> np.ndarray:
    """Row ids to serve for a `sample=N` display request: seeded and sorted, so
    every endpoint honouring `sample` returns the *same* designs — the frontend
    pairs projected points with their raw values positionally."""
    if sample is None or sample >= n:
        return np.arange(n)
    rng = np.random.default_rng(42)
    return np.sort(rng.choice(n, size=int(sample), replace=False))


@app.get("/api/projection")
def projection(
    method: str = Query("pca"),
    sampler: str = Query("chrrt"),
    dims: int = Query(2, ge=2, le=3),
    sample: int | None = Query(None, description="optionally downsample to N points"),
    ds: Dataset = Depends(current_dataset),
):
    try:
        pts, ev, cached, opt, comp = project(ds, method, sampler, dims)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        # 425 Too Early: the expensive projection hasn't been built yet.
        raise HTTPException(status_code=425, detail=str(e))

    index = _display_subset(pts.shape[0], sample)
    if len(index) < pts.shape[0]:
        pts = pts[index]

    return {
        "method": method,
        "sampler": sampler,
        "dims": dims,
        "points": pts.astype(float).tolist(),
        "index": index.astype(int).tolist(),
        "optimum": opt.astype(float).tolist() if opt is not None else None,
        "explained_variance": ev,
        # PCA loadings: per-component weights over the technology axes, so the UI
        # can name what each axis represents. None for t-SNE/UMAP.
        "components": comp.astype(float).tolist() if comp is not None else None,
        "feature_names": [ds.axes[i] for i in ds.tech_idx],
        "cached": cached,
    }


@app.get("/api/color")
def color(
    sampler: str = Query("chrrt"),
    field: str = Query("nuclear", description="technology axis name"),
    space: str = Query("phys"),
    ds: Dataset = Depends(current_dataset),
):
    """Per-sample scalar used to color the scatter, aligned to sample row order.

    `net_present_cost` is accepted even though it is not an axis: it is the
    cheapest realization of each design, evaluated from the epigraph rows."""
    if field == COST_AXIS:
        if not getattr(ds, "has_cost", False):
            raise HTTPException(status_code=400,
                                detail="this polytope carries no cost information")
        vals = ds.sample_cost(space if space in ("norm", "phys") else "phys")
        return {
            "field": field,
            "values": vals.astype(float).tolist(),
            "min": float(vals.min()), "max": float(vals.max()),
            "categorical": False,
        }
    if field not in ds.axes:
        raise HTTPException(status_code=400, detail=f"unknown field {field!r}")
    try:
        data = ds.get_samples(sampler, space)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))
    vals = data[:, ds.axes.index(field)]
    return {
        "field": field,
        "values": vals.astype(float).tolist(),
        "min": float(vals.min()),
        "max": float(vals.max()),
        "categorical": False,
    }


@app.get("/api/samples")
def samples(
    sampler: str = Query("chrrt"),
    space: str = Query("phys"),
    fields: str = Query(..., description="comma-separated axis names"),
    sample: int | None = Query(None, description="optionally downsample to N rows"),
    ds: Dataset = Depends(current_dataset),
):
    """Raw per-design values. Pass `sample=N` (same N as `/api/projection`) to get
    the identical seeded subset — the cloud can be 100k designs and serializing all
    of them as JSON is tens of MB the UI never draws."""
    try:
        data = ds.get_samples(sampler, space)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))

    names = [f.strip() for f in fields.split(",") if f.strip()]
    try:
        cols = [ds.axes.index(n) for n in names]
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"unknown field: {e}")

    index = _display_subset(data.shape[0], sample)
    out = {
        "fields": names,
        "values": data[np.ix_(index, cols)].astype(float).tolist(),
        "index": index.astype(int).tolist(),
    }
    # Cost rides along rather than being a field: it is not an axis, but the
    # frontend needs it per displayed row (hover readout, budget filter) and it
    # costs one matmul that has already been done at build time.
    if getattr(ds, "has_cost", False):
        out["cost"] = ds.sample_cost("phys")[index].astype(float).tolist()
        out["cost_premium"] = ds.sample_cost("norm")[index].astype(float).tolist()
    return out


@app.get("/api/extremes")
def extremes(sampler: str = Query("chrrt"), ds: Dataset = Depends(current_dataset)):
    """MGA extreme designs: per technology, its min and max over the polytope
    (LP vertices), as physical values + base-PCA coordinates."""
    return {"sampler": sampler, "extremes": run_extremes(ds, sampler)}


class Constraint(BaseModel):
    axis: str
    min: float | None = None
    max: float | None = None


# `budget` is a cost CEILING on the same 0..1 band the epigraph uses: 1.0 (or
# null) is the dataset's own epsilon, 0.3 means "within +30% of the epsilon band"
# — i.e. +3% of optimal when epsilon = 0.1. It is a constraint like a brush, so
# it belongs on every request that solves over the body. A cost FLOOR is not
# expressible (non-convex) and is deliberately absent.
Budget = float | None


class GenerateRequest(BaseModel):
    sampler: str = "chrrt"
    n: int = 2000
    seed: int = 42
    constraints: list[Constraint] = []
    budget: Budget = None


class ShadowRequest(BaseModel):
    x: str
    y: str
    constraints: list[Constraint] = []
    budget: Budget = None


class FlexibilityRequest(BaseModel):
    constraints: list[Constraint] = []
    budget: Budget = None


class MarginalsRequest(BaseModel):
    # the axes currently SHOWN — the projection is taken onto exactly these
    axes: list[str]
    n: int = 1500
    budget: Budget = None


@app.get("/api/dependence")
def dependence(sampler: str = Query("chrrt"), ds: Dataset = Depends(current_dataset)):
    """Pairwise dependence between the axes: Pearson (signed), distance correlation
    and mutual information from the cloud, plus `geom` (exact facets), `price`
    (exact LPs) and the one-shared-budget `baseline` the legend marks."""
    out = dict(run_dependence(ds, sampler))
    # A fourth matrix, computed from the exact facets rather than the cloud (see
    # generate.geometric_coupling). It rides along here so the matrix's metric
    # toggle can offer it without a second request — and because it is free: the
    # shadows it reads were computed at build time.
    try:
        out["geom"] = run_geometric(ds)
    except Exception:                       # never let a facet failure blank the matrix
        out["geom"] = None
    # A fifth, in money rather than in area or in the cloud: what scaling levers
    # up costs, alone and two at a time (generate.pair_prices; null without cost
    # data). And the legend's reference mark: what a body with nothing to find —
    # one shared budget — would read in every cell.
    try:
        out["price"] = run_pair_prices(ds)
    except Exception:
        out["price"] = None
    try:
        out["baseline"] = one_budget_baseline(len(ds.axes))
    except Exception:
        out["baseline"] = None
    return out


@app.get("/api/shadow_pairs")
def shadow_pairs(ds: Dataset = Depends(current_dataset)):
    """All axis pairs ranked by shadow interestingness (ascending boxiness)."""
    return {"pairs": run_shadow_pairs(ds)}


@app.post("/api/shadow")
def shadow(req: ShadowRequest, ds: Dataset = Depends(current_dataset)):
    """Exact 2-D shadow polygon of the (optionally constrained) polytope."""
    try:
        return run_shadow(ds, req.x, req.y, [c.model_dump() for c in req.constraints],
                          budget=req.budget)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


class ThirdLeversRequest(BaseModel):
    x: str
    y: str


class ConditionalRequest(BaseModel):
    x: str
    y: str
    z: str
    constraints: list[Constraint] = []
    budget: Budget = None


@app.post("/api/third_levers")
def third_levers(req: ThirdLeversRequest, ds: Dataset = Depends(current_dataset)):
    """How every other axis reshapes one pair's facet when held high or low —
    `joint` is the share of combinations it removes that neither axis's own range
    accounts for. See the block comment in generate.py."""
    try:
        return {"x": req.x, "y": req.y, "levers": run_third_levers(ds, req.x, req.y)}
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/conditional")
def conditional(req: ConditionalRequest, ds: Dataset = Depends(current_dataset)):
    """Nested contours of a third lever over a pair's facet (exact LP shadows)."""
    try:
        return run_conditional(ds, req.x, req.y, req.z,
                               constraints=[c.model_dump() for c in req.constraints],
                               budget=req.budget)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


class RangeAtRequest(BaseModel):
    x: str
    y: str
    z: str
    px: float
    py: float
    constraints: list[Constraint] = []
    budget: Budget = None


@app.post("/api/range_at")
def range_at(req: RangeAtRequest, ds: Dataset = Depends(current_dataset)):
    """Exact [min, max] of a third lever at one point of a facet (two LPs)."""
    try:
        return run_range_at(ds, req.x, req.y, req.z, req.px, req.py,
                            [c.model_dump() for c in req.constraints], budget=req.budget)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/triples")
def triples(ds: Dataset = Depends(current_dataset)):
    """Triples with structure no pair shows, strongest first. Time-bounded and
    lazy: it is the cubic term, so it is NOT part of the build warm-up — the tool
    opens without it and the list fills in when this returns."""
    return run_triples(ds)


@app.get("/api/staircase")
def staircase(ds: Dataset = Depends(current_dataset)):
    """The coupling staircase: the tightest combination of every size, grown one
    lever at a time (see staircase.py). The first call starts the sweep in a
    background thread and every call returns a snapshot — `status` is running
    until it is done, and `steps` grows meanwhile, so the matrix polls and draws
    each bracket as it lands. About a minute on v13; never part of the build."""
    return run_staircase(ds)


class DensityRequest(BaseModel):
    # EITHER a frame over the normalized axes (the Map)...
    w1: list[float] | None = None
    w2: list[float] | None = None
    # ...OR two axis names (a facet; physical units, pristine one cached)
    x: str | None = None
    y: str | None = None
    constraints: list[Constraint] = []
    budget: Budget = None


@app.post("/api/density")
def density(req: DensityRequest, ds: Dataset = Depends(current_dataset)):
    """Density of designs under a 2-D projection, on a 64x64 grid, estimated from
    hit-and-run CHORDS inside the body being asked about (constraints + budget).
    See generate.density_grid for why this beats binning sampled points."""
    cons = [c.model_dump() for c in req.constraints]
    try:
        if req.x and req.y:
            return run_pair_density(ds, req.x, req.y, cons, budget=req.budget)
        if req.w1 is None or req.w2 is None:
            raise HTTPException(status_code=422, detail="give either w1+w2 or x+y")
        return run_density_grid(ds, req.w1, req.w2, cons, budget=req.budget)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


class DesignAtRequest(BaseModel):
    w1: list[float]
    w2: list[float]
    p: list[float]
    constraints: list[Constraint] = []
    budget: Budget = None


@app.post("/api/design_at")
def design_at(req: DesignAtRequest, ds: Dataset = Depends(current_dataset)):
    """The cheapest design landing exactly on a Map position (or a central one,
    without cost data), under the current constraints + budget."""
    try:
        return run_design_at(ds, req.w1, req.w2, req.p,
                             [c.model_dump() for c in req.constraints], budget=req.budget)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


class OutlineRequest(BaseModel):
    # the two rows of the projection, over the normalized axes (PCA loadings or
    # star anchors) — the Map's frame is a request parameter, never server state
    w1: list[float]
    w2: list[float]
    constraints: list[Constraint] = []
    budget: Budget = None
    # extra cost ceilings to contour on the unconstrained body
    levels: list[float] = []


@app.post("/api/outline")
def outline(req: OutlineRequest, ds: Dataset = Depends(current_dataset)):
    """Exact outline of the (optionally constrained) body under a linear 2-D
    projection, plus nested cost contours — what turns the Map's point cloud into
    something with an edge. Coordinates are w.x over NORMALIZED x; a centred
    projection (PCA) adds its own offset on the client."""
    if len(req.levels) > 8:
        raise HTTPException(status_code=422, detail="at most 8 contour levels")
    try:
        return run_outline(ds, req.w1, req.w2, [c.model_dump() for c in req.constraints],
                           budget=req.budget, levels=req.levels)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/flexibility")
def flexibility(req: FlexibilityRequest, ds: Dataset = Depends(current_dataset)):
    """Exact remaining [min, max] per axis under the given constraints, plus what
    the constraints COST — the cheapest design that still satisfies them.

    Both come from LPs on the same body, so they are always in step; putting the
    price here rather than on its own endpoint also means the rail gets it on the
    round-trip it was already making."""
    cons = [c.model_dump() for c in req.constraints]
    # Copy before adding `price`: the pristine call returns `ds.cache["flex_base"]`
    # BY IDENTITY, so writing into it would poison the cache entry — every later
    # pristine request would find a `price` already there (and two concurrent ones
    # would write the same dict from different threads).
    out = {**run_flexibility(ds, cons, budget=req.budget),
           "price": run_price(ds, cons, budget=req.budget)}
    return out


@app.post("/api/marginals")
def marginals(req: MarginalsRequest, ds: Dataset = Depends(current_dataset)):
    """Uniform sample of the PROJECTION of the near-optimal body onto the shown
    axes, in physical units — the distribution the Profiles violins draw.

    Reading the full-space cloud along an axis (worldview A) weights each
    combination of the shown axes by how many ways the hidden axes can realize
    it, so hiding an axis leaves every violin identical. This endpoint answers
    the other question (worldview B): over the reachable COMBINATIONS of the
    axes you kept, each counted once. With every axis shown the two coincide and
    the base cloud is returned unchanged."""
    if not req.axes:
        raise HTTPException(status_code=422, detail="axes must be non-empty")
    unknown = [a for a in req.axes if a not in ds.axes]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unknown axes: {unknown}")
    n = max(200, min(int(req.n), 4000))
    return run_marginals(ds, req.axes, n=n, budget=req.budget)


@app.post("/api/generate")
def generate(req: GenerateRequest, ds: Dataset = Depends(current_dataset)):
    """Add the user's constraints to the polytope and re-sample fresh candidate
    designs from the constrained near-optimal region (projected into PCA space)."""
    cons = [c.model_dump() for c in req.constraints]
    return run_generate(ds, req.sampler, req.n, cons, seed=req.seed,
                        budget=req.budget)


@app.get("/api/clusters")
def clusters(
    method: str = Query("pca"),
    sampler: str = Query("chrrt"),
    dims: int = Query(2, ge=2, le=3),
    k: int = Query(6, ge=2, le=12),
    ds: Dataset = Depends(current_dataset),
):
    """K-means clusters of the projected designs, each characterized by the
    technologies that most distinguish it from the overall mean. Returns centroid
    positions in projection space (so the UI can label them on the scatter)."""
    from sklearn.cluster import KMeans

    try:
        pts, _, _, _, _ = project(ds, method, sampler, dims)
    except KeyError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=425, detail=str(e))

    km = KMeans(n_clusters=k, random_state=42, n_init=5).fit(pts)
    labels = km.labels_
    centroids = km.cluster_centers_

    tech = ds.get_samples(sampler, "phys")[:, ds.tech_idx]
    tech_names = [ds.axes[i] for i in ds.tech_idx]
    gmean = tech.mean(0)
    gstd = tech.std(0) + 1e-9

    out = []
    for c in range(k):
        m = labels == c
        cmean = tech[m].mean(0)
        z = (cmean - gmean) / gstd
        order = np.argsort(-np.abs(z))[:3]
        out.append({
            "x": float(centroids[c, 0]),
            "y": float(centroids[c, 1]),
            "count": int(m.sum()),
            "top": [
                {"name": tech_names[i], "z": float(z[i]), "value": float(cmean[i])}
                for i in order
            ],
        })
    return {"method": method, "sampler": sampler, "k": k, "clusters": out}
