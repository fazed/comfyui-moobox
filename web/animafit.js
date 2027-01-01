import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { findModel, fitLabel, modelSize } from "./animastate.js";
import { outputKey } from "./previewstate.js";

// The main blocks of a model file by its request: a number for Anima, null for another model, undefined when the server does not know the file.
const families = new Map();

function modelBlocks({ name, folder }) {
  const path = `/moobox-model/family?name=${encodeURIComponent(name)}${folder ? `&folder=${folder}` : ""}`;
  if (!families.has(path)) {
    families.set(path, api.fetchApi(path).then(async (response) => (response.ok ? (await response.json()).blocks : undefined))
      .catch(() => { families.delete(path); }));
  }
  return families.get(path);
}

// Fills in, changes or hides one label in place.
function paint(el, label) {
  el.hidden = !label;
  el.textContent = label?.text ?? "";
  el.title = label?.title ?? "";
  if (label) el.dataset.tone = label.tone;
}

// Keeps the size labels of one node: `names` gives its LoRAs. It asks the server only when the LoRAs, the model or auto_remap changed.
export function fitLabels(node, names) {
  let blocks, model = "", lastRun, asked, answer = {}, tags = [], request, turn = 0, pending = false, stopped = false;
  const pill = document.createElement("span");
  pill.className = "mb-badge mb-model-size";
  pill.hidden = true;
  const tag = () => {
    const el = document.createElement("span");
    el.className = "mb-fit";
    el.hidden = true;
    return el;
  };
  const noClip = () => {
    const el = tag();
    el.className = "mb-fit mb-no-clip";
    paint(el, { text: "No CLIP", tone: "muted", title: "This LoRA has no text encoder part: its CLIP strength does nothing." });
    el.hidden = true;
    return el;
  };
  const missingBadge = () => {
    const el = document.createElement("span");
    el.className = "mb-badge mb-stack-missing";
    el.textContent = "missing";
    el.title = "ComfyUI finds no single LoRA file for this name: put the file back or choose the LoRA again.";
    return el;
  };
  const autoRemap = () => node.widgets?.find((item) => item.name === "auto_remap")?.value ?? true;
  const ask = async (list, signal) => {
    const response = await api.fetchApi("/moobox-lora/fit", { method: "POST", headers: { "Content-Type": "application/json" }, signal,
      body: JSON.stringify({ names: list, model_blocks: blocks ?? null, auto_remap: autoRemap() }) });
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    return (await response.json()).loras;
  };
  // The server leaves out the names it cannot find; only an answer that was asked for a name says so.
  const isLost = (name) => Boolean(answer.fits) && answer.names.includes(name) && !answer.fits[name];
  const showTags = () => tags.forEach(({ name, el, clip, missing }) => {
    paint(el, fitLabel(answer.fits?.[name], answer.blocks));
    // Only a header that was read and holds nothing for the text encoder; null is unknown.
    clip.hidden = answer.fits?.[name]?.text_encoder !== false;
    missing.hidden = !isLost(name);
  });

  const update = async () => {
    pending = false;
    if (stopped) return;
    const current = ++turn;
    const found = findModel(node);
    const known = found && await modelBlocks(found);
    if (stopped || current !== turn) return;
    blocks = known === undefined ? lastRun?.blocks : known;
    model = known === undefined ? "from the last run" : found.name.replace(/^checkpoints:/, "");
    pill.hidden = !blocks;
    pill.textContent = blocks ? `Anima ${modelSize(blocks)}` : "";
    pill.title = `Size of the connected model: ${model}`;
    const list = [...new Set(names())].sort();
    const question = JSON.stringify([list, blocks, autoRemap()]);
    // A missing file may be back by now.
    if (question === asked && !list.some(isLost)) return;
    asked = question;
    request?.abort();
    if (!list.length) return;
    const { signal } = (request = new AbortController());
    const about = blocks;
    // Without an answer the cards show no label and no file counts as missing.
    const fits = await ask(list, signal).catch(() => undefined);
    if (signal.aborted) return;
    answer = { fits, names: list, blocks: about };
    showTags();
  };
  // Loading a graph changes nodes one by one, so the look around waits until that is done.
  const refresh = () => {
    if (pending || stopped) return;
    pending = true;
    Promise.resolve().then(update);
  };

  return {
    pill,
    refresh,
    get blocks() { return blocks; },
    // ComfyUI's file for a saved name, which can have the folder of another system; the name itself until the server answered.
    file: (name) => answer.fits?.[name]?.file ?? name,
    // New cards: a size label (el), a No CLIP label (clip) and a missing badge for each name, filled from the last answer.
    tags(list) {
      tags = list.map((name) => ({ name, el: tag(), clip: noClip(), missing: missingBadge() }));
      showTags();
      refresh();
      return tags;
    },
    // Labels outside the list, such as search results.
    tag,
    ask,
    fill(el, fit) { paint(el, fitLabel(fit, blocks)); },
    // `report` is what the node sent after a run; it counts only while the model cannot be found in the graph.
    setRun(report) { lastRun = report; refresh(); },
    stop() { stopped = true; request?.abort(); },
  };
}

// Tells the labels of a node type's `widgetName` widget (its `fits`) about loading, connections, auto_remap and runs.
export function followModel(type, widgetName) {
  const fitsOf = (node) => node.widgets?.find((item) => item.name === widgetName)?.fits;
  const after = (hook, action) => {
    const previous = type.prototype[hook];
    type.prototype[hook] = function (...args) {
      const result = previous?.apply(this, args);
      if (fitsOf(this)) action(this, fitsOf(this), ...args);
      return result;
    };
  };
  after("onNodeCreated", (node, fits) => {
    const remap = node.widgets.find((item) => item.name === "auto_remap");
    if (!remap) return;
    const changed = remap.callback;
    remap.callback = (...args) => { changed?.(...args); fits.refresh(); };
  });
  // Undo and tab switches recreate the node: take the last run from ComfyUI again.
  after("onConfigure", (node, fits) => fits.setRun(app.nodeOutputs[outputKey(node)]?.anima?.[0]));
  // Another model is connected (or none): the last run says nothing about it.
  after("onConnectionsChange", (node, fits, side, index) => {
    if (side === 1 && node.inputs?.[index]?.name === "model") fits.setRun(undefined);
  });
  after("onExecuted", (node, fits, message) => { if (message.anima) fits.setRun(message.anima[0]); });
}
