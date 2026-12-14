# GRUE: developer notes

An LLM agent plays Colossal Cave (Advent.z5, 350 points) through Jericho.
Sentry Agent Tracing shows where it goes wrong.

## Setup

Jericho only runs on Linux, so on Windows everything runs in WSL Ubuntu.

```bash
python3 -m venv ~/grue-venv && source ~/grue-venv/bin/activate
pip install jericho "sentry-sdk[openai]" openai
python -m spacy download en_core_web_sm   # used by some Jericho helpers
cd grue
```

Tested with jericho 3.3.1, sentry-sdk 3.1.0, openai 3.68.0, Python 3.12.

## Files

| file | what it does |
|---|---|
| `agent.py` | the agent loop, tools, variants, CLI for a single run |
| `game.py` | Jericho wrapper: score, moves, location, world hash, parser-rejection check, room map |
| `tracing.py` | all Sentry code: init, conversation, turn / invoke_agent / execute_tool / manual chat spans |
| `mock_llm.py` | offline deterministic model (`GRUE_BASE_URL=mock`) |
| `run_experiment.py` | N playthroughs of one variant |
| `analyze.py` | `results/table.md`, `results/runs.csv`, `--failures` -> `results/failures.md` |
| `check_tracing.py` | prints the span tree Sentry would receive, sends nothing |
| `pricing.json` | $/1M tokens for hosted models, GPU watts + $/kWh for local ones |

## Environment variables

| variable | default | meaning |
|---|---|---|
| `GRUE_BASE_URL` | `http://localhost:11434/v1` | OpenAI-compatible endpoint, or `mock` |
| `GRUE_MODEL` | `qwen2.5:7b` | model name sent to the endpoint |
| `GRUE_API_KEY` | `ollama` | API key for the endpoint |
| `GRUE_PARSER_MODEL` | same as `GRUE_MODEL` | small model for `--planner-parser` |
| `GRUE_PARSER_BASE_URL` | same as `GRUE_BASE_URL` | endpoint for the parser model |
| `GRUE_RUN_TIMEOUT` | `1800` | per-run wall-clock limit, seconds |
| `GRUE_MANUAL_LLM_SPANS` | unset | `1` = no OpenAIIntegration, `gen_ai.chat` spans built by hand |
| `GRUE_SENTRY_DSN` | unset | unset = Sentry is a no-op. The generic `SENTRY_DSN` is ignored on purpose |
| `SENTRY_ENVIRONMENT` | `grue-experiments` | Sentry environment |
| `GRUE_MOCK_LATENCY_MS` | `0` | fake latency for the mock model |

Keys and DSNs only ever come from the environment. Nothing is written to disk.

## Variants

All flags off is the **baseline**: a naive first attempt. Every observation
stays in the history forever, tools are `send_command`, `look`, `inventory`.

| flag | preset | change |
|---|---|---|
| `--notes` | `notes` | adds `read_notes` / `write_notes`, history cut to the last 8 turns + notes |
| `--loop-detect` | `loop` | same command 3x with an unchanged world hash -> system nudge |
| `--map` | `map` | adds `get_map` (room graph built from location changes) |
| `--planner-parser` | `planner` | the main model calls `act(intent)`; a parser model turns it into a 1-3 word command |
| `--grounded` | | with `--planner-parser`: the parser also sees Jericho's valid actions (a hint) |
| `--budget` | | at most 3 tool calls run per turn (the rest get a "Not run" reply), `max_tokens` 512 |
| `--hints` | | general text-adventure advice appended to the system prompt (a hint, not a fix) |
| `--explore` | | after every move and `look`, list the directions not yet tried from the current room; `get_map` shows the same |
| | `all-fixes` | `--notes --loop-detect --map` |
| | `all-fixes+budget` | `all-fixes` + `--budget` |
| | `all-fixes+budget+hints` | `all-fixes+budget` + `--hints` |
| | `all-fixes+budget+hints+explore` | `all-fixes+budget+hints` + `--explore` |

Flags combine. The variant label is built from the flags (`notes+loop+map`), so
`--variant custom --notes --map` and `--variant notes --map` group together.

`look` and `inventory` do not cost moves: they run on a saved game state that is
restored afterwards (`env.get_state` / `env.set_state`).

## Commands

```bash
# offline smoke test
GRUE_BASE_URL=mock GRUE_MODEL=mock-7b python agent.py --max-turns 20

# see the span tree without sending anything
GRUE_BASE_URL=mock GRUE_MODEL=mock-7b python check_tracing.py --turns 3
GRUE_BASE_URL=mock GRUE_MODEL=mock-7b python check_tracing.py --manual --planner-parser

# one baseline run against Ollama, traced
export GRUE_SENTRY_DSN=...       # from your Sentry project settings
GRUE_BASE_URL=http://localhost:11434/v1 GRUE_MODEL=qwen2.5:7b \
  python run_experiment.py --variant baseline --runs 1 --max-turns 80 --seed 0

# same run, gen_ai.chat spans built by hand
GRUE_MANUAL_LLM_SPANS=1 GRUE_BASE_URL=http://localhost:11434/v1 GRUE_MODEL=qwen2.5:7b \
  python run_experiment.py --variant baseline --runs 1 --max-turns 80 --seed 0

# a comparison
for v in baseline notes loop map all-fixes; do
  python run_experiment.py --variant $v --runs 5 --max-turns 80 --seed 100
done
GRUE_PARSER_MODEL=llama3.2:3b python run_experiment.py --variant planner --runs 5 --seed 100

python analyze.py --failures
```

Run `i` uses Jericho seed `seed + i`, so the same run index meets the same
dwarves in every variant.

## What lands where

- `runs/<run_id>.jsonl`: one line per turn (tool calls, args, results, tokens,
  latency, score, moves, location, state_changed, parser_rejected, loop flags,
  history size, the assistant's text).
- `runs/<run_id>.summary.json`: final score, points gained, tokens (also per
  model), wall time, model calls, loops, nudges, parse errors, tool errors, end reason.
- Sentry: one trace and one Conversation per run (`gen_ai.conversation.id` =
  run id), one root span per turn:

```
turn N                          sentry.op = agent.turn
└── invoke_agent GRUE           gen_ai.invoke_agent   grue.turn, grue.history_chars, grue.score, grue.moves
    ├── chat <model>            gen_ai.chat           tokens, messages (auto or manual)
    └── execute_tool <tool>     gen_ai.execute_tool   grue.state_changed, grue.score_delta,
        │                                             grue.parser_rejected, grue.repeat_count, ...
        └── chat <parser>       planner/parser mode only
```

## Notes on Sentry SDK 3.x

- 3.x streams spans and has no `start_transaction`. A span started with
  `parent_span=None` is the root of its own unit; GRUE starts one per turn.
- `send_default_pii` and `OpenAIIntegration(include_prompts=...)` no longer
  exist in 3.x (passing them raises). Prompts and outputs are controlled by
  `data_collection={"gen_ai": {"inputs": True, "outputs": True}}`, which is
  the 3.x default. `tracing.py` picks the right options for 2.x or 3.x.
- The auto-instrumented chat span still records prompts under
  `gen_ai.request.messages` / `gen_ai.response.text`; the manual one uses
  `gen_ai.input.messages` / `gen_ai.output.messages`.
- Advent starts at 36 points. Use `points_gained`, not `final_score`, when
  comparing runs.
