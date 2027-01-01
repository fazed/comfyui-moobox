// Pure logic of the bridge to MooBox LM; bridge.js does the ComfyUI side.
import { promptTexts, readCharacter } from "./characterstate.js";

const MODEL_FILE = /\.(safetensors|sft|ckpt|pt|pt2|pth|bin|pkl|gguf)$/i;
const MARKER_ROLES = { prompt: "send_prompt_target" };
const EMBEDDING = /(?<=^|[\s,(])embedding:([^\s,):]+)/g;
const NAME_LIMIT = 256;
const NAME_CHARS = 80;
const MISSING_LIMIT = 100;
const CHARACTER_STACK_OUTPUT = 1;

// Model combos, every combo and the text inputs (multiline or a tag field) of a node class, in definition order.
export function classFacts(nodeData) {
  const facts = { model_combos: [], all_combos: [], text_inputs: [] };
  const inputs = { ...nodeData?.input?.required, ...nodeData?.input?.optional };
  for (const [name, spec] of Object.entries(inputs)) {
    const [type, options] = Array.isArray(spec) ? spec : [];
    const list = Array.isArray(type) ? type : type === "COMBO" ? options?.options : null;
    if (Array.isArray(list)) {
      facts.all_combos.push(name);
      if (list.some((option) => MODEL_FILE.test(String(option)))) facts.model_combos.push(name);
    } else if (type === "STRING" && (options?.multiline === true || options?.widgetType === "MOOBOX_TAGS")) {
      facts.text_inputs.push(name);
    }
  }
  return facts;
}

const NO_FACTS = { model_combos: [], all_combos: [], text_inputs: [] };

export function socketLinked(node, name) {
  return node.inputs?.some((input) => input.widget?.name === name && input.link != null) || false;
}

// Widgets whose saved value is no text a user typed: a send would overwrite the whole character.
const DATA_WIDGETS = new Set(["character_data"]);

const widgetOf = (node, name) => node.widgets?.find((widget) => widget.name === name);

// The widget inject_text writes: the class's first multiline input, else for a node marked as prompt target its first string widget that is no combo.
export function promptWidget(node, facts = NO_FACTS) {
  for (const name of facts.text_inputs) {
    const widget = widgetOf(node, name);
    if (widget) return { widget, byClass: true };
  }
  if (node.properties?.moobox_send !== "prompt") return null;
  const widget = node.widgets?.find((item) => typeof item.value === "string" && !DATA_WIDGETS.has(item.name) && !facts.all_combos.includes(item.name) && item.options?.values == null);
  return widget ? { widget, byClass: false } : null;
}

export function nodeCapabilities(node, facts = NO_FACTS, supportsLora = false) {
  const prompt = promptWidget(node, facts);
  return {
    supports_lora: supportsLora,
    widget_names: facts.model_combos.filter((name) => widgetOf(node, name) && !socketLinked(node, name)),
    has_text_widget: prompt?.byClass === true,
    text_widget_connected: prompt ? socketLinked(node, prompt.widget.name) : false,
  };
}

// The root graph and every subgraph definition below it, each once.
export function graphsOf(root, found = [{ graph: root, id: null, name: null }], seen = new Set()) {
  for (const node of root?.nodes ?? []) {
    const sub = node.subgraph;
    if (!sub || seen.has(sub.id)) continue;
    seen.add(sub.id);
    found.push({ graph: sub, id: sub.id, name: sub.name ?? null });
    graphsOf(sub, found, seen);
  }
  return found;
}

export function findNode(root, nodeId, graphId) {
  const entry = graphsOf(root).find((item) => item.id === (graphId ?? null));
  return entry?.graph.getNodeById(Number(nodeId)) ?? null;
}

// The nodes of a B2 report: every node that can receive something or carries a marker.
export function reportNodes(root, factsOf, supportsLora) {
  const nodes = [];
  for (const { graph, id, name } of graphsOf(root)) {
    for (const node of graph.nodes ?? []) {
      if (node.subgraph) continue;
      const comfyClass = node.comfyClass ?? node.type;
      const capabilities = nodeCapabilities(node, factsOf(comfyClass), supportsLora(comfyClass));
      const marker = node.properties?.moobox_send;
      if (!capabilities.supports_lora && !capabilities.widget_names.length && !capabilities.has_text_widget && marker !== "prompt" && marker !== "exclude") continue;
      // The frontend may keep the id as text ("5"); the report carries it as a number.
      nodes.push({
        id: Number(node.id), graph_id: id, graph_name: name, title: node.title ?? "", comfy_class: comfyClass, mode: node.mode ?? 0,
        exclude_send: marker === "exclude", marker_role: MARKER_ROLES[marker] ?? null, capabilities,
      });
    }
  }
  return nodes;
}

// Choosing the marker that is on clears it, choosing the other replaces it.
export const nextMarker = (current, choice) => (current === choice ? null : choice);

// The combo option a sent value names: an exact match, else the single option equal after turning \ into / and folding case.
export function matchOption(options, value) {
  if (options.includes(value)) return value;
  const fold = (text) => String(text).replaceAll("\\", "/").toLowerCase();
  const matches = options.filter((option) => fold(option) === fold(value));
  return matches.length === 1 ? matches[0] : null;
}

export function injectText(text, value, mode) {
  if (mode === "replace" || !String(text ?? "").trim()) return value;
  // Several tags can arrive at once: only those the text does not hold yet are added.
  const held = new Set(text.split(",").map((item) => item.trim()));
  const missing = value.split(",").map((item) => item.trim()).filter((item) => item && !held.has(item));
  return missing.length ? `${text.replace(/[\s,]+$/, "")}, ${missing.join(", ")}` : text;
}

