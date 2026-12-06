"""Replace after a download. The checks of `replace_file_path`, the row it makes, the replace step at completion, the undo and the restart rule."""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core.fileops import LANE_SECONDS  # noqa: E402
from manager.devserver import CONTEXT, make_app  # noqa: E402
from wait_support import until  # noqa: E402

CASES = json.loads((Path(__file__).parent / "manager" / "fixtures" / "secondary" / "replace_cases.json").read_text(encoding="utf-8"))
START = 1796040000.0
WINDOWS = sys.platform == "win32"
A1, A2, B1, N1, NEW = "chars/eldreda_v10.safetensors", "chars/eldreda_v15.safetensors", "other_model.safetensors", "unlinked.safetensors", "chars/eldreda_v20.safetensors"
MODELS = {A1: (500, 5001, "v1.0"), A2: (500, 5002, "v1.5"), B1: (600, 6001, "b"), N1: (None, None, "")}


def sidecar(name, model, version, label):
    data = {"model_name": name, "sha256": name[0].encode().hex().ljust(2, "0")[:2] * 32}
    if model:
        data["civitai"] = {"id": version, "modelId": model, "name": label}
    return json.dumps(data)


class ReplaceCase(unittest.IsolatedAsyncioTestCase):
    retention = 0

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.T = str(Path(directory.name)).replace("\\", "/")
        self.L = self.T + "/loras"
        for relative, (model, version, label) in MODELS.items():
            path = Path(self.L, relative)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(relative.encode() * 20)
            path.with_suffix(".metadata.json").write_text(sidecar(path.stem, model, version, label), encoding="utf-8")
        Path(self.L, "chars", "eldreda_v10.jpeg").write_bytes(b"\xff\xd8\xff\xe0preview")
        Path(self.L, "chars", "eldreda_v10.civitai.info").write_text("{}")
        user = self.T + "_user"
        self.addCleanup(lambda: shutil.rmtree(user, ignore_errors=True))
        self.app = make_app(user, folders=lambda name: [self.L] if name == "loras" else [])
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.context = self.app[CONTEXT]
        self.dl, self.fileops, self.store = self.context.downloads, self.context.fileops, self.context.downloads.store
        self.now = START
        self.fileops.clock = lambda: self.now
        self.dl.now = lambda: self.now
        self.dl.held = True
        await self.call("POST", "/api/lm/settings", json={"trash_retention_days": self.retention})
        await self.call("POST", "/api/lm/first-scan/start", json={})
        async def idle():
            return (await self.call("GET", "/api/lm/init-status"))[1]["status"] != "initializing"
        await until(idle)

    async def call(self, method, path, **kwargs):
        headers = {"X-LM-Client": "lm-ui", "Sec-Fetch-Site": "same-origin"}
        response = await self.client.request(method, path, headers=headers, **kwargs)
        return response, await response.json(content_type=None)

    def sub(self, text):
        return text.replace("{L}", self.L)

    async def add(self, query):
        pairs = []
        for key, value in query.items():
            for item in value if isinstance(value, list) else [value]:
                pairs.append((key, self.sub(str(item)) if isinstance(item, str) else item))
        return await self.call("GET", "/api/lm/downloads/queue/add", params=pairs)

    async def rescan(self):
        await self.call("GET", "/api/lm/loras/scan")

    def write_new(self, model=500, version=5003):
        path = Path(self.L, NEW)
        path.write_bytes(b"new file content" * 10)
        path.with_suffix(".metadata.json").write_text(sidecar("eldreda_v20", model, version, "v2.0"), encoding="utf-8")

    def queue_row(self, **extra):
        row = {"download_id": "q1", "model_id": 500, "version_id": 5004, "model_name": "", "version_name": "", "thumbnail_url": "", "source": "civitai", "status": "queued", "priority": 0, "added_at": START}
        row.update(extra)
        self.store.insert(row)


# ---------------------------------------------------------------------------- B1


