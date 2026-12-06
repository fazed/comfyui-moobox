"""Downloading example images: X7, the optimize rewrite, the URL rules, the library-wide job with its controls, pacing and the hook after a download."""
import asyncio
import json
import os
import unittest
from pathlib import Path

from download_support import DIGESTS, DownloadCase
from examples_support import IMAGE_HOST, ExamplesCase, fixture
from manager.core.example_downloads import request_url
from manager.core.version import VERSION
from test_manager_examples import Case
from wait_support import until

CASES = fixture("endpoint_cases.json")
JOB = fixture("job_sequence.json")
A64 = "a" * 64


def dynamic(base, group, name, runner, **attributes):
    async def test_case(self):
        await runner(self)
    cls = type(f"{group}_{name}", (base,), {"test_case": test_case, "__module__": __name__, **attributes})
    globals()[cls.__name__] = cls


class Downloads(Case):
    async def until(self, check):
        await until(check)

    async def status(self):
        return (await self.call("GET", "/api/lm/example-images-status?compact=1"))[1]

    async def wait_end(self):
        await self.until(lambda: self._ended())

    async def _ended(self):
        return not (await self.status())["is_downloading"]

    def leftovers(self):
        return [path for path in self.tree_files() if os.path.basename(path).startswith(".") and path.endswith(".tmp")]


# ---------------------------------------------------------------------------- X7

async def force_case(self, item):
    if item["name"] == "root_gone":
        os.rename(self.X, self.X + "_away")
    if "settings" in item:
        await self.call("POST", "/api/lm/settings", json=item["settings"])
    self.fake.queue(*item.get("provider", []))
    before = self.snapshot(item.get("unchanged", []))
    await self.run_case({key: value for key, value in item.items() if key not in ("then",)})
    self.assertEqual(self.fake.items, [], "every queued exchange was requested")
    if item["name"] == "retry_then_success":
        self.assertEqual([seconds for seconds in self.clock.slept if seconds >= 1], [1, 2])
    self.assertEqual(self.leftovers(), [])
    if "then" in item:
        then = item["then"]
        self.fake.queue(*then.get("provider", []))
        requests = len(self.fake.sent)
        response, body = await self.send(then["request"])
        self.assertEqual(response.status, then["status"])
        self.check(then["body"], body)
        self.assertEqual(response.headers.get("Retry-After"), then["headers"]["Retry-After"])
        self.assertEqual(len(self.fake.sent), requests, "nothing was tried inside the cooldown")


for item in CASES["force_download"]:
    dynamic(Downloads, "Force", item["name"], lambda self, item=item: force_case(self, item))


class ForceMore(Downloads):
    async def test_a_webp_answer_to_a_jpeg_url_is_stored_as_webp(self):
        self.fake.queue("alpha_1_optimized")
        await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": [A64], "optimize": True})
        self.assertTrue(Path(self.X, A64, "image_1.webp").exists())
        self.assertFalse(Path(self.X, A64, "image_1.jpeg").exists())

    async def test_content_type_is_not_consulted(self):
        self.fake.queue("alpha_1_optimized_mislabelled")
        await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": [A64], "optimize": True})
        self.assertTrue(Path(self.X, A64, "image_1.jpeg").exists())

    async def test_existing_files_stay_byte_identical(self):
        before = Path(self.X, A64, "image_0.jpeg").read_bytes()
        self.fake.queue("alpha_1_original")
        await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": [A64], "optimize": False})
        self.assertEqual(Path(self.X, A64, "image_0.jpeg").read_bytes(), before)

    async def test_headers_carry_no_credentials_and_the_proxy_is_passed(self):
        await self.call("POST", "/api/lm/settings", json={"civitai_api_key": "secret-key-123", "proxy_enabled": True, "proxy_host": "proxy.test", "proxy_port": "3128"})
        self.fake.queue("alpha_1_original")
        await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": [A64], "optimize": False})
        sent = self.fake.sent[0]
        self.assertEqual(sent["headers"]["User-Agent"], f"MooBox-LM/{VERSION}")
        self.assertTrue(all(key.lower() not in ("authorization", "cookie") for key in sent["headers"]))
        self.assertNotIn("secret-key-123", sent["url"])
        self.assertEqual(sent["proxy"], "http://proxy.test:3128")

    async def test_urls_the_rules_refuse_cause_no_request(self):
        path = Path(self.L, "styles", "beta.metadata.json")
        for case in IMAGE_HOST["refused_urls"]["cases"]:
            data = json.loads(path.read_text(encoding="utf-8"))
            data["civitai"]["images"] = [{"url": case["url"], "nsfwLevel": 1, "type": "image"}]
            path.write_text(json.dumps(data), encoding="utf-8")
            connection = self.db()
            connection.execute("DELETE FROM example_failures")
            connection.commit()
            connection.close()
            response, body = await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": ["b" * 64], "optimize": False})
            self.assertEqual(response.status, 200, case)
            expected = [] if not case["url"] else ["Beta LoCon (bbbbbbbb): image 0: URL refused"]
            self.assertEqual(body["result"]["errors"], expected, case)
        self.assertEqual(self.fake.sent, [])

    async def test_no_folder_for_a_model_with_nothing_saved(self):
        self.fake.queue("mature_0_optimized_404")
        await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": ["e" * 64], "optimize": True})
        self.assertEqual(self.leftovers(), [])
        self.assertFalse(Path(self.X, "e" * 64).exists())

    async def test_permanent_failure_is_recorded_and_cleared_when_it_saves(self):
        self.fake.queue("alpha_1_404")
        await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": [A64], "optimize": False})
        connection = self.db()
        self.assertEqual(connection.execute("SELECT idx, reason FROM example_failures").fetchall(), [(1, "HTTP 404")])
        connection.close()
        self.fake.queue("alpha_1_original")
        await self.call("POST", "/api/lm/force-download-example-images", json={"model_hashes": [A64], "optimize": False})
        connection = self.db()
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM example_failures").fetchone()[0], 0)
        connection.close()


