"""Offline Bedrock protocol, selected environment and isolated coding contracts."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from policyweave.adapters.compatible import Connection
from policyweave.adapters.coding import CodingAgent
from policyweave.adapters.install_tools import CODING_PROVIDERS
from policyweave.adapters.model_proxy import ModelProxy
from policyweave.adapters.model_settings import load_connection
from policyweave.policy_adder.harness import planning_format
from tests.adapters.test_models import ModelFixture, proxy_request


MODEL = "us.anthropic.claude-opus-5-5"


class BedrockTests(unittest.TestCase):
    def test_explicit_profile_resolves_environment_only_when_selected(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "AWS_BEARER_TOKEN_BEDROCK": "synthetic-env-key", "AWS_REGION": "us-west-2",
        }, clear=True):
            path = Path(directory) / "connection.yaml"
            value = dict(provider="bedrock", bedrock=dict(modelId=MODEL),
                         openai=dict(apiKey="synthetic-inactive-key"))
            path.write_text(yaml.safe_dump(value))
            settings = load_connection(path)
            self.assertEqual(settings["protocol"], "bedrock-converse")
            self.assertEqual(settings["baseUrl"], "https://bedrock-runtime.us-west-2.amazonaws.com")
            self.assertEqual(settings["apiKey"], "synthetic-env-key")
            self.assertEqual(settings["maxTokens"], 24000)
            self.assertNotIn("synthetic-inactive-key", repr(settings))
            value["provider"] = "auto"
            path.write_text(yaml.safe_dump(value))
            self.assertEqual(load_connection(path)["apiKey"], "synthetic-inactive-key")
            value.pop("openai")
            path.write_text(yaml.safe_dump(value))
            with self.assertRaisesRegex(ValueError, "explicitly select"):
                load_connection(path)
            value["provider"] = "bedrock"
            value["bedrock"]["apiKey"] = "synthetic-explicit-key"
            value["bedrock"]["baseUrl"] = "http://127.0.0.1:1234"
            path.write_text(yaml.safe_dump(value))
            settings = load_connection(path)
            self.assertEqual(settings["apiKey"], "synthetic-explicit-key")
            self.assertEqual(settings["baseUrl"], "http://127.0.0.1:1234")

    def test_invalid_selected_environment_and_missing_model_fail_without_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "connection.yaml"
            path.write_text(yaml.safe_dump(dict(provider="bedrock", bedrock=dict(modelId=MODEL))))
            for environment in (
                {}, dict(AWS_REGION="us-west-2"),
                dict(AWS_REGION="synthetic.invalid/region", AWS_BEARER_TOKEN_BEDROCK="synthetic-key"),
                dict(AWS_REGION="us-west-2", AWS_BEARER_TOKEN_BEDROCK="synthetic\ninjection"),
            ):
                with self.subTest(environment=list(environment)), patch.dict(os.environ, environment, clear=True):
                    with self.assertRaises(ValueError) as error:
                        load_connection(path)
                    self.assertNotIn("synthetic", str(error.exception))
            path.write_text(yaml.safe_dump(dict(provider="bedrock", bedrock=dict(
                baseUrl="http://127.0.0.1:1234", apiKey="synthetic"))))
            with self.assertRaisesRegex(ValueError, "modelId"):
                load_connection(path)

    def test_converse_rejects_truncation_refusal_tools_and_reasoning_only(self):
        with ModelFixture() as fixture:
            for reason, content in (
                ("max_tokens", [dict(text='{"partial":')]),
                ("guardrail_intervened", [dict(text="refused")]),
                ("content_filtered", [dict(text="refused")]),
                ("tool_use", [dict(toolUse=dict(name="Bash"))]),
                ("end_turn", [dict(reasoningContent=dict(text="private"))]),
                ("end_turn", [dict(text="{}", toolUse=dict(name="Bash"))]),
            ):
                with self.subTest(reason=reason, content=content):
                    fixture.reply = json.dumps(dict(stopReason=reason,
                        output=dict(message=dict(role="assistant", content=content)))).encode()
                    connection = Connection(dict(protocol="bedrock-converse", baseUrl=fixture.base, modelId=MODEL))
                    with self.assertRaisesRegex(RuntimeError, "invalid response"):
                        connection("plan", "data")
                    self.assertEqual(connection.usage, [])

    def test_converse_complexity_fallback_keeps_original_schema_and_budget(self):
        with ModelFixture() as fixture:
            fixture.responses = [(400, b'{"message":"The compiled grammar is too large, which would cause performance issues."}')]
            settings = dict(protocol="bedrock-converse", baseUrl=fixture.base, modelId=MODEL,
                            responseFormat=planning_format("binding-plan"), maxTokens=24000,
                            reasoningEffort="medium")
            before = deepcopy(settings)
            connection = Connection(settings)
            self.assertEqual(json.loads(connection("binding-plan", "source")), {"ok": True})
            self.assertEqual(settings, before)
            self.assertEqual(len(fixture.requests), 2)
            strict, fallback = [row["payload"] for row in fixture.requests]
            self.assertIn("textFormat", strict["outputConfig"])
            self.assertEqual(fallback["outputConfig"], dict(effort="medium"))
            self.assertEqual(fallback["inferenceConfig"], dict(maxTokens=24000))
            self.assertEqual(strict["messages"], fallback["messages"])
            self.assertIn(json.dumps(settings["responseFormat"]["json_schema"]["schema"]),
                          fallback["system"][0]["text"])
            self.assertEqual(connection.usage[0]["total_tokens"], 7)

    def test_converse_other_errors_do_not_retry_or_expose_response(self):
        with ModelFixture() as fixture:
            for status in (400, 403, 429, 500):
                fixture.status, fixture.reply = status, b'{"message":"synthetic-secret"}'
                fixture.requests.clear()
                connection = Connection(dict(protocol="bedrock-converse", baseUrl=fixture.base, modelId=MODEL,
                                             responseFormat=planning_format("binding-plan")))
                with self.assertRaises(RuntimeError) as error:
                    connection("binding-plan", "source")
                self.assertNotIn("synthetic-secret", str(error.exception))
                self.assertEqual(len(fixture.requests), 1)

    def test_claude_code_uses_native_bedrock_with_only_dummy_credentials(self):
        with patch("policyweave.adapters.coding.shutil.which", return_value="/synthetic/claude"):
            coder = CodingAgent(dict(protocol="bedrock-converse", modelId=MODEL,
                baseUrl="https://bedrock-runtime.us-west-2.amazonaws.com", apiKey="synthetic-host-key"))
        self.assertEqual(coder.protocol, "bedrock-invoke")
        self.assertEqual(coder.name, "claude-code")
        self.assertTrue(coder.messages)
        environment = dict(value.split("=", 1) for value in coder.environment())
        self.assertEqual(environment["AWS_REGION"], "us-west-2")
        self.assertEqual(environment["AWS_BEARER_TOKEN_BEDROCK"], "policyweave-relay")
        self.assertEqual(environment["ANTHROPIC_BEDROCK_BASE_URL"], "http://127.0.0.1:8765")
        self.assertEqual(environment["CLAUDE_CODE_USE_BEDROCK"], "1")
        self.assertIn(MODEL, coder.arguments("rules"))
        self.assertNotIn("synthetic-host-key", repr([coder.environment(), coder.arguments("rules"), coder.mounts()]))
        self.assertEqual(CODING_PROVIDERS["bedrock"], ["claude"])
        with self.assertRaisesRegex(ValueError, "require a Claude model"):
            CodingAgent(dict(protocol="bedrock-converse", modelId="us.openai.fixture",
                             baseUrl="https://bedrock-runtime.us-west-2.amazonaws.com"))

    def test_invoke_relay_preserves_bytes_routes_and_host_auth(self):
        with ModelFixture() as fixture, tempfile.TemporaryDirectory() as directory:
            fixture.reply = b"\x00\x00synthetic-eventstream\xff"
            fixture.headers = {"Content-Type": "application/vnd.amazon.eventstream",
                               "x-amzn-bedrock-content-type": "application/json"}
            settings = dict(protocol="bedrock-converse", baseUrl=fixture.base,
                            modelId=MODEL, apiKey="synthetic-host-key")
            with ModelProxy(directory, settings, protocol="bedrock-invoke") as proxy:
                for operation in ("invoke", "invoke-with-response-stream", "count-tokens"):
                    payload = dict(anthropic_version="bedrock-2023-05-31", max_tokens=1234,
                                   messages=[dict(role="user", content="synthetic")])
                    route = "/model/" + MODEL + "/" + operation
                    status, body, content_type = proxy_request(proxy, route, payload,
                        {"Authorization": "Bearer synthetic-container-key"})
                    self.assertEqual((status, body, content_type), (200, fixture.reply, "application/vnd.amazon.eventstream"))
                    request = fixture.requests[-1]
                    self.assertEqual(request["path"], "/v1" + route)
                    self.assertEqual(request["payload"], payload)
                    headers = {name.lower(): value for name, value in request["headers"].items()}
                    self.assertEqual(headers["authorization"], "Bearer synthetic-host-key")
                    if operation == "invoke-with-response-stream":
                        self.assertEqual(headers["x-amzn-bedrock-accept"], "application/json")
                    self.assertNotIn("synthetic-container-key", repr(request))

    def test_encoded_model_route_is_pinned_and_canonical_upstream(self):
        with ModelFixture() as fixture, tempfile.TemporaryDirectory() as directory:
            model = "us.anthropic.claude-fixture-v1:0"
            settings = dict(protocol="bedrock-converse", baseUrl=fixture.base, modelId=model)
            with ModelProxy(directory, settings, protocol="bedrock-invoke") as proxy:
                route = "/model/" + model.replace(":", "%3A") + "/invoke"
                self.assertEqual(proxy_request(proxy, route, {})[0], 200)
                self.assertEqual(fixture.requests[0]["path"], "/v1" + route)
                self.assertEqual(proxy_request(proxy, route.replace("%3A", "%253A"), {})[0], 404)
                self.assertEqual(len(fixture.requests), 1)

    def test_invoke_relay_rejects_model_switches_redirects_and_other_routes(self):
        with ModelFixture() as fixture, tempfile.TemporaryDirectory() as directory:
            settings = dict(protocol="bedrock-converse", baseUrl=fixture.base,
                            modelId=MODEL, apiKey="synthetic-host-key")
            route = "/model/" + MODEL + "/invoke"
            with ModelProxy(directory, settings, protocol="bedrock-invoke") as proxy:
                for path, payload, expected in (
                    (route.replace(MODEL, "other-model"), {}, 404),
                    (route + "?beta=true", {}, 404),
                    ("/v1/messages", {}, 404), ("/models", {}, 404),
                    (route, dict(modelId="other-model"), 400),
                    (route, dict(model="other-model"), 400),
                ):
                    self.assertEqual(proxy_request(proxy, path, payload)[0], expected)
                self.assertEqual(fixture.requests, [])
                fixture.status = 307
                fixture.headers["Location"] = fixture.base + "/redirected"
                fixture.reply = b"synthetic-host-key"
                status, body, _ = proxy_request(proxy, route, {})
                self.assertEqual(status, 502)
                self.assertNotIn(b"synthetic-host-key", body)
                self.assertEqual(len(fixture.requests), 1)


if __name__ == "__main__":
    unittest.main()
