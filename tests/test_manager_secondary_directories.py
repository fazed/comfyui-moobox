"""The directory picker, the path check, the settings folder and the environment. Path safety is tested on the string layer with a counting file system."""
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
from manager.core.directories import DRIVES, Directories, Files, environment  # noqa: E402
from manager.core.sidecar import DetailError  # noqa: E402
from manager.devserver import make_app  # noqa: E402

CASES = json.loads((Path(__file__).parent / "manager" / "fixtures" / "secondary" / "endpoint_cases.json").read_text(encoding="utf-8"))


class Entry:
    def __init__(self, name, directory=True, fail=False):
        self.name, self.directory, self.fail = name, directory, fail

    def is_dir(self):
        if self.fail:
            raise OSError("cannot stat")
        return self.directory


class Scan:
    def __init__(self, entries):
        self.entries = entries

    def __enter__(self):
        return iter(self.entries)

    def __exit__(self, *args):
        return False


class FakeFiles(Files):
    """A dictionary file system that counts its calls."""

    def __init__(self, tree, locked=(), readonly=(), drives=()):
        self.tree, self.locked, self.readonly, self.drive_list = dict(tree), set(locked), set(readonly), list(drives)
        self.calls = 0
        self.made = []
        self.mkdir_error = None

    def isdir(self, path):
        self.calls += 1
        return path in self.tree

    def exists(self, path):
        self.calls += 1
        return path in self.tree or any(path in [f"{d}/{e.name}" for e in entries] for d, entries in self.tree.items())

    def isfile(self, path):
        self.calls += 1
        return False

    def scandir(self, path):
        self.calls += 1
        if path in self.locked:
            raise PermissionError(13, "denied")
        return Scan(self.tree[path])

    def listdir(self, path):
        self.calls += 1
        return [entry.name for entry in self.tree[path]]

    def mkdir(self, path):
        self.calls += 1
        if self.mkdir_error:
            raise self.mkdir_error
        if path.rsplit("/", 1)[0] in self.locked:
            raise PermissionError(13, "denied")
        self.made.append(path)

    def access(self, path, mode):
        self.calls += 1
        return not (mode == os.W_OK and path in self.readonly)

    def drives(self):
        return self.drive_list


def posix(tree, roots=(), **kwargs):
    return Directories(lambda: list(roots), home=lambda: "/home/u", windows=False, files=FakeFiles(tree, **kwargs))


def windows(tree, roots=(), **kwargs):
    return Directories(lambda: list(roots), home=lambda: "C:/Users/u", windows=True, files=FakeFiles(tree, **kwargs))


TREE = {"/home/u": [Entry("Documents"), Entry(".cache"), Entry("notes.txt", False), Entry("pictures"), Entry("broken", fail=True), Entry("Alpha")], "/home/u/pictures": [], "/home/u/locked": [], "/": [Entry("home")]}


def code_of(call, *args):
    try:
        call(*args)
    except DetailError as error:
        return error.code, error.status
    return None


class Browse(unittest.TestCase):
    def test_empty_path_is_the_home_folder_without_hidden_files_or_stat_failures(self):
        answer = posix(TREE).browse("")
        self.assertEqual(answer["current_path"], "/home/u")
        self.assertEqual(answer["parent_path"], "/home")
        self.assertEqual([entry["name"] for entry in answer["directories"]], ["Alpha", "Documents", "pictures"])
        self.assertTrue(all(entry["is_parent"] is False for entry in answer["directories"]))

    def test_posix_root_has_no_parent(self):
        self.assertIsNone(posix(TREE).browse("/")["parent_path"])

    def test_windows_drive_root_goes_up_to_the_drive_list(self):
        answer = windows({"C:/": [Entry("Users")]}).browse("C:/")
        self.assertEqual((answer["current_path"], answer["parent_path"]), ("C:/", DRIVES))
        self.assertEqual(answer["directories"][0]["path"], "C:/Users")

    def test_drive_list(self):
        answer = windows({}, drives=["C:/", "D:/"]).browse(DRIVES)
        self.assertEqual(answer, {"current_path": "", "parent_path": None, "directories": [{"name": "C:/", "path": "C:/", "is_parent": False}, {"name": "D:/", "path": "D:/", "is_parent": False}]})
        self.assertEqual(code_of(posix({}).browse, DRIVES), ("not_found", 404))

    def test_missing_and_locked(self):
        self.assertEqual(code_of(posix(TREE).browse, "/home/u/gone"), ("not_found", 404))
        self.assertEqual(code_of(posix(TREE, locked=["/home/u/locked"]).browse, "/home/u/locked"), ("permission_denied", 403))

    def test_unsafe_paths_never_reach_the_file_system(self):
        for value in ("pictures", "/home/u/pictures/../..", "/home/./u", "/home/u\x00", "", "C:/x" if False else "relative/path"):
            if value == "":
                continue
            fs = FakeFiles(TREE)
            service = Directories(lambda: [], home=lambda: "/home/u", windows=False, files=fs)
            self.assertEqual(code_of(service.browse, value)[0], "invalid_path", value)
            self.assertEqual(fs.calls, 0, value)

    def test_windows_unsafe_forms_are_refused_without_a_file_system_call(self):
        for value in ("//server/share", "\\\\server\\share\\x", "\\\\?\\C:\\x", "//./PhysicalDrive0", "C:x", "C:/a:b", "/rooted", "C:/a/../b", "C:/a/./b", "relative", "D:\\x\\..\\..\\y"):
            fs = FakeFiles({}, drives=["C:/"])
            service = Directories(lambda: [], home=lambda: "C:/Users/u", windows=True, files=fs)
            self.assertEqual(code_of(service.browse, value)[0], "invalid_path", value)
            self.assertEqual(fs.calls, 0, value)

    def test_unc_is_allowed_only_at_or_below_a_configured_root(self):
        tree = {"//nas/models": [Entry("loras")], "//nas/models/loras": []}
        service = windows(tree, roots=["//nas/models"])
        self.assertEqual(service.browse("//nas/models")["directories"][0]["path"], "//nas/models/loras")
        self.assertIsNone(service.browse("//nas/models")["parent_path"])
        self.assertEqual(service.browse("//nas/models/loras")["parent_path"], "//nas/models")
        self.assertEqual(code_of(service.browse, "//nas/other")[0], "invalid_path")
        self.assertEqual(code_of(service.browse, "//nas/models2")[0], "invalid_path")

    def test_the_list_is_capped(self):
        tree = {"/big": [Entry(f"d{index:05}") for index in range(5100)]}
        answer = posix(tree).browse("/big")
        self.assertEqual((len(answer["directories"]), answer["truncated"]), (5000, True))

    def test_only_names_leave(self):
        answer = posix(TREE).browse("/home/u")
        self.assertTrue(all(set(entry) == {"name", "path", "is_parent"} for entry in answer["directories"]))


