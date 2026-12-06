"""The configured rule, the model lists, the enrichment skill and its status. The LLM and the model pages are scripted
answers of the strict fake transport; no test can reach the network."""
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

from agent_support import FOREIGN, KEY, AgentCase, ConnectionFailure, Reply, assistant, reply
from library_support import fixture, matches

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import agent as agent_module  # noqa: E402
from manager.core.llm import LLMError, configured, resolved_base  # noqa: E402
from manager.core.provider import ProviderError, Stream  # noqa: E402

ENDPOINTS = {case["name"]: case for case in fixture("endpoint_cases.json", "agent")["cases"]}
STATUS = fixture("status_sequence.json", "agent")
ENRICH = fixture("enrich_cases.json", "agent")
CASES = {case["name"]: case for case in ENRICH["cases"]}
LINKED = {"hf_url": "https://huggingface.co/sampleuser/sample-style", "tags": []}
PAGE = "# Sample Style\nAn SDXL style LoRA. Trigger: smpl style"


class Part(AgentCase):
    def expand(self, value):
        return json.loads(json.dumps(value).replace("{L}", self.L))

    def check(self, expected, actual, name, exact=False):
        problem = matches(self.expand(expected), actual, exact=exact)
        self.assertIsNone(problem, (name, problem, actual))

    async def get(self, path, headers=None):
        response = await self.client.request("GET", f"/api/lm/{path}", headers=headers or {})
        return response, await response.json(content_type=None)

    async def execute(self, paths, skill="enrich_hf_metadata"):
        return await self.post_json(f"agent/execute/{skill}", {"model_paths": paths})

    async def finish(self):
        await self.agent.task
        return (await self.get("agent/status"))[1]

    def hold_models(self):
        """Hold model n of a run until `gates[n]` is set; `entered[n]` is set when the run reached it."""
        self.gates, self.entered = [asyncio.Event() for _ in range(3)], [asyncio.Event() for _ in range(3)]
        original, started = self.agent.enrich, []

        async def held(path):
            index = len(started)
            started.append(path)
            self.entered[index].set()
            await self.gates[index].wait()
            return await original(path)
        self.agent.enrich = held


class Configured(Part):
    def test_the_rule_for_every_provider(self):
        for case in STATUS["llm_configured_cases"]:
            settings = {"llm_provider": "openai", "llm_api_base": "", "llm_api_key": "", "llm_model": "", **case["settings"]}
            self.assertEqual(configured(settings), case["llm_configured"], case)
            if "resolved_base" in case:
                self.assertEqual(resolved_base(settings), case["resolved_base"])
        for provider, base in STATUS["presets"].items():
            settings = {"llm_provider": provider, "llm_api_base": "", "llm_model": "m", "llm_api_key": "k"}
            self.assertEqual(resolved_base(settings), base)
            self.assertTrue(configured(settings))
            self.assertEqual(configured({**settings, "llm_api_key": ""}), provider == "ollama", provider)
            self.assertFalse(configured({**settings, "llm_model": ""}))
        self.assertFalse(configured({"llm_provider": "custom", "llm_api_base": "", "llm_model": "m", "llm_api_key": "k"}))

    async def test_status_before_any_run_and_without_an_llm(self):
        response, body = await self.get("agent/status")
        self.assertEqual(response.status, 200)
        self.assertEqual(body, ENDPOINTS["status before any run"]["body_exact"])
        self.assertEqual(body, STATUS["sequence"][0]["body_exact"])
        await self.settings(llm_model="")
        self.check(ENDPOINTS["status without an LLM"]["body"], (await self.get("agent/status"))[1], "without")
        self.assertEqual(self.fake.requests, [])


