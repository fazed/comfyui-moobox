"""The snapshot file, download now, restore with its validation, the automatic snapshots and the backup folder."""
import asyncio
import calendar
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import time
import zipfile
from pathlib import Path
from unittest import mock

from aiohttp import FormData
from PIL import Image

from library_support import LibraryTestCase, fixture, matches
from wait_support import until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import backupfiles, backups  # noqa: E402
from manager.core.db import SCHEMA_VERSION  # noqa: E402
from manager.core.download import DownloadService, Live  # noqa: E402
from manager.devserver import CONTEXT  # noqa: E402
from manager.http import backup_routes  # noqa: E402

ENDPOINTS = fixture("endpoint_cases.json", "backups")
INVALID = fixture("invalid_archives.json", "backups")["cases"]
MANIFEST = fixture("manifest.json", "backups")
RESTORE = fixture("restore_cases.json", "backups")["cases"]
UI = {"X-LM-Client": "lm-ui"}
FOREIGN = {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"}
START = 1796112000
SHA_A = "a" * 64


def case(name, group="cases"):
    return next(item for item in ENDPOINTS[group] if item["name"] == name)


def restore_case(name):
    return next(item for item in RESTORE if item["name"] == name)


def entry(path, kind, data):
    return {"path": path, "kind": kind, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def build_zip(members, manifest=None, encrypted=False):
    """A zip of `members` (name -> bytes, in order; a list of pairs allows duplicates) with `manifest` as manifest.json unless it is None."""
    buffer = io.BytesIO()
    pairs = list(members.items()) if isinstance(members, dict) else members
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if manifest is not None:
            archive.writestr("manifest.json", manifest if isinstance(manifest, bytes) else json.dumps(manifest))
        for name, data in pairs:
            archive.writestr(name, data)
        if encrypted:
            # zipfile cannot encrypt; the "encrypted" bit of every central directory entry is what a reader sees first.
            for info in archive.filelist:
                info.flag_bits |= 0x1
    return buffer.getvalue()


def unpack(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def state_db(path, script, rows=()):
    connection = sqlite3.connect(path)
    connection.executescript(script)
    for sql, values in rows:
        connection.execute(sql, values)
    connection.commit()
    connection.close()
    return Path(path).read_bytes()


class BackupCase(LibraryTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.context = self.app[CONTEXT]
        self.backups = self.context.backups
        self.user = (self.tmp / "user").as_posix()
        self.folder = f"{self.user}/moobox"
        self.backup_dir = f"{self.folder}/backups"
        self.db = f"{self.folder}/manager.db"
        await self.first_scan()
        # first_scan only waits for the loras page; a restore is refused with 409 while anything the start-up began is still running.
        await until(lambda: self.backups.active() is None)

    def expand(self, value):
        return json.loads(json.dumps(value).replace("{B}", self.backup_dir).replace("{U}", self.user))

    async def post(self, path, body=None, headers=None):
        return await self.call("POST", path, json=body if body is not None else {}, headers={**UI, **(headers or {})})

    async def settings(self, **values):
        response, body = await self.post("/api/lm/settings", values)
        self.assertEqual(response.status, 200, body)

    async def export(self):
        response = await self.client.post("/api/lm/backup/export", headers=UI)
        data = await response.read()
        self.assertEqual(response.status, 200, data[:200])
        return response, data

    async def restore(self, data, headers=None, field="archive", busy_ok=False):
        """Import the archive. A restore ends with a rescan of its own that can begin a moment later, and one asked for meanwhile is refused with
        409; unless the test is about that refusal (`busy_ok`), the import is asked again until it is accepted."""
        async def attempt():
            form = FormData()
            form.add_field(field, data, filename="backup.zip", content_type="application/zip")
            response = await self.client.post("/api/lm/backup/import", data=form, headers={**UI, **(headers or {})})
            return response, await response.json(content_type=None)
        response, body = await attempt()
        deadline = time.monotonic() + 30
        while not busy_ok and response.status == 409 and body.get("code") == "busy" and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
            response, body = await attempt()
        return response, body

    def sql(self, statement, values=()):
        connection = sqlite3.connect(self.db)
        try:
            rows = connection.execute(statement, values).fetchall()
            connection.commit()
            return rows
        finally:
            connection.close()

    def add_usage(self, sha, count):
        self.sql("INSERT INTO usage (library, sha256, count) VALUES ('loras', ?, ?) ON CONFLICT DO UPDATE SET count = excluded.count", (sha, count))

    def set_history(self, count):
        self.sql("DELETE FROM dl_history")
        for index in range(count):
            self.sql("INSERT INTO dl_history (download_id, status, added_at, completed_at) VALUES (?, 'completed', 1, 2)", (f"d{index}",))

    def write_theme(self, name, text):
        os.makedirs(self.context.themes_dir, exist_ok=True)
        Path(self.context.themes_dir, name).write_text(text, encoding="utf-8")

    def themes(self):
        folder = Path(self.context.themes_dir)
        return {path.name: path.read_text(encoding="utf-8") for path in folder.iterdir()} if folder.is_dir() else {}

    def stored_settings(self):
        path = Path(self.folder, "settings.json")
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def fingerprint(self):
        """Settings file bytes, the rows of the state tables and the theme files; what an invalid archive must leave unchanged.
        The tables a scan writes (library_state and the model cache) are left out: a restore never writes them."""
        connection = sqlite3.connect(self.db)
        try:
            dump = {table: sorted(connection.execute(f"SELECT * FROM {table}").fetchall(), key=repr) for table in backups.STATE_TABLES}
        finally:
            connection.close()
        settings = Path(self.folder, "settings.json")
        return settings.read_bytes() if settings.exists() else None, dump, self.themes()

    def snapshot_names(self):
        return sorted(os.listdir(self.backup_dir)) if os.path.isdir(self.backup_dir) else []

    async def valid_archive(self):
        await self.settings(blur_mature_content=False)
        _, data = await self.export()
        return data


class StatusTests(BackupCase):
    async def test_status_of_an_empty_folder(self):
        expected = case("status of an empty folder")
        response, body = await self.get("/api/lm/backup/status")
        self.assertEqual((response.status, body), (expected["status"], self.expand(expected["body_exact"])))

    async def test_status_lists_newest_first_and_ignores_foreign_files(self):
        expected = self.expand(case("status lists newest first and ignores foreign files"))
        for path, spec in expected["setup"]["files"].items():
            os.makedirs(os.path.dirname(path), exist_ok=True)
            Path(path).write_bytes(b"x" * spec["size"])
            os.utime(path, (spec["mtime"], spec["mtime"]))
        with mock.patch.object(zipfile, "ZipFile", side_effect=AssertionError("B1 opened a zip")):
            response, body = await self.get("/api/lm/backup/status")
        self.assertEqual(response.status, 200)
        self.assertIsNone(matches(expected["body"], body), body)
        self.assertTrue(os.path.exists(f"{self.backup_dir}/notes.txt"))


class ExportTests(BackupCase):
    async def test_export(self):
        expected = case("export")
        self.add_usage(SHA_A, 5)
        await self.settings(civitai_api_key="TESTKEY-OLD")
        response, data = await self.export()
        for name, value in expected["headers"].items():
            self.assertEqual(response.headers[name], value)
        self.assertRegex(response.headers["Content-Disposition"], expected["header_matches"]["Content-Disposition"])
        members = unpack(data)
        self.assertEqual(sorted(members), sorted(expected["zip_members_exact"]))
        manifest = json.loads(members["manifest.json"])
        self.assertEqual((manifest["app"], manifest["manifest_version"], manifest["snapshot_type"], manifest["schema_version"]), ("moobox-lm", 3, "manual", SCHEMA_VERSION))
        for item in manifest["files"]:
            self.assertEqual((item["size"], item["sha256"]), (len(members[item["path"]]), hashlib.sha256(members[item["path"]]).hexdigest()))
        self.assertEqual(json.loads(members["settings.json"])["civitai_api_key"], "TESTKEY-OLD")
        copy = self.tmp / "state.db"
        copy.write_bytes(members["state.db"])
        connection = sqlite3.connect(copy)
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
        usage = connection.execute("SELECT sha256, count FROM usage").fetchall()
        connection.close()
        self.assertEqual(tables, set(MANIFEST["state_tables"]))
        self.assertFalse(tables & set(MANIFEST["never_in_state_db"]))
        self.assertEqual(usage, [(SHA_A, 5)])
        self.assertEqual(self.snapshot_names(), [])
        # The route removes the snapshot right after the last byte, which the client can read before that happens.
        await until(lambda: not [name for name in os.listdir(f"{self.folder}/tmp") if name.endswith(".zip") or name.endswith(".tmp")])

    async def test_themes_are_included(self):
        self.write_theme("night.css", ":root{}")
        self.write_theme("notes.txt", "x")
        _, data = await self.export()
        self.assertEqual(unpack(data)["themes/night.css"], b":root{}")
        self.assertNotIn("themes/notes.txt", unpack(data))

    async def test_export_is_a_consistent_copy_while_a_writer_is_active(self):
        writer = sqlite3.connect(self.db, timeout=10)
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO usage (library, sha256, count) VALUES ('loras', ?, 1)", ("c" * 64,))
        try:
            _, data = await self.export()
        finally:
            writer.commit()
            writer.close()
        copy = self.tmp / "state.db"
        copy.write_bytes(unpack(data)["state.db"])
        connection = sqlite3.connect(copy)
        self.assertEqual(connection.execute("PRAGMA quick_check").fetchone()[0], "ok")
        self.assertEqual(connection.execute("SELECT COUNT(*) FROM usage").fetchone()[0], 0)
        connection.close()

    async def test_export_is_post_only(self):
        expected = case("export is POST only")
        response, body = await self.get("/api/lm/backup/export")
        self.assertEqual((response.status, body["code"]), (expected["status"], expected["body"]["code"]))

    async def test_export_with_nothing_to_back_up(self):
        expected = case("export with nothing to back up")
        # The first scan stores a setting when it ends, which would land in the patched path; let it end first.
        await self.context.library.first_task
        # The open database cannot be deleted on Windows; the service is pointed at files that do not exist instead.
        self.backups.database = (self.tmp / "absent.db").as_posix()
        with mock.patch.object(self.context.settings, "path", (self.tmp / "absent.json").as_posix()):
            response, body = await self.post("/api/lm/backup/export")
        self.assertEqual(response.status, expected["status"])
        self.assertIsNone(matches(expected["body"], body), body)

    async def test_cross_site_posts_are_blocked(self):
        for path in ("/api/lm/backup/export", "/api/lm/backup/open-location"):
            response, body = await self.call("POST", path, json={}, headers=FOREIGN)
            self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"), path)
        response, body = await self.restore(b"x", headers=FOREIGN)
        self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"))
        self.assertEqual(self.snapshot_names(), [])

    async def test_open_location(self):
        launched = []
        locations = self.context.detail.locations
        locations.platform = "darwin"
        locations.launcher = lambda action, path, platform: launched.append([action, path])
        self.context.detail.peer_of = lambda request: "192.168.1.20"
        expected = self.expand(case("open-location from another computer"))
        response, body = await self.post("/api/lm/backup/open-location")
        self.assertEqual((response.status, body), (200, expected["body_exact"]))
        self.context.detail.peer_of = lambda request: "127.0.0.1"
        expected = self.expand(case("open-location on this computer"))
        response, body = await self.post("/api/lm/backup/open-location")
        self.assertEqual((response.status, body, launched), (200, expected["body_exact"], [expected["launched"]]))


class RestoreTests(BackupCase):
    async def test_round_trip(self):
        rule = restore_case("round trip")
        before = rule["at_export"]
        await self.settings(**before["settings"])
        for row in before["usage"]:
            self.add_usage(row["sha256"], row["count"])
        self.set_history(before["dl_history"])
        for name, text in before["themes"].items():
            self.write_theme(name, text)
        _, data = await self.export()
        changed = rule["changed_before_import"]
        await self.settings(**changed["settings"])
        for row in changed["usage"]:
            self.add_usage(row["sha256"], row["count"])
        self.set_history(changed["dl_history"])
        for name, text in changed["themes"].items():
            self.write_theme(name, text)
        models = self.sql("SELECT id, file_path FROM models ORDER BY id")
        self.assertTrue(models)
        self.sql("INSERT INTO dl_queue (download_id, status, added_at) VALUES ('q1', 'paused', 1)")

        response, body = await self.restore(data)
        expected = case("import")
        self.assertEqual(response.status, expected["status"], body)
        self.assertIsNone(matches(expected["body"], body), body)
        self.assertRegex(body["safety_snapshot"], expected["body_matches"]["safety_snapshot"])
        self.assertIn(body["safety_snapshot"], self.snapshot_names())

        after = rule["after_import"]
        _, current = await self.get("/api/lm/settings")
        for key, value in after["settings"].items():
            if key == "civitai_api_key":
                self.assertEqual(self.stored_settings()[key], value)
            else:
                self.assertEqual(current["settings"][key], value, key)
        self.assertEqual(self.sql("SELECT sha256, count FROM usage"), [(row["sha256"], row["count"]) for row in after["usage"]])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM dl_history")[0][0], after["dl_history"])
        self.assertEqual(self.themes(), after["themes"])
        self.assertEqual(self.sql("SELECT id, file_path FROM models ORDER BY id"), models)
        self.assertEqual(self.sql("SELECT download_id FROM dl_queue"), [("q1",)])
        self.assertEqual(self.sql("SELECT op FROM oplog ORDER BY id DESC LIMIT 1")[0][0], after["oplog_newest"]["op"])
        with zipfile.ZipFile(f"{self.backup_dir}/{body['safety_snapshot']}") as archive:
            self.assertEqual(json.loads(archive.read("settings.json"))["civitai_api_key"], "TESTKEY-NEW")

    async def test_the_sidecar_storage_keys_are_not_restored(self):
        rule = restore_case("the sidecar storage keys are not restored")
        await self.settings(**rule["at_export"]["settings"])
        _, data = await self.export()
        central = (self.tmp / "meta").as_posix()
        await self.settings(sidecar_storage_mode="centralized", sidecar_storage_path=central)
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        stored = self.stored_settings()
        self.assertEqual((stored["sidecar_storage_mode"], stored["sidecar_storage_path"]), ("centralized", central))

    async def archive_with(self, settings=None, state=None, valid=None):
        """A valid export with its settings or state member replaced and the manifest corrected."""
        members = unpack(valid or await self.valid_archive())
        manifest = json.loads(members.pop("manifest.json"))
        if settings is not None:
            members["settings.json"] = json.dumps(settings).encode()
        if state is not None:
            members["state.db"] = state
        manifest["files"] = [entry(name, item["kind"], members[name]) for item in manifest["files"] for name in [item["path"]]]
        return build_zip(members, manifest), manifest

    async def test_unknown_and_invalid_keys_are_dropped(self):
        rule = restore_case("unknown and invalid settings keys of the backup are dropped")
        await self.settings(download_queue_max_concurrent=3)
        data, _ = await self.archive_with(settings=rule["backup_settings"])
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        stored = self.stored_settings()
        self.assertEqual(stored["blur_mature_content"], False)
        for key in rule["after_import"]["settings_absent"]:
            self.assertNotIn(key, stored)
        self.assertEqual(stored["download_queue_max_concurrent"], 3)

    async def test_older_schema_columns_take_their_default(self):
        rule = restore_case("older schema: columns the backup lacks take their default")
        missing = rule["backup_state"]["dl_history_columns_missing"]
        script = ("CREATE TABLE dl_history (id INTEGER PRIMARY KEY AUTOINCREMENT, download_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL, "
                  "added_at REAL NOT NULL, completed_at REAL NOT NULL);")
        state = state_db(self.tmp / "old.db", script, [("INSERT INTO dl_history (download_id, status, added_at, completed_at) VALUES ('old', 'completed', 1, 2)", ())])
        valid = await self.valid_archive()
        members = unpack(valid)
        manifest = json.loads(members.pop("manifest.json"))
        members["state.db"] = state
        manifest["schema_version"] = rule["backup_state"]["schema_version"]
        manifest["files"] = [entry(item["path"], item["kind"], members[item["path"]]) for item in manifest["files"]]
        self.sql("INSERT INTO dl_history (download_id, status, added_at, completed_at, source_params) VALUES ('new', 'completed', 1, 2, '{}')")
        response, body = await self.restore(build_zip(members, manifest))
        self.assertEqual(response.status, 200, body)
        self.assertEqual(self.sql(f"SELECT download_id, {', '.join(missing)} FROM dl_history"), [("old", None, None, None)])

    async def test_a_table_missing_from_the_backup_is_left_alone(self):
        rule = restore_case("a table missing from state.db is left as it is")
        self.assertEqual(rule["backup_state"]["tables"], ["usage", "kv"])
        state = state_db(self.tmp / "part.db", "CREATE TABLE usage (library TEXT, sha256 TEXT, count INTEGER); CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT);",
                         [("INSERT INTO usage VALUES ('loras', ?, 7)", (SHA_A,)), ("INSERT INTO kv VALUES ('dl_paused', '1')", ())])
        data, _ = await self.archive_with(state=state)
        self.set_history(3)
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM dl_history")[0][0], 3)
        self.assertEqual(self.sql("SELECT sha256, count FROM usage"), [(SHA_A, 7)])
        self.assertEqual(self.sql("SELECT value FROM kv WHERE key = 'dl_paused'"), [("1",)])
        self.assertEqual(self.sql("SELECT value FROM kv WHERE key = 'first_run'"), [("done",)])

    async def test_stacks_are_restored_and_an_older_backup_leaves_them(self):
        self.sql("INSERT INTO lora_stacks (id, name, key_name, created, modified, revision, entries, pinned, tags, last_used) VALUES ('s1', 'Faces', 'faces', 1, 2, 3, '[]', 1, '[\"anime\"]', 9)")
        _, data = await self.export()
        Path(self.tmp, "exported.db").write_bytes(unpack(data)["state.db"])
        connection = sqlite3.connect(self.tmp / "exported.db")
        try:
            self.assertEqual(connection.execute("SELECT id FROM lora_stacks").fetchall(), [("s1",)])
        finally:
            connection.close()
        self.sql("UPDATE lora_stacks SET name = 'Hands', key_name = 'hands', revision = 4, pinned = 0, tags = '[]', last_used = NULL")
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        self.assertEqual(self.sql("SELECT name, revision, pinned, tags, last_used FROM lora_stacks"), [("Faces", 3, 1, '["anime"]', 9.0)])
        # A backup made before stacks had a pin, tags and a last use: its stacks come back as plain ones.
        plain = "CREATE TABLE lora_stacks (id TEXT PRIMARY KEY, name TEXT NOT NULL, key_name TEXT NOT NULL UNIQUE, created REAL NOT NULL, modified REAL NOT NULL, revision INTEGER NOT NULL, entries TEXT NOT NULL);"
        state = state_db(self.tmp / "plain.db", plain + " CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT);", [("INSERT INTO lora_stacks VALUES ('s2', 'Old', 'old', 1, 2, 5, '[]')", ())])
        data_plain, _ = await self.archive_with(state=state)
        response, body = await self.restore(data_plain)
        self.assertEqual(response.status, 200, body)
        self.assertEqual(self.sql("SELECT name, revision, pinned, tags, last_used FROM lora_stacks"), [("Old", 5, 0, "[]", None)])
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        state = state_db(self.tmp / "old.db", "CREATE TABLE usage (library TEXT, sha256 TEXT, count INTEGER); CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT);", [])
        data, _ = await self.archive_with(state=state)
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        self.assertEqual(self.sql("SELECT name, revision FROM lora_stacks"), [("Faces", 3)])

    async def test_restored_history_rows_name_no_files(self):
        victim = self.tmp / "victim.safetensors"
        victim.write_bytes(b"model")
        self.sql("DELETE FROM dl_history")
        self.sql("INSERT INTO dl_history (download_id, status, added_at, completed_at, file_path, part_path, control_path, etag) "
                 "VALUES ('h1', 'failed', 1, 2, ?, ?, ?, 'tag')", (victim.as_posix(), victim.as_posix(), victim.as_posix()))
        _, data = await self.export()
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        self.assertEqual(self.sql("SELECT part_path, control_path, etag FROM dl_history"), [(None, None, None)])
        response, body = await self.get("/api/lm/downloads/history/clear", headers=UI)
        self.assertEqual(response.status, 200, body)
        self.assertTrue(victim.exists())
        DownloadService.drop_part(victim.as_posix())
        self.assertTrue(victim.exists())

    async def test_the_wildcard_revision_only_grows(self):
        revision = int(self.sql("SELECT value FROM kv WHERE key = 'wildcards_revision'")[0][0])
        data = await self.valid_archive()
        response, body = await self.restore(data)
        self.assertEqual(response.status, 200, body)
        self.assertEqual(int(self.sql("SELECT value FROM kv WHERE key = 'wildcards_revision'")[0][0]), revision + 1)

    async def test_a_failing_state_write_rolls_back_and_restores_the_settings(self):
        rule = restore_case("failure while writing the state rolls everything back")
        self.sql("INSERT INTO usage_days (library, sha256, day, count) VALUES ('loras', ?, '2026-11-30', 2)", (SHA_A,))
        await self.settings(blur_mature_content=False)
        _, data = await self.export()
        await self.settings(blur_mature_content=True)
        self.add_usage(SHA_A, 9)
        self.sql("CREATE TRIGGER fail_restore BEFORE INSERT ON usage_days BEGIN SELECT RAISE(ABORT, 'injected'); END")
        settings_before, dump_before = self.stored_settings(), self.fingerprint()[1]
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["code"]), (rule["status"], rule["code"]))
        self.assertEqual(self.stored_settings(), settings_before)
        self.assertEqual(self.fingerprint()[1], dump_before)
        self.assertTrue(any(name.endswith("-pre-restore.zip") for name in self.snapshot_names()))

    async def test_any_failure_of_the_database_step_restores_the_settings(self):
        await self.settings(blur_mature_content=False)
        _, data = await self.export()
        await self.settings(blur_mature_content=True)
        settings_before = self.stored_settings()
        with mock.patch.object(self.backups, "apply_state", side_effect=OSError("disk gone")):
            response, body = await self.restore(data)
        self.assertEqual((response.status, body["code"]), (500, "storage_error"))
        self.assertEqual(self.stored_settings(), settings_before)
        snapshot = next(name for name in self.snapshot_names() if name.endswith("-pre-restore.zip"))
        self.assertIn(snapshot, body["error"])

    async def test_a_failing_safety_snapshot_changes_nothing(self):
        rule = restore_case("safety snapshot fails")
        data = await self.valid_archive()
        await self.settings(blur_mature_content=True)
        Path(self.backup_dir).parent.mkdir(parents=True, exist_ok=True)
        Path(self.backup_dir).write_text("not a folder", encoding="utf-8")
        before = self.fingerprint()
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["code"]), (rule["status"], rule["code"]))
        self.assertEqual(self.fingerprint(), before)

    async def test_busy_while_a_scan_or_a_transfer_runs(self):
        data = await self.valid_archive()
        self.hold()
        scan = asyncio.create_task(self.get("/api/lm/loras/scan"))
        await until(self.context.library._scanning)
        response, body = await self.restore(data, busy_ok=True)
        self.release()
        await scan
        self.assertEqual((response.status, body["code"]), (409, case("import while a scan runs")["body"]["code"]))
        self.assertEqual(self.snapshot_names(), [])
        before = self.fingerprint()
        self.context.downloads.live["q1"] = Live()
        response, body = await self.restore(data, busy_ok=True)
        del self.context.downloads.live["q1"]
        self.assertEqual((response.status, body["code"]), (409, "busy"))
        self.assertEqual(self.fingerprint(), before)
        self.assertEqual(self.snapshot_names(), [])

    async def test_bad_requests(self):
        response, body = await self.restore(build_zip({"a": b"1"}), field="file")
        self.assertEqual((response.status, body["code"]), (400, case("import without the archive part")["body"]["code"]))
        response, body = await self.post("/api/lm/backup/import", {})
        self.assertEqual((response.status, body["code"]), (400, case("import with a JSON body")["body"]["code"]))

    async def test_an_upload_above_the_limit(self):
        expected = case("import larger than 2 GiB")
        with mock.patch.object(backup_routes, "MAX_UPLOAD", 4096):
            response, body = await self.restore(os.urandom(8192))
        self.assertEqual((response.status, body["code"]), (expected["status"], expected["body"]["code"]))
        self.assertEqual(os.listdir(f"{self.folder}/tmp"), [])

    async def test_invalid_archives(self):
        valid = await self.valid_archive()
        members = unpack(valid)
        manifest = json.loads(members.pop("manifest.json"))
        sqlite_text = b"not a database"
        models_db = state_db(self.tmp / "models.db", "CREATE TABLE usage (library TEXT); CREATE TABLE models (id INTEGER);")

        def plus(name, kind, data=b":root{}"):
            return build_zip({**members, name: data}, {**manifest, "files": [*manifest["files"], entry(name, kind, data)]})

        def edited(**changes):
            return build_zip(members, {**manifest, **changes})

        def replaced(name, data):
            files = [entry(name, item["kind"], data) if item["path"] == name else item for item in manifest["files"]]
            return build_zip({**members, name: data}, {**manifest, "files": files})

        state_entry = next(item for item in manifest["files"] if item["path"] == "state.db")
        settings_bytes = members["settings.json"]
        builds = {
            "not a zip": b"x" * 100,
            "zip without manifest.json": build_zip(members),
            "manifest is a list": build_zip(members, []),
            "manifest of another program": edited(app="other-app"),
            "manifest without app (a backup of the earlier manager)": build_zip({"settings.json": settings_bytes}, {"manifest_version": 1, "files": [{"path": "settings.json", "kind": "settings"}]}),
            "manifest_version 4": edited(manifest_version=4),
            "schema_version above the current one": edited(schema_version=SCHEMA_VERSION + 1),
            "member with a parent segment": plus("../settings.json", "settings", settings_bytes),
            "absolute member name": plus("C:/x", "theme"),
            "theme path with a subfolder": plus("themes/a/b.css", "theme"),
            "theme that is not a css name": plus("themes/run.bat", "theme"),
            "settings under another path": build_zip({"conf/settings.json": settings_bytes, "state.db": members["state.db"]},
                                                     {**manifest, "files": [{**item, "path": "conf/settings.json"} if item["kind"] == "settings" else item for item in manifest["files"]]}),
            "unknown kind": plus("x.bin", "model"),
            "member the manifest does not list": build_zip({**members, "extra.txt": b"x"}, manifest),
            "listed member missing from the zip": build_zip({"settings.json": settings_bytes}, manifest),
            "duplicate member name": build_zip([*members.items(), ("settings.json", settings_bytes)], manifest),
            "wrong digest": build_zip({**members, "settings.json": settings_bytes[:-1] + bytes([settings_bytes[-1] ^ 1])}, manifest),
            "member larger than announced": build_zip(
                {**members, "state.db": os.urandom(1 << 20)}, {**manifest, "files": [{**item, "size": 10} if item is state_entry else item for item in manifest["files"]]}),
            "announced sizes above 2 GiB": build_zip(members, {**manifest, "files": [{**item, "size": 3221225472} if item is state_entry else item for item in manifest["files"]]}),
            "state.db is not SQLite": replaced("state.db", sqlite_text),
            "state.db with a models table": replaced("state.db", models_db),
            "encrypted zip": build_zip(members, manifest, encrypted=True),
            "201 themes": build_zip({**members, **{f"themes/t{index}.css": b"x" for index in range(201)}},
                                    {**manifest, "files": [*manifest["files"], *(entry(f"themes/t{index}.css", "theme", b"x") for index in range(201))]}),
        }
        self.assertEqual(set(builds), {item["name"] for item in INVALID})
        before = self.fingerprint()
        for item in INVALID:
            with self.subTest(item["name"]):
                response, body = await self.restore(builds[item["name"]])
                self.assertEqual((response.status, body.get("code")), (item["status"], item["code"]), body)
                self.assertTrue(body["error"])
                self.assertEqual(self.fingerprint(), before)
                self.assertEqual(self.snapshot_names(), [])
        self.assertEqual(os.listdir(f"{self.folder}/tmp"), [])

    async def test_the_names_of_the_fixture_manifest(self):
        self.assertEqual(backups.STATE_TABLES, tuple(MANIFEST["state_tables"]))
        self.assertRegex(MANIFEST["example_file_name"], backups.FILE_NAME)
        self.assertEqual(backups.FILE_NAME.pattern, MANIFEST["file_name_pattern"])
        self.assertEqual(backups.check_manifest({**MANIFEST["manifest"], "schema_version": SCHEMA_VERSION}), MANIFEST["manifest"]["files"])


