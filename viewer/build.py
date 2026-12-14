"""Build the GRUE replay viewer.

    python viewer/build.py              # reads runs/*.jsonl, writes viewer/index.html
    python viewer/build.py --runs DIR --out FILE

Reads every top-level run in runs/ (the _smoke and _debug folders and macOS
"._" files are skipped), adds what the run log cannot say directly (fake
tool calls written as text, the failed final request), and inlines it all
into one self-contained HTML file. Rerun it whenever new runs land: runs
without a summary yet are shown as "in progress".

Nothing here edits the runs. The viewer makes no network requests.

Font: Cascadia Mono (SIL Open Font License 1.1, Microsoft), embedded from
viewer/fonts/CascadiaMono.ttf if present; otherwise system monospace fonts.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# Known input ceilings, by provider. Each has a source so the viewer can say
# where the number comes from.
CEILINGS = {
    "ollama": {
        "tokens": 4096,
        "label": "num_ctx 4,096",
        "note": "Ollama default context; longer prompts are cut from the front, no error",
        "source": "Ollama log: default_num_ctx=4096 (FINDINGS.md)",
    },
    "openrouter": {
        "tokens": 32767,
        "label": "provider max 32,767",
        "note": "requests past this are rejected with HTTP 400",
        "source": "DeepInfra error text (FINDINGS.md)",
    },
}

VARIANT_ORDER = ["baseline", "notes", "notes+loop", "notes+loop+map",
                 "planner", "planner+grounded", "notes+loop+map+planner",
                 "notes+loop+map+planner+grounded"]

FAKE_RE = re.compile(r"!function_call:[^\n]*")


def variant_rank(v: str) -> tuple:
    return (VARIANT_ORDER.index(v) if v in VARIANT_ORDER else len(VARIANT_ORDER), v)


def norm_args(raw) -> str:
    """Canonical JSON for comparing a fake call with a real one."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return raw.strip()
    return json.dumps(raw, sort_keys=True)


def fake_calls(text: str, real_calls: list[dict]) -> list[dict]:
    """Tool calls the model wrote as text (`!function_call:{...}`).

    `matched` is true when a real tool call in the same turn has the same
    name and arguments, i.e. there *is* a span for it."""
    real = {(c["name"], norm_args(c["args"])) for c in real_calls}
    out = []
    for m in FAKE_RE.finditer(text or ""):
        raw = m.group(0)
        body = raw[len("!function_call:"):].strip()
        name, args, ok = None, None, False
        try:
            obj = json.loads(body)
            name = obj.get("call") or obj.get("name")
            args = obj.get("arguments", {})
            ok = isinstance(name, str)
        except (ValueError, AttributeError):
            pass
        out.append({
            "start": m.start(), "end": m.end(), "raw": raw,
            "name": name, "args": json.dumps(args) if ok else None,
            "parsed": ok,
            "matched": ok and (name, norm_args(args)) in real,
        })
    return out


def findings_error_text() -> str | None:
    """The full provider error from the debug rerun, as quoted in FINDINGS.md."""
    path = ROOT / "FINDINGS.md"
    if not path.exists():
        return None
    m = re.search(r"`(Error code: \d{3} - [^`]+)`", path.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def load_run(path: Path, known_error: str | None) -> dict | None:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass  # a run still being written can end in a partial line
    if not rows:
        return None
    summary_path = path.with_name(path.name[: -len(".jsonl")] + ".summary.json")
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else None

    first = rows[0]
    run_id = first["run_id"]
    provider = (summary or {}).get("provider") or ("ollama" if ":" in first["model"] else "openrouter")
    seed = (summary or {}).get("seed")
    if seed is None:
        m = re.search(r"-s(\d+)-", run_id)
        seed = int(m.group(1)) if m else None

    turns = []
    for r in rows:
        calls = [{
            "name": c.get("name"), "args": c.get("args") or "{}",
            "result": c.get("result") or "", "command": c.get("command"),
            "changed": c.get("state_changed"), "rejected": c.get("parser_rejected"),
            "dscore": c.get("score_delta"), "repeat": c.get("repeat_count"),
            "error": (c.get("result") or "").startswith("Error:"),
        } for c in r.get("tool_calls") or []]
        text = r.get("assistant_text") or ""
        turns.append({
            "n": r["turn"], "calls": calls, "text": text,
            "fake": fake_calls(text, calls),
            "in": r.get("input_tokens"), "out": r.get("output_tokens"),
            "lat": r.get("latency_ms"), "ms": r.get("turn_ms"),
            "score": r.get("score"), "moves": r.get("moves"), "loc": r.get("location"),
            "changed": r.get("state_changed"), "rejected": r.get("parser_rejected"),
            "loop": r.get("loop_detected"), "nudge": r.get("nudge") or "",
            "hist": r.get("history_chars"),
        })

    end_reason = (summary or {}).get("end_reason")
    error = None
    if end_reason and end_reason.startswith("model_error"):
        etype = end_reason.split(":", 1)[1].strip()
        detail = (summary or {}).get("error_detail")
        error = {"type": etype, "detail": detail, "source": "summary.error_detail" if detail else None,
                 "turn": turns[-1]["n"] + 1}
        if not detail and etype == "BadRequestError" and known_error:
            error["related"] = known_error
            error["related_source"] = ("not recorded for this run; this is the error text from the "
                                       "debug rerun of seed 0, quoted in FINDINGS.md")

    return {
        "id": run_id, "variant": first["variant"], "model": first["model"],
        "provider": provider, "seed": seed,
        "summary": summary, "in_progress": summary is None,
        "end_reason": end_reason, "error": error, "turns": turns,
    }


def build(runs_dir: Path, out: Path) -> dict:
    known_error = findings_error_text()
    runs = []
    for path in sorted(runs_dir.glob("*.jsonl")):
        if path.name.startswith("."):
            continue  # macOS AppleDouble files
        run = load_run(path, known_error)
        if run:
            runs.append(run)
    runs.sort(key=lambda r: (variant_rank(r["variant"]), r["provider"] != "ollama", r["model"],
                             r["seed"] if r["seed"] is not None else 99, r["id"]))

    data = {"runs": runs, "ceilings": CEILINGS,
            "variants": sorted({r["variant"] for r in runs}, key=variant_rank)}

    font_css = ""
    font = HERE / "fonts" / "CascadiaMono.ttf"
    if font.exists():
        b64 = base64.b64encode(font.read_bytes()).decode("ascii")
        font_css = ("@font-face{font-family:'GRUE Mono';src:url(data:font/ttf;base64," + b64 +
                    ") format('truetype');font-weight:200 700;font-display:swap;}")

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = (HERE / "template.html").read_text(encoding="utf-8")
    html = html.replace("/*__FONT__*/", font_css).replace("__DATA__", payload)
    out.write_text(html, encoding="utf-8")
    return data


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--runs", type=Path, default=ROOT / "runs")
    ap.add_argument("--out", type=Path, default=HERE / "index.html")
    a = ap.parse_args()
    data = build(a.runs, a.out)
    n_turns = sum(len(r["turns"]) for r in data["runs"])
    print(f"{len(data['runs'])} runs, {n_turns} turns -> {a.out} ({a.out.stat().st_size / 1e6:.1f} MB)")
    for v in data["variants"]:
        rs = [r for r in data["runs"] if r["variant"] == v]
        prog = sum(r["in_progress"] for r in rs)
        print(f"  {v:<24} {len(rs):>3} runs" + (f" ({prog} in progress)" if prog else ""))


if __name__ == "__main__":
    main()