class Optimize(unittest.TestCase):
    def test_rewrite_rows(self):
        for case in IMAGE_HOST["optimize_cases"]["cases"]:
            expected = case["entry"]["url"] if case["request_url"] == "same" else case["request_url"]
            self.assertEqual(request_url(case["entry"], case["optimize"]), expected, case["name"])


# ---------------------------------------------------------------------------- the job

class Job(Downloads):
    async def start(self, body=None, **expect):
        response, answer = await self.call("POST", "/api/lm/download-example-images", json={"optimize": True} if body is None else body)
        return response, answer

    async def first_run(self):
        self.fake.queue(*JOB["first_run"]["provider"])
        response, answer = await self.start(JOB["first_run"]["start"]["request"]["json"])
        self.assertEqual(response.status, 200)
        self.check(JOB["first_run"]["start"]["body"], answer)
        await self.wait_end()
        return answer

    async def test_first_run(self):
        await self.first_run()
        spec = JOB["first_run"]
        body = await self.status()
        self.check(spec["wait_end"]["body"], body)
        self.assertGreaterEqual(body["status"]["elapsed_seconds"], 3)
        self.check_after({"files_after": spec["files_after"]})
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(self.fake.items, [])
        gaps = [later - earlier for earlier, later in zip(self.fake.starts, self.fake.starts[1:])]
        self.assertTrue(all(gap >= 0.2 for gap in gaps), gaps)
        self.assertLessEqual(self.fake.peak, 2)

    async def test_second_run_asks_only_for_the_transient_failure(self):
        await self.first_run()
        spec = JOB["second_run"]
        self.fake.queue(*spec["provider"])
        response, _ = await self.start(spec["start"]["request"]["json"])
        self.assertEqual(response.status, 200)
        await self.wait_end()
        self.check(spec["wait_end"]["body"], await self.status())
        self.check_after({"files_after": spec["files_after"]})
        self.assertEqual(self.fake.items, [])

    async def test_force_asks_again_after_a_permanent_failure(self):
        await self.first_run()
        spec = JOB["force_after_permanent_failure"]
        self.fake.queue(*spec["provider"])
        response, body = await self.send(spec["request"])
        self.check(spec["body"], body)

    async def test_idle_status_and_no_restart_resume(self):
        response, body = await self.call("GET", "/api/lm/example-images-status?compact=1")
        self.check(JOB["idle_status"]["body"], body, exact=True)
        await self.first_run()
        from manager.devserver import make_app
        from aiohttp.test_utils import TestClient, TestServer
        app = make_app(self.T + "_user", folders=lambda name: {"loras": [self.L], "checkpoints": [self.C], "diffusion_models": [self.D], "embeddings": [self.E]}.get(name, []), transport=self.fake)
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            answer = await (await client.get("/api/lm/example-images-status")).json()
            self.assertEqual((answer["is_downloading"], answer["status"]["status"]), (False, "idle"))
        finally:
            await client.close()

    async def test_selection(self):
        for case in JOB["selection"]["cases"]:
            if case.get("with") or case.get("settings"):
                continue
            await self.stop_if_running()
            self.fake.items.clear()
            response, body = await self.call("POST", "/api/lm/download-example-images", json=case["json"])
            if "status" in case and case["status"] != 200:
                self.assertEqual((response.status, body["code"]), (case["status"], case["code"]), case)
                continue
            self.assertEqual(response.status, 200, case)
            self.assertEqual(body["status"]["total"], case["total"], case)
            if case["total"] == 0:
                self.assertEqual((body["is_downloading"], body["status"]["status"]), (False, "completed"))

    async def stop_if_running(self):
        if (await self.status())["is_downloading"]:
            await self.call("POST", "/api/lm/stop-example-images", json={})
            await self.wait_end()

    async def test_show_only_sfw_selection(self):
        await self.call("POST", "/api/lm/settings", json={"show_only_sfw": True})
        response, body = await self.call("POST", "/api/lm/download-example-images", json={"model_types": ["lora"]})
        self.assertEqual(body["status"]["total"], 2)
        await self.call("POST", "/api/lm/stop-example-images", json={})

    async def test_controls(self):
        steps = JOB["controls"]["steps"]
        self.fake.queue(("alpha_1_optimized", "G1"), ("mature_0_optimized_404", "G2"))
        for step in steps[:3]:
            response, body = await self.call("POST", "/api/lm/" + step["do"].split("/api/lm/")[1], json={})
            self.assertEqual(response.status, step["status"])
            self.check(step["body"], body)
        response, body = await self.call("POST", "/api/lm/download-example-images", json={"optimize": True})
        self.check(steps[3]["body"], body)
        response, body = await self.call("POST", "/api/lm/download-example-images", json={"optimize": True})
        self.assertEqual((response.status, body["code"], body["error_code"]), (409, "busy", "busy"))
        await self.until(lambda: self._current("Alpha Style (aaaaaaaa)"))
        await self.until(lambda: self._requests(1))  # pausing before the request is sent would hold the download back
        self.check(steps[5]["body"], await self.status())
        response, body = await self.call("POST", "/api/lm/pause-example-images", json={})
        self.check(steps[6]["body"], body)
        self.fake.gate("G1").set()
        await self.clock.sleep(60)
        await self.until(lambda: self._exists(f"{A64}/image_1.webp"))
        self.assertEqual(len(self.fake.sent), 1)
        await self.until(lambda: self._completed(1))
        self.check(steps[8]["body"], await self.status())
        response, body = await self.call("POST", "/api/lm/pause-example-images", json={})
        self.assertEqual((response.status, body["status"]["status"]), (200, "paused"))
        await asyncio.sleep(0.05)
        self.assertEqual(len(self.fake.sent), 1, "no request starts while paused")
        response, body = await self.call("POST", "/api/lm/resume-example-images", json={})
        self.check(steps[10]["body"], body)
        await self.until(lambda: self._requests(2))
        self.assertEqual((await self.status())["status"]["current_model"], "Mature Mix (eeeeeeee)")
        response, body = await self.call("POST", "/api/lm/stop-example-images", json={})
        self.check(steps[12]["body"], body)
        await self.clock.sleep(1)
        await self.until(self._ended)
        self.assertEqual(self.leftovers(), [])
        self.assertFalse(Path(self.X, "e" * 64).exists())
        self.assertTrue(Path(self.X, A64, "image_1.webp").exists())
        self.check(steps[14]["body"], await self.status())
        for action in ("stop", "resume"):
            response, body = await self.call("POST", f"/api/lm/{action}-example-images", json={})
            self.assertEqual((response.status, body["code"]), (400, "not_running"))

    async def _current(self, name):
        return (await self.status())["status"]["current_model"] == name

    async def _exists(self, relative):
        return Path(self.X, relative).exists()

    async def _completed(self, count):
        return (await self.status())["status"]["completed"] == count

    async def _requests(self, count):
        return len(self.fake.sent) >= count and (await self.status())["status"]["current_model"] != ""

    async def test_rate_limited_job_waits_and_repeats(self):
        await self.call("POST", "/api/lm/settings", json={"show_only_sfw": True})
        seen = []
        requester = self.context.sync.requester
        original = requester.sleep

        async def sleep(seconds):
            seen.append((self.context.example_downloads.job.last_error, self.context.example_downloads.job.status))
            await original(seconds)
        requester.sleep = sleep
        self.fake.queue("alpha_1_429", "alpha_1_original", "beta_0_original")
        await self.call("POST", "/api/lm/download-example-images", json={"optimize": False, "model_types": ["lora"]})
        await self.wait_end()
        body = (await self.status())["status"]
        self.assertEqual((body["status"], body["failed_count"], body["last_error"]), ("completed", 0, ""))
        self.assertIn(("Rate limited by the image host; waiting 7 s.", "running"), seen)
        self.assertGreaterEqual(self.fake.starts[1] - self.fake.starts[0], 7)

    async def test_five_429_in_a_row_end_the_job(self):
        await self.call("POST", "/api/lm/settings", json={"show_only_sfw": True})
        self.fake.queue(*["alpha_1_429"] * 5)
        await self.call("POST", "/api/lm/download-example-images", json={"optimize": False, "model_types": ["lora"]})
        await self.wait_end()
        body = await self.status()
        self.assertEqual((body["is_downloading"], body["status"]["status"], body["status"]["completed"]), (False, "error", 0))
        self.assertEqual(self.fake.items, [])

    async def test_three_network_errors_in_a_row_end_the_job(self):
        urls = {"alpha": "https://image.civitai.com/tok/22222222-2222-4222-8222-222222222222/original=true/102.jpeg", "mature": "https://image.civitai.com/tok/66666666-6666-4666-8666-666666666666/original=true/106.jpeg",
                "beta": "https://image.civitai.com/tok/44444444-4444-4444-8444-444444444444/original=true/104.jpeg"}
        for name, url in urls.items():
            IMAGE_HOST["exchanges"][f"{name}_down"] = {"request": {"method": "GET", "url": url}, "error": "connection"}
            self.addCleanup(IMAGE_HOST["exchanges"].pop, f"{name}_down", None)
        self.fake.queue(*[f"{name}_down" for name in urls for _ in range(3)])
        await self.call("POST", "/api/lm/download-example-images", json={"optimize": False, "model_types": ["lora"]})
        await self.wait_end()
        body = (await self.status())["status"]
        self.assertEqual((body["status"], body["last_error"]), ("error", "The image host cannot be reached."))

    async def test_the_root_gone_ends_the_job_as_an_error(self):
        self.fake.queue(("alpha_1_original", "G"))
        await self.call("POST", "/api/lm/download-example-images", json={"optimize": False, "model_types": ["lora"]})
        os.rename(self.X, self.X + "_away")
        self.fake.gate("G").set()
        await self.wait_end()
        self.assertEqual((await self.status())["status"]["status"], "error")

    async def test_cleanup_is_busy_while_the_job_runs(self):
        self.fake.queue(("alpha_1_optimized", "G1"))
        await self.call("POST", "/api/lm/download-example-images", json={"optimize": True})
        response, body = await self.call("POST", "/api/lm/cleanup-example-image-folders", json={})
        self.assertEqual((response.status, body["code"]), (409, "busy"))
        await self.call("POST", "/api/lm/stop-example-images", json={})
        await self.wait_end()


