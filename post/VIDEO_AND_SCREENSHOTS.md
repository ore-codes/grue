# Video plan and screenshot list (not part of the post)

## Sentry screenshots to take

Project `grue`, environment `grue-experiments`. Crop each one to the panel it's about. Judges score the Sentry UI, so these matter more than the viewer images.

| # | where in Sentry | what to show | run id / filter |
|---|---|---|---|
| a | Explore → Traces, or Agents → LLM calls | input tokens per call flattening at ~4,095 from about turn 55 | `baseline-qwen2.5_7b-s0-b068bcc4` |
| b | Trace waterfall | turns 60-64: `invoke_agent` with a chat span and no `execute_tool` under it | same run |
| c | Explore → Spans | spans filtered to `grue.parser_rejected:true`, showing `use lamp` three times | `baseline-qwen2.5_7b-s2-*`, turns 24-26 |
| d | Trace waterfall + span detail | assistant text with `!function_call:{…}` and only one real `send_command` | `baseline-qwen_qwen-2.5-72b-instruct-s2-*`, turn 12 |
| e | Issues | the BadRequestError "exceeds maximum input length 32767", with its trace link | any hosted baseline run |
| f | Trace waterfall | **the burst**: `invoke_agent` with 348 children, the column of `execute_tool` spans, and the chat span's panel (4.96 min, 2414% slower than avg, 16K out, context 70%) | `notes+loop+map-qwen_qwen-2.5-72b-instruct-s0-28dd078b`, turn 70. (Seed 9's 350-call turn 20 never reached Sentry.) |
| g | Agents → Conversations | **the XYZZY game**, turns 65-68: Debris Room, the note, `take rod`, `XYZZY`, Inside Building | `notes+loop+map+budget+hints-qwen_qwen-2.5-72b-instruct-s9-2463eda3` |
| h | Span detail | the `XYZZY` tool span's attributes: `grue.location` = Inside Building, `grue.score_delta` = 0 | same run, turn 67 |
| i | Dashboards → AI Agents → Overview | the whole experiment: LLM calls, tool calls, errors | last 7 days |
| j | Dashboards → AI Agents → Models | both models side by side: requests, latency, tokens, estimated cost (local shows no cost) | last 7 days |
| k | Dashboards → AI Agents → Tools | `send_command` counts and errors, `examine stream` as an unknown tool | last 7 days |
| l | Explore → Traces, grouped by release | `grue@0.1.0+…` releases side by side, one per variant | last 7 days |

The viewer images already in `viewer/shots/` can go in the post as extras, but they should not replace a-h.

## Demo video, about 90 seconds

The story in one line: **nine versions fail in ways Sentry makes visible, then the tenth scores.** Every shot is live Sentry UI except the first and last cards, because judges score the Sentry use.

No voice. Captions sit in a bar along the bottom of the frame, one at a time, short enough to read twice. 1440×900, so it matches the screenshots.

| # | time | on screen | motion | caption |
|---|---|---|---|---|
| 1 | 0:00-0:06 | Title card: the game's first line in green on black, "You are standing at the end of a road before a small brick building." | hold | An AI agent plays the first text adventure ever written. Sentry watches every call. |
| 2 | 0:06-0:16 | Explore chart from shot (a): max input tokens per call, local baseline s0 | hold, then a slow zoom on the flat line from turn 55 | The 7B model hit its 4,096-token window at turn 55. After that it was reading half a game. |
| 3 | 0:16-0:24 | Issue GRUE-1 (shot e) | scroll to the 35,484 > 32,767 line | The hosted model didn't go quiet. It crashed. 15 times. |
| 4 | 0:24-0:40 | Trace waterfall, hosted s0 turn 70 (shot f) | open the trace, then scroll down the column of `execute_tool` spans for ~8 s | 347 tool calls in one breath. 338 of them were "examine all". |
| 5 | 0:40-0:48 | Explore → Spans, `tags[grue.parser_rejected,boolean]:true`, grouped by command (shot c) | hold | Commands the game refused, counted. "examine all": 341. |
| 6 | 0:48-1:02 | Agents → Conversations, the XYZZY game, turns 65-68 (shot g) | scroll from the note to `XYZZY` | With a hint, it got into the cave, found the magic word, and said it. |
| 7 | 1:02-1:06 | The `XYZZY` span's attributes (shot h) | zoom on `grue.location` and `grue.score_delta` | It teleported itself back to the surface. Score change: 0. |
| 8 | 1:06-1:20 | Agents → Conversations, explore game seed 0 (`…+explore-…-s0-08c9e50f`), turns 40-48 | scroll: unlock grate, `down`, Cobble Crawl, Debris Room, Canyon, Orange River Chamber, Top of Small Pit, `down` | One more fix: tell it which exits it hasn't tried. Turn 48: down, into the Hall of Mists. |
| 9 | 1:20-1:26 | Explore → Spans, `tags[grue.score_delta,number]:>0` (shot m) | hold on the three rows | 36 → 61. Three spans out of 130 games. The only points ever scored. |
| 10 | 1:26-1:32 | End card: GRUE, the repo link, `#sentrychallenge` | hold | GRUE. 130 games, ~$5.60, every call traced. |

