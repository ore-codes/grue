# GRUE

An AI agent that plays *Colossal Cave Adventure*, the 1976 text adventure, with every model call and tool call traced in [Sentry Agent Tracing](https://docs.sentry.io/product/insights/ai/agents/).

GRUE runs the game in [Jericho](https://github.com/microsoft/jericho) and lets a language model play it through six tools. It compares a small open-weight model on a laptop (`qwen2.5:7b` on Ollama) with a large hosted one (`qwen-2.5-72b-instruct` on OpenRouter). Each fix the traces pointed to is a flag, so every version of the agent can be rerun and compared.

The write-up is on DEV: [My agent found the magic word, said it, and teleported itself out of the cave](https://dev.to/quodline/my-agent-found-the-magic-word-said-it-and-teleported-itself-out-of-the-cave-2la4). Two-minute demo, all in Sentry: [youtu.be/vn7yTBXvt5Y](https://youtu.be/vn7yTBXvt5Y).

## what the traces found

130 games, 2 models, 9 versions of the agent, 10 seeded games each. The first 120 scored nothing; with `--explore`, 3 of 10 hosted games scored their first 25 points.

| failure | how it showed up in Sentry | fix |
|---|---|---|
| Ollama silently cut every prompt to 4,096 tokens | input tokens on `gen_ai.chat` flatten at ~4,095 while `grue.history_chars` keeps growing | `--notes`: keep the last 8 turns plus a notepad |
| the hosted provider rejected prompts over 32,767 tokens | `BadRequestError` issues linked to their traces | `--notes` |
| tool calls written as text (`!function_call:{…}`) | assistant text with no matching `execute_tool` span | not fixed: it's in every hosted game of every version |
| commands the game doesn't understand (`use lamp`) | `execute_tool` spans with `grue.parser_rejected = true` | `--planner-parser`, `--grounded` |
| up to 350 tool calls in one model response | one `chat` span with hundreds of `execute_tool` spans under it | `--budget`: 3 calls per turn, 512 output tokens |
| the agent kept going back to rooms it had seen instead of trying new exits | rejected-command counts dominated by `enter building` / `examine building`; `grue.location` cycling between the same rooms | `--explore`: list the directions not yet tried from the current room |

Results for the main versions (full table in [`results/table.md`](results/table.md)):

| version | model | points | games finished | latency / turn | rejected | tokens / game | cost / game |
|---|---|---|---|---|---|---|---|
| baseline | 7B local | 0 | 10 / 10 | 6.8 s | 30.6% | 199,968 | $0.0016 |
| notes + loop + map | 7B local | 0 | 9 / 10 | 4.2 s | 23.2% | 80,126 | $0.0012 |
| + budget | 7B local | 0 | 10 / 10 | 8.5 s | 25.1% | 100,314 | $0.0020 |
| baseline | 72B hosted | 0 | 0 / 10 | 23.5 s | 40.8% | 295,306 | $0.107 |
| notes + loop + map | 72B hosted | 0 | 3 / 10 | 30.1 s | 32.5% | 277,009 | $0.101 |
| + budget | 72B hosted | 0 | 10 / 10 | 7.7 s | 14.4% | 322,377 | $0.117 |
| + budget + hints* | 72B hosted | 0 | 10 / 10 | 8.4 s | 13.5% | 315,850 | $0.115 |
| + budget + hints* | 7B local | 0 | 8 / 10 | 8.8 s | 14.3% | 102,439 | $0.0020 |
| + budget + hints* + explore | 72B hosted | **+25 in 3 / 10** | 10 / 10 | 5.0 s | 1.6% | 266,262 | $0.096 |

\* `--hints` adds general text-adventure advice to the system prompt. It's a hint, not a fix, and is reported separately.

No version scored a point. The fixes made the agent reliable, faster and cheaper per turn, but the planning gap remained. With hints, one hosted game unlocked the grate, went into the cave, found a note saying *"Magic word XYZZY"*, said it, and was teleported back to the surface, four moves from the first 25 points.

Local cost is electricity: 35 W for the game's wall-clock time at $0.30/kWh, set in [`pricing.json`](pricing.json). The wattage is an estimate, not a measurement, and the hardware isn't counted. Hosted cost uses OpenRouter's list price for the model ($0.36 / $0.40 per million input / output tokens, checked 13 December 2026).

## setup

Jericho runs on Linux and macOS. On Windows, use WSL.

```bash
python3 -m venv ~/grue-venv && source ~/grue-venv/bin/activate
pip install jericho "sentry-sdk[openai]" openai
python -m spacy download en_core_web_sm
python fetch_game.py              # downloads Advent.z5 from the IF Archive and checks it
```

Tested with Python 3.12, jericho 3.3.1, sentry-sdk 3.1.0 and openai 3.68.0.

**Sentry:** create a Python project, then

```bash
export GRUE_SENTRY_DSN=...        # from the project's settings
```

GRUE reads only `GRUE_SENTRY_DSN` and ignores the generic `SENTRY_DSN`, so its DSN can't leak into other apps on the same machine. Without it, tracing is off.

**A local model** with [Ollama](https://ollama.com):

```bash
ollama pull qwen2.5:7b
ollama pull qwen2.5:1.5b          # only for --planner-parser
```

**A hosted model** through any OpenAI-compatible endpoint, for example OpenRouter:

```bash
export GRUE_BASE_URL=https://openrouter.ai/api/v1
export GRUE_MODEL=qwen/qwen-2.5-72b-instruct
export GRUE_API_KEY=...           # your OpenRouter key
```

## running it

```bash
# no model needed: a deterministic mock, to check everything is wired up
GRUE_BASE_URL=mock GRUE_MODEL=mock-7b python agent.py --max-turns 20

# print the span tree Sentry would receive, without sending anything
GRUE_BASE_URL=mock GRUE_MODEL=mock-7b python check_tracing.py --turns 3

# one traced game against Ollama
python agent.py --max-turns 80

# 10 games of one version
python run_experiment.py --variant baseline --runs 10 --max-turns 80 --seed 0
python run_experiment.py --variant all-fixes+budget --runs 10 --max-turns 80 --seed 0

# any mix of flags
python run_experiment.py --variant custom --notes --loop-detect --map --budget --runs 10 --seed 0

# the results table, and a report of failures found in the logs
python analyze.py --failures

# the replay viewer: transcript next to a Sentry-style waterfall
python viewer/build.py            # writes viewer/index.html, open it in a browser
```

Game `i` of a batch uses Jericho seed `seed + i`, so every version meets the same game.

## versions of the agent

| flag | preset | what it changes |
|---|---|---|
| (none) | `baseline` | full history kept forever; tools `send_command`, `look`, `inventory` |
| `--notes` | `notes` | `read_notes` / `write_notes`; history cut to the last 8 turns plus the notes |
| `--loop-detect` | `loop` | the same no-op command 3 times in a row gets a nudge |
| `--map` | `map` | `get_map`: a room graph built from where the agent has been |
| `--planner-parser` | `planner` | the main model states an intent; a small parser model turns it into a command (`GRUE_PARSER_MODEL`) |
| `--grounded` | | the parser also sees Jericho's list of valid actions (a hint) |
| `--budget` | | at most 3 tool calls run per turn, 512 output tokens per model call |
| `--hints` | | general text-adventure advice in the system prompt (a hint) |
| `--explore` | | after each move and `look`, list the directions not yet tried from this room |
| | `all-fixes` | `--notes --loop-detect --map` |
| | `all-fixes+budget` | `all-fixes` plus `--budget` |
| | `all-fixes+budget+hints` | `all-fixes+budget` plus `--hints` |
| | `all-fixes+budget+hints+explore` | `all-fixes+budget+hints` plus `--explore` |

`look` and `inventory` don't use up moves: they run on a saved copy of the game state.

The game starts you on 36 points, so results use `points_gained`, the final score minus 36.

## what Sentry receives

Each game is one Sentry Conversation (`gen_ai.conversation.id` is the run id), with one root span per turn. Each version is its own release, `grue@0.1.0+<version>`, in the environment `grue-experiments`.

```text
agent.turn
└─ gen_ai.invoke_agent        grue.turn, grue.history_chars, grue.tool_calls_requested, grue.tool_calls_skipped
   ├─ gen_ai.chat             model call: messages, tokens, latency
   └─ gen_ai.execute_tool     one per tool call: grue.location, grue.score_delta, grue.state_changed,
      │                       grue.parser_rejected, grue.repeat_count, grue.loop_detected
      └─ gen_ai.chat          the parser model, with --planner-parser
```

The attributes on `execute_tool` carry the game's own state, because a tool call that returns without an error says nothing in a text adventure: the parser answers *"I don't know the word 'use'"* with a perfectly healthy result.

More detail, including every environment variable and notes on sentry-sdk 3.x, is in [`README_DEV.md`](README_DEV.md).

## files

| file | what it does |
|---|---|
| `agent.py` | the agent loop, the tools, every version as a flag |
| `game.py` | the Jericho wrapper: score, location, parser rejections, the room map |
| `tracing.py` | all the Sentry code |
| `run_experiment.py` | runs one version N times |
| `analyze.py` | writes `results/table.md`, `results/runs.csv` and `results/failures.md` |
| `check_tracing.py` | prints the span tree, sends nothing |
| `mock_llm.py` | an offline mock model |
| `fetch_game.py` | downloads and checks the game file |
| `pricing.json` | token prices for hosted models, watts and $/kWh for local ones |
| `viewer/` | the replay viewer |
| `runs/` | one `.jsonl` log and one summary per game |

## the game file

GRUE plays `Advent.z5`, Graham Nelson's Inform port of the 350-point *Colossal Cave Adventure* (release 9 / 060321), from the [IF Archive](https://www.ifarchive.org/). The port carries no explicit licence, so it isn't included here; `fetch_game.py` downloads it and checks its SHA-256. The original game by Will Crowther and Don Woods was later released under a BSD licence as [Open Adventure](https://gitlab.com/esr/open-adventure).

The name comes from the grue, the monster in the dark in *Zork*. *Colossal Cave* doesn't have one.

## licence

MIT, see [`LICENSE`](LICENSE). This covers GRUE's own code only: the game file is not part of it, and the viewer's font, Cascadia Mono, is under the SIL Open Font License ([`viewer/fonts/OFL.txt`](viewer/fonts/OFL.txt)).