class Duplicate(Downloads):
    optional = ("duplicate",)

    async def test_two_files_one_hash_are_one_model(self):
        response, body = await self.call("POST", "/api/lm/download-example-images", json={"model_types": ["lora"]})
        self.assertEqual(body["status"]["total"], 3)
        await self.call("POST", "/api/lm/stop-example-images", json={})


# ---------------------------------------------------------------------------- the hook after a download

class Hook(Downloads):
    async def test_the_hook_fetches_the_images_of_a_new_file(self):
        await self.call("POST", "/api/lm/settings", json={"auto_download_example_images": True, "optimize_example_images": False})
        self.fake.queue("alpha_1_original")
        await self.context.example_downloads.auto(A64)
        self.assertTrue(Path(self.X, A64, "image_1.jpeg").exists())

    async def test_nothing_happens_with_the_setting_off_or_without_a_root(self):
        await self.context.example_downloads.auto(A64)
        await self.call("POST", "/api/lm/settings", json={"auto_download_example_images": True, "example_images_path": ""})
        await self.context.example_downloads.auto(A64)
        self.assertEqual(self.fake.sent, [])

    async def test_a_failure_is_swallowed(self):
        await self.call("POST", "/api/lm/settings", json={"auto_download_example_images": True})
        await self.context.example_downloads.auto(A64)


class FinishStep(DownloadCase):
    async def test_a_completed_download_calls_the_hook_with_the_hash(self):
        seen = []
        self.dl.after_download = seen.append
        await self.add(model_version_id=7002, model_name="A")
        await self.run_worker()
        self.final(await self.history(), "completed")
        self.assertEqual(seen, [DIGESTS["file_a"]])


class LooseFake(unittest.IsolatedAsyncioTestCase):
    async def test_the_dev_server_fake_answers_an_image_host_with_a_jpeg(self):
        from manager.fakes import FakeTransport
        stream = await FakeTransport({}, loose=True).stream("GET", "https://image.civitai.com/tok/x/original=true/1.jpeg", {}, None)
        data = b"".join([block async for block in stream.chunks])
        self.assertEqual((stream.status, data[:3]), (200, bytes([255, 216, 255])))


if __name__ == "__main__":
    unittest.main()
