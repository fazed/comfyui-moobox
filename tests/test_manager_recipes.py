"""Reading recipes (list, detail, tags, tree, for-lora, syntax), the scan and the edit, move and delete routes."""
import json
import unittest
from pathlib import Path

from library_support import fixture
from recipes_support import IDS, NAMES, TREE, RecipeCase, contains

LISTS = fixture("list_cases.json", "recipes")
EDITS = fixture("edit_cases.json", "recipes")


def case_test(runner, case):
    async def run(self):
        await runner(self, case)
    return run


class Listing(RecipeCase):
    async def test_items_and_detail(self):
        response, body = await self.get("recipes?page_size=50")
        by_name = {NAMES[item["id"]]: item for item in body["items"]}
        for name, expected in TREE["expected_items"].items():
            if name.startswith("_"):
                continue
            self.assertIsNone(contains(self.sub(expected), by_name[name], name), name)
        self.assertEqual(sorted(by_name), ["r1", "r2", "r3", "r4"])
        for item in by_name.values():
            for key in ("id", "title", "file_path", "file_url", "folder", "base_model", "tags", "favorite", "loras", "checkpoint", "gen_params", "source_path", "fingerprint", "has_workflow",
                        "preview_nsfw_level", "width", "height", "created_date", "modified"):
                self.assertIn(key, item)
        for hidden in TREE["never_listed"]:
            self.assertNotIn(hidden, [item["id"] for item in body["items"]])
        response, detail = await self.get(f"recipe/{IDS['r1']}")
        self.assertEqual(detail["recipe_json_path"], f"{self.R}/{IDS['r1']}.recipe.json")
        self.assertNotIn("x_custom", detail)

    async def test_other_routes(self):
        for case in LISTS["other"]:
            with self.subTest(case["url"]):
                if "settings" in case:
                    await self.call("POST", "/api/lm/settings", json=case["settings"])
                response, body = await self.get(self.sub(case["url"]))
                if "answer_exact" in case:
                    self.assertEqual(body, self.sub(case["answer_exact"]))
                elif "ids" in case:
                    self.assertEqual([NAMES[item["id"]] for item in body["recipes"]], case["ids"])
                if "settings" in case:
                    await self.call("POST", "/api/lm/settings", json={key: ("legacy" if key == "lora_syntax_format" else False) for key in case["settings"]})

    async def test_errors(self):
        for case in LISTS["errors"]:
            with self.subTest(case["url"]):
                response, body = await self.get(case["url"])
                self.assertEqual((response.status, body["code"]), (case["status"], case["code"]))
                if "answer" in case:
                    self.assertEqual(body["error"], case["answer"]["error"])

    async def test_recipe_media_is_served_by_the_previews_route(self):
        response, body = await self.get("recipes?page_size=50")
        item = next(item for item in body["items"] if item["id"] == IDS["r1"])
        picture = await self.client.get(item["file_url"], headers={"X-LM-Client": "lm-ui"})
        self.assertEqual((picture.status, picture.headers["Content-Type"]), (200, "image/webp"))
        self.assertEqual(await picture.read(), (Path(self.R) / f"{IDS['r1']}.webp").read_bytes())
        other = await self.client.get("/api/lm/previews?path=" + str(Path(self.R) / "portraits" / f"{IDS['r3']}.recipe.json"))
        self.assertEqual(other.status, 404)

    async def test_no_media_scan_never_writes(self):
        before = self.tree_snapshot()
        await self.get("recipes/scan")
        await self.get("recipes?page_size=50")
        self.assertEqual(before, self.tree_snapshot())

    async def test_library_change_shows_without_a_recipe_scan(self):
        await self.get("recipes")
        (Path(self.L) / "film_grain.safetensors").unlink()
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        ids, body = await self.ids("recipes?lora_availability=missing")
        self.assertEqual(ids, ["r1"])
        self.assertEqual([(e["file_name"], e["inLibrary"]) for e in body["items"][0]["loras"]], [("film_grain", False), ("ghost_v3", False)])


