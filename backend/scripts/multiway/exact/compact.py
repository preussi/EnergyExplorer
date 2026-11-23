"""Collect every exact per-set number (no facet lists) into one small JSON for the page/README."""
import os; OUT=os.environ.get("MFD_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)),"out/"))
import json, os
SC = OUT
AX = ["nuclear", "photovoltaics", "wind_offshore", "wind_onshore", "electrolysis", "DAC", "battery", "ccs_lump", "biomass"]
summ = json.load(open(SC + "exact_summary.json"))
out = {"axes": AX, "n_vertices": 346174, "n_facets_9d": 207, "sets": []}
for k in range(2, 9):
    f = SC + (f"exact_{k}_light.json" if os.path.exists(SC + f"exact_{k}_light.json") else f"exact_{k}.json")
    d = json.load(open(f))
    mob = {r["set"]: r.get("mobius") for r in summ["sets"].get(str(k), [])}
    for s, r in d.items():
        e = {"set": s.split(","), "k": k, "boxiness": r.get("boxiness"), "vol": r.get("vol"), "excess": r.get("excess"),
             "n_facets": r.get("n_facets"), "n_full": r.get("n_full_support_facets"),
             "support_hist": r.get("support_hist"), "mobius": mob.get(s)}
        dp = r.get("depth")
        if dp and dp.get("depth_max") == dp.get("depth_max"):  # not NaN
            e.update({"depth_max": dp["depth_max"], "depth_mean": dp["depth_mean"], "diag_max": dp["diag_max"]})
        if r.get("full_support_facets"):
            e["example_facets"] = r["full_support_facets"][:3]
        out["sets"].append(e)
json.dump(out, open(SC + "exact_v13.json", "w"))
print(len(out["sets"]), "sets;", os.path.getsize(SC + "exact_v13.json") // 1000, "kB")