Trace IDs for shot 8 and 9: seed 0 trace `6b6ed07a3003467194bc153e40f212da`, scoring span `b44c2c11fe915a41`. The route (from `runs/…-s0-08c9e50f.jsonl`): t40 `unlock grate with keys`, t41 `open grate` + `in`, t42 `down`, t43-47 `west` ×5 with `take cage` and `take rod` on the way, t48 `down` → In Hall of Mists, 36 → 61.

### How to record it

**Option A, scripted (no editing software).** The Playwright browser is already signed in to Sentry. A script opens a second context from the same login with video recording on, walks the ten shots in order, injects the caption bar into each page, scrolls at a fixed speed and writes one `.webm`. Re-running it gives the same video, so a fix to one caption is a re-run, not a re-edit. Upload the `.webm` to YouTube (unlisted is fine) and embed it in the post with `{% embed <youtube url> %}`.

**Option B, by hand.** Windows Snipping Tool → Record, or OBS, at 1440×900. Follow the table, then add the captions in Clipchamp (built into Windows). Slower, but you control every cut.

### Recorded (14 Dec)

`post/video/grue-demo.mp4`: 1:59, 1440×900, H.264, 19 MB. Upload it to YouTube (unlisted works) and put `{% embed <youtube url> %}` in the post where the video goes.

Differences from the table above:
- Shot 3's caption is "It crashed with a 400 error, 15 times."
- Shot 5 doesn't give a count ("Top of the list: \"examine all\""), because Sentry's sampled count for the last 14 days changes between page loads (341, then 368).
- Each shot opens on a 3-second card showing its caption. This covers Sentry's loading time, which is cut out.

To re-record:
1. In the Playwright browser signed in to Sentry, run `video-work/record.js` with `browser_run_code_unsafe`. That writes a raw `.webm` to `post/video/` and returns the cut times.
2. Paste those times into `SEGS` in `video-work/cut.sh`.
3. Run `cut.sh` next to `raw.webm` on any machine with a full ffmpeg (the Mac has one).

## Still to fill in

- [x] Local hint results
- [x] Screenshots a-m
- [x] Demo video: https://youtu.be/vn7yTBXvt5Y (embedded in POST.md)
- [x] GitHub: https://github.com/ore-codes/grue (public; the game file and the video are left out)
- [ ] Viewer link, if it's hosted somewhere
- [ ] Anything personal: why you picked this game, what you thought when you saw the XYZZY trace or the first 25 points. The draft has no invented feelings or memories in it. If you want that colour, it has to come from you.

## Taken (14 Dec), in `post/shots/`

All at 1440x900. DEV.to needs them uploaded; the post refers to them by these names.

| file | shows | worth saying in the caption |
|---|---|---|
| a-token-ceiling.png | max input tokens per call, local baseline s0 | climbs every turn to turn 55, then flat at 4,041-4,095 (x axis is time, so later slow turns stretch the flat part) |
| b-no-tools.png | turn 62 waterfall: `invoke_agent` → chat only | "4K in + 29 out"; turns 61-80 have no tool call at all |
| b-no-tools-output.png | turn 62 chat output | "Let's try using the lamp to shine it into the slit…" and no tool call |
| c-parser-rejected.png | rejected commands grouped | examine all 341, enter building 118, examine building 97, look around 88 |
| d-fake-tool-call.png | hosted s2 turn 12 output | four `!function_call` lines as text, one real `execute_tool` |
| e-bad-request.png | issue GRUE-1 | 400, input 35,484 > 32,767; 15 events |
| f-burst.png | hosted s0 turn 70 | 348 children, 4.96 min, 2414% slower than avg, 6.5K in + 16K out, context 70% |
| g-xyzzy-conversation.png | Conversation, turns 66-68 | take rod → the note → `XYZZY` → "ended up inside the building" |
| h-xyzzy-span.png / -output / -attributes | the XYZZY span | location Inside Building, score_before 36, score_after 36, score_delta 0 |
| i-agents-overview.png | Agents page | $4.48 estimated cost, 8,355 agent runs, 14,442 tool calls |
| j-models.png | AI Agents Model Details | 19.98M tokens; 7B 5.9K requests avg 6.63s; 72B 2.4K avg 11.83s, $4.48; 1.5B parser 356 |
| k-tools.png | AI Agents Tool Details | 14,486 tool calls; "Tool Errors" are tools the model invented: `examine stream`, `look around`, `search forest` |
| l-releases.png | chat spans grouped by release | avg model-call time per version (mixes local and hosted, so compare with care) |
