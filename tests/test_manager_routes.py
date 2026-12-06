import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manager
from manager.core.ui_files import base_href, inject_base, inside, list_themes
from manager.core.version import version_info
from manager.devserver import make_app

INDEX = '<!doctype html><html><head><meta charset="utf-8"><title>x</title></head><body></body></html>'


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.user_dir = directory.name
        self.dist = Path(directory.name) / "dist"
        (self.dist / "assets").mkdir(parents=True)
        (self.dist / "index.html").write_text(INDEX, encoding="utf-8")
        (self.dist / "assets" / "app-1.js").write_text("export {}", encoding="utf-8")
        (Path(directory.name) / "secret.css").write_text("secret", encoding="utf-8")
        self.themes = Path(directory.name) / "moobox" / "themes"
        self.themes.mkdir(parents=True)
        (self.themes / "sunset.css").write_text('/* @lm-theme {"id": "sunset", "label": "Sunset", "scheme": "dark"} */\n:root{}', encoding="utf-8")
        original = manager.make_context

        def make(user_dir, folders, standalone=False, **options):
            context = original(user_dir, folders, standalone, **options)
            context.dist_dir = str(self.dist)
            return context

        patcher = patch("manager.devserver.make_context", make)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = TestClient(TestServer(make_app(self.user_dir)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_health_and_version_under_both_prefixes(self):
        for prefix in ("", "/api"):
            response = await self.client.get(f"{prefix}/lm/health-check")
            self.assertEqual((response.status, await response.json()), (200, {"status": "ok"}))
            response = await self.client.get(f"{prefix}/lm/version-info")
            self.assertEqual(await response.json(), version_info())
        self.assertIn("has_git", version_info())

    async def test_settings_round_trip_and_masking(self):
        body = await (await self.client.get("/lm/settings")).json()
        self.assertEqual(body["settings"]["download_queue_max_concurrent"], 2)
        self.assertIs(body["settings"]["civitai_api_key_set"], False)
        response = await self.client.post("/lm/settings", json={"download_queue_max_concurrent": 4, "civitai_api_key": "topsecret", "proxy_password": "pw"})
        self.assertEqual((response.status, await response.json()), (200, {"success": True}))
        text = await (await self.client.get("/api/lm/settings")).text()
        self.assertNotIn("topsecret", text)
        self.assertNotIn('"pw"', text)
        settings = (await (await self.client.get("/lm/settings")).json())["settings"]
        self.assertEqual((settings["download_queue_max_concurrent"], settings["civitai_api_key_set"], settings["proxy_password_set"]), (4, True, True))
        await self.client.post("/lm/settings", json={"proxy_password": "__DELETE__"})
        self.assertIs((await (await self.client.get("/lm/settings")).json())["settings"]["proxy_password_set"], False)

    async def test_settings_carry_the_file_location_and_the_server_start(self):
        settings = (await (await self.client.get("/lm/settings")).json())["settings"]
        self.assertTrue(settings["settings_file"].endswith("/settings.json"))
        self.assertNotIn("\\", settings["settings_file"])
        self.assertIsInstance(settings["server_started"], float)
        await self.client.post("/lm/settings", json={"download_queue_max_concurrent": 3})
        self.assertEqual((await (await self.client.get("/lm/settings")).json())["settings"]["server_started"], settings["server_started"])

    async def test_errors_are_json_400s(self):
        for payload in ({"nope": 1}, {"download_queue_max_concurrent": 0}):
            response = await self.client.post("/lm/settings", json=payload)
            body = await response.json()
            self.assertEqual((response.status, body["success"]), (400, False))
            self.assertTrue(body["error"])
        response = await self.client.post("/lm/settings", data="{bad", headers={"Content-Type": "application/json"})
        self.assertEqual((response.status, (await response.json())["success"]), (400, False))

    async def test_themes_list_and_serve(self):
        body = await (await self.client.get("/lm/ui/themes")).json()
        self.assertEqual(body["directory"], str(self.themes))
        self.assertEqual(body["themes"], [{"id": "sunset", "label": "Sunset", "scheme": "dark", "description": "", "href": "user-themes/sunset.css"}])
        response = await self.client.get("/lm-ui/user-themes/sunset.css")
        self.assertEqual((response.status, response.content_type), (200, "text/css"))
        self.assertEqual((await self.client.get("/lm-ui/user-themes/missing.css")).status, 404)

    async def test_theme_paths_cannot_escape(self):
        for path in ("/lm-ui/user-themes/..%2Fsecret.css", "/lm-ui/user-themes/%2e%2e/secret.css", "/lm-ui/user-themes/..\\secret.css", "/lm-ui/user-themes/sunset.txt"):
            response = await self.client.get(path)
            self.assertNotEqual(await response.text(), "secret", path)
            self.assertNotEqual(response.status, 200, path)

    async def test_ui_pages_get_a_relative_base(self):
        for path, base in (("/lm-ui/", "./"), ("/lm-ui/loras", "./"), ("/lm-ui/loras/detail", "../"), ("/lm-ui/a/b/c", "../../")):
            response = await self.client.get(path)
            self.assertEqual((response.status, response.content_type), (200, "text/html"))
            self.assertIn(f'<head><base href="{base}">', await response.text())
        self.assertEqual((await self.client.head("/lm-ui/")).status, 200)
        redirect = await self.client.get("/lm-ui", allow_redirects=False)
        self.assertEqual((redirect.status, redirect.headers["Location"]), (308, "lm-ui/"))

    async def test_ui_files_are_served_and_cannot_escape(self):
        response = await self.client.get("/lm-ui/assets/app-1.js")
        self.assertEqual((response.status, response.content_type), (200, "text/javascript"))
        self.assertIn("immutable", response.headers["Cache-Control"])
        self.assertEqual((await self.client.get("/lm-ui/assets/missing.js")).status, 404)
        for path in ("/lm-ui/..%2Fsecret.css", "/lm-ui/assets/..%2F..%2Fsecret.css", "/lm-ui/%2e%2e/secret.css", "/lm-ui/assets/..\\..\\secret.css"):
            response = await self.client.get(path)
            self.assertNotEqual(await response.text(), "secret", path)

    async def test_missing_build_answers_503(self):
        (self.dist / "index.html").unlink()
        response = await self.client.get("/lm-ui/")
        self.assertEqual(response.status, 503)
        self.assertIn("bun run build", await response.text())


class HelperTests(unittest.TestCase):
    def test_base_href_depth(self):
        self.assertEqual([base_href(tail) for tail in ("", "x", "x/", "x/y", "x/y/z")], ["./", "./", "./", "../", "../../"])

    def test_inject_base_replaces_an_existing_tag(self):
        self.assertEqual(inject_base('<head><base href="/"></head>', "a/b"), '<head><base href="../"></head>')

    def test_inside_refuses_escapes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder) / "root"
            root.mkdir()
            (root / "a.txt").write_text("a")
            (Path(folder) / "b.txt").write_text("b")
            self.assertEqual(inside(str(root), "a.txt"), os.path.realpath(root / "a.txt"))
            self.assertIsNone(inside(str(root), "../b.txt"))
            self.assertIsNone(inside(str(root), "..\\b.txt"))
            self.assertIsNone(inside(str(root), "missing.txt"))
            self.assertEqual(list_themes(str(root)), [])


class CommittedDistTests(unittest.IsolatedAsyncioTestCase):
    """The web app that ships in the pack: found next to the package whatever the pack folder is called, and every file its index names is served."""

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.client = TestClient(TestServer(make_app(directory.name, folders=lambda name: [])))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    def test_the_folder_is_found_from_the_package_location(self):
        self.assertEqual(manager.PACK_DIR, str(Path(manager.__file__).resolve().parents[1]))
        self.assertTrue((Path(manager.PACK_DIR) / "ui" / "dist" / "index.html").is_file())

    async def test_index_assets_and_the_fallback_for_a_client_route(self):
        import re
        for path, base in (("/lm-ui/", "./"), ("/lm-ui/loras/open", "../")):
            response = await self.client.get(path)
            html = await response.text()
            self.assertEqual(response.status, 200, path)
            self.assertIn(f'<base href="{base}">', html)
        files = re.findall(r'(?:src|href)="\./([^"]+)"', html)
        self.assertTrue(any(name.startswith("assets/") for name in files), html)
        for name in files:
            self.assertEqual((await self.client.get("/lm-ui/" + name)).status, 200, name)
        self.assertEqual((await self.client.get("/lm-ui/assets/missing.js")).status, 404)


class InstallTests(unittest.TestCase):
    def test_install_is_a_no_op_when_switched_off(self):
        server = Mock()
        with patch.dict(os.environ, {"MOOBOX_MANAGER": "0"}):
            self.assertFalse(manager.install(server, lambda: "/user", lambda name: []))
        server.routes.assert_not_called()
        self.assertEqual(server.mock_calls, [])

    def test_install_registers_the_routes_with_the_flag(self):
        from aiohttp import web
        server = Mock()
        server.routes = web.RouteTableDef()
        with patch.dict(os.environ):
            os.environ.pop("MOOBOX_MANAGER", None)
            self.assertTrue(manager.install(server, lambda: "/user", lambda name: []))
        paths = {route.path for route in server.routes}
        self.assertTrue({"/lm/health-check", "/lm/settings", "/lm-ui/{tail:.*}"} <= paths)
        self.assertTrue({"/lm/get-registry", "/lm/register-nodes", "/lm/update-lora-code", "/lm/update-node-widget", "/lm/bridge/reply", "/lm/recipe/{id}/send-workflow"} <= paths)

    def test_install_hands_the_bridge_its_transport(self):
        from aiohttp import web
        server, transport = Mock(), Mock()
        server.routes = web.RouteTableDef()
        with patch("manager.register") as register:
            self.assertTrue(manager.install(server, lambda: "/user", lambda name: [], bridge_transport=transport))
        context = register.call_args.args[1]
        self.assertIs(context.bridge.transport, transport)
        self.assertFalse(context.bridge.standalone)


if __name__ == "__main__":
    unittest.main()
