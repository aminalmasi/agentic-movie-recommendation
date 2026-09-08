"""Fetch rating histograms for the films in an LLM evaluation set.

Gives the crowd average per film, which is the control the LLM arm needs: an
LLM knows every film's reputation from pretraining, so if it merely reproduces
the Letterboxd average it is not personalising, it is reciting.

Runs on GitHub Actions, never on labsrv7.
"""
from __future__ import annotations
import argparse, glob, json, logging, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lbfetch import paths
from lbfetch.fetch import Fetcher
from lbfetch.parse import parse_rating_histogram

ap = argparse.ArgumentParser()
ap.add_argument("--metadir", default="data/llm2")
ap.add_argument("--shard", type=int, default=0)
ap.add_argument("--shards", type=int, default=1)
ap.add_argument("--out", default="data/film_stats.json")
a = ap.parse_args()
logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")

slugs = set()
for f in glob.glob(f"{a.metadir}/*.meta.json"):
    slugs |= set(json.load(open(f))["test"])
slugs = sorted(slugs)
if a.shards > 1:
    import hashlib
    slugs = [s for s in slugs
             if int(hashlib.sha256(s.encode()).hexdigest(), 16) % a.shards == a.shard]
logging.info("%d films to fetch (shard %d/%d)", len(slugs), a.shard, a.shards)

out = {}
if os.path.exists(a.out):
    out = json.load(open(a.out))
with Fetcher() as f:
    for i, s in enumerate(slugs, 1):
        if s in out: continue
        e = f.get(paths.film_rating_histogram(s))
        if not e.ok: continue
        h = parse_rating_histogram(e.body)
        n = sum(h.values())
        if n:
            out[s] = {"mean": sum(k*v for k, v in h.items())/n, "n": n}
        if i % 100 == 0:
            logging.info("%d/%d", i, len(slugs))
json.dump(out, open(a.out, "w"))
print(f"wrote {a.out}: {len(out)} films")
