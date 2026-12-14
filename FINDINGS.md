# GRUE: what the baseline traces showed

These are working notes for the post. The numbers come from `runs/` on the experiment machine and `analyze.py`.

## Baseline (no fixes), 10 runs per model, 80-turn cap, seeds 0-9

| model | points gained | avg turns completed | tokens / run | how runs ended |
|---|---|---|---|---|
| qwen2.5:7b (local, Ollama) | 0 in all 10 runs | 80 | ~200,000 | all hit the turn cap |
| qwen-2.5-72b-instruct (OpenRouter) | 0 in all 10 runs | 34 (19-77) | ~295,000 | 9 crashed with BadRequestError, 1 timed out |

Advent gives 36 points at start, so "points gained" is the score minus 36.

## Failure 1: silent truncation at 4,096 tokens (local)

- **Trace clue:** on the `chat qwen2.5:7b` spans, `gen_ai.usage.input_tokens` climbs every turn and then flattens at 4,0xx from about turn 55. Meanwhile `grue.history_chars` on `invoke_agent` keeps growing, from 719 to 29,201 characters (x40).
- **Cause:** Ollama's default context window (`num_ctx`) is 4,096 tokens. Anything longer gets cut from the front, without an error. The front holds the system prompt and the first game text.
- **Effect:** in seed 0, the model calls a tool on most turns up to turn 60. From turn 61 to 80 it calls almost none and just writes prose. 9 of 10 runs hit the ceiling. Seed 9 never did: it peaked at 2,222 input tokens because 77 of its 80 turns were prose with no tool call, so there was little history to grow.
- **Twist for the post:** the `gen_ai.request.messages` attribute on the span still contains the full prompt, because Sentry records what was sent, not what the model saw. The token count gives it away.

**Screenshots:**
- (a) Agents → LLM Calls for `baseline-qwen2.5_7b-s0-b068bcc4`, sorted by time, showing input tokens flattening at ~4,095.
- (b) The trace for turns 60-64, with `invoke_agent` spans that have a chat span but no `execute_tool` children.

## Failure 2: commands the parser rejects (local)

- **Trace clue:** `execute_tool send_command` spans with `grue.parser_rejected = true` and `grue.state_changed = false`, repeated.
- **Examples:**
  - `use lamp` x3: "I only understood you as far as wanting to use." This is seed 2, turns 24-26. Advent has no USE verb.
  - `take keys lamp food`: "I only understood you as far as wanting to take the set of keys." Seed 2, turns 8-9.
  - `shine lamp into slit` x4. Seed 0, turns 53-60.
- **Rates:** 31% of local commands and 51% of hosted commands were rejected.

**Screenshot:** (c) a span list filtered to `grue.parser_rejected:true` for one run, or the trace waterfall for seed 2, turns 24-26.

## Failure 3: the missing span (hosted)

- **Trace clue:** on an `invoke_agent` turn, the assistant text says `!function_call:{"id": "call_…", "call": "send_command", "arguments": {"command": "go north"}}`, but the turn has no matching `execute_tool` span. The model wrote a tool call as text instead of making one.
- **Frequency:** it happens in all 10 hosted runs and none of the local ones. It snowballs: once fake calls are in the history, the model imitates them. Seed 4 had them on turns 12 and 14-19, and then the API rejected the request (BadRequestError, captured as a Sentry issue linked to the trace). The exact error text is in the seed-0 debug rerun below.
- **Never fixed:** text tool calls appear in 10 of 10 hosted games in every version (baseline, notes+loop+map, +budget, +hints), 40 of 40. No fix targeted it.
- **A false lead I checked:** the detector flagged "I've taken the keys, food, lamp and bottle" with no take call that turn. Replaying the commands in Jericho showed the items really were in the inventory from earlier turns. The claim was true, so this was not a missing span.

**Screenshots:**
- (d) The seed-2 turn-12 trace: chat span output showing the `!function_call` text, next to one real `execute_tool send_command` (`go outside`).
- (e) The BadRequestError issue in Sentry, with its trace link.

**Ollama's own log confirms it** (`/opt/homebrew/var/log/ollama.log`):
- `msg="vram-based default context" total_vram="11.8 GiB" default_num_ctx=4096`
- The llama-server start-up line includes `-c 4096 ... --context-shift --keep 4`. When the prompt overflows, it keeps only the first 4 tokens and drops the rest, system prompt and tool rules included.
- 108 requests are logged with `truncated = 1`.

