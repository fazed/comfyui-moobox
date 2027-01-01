"""The bridge routes B1-B6 with the fake transport (without the K routes)."""
import asyncio
import json
import sqlite3
import unittest

from bridge_support import CANVAS, CROSS_SITE, ENDPOINTS, NOW, REGISTRY, SENDS, BridgeCase, FakeTabs
from manager.core.bridge import Bridge, CAPTURE_WORKFLOW, LORA_CODE, OPEN_WORKFLOW
from manager.core.sidecar import DetailError
from recipes_support import IDS, RecipeCase
from wait_support import until

K_ROUTES = ("workflows/",)


class Registry(BridgeCase):
    async def run_steps(self, steps):
        for step in steps:
            if "connected" in step:
                self.fake.tabs = set(step["connected"])
            elif "post_many" in step:
                for number in range(1, 18):
                    await self.register({"client_id": f"t{number:02}", "workflow": None, "nodes": [self.report("tab_b")["nodes"][0]]})
                self.fake.tabs = set(step["then_connected"])
            elif "post" in step:
                post = step["post"]
                if "report" in post:
                    body = json.dumps(self.report(post["report"], post.get("client_id")))
                elif "body" in post:
                    body = json.dumps(self.sub(post["body"]))
                elif post["generate"].startswith("2001 nodes"):
                    body = json.dumps({"client_id": "tab-a", "workflow": None, "nodes": [{**self.report("tab_b")["nodes"][0], "id": number, "comfy_class": "X", "title": "x"} for number in range(2001)]})
                else:
                    body = json.dumps({"client_id": "tab-a", "workflow": None, "nodes": [], "padding": "x" * (1024 * 1024)})
                response, answer = await self.call("POST", "/api/lm/register-nodes", data=body, headers={"Content-Type": "application/json", **CANVAS, **step.get("headers", {})})
                self.check_step(step, response, answer)
            elif step["get"].startswith(K_ROUTES):
                continue
            else:
                response, answer = await self.call("GET", f"/api/lm/{step['get']}")
                self.check_step(step, response, answer)

    def check_step(self, step, response, answer):
        self.assertEqual(response.status, step.get("status", 200), (step, answer))
        if "body_exact" in step:
            expected = json.loads(json.dumps(step["body_exact"]))
            nodes = expected.get("data", {}).get("nodes")
            if isinstance(nodes, str) and nodes.startswith("<nodes:"):
                expected["data"]["nodes"] = self.nodes(nodes[7:-1])
            self.check_exact(expected, answer)
        if "body" in step:
            self.check(step["body"], answer)

    async def test_registry_cases(self):
        for case in REGISTRY["cases"]:
            if case.get("settings") or case.get("standalone"):
                continue
            with self.subTest(case["name"]):
                self.bridge.reports.clear()
                await self.run_steps(case["steps"])

    async def test_expected_keys(self):
        self.fake.tabs = {"tab-a"}
        for name, keys in REGISTRY["expected_keys"].items():
            await self.register(self.report(name, "tab-a"))
            self.assertEqual(list((await self.call("GET", "/api/lm/get-registry"))[1]["data"]["nodes"]), keys)

    async def test_failure_words_carry_a_sentence(self):
        response, body = await self.call("GET", "/api/lm/get-registry")
        self.assertEqual((response.status, body["error"], body["code"]), (200, "Empty Registry", "empty_registry"))
        self.assertTrue(body["message"])

    def test_states_of_connected_tabs_with_a_workflow(self):
        bridge = Bridge(FakeTabs())
        bridge.transport.tabs = {"tab-a", "tab-b", "tab-c"}
        for name in ("tab_a", "tab_b", "tab_c_clean"):
            bridge.register(self.report(name))
        expected = self.sub(REGISTRY["cases"][9]["steps"][4]["body_exact"]["states"])
        self.assertEqual(sorted(bridge.states(), key=lambda state: state["client_id"]), expected)
        bridge.transport.tabs = {"tab-a", "tab-c"}
        self.assertEqual([state["client_id"] for state in bridge.states()], ["tab-c"])
        self.assertEqual(Bridge().states(), [])
        self.assertTrue(Bridge().standalone)


