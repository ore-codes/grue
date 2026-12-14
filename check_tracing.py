"""Offline check of the Sentry instrumentation: nothing leaves the machine.

Runs a short mock playthrough with a well-formed but fake DSN and a transport
that keeps envelopes in memory, then prints the span tree Sentry would get.

    GRUE_BASE_URL=mock python check_tracing.py [--manual] [--planner-parser] [--turns 3]
"""

import argparse
import json
import os
import tempfile
from collections import defaultdict
from pathlib import Path

import sentry_sdk
from sentry_sdk.transport import Transport

import agent
import tracing
from agent import Agent, config_from_env

FAKE_DSN = "https://0123456789abcdef0123456789abcdef@o0.ingest.sentry.io/0"
SHOWN = ("gen_ai.agent.name", "gen_ai.request.model", "gen_ai.tool.name", "gen_ai.conversation.id",
         "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "gen_ai.usage.total_tokens",
         "grue.turn", "grue.history_chars", "grue.command", "grue.state_changed", "grue.score_delta",
         "grue.parser_rejected", "grue.repeat_count", "grue.location", "grue.loop_detected",
         "grue.score", "grue.moves", "gen_ai.tool.call.arguments", "grue.nudge")


class MemoryTransport(Transport):
    spans: list = []

    def capture_envelope(self, envelope) -> None:
        for item in envelope.items:
            if item.type == "span":
                payload = item.payload.json or json.loads(item.payload.bytes)
                self.spans.extend(payload.get("items", [payload]))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manual", action="store_true", help="GRUE_MANUAL_LLM_SPANS=1")
    parser.add_argument("--planner-parser", action="store_true")
    parser.add_argument("--turns", type=int, default=3)
    args = parser.parse_args()
    if args.manual:
        os.environ["GRUE_MANUAL_LLM_SPANS"] = "1"
    os.environ["GRUE_SENTRY_DSN"] = FAKE_DSN

    agent.RUNS_DIR = Path(tempfile.mkdtemp(prefix="grue-check-"))  # keep runs/ clean
    cfg = config_from_env(max_turns=args.turns, planner_parser=args.planner_parser or None)
    real_init = sentry_sdk.init
    sentry_sdk.init = lambda **kw: real_init(transport=MemoryTransport, **kw)
    tracing.init_sentry(cfg.variant, cfg.model)
    Agent(cfg).run()

    spans = MemoryTransport.spans
    children = defaultdict(list)
    for s in spans:
        children[s.get("parent_span_id")].append(s)

    def show(span, depth):
        attrs = {k: v.get("value") if isinstance(v, dict) else v
                 for k, v in (span.get("attributes") or {}).items()}
        picked = {k: attrs[k] for k in SHOWN if k in attrs}
        print(f"{'  ' * depth}{span['name']}  [{attrs.get('sentry.op')}]  {picked}")
        for child in sorted(children[span["span_id"]], key=lambda s: s["start_timestamp"]):
            show(child, depth + 1)

    roots = [s for s in spans if s.get("is_segment") or not s.get("parent_span_id")]
    print(f"{len(spans)} spans, {len(roots)} segments, traces: {len({s['trace_id'] for s in spans})}")
    for root in sorted(roots, key=lambda s: s["start_timestamp"]):
        show(root, 0)

    chat = [s for s in spans if s["name"].startswith("chat")]
    if chat:
        print("\nAll attribute keys on one chat span:")
        print(sorted((chat[0].get("attributes") or {}).keys()))


if __name__ == "__main__":
    main()
