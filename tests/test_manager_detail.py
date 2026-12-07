"""Reading detail, editing metadata, bulk edits, hashing, trained words and the widget routes."""
import asyncio
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from detail_support import DetailCase, build_library, detail, expand, matches, snapshot
from wait_support import until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

READ = detail("read_cases.json")
SAVE = detail("save_metadata_cases.json")
BULK = detail("bulk_cases.json")
HASH = detail("hash_cases.json")
WORDS = detail("trained_words_cases.json")
WIDGET = detail("widget_routes.json")


class ReadTests(DetailCase):
    add_files = READ["add_files"]

    def civitai_of(self, relative):
        return self.read_json(relative)["civitai"]

    async def run_cases(self, cases):
        for case in cases:
            query = "&".join(f"{key}={quote(str(expand(value, self.root)), safe='')}" for key, value in case["query"].items())
            response, body = await self.get(f"/api/lm/{case['route']}?{query}")
            self.assertEqual(response.status, case.get("status", 200), case)
            if "code" in case:
                self.assertEqual(body["code"], case["code"], case)
            else:
                expected = json.loads(json.dumps(case["answer"]).replace('"{CIVITAI:alpha.metadata.json}"', json.dumps(self.civitai_of("alpha.metadata.json"))))
                self.assertEqual(body, {key: expected[key] for key in expected}, case)

    async def test_metadata(self):
        await self.run_cases(READ["metadata"])

    async def test_description(self):
        await self.run_cases(READ["description"])

    async def test_civitai_url(self):
        await self.run_cases(READ["civitai_url"])

    async def test_reads_write_nothing(self):
        before = snapshot(self.lib)
        await self.run_cases(READ["metadata"] + READ["description"])
        self.assertEqual(snapshot(self.lib), before)


