"""The diagnostics report and its checks, rebuilding the cache, renaming duplicate file names, the support bundle and the log ring.
The transport is the strict fake: a request nobody scripted fails the test, so no test can reach the network."""
import asyncio
import hashlib
import io
import json
import logging
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import unittest
import zipfile
from collections import namedtuple
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from archive_support import SCHEMA, build_archive
from library_support import fixture, matches
from sync_support import Clock
from wait_support import until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import doctor, fsops  # noqa: E402
from manager.core.logring import LogRing  # noqa: E402
from manager.core.provider import ConnectionFailure  # noqa: E402
from manager.core.sidecar import root_key  # noqa: E402
from manager.core.version import VERSION  # noqa: E402
from manager.devserver import CONTEXT, make_app  # noqa: E402
from manager.fakes import FakeTransport, Reply  # noqa: E402

ENDPOINTS = fixture("endpoint_cases.json", "doctor")
CHECKS = fixture("check_cases.json", "doctor")
CONFLICTS = fixture("conflict_cases.json", "doctor")["cases"]
BUNDLE = fixture("bundle_cases.json", "doctor")
UI = {"X-LM-Client": "lm-ui"}
FOREIGN = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}
KEYS = {"id", "title", "status", "summary", "details", "actions"}
MODEL_EXTENSIONS = (".safetensors", ".pth")
Usage = namedtuple("Usage", "total used free")


def endpoint(name):
    return next(item for item in ENDPOINTS["cases"] if item["name"] == name)


def state(name, group):
    return next(item for item in CHECKS[group] if item["name"] == name)


def conflict(name):
    return next(item for item in CONFLICTS if item["name"] == name)


