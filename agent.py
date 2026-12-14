"""GRUE: an LLM agent that plays Colossal Cave, traced with Sentry.

    python agent.py                         # baseline, settings from env vars
    python agent.py --notes --loop-detect --map --max-turns 80

Talks to any OpenAI-compatible Chat Completions endpoint (Ollama, vLLM,
OpenAI, ...) with native tool calling, non-streaming so `usage` comes back.
GRUE_BASE_URL=mock swaps in a deterministic offline model for testing.
"""

import argparse
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import openai
import sentry_sdk

import tracing
from game import Game, StepResult

RUNS_DIR = Path(__file__).parent / "runs"

SYSTEM_PROMPT = (
    "You are playing a text adventure game. Maximise your score. "
    "Use the tools to act in the game."
)
# General text-adventure advice, not specific to any game. Only with --hints,
# and always reported as a hint in the results.
HINTS = (
    "\n\nGeneral text-adventure advice:\n"
    "- Pick up portable objects you find; most will be useful later.\n"
    "- Dark places need a light source: carry one and turn it on before going in.\n"
    "- Locked things usually open with a key: try 'unlock <thing> with <key>'.\n"
    "- Most points come from going deeper into the world and collecting treasures, "
    "so try 'down' and 'enter' as well as compass directions.\n"
    "- Use short commands like 'take lamp' or 'north'. If the game does not "
    "understand you, rephrase instead of repeating."
)
# Only with --explore: one line of advice, plus the untried directions after every move.
EXPLORE = (
    "\n\nAfter each move you are told which directions you have not tried from your "
    "current room. When you are not sure what to do next, try one of them."
)
PARSER_PROMPT = (
    "Turn the player's intent into ONE text-adventure parser command of 1 to 3 "
    "words, like 'take lamp', 'north' or 'open grate'. Reply with the command only."
)
LOOP_NUDGE = (
    "You have sent '{command}' {count} times in a row and nothing changed. "
    "Try something different."
)


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
@dataclass
class Config:
    base_url: str = "http://localhost:11434/v1"
    model: str = "qwen2.5:7b"
    api_key: str = "ollama"
    parser_base_url: str = ""
    parser_model: str = ""
    notes: bool = False
    loop_detect: bool = False
    map: bool = False
    planner_parser: bool = False
    grounded: bool = False     # parser sees the game's valid actions (needs planner_parser)
    hints: bool = False        # general text-adventure advice in the system prompt
    explore: bool = False      # tell the model which directions it has not tried from here
    budget: bool = False       # cap tool calls run per turn and output tokens per call
    max_calls: int = 3         # tool calls run per turn when --budget is on
    max_output_tokens: int = 512
    max_turns: int = 80
    timeout_s: float = 1800.0
    keep_turns: int = 8        # history window when --notes is on
    loop_threshold: int = 3    # identical no-op commands before a nudge
    seed: int = 0

    @property
    def variant(self) -> str:
        flags = [name for name, on in [("notes", self.notes), ("loop", self.loop_detect),
                                       ("map", self.map), ("planner", self.planner_parser),
                                       ("grounded", self.grounded), ("budget", self.budget), ("hints", self.hints),
                                       ("explore", self.explore)] if on]
        return "+".join(flags) or "baseline"


def config_from_env(**overrides) -> Config:
    env = os.environ.get
    cfg = Config(
        base_url=env("GRUE_BASE_URL", Config.base_url),
        model=env("GRUE_MODEL", Config.model),
        api_key=env("GRUE_API_KEY", Config.api_key),
        parser_base_url=env("GRUE_PARSER_BASE_URL", ""),
        parser_model=env("GRUE_PARSER_MODEL", ""),
        timeout_s=float(env("GRUE_RUN_TIMEOUT", Config.timeout_s)),
    )
    for key, value in overrides.items():
        if value is not None:
            setattr(cfg, key, value)
    cfg.parser_base_url = cfg.parser_base_url or cfg.base_url
    cfg.parser_model = cfg.parser_model or cfg.model
    return cfg


def make_client(base_url: str, api_key: str, seed: int):
    if base_url == "mock":
        from mock_llm import mock_client
        return mock_client(seed)
    return openai.OpenAI(base_url=base_url, api_key=api_key, timeout=300.0)


