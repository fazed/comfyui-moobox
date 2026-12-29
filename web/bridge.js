import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { classFacts, contentKey, findNode, injectText, matchOption, nextMarker, promptWidget, reportNodes, socketLinked, trackedWorkflow, usageBody, withoutMarker } from "./bridgestate.js";
import { managerFound, managerProbe } from "./modernui.js";

const HEADERS = { "X-LM-Client": "moobox-canvas" };
const DEBOUNCE_MS = 300;
const REMEMBERED_RUNS = 50;
const MARKERS = [["prompt", "Send Prompt Target"], ["exclude", "Not a Send Target"]];
const factsByClass = new Map();
const loraHandlers = new Map();
let bridge = null;

export { managerFound };

export const managerAvailable = () => managerProbe((path) => api.fetchApi(path, { headers: HEADERS }));

// A node class that takes LoRA code (event moobox_lm.lora_code) registers {applyLoraCode(node, code, mode)}.
export function registerLoraHandler(comfyClass, handler) {
  loraHandlers.set(comfyClass, handler);
}

function write(node, apply) {
  node.graph?.beforeChange?.();
  apply();
  node.graph?.afterChange?.();
  node.graph?.setDirtyCanvas?.(true, true);
}

function setWidget(node, name, value) {
  const widget = node.widgets?.find((item) => item.name === name);
  if (!widget || socketLinked(node, name)) return "No such setting on this node.";
  const values = widget.options?.values;
  const option = matchOption(typeof values === "function" ? values(widget, node) : values ?? [], value);
  if (option === null) return `${value} is not in the list of ${name}.`;
  write(node, () => {
    widget.value = option;
    widget.callback?.(option, app.canvas, node);
  });
}

function insertText(node, value, mode) {
  const prompt = promptWidget(node, factsByClass.get(node.comfyClass));
  if (!prompt || socketLinked(node, prompt.widget.name)) return "This node has no free text field.";
  const { widget } = prompt;
  const text = injectText(widget.value, value, mode);
  if (text === widget.value) return;
  write(node, () => {
    widget.value = text;
    widget.callback?.(text, app.canvas, node);
  });
}

function applyLoraCode(node, code, mode) {
  const handler = loraHandlers.get(node.comfyClass);
  if (!handler) return "This node takes no LoRA code.";
  handler.applyLoraCode(node, code, mode);
}

