"""Library scan and list: the golden fixtures replayed against the dev server app."""
import asyncio
import hashlib
import os
import shutil
import unittest
from pathlib import Path
from urllib.parse import quote, urlencode

from library_support import LibraryTestCase, build_library, expand, fixture, matches
from wait_support import until


def query_string(query: dict) -> str:
    pairs = []
    for key, value in query.items():
        pairs += [(key, item) for item in value] if isinstance(value, list) else [(key, value)]
    return urlencode(pairs)


class StateSequenceTests(LibraryTestCase):
    sequences = fixture("scan_state_sequence.json")

    async def run_steps(self, steps, actions=None):
        for step in steps:
            if "request" in step and "id" not in step:
                await self.check(step)
            elif "action" in step and actions and step["step"] in actions:
                await actions[step["step"]]()

    async def test_first_scan_sequence(self):
        steps = self.sequences["first_scan"]
        before = [step for step in steps if step["step"] <= 7]
        await self.run_steps(before)
        self.assertFalse((self.tmp / "user" / "moobox" / "settings.json").exists())
        self.hold()
        await self.run_steps([step for step in steps if 9 <= step["step"] <= 14])
        self.release()
        await self.wait_idle()
        await self.run_steps([step for step in steps if step["step"] >= 16])

    async def test_first_scan_start_validation_stores_nothing(self):
        for body in ({"sidecar_storage_mode": "bogus"}, {"sidecar_storage_mode": "centralized", "sidecar_storage_path": "relative/x"}, {"defer": "yes"}):
            response, answer = await self.call("POST", "/api/lm/first-scan/start", json=body)
            self.assertEqual((response.status, answer["success"], answer["code"]), (400, False, "invalid_parameter"), body)
        response, answer = await self.call("POST", "/api/lm/first-scan/start", data="{not json")
        self.assertEqual((response.status, answer["code"]), (400, "invalid_parameter"))
        settings = (await self.get("/api/lm/settings"))[1]["settings"]
        self.assertEqual((settings["sidecar_storage_mode"], settings["sidecar_storage_path"]), ("alongside", ""))
        self.assertEqual((await self.get("/api/lm/init-status"))[1]["status"], "awaiting_first_scan")

    async def test_first_scan_stores_the_sidecar_choice(self):
        await self.call("POST", "/api/lm/first-scan/start", json={"sidecar_storage_mode": "centralized", "sidecar_storage_path": str(self.tmp / "central"), "defer": True})
        settings = (await self.get("/api/lm/settings"))[1]["settings"]
        self.assertEqual(settings["sidecar_storage_mode"], "centralized")

    async def test_quick_scan_sequence(self):
        await self.first_scan()
        steps = self.sequences["quick_scan"]
        await self.check(steps[1])
        (self.lib / "new.safetensors").write_bytes(b"12345")
        (self.lib / "styles" / "9lives.pt").unlink()
        sidecar = self.lib / "alpha.metadata.json"
        data = __import__("json").loads(sidecar.read_text(encoding="utf-8"))
        data["favorite"] = False
        sidecar.write_text(__import__("json").dumps(data), encoding="utf-8")
        await self.check(steps[3])
        await self.check(steps[4])
        await self.check(steps[5])
        (self.lib / "styles" / "anime" / "extra.safetensors").write_bytes(b"12345")
        (self.lib / "rootfile.safetensors").write_bytes(b"12345")
        await self.check(steps[7])
        self.assertEqual((await self.get("/api/lm/loras/list?search=rootfile"))[1]["total"], 0)
        await self.check(steps[8])
        self.assertEqual((await self.get("/api/lm/loras/list?search=rootfile"))[1]["total"], 1)
        for step in steps[9:]:
            await self.check(step)
        calls = (await self.get("/api/lm/loras/scan", headers={"X-LM-Client": "lm-ui", "Sec-Fetch-Site": "same-origin"}))[0]
        self.assertEqual(calls.status, 200)

    async def test_scan_roots_accept_backslashes_and_a_trailing_slash(self):
        await self.first_scan()
        for form in (self.root + "/", self.root.replace("/", "\\")) if os.name == "nt" else (self.root + "/",):
            response, body = await self.get("/api/lm/loras/scan", params={"roots": form})
            self.assertEqual((response.status, body["status"]), (200, "success"), form)

    async def test_blocked_scan_starts_nothing(self):
        await self.first_scan()
        calls, recording = [], []
        original = self.service.scan  # the startup scan, two seconds after the start, also calls it: count only what the request starts
        self.service.scan = lambda *args, **kwargs: (calls.append(1) if recording else None, original(*args, **kwargs))[1]
        recording.append(1)
        response, body = await self.get("/api/lm/loras/scan", headers={"Sec-Fetch-Site": "cross-site"})
        recording.clear()
        self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"))
        self.assertEqual(calls, [])

    async def test_joined_scan(self):
        await self.first_scan()
        steps = self.sequences["joined_scan"]
        self.hold()
        first = asyncio.create_task(self.get("/api/lm/loras/scan"))
        await until(lambda: self.service._jobs.get("loras"))
        second = asyncio.create_task(self.get("/api/lm/loras/scan"))
        # Joining leaves no trace before the scan ends; the held scan keeps waiting, so a longer pause only costs time.
        await asyncio.sleep(0.5)
        await self.check(steps[3])
        await self.check(steps[4])
        self.release()
        (_, a), (_, b) = await first, await second
        self.assertIsNone(matches(steps[6]["response_subset"], a))
        self.assertNotIn("joined", a)
        self.assertIsNone(matches(steps[7]["response_subset"], b))
        self.assertEqual({key: a[key] for key in ("added", "removed", "updated")}, {key: b[key] for key in ("added", "removed", "updated")})

    async def test_cancel(self):
        await self.first_scan()
        steps = self.sequences["cancel"]
        await self.check(steps[0])
        self.hold()
        scan = asyncio.create_task(self.get("/api/lm/loras/scan"))
        await until(lambda: self.service._jobs.get("loras"))
        await self.check(steps[3])
        self.release()
        _, body = await scan
        self.assertEqual((body["status"], bool(body["message"])), ("cancelled", True))
        await self.check(steps[6])

    async def test_full_rebuild_keeps_the_list(self):
        await self.first_scan()
        before = (await self.get("/api/lm/loras/list?page=1&page_size=60"))[1]
        await self.check(self.sequences["full_rebuild"][0])
        self.assertEqual((await self.get("/api/lm/loras/list?page=1&page_size=60"))[1], before)

    async def test_deferred_path(self):
        steps = self.sequences["deferred"]
        for step in steps[1:6]:
            await self.check(step)
        await self.wait_idle("loras")
        for step in steps[7:]:
            await self.check(step)

    async def test_first_scan_failure(self):
        steps = self.sequences["first_scan_failure"]

        async def boom(*args, **kwargs):
            raise RuntimeError("test failure")
        self.service.scan = boom
        await self.check(steps[1])
        await until(lambda: self.service.first_task and self.service.first_task.done())
        for step in steps[2:]:
            await self.check(step)

    async def test_fresh_database_answers(self):
        await self.check(self.sequences["first_scan"][0])
        for case in fixture("list_empty_library.json")["cases"]:
            if case["state"] == "fresh database, nothing scanned":
                await self.check(case)
        info = fixture("first_run_info.json")["awaiting_for_fixture_library"]
        await self.check(info)