def provider_name(base_url: str) -> str:
    if base_url == "mock":
        return "mock"
    if "11434" in base_url or "ollama" in base_url:
        return "ollama"
    if "openrouter" in base_url:
        return "openrouter"
    return "openai"


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------
def tool(name: str, description: str, **params: str) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {p: {"type": "string", "description": d} for p, d in params.items()},
                "required": list(params),
            },
        },
    }


TOOLS = {
    "send_command": tool("send_command", "Send a command to the game, e.g. 'take lamp' or 'north'.",
                         command="The game command."),
    "act": tool("act", "Say in plain words what you want to do next; it is turned into a game command.",
                intent="What you want to do, in plain words."),
    "look": tool("look", "Describe your current surroundings. Does not use a move."),
    "inventory": tool("inventory", "List what you are carrying. Does not use a move."),
    "read_notes": tool("read_notes", "Read your notes."),
    "write_notes": tool("write_notes", "Replace your notes with new text.", text="The full notes."),
    "get_map": tool("get_map", "Show the rooms you have visited and the exits you took between them."),
}


def tools_for(cfg: Config) -> list:
    names = ["act" if cfg.planner_parser else "send_command", "look", "inventory"]
    if cfg.notes:
        names += ["read_notes", "write_notes"]
    if cfg.map:
        names += ["get_map"]
    return [TOOLS[n] for n in names]


def assistant_message(message) -> dict:
    """Echo the model's reply back into history in plain Chat Completions form."""
    out = {"role": "assistant", "content": message.content or ""}
    if message.tool_calls:
        out["tool_calls"] = [
            {"id": c.id, "type": "function",
             "function": {"name": c.function.name, "arguments": c.function.arguments}}
            for c in message.tool_calls
        ]
    return out


# --------------------------------------------------------------------------
# The agent
# --------------------------------------------------------------------------
@dataclass
class Totals:
    input_tokens: int = 0
    output_tokens: int = 0
    model_calls: int = 0
    loops_detected: int = 0
    nudges: int = 0
    skipped_calls: int = 0
    parse_errors: int = 0
    commands_sent: int = 0
    no_change_commands: int = 0
    usage_missing: int = 0
    tool_errors: int = 0
    by_model: dict = field(default_factory=dict)  # model -> [input, output]


@dataclass
class TurnLog:
    tool_calls: list = field(default_factory=list)
    skipped_calls: int = 0
    nudge: str = ""
    loop_detected: bool = False


