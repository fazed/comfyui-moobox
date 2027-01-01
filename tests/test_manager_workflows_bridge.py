"""The workflow routes that talk to a ComfyUI tab (workflow_cases.json: send_to_comfy, update_from_comfy, K3 through the registry
fixtures). A tab is a sid in the fake transport plus a B2 post; its reply is a B5 post made when the fake records an event."""
import asyncio
import itertools
import json
import re
import unittest
from pathlib import Path

from bridge_support import CANVAS, REGISTRY, FakeTabs, node_of
from filelibs_support import DOCUMENTS, FileLibraryCase, fixture
from manager.core.bridge import WAITS

CASES = fixture("workflow_cases.json", "bridge")
MARKER = {"file_path": "{W}/portrait.json", "sha256": "{c64}", "dirty": True}
EXTRA = {"ds": {"scale": 0.5, "offset": [10, 20]}}
VAE = {"id": 5, "type": "VAELoader", "pos": [0, 600], "size": [300, 60], "flags": {}, "order": 4, "mode": 0, "inputs": [], "outputs": [], "properties": {}, "widgets_values": ["ae.safetensors"]}


class Tabs(FileLibraryCase):
    standalone = False

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.bridge = self.context.bridge
        self.fake = FakeTabs()
        if not self.standalone:
            self.bridge.transport = self.fake
        self.bridge.clock = itertools.count(1).__next__
        self.replies = []

    def document(self, name: str) -> dict:
        kind, key = name.split(".", 1)
        if kind == "documents":
            return json.loads(json.dumps(DOCUMENTS[key]))
        document = json.loads(json.dumps(DOCUMENTS["portrait"]))
        if key != "portrait_view_moved" and key != "portrait_extra_changed":
            document["last_node_id"] = 5
            document["nodes"].append(dict(VAE))
        if key == "portrait_plus_vae_marked":
            document["extra"] = {**EXTRA, "moobox_lm": self.fill(MARKER)}
        elif key == "portrait_view_moved":
            document["extra"] = {**EXTRA, "moobox_lm": self.fill(MARKER)}
        elif key == "portrait_extra_changed":
            document["extra"] = {"ds": {"scale": 1, "offset": [0, 0]}, "note": "kept"}
        return document

    def sub(self, value):
        if isinstance(value, str):
            value = self.fill(value)
            return re.sub(r"<sha256:([^>]+)>", lambda match: self.sha(match.group(1)), value)
        if isinstance(value, list):
            return [self.sub(item) for item in value]
        if isinstance(value, dict):
            return {key: self.sub(item) for key, item in value.items()}
        return value

    def resolve_reply(self, reply):
        if isinstance(reply, dict) and isinstance(reply.get("workflow"), str):
            return {**reply, "workflow": self.document(reply["workflow"])}
        return reply

    async def connect(self, sid, report, version=2):
        spec = REGISTRY["reports"][report]
        body = {"client_id": sid, "workflow": spec["workflow"], "nodes": [node_of(entry) for entry in spec["nodes"]], "version": version}
        response, answer = await self.call("POST", "/api/lm/register-nodes", json=self.fill(body), headers=CANVAS)
        self.assertEqual(response.status, 200, answer)
        self.fake.tabs.add(sid)

    async def setup_tabs(self, case):
        for step in case.get("tabs", [{"connect": "tab-a", "report": "tab_a"}]):
            if "connect" in step:
                await self.connect(step["connect"], step["report"])
            else:
                self.fake.tabs.discard(step["disconnect"])

    def tab_replies(self, reply, reply_status):
        async def answer(event, data, sid):
            await asyncio.sleep(0)
            if reply is None:
                return
            response, body = await self.call("POST", "/api/lm/bridge/reply", json={"request_id": data["request_id"], "client_id": sid, **self.resolve_reply(reply)}, headers=CANVAS)
            self.replies.append((response.status, body))
        self.fake.answer = answer

    async def run_case(self, case):
        self.assertEqual(case.get("standalone", False), self.standalone)
        before = {name: Path(self.fill(name)).read_bytes() for name in case.get("bytes_unchanged", [])}
        if not self.standalone:
            await self.setup_tabs(case)
        self.replies = []
        self.fake.sent.clear()
        reply = case["reply"] if "reply" in case else None
        # Only a silent tab runs into the timeout; a tab that answers gets the real wait, so a slow machine does not time it out.
        self.bridge.waits = {key: 0.05 if reply is None else value for key, value in WAITS.items()}
        self.tab_replies(reply, case.get("reply_status", 200))
        if "while_waiting" in case:
            second = case["while_waiting"]

            async def during(event, data, sid):
                response, body = await self.request(second["request"])
                self.assertEqual(response.status, second["status"], body)
                self.contains(second["body"], body)
                await original(event, data, sid)
            original = self.fake.answer
            self.fake.answer = during
        response, body = await self.request(case["request"])
        await asyncio.gather(*self.fake.tasks)
        label = case["name"]
        self.assertEqual(response.status, case["status"], f"{label}: {body}")
        if "body_exact" in case:
            self.contains(self.sub(case["body_exact"]), body, label, exact=True)
        elif "body" in case:
            self.contains(self.sub(case["body"]), body, label)
        events = [(event, data, sid) for event, data, sid in self.fake.sent]
        self.assertEqual(len(events), len(case.get("emits", [])), f"{label}: {events}")
        for (event, data, sid), expected in zip(events, case.get("emits", [])):
            self.assertEqual((event, sid), (expected["event"], expected["sid"]), label)
            for key, value in expected.get("data", {}).items():
                want = self.document(value) if isinstance(value, str) and value.startswith("documents.") else self.sub(value)
                self.assertEqual(data[key], want, f"{label}: {key}")
        if "reply_body" in case:
            self.assertEqual(len(self.replies), 1, label)
            self.contains(self.sub(case["reply_body"]), self.replies[0][1], label)
        if "file_equals" in case:
            for path, name in case["file_equals"].items():
                document = self.document("variants.portrait_plus_vae")
                document["extra"] = EXTRA
                self.assertEqual(json.loads(Path(self.fill(path)).read_text(encoding="utf-8")), document, label)
        for name, content in before.items():
            self.assertEqual(Path(self.fill(name)).read_bytes(), content, label)
        if "list_item" in case:
            self.contains(case["list_item"], await self.item("workflows", case["list_item"]["file_path"]), label)

    async def test_send_to_comfy(self):
        for case in CASES["send_to_comfy"]:
            if bool(case.get("standalone")) == self.standalone:
                await self.reset()
                await self.run_case(case)

    async def test_update_from_comfy(self):
        for case in CASES["update_from_comfy"]:
            if bool(case.get("standalone")) == self.standalone:
                await self.reset()
                await self.run_case(case)

    async def reset(self):
        self.bridge.reports.clear()
        """Each case starts from the files of the tree and an empty bridge."""
        self.fake.tabs.clear()
        self.fake.tasks.clear()
        for path, document in ((f"{self.W}/portrait.json", DOCUMENTS["portrait"]),):
            Path(path).write_bytes(json.dumps(document, indent=2, ensure_ascii=False).encode("utf-8"))
        await self.call("GET", "/api/lm/workflows/scan")
        await self.wait_idle()

    async def test_state_lists_one_entry_per_connected_tab_with_a_workflow(self):
        _, empty = await self.get("workflows/comfyui-state")
        self.assertEqual(empty, {"success": True, "states": []})
        await self.connect("tab-b", "tab_b")
        await self.connect("tab-c", "tab_c_clean")
        await self.connect("tab-e", "empty")
        _, body = await self.get("workflows/comfyui-state")
        by_sid = {state["client_id"]: state for state in body["states"]}
        self.assertEqual(set(by_sid), {"tab-b", "tab-c"})
        self.assertTrue(by_sid["tab-b"]["dirty"])
        self.assertFalse(by_sid["tab-c"]["dirty"])
        self.assertEqual({key for state in body["states"] for key in state}, {"client_id", "file_path", "sha256", "dirty"})
        self.fake.tabs.discard("tab-b")
        self.assertEqual({state["client_id"] for state in (await self.get("workflows/comfyui-state"))[1]["states"]}, {"tab-c"})
        await self.call("POST", "/api/lm/settings", json={"enable_workflows": False})
        self.assertEqual((await self.get("workflows/comfyui-state"))[1]["states"], [])

    async def test_disabled_library_refuses_k1_and_k4(self):
        await self.connect("tab-a", "tab_a")
        await self.call("POST", "/api/lm/settings", json={"enable_workflows": False})
        for path in ("workflows/send-to-comfy", "workflows/update-from-comfy"):
            response, body = await self.post(path, {"file_path": "{W}/portrait.json"})
            self.assertEqual((response.status, body["error"], body["code"]), (400, "Workflow management is disabled", "disabled"))
        self.assertEqual(self.fake.sent, [])

    async def test_an_open_tab_with_unsaved_changes_is_replaced_only_after_a_yes(self):
        await self.connect("tab-a", "tab_a")
        self.tab_replies({"conflict": True}, 200)
        response, body = await self.post("workflows/send-to-comfy", {"file_path": "{W}/portrait.json"})
        self.assertEqual((response.status, body["error"], body["code"]), (409, "unsaved_changes", "unsaved_changes"))
        self.assertIn("not saved", body["message"])
        self.tab_replies({"opened": True}, 200)
        response, body = await self.post("workflows/send-to-comfy", {"file_path": "{W}/portrait.json", "discard": True})
        self.assertEqual((response.status, body), (200, {"success": True, "sent": True}))
        self.assertEqual([data["discard"] for _, data, _ in self.fake.sent], [False, True])

    async def test_discard_is_a_yes_or_no(self):
        await self.connect("tab-a", "tab_a")
        for value in ("true", 1, None):
            response, body = await self.post("workflows/send-to-comfy", {"file_path": "{W}/portrait.json", "discard": value})
            self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        self.assertEqual(self.fake.sent, [])

    async def test_a_page_that_cannot_ask_gets_no_library_workflow(self):
        for version in (0, 1):
            await self.connect("tab-a", "tab_a", version)
            for discard in (False, True):
                response, body = await self.post("workflows/send-to-comfy", {"file_path": "{W}/portrait.json", "discard": discard})
                self.assertEqual((response.status, body["code"]), (409, "old_page"))
                self.assertIn("Reload it in the browser", body["error"])
        self.assertEqual(self.fake.sent, [])

    async def test_a_cross_site_post_is_refused(self):
        for path in ("workflows/send-to-comfy", "workflows/update-from-comfy"):
            response, _ = await self.call("POST", "/api/lm/" + path, json={"file_path": "x"}, headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
            self.assertEqual(response.status, 403)


class Standalone(Tabs):
    standalone = True

    async def test_send_to_comfy(self):
        for case in CASES["send_to_comfy"]:
            if case.get("standalone"):
                await self.run_case(case)

    async def test_update_from_comfy(self):
        for case in CASES["update_from_comfy"]:
            if case.get("standalone"):
                await self.run_case(case)

    async def test_state_content_and_restore_work_without_a_transport(self):
        self.assertEqual((await self.get("workflows/comfyui-state"))[1], {"success": True, "states": []})
        self.assertEqual((await self.get("workflows/content?file_path={W}/portrait.json"))[0].status, 200)

    async def test_disabled_library_refuses_k1_and_k4(self):
        pass

    async def test_state_lists_one_entry_per_connected_tab_with_a_workflow(self):
        pass

    async def test_an_open_tab_with_unsaved_changes_is_replaced_only_after_a_yes(self):
        pass

    async def test_discard_is_a_yes_or_no(self):
        pass

    async def test_a_page_that_cannot_ask_gets_no_library_workflow(self):
        pass

    async def test_a_cross_site_post_is_refused(self):
        pass

if __name__ == "__main__":
    unittest.main()
