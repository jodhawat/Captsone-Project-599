"""Benchmark on planted errors with the real model.

python -m evals.harness --seeds 4
"""
import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from surgeon import checks
from surgeon.__main__ import load_env
from surgeon.agent import Surgeon
from surgeon.model import Model

from .dataset import DOMAINS, make

OUT = Path(__file__).parent / "results"


def grade(case: dict, report: dict, approve: bool) -> dict:
    """Compare the output with ground truth, either approving every risky change or none."""
    changes = report["safe"] + ([c for g in report["groups"] for c in g["changes"]] if approve else [])
    output = {r[checks.RID]: r for r in checks.apply_changes(report["rows"], changes)}
    fixed = damaged = 0
    spellings = {}
    for row in output.values():
        for column in case["header"]:
            spellings.setdefault((column, row[column].strip().casefold()), set()).add(row[column])
    for want in case["expected"]:
        rid = want[checks.RID]
        got = output.get(rid)
        if got is None:  # losing the original is fine only if an identical copy survived
            got = next((output[d] for d in case["duplicates"] if d in output
                        and all(case["messy"][int(d)][c] == case["messy"][int(rid)][c] for c in case["header"])), None)
        for column in case["header"]:
            right = got is not None and (got[column] == want[column] or (
                case["types"][column] == "category" and got[column] == got[column].strip()
                and got[column].casefold() == want[column].casefold()
                and len(spellings[(column, got[column].casefold())]) == 1))  # any one consistent spelling
            if (rid, column) in case["planted"]:
                fixed += right
            elif not right:
                damaged += 1
    clean = len(case["expected"]) * len(case["header"]) - len(case["planted"])
    return {"fixed": fixed, "planted": len(case["planted"]), "damaged": damaged, "clean": clean,
            "duplicates_removed": sum(d not in output for d in case["duplicates"]),
            "duplicates": len(case["duplicates"])}


def run_benchmark(cases, attempts, model_factory=Model):
    rows = []
    for case in cases:
        model = model_factory()
        started = time.perf_counter()
        row = {"case": case["id"], "error": ""}
        try:
            report = Surgeon(model, max_attempts=attempts).operate(case["csv"])
            row.update(solved=report["solved"], attempts=report["attempts"],
                       approve_all=grade(case, report, True), approve_none=grade(case, report, False),
                       trace=report["trace"], events=report["events"], code=report["code"])
        except Exception as exc:
            row["error"] = str(exc)
        row.update(seconds=round(time.perf_counter() - started, 1), tokens=model.tokens, calls=model.calls)
        print(case["id"], row["error"][:80] or f"solved={row['solved']} attempts={row['attempts']} "
              f"fixed={row['approve_all']['fixed']}/{row['approve_all']['planted']} "
              f"damaged={row['approve_all']['damaged']}")
        rows.append(row)
    return rows


def summarize(rows):
    good = [r for r in rows if not r["error"]]
    if not good:
        return {"n": len(rows), "errors": len(rows)}
    times = sorted(r["seconds"] for r in good)
    out = {"n": len(rows), "errors": len(rows) - len(good),
           "solved_rate": round(sum(r["solved"] for r in good) / len(good), 3),
           "mean_attempts": round(statistics.mean(r["attempts"] for r in good), 2),
           "latency_p50_s": times[len(times) // 2], "latency_p95_s": times[round(0.95 * (len(times) - 1))],
           "mean_tokens": round(statistics.mean(r["tokens"] for r in good))}
    for mode in ("approve_all", "approve_none"):
        total = {k: sum(r[mode][k] for r in good) for k in good[0][mode]}
        out[mode] = {"fix_rate": round(total["fixed"] / total["planted"], 3),
                     "damage_rate": round(total["damaged"] / total["clean"], 4),
                     "duplicate_removal": round(total["duplicates_removed"] / total["duplicates"], 3)}
    return out


def main():
    load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=4)
    parser.add_argument("--hard", action="store_true", help="60 rows, 35%% of cells corrupted, 4 duplicates")
    args = parser.parse_args()
    shape = dict(size=60, rate=0.35, dupes=4) if args.hard else {}
    suffix = "_hard" if args.hard else ""
    cases = [make(d, s, **shape) for d in DOMAINS for s in range(args.seeds)]
    OUT.mkdir(exist_ok=True)
    report = {"date": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": Model().name,
              "sample_size": len(cases), "tier": "hard" if args.hard else "standard",
              "shape": shape or dict(size=30, rate=0.15, dupes=2), "configs": {}}
    for name, attempts in (("single_attempt", 1), ("self_correcting", 4)):
        print("==", name)
        rows = run_benchmark(cases, attempts)
        report["configs"][name] = summarize(rows)
        (OUT / f"traces{suffix}_{name}.json").write_text(json.dumps(rows, indent=1))
        (OUT / f"eval_results{suffix}.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report["configs"], indent=2))


if __name__ == "__main__":
    main()