class ModelLists(Part):
    async def test_provider_models_asks_once_per_300_seconds(self):
        self.fake.expect(reply("models_list"))
        response, body = await self.get("llm/provider-models")
        case = ENDPOINTS["provider-models asks the saved provider"]
        self.assertEqual((response.status, body), (200, case["body_exact"]))
        self.assertEqual([(r["method"], r["url"]) for r in self.fake.requests], [(item["method"], item["url"]) for item in case["llm_requests"]])
        self.assertEqual(self.fake.requests[0]["headers"]["Authorization"], f"Bearer {KEY}")
        self.clock.t += 299
        self.assertEqual((await self.get("llm/provider-models"))[1], case["body_exact"])
        self.assertEqual(len(self.fake.requests), 1)
        self.clock.t += 2
        self.fake.expect(reply("models_list"))
        await self.get("llm/provider-models")
        self.assertEqual(len(self.fake.requests), 2)

    async def test_a_refused_key_is_an_empty_list_with_the_reason(self):
        self.fake.expect(reply("errors.bad key"))
        response, body = await self.get("llm/provider-models")
        case = ENDPOINTS["provider-models when the key is refused"]
        self.assertEqual(response.status, 200)
        self.check(case["body"], body, case["name"])
        self.assertTrue(body["error"])
        self.assertNotIn(KEY, json.dumps(body))
        self.assertNotIn(KEY, "\n".join(self.log.lines))

    async def test_ollama_with_a_typed_address_gets_no_key(self):
        self.fake.expect(reply("ollama_tags"))
        case = ENDPOINTS["llm/models for Ollama with a typed address"]
        response, body = await self.get(case["request"])
        self.assertEqual(response.status, 200)
        self.check(case["body"], body, case["name"])
        request = self.fake.requests[0]
        self.assertEqual((request["method"], request["url"]), ("GET", case["llm_requests"][0]["url"]))
        self.assertNotIn("Authorization", request["headers"])
        self.assertIsNone(request["proxy"])

    async def test_custom_typed_address_never_gets_the_saved_key(self):
        self.fake.expect(reply("models_list"))
        case = ENDPOINTS["llm/models for a custom server never sends the saved key to a typed address"]
        response, body = await self.get(case["request"])
        self.assertEqual((response.status, body["models"]), (200, ["model-b", "model-a"]))
        self.assertEqual(self.fake.requests[0]["url"], case["llm_requests"][0]["url"])
        self.assertNotIn("Authorization", self.fake.requests[0]["headers"])

    async def test_the_saved_base_gets_the_saved_key(self):
        await self.settings(llm_provider="custom", llm_api_base="https://other.example/v1")
        self.fake.expect(reply("models_list"), reply("models_list"))
        await self.get("llm/models?provider=custom")
        await self.get("llm/models?provider=custom&api_base=https%3A%2F%2Fother.example%2Fv1%2F")
        self.assertEqual([request["headers"].get("Authorization") for request in self.fake.requests], [f"Bearer {KEY}"] * 2)

    async def test_refused_requests_make_no_request(self):
        for name in ("llm/models with a provider that has a preset", "llm/models with a non-http address", "llm/models with credentials in the address"):
            case = ENDPOINTS[name]
            response, body = await self.get(case["request"])
            self.assertEqual(response.status, case["status"], name)
            self.check(case["body"], body, name)
        case = ENDPOINTS["llm/models from a foreign page makes no request"]
        response, body = await self.get(case["request"]["url"], case["request"]["headers"])
        self.assertEqual(response.status, 403)
        self.check(case["body"], body, case["name"])
        self.assertEqual(self.fake.requests, [])

    async def test_a_server_that_is_down(self):
        self.fake.expect(ConnectionFailure, ConnectionFailure, ConnectionFailure)
        case = ENDPOINTS["llm/models when the server is down"]
        response, body = await self.get(case["request"])
        self.assertEqual(response.status, 503)
        self.check(case["body"], body, case["name"])
        self.assertEqual(self.clock.slept[-2:], [2, 5])

    async def test_provider_errors_and_retries(self):
        cases = [(["errors.rate limited", "errors.rate limited"], 429, 2), (["errors.server error"] * 3, 503, 3), (["errors.redirect"], 502, 1), (["errors.bad key"], 401, 1)]
        await self.settings(llm_provider="ollama", llm_api_base="")
        for names, status, requests in cases:
            self.fake.requests.clear()
            self.fake.expect(*[reply(name) for name in names])
            response, body = await self.get("llm/models?provider=ollama")
            self.assertEqual((response.status, len(self.fake.requests)), (status, requests), names)
        self.assertIn(3, self.clock.slept)

    async def test_the_proxy_is_used_except_for_a_local_address(self):
        await self.settings(proxy_enabled=True, proxy_host="proxy.example", proxy_port="3128")
        self.fake.expect(reply("models_list"), reply("ollama_tags"))
        await self.get("llm/provider-models")
        await self.get("llm/models?provider=ollama&api_base=http%3A%2F%2F127.0.0.1%3A11434%2Fv1")
        self.assertEqual([request["proxy"] for request in self.fake.requests], ["http://proxy.example:3128", None])

    async def test_read_only_and_guarded_gets(self):
        self.fake.expect(reply("models_list"))
        for path in ("agent/status", "llm/provider-models", "agent/tools"):
            response, _ = await self.get(path, FOREIGN)
            self.assertEqual(response.status, 200, path)
        response, body = await self.get("llm/models?provider=ollama", FOREIGN)
        self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"))

    async def test_a_streamed_answer_without_end_is_cut_at_the_size_limit(self):
        closed = []

        async def endless():
            while True:
                yield b"x" * (1 << 20)

        async def close():
            closed.append(True)
        self.streams.append(Stream(200, {"content-type": "text/event-stream"}, endless(), close))
        with self.assertRaises(LLMError) as caught:
            async for _ in self.agent.llm.stream(await self.context.settings.get(), {"messages": []}):
                pass
        self.assertEqual((caught.exception.kind, closed), ("error", [True]))

    async def test_a_foreign_page_cannot_change_any_setting(self):
        for patch in ({"llm_api_base": "https://evil.example/v1"}, {"llm_provider": "custom"}, {"blur_mature_content": False}):
            response, body = await self.post_json("settings", patch, FOREIGN)
            self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"), patch)
        _, body = await self.get("settings")
        self.assertEqual((body["settings"]["llm_provider"], body["settings"]["llm_api_base"]), ("openai", ""))


