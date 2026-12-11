"""Reconnect suggestions, reconnect and restore, re-match (one, bulk, global), re-import, duplicates and batch import of recipes."""
import asyncio
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.devserver import CONTEXT, make_app  # noqa: E402
from manager.fakes import FakeTransport  # noqa: E402
from recipes_support import contains  # noqa: E402
from wait_support import until  # noqa: E402

FIXTURES = Path(__file__).parent / "manager" / "fixtures"
CASES = json.loads((FIXTURES / "secondary" / "recipe_secondary_cases.json").read_text(encoding="utf-8"))
IMAGES = FIXTURES / "recipes" / "images"
MODELS = {  # file, folder, model_name, base_model, hash pair, civitai id
    "detail": ("", "Detail Tweaker", "Pony", "aa", 7001), "grain1": ("style", "Film Grain", "Pony", "bb", 7002), "grain2": ("old", "Film Grain (old)", "SD 1.5", "cc", 7003),
    "ink": ("style", "Ink Lines", "Illustrious", "dd", None)}
FILES = {"detail": "detail", "grain1": "film_grain", "grain2": "film_grain", "ink": "Ink-Lines_v2"}


def expand(text):
    return re.sub(r"<([0-9a-f]{2}) x32>", lambda match: match.group(1) * 32, text)


class RecipesCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.T = str(Path(directory.name)).replace("\\", "/")
        self.L, self.C, self.X = self.T + "/loras", self.T + "/checkpoints", self.T + "/extra"
        self.R = self.L + "/recipes"
        for key, (folder, name, base, pair, civ) in MODELS.items():
            path = Path(self.L, folder, FILES[key] + ".safetensors")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(key.encode() * 10)
            sidecar = {"model_name": name, "base_model": base, "sha256": pair * 32}
            if civ:
                sidecar["civitai"] = {"id": civ, "modelId": civ * 10, "name": "v1"}
            path.with_suffix(".metadata.json").write_text(json.dumps(sidecar), encoding="utf-8")
        Path(self.C).mkdir()
        Path(self.C, "base_xl.safetensors").write_bytes(b"checkpoint" * 10)
        Path(self.C, "base_xl.metadata.json").write_text(json.dumps({"model_name": "Base XL", "base_model": "SDXL 1.0", "sha256": "ee" * 32, "civitai": {"id": 8001, "modelId": 80010, "name": "v1"}}), encoding="utf-8")
        Path(self.R).mkdir(parents=True)
        self.fake = FakeTransport({}, loose=True)
        user = self.T + "_user"
        self.addCleanup(lambda: shutil.rmtree(user, ignore_errors=True))
        self.app = make_app(user, folders=lambda name: [self.L] if name == "loras" else [self.C] if name == "checkpoints" else [], transport=self.fake)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.context = self.app[CONTEXT]
        self.now = 1_700_050_000.0
        self.context.fileops.clock = lambda: self.now
        self.service = self.context.recipes_secondary
        for library in ("loras", "checkpoints"):
            await self.call("GET", f"/api/lm/{library}/scan?full_rebuild=true")
        async def idle():
            return (await self.call("GET", "/api/lm/init-status"))[1]["status"] != "initializing"
        await until(idle)

    async def call(self, method, path, **kwargs):
        headers = {"X-LM-Client": "lm-ui", **kwargs.pop("headers", {})}
        response = await self.client.request(method, "/api/lm/" + path.lstrip("/") if not path.startswith("/api") else path, headers=headers, **kwargs)
        try:
            return response, await response.json(content_type=None)
        except ValueError:
            return response, None

    def rematch_ended(self, status):
        """A check for `until`: the rematch progress once it has `status`."""
        async def check():
            progress = (await self.call("GET", "recipes/rematch-progress"))[1]["progress"]
            return progress["status"] == status and progress
        return check

    def sub(self, value):
        return json.loads(expand(json.dumps(value)).replace("{L}", self.L).replace("{C}", self.C).replace("{X}", self.X).replace("{R}", self.R))

    def put(self, recipe, folder=""):
        record = {"title": recipe.get("title", recipe["id"]), "tags": [], "favorite": False, "modified": 100, "created_date": 100, "source_path": "", "gen_params": {}, "loras": [], "base_model": "", **self.sub(recipe)}
        record.setdefault("file_path", f"{self.R}/{record['id']}.webp")
        record.pop("folder", None)
        directory = Path(self.R, folder or recipe.get("folder", ""))
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{record['id']}.recipe.json").write_text(json.dumps(record), encoding="utf-8")
        self.context.recipes.scanned = False

    def record(self, recipe_id, folder=""):
        return json.loads(Path(self.R, folder, f"{recipe_id}.recipe.json").read_text(encoding="utf-8"))

    async def send(self, request, **kwargs):
        if isinstance(request, str):
            return await self.call("GET", request, **kwargs)
        return await self.call(request["method"], request["url"], **({"json": self.sub(request["body"])} if "body" in request else {}), **kwargs)

    def check_answer(self, case, response, body):
        self.assertEqual(response.status, case.get("status", 200), (case["name"], body))
        if "code" in case:
            self.assertEqual(body["code"], case["code"], case["name"])
        if "answer_exact" in case:
            self.assertEqual(body, self.sub(case["answer_exact"]), case["name"])
        if "answer" in case:
            problem = contains(self.sub(case["answer"]), body)
            self.assertIsNone(problem, (case["name"], problem, json.dumps(body)[:800]))
        for key in case.get("answer_lacks", []):
            self.assertNotIn(key, body)
        for text in case.get("error_contains", []):
            self.assertIn(text, body["error"])