// Creates the bridge of this tab; the extension hooks use the newest one. `available` is the manager probe:
// nothing is posted unless it answered true.
export function createBridge(available) {
  let manager = false, disposed = false, timer = null, inFlight = false, again = false, force = false;
  let accepted = null, baseline = null, waitingForId = false;
  const runs = [];

  const post = (path, body) => api.fetchApi(path, { method: "POST", headers: { ...HEADERS, "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const reply = (requestId, answer) => post("/lm/bridge/reply", { request_id: requestId, client_id: api.clientId, ...answer });

  function schedule(trigger) {
    if (disposed) return;
    if (trigger === "focus" || trigger === "reconnected") force = true;
    clearTimeout(timer);
    timer = setTimeout(send, DEBOUNCE_MS);
  }

  function report() {
    const marker = trackedWorkflow(app.rootGraph);
    const name = app.extensionManager?.workflow?.activeWorkflow?.filename;
    return {
      client_id: api.clientId,
      nodes: reportNodes(app.rootGraph, (comfyClass) => factsByClass.get(comfyClass), (comfyClass) => loraHandlers.has(comfyClass)),
      workflow: marker && { file_path: marker.file_path, sha256: typeof marker.sha256 === "string" ? marker.sha256 : "", dirty: marker.dirty === true },
      workflow_name: typeof name === "string" ? name : "",
    };
  }

  async function send() {
    timer = null;
    if (!manager || !api.clientId || disposed) return;
    if (inFlight) { again = true; return; }
    const body = report();
    const text = JSON.stringify(body);
    if (!force && text === accepted) return;
    force = false;
    inFlight = true;
    try {
      const response = await post("/lm/register-nodes", body);
      accepted = response.ok ? text : null;
    } catch {
      accepted = null;
    } finally {
      inFlight = false;
      if (again) { again = false; schedule(); }
    }
  }

  function takeBaseline() {
    baseline = trackedWorkflow(app.rootGraph) ? contentKey(app.rootGraph.serialize()) : null;
  }

  // One undo step for all targets of a send: ComfyUI's undo listens to the canvas events.
  const results = (targets, apply) => {
    app.canvas.emitBeforeChange();
    const answers = targets.map(({ node_id, graph_id }) => {
      const node = findNode(app.rootGraph, node_id, graph_id);
      let error = node ? undefined : "Node not found.";
      if (node) {
        try { error = apply(node); } catch (thrown) { error = thrown?.message || String(thrown); }
      }
      return error ? { node_id, graph_id, success: false, error } : { node_id, graph_id, success: true };
    });
    app.canvas.emitAfterChange();
    return answers;
  };

  const handlers = {
    graphChanged(event) {
      const marker = trackedWorkflow(app.rootGraph);
      if (marker && marker.dirty !== true && baseline !== null && contentKey(event.detail) !== baseline) marker.dirty = true;
      schedule("graphChanged");
    },
    reconnected: () => schedule("reconnected"),
    status() {
      if (!api.clientId) return;
      api.removeEventListener("status", handlers.status);
      waitingForId = false;
      schedule("status");
    },
    async execution_success(event) {
      const promptId = event.detail?.prompt_id;
      if (!manager || typeof promptId !== "string" || !promptId || runs.includes(promptId)) return;
      runs.push(promptId);
      if (runs.length > REMEMBERED_RUNS) runs.shift();
      try {
        const response = await api.fetchApi(`/history/${encodeURIComponent(promptId)}`);
        if (!response.ok) return;
        const prompt = (await response.json())?.[promptId]?.prompt?.[2];
        if (prompt && typeof prompt === "object" && !disposed) await post("/lm/usage/record", usageBody(promptId, prompt));
      } catch { /* U1 is idempotent; a lost report is not retried */ }
    },
    "moobox_lm.lora_code"({ detail }) {
      reply(detail.request_id, { results: results(detail.targets ?? [], (node) => applyLoraCode(node, detail.code, detail.mode)) }).catch(() => {});
      schedule("lora_code");
    },
    "moobox_lm.widget"({ detail }) {
      const apply = detail.action === "inject_text"
        ? (node) => insertText(node, detail.value, detail.mode)
        : (node) => setWidget(node, detail.widget_name, detail.value);
      reply(detail.request_id, { results: results(detail.targets ?? [], apply) }).catch(() => {});
      schedule("widget");
    },
    async "moobox_lm.open_workflow"({ detail }) {
      let answer = { opened: true };
      try {
        if (detail.format === "api") await app.loadApiJson(detail.workflow, detail.name);
        else await app.loadGraphData(detail.workflow, true, true, detail.name);
        if (detail.file_path) {
          app.rootGraph.extra ??= {};
          app.rootGraph.extra.moobox_lm = { file_path: detail.file_path, sha256: detail.sha256, dirty: false };
          takeBaseline();
        }
      } catch (error) {
        answer = { error: error?.message || String(error) };
      }
      await reply(detail.request_id, answer).catch(() => {});
      schedule("open_workflow");
    },
    async "moobox_lm.capture_workflow"({ detail }) {
      const marker = trackedWorkflow(app.rootGraph);
      try {
        if (marker?.file_path !== detail.file_path) {
          await reply(detail.request_id, { error: "not_open" });
          return;
        }
        const response = await reply(detail.request_id, { workflow: withoutMarker(app.rootGraph.serialize()) });
        const saved = response.ok ? await response.json() : null;
        if (saved?.saved === true || saved?.error === "no_changes") {
          if (saved.saved === true) marker.sha256 = saved.sha256;
          marker.dirty = false;
          takeBaseline();
        }
      } catch { /* the manager answers the library page; the canvas shows nothing */ }
      schedule("capture_workflow");
    },
  };
  const onFocus = () => schedule("focus");

  for (const [type, handler] of Object.entries(handlers)) if (type !== "status") api.addEventListener(type, handler);
  window.addEventListener("focus", onFocus);
  if (!api.clientId) {
    waitingForId = true;
    api.addEventListener("status", handlers.status);
  }
  Promise.resolve(available).then((found) => {
    manager = found === true;
    if (manager && api.clientId) schedule("setup");
  });

  const instance = {
    schedule,
    afterConfigure() {
      takeBaseline();
      schedule("configure");
    },
    dispose() {
      disposed = true;
      clearTimeout(timer);
      timer = null;
      for (const [type, handler] of Object.entries(handlers)) if (type !== "status") api.removeEventListener(type, handler);
      if (waitingForId) api.removeEventListener("status", handlers.status);
      window.removeEventListener("focus", onFocus);
      if (bridge === instance) bridge = null;
    },
  };
  bridge = instance;
  return instance;
}

function markerMenu(node) {
  const current = node.properties?.moobox_send;
  return {
    content: "Mark as",
    has_submenu: true,
    submenu: {
      options: MARKERS.map(([value, label]) => ({
        content: current === value ? `${label} (on)` : label,
        callback: () => {
          const next = nextMarker(node.properties?.moobox_send, value);
          node.graph?.beforeChange?.();
          node.properties ??= {};
          if (next === null) delete node.properties.moobox_send;
          else node.properties.moobox_send = next;
          node.graph?.afterChange?.();
          bridge?.schedule("marker");
        },
      })),
    },
  };
}

app.registerExtension({
  name: "MooBox.Bridge",
  setup() {
    createBridge(managerAvailable());
  },
  beforeRegisterNodeDef(nodeType, nodeData) {
    factsByClass.set(nodeData.name, classFacts(nodeData));
  },
  afterConfigureGraph() {
    bridge?.afterConfigure();
  },
  getNodeMenuItems(node) {
    return [null, markerMenu(node)];
  },
});
