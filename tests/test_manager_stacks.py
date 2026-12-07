"""Preset stacks on the LoRAs of stacks_tree.json: CRUD, limits, revisions, resolving by sha256 and by name, trigger word choices, syntax, add and the write guard."""
import os
import unittest

from library_support import fixture
from recipes_support import RecipeCase

TREE = fixture("stacks_tree.json", "stacks")
SHA_A, SHA_B, SHA_D = "a" * 64, "b" * 64, "d" * 64
FOREIGN = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site", "X-LM-Client": ""}


class StackCase(RecipeCase):
    spec = TREE

    async def post(self, path, body=None, **kw):
        return await self.call("POST", f"/api/lm/{path}", json=body if body is not None else {}, **kw)

    async def create(self, body, status=200):
        response, answer = await self.post("stacks", body)
        self.assertEqual(response.status, status, answer)
        return answer.get("stack")


class Crud(StackCase):
    async def test_create_read_list_update_delete(self):
        self.now = 1_700_000_100.0
        stack = await self.create({"name": "  Portrait  ", "entries": [{"name": "film_grain.safetensors", "sha256": SHA_A, "strength": 0.8, "clip_strength": 0.5}]})
        self.assertRegex(stack["id"], r"^[0-9a-f]{32}$")
        self.assertEqual((stack["name"], stack["revision"], stack["created"], stack["modified"]), ("Portrait", 1, self.now, self.now))
        self.assertEqual(stack["entries"][0], {"sha256": SHA_A, "name": "film_grain.safetensors", "strength": 0.8, "clip_strength": 0.5, "active": True, "missing": False,
                                               "file_path": f"{self.L}/film_grain.safetensors", "current_name": "film_grain.safetensors", "model_name": "Film Grain",
                                               "base_model": "SDXL 1.0", "preview_url": stack["entries"][0]["preview_url"], "trigger_words": ["grain", "film look, 35mm"]})
        self.assertIn("film_grain.webp", stack["entries"][0]["preview_url"])
        _, body = await self.get(f"stacks/{stack['id']}")
        self.assertEqual(body["stack"], stack)

        await self.create({"name": "Anime"})
        _, body = await self.get("stacks")
        self.assertEqual([(item["name"], item["count"], item["missing"], item["revision"]) for item in body["stacks"]], [("Anime", 0, 0, 1), ("Portrait", 1, 0, 1)])
        self.assertEqual(set(body["stacks"][0]), {"id", "name", "count", "missing", "revision", "modified"})

        self.now += 5
        response, body = await self.post(f"stacks/{stack['id']}/update", {"revision": 1, "name": "Portraits", "entries": [{"name": "styles/ink_wash.safetensors", "active": False}]})
        self.assertEqual(response.status, 200, body)
        updated = body["stack"]
        self.assertEqual((updated["name"], updated["revision"], updated["created"], updated["modified"]), ("Portraits", 2, stack["created"], self.now))
        self.assertEqual([(entry["name"], entry["sha256"], entry["strength"], entry["clip_strength"], entry["active"], entry["missing"]) for entry in updated["entries"]],
                         [("styles/ink_wash.safetensors", "", 1.0, 1.0, False, False)])
        response, body = await self.post(f"stacks/{stack['id']}/update", {"revision": 2, "name": "portraits"})
        self.assertEqual((response.status, body["stack"]["name"], len(body["stack"]["entries"])), (200, "portraits", 1))

        response, body = await self.post(f"stacks/{stack['id']}/delete")
        self.assertEqual(response.status, 200, body)
        self.assertEqual(body["stack"], {"id": stack["id"], "name": "portraits", "created": stack["created"],
                                         "entries": [{"sha256": "", "name": "styles/ink_wash.safetensors", "strength": 1.0, "clip_strength": 1.0, "active": False}]})
        response, missing = await self.get(f"stacks/{stack['id']}")
        self.assertEqual((response.status, missing["code"]), (404, "not_found"))

        restored = await self.create(body["stack"])
        self.assertEqual((restored["id"], restored["created"], restored["name"], restored["revision"]), (stack["id"], stack["created"], "portraits", 1))
        response, again = await self.post("stacks", body["stack"])
        self.assertEqual((response.status, again["code"]), (409, "id_taken"))

    async def test_unknown_ids(self):
        for method, path in (("GET", "stacks/0123456789abcdef0123456789abcdef"), ("GET", "stacks/nope/syntax"), ("POST", "stacks/nope/update"),
                             ("POST", "stacks/nope/add"), ("POST", "stacks/nope/duplicate"), ("POST", "stacks/nope/delete")):
            body = {"revision": 1, "file_paths": ["x"]}
            response, answer = await self.call(method, f"/api/lm/{path}", **({"json": body} if method == "POST" else {}))
            self.assertEqual((response.status, answer["code"]), (404, "not_found"), path)

    async def test_duplicate(self):
        stack = await self.create({"name": "Base", "entries": [{"name": "film_grain.safetensors", "sha256": SHA_A, "strength": 0.7}]})
        names = []
        for _ in range(2):
            response, body = await self.post(f"stacks/{stack['id']}/duplicate")
            self.assertEqual(response.status, 200, body)
            names.append(body["stack"]["name"])
            self.assertNotEqual(body["stack"]["id"], stack["id"])
            self.assertEqual([(entry["name"], entry["strength"]) for entry in body["stack"]["entries"]], [("film_grain.safetensors", 0.7)])
        self.assertEqual(names, ["Base (copy)", "Base (copy 2)"])
        long = await self.create({"name": "y" * 100})
        _, body = await self.post(f"stacks/{long['id']}/duplicate")
        self.assertEqual(body["stack"]["name"], "y" * 93 + " (copy)")


