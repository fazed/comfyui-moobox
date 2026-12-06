"""The statistics on 30,000 models, and a clean-up of 2,000 folders that must not block the event loop."""
import asyncio
import os
import time
import unittest
from pathlib import Path

from examples_support import ExamplesCase
from manager.core.db import COLUMNS
from wait_support import SLACK

MODELS = 30000
FIELDS = ("collection-overview", "usage-analytics", "model-usage-list?type=lora", "base-model-distribution", "tag-analytics", "storage-analytics", "insights")


class Load(ExamplesCase):
    def fill(self):
        connection = self.db()
        replaced = {"file_path": "m.file_path || '_' || n.i", "path_lower": "m.path_lower || '_' || n.i", "sha256": "printf('%064x', n.i)", "model_name": "m.model_name || n.i", "key_model": "m.key_model || n.i",
                    "size": "m.size + n.i", "stem": "m.stem || n.i", "s_file": "m.s_file || n.i", "rel_lower": "m.rel_lower || n.i", "key_rel": "m.key_rel || n.i"}
        select = ", ".join(replaced.get(name, f"m.{name}") for name in COLUMNS)
        connection.execute(f"WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {MODELS}) "
                           f"INSERT INTO models ({', '.join(COLUMNS)}) SELECT {select} FROM n, (SELECT * FROM models WHERE stem = 'alpha') m")
        connection.execute("INSERT INTO tags (model_id, tag) SELECT id, 'bulk' FROM models WHERE file_path LIKE '%alpha\\_%' ESCAPE '\\'")
        connection.execute("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 120000) "
                           "INSERT INTO usage_days (library, sha256, day, count) SELECT 'loras', printf('%064x', i % 30000 + 1), printf('2026-11-%02d', (i / 30000) + 1), 1 FROM n")
        connection.execute("INSERT INTO usage (library, sha256, count, last_used) SELECT library, sha256, COUNT(*), MAX(day) FROM usage_days GROUP BY library, sha256")
        connection.commit()
        connection.close()

    async def test_statistics_answer_fast_on_a_large_library(self):
        await asyncio.to_thread(self.fill)
        for name in FIELDS:
            started = time.perf_counter()
            response, body = await self.call("GET", f"/api/lm/stats/{name}")
            took = time.perf_counter() - started
            self.assertEqual(response.status, 200, name)
            print(f"stats {name}: {took * 1000:.0f} ms")
            self.assertLess(took, 0.25 * SLACK, (name, took))
        response, body = await self.call("GET", "/api/lm/stats/collection-overview")
        self.assertGreaterEqual(body["data"]["lora_count"], MODELS)

    async def test_cleanup_of_many_folders_does_not_block_the_loop(self):
        for index in range(2000):
            Path(self.X, f"{index:064x}").mkdir()
        late, stop = [], asyncio.Event()

        async def beat():
            last = time.perf_counter()
            while not stop.is_set():
                await asyncio.sleep(0.01)
                now = time.perf_counter()
                late.append(now - last - 0.01)
                last = now
        task = asyncio.create_task(beat())
        response, body = await self.call("POST", "/api/lm/cleanup-example-image-folders", json={})
        listing = time.perf_counter()
        _, items = await self.call("GET", "/api/lm/loras/list?page_size=60")
        took = time.perf_counter() - listing
        stop.set()
        await task
        self.assertEqual(response.status, 200, body)
        self.assertGreaterEqual(body["moved_empty_folders"], 2000)
        self.assertLess(max(late), 0.25 * SLACK, "heartbeat lateness")
        self.assertLess(took, 0.2 * SLACK)
        self.assertEqual(len(os.listdir(Path(self.X, "_deleted"))), body["moved_total"])


if __name__ == "__main__":
    unittest.main()
