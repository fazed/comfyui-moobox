"""POST sidecars/migrate with the trees of migration_cases.json, the dry run, relocation and the refusals."""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from library_support import LibraryTestCase, fixture, matches

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import fsops  # noqa: E402
from manager.core.sidecar import ROOT_FILE, root_key  # noqa: E402
from manager.devserver import CONTEXT  # noqa: E402

CASES = {case["name"]: case for case in fixture("migration_cases.json", "sidecars")["cases"]}
FALLBACK = fixture("migration_cases.json", "sidecars")["fallback_read"]
UI = {"X-LM-Client": "lm-ui"}


class MigrationCase(LibraryTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.lib = self.tmp / "loras"
        self.lib.mkdir()
        self.root = self.lib.as_posix()
        await self.start()
        self.context = self.app[CONTEXT]
        self.places = {"{L}": self.root, "{M}": (self.tmp / "central").as_posix(), "{N}": (self.tmp / "central2").as_posix(), "{H}": (self.tmp / "home").as_posix()}
        self.places["{K}"] = f"loras/{root_key(self.root)}"
        self.addCleanup(setattr, fsops, "rename_hook", None)

    def path(self, text: str) -> str:
        for name in ("{K}", "{L}", "{M}", "{N}", "{H}"):
            text = text.replace(name, self.places[name])
        return text

    def text(self, value):
        return json.loads(self.path(json.dumps(value)))

    async def post(self, path, body):
        return await self.call("POST", path, json=body, headers=UI)

    def build(self, tree: dict) -> None:
        for name, value in tree.items():
            path = Path(self.path(value if name == "cache_row_without_file" else name))
            value = "<model>" if name == "cache_row_without_file" else value
            path.parent.mkdir(parents=True, exist_ok=True)
            mtime = None
            if value == "<marker>" or value == "<marker listing {K}>":
                data = json.dumps({"version": 1, "app": "moobox-lm", "roots": {self.places["{K}"]: {"library": "loras", "path": self.root}}}).encode()
            elif isinstance(value, str):
                data = value.encode()
            elif "mtime" in value:
                mtime = value["mtime"] * 1_000_000
                data = json.dumps(value["json"]).encode() if "json" in value else value["bytes"].encode()
            else:
                data = json.dumps(value).encode()
            path.write_bytes(data)
            if mtime:
                os.utime(path, (mtime, mtime))

    def tree(self) -> list[str]:
        """The files of the root and the central folders; the root file is left out (test_manager_sidecars checks it)."""
        found = []
        for name in ("{L}", "{M}", "{N}"):
            base = Path(self.places[name])
            if base.exists():
                found += [name + "/" + path.relative_to(base).as_posix() for path in base.rglob("*") if path.is_file() and path.name != ROOT_FILE]
        return sorted(self.path(item) for item in found)

    def state(self) -> tuple:
        """Tree with bytes, the database and the settings file, for the dry run."""
        files = {item: Path(item).read_bytes() for item in self.tree()}
        connection = sqlite3.connect(self.tmp / "user" / "moobox" / "manager.db")
        try:
            rows = [connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in ("models", "hashes", "oplog")]
        finally:
            connection.close()
        return files, rows, (self.tmp / "user" / "moobox" / "settings.json").read_bytes()

    async def prepare(self, case: dict, before: dict | None = None) -> None:
        before = before if before is not None else case.get("before", {})
        self.build(before)
        mode = case.get("mode", "centralized")
        central = self.path(case.get("central", "{M}"))
        response, body = await self.post("/api/lm/settings", {"sidecar_storage_mode": mode, "sidecar_storage_path": central})
        self.assertEqual(response.status, 200, body)
        await self.first_scan()
        await self.service.first_task
        if "cache_row_without_file" in before:
            Path(self.path(before["cache_row_without_file"])).unlink()

    async def migrate(self, request: dict):
        return await self.post("/api/lm/sidecars/migrate", self.text(request))

    def check_result(self, case: dict, response, body) -> None:
        self.assertEqual(response.status, case.get("status", 200), body)
        if "result" in case:
            self.assertIsNone(matches(self.text(case["result"]), body), body)
            self.assertEqual(set(body), {"success", "dry_run", "direction", "models_total", "models_moved", "moved", "skipped", "conflicts", "errors", "error_count", "sidecar_root"})
        if "body" in case:
            self.assertIsNone(matches(self.text(case["body"]), body), body)
        if case.get("body_has_no_key"):
            self.assertNotIn(case["body_has_no_key"], body)

    def check_after(self, case: dict, before: list[str]) -> None:
        after = case.get("after")
        if isinstance(after, str):
            self.assertEqual(self.tree(), before)
            return
        if after is None:
            return
        files = sorted(self.path(item) for item in after if not item.endswith("(empty folder kept)"))
        self.assertEqual(self.tree(), files)
        for item in after:
            if item.endswith("(empty folder kept)"):
                folder = Path(self.path(item.split(" ")[0]))
                self.assertEqual((folder.is_dir(), list(folder.iterdir())), (True, []))
        for name, expected in case.get("sidecar_after", {}).items():
            self.assertIsNone(matches(self.text(expected), json.loads(Path(self.path(name)).read_text(encoding="utf-8"))), name)
        for name, expected in case.get("bytes_after", {}).items():
            self.assertEqual(Path(self.path(name)).read_text(encoding="utf-8"), expected)


class MigrationTests(MigrationCase):
    async def run_case(self, name: str):
        case = CASES[name]
        await self.prepare(case)
        before = self.tree()
        response, body = await self.migrate(case["request"])
        self.check_result(case, response, body)
        self.check_after(case, before)
        return case, body

    async def test_plain_move(self):
        case, _ = await self.run_case("to_centralized, plain move")
        for path, expected in case["list_after"].items():
            row = await self.service.read(lambda c: c.execute("SELECT preview_path FROM models WHERE file_path = ?", (self.path(path),)).fetchone())
            self.assertEqual(row["preview_path"], self.path(expected["preview_path"]))
        _, log = await self.get("/api/lm/operations?op=sidecar_migration")
        self.assertEqual([entry["op"] for entry in log["entries"]], [case["oplog"]["op"]])
        self.assertEqual(log["entries"][0]["summary"]["moved"], 4)

    async def test_dry_run_changes_nothing_and_counts_the_real_run(self):
        case = CASES["the same request as a dry run"]
        await self.prepare(case, CASES["to_centralized, plain move"]["before"])
        before = self.state()
        response, body = await self.migrate(case["request"])
        self.check_result(case, response, body)
        self.assertEqual(self.state(), before)
        _, status = await self.get("/api/lm/sidecars/migrate/status")
        self.assertEqual(status["progress"], {"status": "completed", "total": 0, "processed": 0, "moved": 0, "skipped": 0, "conflicts": 0, "errors": 0, "current": ""})
        _, log = await self.get("/api/lm/operations?op=sidecar_migration")
        self.assertEqual(log["entries"], [])
        _, real = await self.migrate({"direction": "to_centralized"})
        self.assertEqual({key: real[key] for key in ("models_total", "moved", "conflicts", "skipped")}, {key: body[key] for key in ("models_total", "moved", "conflicts", "skipped")})

    async def test_conflict_merges_into_the_later_sidecar(self):
        await self.run_case("conflict: the later sidecar is the base and missing keys are merged")

    async def test_unreadable_loser_is_kept(self):
        await self.run_case("conflict: an unreadable file loses and is kept under another name")

    async def test_both_unreadable_is_an_error(self):
        await self.run_case("conflict: both unreadable is an error for the model")

    async def test_preview_conflict(self):
        await self.run_case("conflict of previews: the later file stays")

    async def test_missing_model_is_skipped(self):
        # Saving the centralized mode writes the marker; the fixture's tree leaves it out.
        case = CASES["a cached model whose file is gone is skipped"]
        CASES[case["name"]] = {**case, "after": [*case["after"], "{M}/moobox-sidecars.json"]}
        try:
            await self.run_case(case["name"])
        finally:
            CASES[case["name"]] = case

    async def test_one_failure_and_a_second_run(self):
        case = CASES["one model fails, the others move; HTTP 400 with the full result"]

        def hook(source, target):
            if source.replace("\\", "/").endswith("/a.metadata.json"):
                raise PermissionError(13, "Permission denied")
        fsops.rename_hook = hook
        await self.run_case(case["name"])
        fsops.rename_hook = None
        response, body = await self.migrate(case["then"]["request"])
        self.assertEqual(response.status, case["then"]["status"], body)
        self.assertIsNone(matches(case["then"]["result"], body), body)

    async def test_case_different_suffix_and_cross_volume_copy(self):
        self.build({"{L}/a.safetensors": "<model>", "{L}/a.Preview.PNG": "<img>", "{L}/a.metadata.json": {}})
        await self.prepare({"mode": "centralized"}, {})

        def cross(source, target):
            if not os.path.basename(source).startswith("."):
                raise OSError(18, "Invalid cross-device link")
        fsops.rename_hook = cross
        response, body = await self.migrate({"direction": "to_centralized"})
        self.assertEqual((response.status, body["moved"]), (200, 2), body)
        self.assertEqual(self.tree(), sorted(self.path(item) for item in ["{L}/a.safetensors", "{M}/moobox-sidecars.json", "{M}/{K}/a.Preview.PNG", "{M}/{K}/a.metadata.json"]))

    async def test_to_alongside_reports_orphans(self):
        await self.run_case("to_alongside")

    async def test_to_alongside_removes_emptied_folders(self):
        await self.run_case("to_alongside removes emptied mirror folders")

    async def test_nothing_to_move(self):
        await self.run_case("nothing to move")

    async def test_refusals(self):
        for name in ("relocate_root without old_root", "relocate_root from a folder without a marker", "relocate_root from a library root", "direction against the saved mode", "unknown direction"):
            with self.subTest(name):
                case = CASES[name]
                Path(self.places["{H}"], "Documents").mkdir(parents=True, exist_ok=True)
                response, body = await self.post("/api/lm/settings", {"sidecar_storage_mode": case["mode"], "sidecar_storage_path": self.places["{M}"]})
                before = self.tree()
                response, body = await self.migrate(case["request"])
                self.check_result(case, response, body)
                self.assertEqual(self.tree(), before)
        response, body = await self.migrate({"direction": "to_centralized", "dry_run": "yes"})
        self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))