class SaveTests(DetailCase):
    add_files = SAVE["add_files"]

    async def test_ok_cases(self):
        for case in SAVE["ok"]:
            with self.subTest(case["name"]):
                await self.restore()
                response, body = await self.post("/api/lm/loras/save-metadata", expand(case["body"], self.root))
                self.assertEqual((response.status, body), (200, case["answer"]), body)
                self.assert_sidecar(case)

    async def restore(self):
        """Back to the fixture state: rewrite every sidecar of the fixture and rescan."""
        for entry in [*self.spec["files"], *self.add_files]:
            if "json" in entry:
                (self.lib / entry["path"]).write_text(json.dumps(entry["json"], ensure_ascii=False), encoding="utf-8")
        for path in (self.lib / "styles" / "9lives.metadata.json",):
            path.unlink(missing_ok=True)
        await self.get("/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle("loras")

    async def test_gguf_reset_detects_the_level(self):
        case = SAVE["gguf_case"]
        unet = self.tmp / "unet"
        unet.mkdir()
        (unet / "model-q4_k_m.gguf").write_bytes(bytes(10))
        mapping = {"loras": [str(self.lib)], "diffusion_models": [str(unet)]}
        await self.start(lambda name: mapping.get(name, []))
        await self.get("/api/lm/checkpoints/scan")
        body = {**case["body"], "file_path": case["body"]["file_path"].replace("{U}", str(unet).replace("\\", "/"))}
        response, answer = await self.post("/api/lm/checkpoints/save-metadata", body)
        self.assertEqual((response.status, answer), (200, case["answer"]))
        self.assertEqual(json.loads((unet / case["sidecar"]).read_text(encoding="utf-8")), case["equals"])

    async def test_errors_change_nothing(self):
        for case in SAVE["errors"]:
            with self.subTest(case["name"]):
                (self.lib / "Beta10.safetensors").write_bytes(bytes(3000))
                (self.lib / "Beta10.metadata.json").write_text("{}", encoding="utf-8")
                await self.get("/api/lm/loras/scan")
                await self.prepare(case.get("before", ""))
                before = snapshot(self.lib)
                if "raw_body" in case:
                    response, body = await self.call("POST", "/api/lm/loras/save-metadata", data=case["raw_body"], headers={"X-LM-Client": "lm-ui", "Content-Type": "application/json"})
                else:
                    response, body = await self.post("/api/lm/loras/save-metadata", expand(case["body"], self.root))
                self.assertEqual((response.status, body["code"]), (case["status"], case["code"]), (case, body))
                self.assertEqual(snapshot(self.lib), before)

    async def prepare(self, before: str):
        if before.startswith("delete "):
            (self.lib / "Beta10.safetensors").unlink()
        elif before.startswith("write the text"):
            (self.lib / "Beta10.metadata.json").write_text(before.split("`")[1], encoding="utf-8")

    async def test_serialisation_bytes(self):
        case = SAVE["serialisation"]
        (self.lib / "alpha.metadata.json").write_text(json.dumps(case["before"], ensure_ascii=False), encoding="utf-8")
        await self.get("/api/lm/loras/scan")
        await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", **case["body_fields"]})
        self.assertEqual((self.lib / "alpha.metadata.json").read_bytes(), case["file_text"].encode("utf-8"))

    async def test_list_and_scan_follow_a_save(self):
        await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "model_name": "Alpha Two", "favorite": False, "tags": ["Fresh"]})
        item = await self.item("alpha")
        self.assertEqual((item["model_name"], item["favorite"], item["tags"]), ("Alpha Two", False, ["fresh"]))
        self.assertEqual((await self.get("/api/lm/loras/list?tag_include=fresh"))[1]["total"], 1)
        _, scan = await self.get("/api/lm/loras/scan")
        self.assertEqual((scan["added"], scan["removed"], scan["updated"]), (0, 0, 0))

    async def test_a_noop_save_keeps_the_modification_time(self):
        body = {"file_path": f"{self.root}/alpha.safetensors", "notes": "same"}
        await self.post("/api/lm/loras/save-metadata", body)
        stat = (self.lib / "alpha.metadata.json").stat()
        await asyncio.sleep(0.05)
        await self.post("/api/lm/loras/save-metadata", body)
        self.assertEqual((self.lib / "alpha.metadata.json").stat().st_mtime_ns, stat.st_mtime_ns)

    async def test_failed_rename_leaves_the_old_sidecar_and_no_temp_file(self):
        before = (self.lib / "alpha.metadata.json").read_bytes()
        with patch("manager.core.sidecar.os.replace", side_effect=OSError("denied")):
            response, body = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": "x"})
        self.assertEqual((response.status, body["code"]), (500, "storage_error"))
        self.assertEqual((self.lib / "alpha.metadata.json").read_bytes(), before)
        self.assertEqual([path.name for path in self.lib.glob(".*.tmp")], [])

    async def test_readers_never_see_a_partial_file_during_many_saves(self):
        stop, bad = threading.Event(), []

        def read():
            while not stop.is_set():
                try:
                    json.loads((self.lib / "alpha.metadata.json").read_text(encoding="utf-8"))
                except (FileNotFoundError, PermissionError):  # Windows refuses a read for an instant while os.replace swaps the file
                    continue
                except ValueError as error:
                    bad.append(error)
        thread = threading.Thread(target=read)
        thread.start()
        try:
            for number in range(60):
                await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": f"n{number}"})
        finally:
            stop.set()
            thread.join()
        self.assertEqual(bad, [])

    async def test_fifty_parallel_saves_of_different_keys_all_survive(self):
        path = f"{self.root}/alpha.safetensors"
        bodies = [{"file_path": path, "notes": "n"}, {"file_path": path, "favorite": False}, {"file_path": path, "base_model": "Pony"}, {"file_path": path, "skip_metadata_refresh": True}]
        results = await asyncio.gather(*[self.post("/api/lm/loras/save-metadata", bodies[number % 4]) for number in range(50)])
        self.assertTrue(all(response.status == 200 for response, _ in results))
        data = self.read_json("alpha.metadata.json")
        self.assertEqual((data["notes"], data["favorite"], data["base_model"], data["skip_metadata_refresh"]), ("n", False, "Pony", True))

    async def test_unreadable_and_empty_sidecars(self):
        (self.lib / "beta2.metadata.json").write_text("{broken", encoding="utf-8")
        response, body = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/beta2.safetensors", "notes": "x"})
        self.assertEqual((response.status, body["code"]), (409, "sidecar_unreadable"))
        self.assertEqual((self.lib / "beta2.metadata.json").read_text(encoding="utf-8"), "{broken")
        (self.lib / "beta2.metadata.json").write_bytes(b"")
        response, _ = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/beta2.safetensors", "notes": "x"})
        self.assertEqual(response.status, 200)
        self.assertEqual(self.read_json("beta2.metadata.json"), {"notes": "x"})

    async def test_a_model_without_a_sidecar_gets_one_with_only_the_saved_key(self):
        await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/styles/9lives.pt", "favorite": True})
        self.assertEqual(self.read_json("styles/9lives.metadata.json"), {"favorite": True})
        self.assertIs((await self.item("9lives"))["favorite"], True)

    async def test_trigger_words_create_civitai_without_marking_it_from_civitai(self):
        await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/styles/9lives.pt", "civitai": {"trainedWords": ["x"]}})
        item = await self.item("9lives")
        self.assertEqual((item["from_civitai"], item["civitai"]["trainedWords"]), (False, ["x"]))

    async def test_a_stored_centralized_mode_without_a_marker_writes_next_to_the_model(self):
        settings = self.tmp / "user" / "moobox" / "settings.json"
        await self.service.close()
        await self.client.close()
        settings.write_text(json.dumps({"sidecar_storage_mode": "centralized", "sidecar_storage_path": str(self.tmp / "central")}), encoding="utf-8")
        # The folder exists without the marker; a folder that cannot be reached keeps the mode instead (sidecars tests).
        (self.tmp / "central").mkdir()
        await self.start()
        shown = (await self.get("/api/lm/settings"))[1]["settings"]
        self.assertEqual((shown["sidecar_storage_mode"], shown["sidecar_storage_path"]), ("centralized", str(self.tmp / "central")))
        response, answer = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": "x"})
        self.assertEqual((response.status, answer["success"]), (200, True))
        self.assertEqual(json.loads((self.lib / "alpha.metadata.json").read_text(encoding="utf-8"))["notes"], "x")
        self.assertEqual(list((self.tmp / "central").iterdir()), [])


