"""Sentry Agent Tracing for GRUE.

Span layout (one playthrough = one trace = one Sentry Conversation):

    turn N                          segment span (the old "transaction"), one per turn
    └── invoke_agent GRUE           gen_ai.invoke_agent
        ├── chat <model>            gen_ai.chat  (OpenAIIntegration, or manual)
        ├── execute_tool look       gen_ai.execute_tool
        └── execute_tool send_command
            └── chat <parser>       only in planner/parser mode

Sentry SDK 3.x streams spans, so there is no `start_transaction`: a span
started with `parent_span=None` becomes the root (segment) of its own
transaction-like unit. One segment per turn keeps every unit small.

The DSN comes only from the GRUE_SENTRY_DSN environment variable. Unset = no-op.
The generic SENTRY_DSN is deliberately ignored, so a DSN exported for another
app can't send GRUE's traces there, and GRUE's DSN can't leak into other apps.
"""

import json
import os

import sentry_sdk
import sentry_sdk.ai
from sentry_sdk.integrations.openai import OpenAIIntegration

AGENT_NAME = "GRUE"
SDK_MAJOR = int(sentry_sdk.VERSION.split(".")[0])


def manual_llm_spans() -> bool:
    return os.environ.get("GRUE_MANUAL_LLM_SPANS") == "1"


def init_sentry(variant: str, model: str) -> None:
    options = dict(
        # "" rather than None: with None the SDK falls back to $SENTRY_DSN itself.
        dsn=os.environ.get("GRUE_SENTRY_DSN") or "",
        traces_sample_rate=1.0,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "grue-experiments"),
        release=f"grue@0.1.0+{variant}",
    )
    if manual_llm_spans():
        # We write the gen_ai.chat spans ourselves, so keep the auto one out.
        options["disabled_integrations"] = [OpenAIIntegration]
    elif SDK_MAJOR >= 3:
        # 3.x removed include_prompts / send_default_pii; prompts and
        # responses are controlled by data_collection instead.
        options["integrations"] = [OpenAIIntegration()]
    else:
        options["integrations"] = [OpenAIIntegration(include_prompts=True)]

    if SDK_MAJOR >= 3:
        options["data_collection"] = {"gen_ai": {"inputs": True, "outputs": True}}
    else:
        options["send_default_pii"] = True

    sentry_sdk.init(**options)
    sentry_sdk.set_tag("grue.variant", variant)
    sentry_sdk.set_tag("grue.model", model)


def start_run(run_id: str, variant: str, model: str) -> None:
    """Every playthrough is its own trace and its own Conversation."""
    sentry_sdk.new_trace()
    sentry_sdk.ai.set_conversation_id(run_id)
    if SDK_MAJOR >= 3:
        sentry_sdk.set_attributes(
            {"grue.run_id": run_id, "grue.variant": variant, "grue.model": model}
        )


def turn_span(turn: int):
    """Root span for one agent turn. Shows up as its own unit in Sentry."""
    return sentry_sdk.start_span(
        name=f"turn {turn}",
        parent_span=None,
        attributes={"sentry.op": "agent.turn", "grue.turn": turn},
    )


def invoke_agent_span(model: str):
    return sentry_sdk.start_span(
        name=f"invoke_agent {AGENT_NAME}",
        attributes={
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.request.model": model,
        },
    )


def tool_span(name: str, arguments: str):
    """`arguments` is the raw JSON string the model produced, kept as-is so
    malformed tool calls are visible in the trace."""
    return sentry_sdk.start_span(
        name=f"execute_tool {name}",
        attributes={
            "sentry.op": "gen_ai.execute_tool",
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.tool.name": name,
            "gen_ai.tool.call.arguments": arguments,
        },
    )


def traced_chat(client, provider: str, **request):
    """Call chat.completions.create, adding a manual gen_ai.chat span if asked.

    With the OpenAIIntegration on, the SDK already wraps this call, so we just
    make it. With GRUE_MANUAL_LLM_SPANS=1 we build the same span by hand from
    the `usage` block of the (non-streaming) response.
    """
    if not manual_llm_spans():
        return client.chat.completions.create(**request)

    model = request["model"]
    attributes = {
        "sentry.op": "gen_ai.chat",
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": provider,
        "gen_ai.agent.name": AGENT_NAME,
        "gen_ai.request.model": model,
        "gen_ai.input.messages": json.dumps(request["messages"]),
    }
    if request.get("tools"):
        attributes["gen_ai.tool.definitions"] = json.dumps(request["tools"])

    with sentry_sdk.start_span(name=f"chat {model}", attributes=attributes) as span:
        response = client.chat.completions.create(**request)
        choice = response.choices[0]
        span.set_attribute("gen_ai.response.model", response.model or model)
        span.set_attribute("gen_ai.response.finish_reasons", json.dumps([choice.finish_reason]))
        span.set_attribute("gen_ai.output.messages", json.dumps([choice.message.model_dump()]))
        if response.usage:
            span.set_attribute("gen_ai.usage.input_tokens", response.usage.prompt_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", response.usage.completion_tokens)
            span.set_attribute("gen_ai.usage.total_tokens", response.usage.total_tokens)
        return response
