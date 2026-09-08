"""LAST STAGE: which neighbour model is best, under the user's own definition of "liked".

LABEL (the user's, not a convention):
    liked = rating >= 4.0  OR  (rating == 3.5 AND hearted)
Hearts come from the target's RSS feed, which covers exactly the recent films
that form the test set -- so this costs no fetching.

MODELS COMPARED. All are neighbour models over the target's friends; they differ
in how a neighbour's opinion is weighted and which neighbours are allowed to
speak. The point is to find out whether the elaborate version earns its
complexity over the naive one.

  friend-mean       plain mean of friends' ratings. No weighting, no centering.
  cf-corr           mean-centred, weighted by each friend's correlation with the
                    target, fitted on training films only. Mirrors (r<0) vote
                    with the sign flipped.
  cf-positive       same, but mirrors excluded -- does keeping them help?
  cf-top5           same as cf-corr, restricted to the 5 strongest |r| friends.
  cf-zscore         mean-centred AND scale-normalised per neighbour, so a friend
                    who rates everything 4-5 does not dominate one who uses the
                    full range.

METRIC. AUC and precision@k, never RMSE: the task is ranking a watchlist, and a
constant predictor scores well on RMSE while being unable to rank at all
(measured: user-mean AUC is exactly 0.500 on all 165 targets).
"""
from __future__ import annotations
import argparse, json, logging, math, os, statistics as st, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lbfetch import paths
from lbfetch.fetch import Fetcher
from lbfetch.parse import parse_films_page, parse_diary_rss

log = logging.getLogger("best")


def pearson(xs, ys):
    n = len(xs)
    if n < 2: return None
    mx, my = sum(xs)/n, sum(ys)/n
    num = sum((a-mx)*(b-my) for a, b in zip(xs, ys))
    dx = math.sqrt(sum((a-mx)**2 for a in xs)); dy = math.sqrt(sum((b-my)**2 for b in ys))
    return num/(dx*dy) if dx and dy else None


def auc(pairs):
    pos = [p for p, y in pairs if y]; neg = [p for p, y in pairs if not y]
    if not pos or not neg: return None
    return sum((a > b) + 0.5*(a == b) for a in pos for b in neg)/(len(pos)*len(neg))


def patk(pairs, k):
    top = sorted(pairs, key=lambda x: -x[0])[:k]
    return sum(1 for _, y in top if y)/len(top) if top else None


def history(f, u, max_pages=12):
    h = {}
    e = f.get(paths.user_rss(u))
    if e.ok:
        for d in parse_diary_rss(e.body, u).entries:
            if d.rating is not None and d.slug: h[d.slug] = d.rating
    for pg in range(1, max_pages+1):
        e = f.get(paths.user_films(u, pg))
        if not e.ok: break
        b = parse_films_page(e.body)
        if not b: break
        for x in b:
            if x.rating is not None: h.setdefault(x.slug, x.rating)
    return h