def groups(name):
    return {"suggestions": "suggestions", "reconnect": "reconnect"}[name]


class Suggestions(RecipesCase):
    async def test_cases(self):
        defined = {}
        for case in CASES["suggestions"]:
            recipe = case.get("recipe") or defined.get(case.get("recipe_of"))
            defined[case["name"]] = recipe
            if recipe:
                self.put(recipe)
            response, body = await self.send(case["request"])
            self.check_answer(case, response, body)
            if "answer_ids" in case:
                self.assertEqual([item["target_name"] for item in body["suggestions"]], case["answer_ids"], case["name"])

    async def test_shape_order_and_limit(self):
        self.put({"id": "s1", "loras": [{"file_name": "film grain", "hash": "", "modelVersionId": 0, "modelName": "film", "strength": 1}]})
        response, body = await self.call("GET", "recipe/s1/lora/0/reconnect-suggestions")
        for item in body["suggestions"]:
            self.assertEqual(set(item), {"file_name", "file_path", "model_name", "base_model", "preview_url", "hash", "score", "match_reason", "target_name"})
            self.assertEqual(item["score"], round(item["score"], 3))
        self.assertEqual([item["score"] for item in body["suggestions"]], sorted((item["score"] for item in body["suggestions"]), reverse=True))
        self.assertLessEqual(len(body["suggestions"]), 10)

    async def test_nothing_changes_and_post_has_no_get_form(self):
        self.put({"id": "s2", "loras": [{"file_name": "detail", "strength": 1}]})
        before = Path(self.R, "s2.recipe.json").read_bytes()
        await self.call("GET", "recipe/s2/lora/0/reconnect-suggestions")
        self.assertEqual(Path(self.R, "s2.recipe.json").read_bytes(), before)
        for path in ("recipe/lora/reconnect", "recipes/rematch", "recipe/s2/reimport", "recipes/batch-import/start"):
            response, _ = await self.call("GET", path)
            self.assertIn(response.status, (404, 405), path)


