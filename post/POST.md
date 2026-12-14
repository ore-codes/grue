---
title: my agent found the magic word, said it, and teleported itself out of the cave
published: false
tags: devchallenge, sentrychallenge, ai, opensource
---

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02).*

On turn 67 of game 110, my agent was standing in the Debris Room of Colossal Cave. It was holding a lit brass lantern, a set of keys, a wicker cage, a black rod with a rusty star on the end, a bottle and some food. It had unlocked the steel grate on its own. It was further underground than any of the 109 games before it.

A note on the wall said *"Magic word XYZZY."*

The model wrote: *"Let's try using it to see if it does anything interesting."*

It did. It sent the agent straight back to the brick building on the surface, where the game began. The agent spent its last 13 turns in that building, examining the sewer pipes, and it never said the word again.

Sentry has the whole thing, span by span. This post is about how I got there: 130 traced games, two models, nine versions of the agent, and four bugs that the final scores would never have shown me.

## What I Built

**GRUE** is an AI agent that plays *Colossal Cave Adventure*, the 1976 game that started the text adventure genre. There are no graphics. You type `take lamp` or `north`, and the game answers in prose. The name comes from the grue, the monster that eats you in the dark in Zork. It's a nod to the genre; Colossal Cave doesn't actually have one.

The setup:

