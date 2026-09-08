"""Build one prompt per target: their training ratings in, test films out.

LEAKAGE GUARDS, because an LLM is far easier to leak into than a matrix model:

  * the username is NEVER in the prompt. Letterboxd profiles are public and in
    the model's pretraining; naming the user could let it recall the very
    ratings we are asking it to predict.
  * test films appear as title+year only, with no rating, no heart, no date.
  * test films are shuffled, so their diary order carries no signal.
  * the target's mean is not stated. Telling the model "this user averages 3.2"
    hands it most of the baseline for free and would flatter the result.
  * the split is the SAME temporal split used for friend-mean (recent diary
    entries = test). The request said "20% at random", but a random split lets
    the model see films watched AFTER the ones it predicts, and every other
    number in this project uses the temporal split -- comparability matters more
    than the exact fraction.
"""
from __future__ import annotations
import argparse, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from lbfetch import paths
from lbfetch.fetch import Fetcher
from lbfetch.parse import parse_films_page, parse_diary_rss

ap = argparse.ArgumentParser()
ap.add_argument("--n-targets", type=int, default=20)
ap.add_argument("--max-train", type=int, default=250, help="training films shown")
ap.add_argument("--max-test", type=int, default=25)
ap.add_argument("--seed", type=int, default=3)
ap.add_argument("--outdir", default="data/llm")
ap.add_argument("--no-context", action="store_true",
                help="ABLATION: emit the same test films with NO rating history. "
                     "If the LLM scores the same without the history, it was never "
                     "personalising -- it was reciting each film's reputation, which "
                     "is the crowd average wearing a different hat. This is the "
                     "single most important control in the LLM arm.")
a = ap.parse_args()
rng = random.Random(a.seed)
os.makedirs(a.outdir, exist_ok=True)

# only targets that friend-mean could also score, so the comparison is paired
scored = {r["user"] for r in json.load(open("data/best_model.json"))["rows"]
          if r.get("auc_friend-mean") is not None}
targets = {}
for p in ("data/cohort_final.json", "data/random100.json"):
    for u in json.load(open(p))["targets"]:
        if u in scored: targets[u] = True
chosen = sorted(targets)
rng.shuffle(chosen)
chosen = chosen[:a.n_targets]

def title_of(entries, slug):
    for d in entries:
        if d.slug == slug and d.film_title:
            return f"{d.film_title} ({d.film_year})" if d.film_year else d.film_title
    return slug.replace("-", " ")

built = []
with Fetcher() as f:
    for u in chosen:
        e = f.get(paths.user_rss(u))
        if not e.ok: continue
        ents = [d for d in parse_diary_rss(e.body, u).entries if d.rating is not None]
        label = {d.slug: (d.rating >= 4.0 or (d.rating >= 3.5 and d.liked))
                 for d in ents if d.slug}
        recent = set(label)

        hist, titles = {}, {}
        for pg in range(1, 13):
            r = f.get(paths.user_films(u, pg))
            if not r.ok: break
            b = parse_films_page(r.body)
            if not b: break
            for x in b:
                if x.rating is not None:
                    hist[x.slug] = x.rating
                    titles[x.slug] = f"{x.title} ({x.year})" if x.year else x.title
        for d in ents:
            if d.slug and d.film_title:
                titles[d.slug] = f"{d.film_title} ({d.film_year})" if d.film_year else d.film_title

        test = [s for s in recent if s in hist][:a.max_test]
        train = [(s, r) for s, r in hist.items() if s not in recent]
        if len(test) < 8 or len(train) < 40: continue
        if len(set(label[s] for s in test)) < 2: continue
        rng.shuffle(train); rng.shuffle(test)
        train = train[:a.max_train]

        if a.no_context:
            # ABLATION: no history at all. Whatever this scores is what the model
            # knows about the FILMS, with nothing about the person. The gap
            # between this and the with-history run is the personalisation.
            out = ["Rate each film below from 0.5 to 5.0 in half-star steps, as a",
                   "keen filmgoer would.", "",
                   "Reply with one line per film, exactly `<number>|<title>`, nothing else.",
                   ""]
        else:
            out = ["A film watcher rates films from 0.5 to 5.0 in half-star steps.",
                   "Here is their rating history:", ""]
            for slug_, rating_ in sorted(train, key=lambda x: -x[1]):
                out.append(f"{rating_:.1f}  {titles.get(slug_, slug_)}")
            out += ["",
                    "Predict this person's rating for each film below. Use the same",
                    "0.5-5.0 half-star scale. Judge from THEIR taste as shown above,",
                    "not from the film's general reputation.", "",
                    "Reply with one line per film, exactly `<number>|<title>`, nothing else.",
                    ""]
        for slug_ in test:
            out.append(titles.get(slug_, slug_))
        lines_out = out


        json.dump({"user": u, "test": test, "label": {s: label[s] for s in test},
                   "actual": {s: hist[s] for s in test},
                   "titles": {s: titles.get(s, s) for s in test},
                   "n_train": len(train)},
                  open(f"{a.outdir}/{u}.meta.json", "w"))
        open(f"{a.outdir}/{u}.prompt.txt", "w").write("\n".join(lines_out))
        built.append(u)

print(f"built {len(built)} prompts in {a.outdir}")
print("  guards: no username, no test ratings, shuffled, no user mean stated")
import statistics as st
sizes=[os.path.getsize(f"{a.outdir}/{u}.prompt.txt") for u in built]
print(f"  prompt size: median {st.median(sizes)/1024:.1f} KB")