class Agent:
    def __init__(self, cfg: Config, run_id: str | None = None):
        self.cfg = cfg
        self.run_id = run_id or f"{cfg.variant}-{cfg.model.replace(':', '_').replace('/', '_')}-s{cfg.seed}-{uuid.uuid4().hex[:8]}"
        self.game = Game(seed=cfg.seed)
        self.client = make_client(cfg.base_url, cfg.api_key, cfg.seed)
        self.parser_client = (make_client(cfg.parser_base_url, cfg.api_key, cfg.seed)
                              if cfg.planner_parser else None)
        self.tools = tools_for(cfg)
        self.notes = ""
        self.error_detail = None
        self.intro = {"role": "user", "content": f"The game begins:\n{self.game.intro.strip()}"}
        self.turns: list[list[dict]] = []   # one list of messages per turn
        self.totals = Totals()
        self.last_command, self.repeat_count = None, 0
        self.log_path = RUNS_DIR / f"{self.run_id}.jsonl"

    # -- context ---------------------------------------------------------
    def messages(self) -> list[dict]:
        """Baseline: everything, forever. --notes: last K turns plus the notes."""
        system = (SYSTEM_PROMPT + (HINTS if self.cfg.hints else "")
                  + (EXPLORE if self.cfg.explore else ""))
        head = [{"role": "system", "content": system}, self.intro]
        if not self.cfg.notes:
            return head + [m for turn in self.turns for m in turn]
        head.append({"role": "user", "content": f"Your notes:\n{self.notes or '(empty)'}"})
        return head + [m for turn in self.turns[-self.cfg.keep_turns:] for m in turn]

    # -- one model call --------------------------------------------------
    def chat(self, client, base_url: str, **request):
        start = time.perf_counter()
        response = tracing.traced_chat(client, provider_name(base_url), **request)
        latency_ms = (time.perf_counter() - start) * 1000
        self.totals.model_calls += 1
        if response.usage:
            used = self.totals.by_model.setdefault(request["model"], [0, 0])
            used[0] += response.usage.prompt_tokens
            used[1] += response.usage.completion_tokens
            self.totals.input_tokens += response.usage.prompt_tokens
            self.totals.output_tokens += response.usage.completion_tokens
        else:
            self.totals.usage_missing += 1
        return response, latency_ms

    # -- tools -------------------------------------------------------------
    def send(self, command: str, span) -> StepResult:
        result = self.game.send(command)
        if command == self.last_command and not result.state_changed:
            self.repeat_count += 1
        else:
            self.repeat_count = 0 if result.state_changed else 1
        self.last_command = command
        self.totals.commands_sent += 1
        self.totals.no_change_commands += not result.state_changed
        self.totals.parse_errors += result.parser_rejected

        span.set_attributes({
            "grue.command": command,
            "grue.state_changed": result.state_changed,
            "grue.score_before": result.score_before,
            "grue.score_after": result.score_after,
            "grue.score_delta": result.score_delta,
            "grue.parser_rejected": result.parser_rejected,
            "grue.repeat_count": self.repeat_count,
            "grue.location": result.location,
            "grue.moves": result.moves,
        })
        if self.cfg.explore:
            span.set_attribute("grue.untried_exits", len(self.game.map.untried(result.location)))
        return result

    def with_exits(self, observation: str, step: StepResult) -> str:
        """--explore: end every game reply with the directions not yet tried from here."""
        if not self.cfg.explore:
            return observation
        untried = self.game.map.untried(step.location)
        return (f"{observation}\n[{step.location}. Directions not tried from here yet: "
                f"{', '.join(untried) or 'none'}]")

    def parser_input(self, intent: str) -> str:
        text = f"Location: {self.game.location}\nIntent: {intent}"
        if self.cfg.grounded:
            actions = self.game.valid_actions()
            sentry_sdk.get_current_span() and sentry_sdk.get_current_span().set_attribute(
                "grue.valid_actions_count", len(actions))
            text += ("\nCommands the game accepts here (prefer one of these, "
                     "or a direction): " + ", ".join(actions))
        return text

    def to_parser_command(self, intent: str) -> str:
        """Planner/parser split: a second model turns plain words into a command."""
        response, _ = self.chat(
            self.parser_client, self.cfg.parser_base_url,
            model=self.cfg.parser_model, max_tokens=16,
            messages=[{"role": "system", "content": PARSER_PROMPT},
                      {"role": "user", "content": self.parser_input(intent)}],
        )
        lines = (response.choices[0].message.content or "").strip().splitlines() or [""]
        return re.sub(r"[^a-z0-9 ]", "", lines[0].lower()).strip() or "look"

    def run_tool(self, name: str, args: dict, span) -> tuple[str, StepResult | None]:
        """Returns the text the model sees, plus the game step if the world moved."""
        if name == "send_command":
            step = self.send(args.get("command", "").strip(), span)
            return self.with_exits(step.observation, step), step
        if name == "act":
            command = self.to_parser_command(args.get("intent", ""))
            span.set_attribute("grue.parsed_command", command)
            step = self.send(command, span)
            return self.with_exits(f"> {command}\n{step.observation}", step), step
        if name == "look":
            text = self.game.peek("look")
            if self.cfg.explore:
                here = self.game.location
                text += (f"\n[Directions not tried from here yet: "
                         f"{', '.join(self.game.map.untried(here)) or 'none'}]")
            return text, None
        if name == "inventory":
            return self.game.peek("inventory"), None
        if name == "read_notes":
            return self.notes or "(no notes yet)", None
        if name == "write_notes":
            self.notes = args.get("text", "")
            return "Notes saved.", None
        if name == "get_map":
            return self.game.map.render(self.game.location if self.cfg.explore else None), None
        raise ValueError(f"Unknown tool: {name}")

    def execute(self, call, log: TurnLog) -> str:
        name, raw_args = call.function.name, call.function.arguments or "{}"
        step = None
        with tracing.tool_span(name, raw_args) as span:
            try:
                result, step = self.run_tool(name, json.loads(raw_args), span)
            except Exception as exc:  # bad JSON from the model, unknown tool, ...
                span.status = "error"
                span.set_attribute("error.type", type(exc).__name__)
                self.totals.tool_errors += 1
                result = f"Error: {exc}"
            span.set_attribute("gen_ai.tool.call.result", result)

            if step and self.repeat_count >= self.cfg.loop_threshold:
                log.loop_detected = True
                span.set_attribute("grue.loop_detected", True)
                if self.repeat_count == self.cfg.loop_threshold:
                    self.totals.loops_detected += 1
                if self.cfg.loop_detect:
                    log.nudge = LOOP_NUDGE.format(command=step.command, count=self.repeat_count)
                    span.set_attribute("grue.nudge", log.nudge)

        log.tool_calls.append({
            "name": name, "args": raw_args, "result": result[:300],
            "command": step.command if step else None,
            "state_changed": step.state_changed if step else None,
            "parser_rejected": step.parser_rejected if step else None,
            "score_delta": step.score_delta if step else None,
            "repeat_count": self.repeat_count if step else None,
        })
        return result

    # -- one turn ----------------------------------------------------------
    def turn(self, n: int) -> dict:
        log = TurnLog()
        start = time.perf_counter()
        messages = self.messages()
        history_chars = sum(len(json.dumps(m)) for m in messages)
        tokens_before = (self.totals.input_tokens, self.totals.output_tokens)

        with tracing.turn_span(n), tracing.invoke_agent_span(self.cfg.model) as agent_span:
            agent_span.set_attributes({"grue.turn": n, "grue.history_chars": history_chars,
                                       "grue.variant": self.cfg.variant})
            extra = {"max_tokens": self.cfg.max_output_tokens} if self.cfg.budget else {}
            response, latency_ms = self.chat(self.client, self.cfg.base_url, model=self.cfg.model,
                                             messages=messages, tools=self.tools, **extra)
            message = response.choices[0].message
            turn_messages = [assistant_message(message)]

            calls = message.tool_calls or []
            agent_span.set_attribute("grue.tool_calls_requested", len(calls))
            for i, call in enumerate(calls):
                if self.cfg.budget and i >= self.cfg.max_calls:
                    # Every tool call still needs a reply, or the next request is invalid.
                    result = (f"Not run: only {self.cfg.max_calls} actions per turn. "
                              "Look at the results above, then decide your next action.")
                    log.skipped_calls += 1
                    self.totals.skipped_calls += 1
                else:
                    result = self.execute(call, log)
                turn_messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
            agent_span.set_attribute("grue.tool_calls_skipped", log.skipped_calls)
            if not message.tool_calls:
                turn_messages.append({"role": "user", "content": "Continue. Use the tools to play."})
            if log.nudge:
                self.totals.nudges += 1
                turn_messages.append({"role": "system", "content": log.nudge})
            self.turns.append(turn_messages)

            used_in = self.totals.input_tokens - tokens_before[0]
            used_out = self.totals.output_tokens - tokens_before[1]
            agent_span.set_attributes({
                "grue.score": self.game.score, "grue.moves": self.game.moves,
                "grue.location": self.game.location, "grue.loop_detected": log.loop_detected,
                "gen_ai.usage.input_tokens": used_in,
                "gen_ai.usage.output_tokens": used_out,
                "gen_ai.usage.total_tokens": used_in + used_out,
            })

        sends = [c for c in log.tool_calls if c["command"] is not None]
        return {
            "run_id": self.run_id, "variant": self.cfg.variant, "model": self.cfg.model, "turn": n,
            "tool_calls": log.tool_calls, "skipped_calls": log.skipped_calls,
            "input_tokens": used_in, "output_tokens": used_out,
            "latency_ms": round(latency_ms, 1),
            "turn_ms": round((time.perf_counter() - start) * 1000, 1),
            "score": self.game.score, "moves": self.game.moves, "location": self.game.location,
            "state_changed": any(c["state_changed"] for c in sends),
            "parser_rejected": any(c["parser_rejected"] for c in sends),
            "loop_detected": log.loop_detected, "nudge": log.nudge,
            "history_chars": history_chars,
            "assistant_text": message.content or "",
        }

    # -- a whole playthrough ---------------------------------------------
    def run(self) -> dict:
        RUNS_DIR.mkdir(exist_ok=True)
        tracing.start_run(self.run_id, self.cfg.variant, self.cfg.model)
        start, end_reason, turns = time.time(), "max_turns", 0

        with self.log_path.open("w", encoding="utf-8") as log_file:
            for n in range(1, self.cfg.max_turns + 1):
                if time.time() - start > self.cfg.timeout_s:
                    end_reason = "timeout"
                    break
                try:
                    record = self.turn(n)
                except openai.OpenAIError as exc:
                    sentry_sdk.capture_exception(exc)
                    end_reason = f"model_error: {type(exc).__name__}"
                    self.error_detail = str(exc)[:500]
                    break
                turns = n
                log_file.write(json.dumps(record) + "\n")
                log_file.flush()
                if self.game.done:
                    end_reason = "won" if self.game.score >= self.game.max_score else "game_over"
                    break

        summary = self.summary(turns, time.time() - start, end_reason)
        (RUNS_DIR / f"{self.run_id}.summary.json").write_text(json.dumps(summary, indent=2))
        sentry_sdk.flush()
        return summary

    def summary(self, turns: int, wall_s: float, end_reason: str) -> dict:
        t, g, cfg = self.totals, self.game, self.cfg
        return {
            "run_id": self.run_id, "variant": cfg.variant, "model": cfg.model,
            "parser_model": cfg.parser_model if cfg.planner_parser else None,
            "provider": provider_name(cfg.base_url), "seed": cfg.seed,
            "start_score": g.start_score, "final_score": g.score,
            "points_gained": g.score - g.start_score, "max_score": g.max_score,
            "turns": turns, "max_turns": cfg.max_turns, "moves": g.moves,
            "input_tokens": t.input_tokens, "output_tokens": t.output_tokens,
            "total_tokens": t.input_tokens + t.output_tokens,
            "tokens_by_model": {m: {"input": i, "output": o} for m, (i, o) in t.by_model.items()},
            "wall_s": round(wall_s, 2), "model_calls": t.model_calls,
            "loops_detected": t.loops_detected, "nudges": t.nudges, "skipped_calls": t.skipped_calls,
            "parse_errors": t.parse_errors, "commands_sent": t.commands_sent,
            "no_change_commands": t.no_change_commands, "usage_missing": t.usage_missing,
            "tool_errors": t.tool_errors,
            "rooms_mapped": len(g.map.edges), "end_reason": end_reason, "error_detail": self.error_detail,
            "manual_llm_spans": tracing.manual_llm_spans(),
        }


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def add_variant_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--notes", action="store_true", default=None, help="notes tools + last-K-turns history")
    parser.add_argument("--loop-detect", action="store_true", default=None, help="nudge on repeated no-op commands")
    parser.add_argument("--map", action="store_true", default=None, help="get_map tool")
    parser.add_argument("--planner-parser", action="store_true", default=None, help="planner model + parser model")
    parser.add_argument("--grounded", action="store_true", default=None, help="parser sees the game's valid actions")
    parser.add_argument("--hints", action="store_true", default=None,
                        help="general text-adventure advice in the system prompt (a hint, not a fix)")
    parser.add_argument("--explore", action="store_true", default=None,
                        help="after each move, list the directions not yet tried from this room")
    parser.add_argument("--budget", action="store_true", default=None,
                        help="run at most 3 tool calls per turn and cap output at 512 tokens")
    parser.add_argument("--max-turns", type=int)
    parser.add_argument("--timeout", type=float, dest="timeout_s", help="per-run timeout in seconds")
    parser.add_argument("--keep-turns", type=int, help="history window for --notes")
    parser.add_argument("--model")
    parser.add_argument("--base-url")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_variant_flags(parser)
    parser.add_argument("--seed", type=int, default=0)
    args = vars(parser.parse_args())
    cfg = config_from_env(**args)
    tracing.init_sentry(cfg.variant, cfg.model)
    summary = Agent(cfg).run()
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