class Create(unittest.TestCase):
    def test_creates_one_folder_with_a_trimmed_name(self):
        service = posix(TREE)
        self.assertEqual(service.create("/home/u/pictures", " new "), {"path": "/home/u/pictures/new", "name": "new"})
        self.assertEqual(service.fs.made, ["/home/u/pictures/new"])

    def test_name_rules(self):
        service = posix(TREE)
        self.assertEqual(code_of(service.create, "/home/u/pictures", "  ")[0], "name_required")
        for name in ("a/b", "a\\b", "CON", "..", ".hidden", "x.", "a:b", "x" * 201):
            self.assertEqual(code_of(service.create, "/home/u/pictures", name)[0], "name_invalid", name)
        self.assertEqual(service.fs.made, [])

    def test_exists_missing_refused_and_failure(self):
        service = posix(TREE, locked=["/home/u/locked"])
        self.assertEqual(code_of(service.create, "/home/u", "pictures"), ("already_exists", 409))
        self.assertEqual(code_of(service.create, "/home/u", "PICTURES"), None)
        self.assertEqual(code_of(service.create, "/home/gone", "x"), ("not_found", 404))
        self.assertEqual(code_of(service.create, "/home/u/locked", "x"), ("permission_denied", 403))
        service.fs.mkdir_error = OSError(5, "disk on fire")
        error = None
        try:
            service.create("/home/u", "x")
        except DetailError as caught:
            error = caught
        self.assertEqual((error.code, error.status), ("create_failed", 500))
        self.assertTrue(str(error).startswith("Failed to create folder: "))

    def test_windows_names_clash_case_insensitively(self):
        service = windows({"C:/home": [Entry("Pictures")]})
        self.assertEqual(code_of(service.create, "C:/home", "pictures")[0], "already_exists")

    def test_unsafe_path_is_refused_before_any_call(self):
        service = posix(TREE)
        self.assertEqual(code_of(service.create, "/home/../etc", "x")[0], "invalid_path")
        self.assertEqual(service.fs.calls, 0)


class Validate(unittest.TestCase):
    def test_rows(self):
        service = posix({"/home/u": [Entry("pictures"), Entry("ro")], "/home/u/pictures": [], "/home/u/ro": []}, readonly=["/home/u/ro"])
        self.assertEqual(service.validate("/home/u/pictures", "directory"), {"path": "/home/u/pictures", "exists": True, "is_directory": True, "readable": True, "writable": True, "error_code": None})
        self.assertEqual(service.validate("/home/u/gone", None)["error_code"], "path_not_found")
        self.assertEqual(service.validate("/home/u/pictures", "file")["error_code"], "not_a_file")
        self.assertEqual(service.validate("/home/u/ro", None)["error_code"], "not_writable")
        self.assertEqual(code_of(service.validate, "/home/u", "socket"), ("invalid_parameter", 400))
        self.assertEqual(code_of(service.validate, "", None), ("invalid_parameter", 400))
        self.assertEqual(code_of(service.validate, 5, None), ("invalid_parameter", 400))

    def test_unsafe_paths_are_answered_without_a_file_system_call(self):
        for value in ("\\\\?\\C:\\x", "//server/share", "C:/a/../b", "relative"):
            fs = FakeFiles({})
            service = Directories(lambda: [], windows=True, files=fs)
            answer = service.validate(value, None)
            self.assertEqual((answer["exists"], answer["error_code"]), (False, "path_not_found"), value)
            self.assertEqual(fs.calls, 0, value)