class Limits(StackCase):
    async def test_invalid_creates(self):
        for case in TREE["invalid_creates"]:
            response, body = await self.post("stacks", case["body"])
            self.assertEqual((response.status, body.get("code")), (case["status"], case["code"]), case["name"])
        for value in (float("nan"), float("inf")):
            response, body = await self.post("stacks", {"name": "A", "entries": [{"name": "a.safetensors", "strength": value}]})
            self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        _, body = await self.get("stacks")
        self.assertEqual(body["stacks"], [])

    async def test_name_is_unique_without_case(self):
        first = await self.create({"name": "Faces"})
        response, body = await self.post("stacks", {"name": "FACES"})
        self.assertEqual((response.status, body["code"]), (409, "name_taken"))
        other = await self.create({"name": "Hands"})
        response, body = await self.post(f"stacks/{other['id']}/update", {"revision": 1, "name": "faces"})
        self.assertEqual((response.status, body["code"]), (409, "name_taken"))
        self.assertEqual(first["name"], "Faces")

    async def test_sixty_four_entries(self):
        entries = [{"name": f"l{index}.safetensors"} for index in range(64)]
        stack = await self.create({"name": "Full", "entries": entries})
        self.assertEqual(len(stack["entries"]), 64)
        response, body = await self.post("stacks", {"name": "Over", "entries": entries + [{"name": "l64.safetensors"}]})
        self.assertEqual((response.status, body["code"]), (400, "too_many_entries"))
        response, body = await self.post(f"stacks/{stack['id']}/add", {"file_paths": [f"{self.L}/film_grain.safetensors"]})
        self.assertEqual(response.status, 200, body)
        self.assertEqual((body["added"], body["skipped"], body["stack"]["revision"]), ([], [{"file_path": f"{self.L}/film_grain.safetensors", "reason": "limit"}], 1))

    async def test_revision_conflict(self):
        stack = await self.create({"name": "R"})
        response, body = await self.post(f"stacks/{stack['id']}/update", {"revision": 1, "name": "R2"})
        self.assertEqual(response.status, 200, body)
        response, body = await self.post(f"stacks/{stack['id']}/update", {"revision": 1, "name": "R3"})
        self.assertEqual((response.status, body["code"], body["revision"]), (409, "revision_conflict", 2))
        response, body = await self.post(f"stacks/{stack['id']}/update", {"name": "R3"})
        self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        _, body = await self.get(f"stacks/{stack['id']}")
        self.assertEqual((body["stack"]["name"], body["stack"]["revision"]), ("R2", 2))


