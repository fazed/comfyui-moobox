"""Facets and the option lists on 30,000 models with five tags each."""
import asyncio
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core.db import save_model
from manager.core.library import FileInfo, build_row
from manager.devserver import CONTEXT, make_app

MODELS = 30_000
# A slower machine, such as a CI runner, sets MOOBOX_LOAD_SLACK to stretch the time limits.
SLACK = float(os.environ.get("MOOBOX_LOAD_SLACK", "1"))
BASES = ("Illustrious", "Pony", "SDXL 1.0", "Anima", "SD 1.5", "Krea 2")


class LoadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        tmp = Path(directory.name)
        self.app = make_app(str(tmp / "user"), folders=lambda name: ["/models/loras"] if name == "loras" else [])
        database = self.app[CONTEXT].library.database
        database.init()
        connection = database.connect()
        for number in range(MODELS):
            folder = f"f{number % 60:02d}/s{number % 7}"
            info = FileInfo(f"/models/loras/{folder}/m{number:05d}.safetensors", folder, f"m{number:05d}", ".safetensors", 1000 + number, 1_700_000_000_000_000_000 + number, None, -1, -1, None, -1)
            sidecar = {"model_name": f"Model {number}", "base_model": BASES[number % 6], "tags": [f"tag{(number * 7 + k) % 400}" for k in range(5)],
                       "sha256": f"{number % 29000:064x}", "civitai": {"id": number + 1, "modelId": number // 3 + 1, "name": f"v{number}", "trainedWords": ["w"]}, "exclude": number % 500 == 0}
            save_model(connection, build_row(info, "loras", "/models/loras", "lora", sidecar))
        connection.commit()
        connection.execute("ANALYZE")
        connection.commit()
        connection.close()
        database.set_scanned("loras", time.time(), "[]")
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def timed(self, path):
        start = time.perf_counter()
        response = await self.client.get(path)
        await response.read()
        self.assertEqual(response.status, 200, path)
        return time.perf_counter() - start

    async def test_targets_and_heartbeat(self):
        await self.timed("/api/lm/loras/list")
        paths = {
            "facets (all three)": ("/api/lm/loras/facets?base_model=Pony&health=no_preview&folder=f01", 0.1),
            "facets (no filter)": ("/api/lm/loras/facets", 0.1),
            "base-models": ("/api/lm/loras/base-models?limit=100", 0.05),
            "model-types": ("/api/lm/loras/model-types", 0.05),
            "top-tags": ("/api/lm/loras/top-tags?limit=40", 0.1),
            "search-tags": ("/api/lm/loras/search-tags?q=tag1&limit=8", 0.1),
            "excluded": ("/api/lm/loras/excluded?page_size=50", 0.05),
            "check-models-exist (50)": ("/api/lm/check-models-exist?modelIds=" + ",".join(str(n) for n in range(1, 51)), 0.05),
            "find-duplicates": ("/api/lm/loras/find-duplicates", 0.05),
            "find-filename-conflicts": ("/api/lm/loras/find-filename-conflicts", 0.05),
            "list": ("/api/lm/loras/list?page_size=60&sort_by=name%3Aasc", 0.05),
        }
        # The event loop stays free when no query runs on it: every cache read runs in a worker thread and the loop keeps turning meanwhile.
        library, loop_thread, threads, ticks, stop = self.app[CONTEXT].library, threading.get_ident(), [], [0], asyncio.Event()
        read = library._read

        def recording_read(work):
            threads.append(threading.get_ident())
            return read(work)
        library._read = recording_read

        async def heartbeat():
            while not stop.is_set():
                await asyncio.sleep(0)
                ticks[0] += 1
        beat = asyncio.create_task(heartbeat())
        results = {}
        for name, (path, limit) in paths.items():
            results[name] = (min([await self.timed(path) for _ in range(3)]), limit)
        for _ in range(50):
            await asyncio.gather(self.timed(paths["facets (all three)"][0]), self.timed(paths["list"][0]), self.timed(paths["top-tags"][0]))
        stop.set()
        await beat
        print("\n30k models, 5 tags each, best of 3 (ms): " + ", ".join(f"{name} {took * 1000:.0f}" for name, (took, _) in results.items()), file=sys.stderr)
        for name, (took, limit) in results.items():
            self.assertLess(took, limit * 3 * SLACK, name)
        self.assertTrue(threads and loop_thread not in threads)
        self.assertGreater(ticks[0], 150)


if __name__ == "__main__":
    unittest.main()
