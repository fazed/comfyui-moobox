"""The ComfyUI bridge: the registry of send targets, the events to one editor tab and the waiters for its replies.

The transport is an object with `send(event, data, sid)` and `connected() -> set of sids`; without one the manager runs standalone.
Reports and waiters live in memory only. No aiohttp or ComfyUI imports; nothing runs while idle.
"""
from __future__ import annotations

import asyncio
import re
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass

from .library import normalise_path, path_key
from .sidecar import DetailError

LORA_CODE = "moobox_lm.lora_code"
WIDGET = "moobox_lm.widget"
OPEN_WORKFLOW = "moobox_lm.open_workflow"
CAPTURE_WORKFLOW = "moobox_lm.capture_workflow"
READ_CANVAS = "moobox_lm.read_canvas"
WAITS = {LORA_CODE: 5.0, WIDGET: 5.0, OPEN_WORKFLOW: 10.0, CAPTURE_WORKFLOW: 15.0, READ_CANVAS: 10.0}

REPORT_LIMIT = 1024 * 1024
REPLY_LIMIT = 32 * 1024 * 1024
MAX_TABS = 16
MAX_NODES = 2000
MAX_TARGETS = 256
MAX_CODE = 16384
MAX_VALUE = 4096
CLIENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SHA = re.compile(r"^[0-9a-f]{64}$")
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
LORA_TAG = re.compile(rf"<lora:([^>]+?)(?::({NUMBER}))?(?::({NUMBER}))?>", re.IGNORECASE)
PROMPT_TARGET = "send_prompt_target"
NOT_REPORTED = "Node not found in the open workflow."
OLD_PAGE = "The open ComfyUI page still runs an older version of MooBox. Reload it in the browser and open the workflow again."
# The first VERSION of web/bridge.js that asks before a library workflow replaces a tab with unsaved changes.
ASKS_FIRST = 2
NO_ANSWER = "No answer for this node."
LATE = "ComfyUI did not answer in time."
CAPTURE_ERRORS = {"not_open": "The tab no longer has this workflow open.", "cancelled": "The update was cancelled in the editor."}


def kind(word: str, code: str, status: int, message: str, **extra) -> DetailError:
    """A failure the UI recognises by its exact `error` word; the sentence goes in `message`."""
    error = DetailError(code, word, status)
    error.extra = {"message": message, **extra}
    return error


def invalid(message: str) -> DetailError:
    return DetailError("invalid_parameter", message, 400)


def send_failed(message: str, results: list | None = None) -> DetailError:
    error = DetailError("send_failed", message, 400)
    error.extra = {"results": results} if results is not None else None
    return error


def empty_registry(status: int = 409) -> DetailError:
    return kind("Empty Registry", "empty_registry", status, "No open ComfyUI tab has reported a node that can take this.")


def text(value, low: int, high: int) -> bool:
    return isinstance(value, str) and low <= len(value) <= high


