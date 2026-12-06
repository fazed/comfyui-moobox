"""Previews (upload and URL), the SSRF rules and showing a location."""
import io
import json
import os
import re
import sys
import unittest
from pathlib import Path
from urllib.parse import quote

from aiohttp import FormData
from PIL import Image

from detail_support import DetailCase, detail, expand, snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core.netfetch import Response, system_resolver as netfetch_resolver
from manager.devserver import CONTEXT

PREVIEW = detail("preview_cases.json")
OPEN = detail("open_location_cases.json")
CONTENTS = PREVIEW["contents"]


def make_content(name: str) -> bytes:
    spec = CONTENTS[name]
    if "image" in spec:
        mode = spec.get("mode", "RGB")
        image = Image.new(mode, (spec["width"], spec["height"]), (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30))
        buffer = io.BytesIO()
        extra = {}
        if spec["image"] == "JPEG" and spec.get("exif_orientation"):
            exif = Image.Exif()
            exif[0x0112] = spec["exif_orientation"]
            extra["exif"] = exif
        if spec.get("frames"):
            extra.update(save_all=True, append_images=[Image.new(mode, image.size, (0, 0, 200))] * (spec["frames"] - 1))
        image.save(buffer, spec["image"], **extra)
        return buffer.getvalue()
    if "text" in spec:
        return spec["text"].encode("utf-8")
    return bytes.fromhex(spec["hex"]) + bytes(spec.get("pad", 0))


# Fixtures that refuse hosts or http: AGENTS.md now lets the user type any http(s) address.
SUPERSEDED = {"http://image.civitai.com/a.jpeg", "https://example.com/a.jpeg", "https://img/x.jpeg", "https://civitai.com.evil.test/a.jpeg", "https://evilcivitai.com/a.jpeg"}
SUPERSEDED_REDIRECTS = {"https://example.com/a.jpeg", "http://image.civitai.com/a.jpeg"}


class MediaCase(DetailCase):
    @property
    def detail_service(self):
        return self.app[CONTEXT].detail

    async def upload(self, model, content, level=None, order=("preview_file", "model_path", "nsfw_level"), name="x.png", mime="image/png", prefix="loras"):
        form = FormData()
        for part in order:
            if part == "preview_file" and content is not None:
                data = make_content(content) if isinstance(content, str) else content
                form.add_field("preview_file", io.BytesIO(data), filename=name, content_type=mime)
            elif part == "model_path" and model is not None:
                form.add_field("model_path", f"{self.root}/{model}")
            elif part == "nsfw_level" and level is not None:
                form.add_field("nsfw_level", level)
        return await self.call("POST", f"/api/lm/{prefix}/replace-preview", data=form, headers={"X-LM-Client": "lm-ui"})

    def temp_files(self):
        folder = self.tmp / "user" / "moobox" / "tmp"
        return sorted(path.name for path in folder.glob("*")) if folder.exists() else []

    def check_written(self, case):
        written = case.get("written")
        if not written:
            return
        path = self.lib / written["path"]
        self.assertTrue(path.exists(), written)
        if written.get("same_bytes"):
            return
        with Image.open(path) as image:
            self.assertEqual((image.format, image.width, image.height), (written["format"], written["width"], written["height"]))
            self.assertNotIn("exif", image.info)
            if written.get("has_alpha"):
                self.assertIn("A", image.mode)


