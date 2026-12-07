"""Helpers tests: the fileops tree, placeholders, disk snapshots."""
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library_support import fixture, matches  # noqa: E402,F401
from manager.devserver import CONTEXT, make_app  # noqa: E402
from wait_support import until  # noqa: E402

import unittest  # noqa: E402

TREE = fixture("fileops_tree.json", "fileops")


def fileops(name):
    return fixture(name, "fileops")


def snapshot(root: Path, content: bool = True):
    """Names, sizes, modification times in ns, link targets and bytes of everything below root."""
    entries = {}
    for path in sorted(root.rglob("*")):
        relative = str(path.relative_to(root)).replace("\\", "/")
        if path.is_symlink():
            entries[relative] = ("link", os.readlink(path))
        elif path.is_dir():
            entries[relative] = ("dir",)
        else:
            stat = path.stat()
            entries[relative] = ("file", stat.st_size, stat.st_mtime_ns, path.read_bytes() if content else None)
    return entries


class FileopsCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.T = str(self.tmp).replace("\\", "/")
        self.L = self.T + "/loras"
        self.lib = self.tmp / "loras"
        self.build()
        self.app = make_app(str(self.tmp.parent / (self.tmp.name + "_user")), folders=lambda name: [str(self.lib)] if name == "loras" else [])
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.addCleanup(lambda: shutil.rmtree(str(self.tmp.parent / (self.tmp.name + "_user")), ignore_errors=True))
        self.ops = self.app[CONTEXT].fileops
        self.now = 1_800_000_000.0
        self.ops.clock = lambda: self.now
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle()
        self.fresh = snapshot(self.tmp)

    def build(self):
        roots = {"{L}": self.lib, "{S}": self.tmp / "loras2", "{O}": self.tmp / "outside"}
        self.lib.mkdir(parents=True, exist_ok=True)
        for folder in TREE["dirs"]:
            (self.lib / folder).mkdir(parents=True, exist_ok=True)
        for entry in TREE["files"]:
            base = roots[entry.get("in", "{L}")]
            path = base / entry["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            if "json" in entry:
                path.write_text(json.dumps(entry["json"], indent=2, ensure_ascii=False), encoding="utf-8")
            elif "text" in entry:
                path.write_text(entry["text"], encoding="utf-8")
            else:
                path.write_bytes(bytes(entry["size"]))
            os.utime(path, (entry["mtime"], entry["mtime"]))

    def expand(self, value):
        if isinstance(value, str):
            replacements = {"{T}": self.T, "{L}": self.L, "{S}": self.T + "/loras2", "{O}": self.T + "/outside", "{LB}": self.L.replace("/", "\\"), "{LU}": self.L.upper(),
                            "{BS}": "\\", "{NUL}": "\x00", "{A64}": "a" * 64, "{C64}": "c" * 64, "{SEP}": os.sep}
            for key, text in replacements.items():
                value = value.replace(key, text)
            return re.sub(r"\{N:([^}]*)\}", lambda match: match.group(1).replace("/", os.sep), value)
        if isinstance(value, list):
            return [self.expand(item) for item in value]
        if isinstance(value, dict):
            return {key: self.expand(item) for key, item in value.items()}
        return value

    async def reset(self):
        """Back to the fresh tree: wipe, rebuild and rescan."""
        self.ops.batches.index.clear()
        self.ops.batches.expired.clear()
        for child in list(self.tmp.iterdir()):
            shutil.rmtree(child, ignore_errors=True) if child.is_dir() else child.unlink()
        self.build()
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true", headers={"X-LM-Client": "lm-ui"})
        await self.wait_idle("loras")
        self.fresh = snapshot(self.tmp)

    async def call(self, method, path, **kwargs):
        given = kwargs.pop("headers", {})
        headers = given if "Sec-Fetch-Site" in given else {"X-LM-Client": "lm-ui", **given}
        response = await self.client.request(method, path, headers=headers, **kwargs)
        try:
            return response, await response.json(content_type=None)
        except ValueError:
            return response, None

    async def wait_idle(self, page=None):
        await asyncio.sleep(0.05)
        async def idle():
            return (await self.call("GET", "/api/lm/init-status" + (f"?page={page}" if page else "")))[1]["status"] != "initializing"
        await until(idle)
        await until(lambda: not self.app[CONTEXT].library._scanning())

    async def post(self, route, body):
        return await self.call("POST", f"/api/lm/{route}", json=self.expand(body))

    async def settings(self, **values):
        await self.call("POST", "/api/lm/settings", json=values)

    async def listed(self, query=""):
        return (await self.call("GET", f"/api/lm/loras/list?page_size=50&sort_by=name:asc{query}"))[1]