class Standalone(BridgeCase):
    standalone = True

    async def test_standalone_answers(self):
        case = next(case for case in REGISTRY["cases"] if case.get("standalone"))
        response, body = await self.call("GET", "/api/lm/get-registry")
        self.assertEqual(response.status, 503)
        self.check_exact(case["steps"][0]["body_exact"], body)
        self.assertTrue(body["message"])
        for path, body in (("register-nodes", self.report("tab_a")), ("update-lora-code", {"lora_code": "<lora:alpha:1>"}),
                           ("update-node-widget", {"widget_name": "ckpt_name", "value": "a", "node_ids": [{"node_id": 9, "graph_id": None}]}),
                           (f"recipe/{IDS['r1']}/send-workflow", None)):
            response, answer = await self.call("POST", f"/api/lm/{path}", json=body, headers=CANVAS)
            self.assertEqual((response.status, answer["error"], answer["code"]), (400, "Standalone Mode Active", "standalone"), path)
        self.assertEqual(self.fake.sent, [])


class Sends(BridgeCase):
    async def run_case(self, case):
        self.bridge.reports.clear()
        self.fake.sent.clear()
        connection = sqlite3.connect(self.context.library.database.path)
        connection.execute("DELETE FROM usage")
        connection.commit()
        connection.close()
        exclusions = case.get("settings", {}).get("send_to_workflow_exclusions", {"node_classes": [], "title_patterns": []})
        response, body = await self.call("POST", "/api/lm/settings", json={"send_to_workflow_exclusions": exclusions})
        self.assertEqual(response.status, 200, body)
        if case.get("standalone"):
            self.bridge.transport = None
        for tab in [] if case.get("standalone") else case.get("tabs", [{"connect": "tab-a", "report": "tab_a"}]):
            await self.connect(tab["connect"], tab["report"])
        self.fake.answer = None
        if case.get("reply") is not None:
            self.tab_replies(case["reply"], case.get("reply_status", 200))
        elif "reply" in case:
            self.bridge.waits = {event: 0.05 for event in self.bridge.waits}
        request = case["request"]
        response, body = await self.call("POST", f"/api/lm/{request['path']}", json=self.sub(request.get("json")), headers=CANVAS)
        await self.settle()
        self.assertEqual(response.status, case["status"], body)
        if "body_exact" in case:
            self.check_exact(case["body_exact"], body)
        if "body" in case:
            self.check(case["body"], body)
        if "emits" in case:
            sent = [(event, {key: value for key, value in data.items() if key != "request_id"}, sid) for event, data, sid in self.fake.sent]
            expected = [(item["event"], self.sub(item.get("data")), item["sid"]) for item in case["emits"]]
            if case.get("targets_order_free"):
                sent = [(event, {**data, "targets": sorted(data["targets"], key=str)}, sid) for event, data, sid in sent]
                expected = [(event, {**data, "targets": sorted(data["targets"], key=str)}, sid) for event, data, sid in expected]
            self.assertEqual([(event, sid) for event, _, sid in sent], [(event, sid) for event, _, sid in expected])
            for (_, data, _), (_, wanted, _) in zip(sent, expected):
                if wanted is not None:
                    self.assertEqual(data, wanted)
        for name, value in case.get("last_sent", {}).items():
            self.assertEqual((await self.last_sent())[name], value, name)
        self.bridge.transport = self.fake
        self.bridge.waits = dict(Bridge().waits)

    async def test_lora_code_cases(self):
        for case in SENDS["lora_code"]:
            with self.subTest(case["name"]):
                await self.run_case(case)

    async def test_widget_cases(self):
        for case in SENDS["widget"]:
            with self.subTest(case["name"]):
                await self.run_case(case)

    async def test_invalid_bodies_emit_nothing(self):
        await self.connect("tab-a", "tab_a")
        for path, cases in (("update-lora-code", SENDS["lora_code_invalid"]), ("update-node-widget", SENDS["widget_invalid"])):
            for case in cases:
                with self.subTest(path=path, why=case["why"]):
                    if "text" in case:
                        data = case["text"]
                    elif case.get("generate", "").startswith("lora_code"):
                        data = json.dumps({"lora_code": "<lora:alpha:1>" + "x" * (16385 - 14)})
                    elif "generate" in case:
                        data = json.dumps({"lora_code": "<lora:alpha:1>", "node_ids": [{"node_id": 7, "graph_id": None}] * 257})
                    else:
                        data = json.dumps(case["json"])
                    response, body = await self.call("POST", f"/api/lm/{path}", data=data, headers={"Content-Type": "application/json", **CANVAS})
                    self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"), body)
        self.assertEqual(self.fake.sent, [])

    async def test_last_sent_sorts_the_list(self):
        await self.connect("tab-a", "tab_a")
        self.tab_replies({"results": [{"node_id": 7, "graph_id": None, "success": True}]})
        await self.call("POST", "/api/lm/update-lora-code", json={"lora_code": "<lora:styles/beta:1>", "node_ids": [{"node_id": 7, "graph_id": None}]}, headers=CANVAS)
        await self.settle()
        response, body = await self.call("GET", "/api/lm/loras/list?sort_by=last_sent:desc")
        self.assertEqual([item["file_name"] for item in body["items"]][0], "beta")
        self.assertEqual(body["items"][0]["last_sent_at"], NOW)

    async def test_text_node_id_names_the_integer(self):
        await self.connect("tab-a", "tab_a")
        self.tab_replies({"results": [{"node_id": 7, "graph_id": None, "success": True}]})
        response, body = await self.call("POST", "/api/lm/update-lora-code", json={"lora_code": "<lora:alpha>", "node_ids": [{"node_id": "7", "graph_id": None}]}, headers=CANVAS)
        await self.settle()
        self.assertEqual(body["results"], [{"node_id": 7, "graph_id": None, "success": True}])


