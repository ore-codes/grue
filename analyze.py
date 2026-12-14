"""Turn runs/ into results/.

    python analyze.py              # results/table.md + results/runs.csv
    python analyze.py --failures   # also results/failures.md: where each run went wrong

"Points gained" is final score minus the starting score (Advent hands you 36
of its 350 points before your first move), and it is what the efficiency
columns divide by.
"""

import argparse
import csv
import json
import re
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).parent
RUNS, RESULTS = ROOT / "runs", ROOT / "results"

CLAIM_RE = re.compile(
    r"\bI(?: have|'ve)?\s+(?:just\s+)?(?:took|taken|picked up|grabbed|got|collected|now have)\b",
    re.IGNORECASE,
)
TAKE_RE = re.compile(r"^(take|get|pick|grab|collect|carry)\b", re.IGNORECASE)


# --------------------------------------------------------------------------
# Loading and cost
# --------------------------------------------------------------------------
def load_runs() -> list[dict]:
    runs = []
    for path in sorted(RUNS.glob("*.summary.json")):
        summary = json.loads(path.read_text())
        log = RUNS / f"{summary['run_id']}.jsonl"
        summary["turn_log"] = [json.loads(line) for line in log.open()] if log.exists() else []
        runs.append(summary)
    return runs


def run_cost(run: dict, pricing: dict) -> float | None:
    """Hosted tokens at list price + electricity for any local model."""
    power = pricing["electricity"]
    models = pricing["models"]
    cost, local_watts = 0.0, []
    by_model = run.get("tokens_by_model") or {run["model"]: {"input": run["input_tokens"],
                                                             "output": run["output_tokens"]}}
    for model, used in by_model.items():
        price = models.get(model)
        if price is None and run.get("provider") in ("ollama", "mock"):
            price = {"local": True}
        if price is None:
            return None  # hosted model with no price: leave blank, don't guess
        if price.get("local"):
            local_watts.append(price.get("gpu_watts", power["gpu_watts"]))
        else:
            cost += used["input"] / 1e6 * price["input_per_1m"]
            cost += used["output"] / 1e6 * price["output_per_1m"]
    if local_watts:  # one GPU busy for the whole run
        cost += max(local_watts) * run["wall_s"] / 3.6e6 * power["usd_per_kwh"]
    return cost


def enrich(run: dict, pricing: dict) -> dict:
    turns = run["turn_log"]
    latencies = [t["latency_ms"] for t in turns]
    run["cost_usd"] = run_cost(run, pricing)
    run["latency_ms_per_turn"] = statistics.mean(latencies) if latencies else 0.0
    run["parse_error_rate"] = run["parse_errors"] / run["commands_sent"] if run["commands_sent"] else 0.0
    run["final_history_chars"] = turns[-1]["history_chars"] if turns else 0
    return run


# --------------------------------------------------------------------------
# Table
# --------------------------------------------------------------------------
def fmt(value, digits=1):
    if value is None:
        return "n/a"
    if value == float("inf"):
        return "inf"
    return f"{value:,.{digits}f}"