async def run_list(self, case):
    if "settings" in case:
        await self.call("POST", "/api/lm/settings", json=case["settings"])
    response, body = await self.get(case["url"])
    self.assertEqual(response.status, 200, body)
    self.assertEqual([NAMES[item["id"]] for item in body["items"]], case["ids"], case["name"])
    self.assertEqual(body["total"], case.get("total", len(case["ids"])), case["name"])
    if "answer" in case:
        self.assertIsNone(contains(case["answer"], body), case["name"])


for _index, _case in enumerate(LISTS["list"]):
    setattr(Listing, f"test_list_{_index:02d}", case_test(run_list, _case))


class SameName(RecipeCase):
    async def shown(self, kind="loras", **entry):
        path = Path(self.R) / "same-name.recipe.json"
        entry = {"strength": 1, **entry}
        path.write_text(json.dumps({"id": "same-name", "title": "x", "loras": [entry] if kind == "loras" else [], "checkpoint": entry if kind == "checkpoint" else None}), encoding="utf-8")
        await self.recipes.scan()
        response, body = await self.get("recipe/same-name")
        self.assertEqual(response.status, 200, body)
        found = body["loras"][0] if kind == "loras" else body["checkpoint"]
        return found["inLibrary"], found["possiblePath"]

    async def test_one_file_with_the_name_is_possible_and_never_in_library(self):
        path = f"{self.L}/film_grain.safetensors"
        for name in ("film_grain", "FILM_GRAIN.safetensors", "other\\folder\\film_grain.safetensors"):
            self.assertEqual(await self.shown(file_name=name), (False, path), name)
        self.assertEqual(await self.shown(file_name="no such file"), (False, None))
        self.assertEqual(await self.shown(file_name=""), (False, None))

    async def test_a_known_other_hash_or_version_is_not_possible(self):
        self.assertEqual(await self.shown(file_name="film_grain", hash="9" * 64), (False, None))
        self.assertEqual(await self.shown(file_name="film_grain", hash="9" * 10), (False, None))
        self.assertEqual(await self.shown(file_name="film_grain", modelVersionId=987654), (False, None))

    async def test_two_files_with_the_name_are_not_possible(self):
        (Path(self.L) / "twin").mkdir()
        (Path(self.L) / "twin" / "film_grain.safetensors").write_bytes(b"x")
        await self.call("GET", "/api/lm/loras/scan")
        await self.wait_idle()
        self.assertEqual(await self.shown(file_name="film_grain"), (False, None))

    async def test_a_checkpoint_by_its_file_name_or_name(self):
        row = await self.recipes.library.read(lambda c: c.execute("SELECT stem, file_path FROM models WHERE library = 'checkpoints' LIMIT 1").fetchone())
        for key in ("file_name", "name"):
            self.assertEqual(await self.shown("checkpoint", **{key: row["stem"]}), (False, row["file_path"]))