class Resolving(StackCase):
    async def test_sha_then_name_then_missing(self):
        stack = await self.create({"name": "Mix", "entries": [
            {"name": "old/moved.safetensors", "sha256": SHA_A},
            {"name": "STYLES/Detail_Tweaker.safetensors"},
            {"name": "gone.safetensors", "sha256": SHA_D}]})
        self.assertEqual([(entry["current_name"], entry["missing"], entry["base_model"]) for entry in stack["entries"]],
                         [("film_grain.safetensors", False, "SDXL 1.0"), ("styles/detail_tweaker.safetensors", False, "Illustrious"), (None, True, "")])
        self.assertEqual(stack["entries"][2]["file_path"], None)
        _, body = await self.get("stacks")
        self.assertEqual((body["stacks"][0]["count"], body["stacks"][0]["missing"]), (3, 1))

    async def test_a_moved_lora_is_found_by_sha256(self):
        stack = await self.create({"name": "Move", "entries": [{"name": "styles/detail_tweaker.safetensors", "sha256": SHA_B}]})
        os.makedirs(f"{self.L}/moved", exist_ok=True)
        for suffix in (".safetensors", ".metadata.json"):
            os.replace(f"{self.L}/styles/detail_tweaker{suffix}", f"{self.L}/moved/renamed{suffix}")
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        _, body = await self.get(f"stacks/{stack['id']}")
        entry = body["stack"]["entries"][0]
        self.assertEqual((entry["name"], entry["current_name"], entry["missing"]), ("styles/detail_tweaker.safetensors", "moved/renamed.safetensors", False))
        _, body = await self.get(f"stacks/{stack['id']}/syntax")
        self.assertEqual(body["code"], "<lora:moved/renamed:1:1>")


SELECTION = {"groups": [
    {"text": "grain", "active": False, "strength": 1, "items": [{"text": "grain", "active": True}], "present": True},
    {"text": "film look, 35mm", "active": True, "strength": 1.2, "items": [{"text": "film look", "active": True, "strength": 0.7}, {"text": "35mm", "active": False}]},
    {"text": "no longer in the file", "active": True, "items": []}]}
STORED = {"groups": [
    {"text": "grain", "active": False, "strength": 1.0, "items": [{"text": "grain", "active": True}]},
    {"text": "film look, 35mm", "active": True, "strength": 1.2, "items": [{"text": "film look", "active": True, "strength": 0.7}, {"text": "35mm", "active": False}]},
    {"text": "no longer in the file", "active": True, "strength": 1.0, "items": []}]}


class Words(StackCase):
    async def test_selection_is_stored_in_the_loader_shape_and_kept(self):
        stack = await self.create({"name": "W", "entries": [{"name": "film_grain.safetensors", "sha256": SHA_A, "selection": SELECTION}, {"name": "styles/ink_wash.safetensors", "selection": None}]})
        first, second = stack["entries"]
        # Unknown keys such as the loader's `present` are dropped; a group the file no longer has stays.
        self.assertEqual((first["selection"], first["trigger_words"]), (STORED, ["grain", "film look, 35mm"]))
        self.assertNotIn("selection", second)
        self.assertEqual(second["trigger_words"], [])

        _, body = await self.post(f"stacks/{stack['id']}/duplicate")
        self.assertEqual(body["stack"]["entries"][0]["selection"], STORED)
        _, body = await self.post(f"stacks/{stack['id']}/add", {"file_paths": [f"{self.L}/styles/detail_tweaker.safetensors"]})
        self.assertEqual([("selection" in entry) for entry in body["stack"]["entries"]], [True, False, False])
        _, body = await self.get(f"stacks/{stack['id']}/syntax")
        self.assertEqual(body["code"], "<lora:film_grain:1:1> <lora:styles/ink_wash:1:1> <lora:styles/detail_tweaker:1:1>")

        response, body = await self.post(f"stacks/{stack['id']}/update", {"revision": 1, "entries": [{"name": "film_grain.safetensors", "selection": {"groups": []}}]})
        self.assertEqual((response.status, body["code"]), (409, "revision_conflict"))
        response, body = await self.post(f"stacks/{stack['id']}/update", {"revision": 2, "entries": [{"name": "film_grain.safetensors", "sha256": SHA_A}]})
        self.assertEqual(response.status, 200, body)
        self.assertNotIn("selection", body["stack"]["entries"][0])

        response, deleted = await self.post(f"stacks/{body['stack']['id']}/delete")
        self.assertEqual(response.status, 200, deleted)
        again = await self.create({"name": "W2", "entries": [{"name": "film_grain.safetensors", "selection": SELECTION}]})
        _, deleted = await self.post(f"stacks/{again['id']}/delete")
        self.assertEqual(deleted["stack"]["entries"][0]["selection"], STORED)
        restored = await self.create(deleted["stack"])
        self.assertEqual(restored["entries"][0]["selection"], STORED)