class GuardTests(DetailCase):
    async def test_cross_site_posts_are_blocked_and_same_origin_runs(self):
        body = {"file_path": f"{self.root}/alpha.safetensors", "notes": "x"}
        before = snapshot(self.lib)
        for route, payload in (("save-metadata", body), ("bulk-save-metadata", {"file_paths": [body["file_path"]], "updates": {"favorite": False}}), ("calculate-hash", body)):
            response, answer = await self.call("POST", f"/api/lm/loras/{route}", json=payload, headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
            self.assertEqual((response.status, answer["code"]), (403, "csrf_blocked"), route)
        for route in ("open-file-location", "models/open-sidecar-location"):
            response, answer = await self.call("POST", f"/api/lm/{route}", json={"file_path": body["file_path"]}, headers={"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(response.status, 403, route)
        self.assertEqual(snapshot(self.lib), before)
        response, _ = await self.post("/api/lm/loras/save-metadata", body, headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(response.status, 200)

    async def test_no_get_alias_of_a_post_route(self):
        for route in ("save-metadata", "bulk-save-metadata", "calculate-hash", "replace-preview", "set-preview-from-url"):
            self.assertEqual((await self.client.get(f"/api/lm/loras/{route}")).status, 405, route)


class BulkTests(DetailCase):
    async def test_ok_cases(self):
        for case in BULK["ok"]:
            with self.subTest(case["name"]):
                for entry in self.spec["files"]:
                    if "json" in entry:
                        (self.lib / entry["path"]).write_text(json.dumps(entry["json"], ensure_ascii=False), encoding="utf-8")
                (self.lib / "Beta10.safetensors").write_bytes(bytes(3000))
                (self.lib / "styles" / "9lives.metadata.json").unlink(missing_ok=True)
                await self.get("/api/lm/loras/scan?full_rebuild=true")
                await self.wait_idle("loras")
                if case.get("before"):
                    (self.lib / "Beta10.safetensors").unlink()
                before = {name: (self.lib / name).stat().st_mtime_ns for name in case.get("unwritten", [])}
                response, body = await self.post("/api/lm/loras/bulk-save-metadata", expand(case["body"], self.root))
                self.assertEqual((response.status, body), (200, {**expand(case["answer"], self.root)}), body)
                for sidecar, keys in case.get("sidecars", {}).items():
                    data = self.read_json(sidecar)
                    for key, value in keys.items():
                        self.assertEqual(data[key], value, (case["name"], sidecar, key))
                for name, stamp in before.items():
                    self.assertEqual((self.lib / name).stat().st_mtime_ns, stamp)

    async def test_dry_run_writes_nothing(self):
        for case in BULK["dry_run"]:
            before = snapshot(self.lib)
            response, body = await self.post("/api/lm/loras/bulk-save-metadata", expand(case["body"], self.root))
            self.assertEqual((response.status, body), (200, expand(case["answer"], self.root)))
            self.assertEqual(snapshot(self.lib), before)

    async def test_errors(self):
        for case in BULK["errors"]:
            with self.subTest(case["name"]):
                body = json.loads(json.dumps(case["body"]).replace('"{PATHS:2001}"', json.dumps([f"{self.root}/n{n}.safetensors" for n in range(2001)])).replace('"{PATHS:2000}"', json.dumps([f"{self.root}/n{n}.safetensors" for n in range(2000)])))
                before = snapshot(self.lib)
                response, answer = await self.post("/api/lm/loras/bulk-save-metadata", expand(body, self.root))
                self.assertEqual(response.status, case["status"], case)
                if case["status"] == 400:
                    self.assertEqual(answer["code"], case["code"])
                else:
                    self.assertEqual((answer["updated"], answer["failed"]), (0, 2000))
                self.assertEqual(snapshot(self.lib), before)

    async def test_cancel_stops_between_two_models(self):
        paths = []
        for number in range(200):
            (self.lib / f"bulk{number:03d}.safetensors").write_bytes(bytes(10))
            paths.append(f"{self.root}/bulk{number:03d}.safetensors")
        await self.get("/api/lm/loras/scan")
        task = asyncio.create_task(self.post("/api/lm/loras/bulk-save-metadata", {"file_paths": paths, "updates": {"favorite": True}}))
        await until(lambda: (self.lib / "bulk000.metadata.json").exists())
        await self.post("/api/lm/loras/cancel-task", {})
        _, body = await task
        self.assertTrue(body["cancelled"])
        handled = body["updated"] + body["failed"]
        self.assertTrue(0 < handled < 200, handled)
        written = [number for number in range(200) if (self.lib / f"bulk{number:03d}.metadata.json").exists()]
        self.assertEqual(written, list(range(handled)))


class HashTests(DetailCase):
    async def calc(self, relative):
        return await self.post("/api/lm/loras/calculate-hash", {"file_path": f"{self.root}/{relative}"})

    def count_opens(self):
        opened = []
        original = self.app_service.open_file
        self.app_service.open_file = lambda path: (opened.append(path), original(path))[1]
        return opened

    @property
    def app_service(self):
        from manager.devserver import CONTEXT
        return self.app[CONTEXT].detail

    async def test_hash_of_a_model_without_one(self):
        case = HASH["ok"][0]
        before = (await self.get(f"/api/lm/loras/hash-progress?file_path={self.root}/beta2.safetensors"))[1]
        self.assertEqual(before, case["progress_before"])
        response, body = await self.calc("beta2.safetensors")
        self.assertEqual((response.status, body), (200, case["answer"]))
        self.assert_sidecar(case)
        _, after = await self.get(f"/api/lm/loras/hash-progress?file_path={self.root}/beta2.safetensors")
        self.assertEqual(after, case["progress_after"])
        self.assertEqual((await self.item("beta2"))["sha256"], case["answer"]["sha256"])
        self.assertEqual((await self.get("/api/lm/loras/list?health=no_hash&search=beta2"))[1]["total"], 0)
        _, scan = await self.get("/api/lm/loras/scan")
        self.assertEqual(scan["updated"], 0)
        self.app_service.clock = lambda clock=self.app_service.clock: clock() + 61
        self.assertEqual((await self.get(f"/api/lm/loras/hash-progress?file_path={self.root}/beta2.safetensors"))[1]["status"], "idle")

    async def test_a_model_without_a_sidecar_gets_three_keys(self):
        case = HASH["ok"][1]
        await self.calc("styles/9lives.pt")
        self.assertEqual(self.read_json(case["sidecar"]), case["equals"])

    async def test_a_fitting_hash_is_answered_without_reading(self):
        opened = self.count_opens()
        response, body = await self.calc("alpha.safetensors")
        self.assertEqual((response.status, body), (200, HASH["ok"][2]["answer"]))
        self.assertEqual(opened, [])

    async def test_two_requests_share_one_read(self):
        opened = self.count_opens()
        results = await asyncio.gather(self.calc("styles/anime/漢字.safetensors"), self.calc("styles/anime/漢字.safetensors"))
        self.assertEqual([body for _, body in results], [HASH["ok"][3]["answer"]] * 2)
        self.assertEqual(len(opened), 1)

    async def test_the_hash_table_survives_a_lost_sidecar(self):
        await self.calc("beta2.safetensors")
        (self.lib / "beta2.metadata.json").unlink()
        await self.get("/api/lm/loras/scan")
        self.assertTrue((await self.item("beta2"))["sha256"])
        opened = self.count_opens()
        await self.calc("beta2.safetensors")
        self.assertEqual(opened, [])
        self.assertEqual(self.read_json("beta2.metadata.json"), {"sha256": HASH["zero_file_hashes"]["2000"], "hash_status": "completed", "size": 2000})

    async def test_errors(self):
        response, body = await self.calc("nope.safetensors")
        self.assertEqual((response.status, body["code"]), (404, "not_found"))
        response, body = await self.post("/api/lm/loras/calculate-hash", {})
        self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        response, body = await self.get(f"/api/lm/loras/hash-progress?file_path={self.root}/nope.safetensors")
        self.assertEqual((response.status, body["code"]), (404, "not_found"))
        (self.lib / "beta2.metadata.json").write_text("{broken", encoding="utf-8")
        opened = self.count_opens()
        response, body = await self.calc("beta2.safetensors")
        self.assertEqual((response.status, body["code"]), (409, "sidecar_unreadable"))
        self.assertEqual(opened, [])

    async def test_a_deleted_file_is_missing(self):
        (self.lib / "beta2.safetensors").unlink()
        response, body = await self.calc("beta2.safetensors")
        self.assertEqual((response.status, body["code"]), (409, "file_missing"))

    async def test_a_file_that_changes_while_read_is_refused(self):
        original = self.app_service.open_file

        class Growing:
            def __init__(self, path):
                self.file, self.path, self.grown = open(path, "rb"), path, False

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.file.close()

            def read(self, size):
                block = self.file.read(size)
                if not self.grown:
                    self.grown = True
                    with open(self.path, "ab") as handle:
                        handle.write(b"x")
                return block
        self.app_service.open_file = Growing
        before = (self.lib / "beta2.metadata.json").read_bytes()
        response, body = await self.calc("beta2.safetensors")
        self.assertEqual((response.status, body["code"]), (409, "file_changed"))
        self.assertEqual((await self.get(f"/api/lm/loras/hash-progress?file_path={self.root}/beta2.safetensors"))[1]["status"], "failed")
        self.assertEqual((self.lib / "beta2.metadata.json").read_bytes(), before)
        self.app_service.open_file = original

    async def test_a_big_file_hashes_without_blocking_the_loop(self):
        big = self.lib / "big.safetensors"
        with open(big, "wb") as file:
            file.truncate(300 * 1024 * 1024)
        await self.get("/api/lm/loras/scan")
        late, stop = [], asyncio.Event()

        async def beat():
            last = asyncio.get_running_loop().time()
            while not stop.is_set():
                await asyncio.sleep(0.01)
                now = asyncio.get_running_loop().time()
                late.append(now - last - 0.01)
                last = now
        task = asyncio.create_task(beat())
        start = asyncio.get_running_loop().time()
        job = asyncio.create_task(self.calc("big.safetensors"))

        async def progress():
            body = (await self.get(f"/api/lm/loras/hash-progress?file_path={self.root}/big.safetensors"))[1]
            return body["status"] in ("calculating", "completed")
        await until(progress)
        response, _ = await job
        spent = asyncio.get_running_loop().time() - start
        stop.set()
        await task
        self.assertEqual(response.status, 200)
        # A hash on the loop would stall it for about the whole hash; a busy machine only adds short stalls.
        self.assertLess(max(late), max(0.1, spent / 2), spent)


class TrainedWordTests(DetailCase):
    async def asyncSetUp(self):
        self.add_files = []
        for case in WORDS["ok"]:
            self.add_files.append({"path": case["file"], "size": 0})
        await super().asyncSetUp()
        for case in WORDS["ok"]:
            self.write_case(case)
        for case in WORDS["errors"]:
            if case.get("raw"):
                (self.lib / case["file"]).write_bytes(bytes.fromhex(case["raw"]))
        await self.get("/api/lm/loras/scan")

    def write_case(self, case):
        if "header" in case:
            header = case["header"]
        else:
            metadata = {}
            for key, value in case["metadata"].items():
                metadata[key.removesuffix("_json")] = json.dumps(value, ensure_ascii=False) if key.endswith("_json") else value
            header = {"__metadata__": metadata}
        raw = json.dumps(header, ensure_ascii=False).encode("utf-8")
        (self.lib / case["file"]).write_bytes(len(raw).to_bytes(8, "little") + raw)

    async def test_ok(self):
        for case in WORDS["ok"]:
            response, body = await self.get(f"/api/lm/trained-words?file_path={quote(self.root + '/' + case['file'], safe='')}")
            self.assertEqual((response.status, body), (200, case["answer"]), case["file"])

    async def test_errors(self):
        for case in WORDS["errors"]:
            if case.get("file") == "tw_two_folders.safetensors":
                (self.lib / case["file"]).unlink()
            query = f"?file_path={quote(self.root + '/' + case['file'], safe='')}" if "file" in case else ""
            response, body = await self.get(f"/api/lm/trained-words{query}")
            self.assertEqual((response.status, body["code"]), (case["status"], case["code"]), case)
            if "error" in case:
                self.assertEqual(body["error"], case["error"])

    async def test_only_the_header_is_read(self):
        case = WORDS["ok"][1]
        raw = (self.lib / case["file"]).read_bytes()
        (self.lib / case["file"]).write_bytes(raw)
        _, body = await self.get(f"/api/lm/trained-words?file_path={quote(self.root + '/' + case['file'], safe='')}")
        self.assertEqual(body["trained_words"], case["answer"]["trained_words"])


class WidgetRouteTests(DetailCase):
    add_files = WIDGET["add_files"]

    async def ask(self, route, name, prefix="/lm"):
        return await self.get(f"{prefix}/loras/{route}?name={quote(name, safe='')}")

    async def test_name_resolution(self):
        for case in WIDGET["resolution"]:
            if "name" not in case:
                response, _ = await self.get("/lm/loras/details")
                self.assertEqual(response.status, 400)
                continue
            response, body = await self.ask("details", case["name"])
            self.assertEqual(response.status, case.get("status", 200), case)
            if "file_path" in case:
                self.assertEqual(body["metadata"]["file_path"], expand(case["file_path"], self.root), case)
            else:
                self.assertEqual(body["code"], case["code"])

    def assert_answer(self, expected, body):
        expected = expand(expected, self.root)
        text = json.dumps(expected)
        self.assertIsNone(matches(json.loads(text.replace('"{V}"', "0")), body) if "{V}" not in text else None)

    async def test_details(self):
        for case in WIDGET["details"]:
            _, body = await self.ask("details", case["name"])
            expected = case.get("answer") or case["answer_contains"]
            for key, value in expected["metadata"].items():
                if isinstance(value, str) and "{V}" in value:
                    prefix, suffix = expand(value, self.root).split("{V}")
                    self.assertTrue(body["metadata"][key].startswith(prefix) and body["metadata"][key].endswith(suffix), (key, body["metadata"][key]))
                else:
                    self.assertEqual(body["metadata"][key], expand(value, self.root), (case["name"], key))
            if "answer" in case:
                self.assertEqual(set(body["metadata"]), set(case["answer"]["metadata"]))

    async def test_trigger_words_notes_and_constants(self):
        for case in WIDGET["get_trigger_words"]:
            response, body = await self.ask("get-trigger-words", case["name"])
            self.assertEqual(response.status, case.get("status", 200))
            if "answer" in case:
                self.assertEqual(body, case["answer"])
        for case in WIDGET["get_notes"]:
            response, body = await self.ask("get-notes", case["name"])
            self.assertEqual(response.status, case.get("status", 200))
            if "answer" in case:
                self.assertEqual(body, case["answer"])
        for case in WIDGET["block_weight_schema"]:
            query = f"?name={case['name']}" if "name" in case else ""
            self.assertEqual((await self.get(f"/api/lm/loras/block-weight-schema{query}"))[1], case["answer"])
        self.assertEqual((await self.get("/lm/loras/active-filters"))[1], {"success": True, "filters": {}})


if __name__ == "__main__":
    unittest.main()
