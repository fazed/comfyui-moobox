"""Helpers for the library tests: the fixture library, placeholders and answer comparison."""
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import quote

from aiohttp.test_utils import TestClient, TestServer

from wait_support import until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.devserver import CONTEXT, make_app

FIXTURES = Path(__file__).parent / "manager" / "fixtures" / "library"


def fixture(name, folder="library"):
    return json.loads((FIXTURES.parent / folder / name).read_text(encoding="utf-8"))


def build_library(root: Path, spec: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for folder in spec.get("dirs", []):
        (root / folder).mkdir(parents=True, exist_ok=True)
    for entry in spec["files"]:
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if "safetensors_header" in entry:
            header = json.dumps(entry["safetensors_header"]).encode()
            path.write_bytes(len(header).to_bytes(8, "little") + header + bytes(entry.get("data_bytes", 0)))
        elif "json" in entry:
            path.write_text(json.dumps(entry["json"], ensure_ascii=False), encoding="utf-8")
        elif "text" in entry:
            path.write_text(entry["text"], encoding="utf-8")
        else:
            path.write_bytes(b"\0" * entry["size"])
        if "mtime" in entry:
            os.utime(path, (entry["mtime"], entry["mtime"]))


def expand(value, root: str):
    """Replace {L}, {SEP} and {Q:...} in every string of a fixture value."""
    if isinstance(value, str):
        text = value.replace("{L}", root).replace("{M}", root).replace("{SEP}", os.sep)
        return re.sub(r"\{Q:([^}]*)\}", lambda match: quote(match.group(1), safe=""), text)
    if isinstance(value, list):
        return [expand(item, root) for item in value]
    if isinstance(value, dict):
        return {key: expand(item, root) for key, item in value.items()}
    return value


def matches(expected, actual, path="", exact=False) -> str | None:
    """None when `actual` contains `expected`; `<text>` and `<int>` are wildcards. Otherwise a description of the first difference."""
    if expected == "<text>":
        return None if isinstance(actual, str) and actual else f"{path}: expected non-empty text, got {actual!r}"
    if isinstance(expected, str) and expected.startswith("<") and expected.endswith(">") and expected not in ("<int>",):
        return None
    if expected == "<int>":
        return None if isinstance(actual, int) and actual >= 0 else f"{path}: expected integer, got {actual!r}"
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return f"{path}: expected an object, got {actual!r}"
        if exact and set(expected) != set(actual):
            return f"{path}: keys {sorted(actual)} differ from {sorted(expected)}"
        for key, value in expected.items():
            if key not in actual:
                return f"{path}.{key}: missing"
            problem = matches(value, actual[key], f"{path}.{key}", exact)
            if problem:
                return problem
        return None
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(expected) != len(actual):
            return f"{path}: expected {expected!r}, got {actual!r}"
        for index, (one, two) in enumerate(zip(expected, actual)):
            problem = matches(one, two, f"{path}[{index}]", exact)
            if problem:
                return problem
        return None
    return None if expected == actual and isinstance(expected, bool) == isinstance(actual, bool) else f"{path}: expected {expected!r}, got {actual!r}"


class LibraryTestCase(unittest.IsolatedAsyncioTestCase):
    """A dev server with the fixture library as the only loras root and an empty user folder."""

    spec_name = "library_tree.json"

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.lib = self.tmp / "loras"
        self.root = str(self.lib).replace("\\", "/")
        self.spec = fixture(self.spec_name)
        build_library(self.lib, self.spec)
        await self.start()

    async def start(self, folders=None):
        provider = folders or (lambda name: [str(self.lib)] if name == "loras" else [])
        self.app = make_app(str(self.tmp / "user"), folders=provider)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.service = self.app[CONTEXT].library
        self.held = threading.Event()

    def hold(self):
        self.held.clear()
        self.service.scan_hook = lambda: self.held.wait(15)

    def release(self):
        self.held.set()

    async def call(self, method, path, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        try:
            body = await response.json(content_type=None)
        except ValueError:
            body = None
        return response, body

    async def get(self, path, **kwargs):
        return await self.call("GET", path, **kwargs)

    async def first_scan(self):
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle("loras")
        # The page is idle before the start-up scans of the other libraries end; a scan or restore asked for now would be coalesced or refused.
        await until(lambda: not self.service._scanning())

    async def wait_idle(self, page=None):
        async def idle():
            body = (await self.get("/api/lm/init-status" + (f"?page={page}" if page else "")))[1]
            return body["status"] != "initializing" and body
        return await until(idle)

    async def check(self, case, **extra):
        """Run one fixture case {request, status, response|response_subset|body|headers_subset}."""
        case = expand(case, self.root)
        method, path = case["request"].split(" ", 1)
        response, body = await self.call(method, path, json=case.get("body") if method == "POST" else None, headers=case.get("headers"))
        self.assertEqual(response.status, case["status"], f"{case['request']}: {body}")
        if "response" in case:
            self.assertIsNone(matches(case["response"], body, exact=True), f"{case['request']}: {body}")
        if "response_subset" in case:
            self.assertIsNone(matches(case["response_subset"], body), f"{case['request']}: {body}")
        for key in case.get("absent", []):
            self.assertNotIn(key, body)
        for name, value in case.get("headers_subset", {}).items():
            self.assertEqual(response.headers.get(name), value)
        return response, body