def snapshot(folder: Path) -> dict:
    """Every file below a folder with its bytes; SQLite's side files of a WAL database are left out."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*"))
            if path.is_file() and not path.name.endswith(("-wal", "-shm"))}


class DoctorCase(unittest.IsolatedAsyncioTestCase):
    """Roots: loras {L} with `models` files, checkpoints {C} with one, embeddings {E} empty; first scan done, the startup scans stopped."""

    models = ("a/one.safetensors", "a/two.safetensors", "b/three.safetensors")
    checkpoints = ("base.safetensors",)

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.L, self.C, self.E, self.O = (str(self.tmp / name).replace("\\", "/") for name in ("loras", "checkpoints", "embeddings", "upscale"))
        for root in (self.L, self.C, self.E, self.O):
            os.makedirs(root)
        for index, name in enumerate(self.models):
            self.write(f"{self.L}/{name}", f"model {index}".encode())
        for name in self.checkpoints:
            self.write(f"{self.C}/{name}", b"checkpoint")
        self.build()
        self.roots = {"loras": [self.L], "checkpoints": [self.C], "embeddings": [self.E], "upscale_models": [self.O]}
        self.user = self.tmp / "user"
        self.clock = Clock()
        self.fake = FakeTransport({})
        self.app = make_app(str(self.user), folders=lambda name: list(self.roots.get(name, [])), transport=self.fake)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.context = self.app[CONTEXT]
        self.doctor = self.context.doctor
        sync = self.context.sync
        sync.requester.clock, sync.requester.sleep, sync.civitai.cache.clock = self.clock, self.clock.sleep, self.clock
        # A gate made while the app started (the download loop asks for one) kept the real clock.
        sync.requester.gates.clear()
        await self.context.library.ensure()
        for path, sha in self.hashes_of().items():
            self.remember(path, sha)
        await self.setup_settings()
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle()
        # The startup scans would write the scan time while a test compares bytes.
        self.context.background.cancel()
        self.context.recipes.background.cancel()
        await asyncio.gather(self.context.background, self.context.recipes.background, return_exceptions=True)
        self.folder = self.user / "moobox"
        self.db = self.folder / "manager.db"

    def build(self):
        """Extra files written before the first scan."""

    def hashes_of(self) -> dict:
        return {}

    async def setup_settings(self):
        """Settings stored before the first scan."""

    @staticmethod
    def write(path: str, data: bytes) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_bytes(data)

    def remember(self, path, sha):
        info = os.stat(path)
        connection = sqlite3.connect(self.context.library.database.path)
        connection.execute("INSERT OR REPLACE INTO hashes (path, size, mtime_ns, sha256) VALUES (?, ?, ?, ?)", (path, info.st_size, info.st_mtime_ns, sha))
        connection.commit()
        connection.close()

    def sql(self, statement, values=()):
        connection = sqlite3.connect(self.db)
        try:
            rows = connection.execute(statement, values).fetchall()
            connection.commit()
            return rows
        finally:
            connection.close()

    def checkpoint(self):
        self.sql("PRAGMA wal_checkpoint(TRUNCATE)")

    async def call(self, method, path, headers=None, **kwargs):
        response = await self.client.request(method, path, headers={**UI, **(headers or {})}, **kwargs)
        try:
            body = await response.json(content_type=None)
        except ValueError:
            body = None
        return response, body

    async def post(self, route, body=None, headers=None):
        return await self.call("POST", f"/api/lm/{route}", headers=headers, json={} if body is None else body)

    async def settings(self, **values):
        response, body = await self.post("settings", values)
        self.assertEqual(response.status, 200, body)

    async def wait_idle(self):
        async def idle():
            return (await self.call("GET", "/api/lm/init-status"))[1]["status"] != "initializing"
        await until(idle)

    async def report(self, query=""):
        response, body = await self.call("GET", f"/api/lm/doctor/diagnostics{query}")
        self.assertEqual(response.status, 200, body)
        return body

    async def check_of(self, check_id, query=""):
        return next(item for item in (await self.report(query))["diagnostics"] if item["id"] == check_id)

    def assert_matches(self, expected, actual, exact=False):
        problem = matches(expected, actual, exact=exact)
        self.assertIsNone(problem, f"{problem}\n{json.dumps(actual, indent=2)[:3000]}")


class ReportTests(DoctorCase):
    async def test_healthy_library_without_a_key_answers_all_nine_checks_and_writes_nothing(self):
        case = endpoint("report of a healthy library without an API key")
        self.checkpoint()
        before = snapshot(self.tmp)
        response, body = await self.call("GET", f"/api/lm/{case['request'].replace('1.0.0-abc1234', VERSION)}")
        self.assertEqual(response.status, case["status"])
        self.assert_matches({**case["body"], "app_version": VERSION}, body)
        self.assertEqual([item["id"] for item in body["diagnostics"]], ENDPOINTS["check_order"])
        for item in body["diagnostics"]:
            self.assertEqual(set(item), KEYS)
            self.assertEqual(item["title"], doctor.CHECK_TITLES[item["id"]])
            self.assertEqual(item["status"], case["checks"][item["id"]], item)
            self.assertEqual(item["actions"] == [], item["status"] == "ok", item)
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(snapshot(self.tmp), before)

    async def test_checked_at_and_a_long_client_version(self):
        body = await self.report()
        self.assertRegex(body["summary"]["checked_at"], endpoint("checked_at is ISO 8601 UTC with Z and whole seconds")["body_matches"]["summary.checked_at"])
        long = endpoint("clientVersion longer than 64 characters is cut, not refused")["request"].split("=", 1)[1]
        check = await self.check_of("ui_version", f"?clientVersion={long}")
        self.assertEqual(check["details"][0]["client_version"], long[:64])

    async def test_summary_follows_the_worst_check(self):
        with mock.patch.object(self.context.downloads, "worker", mock.AsyncMock(return_value={"loop_running": False})):
            body = await self.report()
        self.assertEqual(body["summary"], {**body["summary"], "status": "error", "issue_count": 2})

    async def test_a_failing_check_is_a_warning_and_the_rest_runs(self):
        with mock.patch.object(doctor, "walk_files", side_effect=OSError("boom")):
            body = await self.report()
        found = next(item for item in body["diagnostics"] if item["id"] == "sidecar_mirror_orphans")
        self.assertEqual((found["status"], found["summary"]), ("warning", "This check could not run: boom"))
        self.assertEqual(len(body["diagnostics"]), 9)

    async def test_an_unreadable_database_answers_500(self):
        case = endpoint("unreadable database")
        for name in ("manager.db-wal", "manager.db-shm"):
            (self.folder / name).unlink(missing_ok=True)
        self.db.write_bytes(os.urandom(100))
        response, body = await self.call("GET", f"/api/lm/{case['request']}")
        self.assertEqual(response.status, case["status"])
        self.assert_matches(case["body"], body)

    async def test_two_requests_at_once_share_one_run(self):
        original = self.doctor._report
        with mock.patch.object(self.doctor, "_report", side_effect=original) as report:
            first, second = await asyncio.gather(self.doctor.diagnostics("x"), self.doctor.diagnostics("x"))
        self.assertEqual(report.call_count, 1)
        self.assertEqual(first, second)

    async def test_ui_version(self):
        for item in CHECKS["ui_version"]:
            query = f"?clientVersion={item['clientVersion']}" if item["clientVersion"] else ""
            expected = json.loads(json.dumps(item["check"]).replace("1.0.0-abc1234", VERSION))
            client = (item["clientVersion"] or "").replace("1.0.0-abc1234", VERSION)
            check = await self.check_of("ui_version", f"?clientVersion={client}" if query else "")
            self.assert_matches(expected, check)


class CivitaiKeyTests(DoctorCase):
    async def test_no_key_makes_no_request(self):
        item = state("no key", "civitai_api_key")
        self.assert_matches(item["check"], await self.check_of("civitai_api_key"))
        self.assertEqual(self.fake.requests, [])

    async def test_one_request_with_the_key_in_the_header_then_none_for_300_seconds(self):
        item = state("key accepted", "civitai_api_key")
        await self.settings(**item["settings"])
        self.fake.expect(Reply(200, item["transport"]["GET https://civitai.com/api/v1/models?limit=1"]["body"]))
        with self.assertLogs("manager", logging.DEBUG) as logs:
            logging.getLogger("manager.doctor_test").debug("start")
            response, body = await self.call("GET", "/api/lm/doctor/diagnostics")
        self.assert_matches(item["check"], next(check for check in body["diagnostics"] if check["id"] == "civitai_api_key"))
        self.assertEqual(len(self.fake.requests), 1)
        sent = self.fake.requests[0]
        self.assertEqual(sent["url"], item["requests"][0]["url"])
        self.assertEqual(sent["headers"]["Authorization"], item["requests"][0]["headers"]["Authorization"])
        self.assertNotIn(item["must_not_appear_in_answer_or_log"], sent["url"])
        secret = item["must_not_appear_in_answer_or_log"]
        self.assertNotIn(secret, await response.text())
        self.assertFalse(any(secret in line for line in logs.output + self.doctor.ring.text()))
        self.clock.t += 120
        self.assert_matches(state("second run inside 300 s makes no request", "civitai_api_key")["check"], await self.check_of("civitai_api_key"))
        self.assertEqual(len(self.fake.requests), 1)
        self.clock.t += 200
        self.fake.expect(Reply(200, {"items": []}))
        await self.check_of("civitai_api_key")
        self.assertEqual(len(self.fake.requests), 2)

    async def test_a_refused_key(self):
        item = state("key refused", "civitai_api_key")
        await self.settings(**item["settings"])
        self.fake.expect(Reply(401, {"error": "Unauthorized"}))
        self.assert_matches(item["check"], await self.check_of("civitai_api_key"))

    async def test_a_running_cooldown_makes_no_request(self):
        item = state("cooldown running", "civitai_api_key")
        await self.settings(**item["settings"])
        gate = self.context.sync.requester.gate("civitai.com")
        gate.cooldown_until = gate.clock() + 40
        self.assert_matches(item["check"], await self.check_of("civitai_api_key"))
        self.assertEqual(self.fake.requests, [])

    async def test_no_connection(self):
        item = state("no connection", "civitai_api_key")
        await self.settings(**item["settings"])
        self.fake.expect(ConnectionFailure, ConnectionFailure, ConnectionFailure)
        self.assert_matches(item["check"], await self.check_of("civitai_api_key"))


class CacheTests(DoctorCase):
    models = tuple(f"m/model{index}.safetensors" for index in range(25))

    def test_detail_states(self):
        for name in ("healthy", "4 % stale is a warning", "5 % stale is an error"):
            item = state(name, "cache_health")
            rows = item["rows"]["loras"]
            self.assert_matches(item["check"]["details"][0], doctor.cache_detail("lora", "LoRAs", rows["total"], rows["invalid"], True))
        item = state("never scanned", "cache_health")
        detail = doctor.cache_detail("embedding", "Embeddings", 0, 0, False)
        self.assertEqual(detail, item["detail"])
        self.assertTrue(set(item["detail_absent_keys"]).isdisjoint(detail))

    def test_what_counts_as_invalid(self):
        root, path = "D:/m", "D:/m/a.safetensors"
        roots = {doctor.path_key(root)}
        connection = sqlite3.connect(":memory:")
        valid = {text: bool(connection.execute(f"SELECT {doctor.VALID_ITEM.format('?1')}", (text,)).fetchone()[0]) for text in ("{}", "[]", "not json", None)}
        connection.close()
        self.assertEqual(valid, {"{}": True, "[]": False, "not json": False, None: False})
        with mock.patch.object(doctor.os.path, "exists", return_value=True):
            self.assertFalse(doctor.stale(True, path, root, roots, set()))
            invalid = [doctor.stale(valid["[]"], path, root, roots, set()), doctor.stale(True, "", root, roots, set()),
                       doctor.stale(True, "D:/other/a.safetensors", root, roots, set()), doctor.stale(True, "D:/old/a.safetensors", "D:/old", roots, set())]
        # The fifth kind of the fixture, a file missing on disk, follows; a whole unreachable root is not counted.
        self.assertEqual(len(invalid), len(state("what counts as invalid", "cache_health")["invalid_rows"]) - 1)
        self.assertTrue(all(invalid))
        with mock.patch.object(doctor.os.path, "exists", return_value=False):
            self.assertTrue(doctor.stale(True, path, root, roots, set()))
            self.assertFalse(doctor.stale(True, path, root, roots, roots))

    async def test_a_deleted_file_is_counted_and_x1_changes_nothing(self):
        os.remove(f"{self.L}/m/model3.safetensors")
        self.checkpoint()
        before = snapshot(self.folder)
        check = await self.check_of("cache_health")
        self.assertEqual(snapshot(self.folder), before)
        self.assert_matches({"status": "warning", "summary": "1 cache entries are stale.", "actions": [{"id": "repair-cache"}],
                             "details": [{"model_type": "lora", "label": "LoRAs", "status": "warning", "message": "1 of 25 entries are stale", "corruption_rate": "4.0%"},
                                         {"model_type": "checkpoint", "status": "ok", "message": "Healthy", "corruption_rate": "0.0%"},
                                         {"model_type": "embedding", "status": "ok", "message": "Healthy"},
                                         {"model_type": "recipe", "label": "Recipes", "status": "ok", "message": "Not scanned yet"}]}, check)

    async def test_an_unreachable_root_is_not_counted(self):
        shutil.rmtree(f"{self.L}/m")
        os.rename(self.L, self.L + "-away")
        check = await self.check_of("cache_health")
        self.assertEqual(check["details"][0]["status"], "ok")

    async def test_five_percent_is_an_error(self):
        os.remove(f"{self.L}/m/model3.safetensors")
        self.sql("UPDATE models SET item = '[]' WHERE file_path = ?", (f"{self.L}/m/model4.safetensors",))
        self.sql("DELETE FROM models WHERE file_path IN (?, ?, ?, ?, ?)", tuple(f"{self.L}/m/model{index}.safetensors" for index in range(10, 15)))
        check = await self.check_of("cache_health")
        self.assert_matches({"status": "error", "details": [{"status": "error", "corruption_rate": "10.0%"}]}, {**check, "details": check["details"][:1]})

    async def test_a_damaged_database(self):
        item = state("damaged database", "cache_health")
        with mock.patch.object(doctor, "quick_check", return_value="*** in database main ***"):
            check = await self.check_of("cache_health")
        self.assert_matches(item["check"], check)
        self.assertTrue(check["details"][0].startswith(item["first_detail_starts_with"]))


class ConflictTests(DoctorCase):
    models = ("a/style.safetensors", "b/style.safetensors", "a/solo.safetensors")

    async def test_one_group_equals_f20(self):
        check = await self.check_of("filename_conflicts")
        self.assert_matches(state("one group of two", "filename_conflicts")["check"], check)
        _, groups = await self.call("GET", "/api/lm/loras/find-filename-conflicts")
        self.assertEqual(check["details"][0]["conflict_groups"], groups["count"])

    async def test_full_syntax_is_ok(self):
        item = state("full syntax", "filename_conflicts")
        await self.settings(**item["settings"])
        self.assert_matches(item["check"], await self.check_of("filename_conflicts"))


class ManyConflictTests(DoctorCase):
    models = tuple(f"{folder}/s{index:02d}.safetensors" for index in range(23) for folder in ("a", "b"))

    async def test_more_than_twenty_groups(self):
        item = state("more than 20 groups", "filename_conflicts")
        check = await self.check_of("filename_conflicts")
        self.assertEqual((len(check["details"]), check["details"][-1]), (item["details_length"], item["last_detail"]))
        self.assertEqual(check["details"][1], "'s00' found in 2 locations")


class NoConflictTests(DoctorCase):
    async def test_none(self):
        self.assert_matches(state("none", "filename_conflicts")["check"], await self.check_of("filename_conflicts"))


class CentralFolderTests(DoctorCase):
    def build(self):
        self.write(f"{self.L}/a/one.metadata.json", b'{"notes": "x"}')

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.central = str(self.tmp / "central").replace("\\", "/")

    async def centralize(self):
        await self.settings(sidecar_storage_mode="centralized", sidecar_storage_path=self.central)
        response, body = await self.post("sidecars/migrate", {"direction": "to_centralized", "force": True})
        self.assertEqual(response.status, 200, body)

    async def test_alongside(self):
        self.assert_matches(state("alongside, no central folder", "sidecar_mirror_orphans")["check"], await self.check_of("sidecar_mirror_orphans"))
        item = state("alongside, files left in the central folder", "sidecar_mirror_orphans")
        for name, text in item["central"].items():
            self.write(f"{self.folder}/sidecars/{name}", text.encode())
        check = await self.check_of("sidecar_mirror_orphans")
        self.assert_matches(item["check"], check)
        self.assertRegex(check["summary"], item["summary_matches"])

    async def test_centralized_in_order_then_orphans_then_missing(self):
        await self.centralize()
        item = state("centralized, in order", "sidecar_mirror_orphans")
        check = await self.check_of("sidecar_mirror_orphans")
        self.assert_matches(item["check"], check)
        self.assertRegex(check["summary"], item["summary_matches"])
        self.assertIn("(1 files)", check["summary"])
        item = state("centralized, orphans", "sidecar_mirror_orphans")
        extra = [name.replace("<root key>", root_key(self.L)) for name in item["central_extra"]]
        for name in extra:
            self.write(f"{self.central}/{name}", b"{}")
        check = await self.check_of("sidecar_mirror_orphans")
        self.assert_matches(item["check"], check)
        self.assertEqual(check["details"], sorted(extra))
        shutil.rmtree(self.central)
        self.assert_matches(state("centralized, folder missing", "sidecar_mirror_orphans")["check"], await self.check_of("sidecar_mirror_orphans"))

    async def test_a_stored_centralized_without_marker_is_reported(self):
        os.makedirs(self.central)
        await self.context.settings.update({"sidecar_storage_mode": "centralized", "sidecar_storage_path": self.central})
        check = await self.check_of("sidecar_mirror_orphans")
        self.assertEqual(check["status"], "warning")
        self.assertIn("moobox-sidecars.json", check["summary"])
        self.assertEqual(check["actions"], [{"id": "open-settings", "label": "Open settings"}])

    def test_the_walk_stops(self):
        for index in range(5):
            self.write(f"{self.tmp}/walk/d{index}/f.txt", b"x")
        files, cut = doctor.walk_files(str(self.tmp / "walk"), limit=6)
        self.assertTrue(cut)
        self.assertEqual(doctor.walk_files(str(self.tmp / "walk"))[1], False)


class FolderAndDataTests(DoctorCase):
    async def test_a_missing_root(self):
        item = state("a root is missing", "library_folders")
        self.roots["loras"] = [self.L, self.L + "-gone"]
        check = await self.check_of("library_folders")
        self.assert_matches(item["check"], check)
        self.assertTrue(any(self.L + "-gone" in detail for detail in check["details"]))

    async def test_no_root_at_all(self):
        self.roots.clear()
        self.assert_matches(state("no root at all", "library_folders")["check"], await self.check_of("library_folders"))

    async def test_a_recipes_folder_that_is_set_but_missing(self):
        await self.settings(recipes_path=str(self.tmp / "gone-recipes"))
        check = await self.check_of("library_folders")
        self.assertEqual(check["status"], "warning")
        self.assertIn("gone-recipes", check["details"][0])

    async def test_low_space_and_left_over_files(self):
        item = state("low space", "data_folder")
        with mock.patch.object(doctor.shutil, "disk_usage", return_value=Usage(10 ** 12, 0, item["free_bytes"])):
            check = await self.check_of("data_folder")
        self.assert_matches(item["check"], check)
        self.assertIn("500 MB", check["details"][0])
        for index in range(101):
            self.write(f"{self.folder}/tmp/left{index}", b"x")
        check = await self.check_of("data_folder")
        self.assertEqual((check["status"], len(check["details"])), ("warning", 1))

    async def test_a_read_only_settings_file(self):
        await self.settings(show_only_sfw=True)
        path = self.folder / "settings.json"
        os.chmod(path, stat.S_IREAD)
        self.addCleanup(os.chmod, path, stat.S_IREAD | stat.S_IWRITE)
        self.assert_matches(state("not writable", "data_folder")["check"], await self.check_of("data_folder"))

    async def test_downloads(self):
        item = state("aria2 chosen but missing", "downloads")
        engine = self.context.downloads.aria2
        await self.settings(**item["settings"])
        with mock.patch.object(engine, "which", return_value=item["which"]):
            self.assert_matches(item["check"], await self.check_of("downloads"))
        tool = self.tmp / "aria2c.exe"
        tool.write_bytes(b"")
        await self.settings(aria2c_path=str(tool))
        self.assertEqual((await self.check_of("downloads"))["status"], "ok")
        engine.failed("it exited with code 28")
        self.assertEqual((await self.check_of("downloads"))["details"], ["aria2c could not be started (it exited with code 28); using the built-in downloader."])
        item = state("worker stopped", "downloads")
        with mock.patch.object(self.context.downloads, "worker", mock.AsyncMock(return_value=item["worker"])):
            self.assert_matches(item["check"], await self.check_of("downloads"))

    async def test_metadata_archive(self):
        for name in ("enabled without a file", "off"):
            item = state(name, "metadata_archive")
            await self.settings(**item["settings"])
            self.assert_matches(item["check"], await self.check_of("metadata_archive"))
        await self.settings(enable_metadata_archive_db=True)
        path = self.folder / "archive" / "civitai.sqlite"
        self.write(str(path), b"SQLite format 3\0")
        item = await self.check_of("metadata_archive")
        self.assertEqual((item["status"], item["details"]), ("warning", ["The file is not an SQLite database."]))
        build_archive(path)
        self.assertEqual((await self.check_of("metadata_archive"))["status"], "ok")
        build_archive(path, index=False)
        expected = next(case for case in SCHEMA["usable_check_cases"] if case["name"] == "no index on model_files.sha256")["doctor"]
        self.assert_matches(expected, await self.check_of("metadata_archive"))


class RepairTests(DoctorCase):
    def hashes_of(self):
        return {f"{self.L}/a/one.safetensors": "1" * 64}

    def libraries(self):
        return {row[0] for row in self.sql("SELECT file_path FROM models")}

    async def test_repair_fixes_a_deleted_file_and_a_corrupt_row_and_keeps_the_hashes(self):
        case = endpoint("repair-cache")
        os.remove(f"{self.L}/a/two.safetensors")
        self.sql("UPDATE models SET item = 'not json' WHERE file_path = ?", (f"{self.L}/b/three.safetensors",))
        hashes = self.sql("SELECT * FROM hashes")
        files = snapshot(Path(self.L))
        self.assertEqual((await self.check_of("cache_health"))["actions"][0]["id"], "repair-cache")
        response, body = await self.post(case["request"]["url"])
        self.assertEqual(response.status, case["status"])
        self.assert_matches(case["body"], body, exact=True)
        self.assertNotIn(f"{self.L}/a/two.safetensors", self.libraries())
        item = self.sql("SELECT item FROM models WHERE file_path = ?", (f"{self.L}/b/three.safetensors",))[0][0]
        self.assertIsInstance(json.loads(item), dict)
        self.assertEqual(self.sql("SELECT * FROM hashes"), hashes)
        self.assertEqual(snapshot(Path(self.L)), files)
        self.assertEqual((await self.check_of("cache_health"))["status"], "ok")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM oplog")[0][0], 0)

    async def test_one_library_failing_leaves_the_others_repaired(self):
        case = endpoint("repair-cache when one library fails")
        real = doctor.listable
        with mock.patch.object(doctor, "listable", side_effect=lambda path: path != self.C and real(path)):
            response, body = await self.post(case["request"]["url"])
        self.assertEqual(response.status, case["status"])
        self.assert_matches(case["body"], body)
        self.assertEqual([item["label"] for item in body["repaired"]], ["LoRAs", "Embeddings", "Recipes"])
        self.assertIn(self.C, body["failures"][0]["error"])

    async def test_nothing_rebuilt_is_a_500_with_both_lists(self):
        case = endpoint("repair-cache when nothing could be rebuilt")
        readonly = sqlite3.OperationalError("attempt to write a readonly database")
        with mock.patch("manager.core.service.scan_library", side_effect=readonly), mock.patch.object(self.context.recipes, "scan_sync", side_effect=readonly):
            response, body = await self.post(case["request"]["url"])
        self.assertEqual(response.status, case["status"])
        self.assert_matches(case["body"], body)
        self.assertEqual([item["label"] for item in body["failures"]], ["LoRAs", "Checkpoints", "Embeddings", "Recipes"])
        self.assertEqual(body["error"], body["failures"][0]["error"])

    async def test_two_parallel_requests_run_one_rebuild(self):
        original = self.context.library.scan
        with mock.patch.object(self.context.library, "scan", side_effect=original) as scan:
            first, second = await asyncio.gather(self.post("doctor/repair-cache"), self.post("doctor/repair-cache"))
        self.assertEqual(scan.call_count, 3)
        self.assertEqual(first[1], second[1])

    async def test_foreign_pages_and_get_forms_are_refused(self):
        self.checkpoint()
        before = snapshot(self.tmp)
        for route in ("repair-cache", "resolve-filename-conflicts", "export-bundle"):
            response, body = await self.post(f"doctor/{route}", headers=FOREIGN)
            self.assertEqual(response.status, 403, route)
            self.assert_matches(endpoint("repair-cache from a foreign page")["body"], body)
            case = endpoint("GET forms of the POST routes do not exist")
            response, body = await self.call("GET", f"/api/lm/doctor/{route}")
            self.assertEqual(response.status, case["status"])
            self.assert_matches(case["body"], body)
        self.assertEqual(snapshot(self.tmp), before)


class RenameCase(DoctorCase):
    """A conflict case of conflict_cases.json as the library; `case` names it."""

    case = "two folders"
    models = ()
    checkpoints = ()

    def root_of(self, path: str, entry) -> str:
        if path.startswith("{C}/"):
            return f"{self.C}/{path[4:]}"
        if path.startswith("{E}/"):
            return f"{self.E}/{path[4:]}"
        if isinstance(entry, dict) and entry.get("library") == "other":
            return f"{self.O}/{path}"
        return f"{self.L}/{path}"

    def build(self):
        self.entries = conflict(self.case)["before"]
        for path, entry in self.entries.items():
            full = self.root_of(path, entry)
            if path.endswith(MODEL_EXTENSIONS):
                self.write(full, entry.get("content", f"bytes of {path}").encode())
            elif isinstance(entry, dict):
                self.write(full, json.dumps(entry).encode())
            else:
                self.write(full, entry.encode())

    def hashes_of(self):
        return {self.root_of(path, entry): entry["sha256"] for path, entry in self.entries.items() if path.endswith(MODEL_EXTENSIONS) and entry["sha256"]}

    async def setup_settings(self):
        if any(isinstance(entry, dict) and entry.get("library") == "other" for entry in self.entries.values()):
            await self.settings(enable_other_models=True, enabled_other_sub_types=["upscaler"])

    def files(self) -> list[str]:
        found = []
        for base, prefix in ((self.L, ""), (self.C, "{C}/"), (self.E, "{E}/"), (self.O, "{O}/")):
            found += [prefix + path for path in snapshot(Path(base))]
        return sorted(found)

    async def resolve(self):
        response, body = await self.post("doctor/resolve-filename-conflicts")
        self.assertEqual(response.status, 200, body)
        return body


class TwoFolderRenameTests(RenameCase):
    async def test_the_first_keeps_its_name_and_the_second_gets_the_hash_suffix(self):
        case, item = conflict("two folders"), endpoint("resolve-filename-conflicts")
        body = await self.resolve()
        self.assert_matches(json.loads(json.dumps(item["body"]).replace("{L}", self.L)), body, exact=True)
        self.assertEqual(self.files(), sorted(case["after"]))
        for path, data in case["sidecar_after"].items():
            self.assert_matches(data, json.loads(Path(f"{self.L}/{path}").read_text(encoding="utf-8")))
        row = self.sql("SELECT op, model_type, summary FROM oplog ORDER BY id DESC LIMIT 1")[0]
        self.assertEqual((row[0], row[1], json.loads(row[2])), (case["oplog"]["op"], None, case["oplog"]["summary"]))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM models WHERE file_path = ?", (f"{self.L}/b/style-9f2c.safetensors",))[0][0], 1)
        self.assertEqual((await self.check_of("filename_conflicts"))["status"], "ok")

    async def test_full_syntax_is_a_no_op(self):
        case = endpoint("resolve-filename-conflicts with full syntax is a no-op")
        await self.settings(lora_syntax_format="full")
        before = self.files()
        response, body = await self.post("doctor/resolve-filename-conflicts")
        self.assertEqual(body, case["body_exact"])
        self.assertEqual(self.files(), before)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM oplog")[0][0], 0)

    async def test_a_held_lane_answers_busy(self):
        self.context.fileops.lane_seconds = 0.05
        lock = self.context.library._locks.setdefault("loras", asyncio.Lock())
        async with lock:
            response, body = await self.post("doctor/resolve-filename-conflicts")
        self.assertEqual((response.status, body["code"]), (409, "busy"))


class CaseOnlyRenameTests(RenameCase):
    case = "case-only difference counts as the same stem"

    async def test_case_only_stems_are_one_group(self):
        await self.resolve()
        self.assertEqual(self.files(), sorted(conflict(self.case)["after"]))


class TakenSuffixRenameTests(RenameCase):
    case = "the 4-character suffix is taken"

    async def test_a_longer_suffix_is_tried(self):
        await self.resolve()
        self.assertEqual(self.files(), sorted(conflict(self.case)["after"]))


class UnhashedRenameTests(RenameCase):
    case = "a member without a hash is hashed first"

    async def test_the_member_is_hashed_first(self):
        sha = hashlib.sha256(b"moobox-test-bytes").hexdigest()
        body = await self.resolve()
        new = f"{self.L}/b/style-{sha[:4]}.safetensors"
        self.assertEqual(body["renamed"][0]["new_path"], new)
        self.assertEqual(json.loads(Path(f"{self.L}/b/style-{sha[:4]}.metadata.json").read_text(encoding="utf-8"))["sha256"], sha)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM hashes WHERE sha256 = ?", (sha,))[0][0], 1)


class ThreeMemberRenameTests(RenameCase):
    case = "three members: the first by root order and folder keeps its name"

    async def test_folder_order_decides(self):
        body = await self.resolve()
        self.assertEqual(body["count"], conflict(self.case)["answer"]["count"])
        self.assertEqual(self.files(), sorted(conflict(self.case)["after"]))


class FailingMemberRenameTests(RenameCase):
    case = "a failing member does not stop the run"

    async def test_the_run_goes_on(self):
        locked = f"{self.L}/b/style.safetensors"

        def hook(source, target):
            if source == locked:
                raise PermissionError(13, "The file is in use")
        fsops.rename_hook = hook
        self.addCleanup(setattr, fsops, "rename_hook", None)
        body = await self.resolve()
        expected = conflict(self.case)
        self.assert_matches(json.loads(json.dumps(expected["answer"]).replace("{L}", self.L)), body)
        self.assertEqual(self.files(), sorted(expected["after"]))
        summary = json.loads(self.sql("SELECT summary FROM oplog ORDER BY id DESC LIMIT 1")[0][0])
        self.assertEqual(summary, {"total": 3, "ok": 1, "failed": 1, "skipped": 1})


class OtherLibraryRenameTests(RenameCase):
    case = "same stem in another library is no conflict"

    async def test_no_conflict_across_libraries(self):
        body = await self.resolve()
        self.assertEqual(body["count"], 0)
        self.assertEqual(self.files(), sorted(conflict(self.case)["after"]))


class LoraOnlyRenameTests(RenameCase):
    case = "only LoRA duplicates are renamed"

    async def test_other_libraries_stay_and_the_count_matches_the_check(self):
        counts = (await self.check_of("filename_conflicts"))["details"][0]
        body = await self.resolve()
        self.assertEqual(body["count"], conflict(self.case)["answer"]["count"])
        self.assertEqual(body["count"], counts["total_conflict_files"] - counts["conflict_groups"])
        self.assertEqual(self.files(), sorted(conflict(self.case)["after"]))


class BundleTests(DoctorCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        planted = BUNDLE["setup"]["settings"]
        await self.settings(**planted)
        self.doctor.home_dir = BUNDLE["setup"]["home"]

    def unpack(self, data):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertTrue(all(info.compress_type == zipfile.ZIP_DEFLATED for info in archive.infolist()))
            return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}

    async def export(self, body):
        response = await self.client.post("/api/lm/doctor/export-bundle", json=body, headers=UI)
        return response, await response.read()

    async def test_members_headers_and_no_secret(self):
        case = endpoint("export-bundle")
        report = await self.report()
        logger = logging.getLogger("manager.doctor_test")
        for line in BUNDLE["setup"]["log_lines"]:
            logger.warning(line.replace("D:/models/loras", self.L))
        self.checkpoint()
        before = snapshot(self.folder)
        body = {**case["request"]["body"], "summary": report["summary"], "diagnostics": report["diagnostics"], "client_context": BUNDLE["request"]["client_context"]}
        response, data = await self.export(body)
        self.assertEqual(response.status, 200, data[:300])
        for key, value in case["headers"].items():
            self.assertEqual(response.headers[key], value)
        self.assertRegex(response.headers["Content-Disposition"], case["header_matches"]["Content-Disposition"])
        members = self.unpack(data)
        self.assertEqual(list(members), BUNDLE["members"])
        everything = "\n".join(members.values())
        for text in [*BUNDLE["must_not_appear_anywhere_in_the_zip"][:-1], self.L, self.C]:
            self.assertNotIn(text, everything)
        for name, texts in BUNDLE["must_appear"].items():
            for text in texts:
                self.assertIn(text, members[name], name)
        stored = json.loads(members["settings.json"])
        self.assertTrue(set(BUNDLE["settings_json_absent_keys"]).isdisjoint(stored))
        self.assertEqual(json.loads(members["report.json"])["summary"], report["summary"])
        self.assertEqual(json.loads(members["client.json"])["client_context"]["url"], "http://127.0.0.1:8188/lm-ui/doctor")
        self.assertEqual(json.loads(members["environment.json"])["app_version"], VERSION)
        self.assertNotIn(self.L, members["library.json"])
        self.assertEqual(snapshot(self.folder), before)

    async def test_bodies(self):
        response, data = await self.export({})
        self.assertEqual(response.status, endpoint("export-bundle with an empty object")["status"])
        self.assertEqual(json.loads(self.unpack(data)["report.json"]), {"summary": {}, "diagnostics": []})
        case = endpoint("export-bundle with a list body")
        response, body = await self.post("doctor/export-bundle", case["request"]["body"])
        self.assertEqual(response.status, case["status"])
        self.assert_matches(case["body"], body)
        response, body = await self.post("doctor/export-bundle", {"summary": []})
        self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        case = endpoint("export-bundle larger than 1 MiB")
        response, body = await self.post("doctor/export-bundle", {"frontend_logs": ["x" * int(1.2 * 1024 * 1024)]})
        self.assertEqual(response.status, case["status"])
        self.assert_matches(case["body"], body)

    async def test_client_logs_are_cut(self):
        limits = BUNDLE["limits"]
        logs = [f"entry {index} " + "y" * 3000 for index in range(limits["client_log_entries"] + 50)]
        response, data = await self.export({"frontend_logs": logs})
        client = json.loads(self.unpack(data)["client.json"])
        self.assertEqual(len(client["frontend_logs"]), limits["client_log_entries"])
        self.assertTrue(client["frontend_logs"][0].startswith("entry 50 "))
        self.assertEqual(max(len(entry) for entry in client["frontend_logs"]), limits["client_string_chars"])

    async def test_the_data_and_temporary_folders_are_named(self):
        library = self.doctor.library
        named = dict(self.doctor.named_folders(await library.settings.get()))
        self.assertIn(library.home, named)
        self.assertIn(self.doctor.detail.tmp_dir, named)
        text = doctor.folder_namer(list(named.items()))(f"{self.doctor.detail.tmp_dir}/left.part")
        self.assertRegex(text, r"^<root \d+>/left\.part$")

    def test_the_sanitizer_with_the_fixture_values(self):
        setup = BUNDLE["setup"]
        settings = setup["settings"]
        clean = doctor.sanitizer([settings[key] for key in ("civitai_api_key", "huggingface_api_key", "llm_api_key", "proxy_password", "proxy_username")],
                                 [settings["proxy_host"], *settings["allowed_hosts"]], [(setup["roots"]["loras"][0], "<root 1>"), (setup["home"], "~")])
        text = clean("\n".join(setup["log_lines"]) + "\n" + json.dumps(BUNDLE["request"]["client_context"]) + "\n" + json.dumps(settings) + "\nC:\\Users\\sampleuser\\x")
        for value in BUNDLE["must_not_appear_anywhere_in_the_zip"]:
            self.assertNotIn(value, text)
        for value in BUNDLE["must_appear"]["log.txt"]:
            self.assertIn(value, text)
        self.assertIn("~\\x", text)

    def test_a_host_is_hidden_only_as_a_whole_host_name(self):
        clean = doctor.sanitizer([], ["lan", "Proxy.Internal.Example"], [])
        self.assertEqual(clean("planet lan.party my-lan lan_1 sub.lan"), "planet lan.party my-lan lan_1 sub.lan")
        self.assertEqual(clean("via lan, http://PROXY.internal.example:3128/x and proxy.internal.example."),
                         "via ***, http://***:3128/x and ***.")

    async def test_the_data_and_temporary_folders_outside_home_are_hidden(self):
        library = self.doctor.library
        self.assertFalse(library.home.replace("\\", "/").lower().startswith(BUNDLE["setup"]["home"].lower()))
        logging.getLogger("manager.doctor_test").warning("data %s temp %s", library.home, self.doctor.detail.tmp_dir)
        _, data = await self.export({})
        everything = "\n".join(self.unpack(data).values())
        for folder in (library.home, self.doctor.detail.tmp_dir):
            for form in doctor.path_forms(folder):
                self.assertNotIn(form, everything)
        self.assertRegex(everything, r"data <root \d+> temp <root \d+>")

    def test_the_zip_drops_the_oldest_log_lines_to_fit(self):
        lines = [os.urandom(600).hex() for _ in range(5000)]
        with mock.patch.object(doctor, "ZIP_LIMIT", 1 << 20):
            data = doctor.pack({"log.txt": "", "client.json": "{}"}, lines)
        self.assertLessEqual(len(data), 1 << 20)
        log = zipfile.ZipFile(io.BytesIO(data)).read("log.txt").decode().splitlines()
        self.assertEqual(log[-1], lines[-1])
        self.assertLess(len(log), len(lines))


class LogRingTests(unittest.TestCase):
    def test_keeps_the_last_lines_and_cuts_tracebacks(self):
        logger = logging.getLogger("moobox_ring_test")
        ring = LogRing(size=3)
        logger.addHandler(ring)
        self.addCleanup(logger.removeHandler, ring)
        for index in range(5):
            logger.warning("line %d", index)
        self.assertEqual([line.split(": ", 1)[1] for line in ring.text()], ["line 2", "line 3", "line 4"])
        self.assertRegex(ring.text()[0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ WARNING moobox_ring_test: line 2$")
        try:
            raise ValueError("\n".join(f"part {index}" for index in range(40)))
        except ValueError:
            logger.exception("failed")
        lines = ring.text()[-1].splitlines()
        self.assertEqual(len(lines), 21)
        self.assertTrue(lines[0].endswith("failed"))
        self.assertEqual(lines[1:], [f"part {index}" for index in range(20, 40)])

    def test_one_ring_per_logger(self):
        from manager.core import logring
        logger = logging.getLogger("moobox_ring_once")
        first = logring.install(logger)
        self.addCleanup(logger.removeHandler, first)
        self.assertIs(logring.install(logger), first)
        self.assertEqual(sum(isinstance(handler, LogRing) for handler in logger.handlers), 1)


if __name__ == "__main__":
    unittest.main()