MODELS = ["friend-mean", "cf-corr", "cf-positive", "cf-top5", "cf-zscore"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cohorts", nargs="+",
                    default=["data/cohort_final.json", "data/random100.json"])
    ap.add_argument("--min-test", type=int, default=8)
    ap.add_argument("--out", default="data/best_model.json")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)-7s %(message)s")

    rows = []
    with Fetcher() as f:
        targets = {}
        for p in a.cohorts:
            for u, v in json.load(open(p))["targets"].items():
                targets[u] = v
        for i, (u, meta) in enumerate(targets.items(), 1):
            e = f.get(paths.user_rss(u))
            if not e.ok: continue
            ents = [d for d in parse_diary_rss(e.body, u).entries if d.rating is not None]
            # the user's label, applied to the test films
            label = {d.slug: (d.rating >= 4.0 or (d.rating >= 3.5 and d.liked))
                     for d in ents if d.slug}
            recent = set(label)
            mine = history(f, u)
            test = {s: mine[s] for s in recent if s in mine}
            train = {s: r for s, r in mine.items() if s not in recent}
            if len(test) < a.min_test or len(train) < 20: continue
            if len(set(label[s] for s in test)) < 2: continue     # one class only
            mu = sum(train.values())/len(train)

            nb = {}
            for fr in meta["friends"]:
                h = history(f, fr)
                common = list(set(h) & set(train))
                if len(common) < 5: continue
                r = pearson([train[s] for s in common], [h[s] for s in common])
                if r is None or abs(r) < 0.15: continue
                vals = list(h.values())
                nb[fr] = {"r": r, "h": h, "mu": sum(vals)/len(vals),
                          "sd": max(st.pstdev(vals), 0.3)}
            if not nb: continue
            top5 = {k for k, _ in sorted(nb.items(), key=lambda kv: -abs(kv[1]["r"]))[:5]}

            preds = {m: [] for m in MODELS}
            for s in test:
                y = label[s]
                raters = [(k, v) for k, v in nb.items() if s in v["h"]]
                if not raters: continue
                preds["friend-mean"].append((sum(v["h"][s] for _, v in raters)/len(raters), y))
                def cf(sel, z=False):
                    c = [(v["r"], (v["h"][s]-v["mu"])/(v["sd"] if z else 1.0))
                         for k, v in raters if sel(k, v)]
                    d = sum(abs(w) for w, _ in c)
                    return (mu + sum(w*x for w, x in c)/d) if d > 0 else None
                for name, sel, z in (("cf-corr", lambda k, v: True, False),
                                     ("cf-positive", lambda k, v: v["r"] > 0, False),
                                     ("cf-top5", lambda k, v: k in top5, False),
                                     ("cf-zscore", lambda k, v: True, True)):
                    p = cf(sel, z)
                    if p is not None: preds[name].append((p, y))

            row = {"user": u, "n_test": len(test), "n_nb": len(nb),
                   "base_rate": sum(label[s] for s in test)/len(test)}
            for m in MODELS:
                row[f"auc_{m}"] = auc(preds[m]) if len(preds[m]) >= a.min_test else None
                row[f"p5_{m}"] = patk(preds[m], 5) if len(preds[m]) >= 5 else None
                row[f"cov_{m}"] = len(preds[m])/len(test)
            rows.append(row)
            if i % 25 == 0: print(f"  {i}/{len(targets)}", flush=True)

    print(f"\n{len(rows)} targets evaluated")
    print(f"liked = rating >= 4.0 OR (3.5 AND hearted)   "
          f"median base rate {st.median(r['base_rate'] for r in rows):.0%}\n")
    print(f"{'model':14s} {'n':>4s} {'AUC median':>11s} {'IQR':>16s} "
          f"{'P@5':>6s} {'coverage':>9s} {'beats 0.5':>10s}")
    print("-"*76)
    best = None
    for m in MODELS:
        v = sorted(r[f"auc_{m}"] for r in rows if r.get(f"auc_{m}") is not None)
        if not v: continue
        p5 = [r[f"p5_{m}"] for r in rows if r.get(f"p5_{m}") is not None]
        cov = [r[f"cov_{m}"] for r in rows]
        wins = sum(1 for x in v if x > 0.5)
        med = st.median(v)
        print(f"{m:14s} {len(v):>4d} {med:>11.3f} "
              f"[{v[len(v)//4]:.3f}, {v[3*len(v)//4]:.3f}]  "
              f"{st.median(p5):>6.0%} {st.median(cov):>9.0%} "
              f"{wins}/{len(v)} ({wins/len(v):.0%})")
        if best is None or med > best[1]: best = (m, med)
    print(f"\nBEST: {best[0]} at median AUC {best[1]:.3f}")
    # paired: does the elaborate model beat the naive one on the same target?
    pairs = [(r["auc_cf-corr"], r["auc_friend-mean"]) for r in rows
             if r.get("auc_cf-corr") is not None and r.get("auc_friend-mean") is not None]
    if pairs:
        w = sum(1 for a_, b_ in pairs if a_ > b_)
        print(f"paired: cf-corr beats friend-mean on {w}/{len(pairs)} targets ({w/len(pairs):.0%})")
    json.dump({"rows": rows}, open(a.out, "w"), indent=1)
    print(f"wrote {a.out}")


if __name__ == "__main__":
    raise SystemExit(main())