class Replies(BridgeCase):
    async def waiting(self):
        """An update-lora-code that waits for tab-a, and its event's request_id."""
        await self.connect("tab-a", "tab_a")
        task = asyncio.create_task(self.call("POST", "/api/lm/update-lora-code", json={"lora_code": "<lora:alpha:1>", "node_ids": [{"node_id": 7, "graph_id": None}]}, headers=CANVAS))
        await until(lambda: self.fake.sent)
        return task, self.fake.sent[-1][1]["request_id"]

    async def post_reply(self, body, **kwargs):
        return await self.call("POST", "/api/lm/bridge/reply", json=body, headers=CANVAS, **kwargs)

    async def test_reply_cases(self):
        cases = {case["name"]: case for case in SENDS["reply"]}
        for name in ("unknown request id", "missing fields"):
            response, body = await self.post_reply(cases[name]["post"])
            self.assertEqual(response.status, cases[name]["status"], name)
            self.check(cases[name].get("body", {}), body)
        task, request_id = await self.waiting()
        for name in ("reply from another tab", "reply of the wrong shape"):
            response, body = await self.post_reply({**cases[name]["post"], "request_id": request_id})
            self.assertEqual(response.status, cases[name]["status"], name)
        right = {"request_id": request_id, "client_id": "tab-a", "results": [{"node_id": 7, "graph_id": None, "success": True}]}
        response, body = await self.post_reply(right)
        self.assertEqual((response.status, body), (200, {"success": True}))
        response, body = await task
        self.assertEqual(response.status, 200, body)
        response, body = await self.post_reply({**right, "results": []})
        self.assertEqual((response.status, body["code"]), (404, "unknown_request"))

    async def test_too_large(self):
        response, body = await self.post_reply(None, data=b"{" + b" " * (32 * 1024 * 1024) + b"}")
        self.assertEqual((response.status, body["code"]), (413, "too_large"))

    async def test_waiter_is_gone_after_a_timeout(self):
        self.bridge.waits[LORA_CODE] = 0.05
        task, request_id = await self.waiting()
        response, body = await task
        self.assertEqual((response.status, body["code"], body["error"]), (504, "timeout", "ComfyUI did not answer in time."))
        self.assertEqual(self.bridge.waiters, {})
        response, body = await self.post_reply({"request_id": request_id, "client_id": "tab-a", "results": []})
        self.assertEqual(response.status, 404)
        self.assertEqual((await self.last_sent())["alpha.safetensors"], None)

    async def test_waiter_is_gone_when_its_client_goes_away(self):
        await self.connect("tab-a", "tab_a")
        task = asyncio.create_task(self.bridge.send_lora_code({"lora_code": "<lora:alpha:1>"}, {}))
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.bridge.waiters), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.bridge.waiters, {})