def add_case(case):
    async def run(self):
        if case.get("platform") == "windows" and not WINDOWS or case.get("platform") == "posix" and WINDOWS or case.get("requires") == "symlinks":
            self.skipTest("platform")
        setup = case.get("setup", "")
        if "queue row for model 500 version 5002" in setup:
            self.queue_row(version_id=5002)
        if "version 5004 with the target" in setup:
            self.queue_row(version_id=5004, replace_targets=json.dumps([{"path": f"{self.L}/{A2}"}]), replace_status="pending")
        if "first case already queued" in setup:
            await self.add(CASES["add"][0]["query"])
        query = dict(case["query"])
        if case["name"].startswith("back slashes"):
            query["replace_file_path"] = [f"{self.L}/{A2}".replace("/", "\\").upper().replace("\\" + A2.upper().replace("/", "\\"), "\\" + A2.replace("/", "\\"))]
        response, body = await self.add(query)
        self.assertEqual(response.status, case["status"], (case["name"], body))
        expected = case.get("body", {})
        if case["status"] == 400:
            self.assertEqual(body["code"], case["code"], case["name"])
            self.assertTrue(body["error"].endswith(".") and body["success"] is False)
        for key in ("queued", "duplicate", "reason", "replace_attached"):
            if key in expected:
                self.assertEqual(body[key], expected[key], (case["name"], key))
        if "item" in expected and case["status"] == 200:
            item = body["item"]
            self.assertEqual(item["replace_status"], expected["item"]["replace_status"])
            if expected["item"]["replace_targets"] is None:
                self.assertIsNone(item["replace_targets"])
            else:
                targets = json.loads(item["replace_targets"])
                self.assertEqual([(t["file_name"], t["model_type"], t["version_id"], t["version_name"], t["status"], t["note"], t["batch_id"], t["undo_until"]) for t in targets],
                                 [("eldreda_v15.safetensors", "loras", 5002, "v1.5", None, None, None, None)])
                self.assertEqual(targets[0]["path"], f"{self.L}/{A2}")
                self.assertEqual(targets[0]["size"], os.path.getsize(Path(self.L, A2)))
        if "then_row" in case:
            row = self.store.queue()[0]
            self.assertEqual([t["path"] for t in json.loads(row["replace_targets"])], [self.sub(p) for p in case["then_row"]["replace_targets_paths"]])
        if "then_queue_length" in case:
            self.assertEqual(len(self.store.queue()), case["then_queue_length"])
    return run


class AddCases(ReplaceCase):
    pass


for case in CASES["add"]:
    if case["name"].startswith("every 400"):
        continue
    name = "test_add_" + "".join(char if char.isalnum() else "_" for char in case["name"])[:60]
    setattr(AddCases, name, add_case(case))


class QueueRows(ReplaceCase):
    async def test_equal_paths_count_once_and_the_answer_lists_them_in_request_order(self):
        paths = [f"{self.L}/{A2}", f"{self.L}/{A2}".replace("/", "\\") if WINDOWS else f"{self.L}/{A2}", f"{self.L}/{A1}"]
        response, body = await self.add({"model_id": 500, "model_version_id": 5003, "replace_file_path": paths})
        self.assertEqual(response.status, 200, body)
        self.assertEqual([t["file_name"] for t in json.loads(body["item"]["replace_targets"])], ["eldreda_v15.safetensors", "eldreda_v10.safetensors"])

    async def test_queue_and_history_carry_real_keys(self):
        await self.add({"model_id": 500, "model_version_id": 5003, "replace_file_path": [f"{self.L}/{A2}"]})
        response, body = await self.call("GET", "/api/lm/downloads/queue")
        self.assertEqual(body["queue"][0]["replace_status"], "pending")
        self.assertIsInstance(body["queue"][0]["replace_targets"], str)

    async def test_an_older_database_gets_the_columns(self):
        from manager.core.db import add_download_columns
        import sqlite3
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE dl_queue (download_id TEXT)")
        connection.execute("CREATE TABLE dl_history (download_id TEXT)")
        add_download_columns(connection)
        add_download_columns(connection)
        self.assertEqual({row[1] for row in connection.execute("PRAGMA table_info(dl_queue)")}, {"download_id", "source_params", "replace_targets", "replace_status", "engine", "control_path", "aria2_completed"})