def integer(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def lora_names(code: str) -> list[str]:
    return [match.group(1) for match in LORA_TAG.finditer(code)]


def node_key(node_id, graph_id) -> str:
    return str(node_id) if graph_id is None else f"{graph_id}:{node_id}"


def clean_node(node) -> dict:
    """A ReportNode with unknown keys dropped."""
    if not isinstance(node, dict):
        raise invalid("Every node must be an object.")
    capabilities = node.get("capabilities")
    if not isinstance(capabilities, dict):
        raise invalid("capabilities must be an object.")
    names = capabilities.get("widget_names")
    checks = (
        integer(node.get("id")) and node["id"] >= 0,
        node.get("graph_id") is None or text(node["graph_id"], 1, 64),
        node.get("graph_name") is None or text(node["graph_name"], 0, 200),
        text(node.get("title"), 0, 200),
        text(node.get("comfy_class"), 1, 200),
        integer(node.get("mode")),
        isinstance(node.get("exclude_send"), bool),
        node.get("marker_role") in (None, PROMPT_TARGET),
        isinstance(names, list) and len(names) <= 64 and all(text(name, 1, 100) for name in names),
        *(isinstance(capabilities.get(key), bool) for key in ("supports_lora", "has_text_widget", "text_widget_connected")),
    )
    if not all(checks):
        raise invalid(f"Node {node.get('id')!r} does not have the fields of a report node.")
    return {"id": node["id"], "graph_id": node.get("graph_id"), "graph_name": node.get("graph_name"), "title": node["title"], "comfy_class": node["comfy_class"],
            "mode": node["mode"], "exclude_send": node["exclude_send"], "marker_role": node.get("marker_role"),
            "capabilities": {"supports_lora": capabilities["supports_lora"], "widget_names": list(names), "has_text_widget": capabilities["has_text_widget"],
                             "text_widget_connected": capabilities["text_widget_connected"]}}


def clean_workflow(value) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or not text(value.get("file_path"), 1, 4096) or not isinstance(value.get("dirty"), bool) \
            or not (value.get("sha256") == "" or (isinstance(value.get("sha256"), str) and SHA.match(value["sha256"]))):
        raise invalid("workflow must be null or {file_path, sha256 (64 hex or empty), dirty}.")
    return {"file_path": value["file_path"], "sha256": value["sha256"], "dirty": value["dirty"]}


def targets_of(value, required: bool) -> list[dict] | None:
    """node_ids of B3/B4 as [{node_id, graph_id}]; None for a broadcast."""
    if value is None and not required:
        return None
    if not isinstance(value, list) or len(value) > MAX_TARGETS or (required and not value):
        raise invalid(f"node_ids must be a list of {1 if required else 0} to {MAX_TARGETS} entries.")
    targets = []
    for entry in value:
        node_id = entry.get("node_id") if isinstance(entry, dict) else None
        graph_id = entry.get("graph_id") if isinstance(entry, dict) else None
        if not (integer(node_id) or text(node_id, 1, 64)) or not (graph_id is None or text(graph_id, 1, 64)):
            raise invalid("Every entry of node_ids must be {node_id: integer or text, graph_id: text or null}.")
        targets.append({"node_id": int(node_id) if isinstance(node_id, str) and node_id.isascii() and node_id.isdigit() else node_id, "graph_id": graph_id})
    return targets if targets or required else None


def mode_of(body: dict, modes: tuple[str, ...]) -> str:
    mode = body.get("mode", "append")
    if mode not in modes:
        raise invalid(f"mode must be {', '.join(modes[:-1])} or {modes[-1]}.")
    return mode


def excluded(node: dict, exclusions) -> bool:
    """The rule of ui/utils/workflow.ts isExcluded: a marked node passes the settings, an excluded one never does."""
    if node["exclude_send"]:
        return True
    if node["marker_role"]:
        return False
    exclusions = exclusions if isinstance(exclusions, dict) else {}
    if node["comfy_class"] in (exclusions.get("node_classes") or []):
        return True
    title = node["title"].lower()
    return any(isinstance(pattern, str) and pattern.strip() and pattern.strip().lower() in title for pattern in exclusions.get("title_patterns") or [])


def results_reply(body: dict) -> dict | None:
    results = body.get("results")
    if not isinstance(results, list):
        return None
    for item in results:
        if not isinstance(item, dict) or not isinstance(item.get("success"), bool) or isinstance(item.get("node_id"), bool) or not isinstance(item.get("node_id"), (int, str)) \
                or not (item.get("graph_id") is None or isinstance(item["graph_id"], str)) or not (item.get("error") is None or isinstance(item["error"], str)):
            return None
    return {"results": results}


def open_reply(body: dict) -> dict | None:
    """`name` and `missing_nodes` come with a workflow that belongs to no file; `conflict` says that the tab of the file has unsaved changes."""
    if text(body.get("error"), 1, 2000):
        return {"error": body["error"]}
    if body.get("conflict") is True:
        return {"conflict": True}
    missing = body.get("missing_nodes", [])
    if body.get("opened") is not True or not text(body.get("name", ""), 0, 200) or not isinstance(missing, list) or len(missing) > 100 or not all(text(name, 0, 200) for name in missing):
        return None
    return {"opened": True, "name": body.get("name", ""), "missing_nodes": missing}


def canvas_reply(body: dict) -> dict | None:
    if text(body.get("error"), 1, 2000):
        return {"error": body["error"]}
    prompt = body.get("prompt")
    return {"prompt": prompt} if isinstance(prompt, dict) and all(isinstance(node, dict) and isinstance(node.get("inputs"), dict) for node in prompt.values()) else None


def capture_reply(body: dict) -> dict | None:
    if body.get("error") in ("not_open", "cancelled"):
        return {"error": body["error"]}
    return {"workflow": body["workflow"]} if isinstance(body.get("workflow"), dict) else None


REPLIES = {LORA_CODE: results_reply, WIDGET: results_reply, OPEN_WORKFLOW: open_reply, CAPTURE_WORKFLOW: capture_reply, READ_CANVAS: canvas_reply}


@dataclass
class Report:
    client_id: str
    nodes: dict[str, dict]
    workflow: dict | None
    workflow_name: str
    # VERSION of web/bridge.js in the page; 0 for a page from before it was reported.
    version: int
    seen: float
    serial: int


@dataclass
class Waiter:
    sid: str
    event: str
    future: asyncio.Future
    saved: asyncio.Future | None


class Capture:
    """The graph a tab sent for K4. `finish(answer)` gives the waiting B5 request its answer; the first call wins."""

    def __init__(self, client_id: str, workflow: dict, saved: asyncio.Future):
        self.client_id = client_id
        self.workflow = workflow
        self.saved = saved

    def finish(self, answer: dict) -> None:
        if not self.saved.done():
            self.saved.set_result(answer)


class Bridge:
    def __init__(self, transport=None, clock=time.monotonic):
        self.transport = transport
        self.clock = clock
        self.waits = dict(WAITS)
        self.reports: dict[str, Report] = {}
        self.waiters: dict[str, Waiter] = {}
        self.serial = 0

    @property
    def standalone(self) -> bool:
        return self.transport is None

    def require(self, status: int = 400) -> None:
        if self.transport is None:
            raise kind("Standalone Mode Active", "standalone", status, "MooBox LM runs without ComfyUI here, so there is no editor to send to.")

    def live(self) -> list[Report]:
        """The reports of connected tabs, oldest first."""
        connected = self.transport.connected() if self.transport is not None else set()
        return sorted((report for report in self.reports.values() if report.client_id in connected), key=lambda report: (report.seen, report.serial))

    def target(self) -> Report | None:
        reports = self.live()
        return reports[-1] if reports else None

    def register(self, body) -> int:
        """B2: replace the report of one tab whole; at most MAX_TABS are kept."""
        self.require()
        if not isinstance(body, dict):
            raise invalid("The request body must be a JSON object.")
        client_id, nodes, name = body.get("client_id"), body.get("nodes"), body.get("workflow_name", "")
        if not isinstance(client_id, str) or not CLIENT_ID.match(client_id):
            raise invalid("client_id must be 1 to 64 characters of letters, digits, _ and -.")
        if not isinstance(nodes, list) or len(nodes) > MAX_NODES:
            raise invalid(f"nodes must be a list of at most {MAX_NODES} nodes.")
        if not text(name, 0, 200):
            raise invalid("workflow_name must be a text of at most 200 characters.")
        workflow = clean_workflow(body.get("workflow"))
        keyed: dict[str, dict] = {}
        for node in nodes:
            node = clean_node(node)
            keyed.setdefault(node_key(node["id"], node["graph_id"]), node)
        self.serial += 1
        self.reports.pop(client_id, None)
        self.reports[client_id] = Report(client_id, keyed, workflow, name, body["version"] if integer(body.get("version")) else 0, self.clock(), self.serial)
        while len(self.reports) > MAX_TABS:
            oldest = min(self.reports.values(), key=lambda report: (report.seen, report.serial))
            del self.reports[oldest.client_id]
        return len(keyed)

    def registry(self) -> dict:
        """B1: the nodes of the target tab."""
        self.require(503)
        reports = self.live()
        if not reports or not reports[-1].nodes:
            raise empty_registry(200)
        tab = reports[-1]
        return {"nodes": dict(tab.nodes), "node_count": len(tab.nodes), "tab_count": len(reports), "client_id": tab.client_id, "workflow_name": tab.workflow_name}

    def states(self) -> list[dict]:
        """K3: the workflow link of every connected tab that holds one."""
        return [{"client_id": report.client_id, "file_path": normalise_path(report.workflow["file_path"]), "sha256": report.workflow["sha256"], "dirty": report.workflow["dirty"]}
                for report in self.live() if report.workflow]

    async def ask(self, sid: str, event: str, data: dict, late: DetailError, saved: asyncio.Future | None = None) -> dict:
        """Emit one event to one tab and wait for its B5 reply; `late` is raised when none comes in time.
        With `saved`, a reply carrying a workflow keeps its B5 request open until that future has the answer."""
        request_id = secrets.token_hex(16)
        waiter = self.waiters[request_id] = Waiter(sid, event, asyncio.get_running_loop().create_future(), saved)
        try:
            self.transport.send(event, {"request_id": request_id, **data}, sid)
            return await asyncio.wait_for(waiter.future, self.waits[event])
        except asyncio.TimeoutError:  # a class of its own before Python 3.11
            raise late from None
        finally:
            del self.waiters[request_id]

    async def reply(self, body) -> dict:
        """B5: hand a tab's reply to the request that waits for it."""
        if not isinstance(body, dict) or not isinstance(body.get("request_id"), str) or not isinstance(body.get("client_id"), str):
            raise invalid("A reply needs request_id and client_id.")
        waiter = self.waiters.get(body["request_id"])
        if waiter is None or waiter.sid != body["client_id"] or waiter.future.done():
            raise DetailError("unknown_request", "No request is waiting for this reply.", 404)
        answer = REPLIES[waiter.event](body)
        if answer is None:
            raise invalid("The reply does not fit the event it answers.")
        waiter.future.set_result(answer)
        if waiter.saved is not None and "workflow" in answer:
            return await asyncio.shield(waiter.saved)
        return {}

    async def deliver(self, event: str, planned: list[tuple[dict, str | None]], data: dict) -> list[dict]:
        """Send the targets without an error to the target tab and merge its results into the planned list (4.4 steps 4 and 5)."""
        tab = self.target()
        sendable = [target for target, error in planned if error is None]
        results = [{**target, "success": False, "error": error} for target, error in planned]
        if not sendable:
            raise send_failed(results[0]["error"], results)
        answer = await self.ask(tab.client_id, event, {"targets": sendable, **data}, DetailError("timeout", LATE, 504))
        answered: dict[tuple, dict] = {}
        for item in answer["results"]:
            answered.setdefault((item["node_id"], item.get("graph_id")), item)
        for result, (target, error) in zip(results, planned):
            if error is not None:
                continue
            item = answered.get((target["node_id"], target["graph_id"]))
            if item is not None and item["success"]:
                result["success"] = True
                del result["error"]
            else:
                result["error"] = (item or {}).get("error") or NO_ANSWER
        if not any(result["success"] for result in results):
            raise send_failed(results[0]["error"], results)
        return results

    def plan(self, targets: list[dict], accepts) -> list[tuple[dict, str | None]]:
        tab = self.target()
        if tab is None or not tab.nodes:
            raise empty_registry()
        planned = []
        for target in targets:
            node = tab.nodes.get(node_key(target["node_id"], target["graph_id"]))
            planned.append((target, None if node is not None and accepts(node) else NOT_REPORTED))
        return planned

    async def send_lora_code(self, body, exclusions) -> list[dict]:
        """B3: the results per target. Recording `last_sent_at` is the caller's job."""
        self.require()
        if not isinstance(body, dict):
            raise invalid("The request body must be a JSON object.")
        code = body.get("lora_code")
        if not text(code, 1, MAX_CODE) or not LORA_TAG.search(code):
            raise invalid(f"lora_code must be 1 to {MAX_CODE} characters holding at least one <lora:NAME> tag.")
        mode = mode_of(body, ("append", "prepend", "replace"))
        tab = self.target()
        # A client_id names the tab the UI chose its nodes in; node ids of another tab would hit the wrong nodes.
        if "client_id" in body and tab is not None and body["client_id"] != tab.client_id:
            raise DetailError("tab_changed", "The ComfyUI tab changed since the nodes were listed. Pick the nodes again.", 409)
        targets = targets_of(body.get("node_ids"), required=False)
        if targets is None:
            nodes = tab.nodes.values() if tab is not None else []
            targets = [{"node_id": node["id"], "graph_id": node["graph_id"]} for node in nodes
                       if node["capabilities"]["supports_lora"] and node["mode"] == 0 and not excluded(node, exclusions)]
            if not targets:
                raise empty_registry()
        planned = self.plan(targets, lambda node: node["capabilities"]["supports_lora"])
        return await self.deliver(LORA_CODE, planned, {"code": code, "mode": mode})

    async def send_widget(self, body) -> list[dict]:
        """B4: set a widget or inject prompt text on the listed nodes."""
        self.require()
        if not isinstance(body, dict):
            raise invalid("The request body must be a JSON object.")
        if "widget_name" in body and "action" in body:
            raise invalid("Send either widget_name or action, not both.")
        value = body.get("value")
        if not text(value, 1, MAX_VALUE):
            raise invalid(f"value must be 1 to {MAX_VALUE} characters.")
        if "action" in body:
            if body["action"] != "inject_text":
                raise invalid("action must be inject_text.")
            data = {"action": "inject_text", "value": value, "mode": mode_of(body, ("append", "replace"))}

            def accepts(node):
                capabilities = node["capabilities"]
                return (capabilities["has_text_widget"] or node["marker_role"] == PROMPT_TARGET) and not capabilities["text_widget_connected"]
        elif text(body.get("widget_name"), 1, 100):
            name = body["widget_name"]
            data = {"action": "set_widget", "widget_name": name, "value": value}

            def accepts(node):
                return name in node["capabilities"]["widget_names"]
        else:
            raise invalid("Send widget_name (1 to 100 characters) or action inject_text.")
        planned = self.plan(targets_of(body.get("node_ids"), required=True), accepts)
        return await self.deliver(WIDGET, planned, data)

    async def open_workflow(self, workflow: dict, format: str, name: str, file_path: str | None, sha256: str | None, discard: bool = False) -> dict:
        """B6 and K1 (4.8 steps 2 to 4): open a document in the target tab, which may have no send target. Without `file_path` it gets a new
        workflow tab under a name that is free; the answer holds that name and the node types ComfyUI does not have. With it, a tab that has
        unsaved changes to that file is replaced only with `discard`. A page too old to check that gets no library workflow."""
        self.require()
        tab = self.target()
        if tab is None:
            raise DetailError("no_tab", "No ComfyUI tab is open.", 409)
        if file_path is not None and tab.version < ASKS_FIRST:
            raise DetailError("old_page", OLD_PAGE, 409)
        data = {"workflow": workflow, "format": format, "name": name, "file_path": file_path, "sha256": sha256, "discard": discard}
        answer = await self.ask(tab.client_id, OPEN_WORKFLOW, data, DetailError("timeout", LATE, 504))
        if "error" in answer:
            raise send_failed(answer["error"])
        if "conflict" in answer:
            raise kind("unsaved_changes", "unsaved_changes", 409, "This workflow is open in ComfyUI with changes that are not saved.")
        return answer

    async def read_canvas(self, client_id: str) -> dict:
        """The workflow of a tab in API format, as ComfyUI would queue it now."""
        answer = await self.ask(client_id, READ_CANVAS, {}, DetailError("timeout", LATE, 504))
        if "error" in answer:
            raise send_failed(answer["error"])
        return answer["prompt"]

    @asynccontextmanager
    async def capture(self, file_path: str):
        """K4 (6.4 steps 2 to 4): ask the tab that holds this file for its graph; dirty tabs first, then the newest.

        Yields a Capture; the caller compares and writes, then calls `finish({saved: True, sha256})`. A DetailError raised inside
        answers the tab `{saved: False, error: <its error text>}`; any other way out answers that the workflow was not saved.
        """
        self.require()
        key = path_key(file_path)
        holders = [report for report in self.live() if report.workflow and path_key(report.workflow["file_path"]) == key]
        if not holders:
            raise kind("not_open", "not_open", 400, "No ComfyUI tab has this workflow open.")
        holder = max(holders, key=lambda report: (report.workflow["dirty"], report.seen, report.serial))
        saved = asyncio.get_running_loop().create_future()
        capture = None
        try:
            answer = await self.ask(holder.client_id, CAPTURE_WORKFLOW, {"file_path": holder.workflow["file_path"]}, kind("timeout", "timeout", 400, LATE), saved)
            if "error" in answer:
                raise kind(answer["error"], answer["error"], 400, CAPTURE_ERRORS[answer["error"]])
            capture = Capture(holder.client_id, answer["workflow"], saved)
            yield capture
        except DetailError as error:
            if capture is not None:
                capture.finish({"saved": False, "error": str(error)})
            raise
        finally:
            if not saved.done():
                saved.set_result({"saved": False, "error": "The workflow could not be saved."})