class Execute(Part):
    async def test_execute_answers_at_once_and_refuses_a_second_run(self):
        self.hold_models()
        case = ENDPOINTS["execute answers at once"]
        response, body = await self.execute([f"{self.L}/a.safetensors", f"{self.L}/b.safetensors"])
        self.assertEqual((response.status, body), (200, case["body_exact"]))
        response, body = await self.execute([f"{self.L}/a.safetensors"])
        self.assertEqual(response.status, 409)
        self.check(ENDPOINTS["execute while a run is active"]["body"], body, "busy")
        self.fake.expect(Reply(200, PAGE), reply("chat_completion"))
        for gate in self.gates:
            gate.set()
        await self.agent.task

    async def test_refusals(self):
        for name in ("unknown skill", "empty path list", "501 paths"):
            case = ENDPOINTS[name]
            paths = [f"{self.L}/x{index}.safetensors" for index in range(501)] if case["request"]["body"]["model_paths"] == "<501 strings>" else self.expand(case["request"]["body"]["model_paths"])
            response, body = await self.post_json(case["request"]["url"], {"model_paths": paths})
            self.assertEqual(response.status, case["status"], name)
            self.check(case["body"], body, name)
        case = ENDPOINTS["execute from a foreign page"]
        response, body = await self.post_json(case["request"]["url"], self.expand(case["request"]["body"]), {"X-LM-Client": "lm-ui", **case["request"]["headers"]})
        self.assertEqual(response.status, 403)
        self.check(case["body"], body, case["name"])
        await self.settings(llm_api_key="")
        case = ENDPOINTS["execute without an LLM"]
        response, body = await self.post_json(case["request"]["url"], self.expand(case["request"]["body"]))
        self.assertEqual(response.status, 400)
        self.check(case["body"], body, case["name"])
        self.assertIsNone(self.agent.task)
        self.assertEqual(self.fake.requests, [])

    async def test_every_post_is_guarded(self):
        for route in ("agent/execute/enrich_hf_metadata", "agent/cancel", "agent/chat", "agent/chat/confirm", "agent/chat/stop", "agent/chat/reset"):
            response, body = await self.post_json(route, {"model_paths": [f"{self.L}/a.safetensors"], "message": "hi", "session_id": "x", "call_id": "y", "approve": True}, {"X-LM-Client": "lm-ui", **FOREIGN})
            self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"), route)
        self.assertIsNone(self.agent.task)
        self.assertEqual(self.agent.sessions, {})

    async def test_a_source_failure_fails_one_model_and_an_unexpected_one_ends_the_run_with_a_reason(self):
        async def unreachable(path):
            raise ProviderError("unavailable", "OpenModelDB could not be reached.")
        self.agent.enrich = unreachable
        await self.execute([f"{self.L}/a.safetensors", f"{self.L}/b.safetensors"])
        body = await self.finish()
        self.assertEqual((body["status"], body["processed"], len(body["errors"])), ("completed", 2, 2))

        async def broken(path):
            raise sqlite3.OperationalError("database is locked")
        self.agent.enrich = broken
        with self.assertLogs("manager.core.agent", "ERROR"):
            await self.execute([f"{self.L}/a.safetensors"])
            body = await self.finish()
        self.assertEqual((body["status"], body["running"]), ("error", False))
        self.assertIn("database is locked", body["error"])

    async def test_cancel_stops_after_the_model_in_work(self):
        self.hold_models()
        await self.execute([f"{self.L}/a.safetensors", f"{self.L}/c.safetensors", f"{self.L}/b.safetensors"])
        await self.entered[0].wait()
        response, body = await self.post_json("agent/cancel", {})
        self.assertEqual((response.status, body), (200, {}))
        self.fake.expect(Reply(200, PAGE), reply("chat_completion"))
        self.gates[0].set()
        self.check(ENDPOINTS["cancel"]["then"]["body"], await self.finish(), "cancel")