class Syntax(StackCase):
    async def test_active_found_entries_with_skipped(self):
        stack = await self.create({"name": "S", "entries": [
            {"name": "film_grain.safetensors", "sha256": SHA_A, "strength": 0.75, "clip_strength": 1.5},
            {"name": "styles/ink_wash.safetensors", "active": False},
            {"name": "gone.safetensors", "sha256": SHA_D},
            {"name": "styles/detail_tweaker.safetensors", "strength": -1}]})
        response, body = await self.get(f"stacks/{stack['id']}/syntax")
        self.assertEqual(response.status, 200, body)
        self.assertEqual(body, {"success": True, "code": "<lora:film_grain:0.75:1.5> <lora:styles/detail_tweaker:-1:1>",
                                "skipped": [{"name": "styles/ink_wash.safetensors", "reason": "inactive"}, {"name": "gone.safetensors", "reason": "missing"}]})
        empty = await self.create({"name": "E"})
        _, body = await self.get(f"stacks/{empty['id']}/syntax")
        self.assertEqual((body["code"], body["skipped"]), ("", []))


class Add(StackCase):
    async def test_add_skips_duplicates_and_unknown_paths(self):
        stack = await self.create({"name": "A", "entries": [{"name": "film_grain.safetensors", "sha256": SHA_A, "strength": 0.5}]})
        paths = [f"{self.L}/film_grain.safetensors", f"{self.L}/styles/ink_wash.safetensors", f"{self.L}/styles/ink_wash.safetensors", f"{self.L}/nope.safetensors",
                 f"{self.L}/styles/detail_tweaker.safetensors"]
        response, body = await self.post(f"stacks/{stack['id']}/add", {"file_paths": paths})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(body["added"], ["styles/ink_wash.safetensors", "styles/detail_tweaker.safetensors"])
        self.assertEqual(body["skipped"], [{"file_path": paths[0], "reason": "duplicate"}, {"file_path": paths[2], "reason": "duplicate"}, {"file_path": paths[3], "reason": "not_found"}])
        self.assertEqual(body["stack"]["revision"], 2)
        self.assertEqual([(entry["name"], entry["sha256"], entry["strength"], entry["clip_strength"], entry["active"]) for entry in body["stack"]["entries"][:2]],
                         [("film_grain.safetensors", SHA_A, 0.5, 1.0, True), ("styles/ink_wash.safetensors", "c" * 64, 1.0, 1.0, True)])
        for bad in ({}, {"file_paths": []}, {"file_paths": [""]}, {"file_paths": "x"}):
            response, answer = await self.post(f"stacks/{stack['id']}/add", bad)
            self.assertEqual((response.status, answer["code"]), (400, "invalid_parameter"), bad)


class Guard(StackCase):
    async def test_cross_site_posts_are_refused(self):
        stack = await self.create({"name": "G"})
        for path, body in (("stacks", {"name": "X"}), (f"stacks/{stack['id']}/update", {"revision": 1, "name": "X"}), (f"stacks/{stack['id']}/add", {"file_paths": [f"{self.L}/film_grain.safetensors"]}),
                           (f"stacks/{stack['id']}/duplicate", {}), (f"stacks/{stack['id']}/delete", {})):
            response, _ = await self.call("POST", f"/api/lm/{path}", json=body, headers=FOREIGN)
            self.assertEqual(response.status, 403, path)
        _, body = await self.get("stacks")
        self.assertEqual([(item["name"], item["revision"]) for item in body["stacks"]], [("G", 1)])


if __name__ == "__main__":
    unittest.main()
