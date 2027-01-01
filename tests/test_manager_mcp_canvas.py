"""The MCP tools for the open ComfyUI tab: when they are offered, what they read and hide, what they send, and opening a workflow."""
import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

from bridge_support import CANVAS, FakeTabs
from manager.core import mcp, mcp_canvas
from manager.core.bridge import LORA_CODE, MAX_VALUE, OPEN_WORKFLOW, READ_CANVAS, WIDGET
from test_manager_mcp import CHARACTER, McpCase

NAMES = ["get_canvas", "send_to_canvas", "open_workflow"]
INK = "styles/ink_sketch.safetensors"
PROMPT = {
    "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "base_xl.safetensors"}, "_meta": {"title": "Checkpoint"}},
    "5:3": {"class_type": "CLIPTextEncode", "inputs": {"text": "a lighthouse", "clip": ["4", 1]}},
}


def node(node_id, title, lora=False, text=False, linked=False, **extra):
    return {"id": node_id, "graph_id": None, "graph_name": None, "title": title, "comfy_class": "MooBoxLoraTriggers" if lora else "CLIPTextEncode" if text else "VAELoader", "mode": 0, "exclude_send": False,
            "marker_role": None, "capabilities": {"supports_lora": lora, "widget_names": [] if lora or text else ["vae_name"], "has_text_widget": text, "text_widget_connected": linked}, **extra}


NODES = [node(1, "LoRAs", lora=True), node(2, "Positive", text=True, mode=4), node(3, "Negative", text=True, linked=True), node(5, "Inner", text=True, graph_id="sg-1", graph_name="Prompts", mode=2),
         node(6, "VAE"), node(7, "Mine", text=True, exclude_send=True), node(8, "Keep this", text=True)]