class ListTests(LibraryTestCase):
    cases = fixture("list_cases.json")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.first_scan()

    async def list(self, query, page_size=50):
        query = {**query}
        query.setdefault("page_size", page_size)
        return await self.get(f"/api/lm/loras/list?{query_string(query)}")

    async def run_case(self, case):
        for key, value in case.get("settings", {}).items():
            await self.call("POST", "/api/lm/settings", json={key: value})
        try:
            response, body = await self.list(case["query"])
            self.assertEqual(response.status, 200, case)
            names = [item["file_name"] for item in body["items"]]
            self.assertEqual(names, case["file_names"], case["query"])
            self.assertEqual(body["total"], case.get("total", len(names)), case["query"])
            if "sections" in case:
                if case["sections"] is None:
                    self.assertNotIn("sections", body)
                else:
                    self.assertEqual(body["sections"], case["sections"], case["query"])
        finally:
            for key in case.get("settings", {}):
                await self.call("POST", "/api/lm/settings", json={key: {"model_name_display": "model_name", "show_only_sfw": False}[key]})

    async def test_sorting_sections_folder_search_filters(self):
        for group in ("sorting", "sections", "folder", "search", "filters"):
            for case in self.cases[group]:
                await self.run_case(case)

    async def test_the_paging_fixture(self):
        pages = fixture("list_paging.json")["pages"]
        for case in pages:
            response, body = await self.get(case["request"].split(" ", 1)[1])
            self.assertEqual(response.status, case["status"])
            if "response" in case:
                self.assertIsNone(matches(expand(case["response"], self.root), body, exact=True), body)
                continue
            summary = case["response_summary"]
            self.assertEqual([item["file_name"] for item in body["items"]], summary["file_names"])
            for key in ("total", "page", "page_size", "total_pages"):
                self.assertEqual(body[key], summary[key])
            items = {item["file_name"]: item for item in body["items"]}
            for check, expected in expand(case.get("checks", {}), self.root).items():
                name, field = check.split(".", 1)
                self.assertEqual(items[name][field], expected, check)
        keys = set(pages[0]["response"]["items"][0])
        _, everything = await self.list({})
        for item in everything["items"]:
            self.assertEqual(set(item), keys, item["file_name"])

    async def test_errors(self):
        for case in self.cases["errors"]:
            response, body = await self.list(case["query"])
            self.assertEqual((response.status, body["code"], body["success"]), (case["status"], case["code"], False), case["query"])
            self.assertTrue(body["error"])

    async def test_random_order_properties(self):
        _, one = await self.list({"sort_by": "random"})
        names = [item["file_name"] for item in one["items"]]
        self.assertEqual(sorted(names), sorted(["9lives", "alpha", "beta2", "Beta10", "ink", "漢字"]))
        self.assertEqual([item["file_name"] for item in (await self.list({"sort_by": "random"}))[1]["items"]], names)
        paged = []
        for page in (1, 2, 3):
            paged += [item["file_name"] for item in (await self.list({"sort_by": "random", "page": page}, 2))[1]["items"]]
        self.assertEqual(paged, names)
        expected = sorted(one["items"], key=lambda item: hashlib.sha256(f"random\0{item['file_path']}".encode()).hexdigest())
        self.assertEqual([item["file_name"] for item in expected], names)
        _, seeded = await self.list({"sort_by": "random", "seed": "a"})
        again = (await self.list({"sort_by": "random", "seed": "a"}))[1]
        self.assertEqual(seeded["items"], again["items"])

    async def test_page_size_is_capped_and_pages_past_the_end_are_empty(self):
        _, body = await self.list({"page_size": 5000})
        self.assertEqual(body["page_size"], 500)
        _, body = await self.list({"page": 9}, 2)
        self.assertEqual((body["items"], body["total"], body["total_pages"]), ([], 6, 3))

    async def test_discovery_and_the_sidecar_cases(self):
        _, body = await self.list({})
        self.assertEqual({item["file_name"] for item in body["items"]}, {name for name in self.spec["listed"] if not name.startswith("_")})
        _, hidden = await self.list({"search": "hidden"})
        self.assertEqual(hidden["total"], 0)

    async def test_scans_write_nothing_below_the_root(self):
        def snapshot():
            return sorted((str(path.relative_to(self.lib)), path.stat().st_size, path.stat().st_mtime_ns) for path in self.lib.rglob("*"))
        before = snapshot()
        await self.get("/api/lm/loras/scan?full_rebuild=true")
        await self.get("/api/lm/loras/scan")
        self.assertEqual(snapshot(), before)

    async def test_bad_sidecars_leave_the_model_listed_with_defaults(self):
        (self.lib / "alpha.metadata.json").write_text("{broken", encoding="utf-8")
        (self.lib / "Beta10.metadata.json").write_text("", encoding="utf-8")
        (self.lib / "styles" / "ink.metadata.json").write_text('{"tags": [1, 2], "favorite": "yes", "model_name": 5, "x_custom": 1}', encoding="utf-8")
        await self.get("/api/lm/loras/scan")
        _, body = await self.list({})
        by_name = {item["file_name"]: item for item in body["items"]}
        self.assertEqual((by_name["alpha"]["model_name"], by_name["alpha"]["base_model"], by_name["alpha"]["sha256"]), ("alpha", "", ""))
        self.assertEqual(by_name["Beta10"]["model_name"], "Beta10")
        self.assertEqual((by_name["ink"]["tags"], by_name["ink"]["favorite"], by_name["ink"]["model_name"]), ([], False, "ink"))

    async def test_preview_priority_and_change(self):
        _, body = await self.list({"search": "beta2"})
        self.assertIn("beta2.preview.png", body["items"][0]["preview_url"].replace("%2F", "/").replace("%2E", "."))
        preview = self.lib / "beta2.preview.png"
        os.utime(preview, (1800000000, 1800000000))
        await self.get("/api/lm/loras/scan")
        _, body = await self.list({"search": "beta2"})
        self.assertTrue(body["items"][0]["preview_url"].endswith("&v=1800000000"))

    async def test_change_detection(self):
        await self.get("/api/lm/loras/scan")
        (self.lib / "styles" / "ink.metadata.json").touch()
        os.utime(self.lib / "styles" / "ink.metadata.json", (1800000100, 1800000100))
        _, body = await self.get("/api/lm/loras/scan")
        self.assertEqual((body["added"], body["removed"], body["updated"]), (0, 0, 1))
        _, body = await self.get("/api/lm/loras/scan")
        self.assertEqual((body["added"], body["removed"], body["updated"]), (0, 0, 0))

    async def test_scoped_scan_removes_rows_of_a_vanished_folder(self):
        shutil.rmtree(self.lib / "styles" / "anime")
        _, body = await self.get("/api/lm/loras/scan?folder=styles%2Fanime")
        self.assertEqual((body["added"], body["removed"]), (0, 1))
        self.assertEqual((await self.list({}))[1]["total"], 5)

    async def test_unreachable_root_keeps_rows_and_marks_them(self):
        moved = self.tmp / "away"
        self.lib.rename(moved)
        _, body = await self.get("/api/lm/loras/scan")
        self.assertEqual((body["skipped_roots"], body["scanned_roots"]), ([self.root], []))
        _, listing = await self.list({})
        self.assertEqual((listing["total"], {item.get("available") for item in listing["items"]}), (6, {False}))
        moved.rename(self.lib)
        await self.get("/api/lm/loras/scan")
        self.assertNotIn("available", (await self.list({}))[1]["items"][0])

    async def test_rebuild_from_disk(self):
        before = (await self.list({}))[1]
        db = self.tmp / "user" / "moobox" / "manager.db"
        await self.service.close()
        for suffix in ("", "-wal", "-shm"):
            for attempt in range(50):  # a worker thread may still hold the file for a moment on Windows
                try:
                    Path(str(db) + suffix).unlink(missing_ok=True)
                    break
                except PermissionError:
                    await asyncio.sleep(0.05)
            else:
                Path(str(db) + suffix).unlink(missing_ok=True)
        await self.start()
        self.assertEqual((await self.get("/api/lm/init-status?page=loras"))[1]["status"], "awaiting_first_scan")
        await self.first_scan()
        self.assertEqual((await self.list({}))[1], before)


