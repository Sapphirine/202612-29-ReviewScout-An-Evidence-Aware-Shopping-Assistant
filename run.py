"""ReviewScout | Source code and offline evaluation

Run from the extracted folder with Python 3.10+.
  python run.py                  Check saved results (standard library only)
  python -m pip install -r requirements.txt
  python run.py rescore          Run the evaluation scripts on temporary copies
  python run.py paths            Locate the application, training code and results

This source release includes frozen rankings, AI labels and measurements.
Rescoring does not retrain models, call an LLM, or remeasure latency.
Keep the original directory names in this repository for imports and audit hashes.
"""
from pathlib import Path
import argparse
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
HISTORY = Path("experiments/history_and_system")
SHOP = Path("experiments/shopping")
REVIEW_SEARCH = Path("src/review_search")
BLIND = REVIEW_SEARCH / "blind"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def verify():
    count = 0
    for folder in [ROOT / HISTORY, ROOT / SHOP]:
        for name, digest in read(folder / "audit.json")["hashes"].items():
            file = folder / name
            check(hashlib.sha256(file.read_bytes()).hexdigest() == digest, f"Changed file: {file}")
            count += 1
    print(f"Verified {count} audit hashes.")
    for r in rows(ROOT / HISTORY / "history.csv"):
        if r["group"] == "all":
            print(f"History ({r['users']} users) {r['method']}: "
                  f"Recall@10={float(r['recall']):.4f}, nDCG@10={float(r['ndcg']):.4f}")
    scenarios = [r for r in read(ROOT / SHOP / "replay.json") if r["stratum"] == "scenario"]
    labels = {r["code"]: r["grade"] for r in rows(ROOT / SHOP / "labels.csv")}
    for r in rows(ROOT / SHOP / "main.csv"):
        m = r["method"]
        hits = sum(any(labels[q["codes"][i]] == "2" for i in q["top"][m]) for q in scenarios)
        check(hits == int(r["hits"]) and len(scenarios) == int(r["n"]), m)
        print(f"Shopping {m}: {hits}/{len(scenarios)} qualified hits at 3")
    scene = ROOT / BLIND / "scene_acceptance"
    grades, quotes, coverage = {}, {}, {}
    for n in (1, 2):
        grades.update(read(scene / f"judge{n}.json")["citations"])
        for case in read(scene / f"batch{n}.json"):
            for card in case["cards"]:
                quotes.update({c["id"]: c["quote"] for c in card["citations"]})
    cases = read(scene / "private.json")
    for arm, result in read(scene / "report.json")["stats"].items():
        ids, supported = [], set()
        for case in cases:
            for card in case["arms"][arm]:
                i = card["citation"]
                if i:
                    ids.append(i)
                    if grades[i]["verdict"] == "yes":
                        supported.add(case["case_id"])
        coverage[arm] = supported
        total = sum(grades[i]["verdict"] == "yes" for i in ids)
        expected = result["overall"]
        check((total, len(ids), len(supported)) == (expected["supported_citations"],
              expected["citation_slots"], expected["requests_with_supported_citation"]), arm)
        print(f"Evidence {arm}: {total}/{len(ids)} supportive, "
              f"{len(set(quotes[i] for i in ids))} distinct texts, {len(supported)} requests supported")
    before, after = coverage["current_b3"], coverage["gated_b3"]
    print(f"Support changes: gained {len(after-before)}, lost {len(before-after)}")


def rescore():
    # The original scorers write beside their inputs. Keep the submission immutable.
    with tempfile.TemporaryDirectory(prefix="rs-") as tmp:
        work = Path(tmp)
        for sub in (HISTORY, SHOP, REVIEW_SEARCH, Path("src/interface"), Path("src/hybrid/ranking")):
            shutil.copytree(ROOT / sub, work / sub, ignore=shutil.ignore_patterns("__pycache__", "report.json"))
        jobs = [(HISTORY / "verify.py",), (REVIEW_SEARCH / "score_shopping.py",),
                (REVIEW_SEARCH / "model_fix_score.py", BLIND / "model_fix_run"), (REVIEW_SEARCH / "scene_score.py",)]
        for job in jobs:
            print("Checking", job[0], flush=True)
            subprocess.run([sys.executable, "-B", "-X", "utf8", *map(str, job)], cwd=work,
                           check=True, stdout=subprocess.DEVNULL,
                           env=dict(os.environ, APP_OFFLINE="1", HF_HUB_OFFLINE="1"))
        for key in (SHOP / "main.csv", SHOP / "coverage.csv", HISTORY / "feedback_summary.csv",
                    HISTORY / "dialogue_audit.csv", HISTORY / "conditional.csv"):
            check(rows(ROOT / key) == rows(work / key), f"Recomputed rows differ: {key}")
        for name, field in [("model_fix_run", "methods"), ("scene_acceptance", "stats")]:
            path = BLIND / name / "report.json"
            check(read(ROOT / path)[field] == read(work / path)[field], name)
        print("Recomputed core results agree with the archived reports.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="check", choices=["check", "rescore", "paths"])
    command = parser.parse_args().command
    if command == "paths":
        for item in sorted(ROOT.iterdir()):
            if item.is_dir() and not item.name.startswith("."):
                print(item.relative_to(ROOT))
        print("Dependency files")
        for item in sorted(ROOT.rglob("requirements*.txt")):
            if any(part.startswith(".") for part in item.relative_to(ROOT).parts):
                continue
            print(item.relative_to(ROOT))
    else:
        verify()
        if command == "rescore":
            rescore()
