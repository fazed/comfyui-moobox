"""The MCP endpoint: who may reach it, the token, the protocol of both eras, and every tool on a small library with recipes and stacks."""
import base64
import hashlib
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from manager.core import mcp, mcp_tools
from manager.core.agent_tools import ToolError

from recipes_support import IDS, RecipeCase

CHARACTER = Path(__file__).parent / "fixtures" / "agent_character_value.json"
META = "io.modelcontextprotocol/"
CROSS_SITE = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example", "X-LM-Client": ""}
SHA_INK, SHA_COPY = "1" * 64, "2" * 64
LORAS = [
    {"path": "styles/ink_sketch.safetensors", "size": 1500},
    {"path": "styles/ink_sketch.metadata.json", "json": {
        "model_name": "Ink Sketch", "base_model": "SDXL 1.0", "sha256": SHA_INK, "tags": ["style", "drawing"], "favorite": True, "notes": "See {L}/styles for more.",
        "usage_tips": "{\"strength\": \"0.75\", \"clip_skip\": 2}", "modelDescription": "<p>Pen <b>lines</b></p>",
        "civitai": {"id": 31, "modelId": 3, "trainedWords": ["inksketch", "pen lines, hatching"]}}},
    {"path": "twins/one.safetensors", "size": 900},
    {"path": "twins/one.metadata.json", "json": {"model_name": "One", "base_model": "Pony", "sha256": SHA_COPY, "hf_url": "https://huggingface.co/sampleuser/one"}},
    {"path": "twins/deep/one.safetensors", "size": 900},
    {"path": "twins/deep/one.metadata.json", "json": {"model_name": "One again", "base_model": "Pony", "sha256": SHA_COPY}},
]


class McpCase(RecipeCase):
    spec = {**RecipeCase.spec, "loras": RecipeCase.spec["loras"] + LORAS}

    def build(self):
        super().build()
        path = os.path.join(self.L, "styles", "ink_sketch.metadata.json")
        with open(path, encoding="utf-8") as file:
            text = file.read().replace("{L}", self.L)
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.context.settings.update({"mcp_enabled": True})
        self.token = (await self.call("POST", "/api/lm/mcp/token"))[1]["token"]

    async def post(self, body, headers=None, token=None, route="/api/lm/mcp"):
        """Post a message as an agent does: with the token and without the header of the web app."""
        data = body if isinstance(body, (bytes, str)) else json.dumps(body)
        sent = {"Authorization": f"Bearer {token or self.token}", "Content-Type": "application/json", **(headers or {})}
        return await self.call("POST", route, data=data, headers={key: value for key, value in sent.items() if value is not None}, no_client=True)

    async def legacy(self, method, params=None, headers=None, **extra):
        return await self.post({"jsonrpc": "2.0", "id": 1, "method": method, **({} if params is None else {"params": params}), **extra}, headers)

    async def modern(self, method, params=None, headers=None, meta=None):
        meta = {f"{META}protocolVersion": mcp.MODERN, f"{META}clientCapabilities": {}, **(meta or {})}
        sent = {"MCP-Protocol-Version": mcp.MODERN, "Mcp-Method": method, **({"Mcp-Name": params["name"]} if method == "tools/call" else {}), **(headers or {})}
        body = {"jsonrpc": "2.0", "id": "a", "method": method, "params": {**(params or {}), "_meta": {key: value for key, value in meta.items() if value is not None}}}
        return await self.post(body, sent)

    async def tool(self, name, /, **arguments):
        """The structured result of a tool; checks what holds for every answer."""
        response, body = await self.modern("tools/call", {"name": name, "arguments": arguments})
        self.assertEqual(response.status, 200, body)
        result = body["result"]
        self.assertFalse(result["isError"], result)
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        self.assertLessEqual(len(result["content"][0]["text"]), mcp_tools.RESULT_CHARS)
        self.assertNotIn(self.T, json.dumps(body))
        self.assertEqual(self.fake.requests, [])
        return result["structuredContent"]

    async def refusal(self, name, /, **arguments):
        response, body = await self.modern("tools/call", {"name": name, "arguments": arguments})
        self.assertEqual((response.status, body["result"]["isError"]), (200, True), body)
        self.assertNotIn(self.T, json.dumps(body))
        return body["result"]["content"][0]["text"]

    async def add_character(self, **changes):
        """The character of the fixture as a file in the library, with empty image files; `changes` are other fields."""
        character = json.loads(CHARACTER.read_text(encoding="utf-8"))["character"]
        loras = [{key: value for key, value in entry.items() if key not in ("current_name", "missing")} for entry in character["loras"]]
        images = [{**image, "file": f"{character['id']}_{image['id'][:16]}.png"} for image in character["images"]]
        record = {"format": 1, **character, "created": 1, "modified": 1, "loras": loras, "images": images, **changes}
        folder = Path(self.context.library.home, "characters")
        folder.mkdir(exist_ok=True)
        (folder / f"{record['id']}.character.json").write_text(json.dumps(record), encoding="utf-8")
        for image in images:
            (folder / image["file"]).touch()
        return record, folder