class CanvasCase(McpCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.bridge = self.context.bridge
        self.tabs = self.bridge.transport = FakeTabs()
        await self.context.settings.update({"mcp_canvas": True, "send_to_workflow_exclusions": {"node_classes": [], "title_patterns": ["keep"]}})

    async def connect(self, sid="tab-a", name="Lighthouse", nodes=NODES, **extra):
        self.tabs.tabs.add(sid)
        response, body = await self.call("POST", "/api/lm/register-nodes", json={"client_id": sid, "workflow": None, "workflow_name": name, "nodes": nodes, "version": 1, **extra}, headers=CANVAS)
        self.assertEqual(response.status, 200, body)

    def answers(self, **replies):
        """Act as the tab: `read`, `open` and `send` are the replies to those events; without `send` every target succeeds."""
        async def answer(event, data, sid):
            reply = replies["read"] if event == READ_CANVAS else replies["open"] if event == OPEN_WORKFLOW else replies.get("send") or {"results": [{**target, "success": True} for target in data["targets"]]}
            response, body = await self.call("POST", "/api/lm/bridge/reply", json={"request_id": data["request_id"], "client_id": sid, **reply}, headers=CANVAS)
            self.assertEqual(response.status, 200, body)
        self.tabs.answer = answer

    async def canvas(self, **arguments):
        return await self.tool("get_canvas", **arguments)

    def sent(self, event):
        return [data for name, data, _ in self.tabs.sent if name == event]


class Offered(CanvasCase):
    async def state(self):
        listed = {tool["name"]: tool for tool in (await self.modern("tools/list"))[1]["result"]["tools"]}
        return listed, (await self.modern("server/discover"))[1]["result"]["instructions"]

    async def test_it_is_off_on_a_new_installation(self):
        from manager.core.settings import defaults
        self.assertIs(defaults()["mcp_canvas"], False)

    async def test_on(self):
        listed, text = await self.state()
        self.assertEqual(list(listed)[-3:], NAMES)
        self.assertEqual([listed[name]["annotations"] for name in NAMES], [{"readOnlyHint": True, "openWorldHint": False}, {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
                                                                          {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False}])
        self.assertTrue(all(name in text for name in NAMES))
        self.assertNotIn("only reads", text)
        self.assertNotIn("{scope}", text)

    async def test_switched_off_or_standalone_there_is_no_trace_of_them(self):
        await self.connect()
        for switched, transport in ((False, self.tabs), (True, None)):
            await self.context.settings.update({"mcp_canvas": switched})
            self.bridge.transport = transport
            listed, text = await self.state()
            self.assertFalse(set(NAMES) & set(listed))
            self.assertFalse(any(name in text + json.dumps(listed) for name in NAMES))
            self.assertIn(mcp.ONLY_READS, text)
            for name in NAMES:
                _, body = await self.modern("tools/call", {"name": name, "arguments": {}})
                self.assertEqual((body["error"]["code"], body["error"]["message"]), (-32602, f"Unknown tool: {name}"))
        self.assertEqual(self.tabs.sent, [])


class Problems(CanvasCase):
    calls = (("get_canvas", {"include_workflow": True}), ("send_to_canvas", {"tab": "x", "nodes": [{"node_id": 2}], "text": "a"}), ("open_workflow", {"workflow": PROMPT, "name": "x"}))

    async def test_no_tab_and_an_old_page(self):
        for name, arguments in self.calls:
            self.assertIn("open ComfyUI in a browser", await self.refusal(name, **arguments))
        await self.connect(version=None)
        for name, arguments in self.calls:
            self.assertIn("reload the page", await self.refusal(name, **arguments))
        self.assertEqual(self.tabs.sent, [])

    async def test_a_tab_that_does_not_answer(self):
        await self.connect()
        tab = (await self.canvas())["tab"]
        self.bridge.waits = {event: 0.02 for event in self.bridge.waits}
        self.assertIn("reload the page", await self.refusal("get_canvas", include_workflow=True))
        self.assertIn("not known whether", await self.refusal("send_to_canvas", tab=tab, nodes=[{"node_id": 2}], text="a"))
        self.assertIn("may still open", await self.refusal("open_workflow", workflow=PROMPT, name="x"))
        self.assertEqual(self.bridge.waiters, {})

    async def test_what_the_page_reports_is_passed_on_without_folders(self):
        await self.connect()
        self.answers(read={"error": f"Cannot read {self.L}/x"}, open={"error": "Broken link."})
        self.assertIn("runnable workflow of the canvas: Cannot read <root ", await self.refusal("get_canvas", include_workflow=True))
        self.assertIn("could not open the workflow: Broken link.", await self.refusal("open_workflow", workflow=PROMPT, name="x"))


class GetCanvas(CanvasCase):
    async def test_the_nodes_of_the_newest_tab(self):
        await self.connect("tab-b", "Other", [])
        await self.connect()
        answer = await self.canvas()
        self.assertEqual(answer["nodes"], [
            {"node_id": 1, "title": "LoRAs", "class_type": "MooBoxLoraTriggers", "takes": ["loras"]},
            {"node_id": 2, "title": "Positive", "class_type": "CLIPTextEncode", "state": "bypassed", "takes": ["text"]},
            {"node_id": 3, "title": "Negative", "class_type": "CLIPTextEncode", "already_linked": "text"},
            {"node_id": 5, "graph_id": "sg-1", "graph_name": "Prompts", "title": "Inner", "class_type": "CLIPTextEncode", "state": "muted", "takes": ["text"]}])
        self.assertEqual((answer["workflow_name"], answer["open_browser_tabs"], answer["total"]), ("Lighthouse", 2, 4))
        self.assertTrue(answer["tab"].startswith("tab-a:"))
        self.assertIn("2 other nodes", answer["kept_out"])
        self.assertNotIn("workflow", answer)
        self.assertEqual(self.tabs.sent, [], "the list of nodes needs no question to the page")

    async def test_an_empty_canvas(self):
        await self.connect(nodes=[])
        self.answers(read={"prompt": {}})
        answer = await self.canvas(include_workflow=True)
        self.assertEqual((answer["nodes"], answer["workflow"]), ([], {}))
        self.assertIn("Nothing on the canvas would run", answer["workflow_notes"][0])

    async def test_the_workflow_and_a_part_of_it(self):
        await self.connect()
        self.answers(read={"prompt": PROMPT})
        answer = await self.canvas(include_workflow=True)
        self.assertEqual(answer["workflow"], PROMPT)
        self.assertNotIn("workflow_notes", answer)
        answer = await self.canvas(node_ids=["5:3", "9"])
        self.assertEqual((list(answer["workflow"]), answer["not_found"]), (["5:3"], ["9"]))
        self.assertIn("a part", answer["workflow_notes"][0])

    async def test_secrets_and_folders_are_hidden(self):
        await self.connect()
        prompt = {
            "1": {"class_type": "Ask", "inputs": {"api_key": "s3cret-a", "hfToken": "s3cret-b", "Password": "s3cret-c", "max_tokens": "512", "token_normalization": "none", "seed": 5, "auth": {"secret": ["s3cret-d"]}}},
            "2": {"class_type": "Ask", "inputs": {"api_key": ["3", 0], "url": "https://models.example/x?token=s3cret-e&v=1"}},
            "3": {"class_type": "Join", "inputs": {"a": ["4", 0], "b": ""}},
            "4": {"class_type": "Text", "inputs": {"value": "s3cret-f"}},
            "5": {"class_type": "Load", "inputs": {"image": f"{self.L}/a.png", "video": "/mnt/my clips/b.mp4", "file": "D:\\my files\\c.png", "list": "x: \\\\nas\\share\\d.png, file:///srv/data/e.png"}},
            "6": {"class_type": "Text", "inputs": {"text": "1girl, red/blue hair, a \\(b\\), </b/c, https://site.example/a/b", "lora": "styles\\ink.safetensors", "other": INK}},
        }
        self.answers(read={"prompt": prompt})
        answer = await self.canvas(include_workflow=True)
        text = json.dumps(answer)
        for private in ("s3cret", "/mnt", "my clips", "my files", "nas", "srv"):
            self.assertNotIn(private, text)
        workflow = answer["workflow"]
        self.assertEqual(workflow["6"], prompt["6"])
        self.assertEqual([workflow["1"]["inputs"][name] for name in ("max_tokens", "token_normalization", "seed")], ["512", "none", 5])
        self.assertEqual((workflow["2"]["inputs"]["api_key"], workflow["2"]["inputs"]["url"]), (["3", 0], "https://models.example/x?token=<hidden>&v=1"))
        self.assertEqual([workflow["5"]["inputs"][name].rpartition("/")[2] for name in ("image", "video", "file", "list")], ["a.png", "b.mp4", "c.png", "e.png"])
        hidden, folders = answer["workflow_notes"]
        self.assertIn("1.api_key, 1.hfToken, 1.Password, 1.auth, 2.url, 4.value", hidden)
        self.assertIn("Folders of this computer", folders)
        part = await self.canvas(node_ids=["4"])
        self.assertEqual(part["workflow"]["4"]["inputs"]["value"], "<hidden>", "the link that makes it a secret is outside the part")

    async def test_a_workflow_that_is_too_long_is_left_out_whole(self):
        await self.connect()
        prompt = {str(number): {"class_type": "CLIPTextEncode", "inputs": {"text": "x" * 1000}} for number in range(60)}
        self.answers(read={"prompt": prompt})
        answer = await self.canvas(include_workflow=True)
        self.assertNotIn("workflow", answer)
        self.assertIn("node_ids", answer["workflow_left_out"])
        self.assertEqual(answer["workflow_nodes"], {"CLIPTextEncode": list(prompt)})
        answer = await self.canvas(node_ids=["7", "8"])
        self.assertEqual(answer["workflow"], {number: prompt[number] for number in ("7", "8")})
        self.assertNotIn("workflow", await self.canvas(node_ids=list(prompt)[:40]))

    async def test_a_character_is_named_and_its_value_is_whole(self):
        value = json.loads(CHARACTER.read_text(encoding="utf-8"))["value"]
        character = {"class_type": "MooBoxCharacter", "inputs": {"character_data": json.dumps(value)}}
        await self.connect(nodes=[*NODES, node(4, "Mira", marker_role="send_prompt_target", comfy_class="MooBoxCharacter")])
        self.answers(read={"prompt": {**PROMPT, "9": character}})
        answer = await self.canvas(include_workflow=True)
        self.assertEqual((answer["workflow"]["9"], answer["characters"]), (character, [{"node": "9", "name": "Mira Vale", "outfit": "Gala", "loras": [INK]}]))
        self.assertNotIn(4, [entry["node_id"] for entry in answer["nodes"]], "the page would not write text there")
        self.answers(read={"prompt": {"9": character, "8": {"class_type": "MooBoxCharacter", "inputs": {}}, "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "x" * 60_000}}}})
        answer = await self.canvas(include_workflow=True)
        self.assertEqual(("workflow" in answer, [entry["node"] for entry in answer["characters"]]), (False, ["9", "8"]))

    async def test_many_nodes_are_read_in_parts(self):
        await self.connect(nodes=[node(number, "Prompt " + "x" * 100, text=True) for number in range(600)])
        seen, offset = [], 0
        while offset is not None:
            answer = await self.canvas(offset=offset)
            seen += [entry["node_id"] for entry in answer["nodes"]]
            offset = answer.get("next_offset")
        self.assertEqual(seen, list(range(600)))

    async def test_nodes_that_are_missing_in_comfyui(self):
        await self.connect()
        self.answers(read={"prompt": {**PROMPT, "9": {"inputs": {}}}})
        self.assertIn("9", (await self.canvas(include_workflow=True))["workflow_notes"][0])

    async def test_another_workflow_while_reading(self):
        await self.connect()

        async def answer(event, data, sid):
            await self.connect(name="Harbour")
            await self.call("POST", "/api/lm/bridge/reply", json={"request_id": data["request_id"], "client_id": sid, "prompt": PROMPT}, headers=CANVAS)
        self.tabs.answer = answer
        self.assertEqual(await self.refusal("get_canvas", include_workflow=True), mcp_canvas.TAB_CHANGED)


class Send(CanvasCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.connect()
        self.answers()
        self.tab = (await self.canvas())["tab"]

    async def test_loras(self):
        answer = await self.tool("send_to_canvas", tab=self.tab, nodes=[{"node_id": 1}, {"node_id": 1}, {"node_id": 2}, {"node_id": 99}],
                                 loras=[{"name": INK}, {"name": "loras:twins/one.safetensors", "strength": -0.5, "clip_strength": 0.00001}])
        ink, one = INK.replace("/", os.sep), os.path.join("twins", "one.safetensors")
        [event] = self.sent(LORA_CODE)
        self.assertEqual((event["targets"], event["mode"], event["code"]), ([{"node_id": 1, "graph_id": None}], "append", f"<lora:{ink}:0.75:0.75> <lora:{one}:-0.5:0>"))
        self.assertEqual({result["node_id"]: result.get("error", "")[:19] for result in answer["results"]}, {1: "", 2: "This node takes no ", 99: "There is no such no"})
        self.assertEqual([(lora["file"], lora["strength_from"]) for lora in answer["loras"]], [(ink, "recommended in the library"), (one, "you")])
        self.assertIn("Ctrl+Z", answer["note"])

    async def test_the_clip_strength_follows_the_recommended_proportion(self):
        for tips, lora, tag in (({"strength": 0.8, "clip_strength": 0.4}, {}, "0.8:0.4"), ({"strength": 0.8, "clip_strength": 0.4}, {"strength": 0.6}, "0.6:0.3"),
                                ({"strength": 0.8, "clip_strength": 0.4}, {"strength": 0.6, "clip_strength": 0.6}, "0.6:0.6"), ({"strength": 0.8}, {"strength": 0.6}, "0.6:0.6")):
            with patch.object(mcp_canvas.McpCanvasTools, "stored", AsyncMock(return_value={"usage_tips": json.dumps(tips)})):
                await self.tool("send_to_canvas", tab=self.tab, nodes=[{"node_id": 1}], loras=[{"name": INK, **lora}])
            self.assertEqual(self.sent(LORA_CODE)[-1]["code"], f"<lora:{INK.replace('/', os.sep)}:{tag}>")

    async def test_text(self):
        answer = await self.tool("send_to_canvas", tab=self.tab, nodes=[{"node_id": 2}, {"node_id": 5, "graph_id": "sg-1"}], text="a lighthouse", mode="replace")
        [event] = self.sent(WIDGET)
        self.assertEqual({key: event[key] for key in ("targets", "action", "value", "mode")},
                         {"targets": [{"node_id": 2, "graph_id": None}, {"node_id": 5, "graph_id": "sg-1"}], "action": "inject_text", "value": "a lighthouse", "mode": "replace"})
        self.assertEqual([(result["title"], result["success"]) for result in answer["results"]], [("Positive", True), ("Inner", True)])

    async def test_the_result_of_each_node(self):
        self.answers(send={"results": [{"node_id": 2, "graph_id": None, "success": True}, {"node_id": 5, "graph_id": "sg-1", "success": False, "error": "broken node"}]})
        answer = await self.tool("send_to_canvas", tab=self.tab, nodes=[{"node_id": 2}, {"node_id": 5, "graph_id": "sg-1"}], text="a")
        self.assertEqual([result.get("error") for result in answer["results"]], [None, "broken node"])
        self.answers(send={"results": [{"node_id": 2, "graph_id": None, "success": False, "error": "broken node"}]})
        self.assertEqual(await self.refusal("send_to_canvas", tab=self.tab, nodes=[{"node_id": 2}], text="a"), "Nothing was sent. Node 2: broken node")

    async def test_what_is_refused_before_anything_is_sent(self):
        for name in ("tab-b", "Lighthouse", self.tab + "0"):
            self.assertEqual(await self.refusal("send_to_canvas", tab=name, nodes=[{"node_id": 2}], text="a"), mcp_canvas.TAB_CHANGED)
        for arguments, text in (({}, "either loras or text"), ({"text": "a", "loras": [{"name": INK}]}, "either loras or text"), ({"text": " "}, "not only spaces"), ({"text": "x" * (MAX_VALUE + 1)}, f"1 to {MAX_VALUE}"),
                                ({"loras": [{"name": "gone.safetensors"}]}, "no model loras:gone.safetensors"), ({"loras": [{"name": "../x"}]}, "not a valid"), ({"loras": [{"name": "checkpoints:base_xl.safetensors"}]}, "not a LoRA"),
                                ({"loras": [{"name": INK, "strength": 101}]}, "out of range"), ({"loras": [{"name": INK, "words": []}]}, "Unknown arguments"), ({"text": "a", "mode": "prepend"}, "one of: append, replace")):
            self.assertIn(text, await self.refusal("send_to_canvas", tab=self.tab, nodes=[{"node_id": 1}, {"node_id": 2}], **arguments))
        for node_id, text in ((3, "through a link"), (7, "does not want"), (8, "does not want"), (6, "takes no text"), (1, "takes no text")):
            self.assertIn(text, await self.refusal("send_to_canvas", tab=self.tab, nodes=[{"node_id": node_id}], text="a"))
        self.assertIn("Missing arguments", await self.refusal("send_to_canvas", tab=self.tab, text="a"))
        self.assertIn("1 to 64", await self.refusal("send_to_canvas", tab=self.tab, nodes=[], text="a"))
        self.assertEqual(self.tabs.sent, [])

    async def test_another_workflow_in_the_same_browser_tab_is_another_tab(self):
        await self.connect(name="Harbour")
        self.assertEqual(await self.refusal("send_to_canvas", tab=self.tab, nodes=[{"node_id": 2}], text="a"), mcp_canvas.TAB_CHANGED)
        await self.connect()
        await self.connect("tab-b")
        self.assertEqual(await self.refusal("send_to_canvas", tab=self.tab, nodes=[{"node_id": 2}], text="a"), mcp_canvas.TAB_CHANGED)
        self.assertEqual(self.tabs.sent, [])

    @unittest.skipIf(os.name == "nt", "Windows has no such file names")
    async def test_special_characters_in_a_name(self):
        for name in ("a>b.safetensors", "c (x) v1,2.safetensors"):
            (self.tmp / "loras" / name).write_bytes(bytes(10))
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        self.assertIn("has a > in its name", await self.refusal("send_to_canvas", tab=self.tab, nodes=[{"node_id": 1}], loras=[{"name": "a>b.safetensors"}]))
        await self.tool("send_to_canvas", tab=self.tab, nodes=[{"node_id": 1}], loras=[{"name": "c (x) v1,2.safetensors"}])
        self.assertEqual(self.sent(LORA_CODE)[0]["code"], "<lora:c (x) v1,2.safetensors:1:1>")

    async def test_the_library_does_not_change(self):
        before = (await self.call("GET", "/api/lm/loras/list?page_size=100"))[1]["items"]
        await self.tool("send_to_canvas", tab=self.tab, nodes=[{"node_id": 1}], loras=[{"name": INK}])
        self.assertEqual((await self.call("GET", "/api/lm/loras/list?page_size=100"))[1]["items"], before)


class OpenWorkflow(CanvasCase):
    async def test_both_formats(self):
        await self.connect(nodes=[])
        self.answers(open={"opened": True, "name": "Harbour (2)", "missing_nodes": []})
        editor = {"nodes": [], "links": [], "version": 0.4}
        for workflow, kind in ((PROMPT, "api"), (editor, "ui")):
            answer = await self.tool("open_workflow", workflow=workflow, name="Harbour")
            self.assertEqual((answer["opened"], answer["name"], "missing_nodes" in answer), (True, "Harbour (2)", False))
            self.assertIn("not saved and not run", answer["note"])
            event = self.sent(OPEN_WORKFLOW)[-1]
            self.assertEqual({key: event[key] for key in ("workflow", "format", "name", "file_path")}, {"workflow": workflow, "format": kind, "name": "Harbour", "file_path": None})
        self.assertEqual({event for event, _, _ in self.tabs.sent}, {OPEN_WORKFLOW}, "nothing is saved or queued")

    async def test_missing_nodes(self):
        await self.connect()
        self.answers(open={"opened": True, "name": "Harbour", "missing_nodes": ["GoneNode"]})
        answer = await self.tool("open_workflow", workflow=PROMPT, name="Harbour")
        self.assertEqual(answer["missing_nodes"], ["GoneNode"])
        self.assertIn("cannot run", answer["note"])

    async def test_what_is_no_workflow(self):
        await self.connect()
        for workflow, text in (({"prompt": PROMPT}, "under prompt"), ({"nodes": []}, "no links"), ({}, "no entry has a class_type"), ({"1": 3}, "no entry has a class_type"), ({**PROMPT, "9": {"class_type": "X"}}, "no class_type or no inputs: 9")):
            self.assertIn(text, await self.refusal("open_workflow", workflow=workflow, name="x"))
        self.assertIn("Missing arguments: name", await self.refusal("open_workflow", workflow=PROMPT))
        self.assertEqual(self.tabs.sent, [])

    async def test_a_reply_that_does_not_fit_is_refused(self):
        await self.connect()
        statuses = []

        async def answer(event, data, sid):
            for reply in ({"opened": True, "name": 3}, {"opened": True, "missing_nodes": "x"}, {"opened": True, "missing_nodes": ["a"] * 101}, {"opened": True}):
                statuses.append((await self.call("POST", "/api/lm/bridge/reply", json={"request_id": data["request_id"], "client_id": sid, **reply}, headers=CANVAS))[0].status)
        self.tabs.answer = answer
        await self.tool("open_workflow", workflow=PROMPT, name="x")
        await asyncio.gather(*self.tabs.tasks)
        self.assertEqual(statuses, [400, 400, 400, 200])


class SecretNames(unittest.TestCase):
    def test_which_names(self):
        for name in ("api_key", "apiKey", "API KEY", "openai_key", "key", "hf_token", "token", "accessToken", "password", "passwd", "client_secret", "credentials"):
            self.assertTrue(mcp_canvas.is_secret(name), name)
        for name in ("keyframes", "max_tokens", "token_normalization", "token_count", "text", "monkey", "key_frame", "seed"):
            self.assertFalse(mcp_canvas.is_secret(name), name)


if __name__ == "__main__":
    unittest.main()