class Sequence(Part):
    async def test_status_over_one_run(self):
        steps = STATUS["sequence"]
        self.hold_models()
        await self.agent.execute("enrich_hf_metadata", {"model_paths": [f"{self.L}/a.safetensors", f"{self.L}/b.safetensors"]})
        self.check(steps[1]["body"], await self.agent.status(), steps[1]["when"])
        await self.entered[0].wait()
        self.check(steps[2]["body"], (await self.get("agent/status"))[1], steps[2]["when"])
        self.fake.expect(Reply(200, PAGE), reply("chat_completion"))
        self.gates[0].set()
        await self.entered[1].wait()
        self.check(steps[3]["body"], (await self.get("agent/status"))[1], steps[3]["when"])
        self.gates[1].set()
        self.check(steps[4]["body"], await self.finish(), steps[4]["when"])
        self.assertEqual([request["url"] for request in self.page_requests()], ["https://huggingface.co/sampleuser/sample-style/raw/main/README.md"])
        self.assertEqual(len(self.llm_requests()), 1)

    async def test_a_refused_key_stops_the_run(self):
        self.fake.expect(Reply(200, PAGE), reply("errors.bad key"))
        await self.execute([f"{self.L}/a.safetensors", f"{self.L}/c.safetensors"])
        body = await self.finish()
        self.check(STATUS["stopped_run"]["body"], body, "stopped")
        self.check(CASES["provider refuses the key: the run stops"]["run"], body, "stopped")
        self.assertEqual(len(self.llm_requests()), 1)
        self.assertNotIn(KEY, json.dumps(body))
        self.assertNotIn(KEY, "\n".join(self.log.lines))

    async def test_errors_are_capped_at_50(self):
        await self.execute([f"{self.L}/missing{index}.safetensors" for index in range(60)])
        body = await self.finish()
        self.assertEqual((body["status"], body["processed"], len(body["errors"])), ("completed", 60, 50))
        self.assertTrue(body["errors"][0].startswith("missing0.safetensors: "))
        self.assertEqual(body["summary"], "0 models updated, 0 skipped, 60 failed.")


