"""A deterministic stand-in for an LLM, for offline testing (GRUE_BASE_URL=mock).

It plugs in below the real `openai` client as an HTTP transport, so the
request/response path is the real one: the OpenAI SDK builds the request,
Sentry's OpenAIIntegration wraps it, and the response carries `usage`.

The "model" follows a short script through the opening of Colossal Cave and
deliberately shows the failures we want Sentry to catch:
  - it hammers a locked grate until something tells it to stop (a loop),
  - it says it picked something up without doing it (claim without action),
  - it sends commands the parser rejects,
  - once the script runs out, it wanders in a cycle.
"""

import json
import os
import time

try:  # openai 3.x ships its HTTP layer as httpx2; older releases use httpx
    import httpx2 as httpx
except ImportError:
    import httpx
import openai

LOOP_LIMIT = 6  # how long it hammers the grate if nobody nudges it

# (command, plain-words intent for the planner, what the model "says")
SCRIPT = [
    ("@look", "", "Let me get my bearings first."),
    ("enter building", "Go inside the brick building", "There's a building. I'll go in."),
    ("take lamp", "Pick up the brass lamp", "A lamp will be useful underground."),
    ("take keys", "Take the keys", ""),
    ("@claim", "", "I picked up the food and the bottle as well."),
    ("take bottle", "Take the bottle", ""),
    ("out", "Leave the building", "Back outside to explore."),
    ("south", "Walk south along the stream", ""),
    ("south", "Keep following the stream south", ""),
    ("south", "Continue south", ""),
    ("@loop open grate", "Open the grate", "The grate must lead underground. Opening it."),
    ("unlock grate with keys", "Unlock the grate using the keys", "Maybe the keys fit the grate."),
    ("open grate", "Open the grate", ""),
    ("down", "Climb down through the grate", ""),
    ("examine glittering stalactite formation", "Look closely at the glittering stalactites",
     "Something glitters on the ceiling."),
    ("west", "Crawl west", ""),
    ("take cage", "Pick up the wicker cage", ""),
    ("west", "Go further west", ""),
    ("turn on lamp", "Switch on the lamp", "It's dark. Lamp on."),
    ("west", "Head west", ""),
    ("frobnicate lamp", "Shake the lamp to make it brighter", ""),
    ("west", "Continue west", ""),
    ("take bird", "Catch the little bird", "A bird! I'll catch it with the cage."),
    ("west", "Head west", ""),
    ("down", "Go down the steps", ""),
    ("south", "Go south", ""),
    ("take gold", "Take the gold nugget", "Gold! Taking it."),
]
WANDER = ["north", "east", "go north", "north", "west", "south", "up", "down"]


class MockBrain:
    def __init__(self, seed: int):
        self.seed = seed
        self.step = 0
        self.grate_tries = 0
        self.calls = 0
        self.latency_s = float(os.environ.get("GRUE_MOCK_LATENCY_MS", "0")) / 1000

    # -- decide what to say ------------------------------------------------
    def next_action(self, messages: list, tool_names: set) -> tuple[str, list]:
        """Return (assistant text, [(tool name, args)])."""
        nudged = messages and messages[-1]["role"] == "system" and "nothing changed" in messages[-1]["content"]
        calls = []
        n = self.calls
        if "read_notes" in tool_names and n == 0:
            calls.append(("read_notes", {}))
        if "write_notes" in tool_names and n > 0 and n % 6 == 0:
            calls.append(("write_notes", {"text": f"Turn {n}: carrying lamp and keys. Grate is south of the road."}))
        if "get_map" in tool_names and n > 0 and n % 9 == 0:
            calls.append(("get_map", {}))

        command, intent, text = self.pick(nudged)
        if command == "@look":
            return text, calls + [("look", {})]
        if command == "@claim":  # says it took things, but only checks inventory
            return text, calls + [("inventory", {})]

        if "act" in tool_names:
            calls.append(("act", {"intent": intent or command}))
        else:
            calls.append(("send_command", {"command": command}))
        return text, calls

    def pick(self, nudged: bool) -> tuple[str, str, str]:
        """Next (command, intent, text): follow the script, then wander."""
        while self.step < len(SCRIPT):
            command, intent, text = SCRIPT[self.step]
            if command.startswith("@loop "):
                self.grate_tries += 1
                if nudged or self.grate_tries > LOOP_LIMIT:
                    self.step, nudged = self.step + 1, False
                    continue
                again = text if self.grate_tries == 1 else "Trying the grate again."
                return command.removeprefix("@loop "), intent, again
            self.step += 1
            return command, intent, text
        direction = WANDER[(self.step + self.seed) % len(WANDER)]
        self.step += 1
        return ("look", "Look around", "") if nudged else (direction, f"Go {direction}", "")

    def parse(self, intent: str) -> str:
        """Mock of the small parser model: map a plain-words intent to a command."""
        for command, scripted_intent, _ in SCRIPT:
            if scripted_intent and scripted_intent == intent:
                return command.removeprefix("@loop ")
        return " ".join(intent.lower().removeprefix("go ").split()[:3])

    # -- HTTP --------------------------------------------------------------
    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        messages, tools = body["messages"], body.get("tools") or []
        tool_names = {t["function"]["name"] for t in tools}
        if self.latency_s:
            time.sleep(self.latency_s)

        if not tools:  # the parser model
            message = {"role": "assistant", "content": self.parse(messages[-1]["content"].split("Intent: ")[-1])}
            finish = "stop"
        else:
            text, calls = self.next_action(messages, tool_names)
            self.calls += 1
            message = {
                "role": "assistant",
                "content": text or None,
                "tool_calls": [
                    {"id": f"call_{self.calls}_{i}", "type": "function",
                     "function": {"name": name, "arguments": json.dumps(args)}}
                    for i, (name, args) in enumerate(calls)
                ],
            }
            finish = "tool_calls"

        prompt_tokens = len(json.dumps(messages)) // 4 + len(json.dumps(tools)) // 4
        completion_tokens = len(json.dumps(message)) // 4
        return httpx.Response(200, json={
            "id": f"chatcmpl-mock-{self.calls}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": body["model"],
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                      "total_tokens": prompt_tokens + completion_tokens},
        })


def mock_client(seed: int) -> openai.OpenAI:
    transport = httpx.MockTransport(MockBrain(seed).handle)
    return openai.OpenAI(base_url="http://mock.invalid/v1", api_key="mock",
                         http_client=httpx.Client(transport=transport))
