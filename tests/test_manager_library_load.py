"""A scan of 10,000 generated files must not block the event loop."""
import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.devserver import make_app
from wait_support import SLACK

FILES = 10_000
FOLDERS = 100


class LoadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.lib = self.tmp / "loras"
        for folder in range(FOLDERS):
            (self.lib / f"f{folder:03d}").mkdir(parents=True)
            for index in range(FILES // FOLDERS):
                name = f"m{folder:03d}_{index:03d}"
                (self.lib / f"f{folder:03d}" / f"{name}.safetensors").write_bytes(b"1234")
                if index % 5 == 0:
                    (self.lib / f"f{folder:03d}" / f"{name}.metadata.json").write_text(json.dumps({"model_name": f"Model {name}", "base_model": "SDXL 1.0", "tags": ["t1", f"t{index % 7}"]}), encoding="utf-8")
        self.client = TestClient(TestServer(make_app(str(self.tmp / "user"), folders=lambda name: [str(self.lib)] if name == "loras" else [])))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def timed(self, path, method="GET", **kwargs):
        start = time.perf_counter()
        response = await self.client.request(method, path, **kwargs)
        body = await response.json()
        return response.status, body, time.perf_counter() - start

    async def heartbeat(self, stop: asyncio.Event, late: list):
        last = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            late.append(now - last - 0.01)
            last = now

    async def test_scan_of_ten_thousand_files(self):
        stop, late, latencies = asyncio.Event(), [], []
        beat = asyncio.create_task(self.heartbeat(stop, late))
        started = time.perf_counter()
        await self.timed("/api/lm/first-scan/start", "POST", json={})
        while True:
            status, body, took = await self.timed("/api/lm/init-status")
            latencies.append(("init-status", took))
            latencies.append(("health-check", (await self.timed("/api/lm/health-check"))[2]))
            latencies.append(("list", (await self.timed("/api/lm/loras/list?page_size=60&sort_by=name%3Aasc"))[2]))
            if body["status"] != "initializing":
                break
            await asyncio.sleep(0.05)
        scan_seconds = time.perf_counter() - started
        stop.set()
        await beat
        worst_late = max(late)
        worst_latency = max(took for _, took in latencies)
        _, listing, list_time = await self.timed("/api/lm/loras/list?page_size=60&sort_by=name%3Aasc")
        _, searched, search_time = await self.timed("/api/lm/loras/list?search=m050&tag_include=t3&sort_by=size%3Adesc")
        _, quick, quick_seconds = await self.timed("/api/lm/loras/scan", headers={"X-LM-Client": "lm-ui"})
        print(f"\n10k files: first scan {scan_seconds:.2f}s, worst heartbeat lateness {worst_late * 1000:.0f} ms, worst quick endpoint {worst_latency * 1000:.0f} ms ({len(latencies)} samples), "
              f"list {list_time * 1000:.0f} ms, filtered list {search_time * 1000:.0f} ms, unchanged quick scan {quick_seconds:.2f}s", file=sys.stderr)
        self.assertEqual(listing["total"], FILES)
        self.assertEqual(quick["updated"] + quick["added"] + quick["removed"], 0)
        self.assertLess(worst_late, 0.1 * SLACK)
        self.assertLess(worst_latency, 0.2 * SLACK)
        self.assertLess(quick_seconds, 3 * SLACK)
        self.assertLess(list_time, (0.05 + 0.2) * SLACK)

    async def test_cancel_ends_a_big_scan_within_a_second(self):
        await self.timed("/api/lm/first-scan/start", "POST", json={})
        scan = asyncio.create_task(self.timed("/api/lm/loras/scan?full_rebuild=true"))
        await asyncio.sleep(0.2)
        started = time.perf_counter()
        await self.timed("/api/lm/loras/cancel-task", "POST", json={})
        _, body, _ = await scan
        waited = time.perf_counter() - started
        print(f"\ncancel answered {waited * 1000:.0f} ms after the request ({body['status']})", file=sys.stderr)
        self.assertLess(waited, 1.0)


if __name__ == "__main__":
    unittest.main()