## Failure 1b: runaway generation (local, notes variant, seed 3)

- Turn 35 was already strange: 24 tool calls and 405 s of latency. The turn-36 request then hung for 3 × 5 minutes, and the run ended with `model_error: APITimeoutError` after 35 minutes in total. The `chat` span shows the timeout, and the error is a Sentry issue.
- The Ollama log shows three `500 | 5m0s` requests (the client's 300 s timeout × 3 tries) and `slot context shift, n_keep = 4, n_discard = 2045` during generation. The model kept writing past the context window, and Ollama kept shifting the window so it could go on.
- **Cause:** the agent sets no `max_tokens`. This was left as is to keep the variants comparable; it's a candidate for a guardrail fix.

## The hosted crash, explained (debug rerun of seed 0)

`Error code: 400 - Upstream error from DeepInfra: Requested input length 47336 exceeds maximum input length 32767`

- The 72B model sends several commands per turn. The debug run made 250 game moves in 30 turns, and every tool result goes into the history, so the prompt passes the provider's 32k limit by turn 20-30.
- **Same root cause as Failure 1, opposite symptom:**
  - The local 7B fails *silently*: Ollama truncates at 4,096 tokens.
  - The hosted 72B fails *loudly*: the provider rejects the request, and Sentry captures it as an issue linked to the trace.
- This is the post's pivot: one bug (history with no limit) shows up as two different symptoms in the traces.

## Caveats checked by replaying the logs

- Not every hosted BadRequestError is proven to be the context limit.
  - Seed 1 crashed when its last logged request was only 9,604 input tokens.
  - But its turn 26 had **318 tool calls** and hit the 16,384-token output cap, so the next request would have been huge.
  - Only the seed-0 debug rerun has the exact error text.
- Hosted seed 0, turn 21, called a tool named `examine stream`, which doesn't exist. The tool span shows `Error: Unknown tool`.

## Also seen

- **Hosted parallel calls:** the 72B model fires 3-6 commands per turn without seeing the results in between (e.g. `send_command` x6 in one turn).
- **Local narration:** the 7B model answers the game ("What would you like to do?") instead of acting. About half its turns are text-only even before truncation.

## Fix runs (local qwen2.5:7b), 10 runs each, seeds 0-9

| variant | points gained | tokens / run | latency / turn | parser rejections | how runs ended |
|---|---|---|---|---|---|
| baseline | 0 | 199,968 | 6.8 s | 30.6% | all hit turn cap |
| notes | 0 | 72,378 (-64%) | 7.3 s | 24.6% | 9 cap, 1 APITimeoutError (seed 3) |
| notes+loop | 0 | 75,954 | 5.1 s | 34.0% | all hit turn cap |
| notes+loop+map | 0 | 80,126 | 4.2 s (-38%) | 23.2% | 9 cap, 1 APITimeoutError (seed 4, turn 65) |
| + planner (parser qwen2.5:1.5b) | 0 | 82,812 | 3.8 s | 43.7% | 9 cap, 1 APITimeoutError (seed 2) |
| + planner + grounded parser* | 0 | 83,822 | 7.3 s | 22.2% | 7 cap, 2 APITimeoutError (seeds 0, 7), 1 wall timeout (seed 3, 209k tokens) |

\* The grounded parser is given Jericho's list of valid actions, a hint the other variants don't get.

Source: `results/table.md`, written by `analyze.py`.

**What this shows:** the fixes made the agent cheaper and faster. The 4,096 ceiling is gone: tokens per run fell by about two thirds and latency per turn by up to 38%. But **not one of the 40 local runs scored a point.** Getting under the ceiling was necessary but not enough. The traces point to Failure 2 as the blocker: a quarter to a third of commands are still rejected by the parser, and the agent never gets underground. Across all 40 local runs, baseline and fixes, no run visited more than 6 rooms. Only one reached Outside Grate, the cave entrance, and none went through it. The first points in Advent (+25) are in the Hall of Mists, well inside the cave.

**Runaway generation happened twice:** notes seed 3, and notes+loop+map seed 4 at turn 65 (1,095 s run). Both are the same unbounded-`max_tokens` problem as Failure 1b.

**Planner results (2026-12-14):** splitting the work between a planner and a parser made rejections *worse* (43.7%). The 1.5B parser invents commands too. Grounding the parser in the valid-action list cut rejections to 22.2%, the lowest of any variant, but still earned 0 points. Planner runs also explored *less*: the furthest any of the 20 got was At Slit In Streambed. With grounding, runaway generation happened in 3 of 10 runs. **Total so far: 60 local runs, 0 points.** The 7B model doesn't fail because of bad commands alone. It never forms the plan to go underground.

## Failure 4: the burst. The notes fix didn't fix the hosted crash (hosted, all-fixes, 2026-12-14)

| variant | points | tokens / run | turns completed | how runs ended |
|---|---|---|---|---|
| hosted baseline | 0 | 295,306 | 33.5 | 9 BadRequestError, 1 timeout |
| hosted notes+loop+map | 0 | 277,009 (-6%) | 41.3 | 3 cap, 6 BadRequestError, 1 timeout |

- **The same 400 came back** in 6 of 10 runs: `Requested input length 33726 ... 43710 exceeds maximum input length 32767`. The notes window trims history *between* turns, so how could the prompt still go over 32k?
- **The traces answer it.** Each turn is one `chat` span, and under it, in the 72B runs, are bursts of `execute_tool` spans: **up to 350 tool calls in one model response** (s9: 350; s0: 347; s4: 332; s2: 327; s5: 319; s6: 318). Seven of 10 runs had a turn with more than 60 calls. The model sends many moves at once instead of one move and then reading the result. Seed 9 made 455 moves in 20 turns. All those results go into the 8-turn window, so the next prompt is over the limit. The window limits *turns*, not *calls*.
- **Same root cause as before, third symptom:** unbounded context. It shows up as silent truncation locally, a 400 error when hosted, and now a 400 again *after* the fix. The notes fix treated a symptom.
- No hosted run got into the cave either: 6 rooms at most, Outside Grate never reached.

## Fix 5: budget (max 3 tool calls per turn, max_tokens 512), 2026-12-14

The agent executes the first 3 tool calls of a response. Every other call gets the reply "Not run: only 3 actions per turn" (each call still needs a reply, or the next request is invalid). The main model's output is capped at 512 tokens. Spans get `grue.tool_calls_requested` and `grue.tool_calls_skipped`.

| variant | points | runs finishing 80 turns | latency / turn | rejections | tokens / run | cost / run |
|---|---|---|---|---|---|---|
| hosted notes+loop+map | 0 | 3 / 10 | 30.1 s | 32.5% | 277,009 | $0.101 |
| hosted + budget | 0 | **10 / 10** | **7.7 s (-75%)** | **14.4%** | 322,377 | $0.117 |
| local notes+loop+map | 0 | 9 / 10 | 4.2 s | 23.2% | 80,126 | $0.0012 |
| local + budget | 0 | **10 / 10** | 8.5 s | 25.1% | 100,314 | $0.0020 |

- **Reliability fixed:** none of the 20 budget runs crashed or timed out, compared with 7 of 10 hosted runs failing before. Tokens per run went *up* only because runs now last all 80 turns; per turn, hosted tokens fell from ~6.7k to ~4.0k.
- **Skipped calls per run (hosted):** 22-162. So the burst happens in every hosted run; the budget simply contains it.
- **The local model bursts too,** just not often: seeds 5 and 7 had 267 and 343 skipped calls. Those are the two runs that took ~1,400 s, the slowest runs in the batch. Before the budget, this pattern was the runaway timeout.
- **Still 0 points.** Over 100 runs across 2 models and 7 variants, the furthest the agent got was Outside Grate (1 hosted and 1 local run with budget). No run opened the grate.

## The real finding: 100 runs, 0 points

Every infrastructure failure the traces surfaced is now fixed: truncation, context overflow, the burst, runaway generation and parser rejections (down to 14%). The agent is reliable, cheaper per turn and faster, and it still doesn't play the game. What's left is planning: no run assembled keys + lamp + grate + "unlock grate" + "down". That isn't a tracing problem, and Sentry shows it plainly: `grue.score_delta` is 0 on every `execute_tool` span across 100 runs.

## Hints variant (all fixes + budget + general advice), hosted, 2026-12-14

The system prompt gets general adventure advice (carry a light, unlock locked things with keys, try down and enter, rephrase instead of repeating). It doesn't mention the grate or the cave. **This is a hint, not a fix,** and must be labelled that way.

- 10 of 10 hosted runs finished 80 turns. **Still 0 points.** All 10 took the keys, and 9 took the lamp (the tenth took it in a combined command my check missed).
- The hint got applied too widely: seed 4 tried `unlock well house with keys`, seed 6 `unlock sewer pipes with keys`.
- 2 runs reached Outside Grate. **Seed 9 got into the cave**, the first of 110 runs to do it:
  - t36 `south` → Outside Grate; t37 `unlock grate with keys` → "You unlock the steel grate."; t39 `open grate`; t40 `down` → Below the Grate.
  - t42 `take cage`; t65 `west` → In Debris Room, carrying the lit lamp, keys, cage, bottle and food. The room text reads: *A note on the wall says, "Magic word XYZZY."*
  - t66 `take rod`. The model's own words: "There is a note on the wall that says 'Magic word XYZZY'... Let's try using it to see if it does anything interesting."
  - **t67 `XYZZY` → Inside Building.** The magic word teleported it back to the surface, out of the cave. The first points (+25) are in the Hall of Mists, 4 moves from the Debris Room (`W`, `W`, `W`, `D` in the game's walkthrough, checked in Jericho).
  - t68-80: it wandered the building (`north`, `up`, `down`, `examine pipes`, `peer in pipes`) and never said XYZZY again. Saying it again would have taken it straight back.
- **Why this is the post's best trace:** it's a planning failure Sentry shows step by step. The `execute_tool` span for `XYZZY` shows `grue.location` going from In Debris Room to Inside Building, `grue.score_delta` = 0, and then 13 turns of no progress. The agent had every item it needed and teleported itself out.

## Hints variant, local qwen2.5:7b, 2026-12-14

- 10 runs, **0 points**. 8 finished 80 turns; seeds 5 and 7 hit the 30-minute timeout (about 26 s per turn, against 4-7 s for the others).
- Parser rejections fell from 25.1% (budget, no hint) to 14.3%. On the hosted model the same hint barely moved it (14.4% → 13.5%), because it was already low.
- Only **seed 3** reached Outside Grate (7 rooms, 53 moves). It held the keys and sent `look grate` four times, never `unlock grate with keys`, though the hint gives that exact pattern.
- **367 of 779 turns had no tool call at all** (seed 4: 60 of 80; seed 5: 58 of 67, 0 moves). The 7B model describes an action and stops. Advice doesn't fix that.
- Contrast for the post: the same hint got the 72B model into the cave (seed 9) and the 7B model only to the gate.

## Fix 6: explore (untried directions), hosted, 2026-12-14

The game wrapper records every direction tried from each room, failed ones included. With `--explore`, every `send_command`/`look` reply ends with `[<room>. Directions not tried from here yet: ...]`, `get_map` shows the same, and the system prompt has one line telling the model to try one when unsure. Everything else is the hints run (notes, loop, map, budget, hints). This is general advice, not game knowledge: it never says which direction is right.

- **3 of 10 games scored +25** (36 → 61), each by `down` into the Hall of Mists: seed 0 at turn 48, seed 2 at turn 57, seed 4 at turn 66. These are the only spans in all 130 games with `grue.score_delta > 0` (Explore query, 14 days: count 3).
- Seed 0's route: t42 `down` (Below the Grate) → `west` Cobble Crawl → `west` Debris Room (took cage and rod) → `west` Sloping E/W Canyon → `west` Orange River Chamber → `west` Top of Small Pit → **t48 `down` Hall of Mists**.
- New failure: seed 0 then tried all 12 directions at East Bank of Fissure in a row (t50-t64, `grue.untried_exits` 11 → 0, location unchanged), then found Hall of the Mountain King at t67. The list turned into a checklist.
- All 10 finished 80 turns, 5.0 s per turn, 266,262 tokens per game on average, 16 parser rejections in total. Seed 7 made 228 moves (budget allows 3 per turn).
- analyze.py: $0.0963 per game, 4,953 ms per turn, **1.6% parser rejections** (lowest of any version; hints alone was 13.5%), 78 points per dollar. Mean points gained 7.5, median 0.