class Access(McpCase):
    async def test_off_is_404_even_with_the_token(self):
        await self.context.settings.update({"mcp_enabled": False})
        for token in (self.token, "wrong"):
            response, body = await self.post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, token=token)
            self.assertEqual((response.status, response.headers.get("WWW-Authenticate")), (404, None), body)
        for method in ("GET", "DELETE"):
            self.assertEqual((await self.call(method, "/api/lm/mcp"))[0].status, 404)

    async def test_it_is_off_on_a_new_installation(self):
        from manager.core.settings import defaults
        self.assertEqual((defaults()["mcp_enabled"], defaults()["mcp_token_hash"]), (False, ""))

    async def test_without_the_right_token_401(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        for value in (None, "", "Bearer", "Bearer ", "Bearer wrong", f"Basic {self.token}", self.token, f"Bearer {self.token}x", "Bearer \u00e9\u00e9",
                      f"Bearer {hashlib.sha256(self.token.encode()).hexdigest()}"):
            response, body = await self.post(ping, {"Authorization": value})
            self.assertEqual((response.status, body["code"]), (401, "unauthorized"), value)
            self.assertTrue(response.headers["WWW-Authenticate"].startswith("Bearer"))
        self.assertEqual((await self.post(ping, {"Authorization": f"bearer {self.token}"}))[0].status, 200)

    async def test_a_replaced_or_revoked_token_stops_working(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        response, body = await self.call("POST", "/api/lm/mcp/token")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertNotEqual(body["token"], self.token)
        self.assertEqual((await self.post(ping))[0].status, 401)
        self.assertEqual((await self.post(ping, token=body["token"]))[0].status, 200)
        self.assertEqual((await self.call("POST", "/api/lm/mcp/token/delete"))[1], {"success": True})
        for token in (body["token"], self.token):
            self.assertEqual((await self.post(ping, token=token))[0].status, 401)
        self.assertEqual((await self.post(ping, {"Authorization": "Bearer "}))[0].status, 401)

    async def test_foreign_hosts_and_pages_403(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        response, body = await self.post(ping, {"Host": "evil.example"})
        self.assertEqual((response.status, body["code"]), (403, "host_not_allowed"))
        response, body = await self.post(ping, CROSS_SITE)
        self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"))
        for route in ("token", "token/delete"):
            response, body = await self.call("POST", f"/api/lm/mcp/{route}", headers=CROSS_SITE)
            self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"))
        self.assertEqual((await self.post(ping))[0].status, 200, "a refused request must not change the token")

    async def test_get_and_delete_405(self):
        for method in ("GET", "DELETE"):
            response, _ = await self.call(method, "/api/lm/mcp", headers={"Authorization": f"Bearer {self.token}"})
            self.assertEqual((response.status, response.headers["Allow"]), (405, "POST"))

    async def test_body_limit(self):
        padding = "x" * (1024 * 1024)
        response, body = await self.post({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"padding": padding}})
        self.assertEqual((response.status, body["code"]), (413, "too_large"))

    async def test_the_token_is_stored_as_a_hash_and_never_shown(self):
        stored = (await self.context.settings.stored())["mcp_token_hash"]
        self.assertEqual(stored, hashlib.sha256(self.token.encode()).hexdigest())
        _, body = await self.get("settings")
        self.assertIs(body["settings"]["mcp_token_hash_set"], True)
        self.assertNotIn("mcp_token_hash", body["settings"])
        for secret in (self.token, stored):
            self.assertNotIn(secret, json.dumps(body))
        _, bundle = await self.context.doctor.bundle({})
        self.assertNotIn(stored.encode(), bundle)

    async def test_the_settings_route_cannot_set_the_hash(self):
        for value in ("0" * 64, "", "\u2022" * 6, self.token):
            response, body = await self.call("POST", "/api/lm/settings", json={"mcp_token_hash": value, "llm_model": "changed"})
            self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"), body)
        self.assertEqual((await self.context.settings.get())["llm_model"], "")
        self.assertEqual((await self.legacy("ping"))[0].status, 200)

    async def test_a_restored_backup_leaves_the_token_alone(self):
        from manager.core.backups import merged_settings
        old = await self.context.settings.stored()
        _, body = await self.call("POST", "/api/lm/mcp/token")
        current = await self.context.settings.stored()
        self.assertNotEqual(current["mcp_token_hash"], old["mcp_token_hash"])
        await self.context.settings.replace(merged_settings(old, current))
        self.assertEqual((await self.legacy("ping"))[0].status, 401)
        self.assertEqual((await self.legacy("ping", headers={"Authorization": f"Bearer {body['token']}"}))[0].status, 200)
        self.assertNotIn("mcp_token_hash", merged_settings(old, {}))


class Legacy(McpCase):
    async def test_handshake(self):
        for wanted, given in (("2025-11-25", "2025-11-25"), ("2025-06-18", "2025-06-18"), ("2025-03-26", "2025-03-26"), ("2024-11-05", "2025-11-25"), (mcp.MODERN, "2025-11-25")):
            response, body = await self.legacy("initialize", {"protocolVersion": wanted, "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
            self.assertEqual((response.status, body["result"]["protocolVersion"]), (200, given))
            self.assertNotIn("Mcp-Session-Id", response.headers)
        self.assertEqual((body["result"]["serverInfo"]["name"], body["result"]["capabilities"]), ("moobox", {"tools": {}}))
        self.assertIn("comfy-mcp", body["result"]["instructions"])
        self.assertLessEqual(len(mcp.INSTRUCTIONS + mcp.WITH_CANVAS_SCOPE + max(mcp.WITHOUT_NODES, mcp.WITH_NODES, key=len) + mcp.WITH_CANVAS), 2000)
        response, body = await self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, {"MCP-Protocol-Version": "2025-11-25"})
        self.assertEqual((response.status, body, await response.read()), (202, None, b""))

    async def test_requests_with_and_without_a_version_header(self):
        for headers in ({}, *({"MCP-Protocol-Version": version} for version in mcp.LEGACY)):
            self.assertEqual((await self.legacy("ping", headers=headers))[1], {"jsonrpc": "2.0", "id": 1, "result": {}})
            _, body = await self.legacy("tools/list", headers=headers)
            self.assertEqual(set(body["result"]), {"tools"})
            _, body = await self.legacy("tools/call", {"name": "search_models", "arguments": {"search": "ink"}, "_meta": {"progressToken": 1}}, headers)
            self.assertEqual(body["result"]["structuredContent"]["total"], 2)
            self.assertNotIn("resultType", body["result"])

    async def test_errors_come_with_status_200_except_for_an_unknown_version(self):
        response, body = await self.legacy("resources/list")
        self.assertEqual((response.status, body["error"]["code"]), (200, -32601))
        response, body = await self.legacy("tools/call", {"name": "nope"})
        self.assertEqual((response.status, body["error"]["code"]), (200, -32602))
        response, body = await self.legacy("ping", headers={"MCP-Protocol-Version": "1900-01-01"})
        self.assertEqual((response.status, body["error"]["code"], body["error"]["data"]["requested"]), (400, -32022, "1900-01-01"))

    async def test_malformed_messages(self):
        ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        for body, code in ((b"{broken", -32700), (b"", -32700), (b"\xff", -32700), (b"[" * 200_000, -32700), ([ping], -32600), ([], -32600), ("3", -32600), ({**ping, "jsonrpc": "1.0"}, -32600),
                           ({"jsonrpc": "2.0", "id": 1, "result": {}}, -32600), ({**ping, "id": None}, -32600), ({**ping, "id": True}, -32600), ({**ping, "params": []}, -32602),
                           ({**ping, "params": {"_meta": 1}}, -32602)):
            response, answer = await self.post(body)
            self.assertEqual((response.status, answer["error"]["code"]), (400, code), body[:40] if isinstance(body, bytes) else body)


class Modern(McpCase):
    async def test_discover(self):
        response, body = await self.modern("server/discover")
        result = body["result"]
        self.assertEqual((response.status, body["id"], result["resultType"]), (200, "a", "complete"))
        self.assertEqual(result["supportedVersions"], ["2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26"])
        self.assertEqual((result["capabilities"], result["_meta"][f"{META}serverInfo"]["name"]), ({"tools": {}}, "moobox"))
        self.assertEqual((result["ttlMs"] > 0, result["cacheScope"], result["instructions"]), (True, "private", mcp.INSTRUCTIONS.replace("{scope}", mcp.ONLY_READS) + mcp.WITHOUT_NODES))

    async def test_tool_list(self):
        _, body = await self.modern("tools/list")
        result = body["result"]
        self.assertEqual([tool["name"] for tool in result["tools"]], ["search_models", "get_models", "search_recipes", "get_recipe", "list_stacks", "search_characters", "get_character", "library_report"])
        self.assertEqual((result["resultType"], result["cacheScope"], isinstance(result["ttlMs"], int)), ("complete", "private", True))
        for tool in result["tools"]:
            self.assertEqual(tool["annotations"], {"readOnlyHint": True, "openWorldHint": False})
            self.assertEqual((tool["inputSchema"]["type"], tool["inputSchema"]["additionalProperties"]), ("object", False))

    async def test_headers_must_match_the_body(self):
        call = {"name": "search_models", "arguments": {}}
        for headers in ({"MCP-Protocol-Version": None}, {"MCP-Protocol-Version": "2025-11-25"}, {"Mcp-Method": None}, {"Mcp-Method": "tools/list"}, {"Mcp-Method": "TOOLS/CALL"},
                        {"Mcp-Name": None}, {"Mcp-Name": "get_models"}, {"Mcp-Name": "=?base64?%%?="}):
            response, body = await self.modern("tools/call", call, headers)
            self.assertEqual((response.status, body["error"]["code"], body["id"]), (400, -32020, "a"), headers)
        encoded = base64.b64encode(b"search_models").decode()
        self.assertEqual((await self.modern("tools/call", call, {"Mcp-Name": f"=?base64?{encoded}?="}))[0].status, 200)

    async def test_versions_and_meta(self):
        response, body = await self.modern("tools/list", headers={"MCP-Protocol-Version": "2099-01-01"}, meta={f"{META}protocolVersion": "2099-01-01"})
        self.assertEqual((response.status, body["error"]["code"]), (400, -32022))
        self.assertEqual(body["error"]["data"], {"supported": list(mcp.SUPPORTED), "requested": "2099-01-01"})
        for key, value in (("protocolVersion", None), ("protocolVersion", 3), ("clientCapabilities", None), ("clientCapabilities", "x")):
            response, body = await self.modern("tools/list", meta={META + key: value})
            self.assertEqual((response.status, body["error"]["code"]), (400, -32602), (key, value))
            self.assertIn(key, body["error"]["message"])
        response, body = await self.legacy("server/discover")
        self.assertEqual((response.status, body["error"]["code"]), (400, -32602))

    async def test_unknown_methods_and_tools(self):
        for method in ("resources/list", "ping", "subscriptions/listen"):
            response, body = await self.modern(method)
            self.assertEqual((response.status, body["error"]["code"]), (404, -32601), method)
        _, body = await self.modern("tools/call", {"name": "delete_models", "arguments": {}})
        self.assertEqual(body["error"]["code"], -32602)

    async def test_what_goes_wrong_in_a_tool_is_a_result(self):
        self.assertIn("Unknown arguments: nope", await self.refusal("search_models", nope=1))
        self.assertIn("out of range", await self.refusal("search_models", limit=51))
        self.assertIn("relative folder", await self.refusal("search_models", folder="../x"))
        self.assertIn("Missing arguments", await self.refusal("get_models"))
        with mock.patch.object(mcp_tools.McpTools, "tool_list_stacks", side_effect=RuntimeError(self.T)), self.assertLogs("manager.core.mcp", "ERROR"):
            self.assertEqual(await self.refusal("list_stacks"), "The tool failed unexpectedly.")


class ToolAnswers(McpCase):
    async def test_search_models(self):
        answer = await self.tool("search_models", search="hatching")
        self.assertEqual(answer, {"total": 1, "models": [{
            "path": "loras:styles/ink_sketch.safetensors", "loader_name": os.path.join("styles", "ink_sketch.safetensors"), "name": "Ink Sketch", "base_model": "SDXL 1.0",
            "tags": ["style", "drawing"], "trigger_words": ["inksketch", "pen lines, hatching"], "favorite": True, "size": "1.5 KB"}]})
        self.assertEqual((await self.tool("search_models", search="drawing"))["total"], 1)
        self.assertEqual((await self.tool("search_models", favorites_only=True))["total"], 1)
        self.assertEqual((await self.tool("search_models", folder="twins", base_model="pony", tags=[]))["total"], 2)
        answer = await self.tool("search_models", library="checkpoints")
        self.assertEqual([(model["loader_name"], model["sub_type"]) for model in answer["models"]], [("base_xl.safetensors", "checkpoint")])

    async def test_search_models_reads_on_from_any_offset(self):
        everything = [model["path"] for model in (await self.tool("search_models"))["models"]]
        self.assertEqual(len(everything), 6)
        for limit in (1, 2, 4, 5):
            seen, offset = [], 0
            while offset is not None:
                answer = await self.tool("search_models", limit=limit, offset=offset)
                seen += [model["path"] for model in answer["models"]]
                offset = answer.get("next_offset")
            self.assertEqual(seen, everything, limit)
        self.assertEqual([model["path"] for model in (await self.tool("search_models", limit=4, offset=1))["models"]], everything[1:5])
        self.assertIn("there are 6", (await self.tool("search_models", offset=90))["hint"])

    async def test_an_empty_search_says_what_to_try(self):
        self.assertIn("Close: SDXL 1.0", (await self.tool("search_models", base_model="SDXL"))["hint"])
        self.assertIn("Most used: ", (await self.tool("search_models", base_model="qqqq"))["hint"])
        hint = (await self.tool("search_models", search="zebra", base_model="Pony"))["hint"]
        self.assertIn("every word", hint)
        self.assertIn("leaving out base_model", hint)
        self.assertIn("switched off", (await self.tool("search_models", library="other"))["hint"])
        self.assertIn("not been scanned yet", (await self.tool("search_models", library="embeddings"))["hint"])
        with mock.patch.dict(self.context.library.scanned, {"embeddings": 1.0}):
            self.assertIn("no models", (await self.tool("search_models", library="embeddings"))["hint"])

    async def test_get_models(self):
        answer = await self.tool("get_models", paths=["loras:styles/ink_sketch.safetensors", "twins/one.safetensors", "base_xl.safetensors", "loras:gone.safetensors", "gone.safetensors", "../x"])
        ink, one, base, *gone = answer["models"]
        self.assertEqual((ink["recommended_strength"], ink["usage_tips"], ink["description"]), (0.75, {"clip_skip": 2}, "Pen lines"))
        self.assertEqual((ink["trigger_words"], ink["source_link"]), (["inksketch", "pen lines, hatching"], "https://civitai.com/models/3?modelVersionId=31"))
        self.assertRegex(ink["notes"], r"^See <root \d+>/styles for more\.$")
        self.assertEqual((one["path"], one["source_link"]), ("loras:twins/one.safetensors", "https://huggingface.co/sampleuser/one"))
        self.assertNotIn("recommended_strength", one)
        self.assertEqual((base["path"], base["sub_type"]), ("checkpoints:base_xl.safetensors", "checkpoint"))
        self.assertEqual([set(entry) for entry in gone], [{"path", "error"}] * 3)

    async def test_recipes(self):
        answer = await self.tool("search_recipes", limit=2)
        self.assertEqual((answer["total"], len(answer["recipes"]), answer["next_offset"]), (4, 2, 2))
        answer = await self.tool("search_recipes", search="cabin")
        self.assertEqual([recipe["id"] for recipe in answer["recipes"]], [IDS["r1"]])
        self.assertIn("fewer or other words", (await self.tool("search_recipes", search="zebra"))["hint"])
        recipe = await self.tool("get_recipe", id=IDS["r1"])
        self.assertEqual(recipe["title"], "Cozy cabin")
        present = next(lora for lora in recipe["loras"] if lora["in_library"])
        self.assertIn(present["path"], ("loras:film_grain.safetensors", "loras:styles/detail_tweaker.safetensors"))
        self.assertEqual(present["loader_name"], present["path"].partition(":")[2].replace("/", os.sep))
        self.assertIsInstance(present["strength"], float)
        self.assertTrue(recipe["prompt"])
        self.assertNotIn("prompt", recipe["gen_params"])
        await self.refusal("get_recipe", id="gone")

    async def test_stacks(self):
        self.assertIn("not made any", (await self.tool("list_stacks"))["hint"])
        selection = {"groups": [{"text": "inksketch", "active": False, "strength": 1, "items": []},
                                {"text": "pen lines, hatching", "active": True, "strength": 1.1, "items": [{"text": "pen lines", "active": True, "strength": 1.3}, {"text": "hatching", "active": False}]}]}
        stack = await self.context.stacks.create({"name": "Sketchbook", "tags": ["daily"], "entries": [
            {"name": "styles/ink_sketch.safetensors", "sha256": SHA_INK, "strength": 0.6, "clip_strength": 0.4, "selection": selection}, {"name": "gone.safetensors", "active": False}]})
        await self.context.stacks.create({"name": "Other"})
        answer = await self.tool("list_stacks", search="daily sketch")
        self.assertEqual(answer, {"total": 1, "stacks": [{"id": stack["id"], "name": "Sketchbook", "tags": ["daily"], "loras": [
            {"name": "Ink Sketch", "path": "loras:styles/ink_sketch.safetensors", "loader_name": os.path.join("styles", "ink_sketch.safetensors"), "strength": 0.6, "clip_strength": 0.4, "active": True,
             "base_model": "SDXL 1.0", "trigger_words": ["inksketch", "pen lines, hatching"], "words_off": ["inksketch", "hatching"], "word_weights": {"pen lines, hatching": 1.1, "pen lines": 1.3}},
            {"name": "gone.safetensors", "missing": True, "strength": 1.0, "clip_strength": 1.0, "active": False}]}]})
        self.assertEqual(await self.tool("list_stacks", id=stack["id"]), answer)
        self.assertEqual((await self.tool("list_stacks"))["total"], 2)
        self.assertIn("leave out search", (await self.tool("list_stacks", search="zebra"))["hint"])
        self.assertIn("not found", await self.refusal("list_stacks", id="0" * 32))

    async def test_search_characters(self):
        self.assertEqual(await self.tool("search_characters"), {"total": 0, "characters": [], "hint": "The user has not made any characters."})
        mira, folder = await self.add_character()
        bram = await self.context.characters.create({"name": "Bram"})
        found = {"id": mira["id"], "name": "Mira Vale", "tags": ["private label"], "pinned": True, "outfits": ["Raincoat", "Gala"], "lora_count": 2, "missing_loras": 1, "image_roles": ["face", "full body"]}
        self.assertEqual(await self.tool("search_characters"), {"total": 2, "characters": [{"id": bram["id"], "name": "Bram", "lora_count": 0}, found]})
        for search in ("vale MIRA", "label", "red_hair", "yellow raincoat", "gala", "tall"):
            self.assertEqual(await self.tool("search_characters", search=search), {"total": 1, "characters": [found]}, search)
        for search in ("private note", "zebra"):
            self.assertIn("leave out search", (await self.tool("search_characters", search=search))["hint"])
        page = await self.tool("search_characters", limit=1)
        self.assertEqual((page["total"], page["next_offset"], [hit["name"] for hit in page["characters"]]), (2, 1, ["Bram"]))
        self.assertEqual([hit["name"] for hit in (await self.tool("search_characters", limit=1, offset=1))["characters"]], ["Mira Vale"])
        self.assertIn("there are 2", (await self.tool("search_characters", offset=9))["hint"])
        broken = "e" * 32
        (folder / f"{broken}.character.json").write_text("{", encoding="utf-8")
        self.assertIn("1 character file cannot be read", (await self.tool("search_characters"))["unreadable"])
        self.assertIn("damaged or from a newer version", await self.refusal("get_character", character=broken))

    async def test_get_character(self):
        mira, folder = await self.add_character(notes=f"See {self.L}/styles for more.")
        bram = await self.context.characters.create({"name": "Bram"})
        before = {path.name: path.read_bytes() for path in folder.iterdir()}
        answer = await self.tool("get_character", character=" mira VALE ")
        self.assertEqual(await self.tool("get_character", character=mira["id"]), answer)
        self.assertRegex(answer.pop("notes"), r"^See <root \d+>/styles for more\.$")
        # The words of the proportions go in every prompt, those of the nude base only without an outfit.
        looks, told = "red hair, (green eyes:1.2), tall, broad shoulders, toned", f"{mira['description']} The body has broad shoulders and a toned body."
        self.assertEqual(answer, {
            "id": mira["id"], "name": "Mira Vale", "pinned": True, "tags": ["private label"], **{key: mira[key] for key in ("face", "body", "description", "negative")}, "default_outfit": "22222222",
            "prompt_without_outfit": {"tags": f"{looks}, nude", "description": f"{told} The character is nude."},
            "outfits": [{"id": "11111111", "name": "Raincoat", "tags": "yellow_raincoat, boots", "description": "She wears a raincoat.",
                         "prompt": {"tags": f"{looks}, yellow_raincoat, boots", "description": f"{told} She wears a raincoat."}},
                        {"id": "22222222", "name": "Gala", "tags": "evening gown", "prompt": {"tags": f"{looks}, evening gown", "description": told}}],
            "loras": [{"name": "Ink Sketch", "path": "loras:styles/ink_sketch.safetensors", "loader_name": os.path.join("styles", "ink_sketch.safetensors"), "strength": 0.75, "clip_strength": 0.5, "active": True,
                       "base_model": "SDXL 1.0", "trigger_words": ["inksketch", "pen lines, hatching"], "words_off": ["inksketch"]},
                      {"name": "gone.safetensors", "missing": True, "strength": 1.0, "clip_strength": 1.0, "active": False}],
            "images": [{"role": "face", "width": 8, "height": 6}, {"role": "full body", "outfit": "11111111", "width": 8, "height": 8}]})
        self.assertEqual([model["name"] for model in (await self.tool("get_models", paths=[answer["loras"][0]["path"]]))["models"]], ["Ink Sketch"])
        self.assertEqual(await self.tool("get_character", character="bram"), {"id": bram["id"], "name": "Bram"})
        self.assertIn("Close names: Mira Vale", await self.refusal("get_character", character="Mira Vail"))
        self.assertIn("not found", await self.refusal("get_character", character="0" * 32))
        self.assertEqual({path.name: path.read_bytes() for path in folder.iterdir()}, before)
        # Another system can write a second file with the same name.
        twin = "f" * 32
        (folder / f"{twin}.character.json").write_text(json.dumps({"format": 1, "id": twin, "name": "BRAM"}), encoding="utf-8")
        self.assertIn(twin, await self.refusal("get_character", character="Bram"))

    async def test_an_error_of_the_characters_folder_holds_no_path(self):
        elsewhere = self.tmp / "my people"
        await self.context.settings.update({"characters_path": str(elsewhere)})
        await self.context.characters.create({"name": "Bram", "notes": f"Kept in {elsewhere}"})
        self.assertRegex((await self.tool("get_character", character="Bram"))["notes"], r"^Kept in <root \d+>$")
        with mock.patch.object(type(self.context.characters), "read_all", side_effect=PermissionError(13, "Permission denied", "/srv/people/x.character.json")):
            for name, arguments in (("search_characters", {}), ("get_character", {"character": "Bram"})):
                text = await self.refusal(name, **arguments)
                self.assertIn("cannot be read now", text)
                self.assertNotIn("/", text)

    async def test_reports(self):
        twins = ["loras:twins/deep/one.safetensors", "loras:twins/one.safetensors"]
        for kind in ("duplicates", "name_conflicts"):
            answer = await self.tool("library_report", kind=kind)
            self.assertEqual((answer["library"], answer["total"], sorted(answer["groups"][0]["models"])), ("loras", 1, twins))
            self.assertEqual((await self.tool("library_report", kind=kind, library="checkpoints"))["total"], 0)
        self.assertEqual((await self.tool("library_report", kind="statistics"))["overview"]["lora_count"], 6)
        self.assertEqual(await self.tool("library_report", kind="updates", library="loras"), {"total": 0, "updates": [], "more": 0})
        self.assertEqual((await self.tool("library_report", kind="downloads"))["queued"], 0)
        self.assertTrue((await self.tool("library_report", kind="health"))["checks"])
        self.assertIn("leave out library", await self.refusal("library_report", kind="health", library="loras"))
        self.assertIn("only tracked", await self.refusal("library_report", kind="updates", library="other"))

    async def test_a_file_outside_comfyuis_folders_has_no_loader_name(self):
        extra = self.tmp / "extra"
        extra.mkdir()
        (extra / "far.safetensors").write_bytes(bytes(10))
        await self.context.settings.update({"extra_folder_paths": {"loras": [str(extra)]}})
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        model = (await self.tool("search_models", search="far"))["models"][0]
        self.assertEqual((model["path"], "loader_name" in model), ("loras:far.safetensors", False))
        self.assertIn("ComfyUI does not search", model["not_loadable"])

    async def test_a_long_answer_loses_its_last_entries_and_can_be_read_on(self):
        with mock.patch.object(mcp_tools, "RESULT_CHARS", 1100):
            seen, offset = [], 0
            while offset is not None:
                answer = await self.tool("search_models", offset=offset)
                self.assertTrue(answer["models"])
                seen += [model["path"] for model in answer["models"]]
                if "left_out" in answer:
                    self.assertEqual(len(answer["models"]) + answer["left_out"] + offset, 6)
                    self.assertIn("next_offset", answer["note"])
                offset = answer.get("next_offset")
        self.assertEqual(len(set(seen)), 6)
        self.assertEqual(len(seen), 6)


class Limits(unittest.TestCase):
    def size(self, value):
        return len(json.dumps(value, ensure_ascii=False))

    def test_an_answer_of_any_shape_fits_and_stays_json(self):
        long = "x" * 100_000
        for result, entries in (({"models": [{"notes": long}] * 20}, "models"), ({"models": [{f"k{n}": long for n in range(40)}]}, "models"), ({"prompt": long, "gen_params": {str(n): long for n in range(500)}}, ""),
                                ({"lists": [[long] * 300] * 300}, "")):
            fitted = mcp_tools.fit(mcp_tools.Answer(result, entries))
            self.assertLessEqual(self.size(fitted), mcp_tools.RESULT_CHARS)
            self.assertEqual(json.loads(json.dumps(fitted)), fitted)
        many = mcp_tools.fit(mcp_tools.Answer({"models": [{"name": "x" * 3000}] * 20}, "models"))
        self.assertEqual(len(many["models"]) + many["left_out"], 20)
        self.assertIn("Ask for fewer", many["note"])

    def test_numbers_json_does_not_have_become_null(self):
        self.assertEqual(mcp_tools.fit(mcp_tools.Answer({"a": [float("nan"), float("inf"), 1.5]})), {"a": [None, None, 1.5]})

    def test_what_cannot_fit_is_refused(self):
        deep = {"a": 1}
        for _ in range(7):
            deep = {str(n): deep for n in range(10)} if self.size(deep) < 200_000 else deep
        with self.assertRaises(ToolError):
            mcp_tools.fit(mcp_tools.Answer(deep))

    def test_folders_of_this_computer_in_texts_but_not_in_addresses_or_places(self):
        value = {"notes": "in /models/x", "source_link": "https://civitai.com/models/3", "path": "loras:a/models/b.safetensors", "list": ["/models"]}
        self.assertEqual(mcp_tools.renamed(value, lambda text: text.replace("/models", "<root 1>")), {**value, "notes": "in <root 1>/x", "list": ["<root 1>"]})

    def test_usage_tips_of_any_shape(self):
        for tips in ("", "{broken", "[1]", None, {"strength": None}, {"strength": "strong"}):
            self.assertNotIn("recommended_strength", mcp_tools.tips_of(tips))
        for case in json.loads(Path(__file__).with_name("clip_cases.json").read_text(encoding="utf-8")):
            self.assertEqual(mcp_tools.recommended_clip(mcp_tools.tips_of(case["tips"]), case["strength"]), case["clip"], case)
        self.assertEqual(mcp_tools.tips_of({"strength": 0.5, "strength_max": 1, "note": ""}), {"recommended_strength": 0.5, "usage_tips": {"strength_max": 1}})


if __name__ == "__main__":
    unittest.main()
