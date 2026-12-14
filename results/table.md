| variant | model | runs | score (raw) | points gained (mean / median) | turns | latency / turn | tokens / run | cost / run | pts / 1k tok | pts / $ | loops / run | parse err | end |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | qwen/qwen-2.5-72b-instruct | 10 | 36.0 | 0.0 / 0.0 | 33.5 | 23,483 ms | 295,306 | $0.1073 | 0.00 | 0 | 0.0 | 40.8% | model_error: BadRequestError, timeout |
| baseline | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 80.0 | 6,762 ms | 199,968 | $0.0016 | 0.00 | 0 | 0.3 | 30.6% | max_turns |
| notes | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 75.5 | 7,299 ms | 72,378 | $0.0015 | 0.00 | 0 | 0.2 | 24.6% | max_turns, model_error: APITimeoutError |
| notes+loop | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 80.0 | 5,057 ms | 75,954 | $0.0012 | 0.00 | 0 | 0.3 | 34.0% | max_turns |
| notes+loop+map | qwen/qwen-2.5-72b-instruct | 10 | 36.0 | 0.0 / 0.0 | 41.3 | 30,097 ms | 277,009 | $0.1011 | 0.00 | 0 | 0.2 | 32.5% | max_turns, model_error: BadRequestError, timeout |
| notes+loop+map | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 78.5 | 4,160 ms | 80,126 | $0.0012 | 0.00 | 0 | 0.2 | 23.2% | max_turns, model_error: APITimeoutError |
| notes+loop+map+budget | qwen/qwen-2.5-72b-instruct | 10 | 36.0 | 0.0 / 0.0 | 80.0 | 7,660 ms | 322,377 | $0.1169 | 0.00 | 0 | 0.3 | 14.4% | max_turns |
| notes+loop+map+budget | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 80.0 | 8,519 ms | 100,314 | $0.0020 | 0.00 | 0 | 0.1 | 25.1% | max_turns |
| notes+loop+map+budget+hints | qwen/qwen-2.5-72b-instruct | 10 | 36.0 | 0.0 / 0.0 | 80.0 | 8,413 ms | 315,850 | $0.1145 | 0.00 | 0 | 0.0 | 13.5% | max_turns |
| notes+loop+map+budget+hints | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 77.9 | 8,840 ms | 102,439 | $0.0020 | 0.00 | 0 | 0.5 | 14.3% | max_turns, timeout |
| notes+loop+map+budget+hints+explore | qwen/qwen-2.5-72b-instruct | 10 | 43.5 | 7.5 / 0.0 | 80.0 | 4,953 ms | 266,262 | $0.0963 | 0.03 | 78 | 0.0 | 1.6% | max_turns |
| notes+loop+map+planner | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 79.6 | 3,762 ms | 82,812 | $0.0011 | 0.00 | 0 | 0.1 | 43.7% | max_turns, model_error: APITimeoutError |
| notes+loop+map+planner+grounded | qwen2.5:7b | 10 | 36.0 | 0.0 / 0.0 | 69.2 | 7,280 ms | 83,822 | $0.0018 | 0.00 | 0 | 0.6 | 22.2% | max_turns, model_error: APITimeoutError, timeout |

Points gained = final score - starting score (36). Local-model cost = GPU watts (default 35 W) x wall seconds at $0.3/kWh; see pricing.json.
