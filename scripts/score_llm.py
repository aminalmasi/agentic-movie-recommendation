"""Score the LLM's rating predictions against friend-mean, on the same targets.

Paired by construction: every target scored here was also scored by
friend-mean, so the comparison is on identical users, identical test films and
identical labels.
"""
from __future__ import annotations
import glob, json, math, os, statistics as st, sys

def auc(pairs):
    pos=[p for p,y in pairs if y]; neg=[p for p,y in pairs if not y]
    if not pos or not neg: return None
    return sum((a>b)+0.5*(a==b) for a in pos for b in neg)/(len(pos)*len(neg))

def patk(pairs,k):
    top=sorted(pairs,key=lambda x:-x[0])[:k]
    return sum(1 for _,y in top if y)/len(top) if top else None

fm = {r["user"]: r for r in json.load(open("data/best_model.json"))["rows"]}
rows=[]
for pred_f in sorted(glob.glob("data/llm/*.pred.txt")):
    u = os.path.basename(pred_f).replace(".pred.txt","")
    meta_f = f"data/llm/{u}.meta.json"
    if not os.path.exists(meta_f): continue
    m = json.load(open(meta_f))
    # map predicted title -> value, then back to slug via the meta titles
    by_title = {}
    for line in open(pred_f):
        line=line.strip()
        if not line or "|" not in line: continue
        v,t = line.split("|",1)
        try: by_title[t.strip().lower()] = float(v.strip())
        except ValueError: continue
    pairs, matched = [], 0
    for slug in m["test"]:
        t = m["titles"][slug].strip().lower()
        if t in by_title:
            matched += 1
            pairs.append((by_title[t], bool(m["label"][slug])))
    if len(pairs) < 8 or len(set(y for _,y in pairs)) < 2: continue
    # RMSE against the true ratings, for reference only
    err=[(by_title[m["titles"][s].strip().lower()]-m["actual"][s])**2
         for s in m["test"] if m["titles"][s].strip().lower() in by_title]
    rows.append({"user":u,"n":len(pairs),"matched":matched,
                 "auc_llm":auc(pairs),"p5_llm":patk(pairs,5),
                 "rmse_llm":math.sqrt(sum(err)/len(err)) if err else None,
                 "base":sum(1 for _,y in pairs if y)/len(pairs),
                 "auc_fm":fm.get(u,{}).get("auc_friend-mean"),
                 "p5_fm":fm.get(u,{}).get("p5_friend-mean")})

print(f"{len(rows)} targets scored\n")
print(f"{'user':18s} {'n':>3s} {'base':>5s} {'AUC llm':>8s} {'AUC friend':>11s} "
      f"{'P@5 llm':>8s} {'P@5 fr':>7s} {'RMSE llm':>9s}")
print("-"*78)
for r in sorted(rows,key=lambda r:-(r["auc_llm"] or 0)):
    fmv = f"{r['auc_fm']:.3f}" if r["auc_fm"] is not None else "  n/a"
    p5f = f"{r['p5_fm']:.0%}" if r["p5_fm"] is not None else " n/a"
    print(f"{r['user'][:18]:18s} {r['n']:>3d} {r['base']:>5.0%} {r['auc_llm']:>8.3f} "
          f"{fmv:>11s} {r['p5_llm']:>8.0%} {p5f:>7s} {r['rmse_llm']:>9.3f}")

both=[r for r in rows if r["auc_fm"] is not None]
print(f"\n{'':18s} {'median AUC':>11s} {'median P@5':>11s}")
print(f"  {'LLM':16s} {st.median(r['auc_llm'] for r in rows):>11.3f} "
      f"{st.median(r['p5_llm'] for r in rows):>11.0%}")
if both:
    print(f"  {'friend-mean':16s} {st.median(r['auc_fm'] for r in both):>11.3f} "
          f"{st.median(r['p5_fm'] for r in both if r['p5_fm'] is not None):>11.0%}")
    w=sum(1 for r in both if r["auc_llm"]>r["auc_fm"])
    from math import comb
    n=sum(1 for r in both if r["auc_llm"]!=r["auc_fm"])
    p=min(1.0, sum(comb(n,k) for k in range(0,min(w,n-w)+1))/2**n*2) if n else 1.0
    print(f"\n  paired on {len(both)} targets: LLM beats friend-mean on {w} "
          f"({w/len(both):.0%}), sign test p = {p:.3f}")
    print(f"  LLM median RMSE {st.median(r['rmse_llm'] for r in rows if r['rmse_llm']):.3f}")
json.dump({"rows":rows}, open("data/llm_eval.json","w"), indent=1)