class UploadTests(MediaCase):
    async def test_accepted_uploads(self):
        for case in PREVIEW["uploads"]:
            with self.subTest(case["name"]):
                await self.rebuild()
                before_list = await self.item(case["model"].split("/")[-1].split(".")[0])
                response, body = await self.upload(case["model"], case["content"], case.get("nsfw_level"), tuple(case.get("part_order", ("preview_file", "model_path", "nsfw_level"))),
                                                   case.get("upload_name", "x.png"), case.get("upload_type", "image/png"))
                self.assertEqual(response.status, 200, body)
                if "answer" in case:
                    expected = expand(case["answer"], self.root)
                    self.assertEqual((body["preview_nsfw_level"], re.sub(r"v=\d+", "v={V}", body["preview_url"])), (expected["preview_nsfw_level"], expected["preview_url"]))
                self.check_written(case)
                if case["written"].get("same_bytes"):
                    self.assertEqual((self.lib / case["written"]["path"]).read_bytes(), make_content(case["content"]))
                for gone in case["removed"]:
                    self.assertFalse((self.lib / gone).exists(), gone)
                if "sidecar" in case:
                    self.assert_sidecar(case)
                self.assertEqual(self.temp_files(), [])
                stem = case["model"].split("/")[-1].split(".")[0]
                item = await self.item(stem)
                self.assertEqual(item["preview_url"], body["preview_url"])
                self.assertNotEqual(item["preview_url"], before_list["preview_url"])
                _, scan = await self.get("/api/lm/loras/scan")
                self.assertEqual(scan["updated"], 0)
                served = await self.client.get(body["preview_url"])
                self.assertEqual(served.status, 200)
                await served.read()
                served.release()

    async def rebuild(self):
        from library_support import build_library
        for entry in self.spec["files"]:
            if "json" in entry or entry["path"].endswith((".png", ".jpeg", ".webp")) or entry["path"].endswith(".safetensors"):
                build_library(self.lib, {"files": [entry]})
        for stray in (self.lib / "styles").glob("ink.*"):
            if stray.suffix in (".gif", ".webp") :
                stray.unlink()
        for name in ("beta2.webp", "beta2.gif", "beta2.mp4", "beta2.webm", "styles/9lives.webp", "alpha.webp"):
            if name != "alpha.webp":
                (self.lib / name).unlink(missing_ok=True)
        build_library(self.lib, {"files": [e for e in self.spec["files"] if e["path"] in ("alpha.webp", "beta2.png", "beta2.preview.png", "styles/ink.jpeg")]})
        (self.lib / "styles" / "9lives.metadata.json").unlink(missing_ok=True)
        await self.get("/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle("loras")

    async def test_refusals_change_nothing(self):
        for case in PREVIEW["upload_refusals"]:
            with self.subTest(case["name"]):
                await self.rebuild()
                if case.get("before"):
                    (self.lib / "beta2.safetensors").unlink()
                before = snapshot(self.lib)
                if "json_body" in case:
                    response, body = await self.post("/api/lm/loras/replace-preview", expand(case["json_body"], self.root))
                else:
                    response, body = await self.upload(case.get("model"), case.get("content"), case.get("nsfw_level"), name=case.get("upload_name", "x.png"), mime=case.get("upload_type", "image/png"))
                self.assertEqual((response.status, body["code"]), (case["status"], case["code"]), (case["name"], body))
                self.assertEqual(snapshot(self.lib), before)
                self.assertEqual(self.temp_files(), [])
                if case.get("before"):
                    (self.lib / "beta2.safetensors").write_bytes(bytes(2000))

    async def test_cross_site_upload_is_blocked(self):
        response, body = await self.call("POST", "/api/lm/loras/replace-preview", data=FormData(), headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((response.status, body["code"]), (403, "csrf_blocked"))


class UrlTests(MediaCase):
    def serve(self, case):
        record = []
        serves = case.get("serves")
        service = self.detail_service
        service.resolver = lambda host: netfetch_resolver(host) if host[0].isdigit() else [case["resolves_to"]] if isinstance(case.get("resolves_to"), str) else list(case.get("resolves_to", ["93.184.216.34"]))
        calls = {"n": 0}

        def connector(scheme, host, address, path, headers, timeout):
            record.append({"host": host, "address": address, "headers": headers})
            calls["n"] += 1
            if serves is None:
                raise AssertionError("no connection expected")
            if "error" in serves:
                raise OSError(serves["error"])
            if "redirects" in serves and calls["n"] <= serves["redirects"]:
                return Response(302, {"location": "https://image.civitai.com/b.jpeg"}, iter([]))
            if serves.get("status") == 302 and calls["n"] == 1:
                return Response(302, {"location": serves["location"]}, iter([]))
            final = serves.get("then", serves)
            if final.get("status", 200) != 200:
                return Response(final["status"], {}, iter([]))
            data = make_content(final["content"])
            return Response(200, {"content-type": "image/jpeg"}, iter([data[i:i + 65536] for i in range(0, len(data), 65536)]))
        service.connector = connector
        return record

    async def test_allowed_urls_replace_the_preview(self):
        from library_support import build_library
        for case in PREVIEW["url_ok"]:
            with self.subTest(case["name"]):
                if case.get("add_files"):
                    build_library(self.lib, {"files": case["add_files"]})
                    await self.get("/api/lm/loras/scan")
                record = self.serve(case)
                body = {"model_path": f"{self.root}/{case['model']}", "image_url": case["image_url"], "nsfw_level": case["nsfw_level"]}
                response, answer = await self.post("/api/lm/loras/set-preview-from-url", body)
                self.assertEqual(response.status, 200, answer)
                self.check_written(case)
                for gone in case["removed"] if "removed" in case else []:
                    self.assertFalse((self.lib / gone).exists(), gone)
                for header in case.get("request_headers_absent", []):
                    self.assertTrue(all(header not in entry["headers"] for entry in record))
                self.assertEqual(self.temp_files(), [])
                self.assertTrue(all(entry["address"] == "93.184.216.34" for entry in record))

    async def test_any_public_host_is_allowed_for_a_typed_url(self):
        case = {"resolves_to": "93.184.216.34", "serves": {"status": 200, "content": "png_900x600"}}
        record = self.serve(case)
        response, _ = await self.post("/api/lm/loras/set-preview-from-url", {"model_path": f"{self.root}/beta2.safetensors", "image_url": "http://pictures.example.com/x.png", "nsfw_level": 1})
        self.assertEqual(response.status, 200)
        self.assertEqual((record[0]["host"], record[0]["address"]), ("pictures.example.com", "93.184.216.34"))

    async def test_refusals(self):
        for case in PREVIEW["url_refusals"]:
            if case.get("image_url") in SUPERSEDED or (case.get("serves") or {}).get("location") in SUPERSEDED_REDIRECTS:
                continue
            with self.subTest(case.get("image_url"), resolves_to=case.get("resolves_to"), serves=case.get("serves")):
                record = self.serve(case)
                before = snapshot(self.lib)
                body = {"model_path": f"{self.root}/beta2.safetensors", "image_url": case["image_url"]}
                if "nsfw_level" in case:
                    body["nsfw_level"] = case["nsfw_level"]
                response, answer = await self.post("/api/lm/loras/set-preview-from-url", body)
                self.assertEqual((response.status, answer["code"]), (case["status"], case["code"]), answer)
                self.assertEqual(snapshot(self.lib), before)
                self.assertEqual(self.temp_files(), [])
                if case["code"] in ("forbidden_url", "invalid_parameter") and "serves" not in case:
                    self.assertEqual(record, [], "no connection may be opened")


class LocationTests(MediaCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.out = self.tmp / "out"
        self.out.mkdir()
        (self.out / "secret.txt").write_text("secret")
        (self.lib / "notes.txt").write_text("n")
        self.launches, self.probes = [], []
        locations = self.detail_service.locations
        locations.launcher = lambda action, path, platform: self.launches.append((action, path))
        locations.env = {**os.environ, "DISPLAY": ":0"}
        locations.which = lambda name: "/usr/bin/xdg-open"
        locations.exists = lambda path: (self.probes.append(path), os.path.exists(path))[1]
        locations.isfile = lambda path: (self.probes.append(path), os.path.isfile(path))[1]
        self.detail_service.peer_of = lambda request: "127.0.0.1"

    def expand_paths(self, value):
        text = expand(value, self.root) if not isinstance(value, (int, dict)) else value
        if isinstance(text, str):
            text = text.replace("{OUT}", str(self.out).replace("\\", "/"))
            text = re.sub(r"\{N:([^}]*)\}", lambda match: match.group(1).replace("/", os.sep), text)
        return text

    async def run_case(self, route, case):
        self.launches.clear()
        self.probes.clear()
        for key, value in case.get("settings", {}).items():
            await self.call("POST", "/api/lm/settings", json={key: self.expand_paths(value)})
        body = case["body"] if "body" in case else {"file_path": self.expand_paths(case["file_path"])}
        path = "/api/lm/open-file-location" if route == "D9" else "/api/lm/models/open-sidecar-location"
        response, answer = await self.post(path, body)
        self.assertEqual(response.status, case.get("status", 200), (case, answer))
        if "code" in case:
            self.assertEqual(answer["code"], case["code"], case)
        else:
            self.assertEqual(answer, expand(case["answer"], self.root) if case["answer"] != {"success": True} else {"success": True}, case)
        expected = case.get("launch")
        launch = [(expected["action"], self.expand_paths(expected["path"]))] if expected else []
        if launch and sys.platform not in ("win32", "darwin") and launch[0][0] == "select":
            launch = [("open", launch[0][1].rsplit("/", 1)[0])]  # other systems open the folder instead of selecting the file
        self.assertEqual(self.launches, launch, case)
        if case.get("no_fs_call"):
            self.assertEqual(self.probes, [])

    async def test_d9_paths(self):
        for case in OPEN["D9_paths"]:
            await self.run_case("D9", case)

    async def test_d10_paths(self):
        for case in OPEN["D10_paths"]:
            await self.run_case("D10", case)
            await self.call("POST", "/api/lm/settings", json={"sidecar_storage_mode": "alongside"})

    async def test_modes(self):
        for case in OPEN["modes"]:
            with self.subTest(case["name"]):
                locations = self.detail_service.locations
                locations.platform = case["platform"]
                locations.env = case.get("env", {})
                locations.which = lambda name, case=case: "/usr/bin/xdg-open" if case.get("xdg_open", True) else None
                self.detail_service.peer_of = lambda request, case=case: case["peer"]
                self.launches.clear()
                if case.get("launcher_raises"):
                    def fail(action, path, platform):
                        raise OSError("cannot start")
                    locations.launcher = fail
                else:
                    locations.launcher = lambda action, path, platform: self.launches.append((action, path))
                path = "/api/lm/open-file-location" if case["route"] == "D9" else "/api/lm/models/open-sidecar-location"
                response, answer = await self.post(path, {"file_path": expand(case["file_path"], self.root)}, headers=case.get("headers", {}))
                self.assertEqual(response.status, 200, answer)
                self.assertEqual(answer, expand(case["answer"], self.root), case["name"])
                expected = case.get("launch")
                if expected:
                    shown = expand(expected["path"], self.root)
                    shown = re.sub(r"\{N:([^}]*)\}", lambda match: match.group(1).replace("/", "\\") if case["platform"] == "win32" else match.group(1), shown)
                    self.assertEqual(self.launches, [(expected["action"], shown)], case["name"])
                elif not case.get("launcher_raises"):
                    self.assertEqual(self.launches, [], case["name"])


if __name__ == "__main__":
    unittest.main()
