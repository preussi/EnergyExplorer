"""Summarise the exact sweep: boxiness per set, Möbius (Harsanyi) interaction of
f(S) = -log boxiness(S) over the subset lattice (zero for sets straddling independent
blocks), cylinder excess where computed, facet structure at k=7,8."""
import os; OUT=os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)),"out/"))
import json, math, itertools, os
SC=OUT
AX=["nuclear","photovoltaics","wind_offshore","wind_onshore","electrolysis","DAC","battery","ccs_lump","biomass"]
SH={"nuclear":"nuc","photovoltaics":"PV","wind_offshore":"wOff","wind_onshore":"wOn","electrolysis":"ely","DAC":"DAC","battery":"bat","ccs_lump":"CCS","biomass":"bio"}
def short(s): return "+".join(SH[a] for a in s.split(","))
data={}
for k in range(2,9):
    f=SC+(f"exact_{k}_light.json" if os.path.exists(SC+f"exact_{k}_light.json") else f"exact_{k}.json")
    if os.path.exists(f): data[k]=json.load(open(f))
    for r in data.get(k,{}).values(): r.pop("facets",None); r.pop("H",None)
kmax=max(k for k in data if "boxiness" in next(iter(data[k].values())))
f={}  # f(S) for S as frozenset of axis names
for k in range(2,kmax+1):
    for s,r in data[k].items(): f[frozenset(s.split(","))]=-math.log(r["boxiness"])
m={}
for S in f:
    tot=0.0
    for t in range(2,len(S)+1):
        for T in itertools.combinations(sorted(S),t):
            T=frozenset(T); tot+=(-1)**(len(S)-len(T))*f[T]
    m[S]=tot
out={"kmax_volume":kmax,"sets":{}}
for k in range(2,kmax+1):
    rows=[]
    for s,r in data[k].items():
        S=frozenset(s.split(",")); rows.append({"set":s,"boxiness":round(r["boxiness"],4),"f":round(f[S],4),"mobius":round(m[S],4),"excess":round(r["excess"],4) if "excess" in r else None,"full_support_facets":r.get("n_full_support_facets"),"n_facets":r.get("n_facets"),"depth_max":round(r["depth"]["depth_max"],4) if "depth" in r else None,"depth_mean":round(r["depth"]["depth_mean"],4) if "depth" in r else None,"diag_max":round(r["depth"]["diag_max"],4) if "depth" in r else None})
    rank=lambda r: r["excess"] if r["excess"] is not None else (r["depth_max"] if r.get("depth_max") is not None else 1-r["boxiness"])
    rows.sort(key=lambda r:-rank(r)); out["sets"][k]=rows
    vals=[rank(r) for r in rows]; print(f"\nk={k}: {len(rows)} sets · ranked by {'cylinder excess' if rows[0]['excess'] is not None else ('cut depth' if rows[0].get('depth_max') is not None else '1-boxiness')} · median {sorted(vals)[len(vals)//2]:.3f} · max {vals[0]:.3f} · boxiness min {min(r['boxiness'] for r in rows):.3f} median {sorted(r['boxiness'] for r in rows)[len(rows)//2]:.3f}")
    for r in rows[:6]: print(f"   {short(r['set']):28s} boxiness {r['boxiness']:.3f}  Möbius {r['mobius']:+.3f}" + (f"  cyl-excess {r['excess']:.3f}" if r['excess'] is not None else "") + (f"  k-way facets {r['full_support_facets']}/{r['n_facets']}" if r.get('n_facets') else "") + (f"  depth max {r['depth_max']:.3f} mean {r['depth_mean']:.3f}" if r.get('depth_max') is not None else ""))
    if k>=3: print("   most negative:", ", ".join(f"{short(r['set'])} {r['mobius']:+.3f}" for r in rows[-3:]))
for k in (5,6,7,8):
    if k in data and k>kmax or k in (7,8) and k in data:
        rows=sorted([{**r,"set":sk} for sk,r in data[k].items()],key=lambda r:-r["n_full_support_facets"])
        print(f"\nk={k}: facets per projection {min(r['n_facets'] for r in rows)}–{max(r['n_facets'] for r in rows)}, full-support {min(r['n_full_support_facets'] for r in rows)}–{max(r['n_full_support_facets'] for r in rows)}")
        for r in rows[:5]: print(f"   {short(r['set']):40s} facets {r['n_facets']:5d} full-support {r['n_full_support_facets']:3d}  {'(k-way depth '+str(r['depth'])+')' if 'depth' in r else ''}")
        out["sets"][k]=[{"set":r["set"],"n_facets":r["n_facets"],"full_support_facets":r["n_full_support_facets"],"support_hist":r["support_hist"],"depth":r.get("depth")} for r in rows]
json.dump(out,open(SC+"exact_summary.json","w"),indent=1)