class Capture(BridgeCase):
    """The parts the bridge owns, for the K4 route of a later pass."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.fake.tabs = {"tab-b", "tab-c"}
        self.bridge.register(self.report("tab_c_clean"))
        self.bridge.register(self.report("tab_b"))
        self.path = self.sub("{W}/portrait.json")

    async def test_dirty_tab_is_asked_and_its_reply_waits_for_the_write(self):
        self.bridge.register(self.report("tab_c_clean"))
        self.tab_replies({"workflow": {"nodes": [], "links": []}})
        async with self.bridge.capture(self.path) as captured:
            self.assertEqual((captured.client_id, captured.workflow), ("tab-b", {"nodes": [], "links": []}))
            self.assertEqual(self.replies, [])
            captured.finish({"saved": True, "sha256": "d" * 64})
        await self.settle()
        self.assertEqual(self.fake.sent[0][0], CAPTURE_WORKFLOW)
        self.assertEqual(set(self.fake.sent[0][1]), {"request_id", "file_path"})
        self.assertEqual(self.replies, [(200, {"success": True, "saved": True, "sha256": "d" * 64})])

    async def test_an_error_inside_answers_the_tab(self):
        self.tab_replies({"workflow": {"nodes": [], "links": []}})
        with self.assertRaises(DetailError):
            async with self.bridge.capture(self.path):
                raise DetailError("no_changes", "no_changes", 400)
        await self.settle()
        self.assertEqual(self.replies, [(200, {"success": True, "saved": False, "error": "no_changes"})])

    async def test_failures(self):
        with self.assertRaises(DetailError) as raised:
            async with self.bridge.capture(self.sub("{W}/other.json")):
                pass
        self.assertEqual((raised.exception.code, str(raised.exception), raised.exception.status), ("not_open", "not_open", 400))
        for word in ("not_open", "cancelled"):
            self.tab_replies({"error": word})
            with self.assertRaises(DetailError) as raised:
                async with self.bridge.capture(self.path):
                    pass
            await self.settle()
            self.assertEqual((raised.exception.code, str(raised.exception), raised.exception.status), (word, word, 400))
            self.assertEqual(self.replies, [(200, {"success": True})])
        self.fake.answer = None
        self.bridge.waits[CAPTURE_WORKFLOW] = 0.05
        with self.assertRaises(DetailError) as raised:
            async with self.bridge.capture(self.path):
                pass
        self.assertEqual((raised.exception.code, str(raised.exception), raised.exception.status), ("timeout", "timeout", 400))
        self.assertEqual(self.bridge.waiters, {})


class OpenWorkflow(BridgeCase):
    async def test_open_workflow_for_k1(self):
        await self.connect("tab-a", "empty")
        self.tab_replies({"opened": True})
        await self.bridge.open_workflow({"nodes": []}, "ui", "Portrait flow", "D:/wf/portrait.json", "a" * 64)
        await self.settle()
        event, data, sid = self.fake.sent[0]
        self.assertEqual((event, sid), (OPEN_WORKFLOW, "tab-a"))
        self.assertEqual({key: value for key, value in data.items() if key != "request_id"},
                         {"workflow": {"nodes": []}, "format": "ui", "name": "Portrait flow", "file_path": "D:/wf/portrait.json", "sha256": "a" * 64, "discard": False})

    async def test_a_page_without_the_question_still_opens_a_workflow_without_a_file(self):
        response, _ = await self.call("POST", "/api/lm/register-nodes", json={**self.report("empty", "tab-a"), "version": 1}, headers=CANVAS)
        self.assertEqual(response.status, 200)
        self.fake.tabs.add("tab-a")
        self.tab_replies({"opened": True, "name": "Recipe", "missing_nodes": []})
        answer = await self.bridge.open_workflow({"nodes": []}, "ui", "Recipe", None, None)
        await self.settle()
        self.assertEqual(answer["name"], "Recipe")
        with self.assertRaises(DetailError) as raised:
            await self.bridge.open_workflow({"nodes": []}, "ui", "Portrait flow", "D:/wf/portrait.json", "a" * 64)
        self.assertEqual((raised.exception.code, raised.exception.status), ("old_page", 409))


class Endpoints(BridgeCase):
    routes = [route for route in ENDPOINTS["routes"] if route["id"].startswith("B")]

    def path_of(self, route):
        return route["path"].replace("{id}", IDS["r1"])

    async def test_posts_have_no_get_form(self):
        for route in self.routes:
            if route["method"] == "POST":
                response, _ = await self.call("GET", self.path_of(route))
                self.assertIn(response.status, (404, 405), route["path"])

    async def test_posts_refuse_cross_site_requests(self):
        await self.connect("tab-a", "tab_a")
        for route in self.routes:
            if route["guard"] == "cross_site":
                response, body = await self.call("POST", self.path_of(route), json={}, headers={**CROSS_SITE, "X-LM-Client": None})
                self.assertEqual((response.status, body), (ENDPOINTS["blocked"]["status"], {**body, **ENDPOINTS["blocked"]["body"]}), route["path"])
        response, _ = await self.call("GET", "/api/lm/get-registry", headers={**CROSS_SITE, "X-LM-Client": None})
        self.assertEqual(response.status, 200)
        self.assertEqual(self.fake.sent, [])

    async def test_examples(self):
        for example in ENDPOINTS["examples"]:
            if example["id"] not in ("B1", "B2", "B5"):
                continue
            if example["id"] == "B1":
                await self.connect("tab-a", "tab_b")
            request = example["request"]
            if "get" in request:
                response, body = await self.call("GET", f"/api/lm/{request['get']}")
            else:
                response, body = await self.call("POST", f"/api/lm/{request['post']}", json=request["json"], headers=CANVAS)
            self.assertEqual(response.status, example["status"], example["id"])
            self.check_exact(example["body_exact"], body)


class RecipeWorkflow(RecipeCase):
    """B6 over the recipes."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.fake_tabs = FakeTabs()
        self.context.bridge.transport = self.fake_tabs
        self.cases = {case["name"]: case for case in SENDS["open_recipe_workflow"]["cases"]}

    async def connect(self, sid="tab-a", nodes=None):
        self.fake_tabs.tabs.add(sid)
        response, _ = await self.call("POST", "/api/lm/register-nodes", json={"client_id": sid, "workflow": None, "nodes": nodes or []}, headers=CANVAS)
        self.assertEqual(response.status, 200)

    def answer_with(self, reply):
        async def answer(event, data, sid):
            await asyncio.sleep(0)
            response, _ = await self.call("POST", "/api/lm/bridge/reply", json={"request_id": data["request_id"], "client_id": sid, **reply}, headers=CANVAS)
            self.assertEqual(response.status, 200)
        self.fake_tabs.answer = answer

    async def send(self, recipe):
        response, body = await self.call("POST", f"/api/lm/recipe/{recipe}/send-workflow", headers=CANVAS)
        await asyncio.gather(*self.fake_tabs.tasks)
        return response, body

    async def test_sent_after_opened(self):
        await self.connect()
        self.answer_with(self.cases["sent"]["reply"])
        response, body = await self.send(IDS["r1"])
        self.assertEqual((response.status, body), (200, {"success": True, "sent": True}))
        [(event, data, sid)] = self.fake_tabs.sent
        self.assertEqual((event, sid, data["format"], data["file_path"], data["sha256"]), (OPEN_WORKFLOW, "tab-a", "ui", None, None))
        self.assertIsInstance(data["workflow"], dict)
        self.assertTrue(data["name"])

    async def test_editor_could_not_load_it(self):
        await self.connect()
        case = self.cases["the editor could not load it"]
        self.answer_with(case["reply"])
        response, body = await self.send(IDS["r1"])
        self.assertEqual(response.status, 400)
        self.assertEqual((body["code"], body["error"]), ("send_failed", case["reply"]["error"]))

    async def test_failures(self):
        response, body = await self.send(IDS["r1"])
        self.assertEqual((response.status, body["code"], body["error"]), (409, "no_tab", "No ComfyUI tab is open."))
        await self.connect()
        response, body = await self.send(IDS["r2"])
        self.assertEqual((response.status, body["code"], body["error"]), (404, "no_workflow", "no_workflow"))
        self.assertTrue(body["message"])
        response, body = await self.send("ffffffffffffffffffffffffffffffff")
        self.assertEqual((response.status, body["code"]), (404, "not_found"))
        self.context.bridge.waits[OPEN_WORKFLOW] = 0.05
        response, body = await self.send(IDS["r1"])
        self.assertEqual((response.status, body["code"]), (504, "timeout"))
        self.assertEqual([event for event, _, _ in self.fake_tabs.sent], [OPEN_WORKFLOW])


if __name__ == "__main__":
    unittest.main()
