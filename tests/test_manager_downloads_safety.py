"""The event loop stays free during transfers, files are opened for writing only as .part, and the Host check."""
import asyncio
import os
import threading
import unittest
from pathlib import Path

from download_support import DownloadCase
from manager.fakes import pattern_bytes


class Safety(DownloadCase):
    async def test_writes_run_off_the_loop_and_the_loop_keeps_ticking(self):
        big = pattern_bytes(96 * 1048576, 5)
        self.fake.files.contents[(7002, 9003)] = big
        self.fake.exchanges["GET /model-versions/7002"]["body"]["files"][0]["hashes"] = {}
        main, writers, opened, ticks, stop = threading.get_ident(), [], [], [0], asyncio.Event()
        real = open

        class Spy:
            def __init__(self, path, mode):
                opened.append((path, mode))
                self.file = real(path, mode)

            def write(self, block):
                writers.append(threading.get_ident())
                return self.file.write(block)

            def close(self):
                self.file.close()
        self.dl.open_part = Spy

        async def beat():
            while not stop.is_set():
                await asyncio.sleep(0)
                ticks[0] += 1
        task = asyncio.create_task(beat())
        await self.add(model_version_id=7002, model_root=self.L, relative_path="big")

        await self.run_worker(wait=60)
        queue_time = asyncio.get_running_loop().time()
        answer = await self.get("/api/lm/downloads/queue")
        stop.set()
        await task
        self.assertTrue(writers and main not in writers)
        # The writes ran in other threads (above), so the loop was never the one writing; how many turns it got depends on how busy the machine is.
        self.assertGreater(ticks[0], 1)
        self.assertLess(asyncio.get_running_loop().time() - queue_time, 5.0)
        self.assertTrue(answer["success"])
        self.assertTrue(all(path.endswith(".part") for path, _ in opened))
        self.assertEqual(Path((await self.history())[0]["file_path"]).stat().st_size, len(big))

    async def test_only_the_destination_folder_and_the_database_are_touched(self):
        before = {p for p in Path(self.T).parent.iterdir()}
        await self.add(model_version_id=7002, model_root=self.L, relative_path="x")
        await self.run_worker()
        created = {str(p.relative_to(self.T)).replace("\\", "/") for p in Path(self.T).rglob("*") if p.is_file()}
        self.assertEqual(created, {"loras/x/fennec_tail_v2.safetensors", "loras/x/fennec_tail_v2.metadata.json", "loras/x/fennec_tail_v2.jpeg"})
        self.assertEqual({p for p in Path(self.T).parent.iterdir()} - before, set())


class HostCheck(DownloadCase):
    async def test_hostnames(self):
        for host, status in (("127.0.0.1:8188", 200), ("localhost:8188", 200), ("comfy.localhost", 200), ("[::1]:8188", 200), ("192.168.1.5", 200),
                             ("comfy.lan:8188", 403), ("evil.example", 403)):
            response, body = await self.call("GET", "/api/lm/downloads/queue", headers={"Host": host})
            self.assertEqual(response.status, status, host)
            if status == 403:
                self.assertEqual((body["success"], body["code"]), (False, "host_not_allowed"))
                self.assertTrue(body["error"].startswith(f"Host not allowed: {host.split(':')[0]}."))
        await self.settings(allowed_hosts=["Comfy.LAN"])
        response, _ = await self.call("GET", "/api/lm/downloads/queue", headers={"Host": "comfy.lan:8188"})
        self.assertEqual(response.status, 200)
        response, _ = await self.call("GET", "/api/lm/health-check", headers={"Host": "evil.example"})
        self.assertEqual(response.status, 403)
        response, _ = await self.call("GET", "/api/lm/downloads/queue/add?model_id=1", headers={"Host": "evil.example"})
        self.assertEqual(response.status, 403)
        self.assertEqual(await self.queue(), [])

    async def test_environment_variable(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {"MOOBOX_ALLOWED_HOSTS": "a.lan, b.lan"}):
            for host, status in (("a.lan", 200), ("b.lan:80", 200), ("c.lan", 403)):
                response, _ = await self.call("GET", "/api/lm/health-check", headers={"Host": host})
                self.assertEqual(response.status, status, host)



if __name__ == "__main__":
    unittest.main()