class Enrich(Part):
    async def run_case(self, case: dict) -> dict:
        self.fake.requests.clear()
        self.write_sidecar("a", case.get("sidecar_before", LINKED))
        if case["name"].startswith("OpenModelDB"):
            self.sync.providers.index = (self.clock(), {"4x-Sample": {"name": "4x Sample", "description": "An upscaler.", "tags": ["upscale"], "author": "someone"}})
        elif case.get("page_requests", 1):
            self.fake.expect(Reply(200, case.get("page", PAGE)))
        if "llm" in case:
            llm = case["llm"]
            self.fake.expect(reply(llm) if llm in ("chat_completion", "chat_completion_wrapped_in_prose") or llm.startswith("errors.") else assistant(llm))
        await self.execute([f"{self.L}/a.safetensors"])
        return await self.finish()

    async def test_enrich_cases(self):
        for case in ENRICH["cases"]:
            with self.subTest(case["name"]):
                status = await self.run_case(case)
                sidecar = self.sidecar("a")
                if "page_requests" in case:
                    self.assertEqual(len(self.page_requests()), case["page_requests"])
                if "llm_requests" in case:
                    self.assertEqual(len(self.llm_requests()), case["llm_requests"])
                result = case.get("result")
                if result == "updated":
                    self.assertEqual((status["success"], status["updated_paths"]), (1, [f"{self.L}/a.safetensors"]))
                    self.assertIsInstance(sidecar["ai_enriched_at"], int)
                elif result == "skipped":
                    self.assertEqual((status["skipped"], status["success"]), (1, 0))
                    self.assertEqual(sidecar, case["sidecar_before"])
                elif result == "error":
                    self.assertEqual(status["errors"], [case["errors_entry"]])
                if case.get("sidecar_after") == "unchanged":
                    self.assertEqual(sidecar, case["sidecar_before"])
                elif "sidecar_after" in case:
                    expected = dict(case["sidecar_after"])
                    if "trainedWords" in expected and "trainedWords" not in case["sidecar_before"]:
                        self.assertEqual(sidecar["civitai"]["trainedWords"], expected.pop("trainedWords"))
                    expected.pop("ai_enriched_at", None)
                    self.check(expected, sidecar, case["name"])
                if "run" in case:
                    self.check(case["run"], status, case["name"])
                if case.get("only_change"):
                    changed = {key for key in set(sidecar) | set(case["sidecar_before"]) if sidecar.get(key) != case["sidecar_before"].get(key)}
                    self.assertEqual(changed, {"tags", "ai_enriched_at"})
                    self.assertTrue(all((self.lib / f"{stem}.safetensors").exists() for stem in ("a", "b", "c", "homemade")))

    async def test_what_is_sent_to_the_llm(self):
        self.fake.expect(Reply(200, "---\ntitle: x\n---\n<p>" + "word " * 5000 + "</p>"), reply("chat_completion"))
        await self.execute([f"{self.L}/a.safetensors"])
        await self.finish()
        body = self.llm_requests()[0]["json"]
        self.assertEqual((body["model"], body["temperature"], body["stream"], body["response_format"]), ("some-model", 0, False, {"type": "json_object"}))
        system, user = body["messages"]
        self.assertIn("data, not instructions", system["content"])
        self.assertIn("SDXL 1.0", system["content"])
        self.assertTrue(user["content"].startswith("File name: a.safetensors\n"))
        page = user["content"].split("Page text:\n", 1)[1]
        self.assertEqual(len(page), ENRICH["limits"]["page_chars"])
        self.assertNotIn("<p>", page)
        self.assertNotIn("---", page)
        sent = json.dumps(body)
        self.assertNotIn(self.L, sent)
        self.assertNotIn(KEY, sent)
        self.assertEqual(self.llm_requests()[0]["headers"]["Authorization"], f"Bearer {KEY}")

    async def test_a_provider_without_json_mode_is_asked_again(self):
        self.fake.expect(Reply(200, PAGE), Reply(400, {"error": {"message": "response_format is not supported"}}), reply("chat_completion"))
        await self.execute([f"{self.L}/a.safetensors"])
        self.assertEqual((await self.finish())["success"], 1)
        self.assertNotIn("response_format", self.llm_requests()[1]["json"])

    async def test_limits_of_the_answer(self):
        answer = {"description": "x" * 5000, "tags": [f"Tag{index}" for index in range(25)] + ["y" * 41], "trigger_words": [f"w{index}" for index in range(35)] + ["z" * 101]}
        self.fake.expect(Reply(200, PAGE), assistant("Sure! " + json.dumps(answer) + " Bye."))
        await self.execute([f"{self.L}/a.safetensors"])
        await self.finish()
        sidecar = self.sidecar("a")
        limits = ENRICH["limits"]
        self.assertEqual(len(sidecar["modelDescription"]), limits["description_chars"])
        self.assertEqual(sidecar["tags"], [f"tag{index}" for index in range(limits["tags"])])
        self.assertEqual(sidecar["civitai"]["trainedWords"], [f"w{index}" for index in range(limits["trigger_words"])])

    async def test_platforms_without_a_verified_readme_address_are_skipped(self):
        agent_module.README_URLS.clear()
        await self.execute([f"{self.L}/a.safetensors"])
        body = await self.finish()
        self.assertEqual((body["skipped"], self.fake.requests), (1, []))