- The game runs inside [Jericho](https://github.com/microsoft/jericho), a Python harness for text adventures, using Graham Nelson's Inform port of the 350-point version. It gives me the score, the player's location and a save/restore of the world state.
- The agent gets six tools: `send_command`, `look`, `inventory`, `read_notes`, `write_notes` and `get_map`. Only `send_command` moves the world; `look` and `inventory` are free peeks.
- It runs two models through the same OpenAI-compatible client:
  - **local:** `qwen2.5:7b` on Ollama, on an M4 MacBook Pro
  - **hosted:** `qwen/qwen-2.5-72b-instruct` on OpenRouter (served by DeepInfra), at $0.36 input / $0.40 output per million tokens
- Every game is capped at 80 turns, and every variant runs 10 seeded games so the comparison is fair.

The game gives you 36 points for turning up, so every score below is *points gained*: the final score minus 36.

My question going in was simple: on points per dollar, can a small open-weight model on a laptop compete with a 72B model in the cloud?

The answer turned out to be that neither of them could score at all. The traces explain why.

## Demo

{% embed https://youtu.be/vn7yTBXvt5Y %}

Two minutes, all of it live Sentry: the token ceiling, the crash, the 347-call burst, the XYZZY game and the span where the agent teleports itself back to the surface, then the turn where it finally walks down into the Hall of Mists for 25 points.

GRUE also has its own trace viewer, a single HTML file with all 130 games in it: `viewer/index.html` in the repo.

## Code

{% github ore-codes/grue %}

- `agent.py`: the agent loop, the tools and every fix as a flag
- `tracing.py`: the Sentry setup and the span helpers
- `run_experiment.py`: runs a variant 10 times
- `analyze.py`: builds the results table from the run logs
- `viewer/`: a self-contained replay of any run, transcript next to waterfall

The game file is not redistributed; a script fetches it from the IF Archive.

## How I Traced My Agent with Sentry

The agent is Python, on `sentry-sdk` 3.1. The OpenAI integration catches every model call automatically; I added the agent and tool spans by hand.

```text
agent.turn                       one turn of the game (a root span in SDK 3.x)
└─ gen_ai.invoke_agent           grue.turn, grue.history_chars, grue.variant
   ├─ gen_ai.chat                model call: messages, tokens, latency (automatic)
   └─ gen_ai.execute_tool        one per tool call
        grue.location, grue.score_delta, grue.state_changed,
        grue.parser_rejected, grue.repeat_count, grue.loop_detected
```

Three choices made the traces useful.

**Every game is one Sentry Conversation.** `set_conversation_id(run_id)` at the start of each game, so a whole playthrough reads top to bottom like a transcript.

**The game's own state goes on the tool span.** A tool call that "succeeded" tells you nothing in a text adventure. The parser answers *"I don't know the word 'use'"* with a perfectly healthy return value. So every `execute_tool` span records whether the world actually changed, whether the parser rejected the command, and what the score did. Those three attributes found almost every bug in this post.

**Every variant is its own release.** `grue@0.1.0+notes+loop+map` and so on, so one filter in Sentry compares versions of the agent.

In SDK 3.x, `send_default_pii` and the integration's `include_prompts` flag are gone. Prompt and response capture is now `data_collection={"gen_ai": {"inputs": True, "outputs": True}}`.

## What the Traces Showed

### 1. the ceiling nobody told me about

The first ten local games all ended on the turn cap with zero points. They looked like ten slow games.

The `chat` spans said otherwise. `gen_ai.usage.input_tokens` climbed every turn, then flattened at about 4,095 from around turn 55 and stayed there. Meanwhile `grue.history_chars` on the agent span kept growing, from 719 characters to 29,201.

In other words, I was sending more and more, and the model was reading the same amount.

Ollama's default context window on that machine is 4,096 tokens. Its own log says so (`default_num_ctx=4096`), and the server starts with `--context-shift --keep 4`. When the prompt overflows, it keeps the first four tokens and quietly drops everything after them. That includes the system prompt and the rules for calling tools. No error, no warning. 108 requests went through truncated.

You can see the moment it happens. In seed 0, the model calls a tool on most turns up to turn 60. From turn 61 it barely calls any. It just writes paragraphs about the forest.

The odd part: the prompt attribute on the span still holds the full prompt. Sentry records what I sent, not what the model saw. Only the token count gives it away.

![Max input tokens per model call for one local game: a straight climb, then a flat line at 4,096](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/a-token-ceiling.png)
*Input tokens per call, local seed 0. They climb every turn until turn 55, then sit at 4,041-4,095 for the rest of the game.*

### 2. the same bug, but loud

The hosted 72B model has a context window of 32,767 tokens at its provider, so it shouldn't have this problem.

It had it worse. Nine of its ten games crashed:

```text
Error code: 400 - Upstream error from DeepInfra:
Requested input length 47336 exceeds maximum input length 32767
```

Same root cause: a history with no limit. The local model failed silently, and the hosted model failed loudly, as a Sentry issue linked to the trace it came from. Two symptoms that look nothing alike, and one bug underneath them.

![Sentry issue GRUE-1: BadRequestError, requested input length 35484 exceeds maximum input length 32767](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/e-bad-request.png)
*GRUE-1: 15 events, every one a hosted game that asked for more context than the model has.*

### 3. the tool calls that weren't

Some hosted turns had assistant text like this and no tool span at all:

```text
!function_call:{"id": "call_…", "call": "send_command", "arguments": {"command": "go north"}}
```

The model was writing tool calls as text instead of making them. It happened in all 10 hosted games and none of the local ones, and it spread: once a fake call was in the history, the model copied it. A missing `execute_tool` span is easy to miss in a log and very easy to see in a waterfall.

None of my fixes touched this one. It's in every hosted game of every version, 40 out of 40.

![Hosted seed 2, turn 12: the reply contains four !function_call lines as text, and only one execute_tool span exists](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/d-fake-tool-call.png)
*Four tool calls written as text. One real `execute_tool` span. The other three never happened.*

### 4. "I don't know the word 'use'"

31% of the local model's commands and 51% of the hosted model's were rejected by the game's parser. Filter the spans on `grue.parser_rejected:true` and the agent's whole vocabulary problem falls out:

- `use lamp`, three turns in a row. Colossal Cave has no USE verb.
- `take keys lamp food`. The parser stops after the keys.
- `shine lamp into slit`, four times.

Every one of those spans returned without an error.

![Explore, spans where grue.parser_rejected is true, grouped by command: examine all 341, enter building 118, examine building 97](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/c-parser-rejected.png)
*Every rejected command across the games, grouped. `examine all` alone: 341.*

### fixing it, one change at a time

I added each fix as a flag and reran 10 games after each one.

| variant | model | points | tokens / run | latency / turn | rejected | games that finished |
|---|---|---|---|---|---|---|
| baseline | 7B local | 0 | 199,968 | 6.8 s | 30.6% | 10 / 10 |
| + notes (last 8 turns + a notepad) | 7B local | 0 | 72,378 | 7.3 s | 24.6% | 9 / 10 |
| + loop nudge + map tool | 7B local | 0 | 80,126 | 4.2 s | 23.2% | 9 / 10 |
| baseline | 72B hosted | 0 | 295,306 | 23.5 s | 40.8% | 0 / 10 |
| + notes + loop + map | 72B hosted | 0 | 277,009 | 30.1 s | 32.5% | 3 / 10 |

The notes fix cut tokens per local game by 64% and the ceiling was gone. Good.

Then the hosted crash came back. Six of ten games, same 400, with the notes window in place. The window trims the history *between* turns, so how was the prompt still too big?

### 5. 347 tool calls in one breath

The answer was in one waterfall. Turn 70 of hosted seed 0: a single `chat` span, and under its agent span, **348 children**.

One model response. 347 tool calls. Sentry's panel for that one call says it all: 4.96 minutes, *"2414% slower than avg"*, 6.5K tokens in and 16K out (the output cap), context 70% full.

And what was it calling? `examine all`. Three hundred and thirty-eight times. Every one got the same answer:

```text
You can't use multiple objects with that verb.
```

It never read a single reply. Seven of the ten hosted games had a turn with more than 60 calls, and the biggest burst of all, 350 calls on seed 9, never even arrived in Sentry; that game crashed on the very next request. All those results went into the eight-turn window, and the next prompt went over the limit.

The notes fix limited *turns*. Nobody had limited *calls*. Ironically, it had treated a symptom of the very bug it was written for.

The local model does it too, just rarely. Once the budget below was in, two local games had 267 and 343 calls skipped. The same runaway pattern was behind the 35-minute timeouts in earlier local games: the model generating past its own context while Ollama shifted the window to let it.

![Trace waterfall, turn 70: invoke_agent with 348 children; the chat span took 4.96 minutes, 2414% slower than average, 6.5K in and 16K out](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/f-burst.png)

### the budget

Fix five: run the first three tool calls of a response and answer the rest with *"Not run: only 3 actions per turn."* Every call still needs an answer, or the next request is invalid. Cap the output at 512 tokens.

| variant | model | points | games that finished | latency / turn | rejected | cost / game |
|---|---|---|---|---|---|---|
| all fixes | 72B hosted | 0 | 3 / 10 | 30.1 s | 32.5% | $0.101 |
| all fixes + budget | 72B hosted | 0 | **10 / 10** | **7.7 s** | **14.4%** | $0.117 |
| all fixes + budget | 7B local | 0 | **10 / 10** | 8.5 s | 25.1% | $0.002* |

\* Local cost is electricity: 35 W for the run's wall-clock time at $0.30/kWh. The wattage is my estimate, not a measurement, and the hardware isn't counted.

Every game finished. Latency per turn fell by 75%. The hosted model skipped between 22 and 162 calls per game, so the burst never went away; the budget just stopped it doing damage.

Cost per game went *up* slightly, because games now last all 80 turns instead of crashing at turn 30.

And the score was still zero. One hundred games, every infrastructure bug fixed, zero points. The furthest any of them got was the grate at the cave entrance, and none of them opened it.

### what was left

I also tried splitting the agent into a planner and a small parser model (`qwen2.5:1.5b`) that turns plans into commands. It made rejections *worse*, 43.7%, because the small model invents commands too. Grounding the parser in Jericho's list of valid actions brought rejections down to 22.2%. Still zero.

`grue.score_delta` was 0 on every `execute_tool` span in 100 games. What was left was planning, and no fix to the plumbing touches that: get the keys, get the lamp, find the grate, unlock it, go down. No game put those five steps together.

So I gave the agent a hint, and I'm labelling it as one. A paragraph of general adventure advice in the system prompt: carry a light, try keys on locked things, go down as well as north. Nothing about this game, no grate, no cave.

Ten hosted games. Every one picked up the keys. Two found the grate. The hint also got used a bit too eagerly: one game tried `unlock well house with keys`, another `unlock sewer pipes with keys`.

And seed 9 went down.

```text
t36  south                  → Outside Grate
t37  unlock grate with keys → You unlock the steel grate.
t39  open grate             → You open the steel grate.
t40  down                   → Below the Grate
t65  west                   → In Debris Room
                              A note on the wall says, "Magic word XYZZY."
t66  take rod               → Taken.
t67  XYZZY                  → Inside Building
```

The first 25 points in this game are in the Hall of Mists, four moves west and down from the Debris Room. I checked it against the game's own walkthrough. The agent had the lamp lit. It had the cage. It was four moves away.

In Sentry, turn 67 is one `execute_tool` span: `grue.location` goes from *In Debris Room* to *Inside Building*, `grue.score_delta` is 0, and the next thirteen turns are the agent looking at pipes.

The same hint on the local 7B model got exactly one game as far as the grate. Seed 3 had the keys in its pocket and stood outside the locked grate typing `look grate`. Four times. The hint it had been given literally says *unlock <thing> with <key>*.

It never did. Across the ten local games, 367 of 779 turns were the model writing about what it would do without calling a single tool. I gave it advice. It agreed with the advice.

![Sentry Conversation view: take rod, then the agent reads the note and calls send_command XYZZY, then says it ended up inside the building](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/g-xyzzy-conversation.png)

![The XYZZY tool span's attributes: grue.command XYZZY, grue.location Inside Building, score_delta 0](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/h-xyzzy-attributes.png)

### 6. one more fix, and the first points

So I went back to the traces one last time and asked a narrower question: when the agent wanders, where does it go?

Back. It goes back. The rejected-command table is full of `enter building`, `examine building`, `leave building`. The XYZZY game spent its last thirteen turns in a well house it had already seen twice. The agent wasn't exploring; it was revisiting.

So the fix is boring. The game wrapper now remembers every direction tried from every room, including the ones that went nowhere. With `--explore`, every reply from the game ends with one extra line:

```text
[In Debris Room. Directions not tried from here yet: north, south, up, down, in, out]
```

It doesn't say which direction is right. It says which ones are untested, which is true in any text adventure. Everything else matched the XYZZY run.

Ten hosted games. Three of them scored.

```text
seed 0, turn 48   down   → In Hall of Mists   36 → 61
seed 2, turn 57   down   → In Hall of Mists   36 → 61
seed 4, turn 66   down   → In Hall of Mists   36 → 61
```

Those are the only three spans in the whole experiment where `grue.score_delta` is above zero. One query in Explore, `grue.score_delta > 0`, three rows.

The rejection rate fell too, from 13.5% to 1.6%. That's partly because directions are commands the parser always understands. Mostly it's because the agent stopped trying to `examine` its way out of things.

![The scoring span: send_command down, grue.location In Hall of Mists, score_before 36, score_after 61, score_delta 25](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/m-first-points.png)

And then, because this is still a 72B model, seed 0 found a new way to waste time. Standing on the East Bank of the Fissure, it worked through the list like a checklist: `north`, `south`, `west`, `northeast`, `northwest`, `southeast`, `southwest`, `up`, `down`, `in`, `out`. Thirteen turns. `grue.untried_exits` goes 11, 10, 9 … 0, and apart from one step east and straight back, it never leaves the bank. I gave it a list of doors and it knocked on every one, including the ones that were plainly walls.

### the numbers that matter

| | 7B local | 72B hosted |
|---|---|---|
| games played | 80 | 50 |
| games that scored | 0 | 3 (all with `--explore`) |
| tokens per game (best variant) | 72,378 | 266,262 |
| cost per game (best variant) | ~$0.0015 in electricity | $0.096 |
| total spend | ~$0.10 in electricity | ~$5.60 |
| points per dollar | 0 | 78 (explore runs only; 0 for every other version) |

For 120 games points per dollar was zero for both models, and the comparison I set out to make didn't exist. What Sentry gave me instead was a list of the ways an agent can look busy while going nowhere. Most of them were bugs I could fix. The last one was the agent itself, and the fix for that came from the same place as all the others: a trace that showed it going back to the building again.

## Traces and Screenshots

The screenshots above are the individual moments. These are the whole experiment, from Sentry's AI Agents pages, taken before the last ten games.

![Agents overview: 8,355 agent runs, 14,442 tool calls, $4.48 estimated cost](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/i-agents-overview.png)

**Agents overview.** Every turn of every game is an agent run. Sentry worked out the cost from the token counts; I didn't send it.

![Model details: 19.98M tokens; qwen2.5:7b 5.9K requests at 6.63 s average; qwen-2.5-72b 2.4K requests at 11.83 s average and $4.48](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/j-models.png)

**Models.** Both models side by side, plus the small 1.5B model the planner-parser version used to turn plans into commands (356 calls). The local model shows no cost, because there wasn't one.

![Tool details: 14,486 tool calls; the tool errors are tools the model made up, such as examine stream, look around and search forest](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/k-tools.png)

**Tools.** The "tool errors" here aren't crashes. They're tools that don't exist: the model called `examine stream` as if it were a function.

![Average model-call time grouped by release, one release per version of the agent](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/l-releases.png)

**Releases.** Each version of the agent is its own release (`grue@0.1.0+notes+loop+map…`), so one group-by compares all nine. Local and hosted calls are mixed in here, so read it as a rough guide.

![Turn 62 of a local game: invoke_agent with a chat span under it and no execute_tool span; 4K tokens in, 29 out](https://raw.githubusercontent.com/ore-codes/grue/main/post/shots/b-no-tools.png)

**A turn with no tool call.** From turn 61 to 80 of the first local game, every turn looks like this: 4K tokens in, a few words out, nothing done.

## Bonus

**Conversations.** Every game is a single Sentry Conversation, `gen_ai.conversation.id` set to the run id. 130 of them. The XYZZY game reads like a short story with a very bad ending.

**Broken tool calls.** Three kinds, all invisible in the final score:
- calls written as text (`!function_call:…`) that never became spans, in all 10 hosted baseline games
- a call to a tool that doesn't exist (`examine stream`, hosted seed 0, turn 21), which the tool span records as `Error: Unknown tool`
- 347 calls in one response, 338 of them the same rejected `examine all`

**Wasted tokens.** Two kinds. The local model was billed (in electricity) for context it never saw: from turn 55 every prompt was cut to 4,096 tokens on the way in. The hosted model paid for 16,384 output tokens of `examine all`. The notes fix took local tokens per game from 199,968 to 72,378.

The grate is still open, by the way. Seed 9 left it that way.
