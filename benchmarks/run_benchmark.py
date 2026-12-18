"""Run baseline vs proposed over randomized episodes and report what happened.

    python benchmarks/run_benchmark.py --episodes 100

Outputs (benchmarks/results/): results.csv, summary.json, charts/*.png, and
docs/experiments.md (every number in it is generated from results.csv).
No number in this project is hand-written: if you do not run this, there are none.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from episode import SCENARIOS, run_episode  # noqa: E402

RESULTS = ROOT / "benchmarks" / "results"

# metric key -> (label, higher_is_better or None when neutral)
METRICS = {
    "completion_rate": ("Task completion rate", True),
    "avg_completion_time": ("Avg task completion time (ticks)", False),
    "makespan": ("Episode length / makespan (ticks)", False),
    "throughput_per_100_ticks": ("Throughput (tasks / 100 ticks)", True),
    "fleet_utilization": ("Robot utilization", True),
    "idle_fraction": ("Robot idle fraction", False),
    "blocked_move_attempts": ("Blocked / vetoed move attempts", False),
    "collision_count": ("Collisions", False),
    "deadlock_count": ("Deadlocks", False),
    "replanning_latency_ms": ("Mean replanning latency (ms)", False),
    "orphaned_tasks_completed": ("Tasks of failed robot completed", True),
    "failure_recovery_time": ("Failure recovery time (ticks)", False),
    "battery_stranded_robots": ("Robots stranded with empty battery", False),
}
KEY_CHARTS = ["completion_rate", "avg_completion_time", "makespan", "throughput_per_100_ticks",
              "fleet_utilization", "blocked_move_attempts", "replanning_latency_ms", "idle_fraction"]


def _job(args):
    seed, mode, scenario = args
    return run_episode(seed, mode, SCENARIOS[scenario])


def mean_ci(values, n_boot=2000, seed=0):
    v = np.array([x for x in values if x is not None], dtype=float)
    if v.size == 0:
        return None
    if v.size == 1:
        return {"mean": float(v[0]), "lo": float(v[0]), "hi": float(v[0]), "n": 1}
    rng = np.random.default_rng(seed)
    boots = rng.choice(v, size=(n_boot, v.size), replace=True).mean(axis=1)
    return {"mean": float(v.mean()), "lo": float(np.percentile(boots, 2.5)),
            "hi": float(np.percentile(boots, 97.5)), "n": int(v.size)}


def paired_diff(rows_b, rows_p, key, n_boot=2000):
    """Proposed minus baseline over seeds where both have a value (paired bootstrap CI)."""
    pb = {r["seed"]: r[key] for r in rows_b if r[key] is not None}
    pp = {r["seed"]: r[key] for r in rows_p if r[key] is not None}
    seeds = sorted(set(pb) & set(pp))
    if len(seeds) < 2:
        return None
    d = np.array([pp[s] - pb[s] for s in seeds], dtype=float)
    rng = np.random.default_rng(1)
    boots = rng.choice(d, size=(n_boot, d.size), replace=True).mean(axis=1)
    lo, hi = float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))
    return {"mean_diff": float(d.mean()), "lo": lo, "hi": hi, "n_pairs": len(seeds),
            "significant": bool(lo > 0 or hi < 0)}


def run_all(episodes, scenarios, seed_base, workers, max_seconds):
    jobs = [(seed_base + i, mode, sc) for sc in scenarios for i in range(episodes) for mode in ("baseline", "proposed")]
    t0 = time.time()
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for i, r in enumerate(ex.map(_job, jobs, chunksize=2), 1):
            rows.append(r)
            if i % 40 == 0:
                print(f"  {i}/{len(jobs)} episodes ({time.time() - t0:.0f}s)", flush=True)
            if max_seconds and time.time() - t0 > max_seconds:
                print("  time budget reached; stopping early", flush=True)
                break
    print(f"done: {len(rows)} episodes in {time.time() - t0:.0f}s", flush=True)
    return rows


def summarize(rows, scenarios):
    out = {}
    for sc in scenarios:
        out[sc] = {"metrics": {}, "paired": {}}
        by = {m: [r for r in rows if r["scenario"] == sc and r["mode"] == m] for m in ("baseline", "proposed")}
        # keep only seeds that finished for both systems
        common = {r["seed"] for r in by["baseline"]} & {r["seed"] for r in by["proposed"]}
        by = {m: [r for r in v if r["seed"] in common] for m, v in by.items()}
        out[sc]["episodes"] = len(common)
        for key in METRICS:
            out[sc]["metrics"][key] = {m: mean_ci([r[key] for r in by[m]]) for m in by}
            out[sc]["paired"][key] = paired_diff(by["baseline"], by["proposed"], key)
    return out


def make_charts(rows, summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {"baseline": "#d9822b", "proposed": "#2f6fdd"}
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})
    paths = []
    for sc, s in summary.items():
        fig, axes = plt.subplots(2, 4, figsize=(16, 7.5))
        for ax, key in zip(axes.flat, KEY_CHARTS):
            label, _ = METRICS[key]
            for i, mode in enumerate(("baseline", "proposed")):
                st = s["metrics"][key][mode]
                if st is None:
                    continue
                ax.bar(i, st["mean"], color=colors[mode], width=0.6,
                       yerr=[[st["mean"] - st["lo"]], [st["hi"] - st["mean"]]], capsize=5, ecolor="#333")
            ax.set_xticks([0, 1], ["Baseline", "Proposed"])
            ax.set_title(label, fontsize=10)
            ax.grid(axis="y", alpha=0.25)
        fig.suptitle(f"Scenario: {sc} — mean ± 95% bootstrap CI over {s['episodes']} paired episodes", fontsize=13)
        fig.tight_layout(rect=(0, 0, 1, 0.95))
        p = RESULTS / "charts" / f"comparison_{sc}.png"
        fig.savefig(p, dpi=140)
        plt.close(fig)
        paths.append(p)

        # distribution of completion time
        fig, ax = plt.subplots(figsize=(6.5, 4.5))
        data = [[r["avg_completion_time"] for r in rows if r["scenario"] == sc and r["mode"] == m
                 and r["avg_completion_time"] is not None] for m in ("baseline", "proposed")]
        bp = ax.boxplot(data, patch_artist=True, tick_labels=["Baseline", "Proposed"])
        for patch, m in zip(bp["boxes"], ("baseline", "proposed")):
            patch.set_facecolor(colors[m]); patch.set_alpha(0.7)
        ax.set_ylabel("Avg task completion time per episode (ticks)")
        ax.set_title(f"Completion-time distribution — {sc}")
        ax.grid(axis="y", alpha=0.25)
        fig.tight_layout()
        p = RESULTS / "charts" / f"completion_time_box_{sc}.png"
        fig.savefig(p, dpi=140)
        plt.close(fig)
        paths.append(p)
    return paths


def fmt(st, digits=2):
    if st is None:
        return "n/a"
    return f"{st['mean']:.{digits}f} [{st['lo']:.{digits}f}, {st['hi']:.{digits}f}]"


def write_markdown(summary, meta):
    lines = ["# Experiments", "",
             f"_Generated by `benchmarks/run_benchmark.py` on {meta['date']} — do not edit by hand._", "",
             "## Protocol", "",
             f"- {meta['episodes']} randomized episodes per scenario per system "
             f"(seeds {meta['seed_base']}..{meta['seed_base'] + meta['episodes'] - 1}); "
             "baseline and proposed run the **same seed**, i.e. identical tasks, arrival times, initial batteries and fault schedule.",
             "- 18 tasks per episode (8 at t=0, 10 arriving uniformly in ticks 1-80), weights U(1,6) kg, priority 1-5, zones A-D.",
             "- Episode ends when every task is done or after 700 ticks.",
             "- **Baseline:** greedy nearest-idle-robot assignment, independent A* (other robots' current cells treated as obstacles, "
             "waits otherwise), replanning when blocked, no reservations, no battery awareness, no failure recovery.",
             "- **Proposed:** Contract Net bidding with battery/payload feasibility, CBS joint planning, traffic reservations, "
             "dynamic replanning and the Recovery Agent.",
             "- Both systems run on the same physics engine, which rejects any illegal move, so **collisions are 0 by construction in both**; "
             "the informative safety metric is *blocked move attempts* (how often a system tried something the safety layers had to stop).",
             "- Cells show `mean [95% bootstrap CI]`. 'Paired Δ' is proposed − baseline over matching seeds; "
             "**bold** means the paired CI excludes 0.", ""]
    for sc, s in summary.items():
        from episode import SCENARIOS
        lines += [f"## Scenario: {sc}", "", SCENARIOS[sc].description, "",
                  f"Paired episodes: {s['episodes']}", "",
                  "| Metric | Baseline | Proposed | Paired Δ (P − B) |", "|---|---|---|---|"]
        for key, (label, _) in METRICS.items():
            b, p = s["metrics"][key]["baseline"], s["metrics"][key]["proposed"]
            d = s["paired"][key]
            dtxt = "n/a (unpaired / too few)"
            if d:
                dtxt = f"{d['mean_diff']:+.3f} [{d['lo']:+.3f}, {d['hi']:+.3f}] (n={d['n_pairs']})"
                if d["significant"]:
                    dtxt = f"**{dtxt}**"
            lines.append(f"| {label} | {fmt(b)} | {fmt(p)} | {dtxt} |")
        lines += ["", f"![comparison](../benchmarks/results/charts/comparison_{sc}.png)", "",
                  f"![box](../benchmarks/results/charts/completion_time_box_{sc}.png)", ""]
    lines += ["## Reading these results honestly", "",
              "- Differences are specific to this simulator, this warehouse layout and these scenario distributions; "
              "they are not evidence about real warehouses.",
              "- Average completion time is computed over *completed* tasks only, so a system that fails many tasks can look fast; "
              "read it together with completion rate.",
              "- Failure-recovery time and 'tasks of failed robot completed' only exist in episodes where a robot failure was injected "
              "while it held work; the baseline has no recovery, so its recovery time is n/a.",
              "- *Robot utilization* counts a robot as busy whenever its status is moving/assigned/picking/delivering, so a robot "
              "stuck pushing against a blocked cell still counts as busy. It measures status, not productive work, and it can flatter "
              "the baseline; prefer throughput and makespan.",
              "- *Deadlocks* count only wait-for cycles of robots stationary for 12+ ticks. Livelock (robots oscillating) and battery "
              "exhaustion are **not** deadlocks; the baseline's incomplete episodes are mostly the latter (see *robots stranded with empty battery*).",
              "- The proposed system differs from the baseline in several components at once (and Contract Net also allows a 2-deep task queue). "
              "See [ablation.md](ablation.md) for per-component effects; do not attribute the total gain to any single component.",
              "- The stress scenario was designed by us to exercise battery, obstacles and failures; the nominal scenario shows "
              "behavior without those stressors, including any cost of the proposed system's extra computation.", ""]
    (ROOT / "docs" / "experiments.md").write_text("\n".join(lines), encoding="utf-8")


def persist(rows, experiment):
    from app.config import settings
    from app.database.models import ExperimentResultRow
    from app.database.session import Database
    db = Database(f"sqlite:///{RESULTS / 'experiments.db'}")
    with db.session() as s:
        s.query(ExperimentResultRow).filter(ExperimentResultRow.experiment == experiment).delete()   # idempotent re-runs
        for i, r in enumerate(rows):
            s.add(ExperimentResultRow(experiment=experiment, system=r["mode"], episode=i, seed=r["seed"],
                                      scenario=r["scenario"], metrics={k: v for k, v in r.items()}))
    _ = settings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=100)
    ap.add_argument("--scenarios", nargs="+", default=["nominal", "stress"], choices=list(SCENARIOS))
    ap.add_argument("--seed-base", type=int, default=1000)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--max-seconds", type=float, default=0, help="stop early after this many seconds (0 = no limit)")
    ap.add_argument("--no-docs", action="store_true")
    a = ap.parse_args()

    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "charts").mkdir(exist_ok=True)
    print(f"running {a.episodes} episodes x {len(a.scenarios)} scenarios x 2 systems", flush=True)
    rows = run_all(a.episodes, a.scenarios, a.seed_base, a.workers, a.max_seconds)

    with open(RESULTS / "results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    summary = summarize(rows, a.scenarios)
    n_eps = min(s["episodes"] for s in summary.values())
    meta = {"episodes": n_eps, "seed_base": a.seed_base, "date": datetime.now(timezone.utc).strftime("%Y-%m-%d")}
    (RESULTS / "summary.json").write_text(json.dumps({"meta": meta, "summary": summary}, indent=2))
    make_charts(rows, summary)
    if not a.no_docs:
        write_markdown(summary, meta)
    persist(rows, f"bench-{meta['date']}")
    print("wrote results.csv, summary.json, charts/, docs/experiments.md")


if __name__ == "__main__":
    main()