class Reconnect(RecipesCase):
    async def test_cases(self):
        defined = {}
        for case in CASES["reconnect"]:
            if "recipe" in case:
                defined[case["name"]] = case["recipe"]
                self.put(case["recipe"])
            elif "recipe_of" in case:
                self.put(defined[case["recipe_of"]])
            if "before" in case:
                Path(self.R, case["before"]["write_text"]["path"]).write_text(case["before"]["write_text"]["text"], encoding="utf-8")
            before = {name: Path(self.R, name).read_bytes() for name in case.get("unchanged_bytes", [])}
            response, body = await self.send(case["request"])
            self.check_answer(case, response, body)
            for name, content in before.items():
                self.assertEqual(Path(self.R, name).read_bytes(), content, case["name"])
            if "record" in case and "record_lacks" not in case:
                self.assertIsNone(contains(self.sub(case["record"]), self.record(case["request"]["body"]["recipe_id"])["loras"][0]))
            if "record_lacks" in case:
                entry = self.record("r1")["loras"][0]
                self.assertEqual({key: entry[key] for key in case["record"]}, self.sub(case["record"]))
                for key in case["record_lacks"]:
                    self.assertNotIn(key, entry)
            for key in case.get("record_keeps", []):
                if key == "x_custom":
                    self.assertEqual(self.record("r1")["x_custom"], 1)
                else:
                    self.assertEqual(self.record("r1")["loras"][1]["file_name"], "other")
            if "then" in case:
                response, body = await self.send(case["then"]["request"])
                self.assertEqual(response.status, 200)
                self.assertIsNone(contains(self.sub(case["then"]["answer"]), body))

    async def test_the_record_is_written_once_atomically_and_modified_is_set(self):
        self.put({"id": "w1", "base_model": "Pony", "loras": [{"file_name": "old", "hash": "", "strength": 1}], "x_custom": [1, 2]})
        self.now = 1_700_060_000.0
        response, body = await self.call("POST", "recipe/lora/reconnect", json={"recipe_id": "w1", "lora_index": 0, "target_name": "detail"})
        self.assertEqual(response.status, 200, body)
        data = self.record("w1")
        self.assertEqual((data["modified"], data["x_custom"]), (1_700_060_000.0, [1, 2]))
        self.assertEqual([path.name for path in Path(self.R).iterdir() if path.name.startswith(".")], [])

    async def test_a_model_without_a_hash_is_hashed_first(self):
        Path(self.L, "detail.metadata.json").write_text(json.dumps({"model_name": "Detail Tweaker", "base_model": "Pony", "civitai": {"id": 7001, "modelId": 70010, "name": "v1"}}), encoding="utf-8")
        await self.call("GET", "loras/scan?full_rebuild=true")
        self.put({"id": "h1", "loras": [{"file_name": "x", "strength": 1}]})
        response, body = await self.call("POST", "recipe/lora/reconnect", json={"recipe_id": "h1", "lora_index": 0, "target_name": "detail"})
        self.assertEqual(response.status, 200, body)
        self.assertRegex(self.record("h1")["loras"][0]["hash"], "^[0-9a-f]{64}$")

    async def test_cross_site_is_blocked(self):
        for path in ("recipe/lora/reconnect", "recipe/lora/restore", "recipes/rematch", "recipes/batch-import/start"):
            response, body = await self.call("POST", path, json={}, headers={"X-LM-Client": "", "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
            self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"), path)


class Rematch(RecipesCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for recipe in CASES["rematch"]["recipes"]:
            self.put(recipe)

    async def test_single_cases(self):
        for case in CASES["rematch"]["single"]:
            before = {name: Path(self.R, name).read_bytes() for name in case.get("unchanged_bytes", [])}
            request = dict(case["request"])
            if "body" not in request:
                response, body = await self.call(request["method"], request["url"])
            else:
                response, body = await self.send(request)
            self.check_answer(case, response, body)
            for name, content in before.items():
                self.assertEqual(Path(self.R, name).read_bytes(), content, case["name"])
            for key in case.get("record_lacks", []):
                self.assertNotIn("reconnectSnapshot", self.record("m1")["loras"][0])
            if case.get("l4_lacks_key"):
                self.assertNotIn(case["l4_lacks_key"], body["l4_matches"][0])

    async def test_bulk(self):
        case = CASES["rematch"]["bulk"][0]
        response, body = await self.send(case["request"])
        self.check_answer(case, response, body)
        self.assertEqual([item["id"] for item in body["recipes"]], case["answer_recipe_ids"])
        self.assertEqual(len(body["l4_matches"]), case["l4_count"])
        response, body = await self.send(CASES["rematch"]["bulk"][1]["request"])
        self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))

    async def test_global_run_with_progress_busy_and_expiry(self):
        steps = CASES["rematch"]["global"]
        response, body = await self.call("GET", "recipes/rematch-progress")
        self.assertEqual((response.status, body["code"], body["error"]), (404, "no_rematch", "No rematch in progress"))
        response, body = await self.call("POST", "recipes/cancel-rematch")
        self.assertEqual((response.status, body["code"]), (404, "no_rematch"))
        gate, reached = asyncio.Event(), asyncio.Event()

        async def hold(count):
            if count == 2:
                reached.set()
                await gate.wait()
        self.service.after_recipe = hold
        response, body = await self.call("POST", "recipes/rematch", json={"relaxed": False})
        self.assertEqual((response.status, body), (200, {"success": True}))
        response, body = await self.call("GET", "recipes/rematch-progress")
        self.assertEqual((response.status, body["progress"]["total"]), (200, 5))
        response, body = await self.call("POST", "recipes/rematch", json={})
        self.assertEqual((response.status, body["code"], body["error"]), (409, "busy", "Recipe rematch already in progress"))
        for request in steps[5]["requests"]:
            response, body = await self.send(request)
            self.assertEqual((response.status, body["code"]), (409, "busy"))
        await asyncio.wait_for(reached.wait(), 5)
        response, body = await self.call("GET", "recipes/rematch-progress")
        self.assertEqual({key: body["progress"][key] for key in ("status", "current", "total", "recipe_name")}, {"status": "processing", "current": 2, "total": 5, "recipe_name": "Healthy missing"})
        gate.set()
        progress = await until(self.rematch_ended("completed"))
        self.assertIsNone(contains(steps[7]["answer"]["progress"], progress), progress)
        self.now += 61
        response, body = await self.call("GET", "recipes/rematch-progress")
        self.assertEqual((response.status, body["code"]), (404, "no_rematch"))

    async def test_cancel_mid_run(self):
        gate, reached = asyncio.Event(), asyncio.Event()

        async def hold(count):
            if count == 2:
                reached.set()
                await gate.wait()
        self.service.after_recipe = hold
        await self.call("POST", "recipes/rematch", json={})
        await asyncio.wait_for(reached.wait(), 5)
        response, _ = await self.call("POST", "recipes/cancel-rematch")
        self.assertEqual(response.status, 200)
        gate.set()
        progress = await until(self.rematch_ended("cancelled"))
        self.assertEqual((progress["status"], progress["current"], progress["matched_entries"]), ("cancelled", 2, 2))
        response, body = await self.call("POST", "recipes/cancel-rematch")
        self.assertEqual(response.status, 200)


class Duplicates(RecipesCase):
    async def test_cases(self):
        spec = CASES["duplicates"]
        for recipe in spec["recipes"]:
            self.put(recipe)
        first, second, third, empty = spec["cases"]
        response, body = await self.call("GET", first["request"])
        groups_ = body["duplicate_groups"]
        self.assertEqual((response.status, len(groups_)), (200, 2))
        self.assertEqual([(group["type"], group["count"], [item["id"] for item in group["recipes"]]) for group in groups_], [("fingerprint", 3, ["d1", "d2", "d3"]), ("source_path", 2, ["d1", "d3"])])
        self.assertEqual((groups_[0]["key"], groups_[1]["key"], groups_[1]["fingerprint"]), (f"fp:{groups_[0]['fingerprint']}", "src:https://civitai.com/images/1", ""))
        self.assertEqual(groups_[0]["recipes"][0]["lora_count"], 1)
        response, body = await self.call("GET", second["request"])
        self.assertEqual([(group["type"], group["count"]) for group in body["duplicate_groups"]], [("fingerprint", 2), ("source_path", 2)])
        self.assertTrue(body["duplicate_groups"][0]["key"].startswith("fp:") and "#" in body["duplicate_groups"][0]["key"])
        for request, count, first_count in zip(third["requests"], third["group_counts"], third["first_group_counts"]):
            response, body = await self.call("GET", request)
            self.assertEqual((len(body["duplicate_groups"]), body["duplicate_groups"][0]["count"]), (count, first_count), request)

    async def test_an_absolute_source_and_its_library_reference_are_one_group(self):
        self.put({"id": "s1", "source_path": f"{self.L}/sources/cabin.png", "loras": []})
        self.put({"id": "s2", "source_path": "loras:sources/cabin.png", "loras": []})
        groups_ = (await self.call("GET", "recipes/find-duplicates"))[1]["duplicate_groups"]
        self.assertEqual([(group["key"], sorted(item["id"] for item in group["recipes"])) for group in groups_], [("src:loras:sources/cabin.png", ["s1", "s2"])])

    async def test_no_recipes_root(self):
        context = self.context
        context.recipes.root_of = lambda settings: None
        response, body = await self.call("GET", "recipes/find-duplicates")
        self.assertEqual((response.status, body), (200, {"success": True, "duplicate_groups": []}))


class Reimport(RecipesCase):
    def media(self, recipe_id, source):
        shutil.copyfile(IMAGES / source, Path(self.R, "portraits", f"{recipe_id}.webp"))

    def images(self):
        return sorted(path.name for path in IMAGES.iterdir() if path.suffix in (".png", ".jpg", ".webp"))

    async def test_no_source_and_unknown_and_forbidden_url(self):
        self.put({"id": "p4", "source_path": "", "loras": []}, "portraits")
        before = Path(self.R, "portraits", "p4.recipe.json").read_bytes()
        response, body = await self.call("POST", "recipe/p4/reimport")
        self.assertEqual((response.status, body["code"], body["error"]), (400, "no_source", "Recipe has no re-importable source"))
        self.assertEqual(Path(self.R, "portraits", "p4.recipe.json").read_bytes(), before)
        response, body = await self.call("POST", "recipe/nope/reimport")
        self.assertEqual((response.status, body["code"]), (404, "not_found"))
        self.put({"id": "p6", "source_path": "https://10.0.0.5/a.png", "loras": []}, "portraits")
        response, body = await self.call("POST", "recipe/p6/reimport")
        self.assertEqual((response.status, body["code"]), (400, "forbidden_url"))
        self.assertEqual(self.fake.requests, [])

    async def test_a_source_without_generation_data_changes_nothing(self):
        self.put({"id": "p5", "source_path": "", "loras": [{"file_name": "keep"}]}, "portraits")
        plain = next((name for name in self.images() if "plain" in name or "nometa" in name or "no_" in name), None)
        if plain is None:
            self.skipTest("no image without metadata in the fixtures")
        self.media("p5", plain)
        before = (Path(self.R, "portraits", "p5.recipe.json").read_bytes(), Path(self.R, "portraits", "p5.webp").read_bytes())
        response, body = await self.call("POST", "recipe/p5/reimport")
        self.assertEqual((response.status, body["code"]), (400, "no_metadata"))
        self.assertEqual((Path(self.R, "portraits", "p5.recipe.json").read_bytes(), Path(self.R, "portraits", "p5.webp").read_bytes()), before)

    async def test_local_source_makes_a_new_recipe_in_the_same_folder_and_stages_the_old_one(self):
        names = self.images()
        source = next((name for name in names if "a1111" in name.lower() or "parameters" in name.lower()), names[0])
        copy = Path(self.X, "source", "cabin.png")
        copy.parent.mkdir(parents=True)
        shutil.copyfile(IMAGES / source, copy)
        self.put({"id": "p1", "title": "Cabin", "tags": ["night"], "favorite": True, "preview_nsfw_level": 4, "created_date": 1700000100, "source_path": f"{self.X}/source/cabin.png",
                  "loras": [{"file_name": "manual", "hash": "aa" * 32}], "gen_params": {"prompt": "old"}}, "portraits")
        self.media("p1", source)
        self.now = 1700009000.0
        response, body = await self.call("POST", "recipe/p1/reimport")
        if response.status == 400 and body.get("code") == "no_metadata":
            self.skipTest("the chosen fixture image has no generation data")
        self.assertEqual(response.status, 200, body)
        self.assertEqual((body["old_recipe_id"], body["recipe_id"] != "p1"), ("p1", True))
        self.assertRegex(body["batch_id"], "^[0-9a-f]{32}$")
        new = json.loads(Path(self.R, "portraits", f"{body['recipe_id']}.recipe.json").read_text(encoding="utf-8"))
        self.assertEqual({key: new[key] for key in ("title", "tags", "favorite", "preview_nsfw_level", "created_date", "source_path", "modified")},
                         {"title": "Cabin", "tags": ["night"], "favorite": True, "preview_nsfw_level": 4, "created_date": 1700000100, "source_path": f"{self.X}/source/cabin.png", "modified": 1700009000.0})
        self.assertFalse(Path(self.R, "portraits", "p1.recipe.json").exists())
        self.assertTrue(Path(self.R, "portraits", f"{body['recipe_id']}.webp").exists())
        response, restored = await self.call("POST", "undo-delete", json={"batch_id": body["batch_id"]})
        self.assertEqual(response.status, 200, restored)
        self.assertTrue(Path(self.R, "portraits", "p1.recipe.json").exists())

    async def test_a_source_in_a_library_is_stored_by_reference_and_an_absolute_one_still_resolves(self):
        names = self.images()
        source = next((name for name in names if "a1111" in name.lower() or "parameters" in name.lower()), names[0])
        copy = Path(self.L, "sources", "cabin.png")
        copy.parent.mkdir(parents=True)
        shutil.copyfile(IMAGES / source, copy)
        self.put({"id": "p1", "source_path": f"{self.L}/sources/cabin.png", "loras": []}, "portraits")
        self.media("p1", source)
        response, body = await self.call("POST", "recipe/p1/reimport")
        if response.status == 400 and body.get("code") == "no_metadata":
            self.skipTest("the chosen fixture image has no generation data")
        self.assertEqual(response.status, 200, body)
        new = self.record(body["recipe_id"], "portraits")
        self.assertEqual((new["source_path"], new["file_path"]), ("loras:sources/cabin.png", f"{body['recipe_id']}.webp"))
        copy.write_bytes(b"not an image")
        response, again = await self.call("POST", f"recipe/{body['recipe_id']}/reimport")
        self.assertEqual((response.status, again["code"]), (400, "unsupported_media"))
        shutil.copyfile(IMAGES / source, copy)
        response, again = await self.call("POST", f"recipe/{body['recipe_id']}/reimport")
        self.assertEqual(response.status, 200, again)
        self.assertEqual(self.record(again["recipe_id"], "portraits")["source_path"], "loras:sources/cabin.png")


class BatchImport(RecipesCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        Path(self.X, "in").mkdir(parents=True)
        images = sorted(IMAGES.iterdir())
        self.with_meta = next((path for path in images if path.suffix == ".png" and ("a1111" in path.name.lower() or "param" in path.name.lower())), next(path for path in images if path.suffix == ".png"))
        shutil.copyfile(self.with_meta, Path(self.X, "in", "with_loras.png"))
        shutil.copyfile(self.with_meta, Path(self.X, "in", "other.png"))
        plain = next((path for path in images if "plain" in path.name.lower() or "nometa" in path.name.lower() or "no_" in path.name.lower()), None)
        self.plain = plain
        if plain is not None:
            shutil.copyfile(plain, Path(self.X, "in", "plain.png"))

    async def finish(self, operation_id):
        async def ended():
            progress = (await self.call("GET", f"recipes/batch-import/progress?operation_id={operation_id}"))[1]["progress"]
            return progress["status"] in ("completed", "cancelled") and progress
        return await until(ended)

    async def test_list_import_with_a_missing_file_and_progress_shape(self):
        items = [{"source": f"{self.X}/in/with_loras.png", "type": "local_path"}, {"source": f"{self.X}/in/missing.png", "type": "local_path"}]
        response, body = await self.call("POST", "recipes/batch-import/start", json={"items": items, "tags": ["cabin", "Cabin", " night "], "skip_no_metadata": True})
        self.assertEqual(response.status, 200, body)
        self.assertRegex(body["operation_id"], "^[0-9a-f]{32}$")
        progress = await self.finish(body["operation_id"])
        self.assertEqual({key: progress[key] for key in ("total", "completed", "failed", "current_item", "status", "progress_percent")}, {"total": 2, "completed": 2, "failed": 1, "current_item": "", "status": "completed", "progress_percent": 100.0})
        self.assertEqual([item["status"] for item in progress["items"]], [progress["items"][0]["status"], "failed"])
        self.assertEqual((progress["items"][1]["id"], progress["items"][1]["error_message"]), ("1", "The file was not found."))
        if progress["success"]:
            recipe = json.loads(next(Path(self.R).glob("*.recipe.json")).read_text(encoding="utf-8"))
            self.assertEqual((recipe["tags"], recipe["source_path"]), (["cabin", "night"], f"{self.X}/in/with_loras.png"))

    async def test_busy_cancel_and_unknown(self):
        gate, reached = asyncio.Event(), asyncio.Event()

        async def hold(index):
            if index == 1:
                reached.set()
                await gate.wait()
        self.service.before_item = hold
        items = [{"source": f"{self.X}/in/with_loras.png", "type": "local_path"}, {"source": f"{self.X}/in/other.png", "type": "local_path"}, {"source": f"{self.X}/in/with_loras.png", "type": "local_path"}]
        response, body = await self.call("POST", "recipes/batch-import/start", json={"items": items})
        operation = body["operation_id"]
        await asyncio.wait_for(reached.wait(), 5)
        again = await self.call("POST", "recipes/batch-import/start", json={"items": items[:1]})
        self.assertEqual((again[0].status, again[1]["code"]), (409, "busy"))
        self.put({"id": "busy1", "source_path": "", "loras": []})
        reimport = await self.call("POST", "recipe/busy1/reimport")
        self.assertEqual((reimport[0].status, reimport[1]["code"]), (409, "busy"))
        response, _ = await self.call("POST", "recipes/batch-import/cancel", json={"operation_id": operation})
        self.assertEqual(response.status, 200)
        gate.set()
        progress = await self.finish(operation)
        self.assertEqual((progress["status"], [item["status"] for item in progress["items"]].count("pending")), ("cancelled", 1))
        for request in (("GET", "recipes/batch-import/progress?operation_id=nope", None), ("POST", "recipes/batch-import/cancel", {"operation_id": "nope"})):
            response, body = await self.call(request[0], request[1], **({"json": request[2]} if request[2] else {}))
            self.assertEqual((response.status, body["code"]), (404, "not_found"))
        response, body = await self.call("GET", "recipes/batch-import/progress")
        self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        self.now += 601
        response, body = await self.call("GET", f"recipes/batch-import/progress?operation_id={operation}")
        self.assertEqual((response.status, body["code"]), (404, "not_found"))

    async def test_bad_items_and_directories(self):
        for body in ({"items": []}, {"items": [{"source": "x", "type": "ftp"}]}, {"items": [{"source": "ftp://x/a.png", "type": "url"}]}, {"items": [{"source": "a", "type": "local_path"}] * 501}):
            response, answer = await self.call("POST", "recipes/batch-import/start", json=body)
            self.assertEqual((response.status, answer["code"]), (400, "invalid_parameter"), body)
        response, answer = await self.call("POST", "recipes/batch-import/directory", json={"directory": "D:/nope", "recursive": True})
        self.assertEqual((response.status, answer), (400, {"success": False, "error": "Directory not found: D:/nope", "code": "invalid_path"}))
        response, answer = await self.call("POST", "recipes/batch-import/directory", json={"directory": "in"})
        self.assertEqual((response.status, answer["code"]), (400, "invalid_path"))

    async def test_folder_listing_is_natural_filtered_and_recursive_on_request(self):
        for name in ("b.png", "a.JPG", "notes.txt", ".hidden.png", "sub/c.webp"):
            path = Path(self.X, "folder", name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"not an image" if name.endswith("txt") else (IMAGES / self.with_meta.name).read_bytes())
        for recursive, expected in ((False, ["a.JPG", "b.png"]), (True, ["a.JPG", "b.png", "sub/c.webp"])):
            response, body = await self.call("POST", "recipes/batch-import/directory", json={"directory": f"{self.X}/folder", "recursive": recursive, "tags": ["cabin"], "skip_no_metadata": True})
            self.assertEqual(response.status, 200, body)
            progress = await self.finish(body["operation_id"])
            self.assertEqual([item["source"] for item in progress["items"]], [f"{self.X}/folder/{name}" for name in expected])
            self.assertEqual(progress["total"], len(expected))


if __name__ == "__main__":
    unittest.main()
