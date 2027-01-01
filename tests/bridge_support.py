"""Helpers for the bridge tests: the LoRAs of tree.json, the fake transport and a tab that answers events. No test opens a socket to the outside."""
import asyncio
import copy
import itertools
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from library_support import fixture, matches  # noqa: E402
from manager.core.bridge import CAPTURE_WORKFLOW, LORA_CODE, OPEN_WORKFLOW, WIDGET  # noqa: E402
from manager.devserver import CONTEXT, make_app  # noqa: E402
from wait_support import until  # noqa: E402

TREE = fixture("tree.json", "bridge")
REGISTRY = fixture("registry_cases.json", "bridge")
SENDS = fixture("send_cases.json", "bridge")
ENDPOINTS = fixture("endpoint_cases.json", "bridge")
SG = "5a5a5a5a-0000-4000-8000-000000000001"
NOW = 1764500000
EVENTS = {LORA_CODE, WIDGET, OPEN_WORKFLOW, CAPTURE_WORKFLOW}
CANVAS = {"X-LM-Client": "moobox-canvas"}
CROSS_SITE = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
HEX32 = re.compile(r"^[0-9a-f]{32}$")


class FakeTabs:
    """The transport: `tabs` is the set of connected sids, every send is recorded, and `answer(event, data, sid)` (when set) runs as the tab."""

    def __init__(self):
        self.tabs = set()
        self.sent = []
        self.answer = None
        self.tasks = []

    def connected(self):
        return set(self.tabs)

    def send(self, event, data, sid):
        self.sent.append((event, copy.deepcopy(data), sid))
        if self.answer is not None:
            self.tasks.append(asyncio.get_running_loop().create_task(self.answer(event, data, sid)))


def node_of(entry):
    """A node of registry_cases.json: the template with the listed keys replaced (capabilities key by key)."""
    node = copy.deepcopy(REGISTRY["node_template"])
    for key, value in entry.items():
        if key == "capabilities":
            node["capabilities"].update(value)
        else:
            node[key] = value
    return node


def node_key(node):
    return str(node["id"]) if node["graph_id"] is None else f"{node['graph_id']}:{node['id']}"


class BridgeCase(unittest.IsolatedAsyncioTestCase):
    """A dev server over the LoRAs of tree.json with the fake transport put in place of ComfyUI's."""

    standalone = False

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.T = str(Path(directory.name)).replace("\\", "/")
        self.L, self.W, self.C = (f"{self.T}/{name}" for name in ("loras", "workflows", "wildcards"))
        for entry in TREE["files"]:
            if entry["in"] == "{L}":
                path = Path(self.L, entry["path"])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(self.sub(entry["json"]), indent=2), encoding="utf-8") if "json" in entry else path.write_bytes(bytes(entry["size"]))
        user = self.T + "_user"
        self.addCleanup(lambda: shutil.rmtree(user, ignore_errors=True))
        await self.start(user, lambda name: [self.L] if name == "loras" else [])

    async def start(self, user, folders, **options):
        self.app = make_app(user, folders=folders, **options)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.context = self.app[CONTEXT]
        self.bridge = self.context.bridge
        self.fake = FakeTabs()
        self.addCleanup(self.events_are_well_formed)
        if not self.standalone:
            self.bridge.transport = self.fake
        self.bridge.clock = itertools.count(1).__next__
        self.context.usage.now = lambda: NOW
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle()

    def events_are_well_formed(self):
        for event, data, sid in self.fake.sent:
            self.assertIn(event, EVENTS)
            self.assertTrue(isinstance(sid, str) and sid)
            self.assertRegex(data["request_id"], HEX32)

    def sub(self, value):
        if isinstance(value, str):
            if value == "SG":
                return SG
            value = re.sub(r"\{([0-9a-f])64\}", lambda match: match.group(1) * 64, value)
            for key in ("T", "L", "W", "C"):
                value = value.replace("{%s}" % key, getattr(self, key))
            return value
        if isinstance(value, list):
            return [self.sub(item) for item in value]
        if isinstance(value, dict):
            return {key: self.sub(item) for key, item in value.items()}
        return value

    async def call(self, method, path, headers=None, **kwargs):
        headers = {"X-LM-Client": "lm-ui", **(headers or {})}
        response = await self.client.request(method, path, headers={key: value for key, value in headers.items() if value is not None}, **kwargs)
        try:
            return response, await response.json(content_type=None)
        except ValueError:
            return response, None

    async def wait_idle(self):
        await asyncio.sleep(0.05)
        async def idle():
            return (await self.call("GET", "/api/lm/init-status"))[1]["status"] != "initializing"
        await until(idle)

    def report(self, name, client_id=None):
        """The B2 body of a report of registry_cases.json."""
        report = REGISTRY["reports"][name]
        body = {"client_id": client_id or report["client_id"], "workflow": report["workflow"], "nodes": [node_of(entry) for entry in report["nodes"]], "version": 2}
        if "workflow_name" in report:
            body["workflow_name"] = report["workflow_name"]
        return self.sub(body)

    def nodes(self, name):
        return {node_key(node): node for node in self.report(name)["nodes"]}

    async def register(self, body, status=200, **kwargs):
        response, answer = await self.call("POST", "/api/lm/register-nodes", json=body, headers=CANVAS, **kwargs)
        self.assertEqual(response.status, status, answer)
        return answer

    async def connect(self, sid, report):
        self.fake.tabs.add(sid)
        await self.register(self.report(report, sid))

    def tab_replies(self, reply, status=200):
        """Act as the tab: post `reply` to B5 for every recorded event; the answers land in self.replies."""
        self.replies = []
        reply = self.sub(reply)

        async def answer(event, data, sid):
            await asyncio.sleep(0)
            response, body = await self.call("POST", "/api/lm/bridge/reply", json={"request_id": data["request_id"], "client_id": sid, **reply}, headers=CANVAS)
            self.replies.append((response.status, body))
            self.assertEqual(response.status, status, body)
        self.fake.answer = answer

    async def settle(self):
        await asyncio.gather(*self.fake.tasks)
        self.fake.tasks.clear()

    def check(self, expected, actual, exact=False):
        problem = matches(self.sub(expected), actual, exact=exact)
        self.assertIsNone(problem, f"{problem}\nactual: {json.dumps(actual)[:1500]}")

    def check_exact(self, expected, actual):
        """body_exact of the fixtures; the sentence in `message` that goes with a failure word is allowed besides."""
        actual = {key: value for key, value in actual.items() if not (key == "message" and actual.get("success") is False)}
        self.check(expected, actual, exact=True)

    async def last_sent(self):
        response, body = await self.call("GET", "/api/lm/loras/list?page_size=100")
        return {item["file_path"][len(self.L) + 1:]: item["last_sent_at"] for item in body["items"]}