class Environment(unittest.TestCase):
    def test_local_facts_only(self):
        answer = environment(True)
        self.assertEqual(set(answer), {"app_version", "comfyui_version", "frontend_version", "python_version", "platform", "standalone"})
        self.assertEqual((answer["comfyui_version"], answer["frontend_version"], answer["standalone"]), (None, None, True))
        self.assertEqual(environment(False, lambda: {"comfyui_version": "1.2.3"})["comfyui_version"], "1.2.3")


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.H = str(Path(directory.name)).replace("\\", "/") + "/home"
        for name in ("Documents", ".cache", "pictures"):
            Path(self.H, name).mkdir(parents=True)
        Path(self.H, "notes.txt").write_text("x")
        user = directory.name + "_user"
        self.addCleanup(lambda: shutil.rmtree(user, ignore_errors=True))
        self.app = make_app(user, folders=lambda name: [])
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def call(self, method, path, **kwargs):
        headers = {"X-LM-Client": "lm-ui", **kwargs.pop("headers", {})}
        response = await self.client.request(method, "/api/lm/" + path, headers=headers, **kwargs)
        return response, await response.json(content_type=None)

    async def test_browse_create_validate_over_http(self):
        response, body = await self.call("POST", "browse-directory", json={"path": self.H})
        self.assertEqual((response.status, [entry["name"] for entry in body["directories"]]), (200, ["Documents", "pictures"]))
        response, body = await self.call("POST", "create-directory", json={"path": self.H + "/pictures", "name": " new "})
        self.assertEqual((response.status, body["path"], body["name"]), (200, self.H + "/pictures/new", "new"))
        self.assertTrue(Path(self.H, "pictures", "new").is_dir())
        response, body = await self.call("POST", "create-directory", json={"path": self.H, "name": "pictures"})
        self.assertEqual((response.status, body["error_code"], body["code"]), (409, "already_exists", "already_exists"))
        response, body = await self.call("POST", "validate-path", json={"path": self.H + "/notes.txt"})
        self.assertEqual((response.status, body["error_code"], body["is_directory"]), (200, "not_a_directory", False))
        response, body = await self.call("POST", "validate-path", json={"path": self.H, "expect": "socket"})
        self.assertEqual((response.status, body["code"], body["error_code"]), (400, "invalid_parameter", "invalid_parameter"))

    async def test_traversal_device_and_unc_over_http(self):
        windows_only = ("\\\\?\\C:\\Windows", "//server/share", "//./pipe/x") if os.name == "nt" else ()
        for path in (self.H + "/pictures/../..", "..", "pictures", *windows_only):
            response, body = await self.call("POST", "browse-directory", json={"path": path})
            self.assertEqual((response.status, body["code"]), (400, "invalid_path"), path)
        response, body = await self.call("POST", "browse-directory", json={"path": self.H + "/gone"})
        self.assertEqual((response.status, body["error"]), (404, "Directory does not exist"))
        if os.name == "nt":
            response, body = await self.call("POST", "validate-path", json={"path": "\\\\?\\C:\\x"})
            self.assertEqual((response.status, body["exists"], body["error_code"]), (200, False, "path_not_found"))

    async def test_state_changing_routes_are_post_only_and_guarded(self):
        for path in ("browse-directory", "create-directory", "validate-path", "settings/open-location"):
            response, _ = await self.call("GET", path)
            self.assertIn(response.status, (404, 405), path)
            response, body = await self.call("POST", path, json={}, headers={"X-LM-Client": "", "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
            self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"), path)

    async def test_environment_and_settings_folder(self):
        response, body = await self.call("GET", "environment")
        self.assertEqual((response.status, body["environment"]["standalone"], body["environment"]["comfyui_version"]), (200, True, None))
        launched = []
        locations = self.app["context"].detail.locations if "context" in self.app else None
        from manager.devserver import CONTEXT
        locations = self.app[CONTEXT].detail.locations
        locations.launcher = lambda action, path, platform: launched.append(path)
        locations.can_show = lambda: True
        response, body = await self.call("POST", "settings/open-location", json={})
        self.assertEqual((response.status, body), (200, {"success": True}))
        self.assertTrue(launched[0].replace("\\", "/").endswith("_user/moobox"))
        response, body = await self.call("POST", "settings/open-location", json={}, headers={"X-Forwarded-For": "10.0.0.2"})
        self.assertEqual((body["mode"], body["path"].endswith("_user/moobox")), ("clipboard", True))

    async def test_unbuilt_routes_answer_json_404(self):
        for path in ("check-updates",):
            response, body = await self.call("GET", path)
            self.assertEqual((response.status, body["success"]), (404, False), path)


if __name__ == "__main__":
    unittest.main()