class ChangeRoot(RecipeCase):
    def files(self, root):
        return {str(path.relative_to(root)): path.read_bytes() for path in Path(root).rglob("*") if path.is_file()} if Path(root).exists() else {}

    async def change(self, path):
        return await self.call("POST", "/api/lm/settings", json={"recipes_path": str(path)})

    async def stored(self):
        return (await self.context.settings.get())["recipes_path"]

    async def test_every_recipe_moves_with_its_image_and_folder_and_back_again(self):
        names, before = await self.ids("recipes?page_size=50")
        old, new = self.files(self.R), self.tmp / "moved" / "recipes"
        response, body = await self.change(new)
        self.assertEqual(response.status, 200, body)
        moved = self.files(new)
        self.assertGreaterEqual(len(moved), len(names))
        self.assertEqual({**moved, **self.files(self.R)}, old)  # nothing lost or altered; what is not a recipe stays
        self.assertFalse(moved.keys() & self.files(self.R).keys())
        after_names, after = await self.ids("recipes?page_size=50")
        self.assertEqual(after_names, names)
        self.assertEqual([item["folder"] for item in after["items"]], [item["folder"] for item in before["items"]])
        self.assertTrue(all(item["file_path"].startswith(str(new).replace("\\", "/")) for item in after["items"] if item["file_path"]))
        response, body = await self.change("")
        self.assertEqual((response.status, self.files(self.R)), (200, old), body)

    async def test_refusals_change_nothing(self):
        other = self.tmp / "other"
        other.mkdir()
        (other / f"{IDS['r1']}.recipe.json").write_text("{}", encoding="utf-8")
        old = self.files(self.R)
        for path, status in ((other, 409), (f"{self.R}/inside", 400), (self.L, 400), ("relative/folder", 400)):
            response, body = await self.change(path)
            self.assertEqual(response.status, status, (path, body))
            self.assertEqual((self.files(self.R), await self.stored()), (old, ""), path)

    async def test_a_failure_halfway_or_while_saving_puts_everything_back(self):
        from unittest import mock
        from manager.core import fsops
        old, real, calls = self.files(self.R), fsops.move_file, []

        def failing(source, target):
            calls.append(source)
            if len(calls) == 3:
                raise OSError("disk full")
            real(source, target)
        with mock.patch.object(fsops, "move_file", failing):
            response, body = await self.change(self.tmp / "moved")
        self.assertEqual((response.status, body["code"]), (500, "io_error"))
        self.assertEqual((self.files(self.R), await self.stored()), (old, ""))
        with mock.patch.object(self.context.settings, "_write", side_effect=OSError("read only")):
            response, body = await self.change(self.tmp / "moved")
        self.assertEqual((response.status, body["code"]), (500, "storage_error"))
        self.assertEqual((self.files(self.R), await self.stored()), (old, ""))


class NoRoot(RecipeCase):
    roots = False

    async def test_every_read_answers_empty_and_nothing_is_created(self):
        for case in LISTS["no_root"]["cases"]:
            response, body = await self.get(case["url"], headers=case.get("headers"))
            self.assertEqual(response.status, 200)
            self.assertIsNone(contains(case["answer_exact" if "answer_exact" in case else "answer"], body) if "answer" in case else None)
            if "answer_exact" in case:
                self.assertEqual(body, case["answer_exact"], case["url"])
        self.assertEqual(list(self.tmp.iterdir()).count(self.tmp / "recipes"), 0)