// What decides whether the tracked workflow changed: its nodes, links with their reroutes, groups, subgraph definitions and app view.
export function contentKey(serialised) {
  const { reroutes, linkExtensions, linearData } = serialised?.extra ?? {};
  return JSON.stringify([serialised?.nodes, serialised?.links, serialised?.groups, serialised?.definitions, serialised?.floatingLinks, reroutes, linkExtensions, linearData]);
}

export function trackedWorkflow(graph) {
  const marker = graph?.extra?.moobox_lm;
  return marker && typeof marker === "object" && typeof marker.file_path === "string" ? marker : null;
}

// A serialised graph for the library file: the canvas link of extra.moobox_lm is left out of the copy.
export function withoutMarker(serialised) {
  const { moobox_lm, ...extra } = serialised.extra ?? {};
  return { ...serialised, extra };
}

// The name for a workflow that has to open in a tab of its own: ComfyUI puts a workflow with the name of an open tab in that tab, over what
// was there, and one with the name of a saved workflow in the tab of that file. `workflows` are the ones ComfyUI knows, open or saved.
export function freeName(name, workflows) {
  const clean = String(name ?? "").replace(/[\\/:*?"<>|\x00-\x1f]+/g, " ").replace(/\s+/g, " ").replace(/(\.json)? *$/i, "").replace(/^[. ]+/, "").slice(0, NAME_CHARS).trim() || "Workflow";
  const taken = new Set(workflows.map((workflow) => String(workflow?.filename).toLowerCase()));
  for (let number = 1; ; number++) {
    const free = number === 1 ? clean : `${clean} (${number})`;
    if (!taken.has(free.toLowerCase())) return free;
  }
}

// Whether ComfyUI knows `workflow` by this name; a name may hold a folder.
export function hasName(workflow, name) {
  const wanted = String(name).replace(/\.json$/i, "").toLowerCase();
  return String(workflow?.filename).toLowerCase() === wanted || String(workflow?.path).toLowerCase() === `workflows/${wanted}.json`;
}

// Where a file of the library opens: `{tab}` to replace the tab that already shows it, `{conflict}` when that tab has changes the user did
// not agree to discard, else `{name}`, with `fresh` when that is another name than the file's because another workflow has it.
// `linkOf(tab)` gives `{file_path, unsaved}` of a tab that came from the library, else null. A workflow saved in ComfyUI is never replaced.
export function libraryTarget({ name, file_path, discard }, open, saved, linkOf) {
  const tab = open.find((item) => item.isTemporary === true && hasName(item, name) && linkOf(item)?.file_path === file_path);
  if (tab) return linkOf(tab).unsaved && discard !== true ? { conflict: true } : { tab };
  const known = [...saved, ...open];
  return known.some((item) => hasName(item, name)) ? { name: freeName(name, known), fresh: true } : { name };
}

// The distinct types of the nodes ComfyUI could not find, from the list it gives afterConfigureGraph: names or {type}.
export function missingTypes(missing) {
  const types = (Array.isArray(missing) ? missing : []).map((item) => String(item?.type ?? item).slice(0, 200));
  return [...new Set(types)].slice(0, MISSING_LIMIT);
}

// The body of usage/record for one finished run, from its API graph {<node id>: {class_type, inputs}}.
export function usageBody(promptId, prompt) {
  const lists = { loras: [], checkpoints: [], embeddings: [], other: [] };
  const add = (list, value) => {
    if (typeof value === "string" && value && lists[list].length < NAME_LIMIT && !lists[list].includes(value)) lists[list].push(value);
  };
  const addEmbeddings = (text) => { for (const match of text.matchAll(EMBEDDING)) add("embeddings", match[1]); };
  // The outputs of each node that an input of another node is linked to, as "<node id>:<output index>".
  const linked = new Set(Object.values(prompt).flatMap((node) => Object.values(node?.inputs ?? {})).filter((value) => Array.isArray(value) && value.length === 2).map((link) => link.join(":")));
  for (const [id, node] of Object.entries(prompt)) {
    const inputs = node?.inputs ?? {};
    if (node?.class_type === "MooBoxCharacter") {
      const character = readCharacter(inputs.character_data);
      // The character can be connected for its texts alone; its LoRAs are used only through its LORA_STACK output.
      if (linked.has(`${id}:${CHARACTER_STACK_OUTPUT}`)) for (const entry of character.loras) if (entry.active !== false) add("loras", entry.name);
      // Its JSON also holds the outfits that are not worn, so only the texts of the choice are searched.
      promptTexts(character).forEach(addEmbeddings);
      continue;
    }
    if (node?.class_type === "MooBoxLoraLoader" || node?.class_type === "MooBoxLoraTriggers") {
      try {
        for (const entry of JSON.parse(inputs.loras)) if (entry?.active !== false) add("loras", entry?.name);
      } catch { /* a linked or malformed list names nothing */ }
    } else if (node?.class_type === "MooBoxLoraStackLoader") {
      try {
        for (const entry of JSON.parse(inputs.stack).loras ?? []) if (entry?.active !== false) add("loras", entry?.name);
      } catch { /* a malformed snapshot names nothing */ }
    } else {
      add("loras", inputs.lora_name);
    }
    add("checkpoints", inputs.ckpt_name);
    add("checkpoints", inputs.unet_name);
    for (const name of ["vae_name", "clip_name", "clip_name1", "clip_name2", "clip_name3", "clip_name4", "control_net_name"]) add("other", inputs[name]);
    if (node?.class_type === "UpscaleModelLoader") add("other", inputs.model_name);
    for (const value of Object.values(inputs)) {
      if (typeof value === "string") addEmbeddings(value);
    }
  }
  return { run_id: promptId, ...lists };
}
