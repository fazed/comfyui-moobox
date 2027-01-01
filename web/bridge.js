import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { classFacts, contentKey, findNode, freeName, hasName, injectText, libraryTarget, matchOption, missingTypes, nextMarker, promptWidget, reportNodes, socketLinked, trackedWorkflow, usageBody, withoutMarker } from "./bridgestate.js";
import { managerFound, managerProbe } from "./modernui.js";

const HEADERS = { "X-LM-Client": "moobox-canvas" };
const DEBOUNCE_MS = 300;
const REMEMBERED_RUNS = 50;
// Raised when the manager may send this page something an older one cannot do: 1 reads the canvas and opens a workflow in a tab of its own,
// 2 asks before a library workflow replaces a tab with unsaved changes.
const VERSION = 2;
const MARKERS = [["prompt", "Send Prompt Target"], ["exclude", "Not a Send Target"]];
const factsByClass = new Map();
const loraHandlers = new Map();
const openingListeners = new Set();
let bridge = null;

export { managerFound };

export const managerAvailable = () => managerProbe((path) => api.fetchApi(path, { headers: HEADERS }));

// A node class that takes LoRA code (event moobox_lm.lora_code) registers {applyLoraCode(node, code, mode)}.
export function registerLoraHandler(comfyClass, handler) {
  loraHandlers.set(comfyClass, handler);
}

// Calls `listener` when a workflow is about to open on the canvas, not when it is held back for a question; returns what stops it.
export function onWorkflowOpening(listener) {
  openingListeners.add(listener);
  return () => openingListeners.delete(listener);
}

const messageOf = (error) => String(error?.message || error).slice(0, 2000);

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
  let accepted = null, baseline = null, waitingForId = false, missing = [];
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
      version: VERSION,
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

  const load = (workflow, format, name, ...options) => (format === "api" ? app.loadApiJson(workflow, name, ...options) : app.loadGraphData(workflow, true, true, name, ...options));

  // Opens a workflow in a new tab, under a name that is free.
  async function loadFresh(workflow, format, name) {
    const store = app.extensionManager?.workflow;
    const before = store?.activeWorkflow?.path;
    try {
      // newWorkflow makes a frontend that knows it refuse to reuse a tab, whatever the name.
      const loaded = await load(workflow, format, name, { newWorkflow: true });
      if (loaded === false || (before !== undefined && store.activeWorkflow?.path === before)) throw new Error("ComfyUI could not load this workflow.");
    } catch (error) {
      const half = store?.activeWorkflow?.path !== before;
      throw new Error(half ? `${messageOf(error)} A new tab was opened, but the workflow in it may be incomplete.` : messageOf(error));
    }
  }

  function announceOpening() {
    for (const listener of openingListeners) listener();
  }

  // Opens a workflow that belongs to no file of the library, always in a new tab; it is not saved.
  async function openInNewTab({ workflow, format, name }) {
    const store = app.extensionManager?.workflow;
    const free = freeName(name, [...(store?.workflows ?? []), ...(store?.openWorkflows ?? [])]);
    missing = [];
    announceOpening();
    await loadFresh(format === "api" ? workflow : withoutMarker(workflow), format, free);
    return { opened: true, name: store?.activeWorkflow?.filename ?? free, missing_nodes: missing };
  }

  const isActive = (tab) => tab.path === app.extensionManager.workflow.activeWorkflow?.path;

  // The library file of a tab and whether it holds changes that are not in that file. ComfyUI's own isModified does not tell: it misses an
  // edit it has not recorded yet, and is also true for a workflow that ComfyUI only wrote down differently. In doubt there are changes.
  function linkOf(tab) {
    const active = isActive(tab);
    const marker = trackedWorkflow(active ? app.rootGraph : tab.activeState);
    if (!marker) return null;
    return { file_path: marker.file_path, unsaved: marker.dirty !== false || (active && (baseline === null || contentKey(app.rootGraph.serialize()) !== baseline)) };
  }

  // Brings another tab to the front with its own content, as a click on it does.
  async function showTab(tab) {
    const loaded = await app.loadGraphData(JSON.parse(JSON.stringify(tab.activeState)), true, true, tab);
    if (loaded === false || !isActive(tab)) throw new Error("ComfyUI could not show the tab of this workflow.");
  }

  // Opens a workflow of the library; its marker lets the library page follow and update the file, whatever the tab is called.
  async function openTracked(detail) {
    const { workflow, format, name, file_path, sha256 } = detail;
    const store = app.extensionManager?.workflow;
    const open = [...(store?.openWorkflows ?? [])];
    // After a reload of the page ComfyUI reads a tab only when it is shown. One that cannot be read counts as another workflow.
    for (const tab of open) if (tab.isTemporary && !tab.activeState && hasName(tab, name)) await tab.load?.().catch(() => {});
    const target = libraryTarget(detail, open, store?.workflows ?? [], linkOf);
    if (target.conflict) return { conflict: true };
    announceOpening();
    if (target.fresh) await loadFresh(workflow, format, target.name);
    else {
      // ComfyUI replaces a tab by its name only while it is the active one.
      if (target.tab && !isActive(target.tab)) await showTab(target.tab);
      const loaded = await load(workflow, format, target.tab?.path.replace(/^workflows\//, "").replace(/\.json$/i, "") ?? name);
      if (loaded === false) throw new Error("ComfyUI could not load this workflow.");
    }
    app.rootGraph.extra ??= {};
    app.rootGraph.extra.moobox_lm = { file_path, sha256, dirty: false };
    takeBaseline();
    return { opened: true };
  }

  const handlers = {
    graphChanged(event) {
      const marker = trackedWorkflow(app.rootGraph);
      if (marker && marker.dirty !== true && baseline !== null && contentKey(event.detail) !== baseline) marker.dirty = true;
      // The detail is the state ComfyUI keeps for this tab, for undo and for when the tab is not active.
      const kept = marker?.dirty === true ? trackedWorkflow(event.detail) : null;
      if (kept) kept.dirty = true;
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
      let answer;
      try {
        answer = await (detail.file_path ? openTracked(detail) : openInNewTab(detail));
      } catch (error) {
        answer = { error: messageOf(error) };
      }
      // The nodes of the new tab first: who gets the answer may ask for the canvas at once.
      clearTimeout(timer);
      await send();
      await reply(detail.request_id, answer).catch(() => {});
      schedule("open_workflow");
    },
    // The prompt ComfyUI would queue now. Only queueing draws and advances seeds, so reading leaves them as they are.
    async "moobox_lm.read_canvas"({ detail }) {
      try {
        const { output } = await app.graphToPrompt();
        const response = await reply(detail.request_id, { prompt: output });
        if (!response.ok) throw new Error("The workflow could not be sent to MooBox LM; it may be too large.");
      } catch (error) {
        await reply(detail.request_id, { error: messageOf(error) }).catch(() => {});
      }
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
    afterConfigure(missingNodes) {
      missing = missingTypes(missingNodes);
      takeBaseline();
      schedule("configure");
    },
    // Another workflow tab is on screen: a frontend that keeps the graph of every tab shows it again without configuring it.
    afterLoad() {
      takeBaseline();
      schedule("load");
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
  afterConfigureGraph(missingNodes) {
    bridge?.afterConfigure(missingNodes);
  },
  afterLoadGraph() {
    bridge?.afterLoad();
  },
  getNodeMenuItems(node) {
    return [null, markerMenu(node)];
  },
});