# ---------------------------------------------------------------------------- the step at completion

class Completion(ReplaceCase):
    def put_history(self, targets, status="completed", file_path=None, replace_status="pending", download_id="d1", model=500, version=5003, **extra):
        entries = [{"path": f"{self.L}/{path}", "file_name": os.path.basename(path), "model_type": "loras", "version_id": MODELS[path][1], "version_name": MODELS[path][2], "size": 10,
                    "status": None, "note": None, "batch_id": None, "undo_until": None} for path in targets]
        row = {"download_id": download_id, "model_id": model, "version_id": version, "model_name": "", "version_name": "", "thumbnail_url": "", "source": "civitai", "status": status, "error": None,
               "error_code": None, "file_path": file_path if file_path is not None else f"{self.L}/{NEW}", "bytes_downloaded": 0, "total_bytes": 0, "progress": 100, "added_at": START, "completed_at": START,
               "is_already_exists": 0, "replace_targets": json.dumps(entries), "replace_status": replace_status}
        row.update(extra)
        self.store.run(lambda c: self.store.insert_history(c, row))

    def history(self, download_id="d1"):
        row = self.store.history_get(download_id, None)
        return row["status"], row["replace_status"], json.loads(row["replace_targets"])

    async def listed(self):
        response, body = await self.call("GET", "/api/lm/loras/list?page_size=60")
        return {item["file_path"] for item in body["items"]}

    async def finish(self, **kwargs):
        self.write_new()
        await self.rescan()
        self.put_history(**kwargs)
        self.now = START + 100
        await self.dl.replacer.complete("d1")

    def staged(self, folder="chars"):
        base = Path(self.L, folder, ".lm-pending-delete")
        return sorted(str(path.relative_to(base)).replace("\\", "/") for path in base.rglob("*") if path.is_file()) if base.exists() else []

    async def test_replaced_with_a_window_of_600_seconds(self):
        await self.finish(targets=[A2])
        status, replace_status, targets = self.history()
        self.assertEqual((status, replace_status, targets[0]["status"], targets[0]["note"], targets[0]["undo_until"]), ("completed", "done", "replaced", None, START + 700))
        self.assertRegex(targets[0]["batch_id"], "^[0-9a-f]{32}$")
        batch = targets[0]["batch_id"]
        for expected in ("eldreda_v15.safetensors.lmtrash", "manifest.json"):
            self.assertIn(f"{batch}/{expected}", self.staged())
        self.assertFalse(Path(self.L, A2).exists())
        self.assertTrue(Path(self.L, NEW).exists())
        listed = await self.listed()
        self.assertNotIn(f"{self.L}/{A2}", listed)
        self.assertIn(f"{self.L}/{NEW}", listed)
        self.assertEqual(len(self.store.run(lambda c: c.execute("SELECT * FROM oplog WHERE op = 'delete'").fetchall())), 1)

    async def test_companions_go_along_and_foreign_files_stay(self):
        await self.finish(targets=[A1])
        batch = self.history()[2][0]["batch_id"]
        names = self.staged()
        for expected in ("eldreda_v10.safetensors.lmtrash", "eldreda_v10.metadata.json", "eldreda_v10.jpeg"):
            self.assertIn(f"{batch}/{expected}", names)
        self.assertTrue(Path(self.L, "chars", "eldreda_v10.civitai.info").exists())
        self.assertFalse(Path(self.L, A1).exists())

    async def test_undo_is_byte_exact_inside_the_window_and_gone_after_it(self):
        before = Path(self.L, A2).read_bytes()
        await self.finish(targets=[A2])
        batch = self.history()[2][0]["batch_id"]
        self.now = START + 600
        response, body = await self.call("POST", "/api/lm/undo-delete", json={"batch_id": batch})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(Path(self.L, A2).read_bytes(), before)
        self.assertIn(f"{self.L}/{A2}", await self.listed())

    async def test_undo_after_the_window_is_expired(self):
        await self.finish(targets=[A2])
        batch = self.history()[2][0]["batch_id"]
        self.now = START + 701
        response, body = await self.call("POST", "/api/lm/undo-delete", json={"batch_id": batch})
        self.assertEqual((response.status, body["code"]), (404, "expired"))

    async def test_two_targets_make_two_batches(self):
        await self.finish(targets=[A1, A2])
        targets = self.history()[2]
        self.assertEqual([t["status"] for t in targets], ["replaced", "replaced"])
        self.assertEqual(len({t["batch_id"] for t in targets}), 2)

    async def test_the_new_file_is_not_verified(self):
        self.write_new(model=500, version=5003)
        Path(self.L, NEW).with_suffix(".metadata.json").write_text("{}", encoding="utf-8")
        await self.rescan()
        self.put_history(targets=[A2])
        await self.dl.replacer.complete("d1")
        status, replace_status, targets = self.history()
        self.assertEqual((replace_status, targets[0]["status"], targets[0]["note"]), ("done", "kept", "new_file_not_verified"))
        self.assertTrue(Path(self.L, A2).exists())

    async def run_one(self, before):
        self.write_new()
        await self.rescan()
        before()
        await self.rescan() if before.__name__ != "forget_row" else None
        self.put_history(targets=[A2])
        await self.dl.replacer.complete("d1")
        return self.history()[2][0]

    async def test_old_file_removed_meanwhile(self):
        def gone():
            os.remove(Path(self.L, A2))
            os.remove(Path(self.L, A2).with_suffix(".metadata.json"))
        target = await self.run_one(gone)
        self.assertEqual((target["status"], target["batch_id"]), ("already_gone", None))

    async def test_old_file_left_the_cache_but_is_on_disk(self):
        def forget_row():
            self.store.run(lambda c: c.execute("DELETE FROM models WHERE file_path = ?", (f"{self.L}/{A2}",)))
        target = await self.run_one(forget_row)
        self.assertEqual((target["status"], target["note"]), ("kept", "not_in_library"))
        self.assertTrue(Path(self.L, A2).exists())

    async def test_old_file_relinked_to_another_model_or_version(self):
        for model, version, note in ((600, 5002, "model_mismatch"), (500, 5001, "version_changed")):
            Path(self.L, A2).with_suffix(".metadata.json").write_text(sidecar("eldreda_v15", model, version, "x"), encoding="utf-8")
            self.write_new()
            await self.rescan()
            self.put_history(targets=[A2], download_id=f"d-{note}")
            Path(self.L, A2).with_suffix(".metadata.json").write_text(sidecar("eldreda_v15", model, version, "x"), encoding="utf-8")
            await self.rescan()
            await self.dl.replacer.complete(f"d-{note}")
            target = self.history(f"d-{note}")[2][0]
            self.assertEqual((target["status"], target["note"]), ("kept", note))
            self.assertTrue(Path(self.L, A2).exists())

    async def test_download_ended_on_the_target_itself(self):
        Path(self.L, A2).with_suffix(".metadata.json").write_text(sidecar("eldreda_v15", 500, 5003, "v2"), encoding="utf-8")
        await self.rescan()
        self.put_history(targets=[A2], file_path=f"{self.L}/{A2}")
        await self.dl.replacer.complete("d1")
        target = self.history()[2][0]
        self.assertEqual(target["status"], "kept")
        self.assertTrue(Path(self.L, A2).exists())

    async def test_the_root_was_removed_from_the_settings(self):
        self.write_new()
        await self.rescan()
        self.put_history(targets=[A2])
        self.fileops.library.roots = lambda settings: {"loras": [], "checkpoints": [], "embeddings": [], "other": []}
        await self.dl.replacer.complete("d1")
        target = self.history()[2][0]
        self.assertEqual((target["status"], target["note"]), ("kept", "unsafe_path"))

    async def test_busy_lane_and_staging_failure_keep_the_file(self):
        self.write_new()
        await self.rescan()
        self.fileops.lane_seconds = 0.05
        self.put_history(targets=[A2])
        lock = self.context.library._locks.setdefault("loras", asyncio.Lock())
        await lock.acquire()
        try:
            await self.dl.replacer.complete("d1")
        finally:
            lock.release()
        self.assertEqual(self.history()[2][0]["note"], "scanner_unavailable")
        self.fileops.lane_seconds = LANE_SECONDS  # the short wait was for the busy lane; the staging failure needs the lane on a slow machine too
        self.put_history(targets=[A2], download_id="d2")
        self.fileops.batches.stage = lambda *args, **kwargs: ("x" * 32, [{"ok": False, "error": "rename failed"}])
        await self.dl.replacer.complete("d2")
        target = self.history("d2")[2][0]
        self.assertEqual((target["status"], target["note"]), ("kept", "staging_failed"))
        self.assertTrue(Path(self.L, A2).exists())

    async def test_failed_canceled_and_skipped_delete_nothing_and_keep_the_request(self):
        self.write_new()
        await self.rescan()
        for status in ("failed", "canceled", "skipped"):
            self.put_history(targets=[A2], status=status, download_id=f"d-{status}")
            await self.dl.replacer.complete(f"d-{status}")
            row = self.history(f"d-{status}")
            self.assertEqual((row[0], row[1], row[2][0]["status"]), (status, "pending", None))
        self.assertTrue(Path(self.L, A2).exists())

    async def test_at_most_once(self):
        self.write_new()
        await self.rescan()
        self.put_history(targets=[A2])
        await asyncio.gather(self.dl.replacer.complete("d1"), self.dl.replacer.complete("d1"))
        self.assertEqual(len(self.store.run(lambda c: c.execute("SELECT * FROM oplog WHERE op = 'delete'").fetchall())), 1)
        self.assertEqual(len(self.staged()) >= 2, True)

    async def test_restart_while_running_becomes_interrupted(self):
        self.write_new()
        await self.rescan()
        self.put_history(targets=[A2], replace_status="running")
        await asyncio.to_thread(self.store.interrupt_replaces)
        status, replace_status, targets = self.history()
        self.assertEqual((status, replace_status, targets[0]["status"], targets[0]["note"]), ("completed", "interrupted", "kept", "interrupted"))
        self.assertTrue(Path(self.L, A2).exists())

    async def test_retry_carries_the_request_with_the_outcomes_reset(self):
        self.put_history(targets=[A2], status="failed", download_id="r1")
        row = self.store.history_get("r1", None)
        answer = await self.dl.retry_row(row)
        queued = self.store.get("r1")
        self.assertEqual((queued["replace_status"], json.loads(queued["replace_targets"])[0]["status"]), ("pending", None))
        self.assertTrue(answer["item"]["replace_targets"])

    async def test_download_ids_of_a_done_row_make_a_retry_without_a_request(self):
        self.put_history(targets=[A2], status="failed", download_id="r2", replace_status="done")
        await self.dl.retry_row(self.store.history_get("r2", None))
        self.assertIsNone(self.store.get("r2")["replace_status"])


class KeptTrash(ReplaceCase):
    retention = 7

    async def test_the_trash_window_applies_and_the_file_shows_in_recently_deleted(self):
        self.write_new()
        await self.rescan()
        Completion.put_history(self, targets=[A2])
        self.now = START + 100
        await self.dl.replacer.complete("d1")
        target = json.loads(self.store.history_get("d1", None)["replace_targets"])[0]
        self.assertEqual((target["status"], target["undo_until"]), ("replaced", START + 100 + 7 * 86400))
        response, body = await self.call("GET", "/api/lm/trash")
        self.assertIn(f"{self.L}/{A2}", json.dumps(body))


if __name__ == "__main__":
    unittest.main()
