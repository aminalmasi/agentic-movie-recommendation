"""Wait for the Actions runs, pull their cache artifacts, evaluate locally.

Fetching happens on GitHub. Analysis happens here -- labsrv7 is for analysis of
already-fetched data only, never for crawling.
"""
from __future__ import annotations
import io, json, os, subprocess, sys, time, urllib.request, zipfile

REPO = "aminalmasi/agentic-movie-recommendation"
TOKEN = os.popen("grep -oP 'oauth_token:\\s*\\K\\S+' ~/.config/gh/hosts.yml | head -1").read().strip()


def api(path):
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}{path}",
        headers={"Authorization": f"token {TOKEN}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def wait():
    while True:
        runs = [r for r in api("/actions/runs?per_page=10")["workflow_runs"]
                if r["name"] == "cohort-fetch"]
        live = [r for r in runs if r["status"] != "completed"]
        if not live:
            return [r for r in runs if r["conclusion"] == "success"][:2]
        print(f"  {time.strftime('%H:%M')} waiting: " +
              ", ".join(f"{r['id']}={r['status']}" for r in live), flush=True)
        time.sleep(120)


def pull(run_id):
    arts = api(f"/actions/runs/{run_id}/artifacts")["artifacts"]
    got = 0
    for a in arts:
        req = urllib.request.Request(a["archive_download_url"],
            headers={"Authorization": f"token {TOKEN}"})
        try:
            with urllib.request.urlopen(req) as r:
                z = zipfile.ZipFile(io.BytesIO(r.read()))
            before = sum(len(f) for _, _, f in os.walk("cache"))
            z.extractall("cache_dl")
            # merge into the real cache without overwriting newer entries
            for root, _, files in os.walk("cache_dl"):
                for f in files:
                    src = os.path.join(root, f)
                    rel = os.path.relpath(src, "cache_dl")
                    dst = os.path.join("cache", rel)
                    if not os.path.exists(dst):
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        os.replace(src, dst)
            got += 1
        except Exception as e:
            print(f"    artifact {a['name']}: {type(e).__name__}", flush=True)
    print(f"  run {run_id}: merged {got}/{len(arts)} artifacts", flush=True)


print("waiting for cohort-fetch runs...", flush=True)
runs = wait()
for r in runs:
    pull(r["id"])
subprocess.run(["rm", "-rf", "cache_dl"])
n = sum(1 for _, _, fs in os.walk("cache") for f in fs if f.endswith(".json.gz"))
print(f"\ncache now holds {n:,} pages\n", flush=True)

for cohort, out in (("data/cohort_final.json", "data/EVAL_neighbourhood.txt"),
                    ("data/random100.json",    "data/EVAL_random100.txt")):
    print(f"evaluating {cohort}", flush=True)
    with open(out, "w") as fh:
        subprocess.run([".venv/bin/python", "scripts/cohort_eval.py",
                        "--cohort", cohort, "--out", cohort.replace(".json", "_eval.json")],
                       stdout=fh, stderr=subprocess.STDOUT)
    print(open(out).read()[-1200:], flush=True)
