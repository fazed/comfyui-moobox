"""Layer B: the real transport against two loopback listeners (api and files). Range, redirects, truncation, stalls and the access endings are proven on real HTTP."""
import asyncio
import hashlib
import json
import logging
import unittest
from pathlib import Path
from unittest import mock

from download_support import CONTENTS, DIGESTS, DownloadCase
from loopback_server import Gate, Server
from manager.core.provider import AiohttpTransport

MIB = 1048576
KEY = "test-key-123"


class Loopback(DownloadCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.server = Server()
        await self.server.start()
        self.addAsyncCleanup(self.server.stop)
        self.gate_transport = Gate(AiohttpTransport())
        self.sync.transport = self.gate_transport
        self.sync.civitai.base = f"{self.server.api}/api/v1"
        self.dl.base_url, self.dl.allow_loopback, self.dl.stall = self.server.api, True, 0.5
        await self.settings(civitai_api_key=KEY)
        self.dest = dict(model_root=self.L, relative_path="characters", use_default_paths="false")

    async def download(self, version=7002, api=(), files=(), **extra):
        self.server.api_steps.extend(api)
        self.server.file_steps.extend(files)
        await self.add(model_version_id=version, download_id="row", **{**self.dest, **extra})
        await self.run_worker(wait=30)
        return (await self.history())[0]

    def backoffs(self):
        return [seconds for seconds in self.clock.slept if seconds != 0.25]

    def files_of(self, row):
        return Path(row["file_path"]) if row["file_path"] else None

    def requests(self, listener=None):
        return [r for r in self.server.requests if (listener is None or r["listener"] == listener) and not r["path"].startswith("/api/v1")]

    def check_done(self, row, name="file_a"):
        self.assertEqual((row["status"], row["error_code"]), ("completed", None), row)
        self.assertEqual(hashlib.sha256(self.files_of(row).read_bytes()).hexdigest(), DIGESTS[name])
        self.assertFalse(list(Path(self.L).rglob("*.part")))

    async def test_plain_200_and_credentials(self):
        row = await self.download()
        self.check_done(row)
        self.assertEqual((row["bytes_downloaded"], row["total_bytes"]), (3145851, 3145851))
        api, files = self.requests("api"), self.requests("files")
        self.assertEqual(api[0]["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertNotIn("Range", api[0]["headers"])
        for request in files:
            self.assertNotIn("Authorization", request["headers"])
            self.assertNotIn("Cookie", request["headers"])
            self.assertTrue(request["headers"]["User-Agent"].startswith("MooBox-LM/"))
        self.assertTrue(api[0]["headers"]["User-Agent"].startswith("MooBox-LM/"))
        lookups = [r for r in self.server.requests if r["path"].startswith("/api/v1")]
        self.assertTrue(all(r["headers"].get("Authorization") == f"Bearer {KEY}" for r in lookups))
        self.assertTrue(all("image.civitai.com" in url for url in self.gate_transport.foreign))

    async def test_signed_url_never_leaks(self):
        with self.assertLogs(level="DEBUG") as logs:
            logging.getLogger().debug("probe")
            row = await self.download()
        text = json.dumps(await self.history()) + json.dumps(await self.get("/api/lm/download-progress/row")) + json.dumps(await self.queue()) + "".join(logs.output)
        self.assertNotIn("sig=", text)
        self.assertNotIn("/signed/", text)
        self.assertEqual(row["status"], "completed")

    async def test_redirect_chain(self):
        row = await self.download(api=[{"chain": True}])
        self.check_done(row)
        paths = [r["path"] for r in self.requests()]
        self.assertIn("/api/download/hop2", paths)
        hop = next(r for r in self.requests("api") if r["path"] == "/api/download/hop2")
        self.assertEqual(hop["headers"]["Authorization"], f"Bearer {KEY}")

    async def test_resume_206_sends_range_and_if_range_to_both_hops(self):
        row = await self.download(files=[{"cut": MIB}])
        self.check_done(row)
        api, files = self.requests("api"), self.requests("files")
        self.assertEqual(self.backoffs()[0], 2)
        for request in (api[1], files[1]):
            self.assertEqual((request["headers"]["Range"], request["headers"]["If-Range"]), (f"bytes={MIB}-", '"file_a-v1"'))
        self.assertNotIn("Authorization", files[1]["headers"])

    async def test_range_ignored_200_rewrites_from_zero(self):
        self.check_done(await self.download(files=[{"cut": MIB}, {"ignore_range": True}]))

    async def test_if_range_changed_restarts_with_the_new_content(self):
        provider = self.dl  # the record names file_a's hash; the new content must match the new hash
        self.fake.exchanges["GET /model-versions/7002"]["body"]["files"][0]["hashes"]["SHA256"] = DIGESTS["file_b"].upper()
        self.server_records_override(DIGESTS["file_b"])
        row = await self.download(files=[{"cut": MIB}, {"content": "file_b"}])
        self.assertEqual((row["status"], row["error"]), ("completed", None), row)
        self.assertEqual(hashlib.sha256(self.files_of(row).read_bytes()).hexdigest(), DIGESTS["file_b"])
        del provider

    def server_records_override(self, sha):
        from download_support import PROVIDER
        PROVIDER["lookups"]["GET /model-versions/7002"]["body"]["files"][0]["hashes"]["SHA256"] = sha.upper()
        self.addCleanup(lambda: PROVIDER["lookups"]["GET /model-versions/7002"]["body"]["files"][0]["hashes"].update(SHA256=DIGESTS["file_a"].upper()))

    async def test_416_with_a_complete_part_is_verified_without_a_body(self):
        folder = Path(self.L) / "characters"
        folder.mkdir()
        part = folder / "fennec_tail_v2.safetensors.part"
        part.write_bytes(CONTENTS["file_a"])
        self.dl.store.insert({"download_id": "row", "model_id": 7001, "version_id": 7002, "model_name": "", "version_name": "", "thumbnail_url": "", "source": "civitai", "status": "queued",
                              "priority": 0, "added_at": 1.0, "bytes_downloaded": 3145851, "total_bytes": 3145851, "file_path": str(part)[:-5].replace("\\", "/"),
                              "part_path": str(part).replace("\\", "/"), "destination": json.dumps({"model_root": self.L, "relative_path": "characters", "use_default_paths": False})})
        await self.run_worker()
        row = (await self.history())[0]
        self.check_done(row)
        self.assertEqual(self.requests("files")[0]["headers"]["Range"], "bytes=3145851-")

    async def test_wrong_content_range_restarts_without_range(self):
        row = await self.download(files=[{"cut": MIB}, {"bad_range": True}])
        self.check_done(row)
        self.assertNotIn("Range", self.requests("files")[-1]["headers"])

    async def test_truncated_body_twice_resumes_twice(self):
        row = await self.download(files=[{"cut": 1000000}, {"cut": 1000000}])
        self.check_done(row)
        self.assertEqual([r["headers"].get("Range") for r in self.requests("files")], [None, "bytes=1000000-", "bytes=2000000-"])
        self.assertEqual(self.backoffs()[:2], [2, 2])

    async def test_stalled_connection_is_transient(self):
        row = await self.download(files=[{"stall": 500000}])
        self.check_done(row)
        self.assertEqual([r["headers"].get("Range") for r in self.requests("files")], [None, "bytes=500000-"])

    async def test_signed_url_expired_403_starts_a_fresh_chain(self):
        row = await self.download(files=[{"cut": MIB}, {"status": 403}])
        self.check_done(row)
        self.assertEqual(len(self.requests("api")), 3)

    async def test_signed_url_refused_twice_fails(self):
        row = await self.download(files=[{"status": 403}, {"status": 403}])
        self.assertEqual((row["status"], row["error_code"]), ("failed", "source_error"))
        self.assertFalse(list(Path(self.L).rglob("*.safetensors")))

    async def test_redirect_loop_and_redirect_to_http(self):
        row = await self.download(api=[{"redirect": "{api}/api/download/models/7002?fileId=9003"}] * 7)
        self.assertEqual((row["status"], row["error_code"]), ("failed", "source_error"))
        self.assertEqual(len([r for r in self.requests("api") if r["path"].startswith("/api/download/models")]), 6)
        self.assertFalse(list(Path(self.L).rglob("*.part")))
        self.server.requests.clear()
        await self.get("/api/lm/downloads/history/clear")
        self.server.api_steps.append({"redirect": "http://files.example.test/signed/x"})
        await self.add(model_version_id=7002, download_id="row", **self.dest)
        await self.run_worker()
        self.assertEqual((await self.history())[0]["error_code"], "source_error")
        self.assertEqual(self.gate_transport.foreign, [])

    async def test_access_endings_with_and_without_a_key(self):
        cases = (({"status": 401, "body": b'{"error": "Unauthorized"}'}, 7002, "source_unauthorized"), ({"status": 403, "body": b'{"error": "Forbidden"}'}, 7003, "early_access"))
        for step, version, code in cases:
            for key, text in ((KEY, "key"), ("", "no key")):
                await self.settings(civitai_api_key=key)
                await self.get("/api/lm/downloads/history/clear")
                self.server.requests.clear()
                row = await self.download(version=version, api=[step])
                self.assertEqual((row["status"], row["error_code"]), ("failed", code), (code, text, row))
                self.assertEqual(len(self.requests("api")), 1)
                self.assertFalse(list(Path(self.L).rglob("*.part")))
                self.assertEqual(("API key" in row["error"]) or ("API key" in row["error"]), True)
        row_error = row["error"]
        self.assertIn("set a Civitai API key", row_error)

    async def test_login_redirect_and_html_200(self):
        row = await self.download(api=[{"redirect": "{api}/login?returnUrl=%2Fmodel-versions%2F7002"}])
        self.assertEqual((row["status"], row["error_code"]), ("failed", "source_unauthorized"))
        self.assertFalse([r for r in self.server.requests if r["path"] == "/login"])
        await self.get("/api/lm/downloads/history/clear")
        row = await self.download(files=[{"html": True}])
        self.assertEqual((row["status"], row["error_code"]), ("failed", "source_unauthorized"))
        self.assertFalse(list(Path(self.L).rglob("*.part")))

    async def test_not_found_404(self):
        row = await self.download(api=[{"status": 404, "body": b'{"error": "Model not found"}'}])
        self.assertEqual((row["status"], row["error_code"]), ("failed", "source_not_found"))
        self.assertEqual(len(self.requests("api")), 1)

    async def test_hash_mismatch_and_after_a_resume(self):
        row = await self.download(files=[{"flip": True}])
        self.assertEqual((row["status"], row["error_code"]), ("failed", "hash_mismatch"))
        self.assertEqual(row["error"], "The downloaded file does not match Civitai's SHA-256; it was deleted.")
        self.assertFalse(list(Path(self.L).rglob("*.part")) + list(Path(self.L).rglob("*.safetensors")) + list(Path(self.L).rglob("*.metadata.json")))
        self.server.requests.clear()
        await self.get("/api/lm/downloads/history/clear")
        row = await self.download(files=[{"flip": True, "cut": MIB}, {}, {}])
        self.check_done(row)
        self.assertEqual([r["headers"].get("Range") for r in self.requests("files")], [None, f"bytes={MIB}-", None])

    async def test_no_provider_hash_stores_the_digest(self):
        row = await self.download(version=7005, files=[{}])
        self.assertEqual(row["status"], "completed", row)
        data = json.loads(self.files_of(row).with_suffix(".metadata.json").read_text(encoding="utf-8"))
        self.assertEqual((data["sha256"], data["hash_status"]), (DIGESTS["file_small"], "completed"))

    async def test_rate_limited_download_waits_and_completes(self):
        row = await self.download(files=[{"cut": MIB}], api=[{}, {"status": 429, "headers": {"Retry-After": "17"}, "body": b'{"error": "x"}'}])
        self.check_done(row)
        self.assertGreaterEqual(self.clock.t - 1000, 17)

    async def test_server_error_503_five_times_then_retry_completes(self):
        row = await self.download(api=[{"status": 503}] * 5)
        self.assertEqual((row["status"], row["error_code"]), ("failed", "source_error"))
        self.assertEqual(self.backoffs()[:4], [2, 4, 8, 16])
        self.assertEqual(len(self.requests("api")), 5)
        await self.get("/api/lm/downloads/history/retry", download_id="row")
        await self.run_worker()
        self.check_done((await self.history())[0])

    async def test_connection_refused_five_attempts(self):
        await self.server.runners[0].cleanup()
        loop = asyncio.get_running_loop()
        connect = loop.sock_connect
        refused = self.server.api_port

        async def sock_connect(sock, address):
            # Windows retries a refused loopback connection for about 2 s; refuse at once so five attempts do not take ten.
            if address[1] == refused:
                raise ConnectionRefusedError(10061, "refused")
            return await connect(sock, address)

        with mock.patch.object(loop, "sock_connect", sock_connect):
            await self.add(model_version_id=7002, download_id="row", **self.dest)
            await self.run_worker(wait=30)
        row = (await self.history())[0]
        self.assertIn(row["error_code"], ("source_unavailable",))

    async def test_content_disposition_never_decides_a_name_the_record_has(self):
        row = await self.download(files=[{"disposition": "attachment; filename=\"../../evil.safetensors\"; filename*=UTF-8''%2e%2e%2fother.safetensors"}])
        self.check_done(row)
        self.assertEqual(row["file_path"], f"{self.L}/characters/fennec_tail_v2.safetensors")
        self.assertEqual(sorted(p.name for p in Path(self.T).rglob("*.safetensors")), ["fennec_tail_v2.safetensors"])

    async def test_pause_and_resume_mid_body_then_cancel(self):
        self.server.file_steps.append({"hold": MIB})
        await self.add(model_version_id=7002, download_id="row", **self.dest)
        self.dl.held = False
        self.dl.poke()
        await self.eventually(lambda: self.reached("row", MIB))
        await self.get("/api/lm/pause-download", download_id="row")
        row = (await self.queue())[0]
        self.assertEqual((row["status"], row["bytes_downloaded"] >= MIB), ("paused", True))
        self.assertTrue(Path(row["file_path"] + ".part").exists())
        self.server.release.clear()
        await self.get("/api/lm/resume-download", download_id="row")
        await self.run_worker(wait=30)
        self.check_done((await self.history())[0])
        self.assertEqual(len([r for r in self.requests("files") if "Range" in r["headers"]]), 1)
        await self.get("/api/lm/downloads/history/clear")
        self.server.file_steps.append({"hold": 1})  # 7001 is smaller than MIB and would finish before the cancel
        self.server.release.clear()
        await self.add(model_version_id=7001, download_id="two", model_root=self.L, relative_path="two")
        self.dl.held = False
        self.dl.poke()
        await self.eventually(lambda: self.reached("two", 1))
        await self.get("/api/lm/cancel-download-get", download_id="two")
        await self.eventually(self.in_history)
        self.assertEqual((await self.history())[0]["status"], "canceled")
        self.assertFalse(list((Path(self.L) / "two").glob("*")))

    async def in_history(self):
        return bool(await self.history())

    async def reached(self, download_id, size):
        live = self.dl.live.get(download_id)
        return bool(live and live.bytes >= size)

    async def test_after_completion(self):
        row = await self.download()
        folder = Path(self.L) / "characters"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["fennec_tail_v2.jpeg", "fennec_tail_v2.metadata.json", "fennec_tail_v2.safetensors"])
        data = json.loads((folder / "fennec_tail_v2.metadata.json").read_text(encoding="utf-8"))
        self.assertEqual((data["sha256"], data["hash_status"], data["original_file_name"], data["model_name"], data["base_model"]), (DIGESTS["file_a"], "completed", "fennec_tail_v2", "Fennec Tail", "Illustrious"))
        self.assertEqual(data["civitai"]["trainedWords"], ["fennec tail", "big fluffy tail"])
        self.assertNotIn("trainedWords", data)
        self.assertEqual((data["preview_url"], data["preview_nsfw_level"], data["tags"]), (f"{self.L}/characters/fennec_tail_v2.jpeg", 1, ["character", "anime", "fennec"]))
        listed = (await self.get("/api/lm/loras/list"))["items"]
        self.assertEqual([item["file_path"] for item in listed], [row["file_path"]])
        self.assertEqual(listed[0]["sha256"], DIGESTS["file_a"])
        found = self.dl.store.run(lambda c: c.execute("SELECT sha256 FROM hashes WHERE path = ?", (row["file_path"],)).fetchone())
        self.assertEqual(found[0], DIGESTS["file_a"])

    async def test_proxy_receives_every_request(self):
        from aiohttp import web
        seen = []

        async def any_path(request):
            seen.append(request.path_qs)
            return web.Response(status=503)
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", any_path)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        await self.settings(proxy_enabled=True, proxy_host="127.0.0.1", proxy_port=str(port))
        row = await self.download()
        self.assertTrue(seen)
        self.assertEqual(self.server.requests, [])
        self.assertEqual(row["status"], "failed")
        await self.get("/api/lm/downloads/history/clear")
        await self.settings(proxy_host="")
        before = len(seen)
        row = await self.download()
        self.assertEqual((row["error_code"], len(seen) - before), ("source_unavailable", 0))


if __name__ == "__main__":
    unittest.main()