class TreeAndRootTests(LibraryTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.first_scan()

    async def test_roots_trees_paths_and_previews(self):
        for case in fixture("trees_roots_paths.json")["cases"]:
            await self.check(case)

    async def test_preview_bytes(self):
        response = await self.client.get(f"/api/lm/previews?path={quote(self.root + '/alpha.webp', safe='')}&v=1")
        self.assertEqual((response.status, response.headers["Content-Type"], await response.read()), (200, "image/webp", bytes(10)))
        self.assertIn("immutable", response.headers["Cache-Control"])
        self.assertEqual((await self.client.get(f"/api/lm/previews?path={quote(self.root + '/alpha.webp', safe='')}")).headers["Cache-Control"], "no-cache")


class CheckpointAndOtherTests(LibraryTestCase):
    async def start(self, folders=None):
        self.ckpt = self.tmp / "ckpt"
        self.unet = self.tmp / "unet"
        self.vae = self.tmp / "vae"
        for folder, name in ((self.ckpt, "c.safetensors"), (self.unet, "u.safetensors"), (self.vae, "v.pt")):
            folder.mkdir(exist_ok=True)
            (folder / name).write_bytes(b"1234")
        mapping = {"loras": [str(self.lib)], "checkpoints": [str(self.ckpt)], "diffusion_models": [str(self.unet), str(self.ckpt)], "vae": [str(self.vae)]}
        await super().start(lambda name: mapping.get(name, []))

    async def test_checkpoint_roots_and_sub_types(self):
        _, all_roots = await self.get("/api/lm/checkpoints/roots")
        _, ckpt = await self.get("/api/lm/checkpoints/checkpoints_roots")
        _, unet = await self.get("/api/lm/checkpoints/unet_roots")
        norm = lambda path: str(path).replace("\\", "/")
        self.assertEqual(ckpt["roots"], [norm(self.ckpt)])
        self.assertEqual(unet["roots"], [norm(self.unet)])
        self.assertEqual(all_roots["roots"], [norm(self.ckpt), norm(self.unet)])
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle("checkpoints")
        _, body = await self.get("/api/lm/checkpoints/list")
        self.assertEqual({item["file_name"]: item["sub_type"] for item in body["items"]}, {"c": "checkpoint", "u": "diffusion_model"})

    async def test_other_models_follow_the_setting(self):
        _, info = await self.get("/api/lm/first-run-info")
        self.assertNotIn("other", info)
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle()
        self.assertEqual((await self.get("/api/lm/init-status?page=other"))[1]["status"], "complete")
        await self.call("POST", "/api/lm/settings", json={"enable_other_models": True})
        self.assertEqual((await self.get("/api/lm/init-status?page=other"))[1]["status"], "awaiting_first_scan")
        _, by_sub = await self.get("/api/lm/other/roots_by_subtype")
        self.assertEqual(set(by_sub["roots_by_subtype"]), {"vae", "upscaler", "text_encoder"})
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle("other")
        _, body = await self.get("/api/lm/other/list")
        self.assertEqual([(item["file_name"], item["sub_type"]) for item in body["items"]], [("v", "vae")])
        self.assertEqual((await self.get("/api/lm/loras/list"))[1]["total"], 6)

    async def test_extra_folders_of_other_models_become_roots(self):
        norm = lambda path: str(path).replace("\\", "/")
        more_vae, nets = self.tmp / "more_vae", self.tmp / "nets"
        for folder in (more_vae, nets):
            folder.mkdir()
        (nets / "n.safetensors").write_bytes(b"1234")
        await self.call("POST", "/api/lm/settings", json={"enable_other_models": True, "enabled_other_sub_types": ["vae", "controlnet"],
                                                         "extra_folder_paths": {"vae": [str(more_vae), str(self.vae)], "controlnet": [str(nets)]}})
        _, by_sub = await self.get("/api/lm/other/roots_by_subtype")
        self.assertEqual(by_sub["roots_by_subtype"], {"vae": [norm(self.vae), norm(more_vae)], "controlnet": [norm(nets)]})
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle("other")
        _, body = await self.get("/api/lm/other/list")
        self.assertEqual(sorted((item["file_name"], item["sub_type"]) for item in body["items"]), [("n", "controlnet"), ("v", "vae")])


@unittest.skipUnless(hasattr(os, "symlink"), "no symlinks")
class SymlinkTests(LibraryTestCase):
    async def test_links_are_followed_and_loops_end(self):
        try:
            os.symlink(self.lib, self.lib / "styles" / "loop", target_is_directory=True)
            elsewhere = self.tmp / "elsewhere"
            elsewhere.mkdir()
            (elsewhere / "linked.safetensors").write_bytes(b"1234")
            os.symlink(elsewhere, self.lib / "viaLink", target_is_directory=True)
        except OSError:
            self.skipTest("cannot create links here")
        await self.first_scan()
        _, body = await self.get("/api/lm/loras/list?search=linked")
        self.assertEqual([item["folder"] for item in body["items"]], ["viaLink"])
        self.assertEqual((await self.get("/api/lm/loras/list"))[1]["total"], 7)
        _, found = await self.get("/api/lm/loras/resolve-folder?folder=viaLink")
        self.assertTrue(found["candidates"][0]["is_symlink"])


if __name__ == "__main__":
    unittest.main()