class Editing(RecipeCase):
    def file(self, path):
        return Path(self.R) / self.sub(path)

    async def request(self, spec, ctx):
        body = json.loads(json.dumps(self.sub(spec.get("body"))).replace("<batch_id>", ctx.get("batch_id", ""))) if "body" in spec else None
        url = self.sub(spec["url"]).replace("<batch_id>", ctx.get("batch_id", ""))
        kwargs = {"json": body} if body is not None else {}
        return await self.call(spec["method"], f"/api/lm/{url}", headers=spec.get("headers"), no_client=spec.get("no_client_header", False), **kwargs)

    async def run_step(self, case, ctx):
        if "clock" in case:
            self.now = float(case["clock"])
        if "settings" in case:
            await self.call("POST", "/api/lm/settings", json=case["settings"])
        before = case.get("before") or {}
        if "write_text" in before:
            self.file(before["write_text"]["path"]).write_text(before["write_text"]["text"], encoding="utf-8")
            await self.get("recipes/scan")
        if "write_json" in before:
            self.file(before["write_json"]["path"]).write_text(json.dumps(before["write_json"]["json"]), encoding="utf-8")
        for name in before.get("delete", []):
            self.file(name).unlink()
        if "delete_and_scan_loras" in before:
            (Path(self.L) / before["delete_and_scan_loras"][0]).unlink()
            await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
            await self.wait_idle()
        snapshots = {name: self.file(name).read_bytes() for name in case.get("unchanged_bytes", [])}
        if case.get("same_bytes_as_before_delete"):
            snapshots.update({name: self.file(name).read_bytes() for name in case["same_bytes_as_before_delete"] if self.file(name).exists()})
        if "request" in case:
            response, body = await self.request(case["request"], ctx)
            self.assertEqual(response.status, case.get("status", 200), (case.get("name"), body))
            if "code" in case:
                self.assertEqual(body["code"], case["code"], case.get("name"))
            if "answer" in case:
                self.assertIsNone(contains(self.sub(case["answer"]), body), (case.get("name"), body))
            if "answer_exact" in case:
                self.assertEqual({k: v for k, v in body.items()}, self.sub(case["answer_exact"]) if "<" not in json.dumps(case["answer_exact"]) else body, case.get("name"))
            if isinstance(body, dict) and body.get("batch_id"):
                ctx["batch_id"] = body["batch_id"]
        for name in case.get("present", []):
            self.assertTrue(self.file(name.replace("<batch_id>", ctx.get("batch_id", ""))).exists(), (case.get("name"), name))
        for name in case.get("absent", []):
            self.assertFalse(self.file(name.replace("<batch_id>", ctx.get("batch_id", ""))).exists(), (case.get("name"), name))
        for name, content in snapshots.items():
            self.assertEqual(self.file(name).read_bytes(), content, (case.get("name"), name))
        if "file" in case:
            data = json.loads(self.file(case["file"]["path"]).read_text(encoding="utf-8"))
            self.assertIsNone(contains(self.sub(case["file"].get("contains", {})), data), (case.get("name"), data))
            for key in case["file"].get("lacks_keys", []):
                self.assertNotIn(key, data)
        if "manifest" in case:
            folder = Path(self.R) / "portraits" / ".lm-pending-delete" / ctx["batch_id"]
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual((manifest["kind"], manifest["library"], manifest["retention"], manifest["deleted_at"], manifest["expires_at"]), ("recipe", None, "undo", case["clock"], case["clock"] + 20))
            self.assertEqual(manifest["items"][0]["file_name"], IDS["r2"])
        if "then" in case:
            then = case["then"]
            response, body = await self.get(self.sub(then["url"]).replace("<batch_id>", ctx.get("batch_id", "")))
            if "ids" in then:
                self.assertEqual([NAMES.get(item["id"], item["id"]) for item in body["items"]], then["ids"], (case.get("name"), then["url"]))
            if "answer" in then:
                self.assertIsNone(contains(self.sub(then["answer"]), body), (case.get("name"), body))
        for sub in case.get("steps", []):
            await self.run_step(sub, ctx)

    async def run_group(self, group):
        ctx = {}
        for case in EDITS[group]:
            if case.get("unchanged_tree"):
                continue
            await self.run_step(case, ctx)
            if case.get("name", "").startswith("after the window"):
                self.build()  # the fixture's later steps expect r2 again; the expired purge removed it for good
                await self.get("recipes/scan")

    async def test_update(self):
        await self.run_group("update")

    async def test_opened(self):
        await self.run_group("opened")

    async def test_move(self):
        await self.run_group("move")

    async def test_delete(self):
        await self.run_group("delete")

    async def test_scan(self):
        await self.run_group("scan")

    async def test_two_updates_of_different_keys_both_survive(self):
        await self.get("recipes")
        import asyncio
        await asyncio.gather(self.call("PUT", f"/api/lm/recipe/{IDS['r1']}/update", json={"title": "A"}), self.call("PUT", f"/api/lm/recipe/{IDS['r1']}/update", json={"favorite": False}))
        data = json.loads((Path(self.R) / f"{IDS['r1']}.recipe.json").read_text(encoding="utf-8"))
        self.assertEqual((data["title"], data["favorite"]), ("A", False))

    async def test_delete_removes_nothing_of_the_library(self):
        before = sorted(p.name for p in Path(self.L).rglob("*") if "recipes" not in p.parts)
        await self.call("DELETE", f"/api/lm/recipe/{IDS['r1']}")
        self.assertEqual(before, sorted(p.name for p in Path(self.L).rglob("*") if "recipes" not in p.parts))

    async def test_recipes_folder_is_protected_for_folder_routes(self):
        for route, body in (("create-folder", {"folder_path": f"{self.R}/x"}), ("rename-folder", {"folder_path": f"{self.R}/portraits", "new_name": "p2"}), ("delete-folder", {"folder_path": f"{self.R}/portraits"})):
            response, answer = await self.call("POST", f"/api/lm/loras/{route}", json=body)
            self.assertEqual((response.status, answer.get("code")), (400, "protected"), route)


if __name__ == "__main__":
    unittest.main()