class RelocateTests(MigrationCase):
    async def test_whole_folder_rename(self):
        case = CASES["relocate_root on one volume renames the folders"]
        await self.prepare(case)
        response, body = await self.migrate(case["request"])
        self.check_result(case, response, body)
        self.check_after(case, [])
        row = await self.service.read(lambda c: c.execute("SELECT preview_path FROM models").fetchone())
        self.assertEqual(row["preview_path"], self.path("{N}/{K}/a.jpeg"))

    async def test_a_root_file_key_is_relocated(self):
        self.places["{K}"] = "loras/shared-key"
        Path(self.root, ROOT_FILE).write_text(json.dumps({"app": "moobox-lm", "key": "shared-key"}), encoding="utf-8")
        await self.test_whole_folder_rename()

    async def test_file_by_file_merge(self):
        case = CASES["relocate_root on one volume renames the folders"]
        self.build({"{N}/{K}/a.metadata.json": {"mtime": 1, "json": {"tags": ["t"]}}})
        await self.prepare(case)
        response, body = await self.migrate(case["request"])
        self.assertEqual((response.status, body["conflicts"], body["moved"]), (200, 1, 2), body)
        self.assertEqual(json.loads(Path(self.path("{N}/{K}/a.metadata.json")).read_text(encoding="utf-8"))["tags"], ["t"])
        self.assertTrue(Path(self.path("{M}/notes.txt")).exists())
        self.assertFalse(Path(self.path("{M}/moobox-sidecars.json")).exists())


