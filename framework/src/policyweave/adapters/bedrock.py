"""Bedrock Runtime bearer-token wire translation; no AWS SDK required."""

import json
import re
from urllib.parse import quote, urlsplit

from .messages import structured_schema


def model_path(model, operation):
    return "/model/" + quote(model, safe="") + "/" + operation


def endpoint_region(base):
    match = re.fullmatch(r"bedrock-runtime\.([a-z0-9-]+)\.amazonaws\.com(?:\.cn)?",
                         urlsplit(base).hostname or "")
    # A custom bearer-token gateway needs a syntactically valid SDK region;
    # requests still go exclusively to the configured endpoint.
    return match[1] if match else "us-east-1"


def schema_compilation_failed(body):
    if len(body) > 65_536:
        return False
    try:
        message = json.loads(body)["message"]
        return isinstance(message, str) and any(marker in message.lower() for marker in (
            "schema is too complex for compilation", "compiled grammar is too large",
        ))
    except (ValueError, KeyError, TypeError):
        return False


def payload_for_converse(model, tokens, instructions, prompt, effort, response_format):
    payload = dict(inferenceConfig=dict(maxTokens=tokens),
                   system=[dict(text=instructions)],
                   messages=[dict(role="user", content=[dict(text=prompt)])])
    config = {}
    if effort is not None:
        config["effort"] = effort
    if response_format and response_format["type"] == "json_schema":
        definition = response_format["json_schema"]
        config["textFormat"] = dict(type="json_schema", structure=dict(jsonSchema=dict(
            name=definition.get("name", "response"),
            schema=json.dumps(structured_schema(definition["schema"])),
        )))
    if config:
        payload["outputConfig"] = config
    if response_format and response_format["type"] == "json_object":
        payload["system"][0]["text"] += " Return exactly one JSON object."
    return payload


def read_converse(data):
    if data.get("stopReason") != "end_turn":
        raise ValueError("Model response is incomplete or refused.")
    message = data["output"]["message"]
    if message.get("role") != "assistant":
        raise ValueError("Unexpected model response role.")
    pieces = []
    for block in message["content"]:
        if set(block) == {"text"} and isinstance(block["text"], str):
            pieces.append(block["text"])
        elif set(block) != {"reasoningContent"}:
            raise ValueError("Unexpected model response block.")
    text = "".join(pieces)
    if not text.strip():
        raise ValueError("Model response contains no text.")
    usage = data.get("usage", {})
    mapped = {target: usage[source] for source, target in (
        ("inputTokens", "prompt_tokens"), ("outputTokens", "completion_tokens"),
    ) if type(usage.get(source)) is int}
    if len(mapped) == 2:
        mapped["total_tokens"] = sum(mapped.values())
    return text, mapped