class FileTests(BackupCase):
    """The recipe and character files in a backup."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.recipes, self.characters = self.tmp / "recipes", self.tmp / "characters"
        self.recipes.mkdir()
        self.characters.mkdir()
        await self.settings(recipes_path=self.recipes.as_posix(), characters_path=self.characters.as_posix())
        await until(lambda: self.backups.active() is None)

    @staticmethod
    def write(root, files):
        for name, data in files.items():
            Path(root, name).parent.mkdir(parents=True, exist_ok=True)
            Path(root, name).write_bytes(data)

    @staticmethod
    def tree(root):
        return {path.relative_to(root).as_posix(): path.read_bytes() for path in Path(root).rglob("*") if path.is_file()}

    @staticmethod
    def recipe(recipe_id, **fields):
        return json.dumps({"id": recipe_id, "title": recipe_id, "loras": [], **fields}).encode()

    @staticmethod
    def picture(color):
        buffer = io.BytesIO()
        Image.new("RGB", (8, 8), color).save(buffer, "PNG")
        return buffer.getvalue()

    def character(self, digit, *images, **fields):
        """(files of a character) with one image per color."""
        found = {}
        entries = []
        for data in map(self.picture, images):
            sha = hashlib.sha256(data).hexdigest()
            name = f"{digit * 32}_{sha[:16]}.png"
            found[name] = data
            entries.append({"id": sha, "file": name, "role": "other", "outfit": "", "nsfw_level": 0, "width": 8, "height": 8, "size": len(data)})
        record = {"format": 1, "id": digit * 32, "revision": 1, "name": f"Character {digit}", "images": entries, **fields}
        return {**found, f"{digit * 32}.character.json": json.dumps(record).encode()}

    def fill(self):
        self.write(self.recipes, {"one.recipe.json": self.recipe("one"), "one.png": self.picture("red"), "portraits/night/two.recipe.json": self.recipe("two", folder="portraits/night"),
                                  "portraits/night/two.webp": b"any picture", "notes.txt": b"not a recipe", "loose.png": b"no recipe"})
        self.write(self.characters, {**self.character("1", "red", "blue"), **self.character("2"), "readme.txt": b"x"})
        return self.tree(self.recipes), self.tree(self.characters)

    def archive(self, files, version=2, **digests):
        """A backup of `files`, name to (kind, data)."""
        entries = [{**entry(name, kind, data), **({"sha256": digests[name]} if name in digests else {})} for name, (kind, data) in files.items()]
        manifest = {"manifest_version": version, "app": "moobox-lm", "schema_version": SCHEMA_VERSION, "files": entries}
        return build_zip({name: data for name, (_, data) in files.items()}, manifest)

    async def test_round_trip(self):
        recipes, characters = self.fill()
        _, body = await self.call("GET", "/api/lm/backup/status")
        own = {name: data for name, data in {**{f"recipes/{name}": data for name, data in recipes.items()}, **{f"characters/{name}": data for name, data in characters.items()}}.items()
               if not name.endswith((".txt", "loose.png"))}
        self.assertEqual(body["contents"], {"recipes": 2, "characters": 2, "designs": 0, "styles": 0, "bytes": sum(map(len, own.values())), "limit": 1 << 30, "over": False})
        _, data = await self.export()
        members = unpack(data)
        self.assertEqual({name: content for name, content in members.items() if name.startswith(("recipes/", "characters/"))}, own)
        manifest = json.loads(members["manifest.json"])
        self.assertEqual((manifest["manifest_version"], manifest["omitted"], {item["kind"] for item in manifest["files"]}), (3, 0, {"settings", "state", "recipe", "character"}))
        for root in (self.recipes, self.characters):
            for name in self.tree(root):
                (root / name).unlink()
        self.write(self.recipes, {"three.recipe.json": self.recipe("three")})
        self.write(self.characters, self.character("3", "green"))
        later = {**self.tree(self.recipes), **self.tree(self.characters)}
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["recipes"], body["characters"], body["skipped_files"], body["restored_files"]), (200, 2, 2, 0, len(own) + 2), body)
        self.assertEqual({f"recipes/{name}": content for name, content in self.tree(self.recipes).items()} | {f"characters/{name}": content for name, content in self.tree(self.characters).items()},
                         own | {(f"characters/{name}" if name.startswith("3") else f"recipes/{name}"): content for name, content in later.items()})
        _, body = await self.call("GET", "/api/lm/characters")
        self.assertEqual([(item["name"], item["images"]) for item in body["characters"]], [("Character 1", 2), ("Character 2", 0), ("Character 3", 1)])
        _, body = await self.call("GET", "/api/lm/recipes")
        self.assertEqual(sorted(item["id"] for item in body["items"]), ["one", "three", "two"])

    async def test_a_recipe_in_another_folder_is_replaced_there(self):
        self.fill()
        _, data = await self.export()
        for name in ("two.recipe.json", "two.webp"):
            (self.recipes / "portraits/night" / name).unlink()
        self.write(self.recipes, {"moved/two.recipe.json": self.recipe("two", title="Changed", folder="moved"), "moved/two.jpg": b"newer picture"})
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["recipes"]), (200, 2), body)
        tree = self.tree(self.recipes)
        self.assertEqual(sorted(name for name in tree if "two" in name), ["moved/two.recipe.json", "moved/two.webp"])
        self.assertEqual((json.loads(tree["moved/two.recipe.json"])["folder"], json.loads(tree["moved/two.recipe.json"])["title"]), ("moved", "two"))

    async def test_a_version_1_backup(self):
        before = self.fill()
        data = self.archive({"settings.json": ("settings", b'{"items_per_page": 50}')}, version=1)
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["recipes"], body["characters"], body["restored_files"]), (200, 0, 0, 1), body)
        self.assertEqual((self.tree(self.recipes), self.tree(self.characters)), before)
        response, body = await self.restore(self.archive({"recipes/a.recipe.json": ("recipe", self.recipe("a"))}, version=1))
        self.assertEqual((response.status, body["code"]), (400, "invalid_backup"))

    async def test_pictures_over_the_limit_stay_out(self):
        recipes, characters = self.fill()
        with mock.patch.object(backups, "MAX_BACKUP", 10):
            _, body = await self.call("GET", "/api/lm/backup/status")
            self.assertTrue(body["contents"]["over"])
            _, data = await self.export()
        members = unpack(data)
        self.assertEqual(sorted(name for name in members if name.startswith(("recipes/", "characters/"))),
                         [f"characters/{'1' * 32}.character.json", f"characters/{'2' * 32}.character.json", "recipes/one.recipe.json", "recipes/portraits/night/two.recipe.json"])
        self.assertEqual(json.loads(members["manifest.json"])["omitted"], 4)
        (self.recipes / "one.recipe.json").unlink()
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["recipes"], body["characters"]), (200, 2, 2), body)
        self.assertEqual((self.tree(self.recipes), self.tree(self.characters)), (recipes, characters))

    async def test_a_missing_recipes_folder_is_made_or_skipped(self):
        self.fill()
        _, data = await self.export()
        for path in sorted(self.recipes.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        self.recipes.rmdir()
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["recipes"]), (200, 2), body)
        for path in self.recipes.rglob("*.*"):
            path.unlink()
        blocked = self.recipes.parent / "blocked"
        await self.settings(recipes_path=blocked.as_posix(), characters_path=self.characters.as_posix())
        blocked.write_text("a file, not a folder", encoding="utf-8")
        files = {"recipes/one.recipe.json": ("recipe", self.recipe("one")), **{f"characters/{name}": ("character", content) for name, content in self.character("4").items()}}
        response, body = await self.restore(self.archive(files))
        self.assertEqual((response.status, body["recipes"], body["characters"], body["skipped_files"]), (200, 0, 1, 1), body)

    async def test_hostile_members_change_nothing(self):
        before = self.fill()
        outside = self.tree(self.tmp)
        record, image = self.recipe("a"), self.picture("red")
        sha = hashlib.sha256(image).hexdigest()
        own = self.character("5", "red")
        text = own[f"{'5' * 32}.character.json"]
        recipes = ["recipes/../a.recipe.json", "recipes/../../a.recipe.json", "/recipes/a.recipe.json", "recipes//a.recipe.json", "recipes/x\\..\\..\\a.recipe.json", "recipes/C:/a.recipe.json",
                   "recipes/con/a.recipe.json", "recipes/x./a.recipe.json", "recipes/ x/a.recipe.json", "recipes/.hidden/../a.recipe.json", "recipes/a.py", "recipes/a.recipe.json.exe", "a.recipe.json",
                   "recipes/" + "x" * 300 + "/a.recipe.json", "recipes/" + "x/" * 600 + "a.recipe.json", "characters/a.recipe.json"]
        cases = [{name: ("recipe", record)} for name in recipes]
        cases += [{name: ("character", text)} for name in (f"characters/../{'5' * 32}.character.json", f"characters/x/{'5' * 32}.character.json", "characters/a.character.json", f"recipes/{'5' * 32}.character.json")]
        cases += [{"recipes/a.png": ("recipe", image)}, {"recipes/a.recipe.json": ("recipe", record), "recipes/other/a.png": ("recipe", image)}, {f"characters/{'5' * 32}_{sha[:16]}.png": ("character", image)},
                  {"recipes/a.recipe.json": ("recipe", record), "recipes/b/A.recipe.json": ("recipe", record)}, {"recipes/a.recipe.json": ("recipe", b"[]")}, {"recipes/a.recipe.json": ("recipe", b"[" * 100_000)},
                  {f"characters/{'5' * 32}.character.json": ("character", text.replace(b'"5555', b'"6555'))}, {f"characters/{'5' * 32}.character.json": ("character", b"{}")},
                  {f"characters/{'5' * 32}.character.json": ("character", text), f"characters/{'5' * 32}_{'0' * 16}.png": ("character", image)}, {"recipes/a.recipe.json": ("model", record)}]
        for files in cases:
            response, body = await self.restore(self.archive({"settings.json": ("settings", b"{}"), **files}))
            self.assertEqual((response.status, body["code"]), (400, "invalid_backup"), list(files)[0][:80])
        response, body = await self.restore(self.archive({"recipes/a.recipe.json": ("recipe", record)}, **{"recipes/a.recipe.json": "0" * 64}))
        self.assertEqual((response.status, body["code"]), (400, "invalid_backup"))
        self.assertEqual((self.tree(self.recipes), self.tree(self.characters)), before)
        self.assertEqual({name for name in self.tree(self.tmp) if "moobox" not in name}, {name for name in outside if "moobox" not in name})
        self.assertEqual(self.snapshot_names(), [])

    async def test_a_link_in_the_recipes_folder_is_not_followed_outside(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.recipes / "link").symlink_to(outside, target_is_directory=True)
        files = {"recipes/link/a.recipe.json": ("recipe", self.recipe("a")), "recipes/link/new/b.recipe.json": ("recipe", self.recipe("b")), "recipes/c.recipe.json": ("recipe", self.recipe("c"))}
        response, body = await self.restore(self.archive(files))
        self.assertEqual((response.status, body["recipes"], body["skipped_files"]), (200, 1, 2), body)
        self.assertEqual(list(outside.iterdir()), [])

    async def test_folders_of_another_machine_are_not_taken_over(self):
        here = self.tmp / "elsewhere"
        here.mkdir()
        response, _ = await self.restore(self.archive({"settings.json": ("settings", json.dumps({"recipes_path": "/no/such/recipes", "characters_path": here.as_posix()}).encode()),
                                                       "recipes/a.recipe.json": ("recipe", self.recipe("a")), **{f"characters/{name}": ("character", data) for name, data in self.character("5").items()}}))
        self.assertEqual(response.status, 200)
        current = await self.context.settings.get()
        self.assertEqual((current["recipes_path"], current["characters_path"]), (self.recipes.as_posix(), here.as_posix()))
        self.assertEqual((list(self.tree(self.recipes)), list(self.tree(here)), self.tree(self.characters)), (["a.recipe.json"], [f"{'5' * 32}.character.json"], {}))

    async def test_files_that_change_while_the_backup_is_made(self):
        self.fill()
        self.write(self.characters, {f"{'1' * 32}_{'0' * 16}.png": b"not what its name says", f"{'6' * 32}.character.json": b"{broken"})
        collect = backupfiles.collect

        def then_change(*arguments):
            found = collect(*arguments)
            (self.recipes / "one.recipe.json").unlink()
            (self.recipes / "portraits/night/two.webp").write_bytes(b"a longer picture than before")
            return found
        with mock.patch.object(backupfiles, "collect", then_change):
            _, data = await self.export()
        members = unpack(data)
        manifest = json.loads(members["manifest.json"])
        self.assertEqual(manifest["omitted"], 4)
        self.assertEqual(sorted(name for name in members if name.startswith("recipes/")), ["recipes/portraits/night/two.recipe.json", "recipes/portraits/night/two.webp"])
        self.assertEqual(members["recipes/portraits/night/two.webp"], b"a longer picture than before")
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["recipes"], body["characters"]), (200, 1, 2), body)

    async def test_the_answer_names_what_was_written_before_a_failure(self):
        files = {"settings.json": ("settings", b'{"items_per_page": 50}'), "recipes/a.recipe.json": ("recipe", self.recipe("a")), **{f"characters/{name}": ("character", data) for name, data in self.character("5").items()}}
        before = await self.context.settings.stored()
        with mock.patch.object(backupfiles, "restore_characters", side_effect=OSError("disk full")):
            response, body = await self.restore(self.archive(files))
        self.assertEqual((response.status, body["code"]), (500, "storage_error"))
        self.assertRegex(json.dumps(body), r"disk full.*1 files of the 2 recipe, character and Studio files were already restored.*pre-restore")
        self.assertEqual(await self.context.settings.stored(), before)


class StudioTests(BackupCase):
    """The designs and styles of the Studio in a backup."""
    DESIGN, OTHER, STYLE = "d" * 32, "e" * 32, "5" * 32

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.studio = Path(self.folder, "studio")

    write, tree, picture = staticmethod(FileTests.write), staticmethod(FileTests.tree), staticmethod(FileTests.picture)

    def archive(self, files, version=3):
        return FileTests.archive(self, files, version)

    def design(self, design_id=DESIGN, pictures=(("draft", "red"), ("draft", "blue"), ("view", "green"), ("sheet", "yellow")), picked="red", **fields):
        """(files of a design below the Studio folder, its pictures by color) with one picture per (kind, color)."""
        files, entries = {}, {}
        for kind, color in pictures:
            data = self.picture(color)
            sha = hashlib.sha256(data).hexdigest()
            files[f"designs/{design_id}/{sha[:16]}.png"] = data
            entries[color] = {"id": sha, "file": f"{sha[:16]}.png", "kind": kind, "width": 8, "height": 8, "size": len(data), "created": 1.0, "note": {}}
        record = {"format": 1, "id": design_id, "revision": 1, "name": f"Design {design_id[0]}", "created": 1.0, "modified": 2.0, "character": "", "picked": entries[picked]["id"] if picked else "",
                  "state": {"look": {"hair": "silver hair"}}, "pictures": list(entries.values()), **fields}
        return {**files, f"designs/{design_id}/design.json": json.dumps(record).encode()}, entries

    def style(self, style_id=STYLE, name="Ink"):
        record = {"format": 1, "id": style_id, "name": name, "created": 1.0, "modified": 2.0, "family": "sdxl", "models": {"model": "ink.safetensors"}}
        return {f"styles/{style_id}.json": json.dumps(record).encode()}

    def members(self, files):
        """`files` as the members of an archive."""
        return {name: ("style" if name.startswith("styles/") else "design", data) for name, data in files.items()}

    async def test_round_trip(self):
        files, pictures = self.design()
        self.write(self.studio, {**files, **self.style(), "designs/notes.txt": b"not a design", "styles/readme.txt": b"not a style"})
        unused = f"designs/{self.DESIGN}/{pictures['blue']['file']}"
        record_name = f"designs/{self.DESIGN}/design.json"
        _, body = await self.call("GET", "/api/lm/backup/status")
        self.assertEqual((body["contents"]["designs"], body["contents"]["styles"], body["contents"]["recipes"], body["contents"]["characters"]), (1, 1, 0, 0))
        _, data = await self.export()
        members = unpack(data)
        manifest = json.loads(members["manifest.json"])
        kept = {name: content for name, content in members.items() if name.startswith(("designs/", "styles/"))}
        self.assertEqual(body["contents"]["bytes"], sum(map(len, kept.values())))
        self.assertEqual((manifest["manifest_version"], manifest["omitted"], {item["kind"] for item in manifest["files"]}), (3, 0, {"settings", "state", "design", "style"}))
        self.assertEqual(sorted(kept), sorted(name for name in [*files, *self.style()] if name != unused))
        self.assertEqual({name: content for name, content in kept.items() if name != record_name}, {name: content for name, content in {**files, **self.style()}.items() if name not in (unused, record_name)})
        record = json.loads(kept[record_name])
        self.assertEqual(([picture["kind"] for picture in record["pictures"]], record["picked"], record["name"], record["state"]),
                         (["draft", "view", "sheet"], pictures["red"]["id"], f"Design {self.DESIGN[0]}", {"look": {"hair": "silver hair"}}))
        # On an empty system.
        for path in sorted(self.studio.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        self.studio.rmdir()
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["designs"], body["styles"], body["recipes"], body["characters"], body["skipped_files"], body["restored_files"]), (200, 1, 1, 0, 0, 0, len(kept) + 2), body)
        self.assertEqual(self.tree(self.studio), kept)
        _, body = await self.call("GET", "/api/lm/studio/designs")
        self.assertEqual([(item["id"], item["pictures"], item["picked"], item["unused"]) for item in body["designs"]], [(self.DESIGN, 3, pictures["red"]["id"], 0)])
        response, _ = await self.call("GET", f"/api/lm/studio/designs/{self.DESIGN}/pictures/{pictures['green']['id']}")
        self.assertEqual(response.status, 200)
        _, body = await self.call("GET", "/api/lm/studio/styles")
        self.assertEqual([(item["id"], item["name"]) for item in body["styles"]], [(self.STYLE, "Ink")])
        # Over a design that was changed since, beside a design and a style that the backup does not hold.
        changed, later = self.design(pictures=(("draft", "red"), ("other", "white")), name="Changed")
        other = {**self.design(self.OTHER, pictures=(("draft", "black"),), picked="")[0], **self.style("6" * 32, "Oil")}
        self.write(self.studio, {**changed, **other})
        extra = f"designs/{self.DESIGN}/{later['white']['file']}"
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["designs"], body["styles"]), (200, 1, 1), body)
        self.assertEqual(self.tree(self.studio), {**kept, extra: changed[extra], **other})
        oplog = json.loads(self.sql("SELECT summary FROM oplog WHERE op = 'restore_backup' ORDER BY id DESC LIMIT 1")[0][0])
        self.assertEqual((oplog["designs"], oplog["styles"]), (1, 1))

    async def test_an_older_backup_leaves_the_studio_alone(self):
        self.write(self.studio, {**self.design()[0], **self.style()})
        before = self.tree(self.studio)
        response, body = await self.restore(FileTests.archive(self, {"settings.json": ("settings", b'{"items_per_page": 50}'), "recipes/a.recipe.json": ("recipe", FileTests.recipe("a"))}, version=2))
        self.assertEqual((response.status, body["recipes"], body["designs"], body["styles"], body["restored_files"]), (200, 1, 0, 0, 2), body)
        self.assertEqual(self.tree(self.studio), before)
        for version in (1, 2):
            response, body = await self.restore(self.archive(self.members(self.style()), version=version))
            self.assertEqual((response.status, body["code"]), (400, "invalid_backup"))

    async def test_a_picture_that_is_not_in_the_backup_is_not_named(self):
        files, pictures = self.design()
        self.write(self.studio, files)
        (self.studio / f"designs/{self.DESIGN}/{pictures['red']['file']}").unlink()
        _, data = await self.export()
        record_name = f"designs/{self.DESIGN}/design.json"
        self.assertEqual(len(json.loads(unpack(data)[record_name])["pictures"]), 3)
        for name in self.tree(self.studio):
            (self.studio / name).unlink()
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["designs"], body["restored_files"]), (200, 1, 5), body)
        record = json.loads(self.tree(self.studio)[record_name])
        self.assertEqual(([picture["kind"] for picture in record["pictures"]], record["picked"]), (["view", "sheet"], ""))
        # Over the limit no picture goes in, and the record of the restore names none.
        with mock.patch.object(backups, "MAX_BACKUP", 10):
            _, body = await self.call("GET", "/api/lm/backup/status")
            self.assertTrue(body["contents"]["over"])
            _, data = await self.export()
        members = unpack(data)
        self.assertEqual(([name for name in members if name.startswith("designs/")], json.loads(members["manifest.json"])["omitted"]), ([record_name], 2))
        for name in self.tree(self.studio):
            (self.studio / name).unlink()
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["designs"]), (200, 1), body)
        self.assertEqual(json.loads(self.tree(self.studio)[record_name])["pictures"], [])

    async def test_what_the_studio_cannot_read_and_links_stay_out(self):
        files, pictures = self.design()
        outside = self.tmp / "outside"
        self.write(outside, {"design.json": self.design(self.OTHER)[0][f"designs/{self.OTHER}/design.json"], "7" * 32 + ".json": b"{}"})
        self.write(self.studio, {**files, **self.style(), f"designs/{'7' * 32}/design.json": b"{broken", f"designs/{'7' * 32}/{'0' * 16}.png": b"x", f"styles/{'8' * 32}.json": b"{broken"})
        (self.studio / "designs" / self.OTHER).symlink_to(outside, target_is_directory=True)
        (self.studio / "styles" / ("9" * 32 + ".json")).symlink_to(self.studio / "styles" / (self.STYLE + ".json"))
        linked = self.studio / f"designs/{self.DESIGN}/{pictures['green']['file']}"
        linked.unlink()
        linked.symlink_to(self.studio / f"designs/{self.DESIGN}/{pictures['yellow']['file']}")
        _, data = await self.export()
        members = unpack(data)
        self.assertEqual(sorted(name for name in members if name.startswith(("designs/", "styles/"))),
                         sorted([f"designs/{self.DESIGN}/design.json", f"designs/{self.DESIGN}/{pictures['red']['file']}", f"designs/{self.DESIGN}/{pictures['yellow']['file']}", f"styles/{self.STYLE}.json"]))
        self.assertEqual(json.loads(members["manifest.json"])["omitted"], 2)
        response, body = await self.restore(data)
        self.assertEqual((response.status, body["designs"], body["styles"]), (200, 1, 1), body)

    async def test_hostile_members_change_nothing(self):
        own, pictures = self.design()
        self.write(self.studio, {**self.design(self.OTHER)[0], **self.style("6" * 32, "Oil")})
        before, outside = self.tree(self.studio), self.tree(self.tmp)
        record_name, image = f"designs/{self.DESIGN}/design.json", self.picture("red")
        text, file = own[record_name], pictures["red"]["file"]
        style = self.style()[f"styles/{self.STYLE}.json"]
        designs = [f"designs/../{self.DESIGN}/design.json", f"designs/{self.DESIGN}/../design.json", f"/designs/{self.DESIGN}/design.json", f"designs//{self.DESIGN}/design.json", f"designs/{self.DESIGN}/x/design.json",
                   f"designs/{self.DESIGN}\\design.json", "designs/design.json", f"designs/{self.DESIGN[:31]}/design.json", f"designs/{self.DESIGN.upper()}/design.json", f"designs/{self.DESIGN}/Design.json",
                   f"designs/{self.DESIGN}/design.json.exe", f"designs/{self.DESIGN}/other.json", f"designs/{self.DESIGN}/design.json\n", f"styles/{self.DESIGN}/design.json", f"studio/designs/{self.DESIGN}/design.json",
                   f"characters/{self.DESIGN}/design.json", f"designs/C:/{self.DESIGN}/design.json"]
        cases = [{name: ("design", text)} for name in designs]
        cases += [{name: ("style", style)} for name in (f"styles/../{self.STYLE}.json", f"styles/x/{self.STYLE}.json", f"styles/{self.STYLE}.JSON", f"styles/{self.STYLE[:31]}.json", "styles/ink.json",
                                                        f"styles/{self.STYLE}.json.exe", f"{self.STYLE}.json", f"designs/{self.STYLE}.json", f"/styles/{self.STYLE}.json")]
        cases += [{f"designs/{self.DESIGN}/{file}": ("design", image)},
                  {record_name: ("design", text), f"designs/{self.OTHER}/{file}": ("design", image)},
                  {record_name: ("design", text), f"designs/{self.DESIGN}/{'0' * 16}.png": ("design", image)},
                  {record_name: ("design", text), f"designs/{self.DESIGN}/{file[:-4]}.gif": ("design", image)},
                  {record_name: ("design", text), f"designs/{self.DESIGN}/{file[:15]}.png": ("design", image)},
                  {record_name: ("design", text), f"designs/{self.DESIGN}/../{file}": ("design", image)},
                  {record_name: ("design", text.replace(b'"dddd', b'"eddd'))}, {record_name: ("design", b"{}")}, {record_name: ("design", b"[" * 100_000)}, {record_name: ("design", text.replace(b'"format": 1', b'"format": 2'))},
                  {record_name: ("design", text.replace(b'"kind": "view"', b'"kind": "poster"'))}, {record_name: ("style", text)}, {record_name: ("character", text)}, {record_name: ("model", text)},
                  {f"styles/{self.STYLE}.json": ("style", b"{}")}, {f"styles/{self.STYLE}.json": ("style", b"[]")}, {f"styles/{self.STYLE}.json": ("style", style.replace(b'"sdxl"', b'"other"'))},
                  {f"styles/{self.STYLE}.json": ("style", style.replace(b'"Ink"', b'""'))}, {f"styles/{self.STYLE}.json": ("design", style)},
                  {f"styles/{index:032x}.json": ("style", style) for index in range(201)}]
        for files in cases:
            response, body = await self.restore(self.archive({"settings.json": ("settings", b"{}"), **files}))
            self.assertEqual((response.status, body["code"]), (400, "invalid_backup"), list(files)[-1][:80])
        self.assertEqual(self.tree(self.studio), before)
        self.assertEqual({name for name in self.tree(self.tmp) if "moobox" not in name}, {name for name in outside if "moobox" not in name})
        self.assertEqual(self.snapshot_names(), [])

    async def test_a_link_in_the_designs_folder_is_not_followed(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.studio / "designs").mkdir(parents=True)
        (self.studio / "designs" / self.DESIGN).symlink_to(outside, target_is_directory=True)
        files = {**self.design()[0], **self.design(self.OTHER)[0], **self.style()}
        files = {name: data for name, data in files.items() if "design.json" in name or name.startswith("styles/")}
        for design_id in (self.DESIGN, self.OTHER):
            record = json.loads(files[f"designs/{design_id}/design.json"])
            files[f"designs/{design_id}/design.json"] = json.dumps({**record, "pictures": [], "picked": ""}).encode()
        response, body = await self.restore(self.archive(self.members(files)))
        self.assertEqual((response.status, body["designs"], body["styles"], body["skipped_files"], body["restored_files"]), (200, 1, 1, 1, 2), body)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(sorted(self.tree(self.studio)), sorted([f"designs/{self.OTHER}/design.json", f"styles/{self.STYLE}.json"]))

    async def test_the_restore_waits_for_the_studio(self):
        data = self.archive(self.members(self.style()))
        async with self.context.studio.lock:
            task = asyncio.create_task(self.restore(data))
            await asyncio.sleep(0.2)
            self.assertFalse(task.done())
            self.assertFalse((self.studio / "styles").exists())
        response, body = await task
        self.assertEqual((response.status, body["styles"]), (200, 1), body)


class Done(Exception):
    pass


class AutomaticTests(BackupCase):
    def auto_files(self):
        return [name for name in self.snapshot_names() if name.endswith("-auto.zip")]

    def place(self, name, age):
        os.makedirs(self.backup_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(START - age))
        path = f"{self.backup_dir}/moobox-lm-backup-{stamp}-{name}.zip" if name != "notes.txt" else f"{self.backup_dir}/notes.txt"
        Path(path).write_bytes(b"x")
        return os.path.basename(path)

    async def simulate(self, checkpoints):
        """Run the automatic task on a fake clock that jumps to each wake-up; counts the auto files at each checkpoint (seconds after the start)."""
        service = self.backups
        await service.close()
        clock = [float(START)]
        pending = list(checkpoints)
        seen = []
        service.clock = lambda: clock[0]

        async def sleep(delay):
            target = clock[0] + delay
            while pending and START + pending[0]["at"] < target:
                point = pending.pop(0)
                clock[0] = START + point["at"]
                seen.append((point["at"], len(self.auto_files()), point["expect_auto_files"]))
            if not pending:
                raise Done
            clock[0] = target

        service.sleep = sleep
        with self.assertRaises(Done):
            await service.run_auto()
        for at, found, wanted in seen:
            self.assertEqual(found, wanted, f"at {at} s")

    async def test_first_snapshot_ten_minutes_after_the_start(self):
        await self.simulate(case("first snapshot 10 minutes after the start", "automatic")["clock"])
        self.assertEqual(self.auto_files(), [f"moobox-lm-backup-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(START + 600))}-auto.zip"])

    async def test_next_one_a_day_after_the_newest(self):
        await self.simulate(case("next one 24 h after the newest", "automatic")["clock"])

    async def test_switched_off(self):
        rule = case("switched off", "automatic")
        await self.settings(**rule["settings"])
        await self.simulate(rule["clock"])

    async def test_a_recent_snapshot_delays_the_first(self):
        self.place("auto", 7200)
        await self.simulate(case("a recent auto snapshot at start delays the first", "automatic")["clock"])

    async def test_retention_keeps_manual_and_pre_restore_files(self):
        rule = case("retention 2 keeps manual and pre-restore files", "automatic")
        await self.settings(**rule["settings"])
        oldest = self.place("auto", 3 * 86400)
        self.place("auto", 2 * 86400)
        kept = [self.place("manual", 4 * 86400), self.place("pre-restore", 5 * 86400), self.place("notes.txt", 0)]
        await self.simulate([{"at": 601, "expect_auto_files": rule["after_next_auto"]["auto"]}])
        names = os.listdir(self.backup_dir)
        self.assertNotIn(oldest, names)
        for name in kept:
            self.assertIn(name, names)
        _, body = await self.get("/api/lm/backup/status")
        self.assertNotIn("notes.txt", [item["name"] for item in body["snapshots"]])

    async def test_a_failure_is_tried_again_in_an_hour(self):
        await self.backups.close()
        Path(self.backup_dir).parent.mkdir(parents=True, exist_ok=True)
        Path(self.backup_dir).write_text("x", encoding="utf-8")
        with self.assertLogs("manager.core.backups", "WARNING"):
            self.assertEqual(await self.backups.auto_step(), backups.RETRY)
        self.assertEqual(await self.backups.auto_step(), backups.RETRY)

    async def test_odd_names_and_a_failing_prune_do_not_end_the_task(self):
        await self.backups.close()
        os.makedirs(self.backup_dir, exist_ok=True)
        Path(self.backup_dir, "moobox-lm-backup-99999999-999999-auto.zip").write_bytes(b"x")
        self.assertEqual([path for _, path in self.backups.auto_stamps()], [])
        with mock.patch.object(self.backups, "prune", side_effect=PermissionError("in use")):
            with self.assertLogs("manager.core.backups", "WARNING"):
                self.assertEqual(await self.backups.auto_step(), backups.RETRY)
        self.assertEqual(len(self.auto_files()), 2)

    async def test_the_stamp_is_utc(self):
        self.assertEqual(backups.stamp_of("moobox-lm-backup-20261201-100000-auto.zip"), calendar.timegm((2026, 12, 1, 10, 0, 0)))
        self.assertTrue(re.match(backups.FILE_NAME, backups.BackupService.name(START, "manual")))