class BusyTests(MigrationCase):
    async def test_a_second_run_and_a_held_lane(self):
        self.build({"{L}/a.safetensors": "<model>", "{L}/a.metadata.json": {}, "{L}/b.safetensors": "<model>"})
        await self.prepare({"mode": "centralized"}, {})
        service = self.context.sidecars
        held, reached = asyncio.Event(), asyncio.Event()
        loop = asyncio.get_running_loop()

        def hook(processed):
            loop.call_soon_threadsafe(reached.set)
            asyncio.run_coroutine_threadsafe(held.wait(), loop).result(15)
        service.step_hook = hook
        first = asyncio.create_task(self.migrate({"direction": "to_centralized"}))
        await asyncio.wait_for(reached.wait(), 15)
        response, body = await self.migrate(CASES["a second run while one is held"]["request"])
        self.assertEqual((response.status, body["code"]), (409, "busy"))
        service.step_hook = None
        held.set()
        response, _ = await first
        self.assertEqual(response.status, 200)
        self.context.fileops.lane_seconds = 0.2
        lock = self.service._locks.setdefault("loras", asyncio.Lock())
        async with lock:
            response, body = await self.migrate({"direction": "to_centralized"})
        self.assertEqual((response.status, body["code"]), (409, "busy"))
        _, status = await self.get("/api/lm/sidecars/migrate/status")
        self.assertFalse(status["running"])


class FallbackFixtureTests(MigrationCase):
    async def test_fallback_read_cases(self):
        first, edit, alongside = FALLBACK
        await self.prepare({"mode": first["mode"]}, first["tree"])
        for path, expected in first["list"].items():
            row = await self.service.read(lambda c: c.execute("SELECT model_name, preview_path FROM models WHERE file_path = ?", (self.path(path),)).fetchone())
            self.assertEqual(dict(row), self.text(expected))
        response, body = await self.post(f"/api/{edit['request']['url']}".replace("/api/", "/api/lm/"), self.text(edit["request"]["body"]))
        self.assertEqual(response.status, 200, body)
        for name, expected in edit["tree_after"].items():
            self.assertIsNone(matches(self.text(expected), json.loads(Path(self.path(name)).read_text(encoding="utf-8"))), name)
        self.assertNotIn("notes", json.loads(Path(self.path("{L}/a.metadata.json")).read_text(encoding="utf-8")))

    async def test_alongside_never_reads_the_central_folder(self):
        case = FALLBACK[2]
        await self.prepare({"mode": case["mode"]}, case["tree"])
        row = await self.service.read(lambda c: c.execute("SELECT model_name FROM models").fetchone())
        self.assertEqual(row["model_name"], case["list"]["{L}/a.safetensors"]["model_name"])


if __name__ == "__main__":
    unittest.main()