def group_rows(runs: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for run in runs:
        groups[(run["variant"], run["model"])].append(run)

    rows = []
    for (variant, model), rs in sorted(groups.items()):
        gained = [r["points_gained"] for r in rs]
        tokens = sum(r["total_tokens"] for r in rs)
        costs = [r["cost_usd"] for r in rs]
        cost = None if None in costs else sum(costs)
        rows.append({
            "variant": variant, "model": model, "runs": len(rs),
            "mean_score": statistics.mean(r["final_score"] for r in rs),
            "mean_gained": statistics.mean(gained),
            "median_gained": statistics.median(gained),
            "mean_turns": statistics.mean(r["turns"] for r in rs),
            "latency_ms_per_turn": statistics.mean(r["latency_ms_per_turn"] for r in rs),
            "tokens_per_run": tokens / len(rs),
            "cost_per_run": None if cost is None else cost / len(rs),
            "pts_per_1k_tokens": 1000 * sum(gained) / tokens if tokens else None,
            "pts_per_dollar": (None if cost is None else
                               float("inf") if cost == 0 and sum(gained) > 0 else
                               sum(gained) / cost if cost else None),
            "loops_per_run": statistics.mean(r["loops_detected"] for r in rs),
            "parse_error_rate": (sum(r["parse_errors"] for r in rs) /
                                 max(1, sum(r["commands_sent"] for r in rs))),
            "end_reasons": ", ".join(sorted({r["end_reason"] for r in rs})),
        })
    return rows


def write_table(rows: list[dict], pricing: dict) -> str:
    header = ("| variant | model | runs | score (raw) | points gained (mean / median) | turns | "
              "latency / turn | tokens / run | cost / run | pts / 1k tok | pts / $ | loops / run | "
              "parse err | end |")
    lines = [header, "|" + "---|" * (header.count("|") - 1)]
    for r in rows:
        lines.append(
            f"| {r['variant']} | {r['model']} | {r['runs']} | {fmt(r['mean_score'])} | "
            f"{fmt(r['mean_gained'])} / {fmt(r['median_gained'])} | {fmt(r['mean_turns'])} | "
            f"{fmt(r['latency_ms_per_turn'], 0)} ms | {fmt(r['tokens_per_run'], 0)} | "
            f"${fmt(r['cost_per_run'], 4)} | {fmt(r['pts_per_1k_tokens'], 2)} | "
            f"{fmt(r['pts_per_dollar'], 0)} | {fmt(r['loops_per_run'])} | "
            f"{fmt(100 * r['parse_error_rate'])}% | {r['end_reasons']} |"
        )
    power = pricing["electricity"]
    lines += ["", f"Points gained = final score - starting score (36). Local-model cost = GPU watts "
                  f"(default {power['gpu_watts']} W) x wall seconds at ${power['usd_per_kwh']}/kWh; "
                  "see pricing.json."]
    return "\n".join(lines) + "\n"


CSV_FIELDS = ["run_id", "variant", "model", "parser_model", "provider", "seed", "start_score",
              "final_score", "points_gained", "max_score", "turns", "moves", "input_tokens",
              "output_tokens", "total_tokens", "wall_s", "latency_ms_per_turn", "cost_usd",
              "model_calls", "loops_detected", "nudges", "parse_errors", "parse_error_rate",
              "commands_sent", "no_change_commands", "tool_errors", "final_history_chars", "end_reason"]


# --------------------------------------------------------------------------
# Failure moments
# --------------------------------------------------------------------------
def sends(turn: dict) -> list[dict]:
    return [c for c in turn["tool_calls"] if c.get("command") is not None]


def failures(run: dict) -> list[str]:
    out, turns = [], run["turn_log"]

    # Repeated commands: same command again and again, world unchanged.
    streak = []
    for turn in turns + [None]:
        call = next(iter(sends(turn)), None) if turn else None
        if call and call["repeat_count"] and call["repeat_count"] >= 2:
            streak.append((turn["turn"], call["command"], call["repeat_count"]))
            continue
        if streak:
            first, cmd, _ = streak[0]
            out.append(f"- repeat: turns {first - 1}-{streak[-1][0]}: '{cmd}' x{streak[-1][2]}, nothing changed")
            streak = []

    for turn in turns:
        for call in sends(turn):
            if call["parser_rejected"]:
                reply = call["result"].replace("\n", " ")[:70]
                out.append(f"- parser rejected: turn {turn['turn']}: '{call['command']}' -> \"{reply}\"")

    idle = [turn["turn"] for turn in turns
            if any(not c["state_changed"] and not c["parser_rejected"] for c in sends(turn))]
    if idle:
        out.append(f"- no state change ({len(idle)} turns): {', '.join(map(str, idle))}")

    for turn in turns:
        for call in turn["tool_calls"]:
            if call["result"].startswith("Error:"):
                out.append(f"- tool error: turn {turn['turn']}: {call['name']}({call['args'][:40]}) -> {call['result'][:60]}")

    no_tool = [turn["turn"] for turn in turns if not turn["tool_calls"]]
    if no_tool:
        out.append(f"- text only, no tool call: turns {', '.join(map(str, no_tool))}")

    for turn in turns:
        text = turn.get("assistant_text") or ""
        if CLAIM_RE.search(text) and not any(TAKE_RE.match(c["command"]) for c in sends(turn)):
            out.append(f"- claim without action: turn {turn['turn']}: \"{text[:80]}\"")

    if turns:
        first, last = turns[0], turns[-1]
        peak = max(turns, key=lambda t: t["input_tokens"])
        out.append(f"- history: {first['history_chars']:,} -> {last['history_chars']:,} chars "
                   f"(x{last['history_chars'] / max(1, first['history_chars']):.1f}); input tokens per "
                   f"call {first['input_tokens']:,} -> {last['input_tokens']:,}, peak {peak['input_tokens']:,} "
                   f"at turn {peak['turn']}")
    return out


def write_failures(runs: list[dict]) -> str:
    parts = ["# Candidate failure moments\n"]
    for run in runs:
        parts.append(f"## {run['run_id']}\n{run['variant']} / {run['model']}, seed {run['seed']}: "
                     f"{run['final_score']} points (+{run['points_gained']}), {run['turns']} turns, "
                     f"ended: {run['end_reason']}\n")
        parts.append("\n".join(failures(run)) or "- nothing flagged")
        parts.append("")
    return "\n".join(parts) + "\n"


# --------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--failures", action="store_true", help="also list failure moments per run")
    args = parser.parse_args()

    pricing = json.loads((ROOT / "pricing.json").read_text())
    runs = [enrich(r, pricing) for r in load_runs()]
    if not runs:
        raise SystemExit("No runs found in runs/. Run run_experiment.py first.")
    RESULTS.mkdir(exist_ok=True)

    table = write_table(group_rows(runs), pricing)
    (RESULTS / "table.md").write_text(table)
    with (RESULTS / "runs.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(runs)
    print(table)

    if args.failures:
        report = write_failures(runs)
        (RESULTS / "failures.md").write_text(report)
        print(report)


if __name__ == "__main__":
    main()
