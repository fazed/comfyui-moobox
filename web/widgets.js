import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { fitLabels, followModel } from "./animafit.js";
import { orderByFit } from "./animastate.js";
import { managerAvailable, managerFound, registerLoraHandler } from "./bridge.js";
import { glyph } from "./icons.js";
import { followButtonSetting } from "./launcher.js";
import { STACK_MODES, skippedNote, stackRows } from "./stackstate.js";
import { activeWords, addLora, allWords, blockGroups, blurred, clipText, filterCount, filterIndex, filterLabel, folderRows, hidden, indexItems, infoTabs, isLoraFile, levelOf, libraryRows, loraBlurred, loraDetails, loraIndex, loraLabel, loraSelection, markdownBlocks, mergeLoraCode, nsfwLevels, nsfwPolicy, parentFolder, pathKey, pickerRows, pickLora, recipeEntries, recipeMeta, recipeRows, readEntries, readSelection, reconcileWords, rememberRecent, removeWords, sameLora, searchRows, sfwIndex, splitWords, startStrengths, triggerOutput } from "./state.js";
import "./styles.js";
import { closeEditor, textField } from "./textfield.js";

const LOADER = "MooBoxLoraLoader";
const TRIGGERS = "MooBoxTriggerWords";
const COMBINED = "MooBoxLoraTriggers";
const HIDE_WORDS_SETTING = "MooBox.LoraTriggers.HideWords";
const triggerLoaders = new Set();
// One popover at a time, appended to the body; it closes on Escape, an outside click, its button or node removal.
let popover;

export function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

export function button(text, title, action, variant) {
  const el = element("button", "mb-btn", text);
  if (variant) el.dataset.variant = variant;
  el.type = "button";
  el.title = title;
  el.setAttribute("aria-label", title);
  el.dataset.focus = title;
  el.addEventListener("click", (event) => { event.stopPropagation(); action(); });
  return el;
}

function toggle(active, title, action) {
  const label = element("label", "mb-switch");
  const input = element("input");
  input.type = "checkbox";
  input.checked = active;
  input.setAttribute("aria-label", title);
  input.dataset.focus = title;
  input.addEventListener("change", () => action(input.checked));
  label.title = title;
  label.append(input, element("span", "mb-switch-track"));
  return label;
}

function field(label, input) {
  const wrapper = element("label", "mb-field");
  wrapper.append(element("span", "mb-label", label), input);
  return wrapper;
}

function managerLink(name, text = "Manager") {
  const link = element("a", "mb-btn mb-manager-link");
  link.append(glyph("external"));
  if (text) link.append(element("span", "", text));
  const url = new URL("./open-manager.html", import.meta.url);
  url.searchParams.set("name", name);
  link.href = url.href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  // The overlay or the sidebar panel would sit beside or under an open popover or Quick Pick.
  followButtonSetting(link, () => { closePopover(); quickPick?.close(); });
  link.title = name ? `Open ${name} in MooBox` : "Open MooBox";
  link.setAttribute("aria-label", link.title);
  link.dataset.focus = text;
  link.addEventListener("click", (event) => event.stopPropagation());
  return link;
}

// Set while an arrow key changes a number: ComfyUI saves the undo step when the key comes up, so a held key is one step.
let stepping = false;

function number(value, title, action) {
  const input = element("input", "mb-input mb-number");
  input.type = "text";
  input.inputMode = "decimal";
  input.value = value;
  input.title = `${title} · Up/Down: 0.05`;
  input.setAttribute("aria-label", title);
  input.dataset.focus = title;
  input.addEventListener("change", () => {
    const parsed = Number(input.value.replace(",", "."));
    if (input.value.trim() !== "" && Number.isFinite(parsed)) action(parsed);
    else input.value = value;
  });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    event.preventDefault();
    const parsed = Number(input.value.replace(",", ".")) || 0;
    const next = Math.round((parsed + (event.key === "ArrowUp" ? 0.05 : -0.05)) * 100) / 100;
    input.value = next;
    stepping = true;
    input.dispatchEvent(new Event("change"));
    stepping = false;
  });
  // The change rebuilt the list; the key comes up in the new field, which took over the focus.
  input.addEventListener("keyup", (event) => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    app.canvas.emitBeforeChange();
    app.canvas.emitAfterChange();
  });
  return input;
}

// One undo step: ComfyUI's undo listens to the canvas events.
function change(node, widget, value) {
  node.graph?.beforeChange?.();
  if (!stepping) app.canvas.emitBeforeChange();
  widget.value = JSON.stringify(value);
  node.graph?.afterChange?.();
  if (!stepping) app.canvas.emitAfterChange();
  node.graph?.setDirtyCanvas(true, true);
}

// One pill per word; `scope` tells the pills of several LoRAs in one node apart.
function wordPills(group, mutate, scope = "") {
  return group.items.map((item, itemIndex) => {
    const on = group.active && item.active;
    const pill = element("span", "mb-pill");
    pill.dataset.active = String(on);
    // Enabling a word in a disabled group switches the group on and keeps its other words off.
    const label = button(item.text, `Toggle word ${item.text}${scope}`, () => mutate((value) => {
      if (on) { value.items[itemIndex].active = false; return; }
      if (!value.active) value.items.forEach((other) => { other.active = false; });
      value.active = true;
      value.items[itemIndex].active = true;
    }));
    label.setAttribute("aria-pressed", String(on));
    label.classList.add("mb-pill-label");
    pill.append(label, number(item.strength ?? 1, `Word weight ${item.text}${scope}`, (strength) => mutate((value) => { value.items[itemIndex].strength = strength; })));
    return pill;
  });
}

const startsActive = (node) => node.widgets?.find((item) => item.name === "default_active")?.value ?? false;

function setTriggerSource(node, source) {
  const widget = node.widgets?.find((item) => item.name === "selection");
  if (!widget) return;
  const before = widget.value;
  widget.value = JSON.stringify(reconcileWords(JSON.parse(before), source, startsActive(node)));
  // Opening a workflow in API format can set default_active after the words, in the same go; refreshWords then lists the new groups again.
  const sync = { before, source, after: widget.value };
  widget.lastSync = sync;
  queueMicrotask(() => { if (widget.lastSync === sync) widget.lastSync = undefined; });
}

function syncConnected(node, source) {
  for (const linkId of node.outputs?.[2]?.links || []) {
    const links = node.graph?.links;
    const link = typeof links?.get === "function" ? links.get(linkId) : links?.[linkId];
    const target = link && node.graph.getNodeById(link.target_id);
    if (target?.comfyClass === TRIGGERS) setTriggerSource(target, source);
  }
}

export async function json(path, options) {
  const response = await api.fetchApi(path, options);
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json();
}

// The manager's content settings and the NSFW levels of one library ("loras", "checkpoints", ...), read once per page
// and again when a list or picker opens. Without a reachable manager or a level nothing is hidden or blurred.
const NO_CONTENT = { policy: nsfwPolicy(), levels: new Map() };
const contents = new Map();

export function content(library) {
  return contents.get(library)?.value ?? NO_CONTENT;
}

export function readContent(library, fresh = false) {
  const known = contents.get(library);
  if (known && !fresh) return known.request;
  const entry = { value: known?.value };
  entry.request = managerAvailable().then(async (found) => {
    if (!found) return NO_CONTENT;
    // The list of characters holds the level of each cover itself.
    const [settings, levels] = await Promise.all([json("/lm/settings"), library === "characters" ? {} :
      json(library === "loras" ? "/lm/loras/folder-index" : `/lm/${library}/relative-paths?search=&limit=500&include_model_name=true`)]);
    return { policy: nsfwPolicy(settings.settings), levels: nsfwLevels(levels.root ? indexItems(levels.root) : levels.items) };
  }).catch(() => NO_CONTENT).then((value) => (entry.value = value));
  contents.set(library, entry);
  return entry.request;
}

const loraBlur = (name) => loraBlurred(content("loras").policy, content("loras").levels, name);

export function closePopover(owner) {
  if (!popover || (owner && popover.owner !== owner)) return;
  const { box, anchor, onClose } = popover;
  popover = undefined;
  document.removeEventListener("pointerdown", dismissPopover, true);
  document.removeEventListener("wheel", leavePopover, true);
  box.remove();
  anchor.setAttribute("aria-expanded", "false");
  onClose?.();
}

function dismissPopover(event) {
  if (!popover.box.contains(event.target) && !popover.anchor.contains(event.target)) closePopover();
}

// The wheel moves the canvas under the popover, also over its button.
function leavePopover(event) {
  if (!popover.box.contains(event.target)) closePopover();
}

export function openPopover(anchor, box, owner, onClose) {
  closePopover();
  box.tabIndex = -1;
  // Keys typed in the popover stay out of ComfyUI's shortcuts.
  box.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Escape") { closePopover(); anchor.focus(); }
  });
  const rect = anchor.getBoundingClientRect();
  box.style.left = `${Math.max(8, Math.min(rect.right - 320, window.innerWidth - 328))}px`;
  document.body.append(box);
  const top = Math.max(8, rect.bottom + 4);
  const bottom = Math.max(8, window.innerHeight - rect.top + 4);
  const below = window.innerHeight - top - 8;
  const above = window.innerHeight - bottom - 8;
  // Most boxes fill up after they open, so one that is still small counts as 228px high.
  const up = above > below && below < Math.max(228, box.offsetHeight);
  if (up) box.style.bottom = `${bottom}px`;
  else box.style.top = `${top}px`;
  box.style.maxHeight = `${Math.min(480, up ? above : below)}px`;
  document.addEventListener("pointerdown", dismissPopover, true);
  document.addEventListener("wheel", leavePopover, { capture: true, passive: true });
  anchor.setAttribute("aria-expanded", "true");
  popover = { box, anchor, owner, onClose };
}

// Tab past the last control of a modal dialog goes to its first one, Shift+Tab before the first to its last.
export function keepTab(dialog, event) {
  if (event.key !== "Tab") return;
  const controls = [...dialog.querySelectorAll("a[href], button, input, select")].filter((control) => control.tabIndex >= 0 && !control.disabled && control.getClientRects().length);
  const ahead = event.shiftKey ? Node.DOCUMENT_POSITION_PRECEDING : Node.DOCUMENT_POSITION_FOLLOWING;
  if (controls.some((control) => document.activeElement.compareDocumentPosition(control) & ahead)) return;
  event.preventDefault();
  controls.at(event.shiftKey ? -1 : 0).focus();
}

// Undo rebuilds every node under its old id and Nodes 2.0 keeps the old node's widget element on screen, so the
// rebuilt widget swaps its element in. The removed element waits here only until the rebuild in the same task.
const replaced = new Map();

export function addWidget(node, name, root, options) {
  const widget = node.addDOMWidget(name, "custom", root, options);
  const slot = () => `${node.graph?.id}:${node.id}:${name}`;
  const removed = node.onRemoved;
  node.onRemoved = function () {
    removed?.apply(this, arguments);
    if (!root.isConnected) return;
    const key = slot();
    replaced.set(key, root);
    queueMicrotask(() => replaced.delete(key));
  };
  const added = node.onAdded;
  node.onAdded = function () {
    added?.apply(this, arguments);
    replaced.get(slot())?.replaceWith(root);
  };
  return widget;
}

// In Nodes 2.0 the wheel scrolls a widget only while the focus is inside it; everywhere else it zooms the canvas.
export function captureWheel(root) {
  root.dataset.captureWheel = "true";
  root.tabIndex = -1;
  root.addEventListener("pointerenter", () => {
    if (!root.contains(document.activeElement)) root.focus({ preventScroll: true });
  });
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  root.addEventListener("wheel", (event) => event.stopPropagation());
}

// Rebuilding removes the focused control and drops the focus to the page. This puts it back on the control with the same data-focus, else on the fallback.
// A changed field has already lost the focus when it reports its change, so the pointer over the widget counts as well.
export function keepFocus(root, rebuild, fallback = root) {
  const active = document.activeElement;
  const focus = active?.dataset?.focus;
  const inside = root.contains(active) || (active === document.body && root.matches(":hover"));
  rebuild();
  if (!inside || root.contains(document.activeElement)) return;
  if (focus) [...root.querySelectorAll("[data-focus]")].find((control) => control.dataset.focus === focus)?.focus({ preventScroll: true });
  // A control that is disabled now does not take it.
  if (!root.contains(document.activeElement)) fallback.focus({ preventScroll: true });
}

// `read` completes a value that is loaded: a workflow in API format may leave out what the server fills in.
function makeWidget(node, name, root, read, render) {
  let state = read(undefined);
  captureWheel(root);
  const widget = addWidget(node, name, root, {
    getValue: () => JSON.stringify(state),
    setValue: (value) => {
      state = read(value);
      render(state);
    },
    serialize: true,
    hideInPanel: true,
    getMinHeight: () => 340,
    selectOn: ["click", "focus"],
  });
  widget.computeLayoutSize = () => ({ minHeight: 340, minWidth: 420 });
  widget.serializeValue = () => JSON.stringify(state);
  render(state);
  return { widget, minWidth: 460, minHeight: 340 };
}

let previewBox;

// MooBox matches the file name without its extension.
function stem(name) {
  return name.replace(/\.(safetensors|ckpt|pt|bin)$/i, "");
}

function previewUrl(name) {
  return api.apiURL(`/moobox-lora/preview?name=${encodeURIComponent(name)}`);
}

function resultChoice(name, badge, fit, action) {
  const choice = button("", `Add ${name}`, action, "ghost");
  choice.classList.add("mb-result");
  const { title, folder } = loraLabel(name);
  const thumb = element("img", "mb-thumb");
  thumb.alt = "";
  thumb.loading = "lazy";
  thumb.addEventListener("error", () => { thumb.style.visibility = "hidden"; });
  thumb.classList.toggle("mb-mature", loraBlur(name));
  thumb.src = previewUrl(name);
  choice.append(thumb, element("span", "mb-result-name", title), element("span", "mb-result-folder", folder || "LoRA library"), fit);
  if (badge) choice.append(element("span", "mb-badge mb-result-add", badge));
  return choice;
}

function infoSection(title, ...content) {
  const section = element("section", "mb-info-section");
  section.append(element("span", "mb-label", title), ...content);
  return section;
}

function copyButton(label, text, status) {
  const copy = button("", `Copy ${label}`, async () => {
    try {
      await navigator.clipboard.writeText(text);
      status.textContent = `Copied ${label}`;
    } catch {
      status.textContent = `Could not copy ${label}`;
    }
  }, "ghost");
  copy.classList.add("mb-icon");
  copy.append(glyph("copy"));
  return copy;
}

// Preview, name, base model, trigger words and usage tips, shared by the info popover and Quick Pick.
function overviewPanel(view, name, status) {
  const head = element("div", "mb-info-head");
  if (view.preview) {
    const video = /\.(mp4|webm|mov)$/i.test(view.preview);
    const preview = element(video ? "video" : "img", "mb-info-preview");
    if (video) Object.assign(preview, { muted: true, loop: true, autoplay: true, playsInline: true });
    else preview.alt = "";
    preview.addEventListener("error", () => preview.remove());
    preview.classList.toggle("mb-mature", blurred(content("loras").policy, view.level));
    preview.src = view.preview;
    head.append(preview);
  }
  const identity = element("div", "mb-identity");
  const title = element("span", "mb-name", view.title);
  title.title = name;
  identity.append(title, element("span", "mb-muted", view.baseModel));
  head.append(identity);
  const overview = [head];
  const words = element("div", "mb-pills");
  words.append(...view.words.map((group) => {
    const pill = element("span", "mb-pill mb-info-word");
    pill.append(element("span", "", group), copyButton(group, group, status));
    return pill;
  }));
  const copyAll = copyButton("all trigger words", allWords(view.words), status);
  copyAll.append(element("span", "", "Copy all"));
  overview.push(view.words.length ? infoSection("Trigger words", words, copyAll) : infoSection("Trigger words", element("span", "mb-muted", "None in the local metadata")));
  if (view.strength !== undefined || view.tips) {
    const usage = [];
    if (view.strength !== undefined) usage.push(element("span", "", `Recommended strength ${view.strength}`));
    if (view.tips) usage.push(element("span", "mb-muted", view.tips));
    overview.push(infoSection("Usage tips", ...usage));
  }
  return overview;
}

// Markdown becomes elements filled with textContent only; links and images keep just their label.
function markdownNodes(text) {
  return markdownBlocks(text).map((block) => {
    if (block.type === "heading") return withRuns(element(`h${block.level + 2}`, "mb-info-heading"), block.runs);
    if (block.type === "paragraph") return withRuns(element("p", "mb-info-text"), block.runs);
    if (block.type === "list") {
      const list = element("ul", "mb-info-list");
      list.append(...block.items.map((runs) => withRuns(element("li"), runs)));
      return list;
    }
    const table = element("table", "mb-info-table");
    table.append(...[block.head, ...block.rows].map((cells, row) => {
      const tr = element("tr");
      tr.append(...cells.map((runs, column) => {
        const cell = withRuns(element(row ? "td" : "th"), runs);
        if (block.align[column]) cell.dataset.align = block.align[column];
        return cell;
      }));
      return tr;
    }));
    return table;
  });
}

function withRuns(el, runs) {
  el.append(...runs.map(inlineNode));
  return el;
}

function inlineNode({ text, bold, italic, code }) {
  const node = element(code ? "code" : italic ? "em" : "span", "", text);
  if (!bold) return node;
  const strong = element("strong");
  strong.append(node);
  return strong;
}

// Panels per tab name; the server's description and notes only ever become text nodes.
function infoPanels(entry, metadata, blocks, notes, status) {
  const view = loraDetails(metadata, entry.name);
  return {
    Overview: overviewPanel(view, entry.name, status),
    Description: view.description ? markdownNodes(view.description) : [element("span", "mb-muted", "No description")],
    Blocks: [...blocks.map(({ group, ids }) => element("span", "mb-info-blocks", `${group}: ${ids.join(", ")}`)),
      element("span", "mb-muted", `Every block uses the row strength ${entry.strength}.`)],
    Notes: [notes.trim() ? element("p", "mb-info-text mb-info-notes", notes.trim()) : element("span", "mb-muted", "No notes")],
  };
}

function showTabs(tabs, body, names, panels) {
  const select = (index) => {
    [...tabs.children].forEach((tab, i) => {
      tab.setAttribute("aria-selected", String(i === index));
      tab.tabIndex = i === index ? 0 : -1;
    });
    body.setAttribute("aria-label", names[index]);
    body.replaceChildren(...panels[names[index]]);
    body.scrollTop = 0;
  };
  tabs.replaceChildren(...names.map((name, index) => {
    const tab = button(name, name, () => select(index), "ghost");
    tab.setAttribute("role", "tab");
    return tab;
  }));
  tabs.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const current = [...tabs.children].findIndex((tab) => tab.tabIndex === 0);
    const next = (current + (event.key === "ArrowRight" ? 1 : names.length - 1)) % names.length;
    select(next);
    tabs.children[next].focus();
  });
  body.setAttribute("role", "tabpanel");
  select(0);
}

function clipSlot(text, entry) {
  const slot = element("span", "mb-clip-slot");
  if (!text) return slot;
  slot.title = `CLIP strength ${entry.clipStrength}, other than the model strength`;
  slot.append(element("span", "mb-clip-label", "CLIP"), element("span", "mb-clip-value", text));
  return slot;
}

function showPreview(anchor, name) {
  if (!previewBox) {
    previewBox = element("img", "mb-popup mb-preview");
    previewBox.alt = "";
    previewBox.addEventListener("error", () => { previewBox.style.display = "none"; });
    document.body.append(previewBox);
  }
  const rect = anchor.getBoundingClientRect();
  previewBox.style.display = "block";
  previewBox.style.left = `${Math.min(rect.right + 10, window.innerWidth - 230)}px`;
  previewBox.style.top = `${Math.max(8, Math.min(rect.top - 20, window.innerHeight - 290))}px`;
  previewBox.classList.toggle("mb-mature", loraBlur(name));
  previewBox.src = previewUrl(name);
}

function hidePreview() {
  previewBox?.remove();
  previewBox = undefined;
}

// A reachable manager is the source of trigger words; without it, or when it cannot read the LoRA, the sidecar and header words.
async function loraWords(name, signal) {
  if (managerFound()) {
    try {
      const data = await json(`/lm/loras/get-trigger-words?name=${encodeURIComponent(stem(name))}`, { signal });
      if (data.success !== false) return data.trigger_words || [];
    } catch {
      // The native words below still apply.
    }
  }
  return (await json(`/moobox-lora/words?name=${encodeURIComponent(name)}`)).words;
}

// How long adding a LoRA waits for the manager, in milliseconds.
const MANAGER_WAIT = 2000;

async function recommended(name, signal) {
  if (!managerFound()) return startStrengths();
  try {
    return startStrengths((await json(`/lm/loras/details?name=${encodeURIComponent(stem(name))}`, { signal })).metadata?.usage_tips);
  } catch {
    return startStrengths();
  }
}

// What a LoRA that is new in a list starts with: the strengths MooBox LM recommends, else 1 / 1, and its trigger words.
async function newLora(name) {
  const signal = AbortSignal.timeout(MANAGER_WAIT);
  const [strengths, words] = await Promise.all([recommended(name, signal), loraWords(name, signal)]);
  return { name, ...strengths, active: true, words };
}

// MooBox's names may lack the extension or the folder; the loader needs ComfyUI's own file name.
async function comfyName(sent, signal) {
  const data = await json(`/moobox-lora/search?q=${encodeURIComponent(sent.replaceAll("\\", "/").split("/").pop())}`, { signal });
  return data.names.find((item) => sameLora(item, sent)) ?? sent;
}

const nodeFamily = (node) => node.widgets?.find((item) => item.name === "family")?.value ?? "Any";

// The search in ComfyUI's own LoRA list, 50 names at a time; the server reads the family from the files.
const nativeSearch = (query, family, offset = 0, ranked = "") =>
  `/moobox-lora/search?q=${encodeURIComponent(query)}${family === "Any" ? "" : `&family=${encodeURIComponent(family)}`}${ranked}${offset ? `&offset=${offset}` : ""}`;

async function familyLoras(family, signal) {
  const paths = new Set();
  for (let offset = 0, total = 1; offset < total;) {
    const data = await json(nativeSearch("", family, offset), { signal });
    data.names.forEach((name) => paths.add(pathKey(name)));
    offset += data.names.length;
    total = data.total;
  }
  return paths;
}

const RECENT_KEY = "moobox.quickPick.recent";
const STACKS = "Preset Stacks";
const HINTS = {
  LoRAs: "Up/Down Navigate · Left/Right Folder · Enter Open/Apply · Shift+Enter Keep open · Esc Close",
  Recipes: "Up/Down Navigate · Enter Append · Shift+Enter Keep open · Esc Close",
  [STACKS]: "Up/Down Navigate · Enter Apply · Esc Close",
};
const TAB_TITLES = { LoRAs: "Quick Pick · LoRA", Recipes: "Quick Pick · Recipe", [STACKS]: "Quick Pick · Preset Stack" };
// One Quick Pick at a time, appended to the body; it closes on Escape, its close button, the backdrop, an add or node removal.
let quickPick;

function readRecent() {
  try {
    return JSON.parse(localStorage.getItem(RECENT_KEY)) || [];
  } catch {
    return [];
  }
}

function writeRecent(recent) {
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(recent));
  } catch {
    // Recent picks are a convenience; blocked storage only loses the list.
  }
}

// Mirrors MooBox's Quick Pick through its read-only endpoints; adding goes through the loader's own state.
function openQuickPick(node, widget, anchor) {
  closePopover();
  quickPick?.close();
  const family = nodeFamily(node);
  // The paths of the LoRAs of that family, once they are known; not used with Any.
  let members;
  let tab = "LoRAs", view = "folders", folder = "", filtered = false, recentOnly = false, closed = false;
  let found = [], recipes = [], stacks = [], stackMode = "append", recent = readRecent(), library, libraryError = false, listError = false, loading = false;
  let rows = [], rowElements = [], highlighted = 0, activeFilters = 0, timer, search, loads, detail, adding;
  const backdrop = element("div", "mb-popup mb-quick-backdrop");
  const dialog = element("div", "mb-quick");
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.tabIndex = -1;
  const title = element("strong", "mb-quick-title");
  const heading = element("div", "mb-identity");
  const target = element("span", "mb-muted");
  heading.append(title, target);
  const closeButton = button("", "Close Quick Pick", () => { close(); anchor.focus(); }, "ghost");
  closeButton.classList.add("mb-icon");
  closeButton.append(glyph("close"));
  const head = element("div", "mb-quick-head");
  head.append(heading, closeButton);
  const tabs = element("div", "mb-tabs");
  tabs.setAttribute("role", "tablist");
  const input = element("input", "mb-input mb-search");
  input.type = "search";
  input.autocomplete = "off";
  const layout = element("div", "mb-joined");
  for (const [mode, text] of [["folders", "Folder"], ["flat", "Flat"]]) {
    const choice = button(text, `${text} view`, () => { view = mode; highlighted = 0; renderList(); input.focus(); });
    choice.dataset.mode = mode;
    layout.append(choice);
  }
  const filters = button("Filters", "Use MooBox's active filters", () => {
    filtered = !filtered;
    loadLibrary();
    loadSearch();
  });
  const recentButton = button("Recent", "Show recently added LoRAs", () => { recentOnly = !recentOnly; highlighted = 0; renderList(); input.focus(); });
  const options = element("div", "mb-quick-options");
  options.append(layout, filters, recentButton);
  const tools = element("div", "mb-quick-tools");
  tools.append(input, options);
  const list = element("div", "mb-quick-list");
  list.setAttribute("role", "listbox");
  // Without this the browser makes a scrolling list a Tab stop of its own.
  list.tabIndex = -1;
  const preview = element("aside", "mb-quick-preview");
  const body = element("div", "mb-quick-body");
  body.append(list, preview);
  const status = element("span", "mb-status");
  status.setAttribute("role", "status");
  const hints = element("span", "mb-quick-hints");
  const foot = element("div", "mb-quick-foot");
  foot.append(status, hints);
  dialog.append(head, tabs, tools, body, foot);
  backdrop.append(dialog);

  const close = () => {
    if (closed) return;
    closed = true;
    quickPick = undefined;
    clearTimeout(timer);
    [search, loads, detail, adding].forEach((request) => request?.abort());
    backdrop.remove();
    anchor.setAttribute("aria-expanded", "false");
  };
  const query = () => input.value.trim();
  const browsing = () => tab === "LoRAs" && view === "folders" && !recentOnly && !query();
  const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

  // With show_only_sfw the hidden LoRAs leave the search, the recent list and the folders; the list keeps them.
  const tree = () => library && (content("loras").policy.hide ? sfwIndex(library) : library);
  const shown = (row) => !hidden(content("loras").policy, levelOf(content("loras").levels, row.path).nsfw);
  const currentRows = () => {
    if (tab === "Recipes") return recipes;
    if (tab === STACKS) return stacks.filter((row) => row.name.toLowerCase().includes(query().toLowerCase()));
    if (recentOnly) return recent.filter((row) => shown(row) && (family === "Any" || members?.has(pathKey(row.path))) && `${row.title} ${row.path}`.toLowerCase().includes(query().toLowerCase()));
    if (browsing()) return (library && folderRows(tree(), folder)) || [];
    // MooBox returns at most 60 matches, so a family filter searches the whole library here instead.
    if (family !== "Any") return library ? searchRows(libraryRows(indexItems(tree())), query()) : [];
    return found.filter(shown);
  };

  const summary = () => {
    if (tab === "Recipes") return loading ? "Loading…" : listError ? "Recipes unavailable" : plural(rows.length, "recipe");
    if (tab === STACKS) return loading ? "Loading…" : listError ? "Preset Stacks unavailable" : plural(rows.length, "Preset Stack");
    if (family !== "Any" && !library) return libraryError ? "LoRAs unavailable" : "Loading…";
    if (recentOnly) return plural(rows.length, "recently added LoRA");
    if (browsing()) return libraryError ? "Folder view unavailable" : !library ? "Loading folders…"
      : `${plural(rows.reduce((sum, row) => sum + (row.type === "folder" ? row.count : 1), 0), "LoRA")} in this folder`;
    return loading ? "Searching…" : listError ? "Search unavailable" : `${plural(rows.length, "result")}${filtered ? " within active filters" : ""}`;
  };

  const highlight = (index) => {
    if (index === highlighted || !rowElements[index]) return;
    rowElements[highlighted]?.setAttribute("aria-selected", "false");
    rowElements[highlighted]?.classList.remove("mb-selected");
    highlighted = index;
    rowElements[index].setAttribute("aria-selected", "true");
    rowElements[index].classList.add("mb-selected");
    rowElements[index].scrollIntoView({ block: "nearest" });
    renderPreview();
  };

  const add = async (picks, label, keepOpen, added) => {
    if (adding) return;
    adding = new AbortController();
    const { signal } = adding;
    status.textContent = `Adding ${label}…`;
    try {
      const resolved = [];
      for (const pick of picks) {
        const name = await comfyName(pick.name, signal);
        // A LoRA that is in the list already keeps its strengths and words (pickLora); one of a recipe brings its own strengths.
        const listed = loraIndex(JSON.parse(widget.value), name, widget.fits.file) >= 0;
        const fresh = listed ? undefined : await newLora(name);
        resolved.push({ ...fresh, ...pick, name, words: fresh?.words ?? [] });
      }
      if (signal.aborted) return;
      change(node, widget, resolved.reduce((entries, pick) => pickLora(entries, pick, widget.fits.file), JSON.parse(widget.value)));
      added?.();
      if (!keepOpen) { close(); anchor.focus(); return; }
      renderList();
      status.textContent = `Added ${label}`;
      input.focus();
    } catch (error) {
      if (!signal.aborted) status.textContent = `Could not add ${label}: ${error.message}`;
    } finally {
      if (adding?.signal === signal) adding = undefined;
    }
  };

  // The Preset Stack's syntax goes through the same merge as Send to ComfyUI; a stack with nothing to apply leaves the list alone.
  const applyStack = async (row) => {
    if (adding) return;
    adding = new AbortController();
    const { signal } = adding;
    status.textContent = `Applying ${row.name}…`;
    try {
      const data = await json(`/lm/stacks/${encodeURIComponent(row.id)}/syntax`, { signal });
      if (signal.aborted) return;
      const note = skippedNote(data.skipped);
      if (!data.code) { status.textContent = `Nothing to apply. ${note}`; return; }
      widget.applyCode(data.code, stackMode, note);
      close();
      anchor.focus();
    } catch (error) {
      if (!signal.aborted) status.textContent = `Could not apply ${row.name}: ${error.message}`;
    } finally {
      if (adding?.signal === signal) adding = undefined;
    }
  };

  const openFolder = (path, from = "") => {
    folder = path;
    highlighted = Math.max(0, (folderRows(tree(), path) || []).findIndex((row) => row.type === "folder" && row.path === from));
    renderList();
    input.focus();
  };

  const activate = (row, keepOpen) => {
    if (row.type === "folder") openFolder(row.path);
    else if (row.type === "stack") applyStack(row);
    else if (row.type === "recipe") {
      const entries = recipeEntries(row);
      if (entries.length) add(entries, row.title, keepOpen);
      else status.textContent = "No LoRAs of this recipe are in the library";
    } else add([{ name: row.path }], row.title, keepOpen, () => {
      recent = rememberRecent(recent, row);
      writeRecent(recent);
    });
  };

  const rowElement = (row, index) => {
    const choice = element("button", `mb-btn mb-quick-row mb-quick-${row.type}`);
    choice.type = "button";
    // The arrow keys in the search field walk the rows, so Tab skips them and a press leaves the focus there.
    choice.tabIndex = -1;
    choice.addEventListener("mousedown", (event) => event.preventDefault());
    choice.setAttribute("role", "option");
    choice.setAttribute("aria-selected", String(index === highlighted));
    if (index === highlighted) choice.classList.add("mb-selected");
    if (row.type === "folder") {
      choice.setAttribute("aria-label", `Open folder ${row.name}, ${plural(row.count, "LoRA")}`);
      choice.append(glyph("folder"), element("span", "mb-quick-name", row.name), element("span", "mb-muted", String(row.count)), glyph("next"));
    } else if (row.type === "recipe") {
      choice.setAttribute("aria-label", `Append recipe ${row.title}`);
      const thumb = element("img", "mb-thumb");
      thumb.alt = "";
      thumb.loading = "lazy";
      thumb.addEventListener("error", () => { thumb.style.visibility = "hidden"; });
      thumb.classList.toggle("mb-mature", blurred(content("loras").policy, row.level));
      thumb.src = row.preview;
      choice.append(thumb, element("span", "mb-quick-name", row.title), element("span", "mb-quick-path", recipeMeta(row)));
    } else if (row.type === "stack") {
      choice.setAttribute("aria-label", `Preset Stack ${row.name}, ${row.detail}`);
      choice.append(element("span", "mb-quick-name", row.name), element("span", "mb-quick-path", row.detail));
      if (row.missing) choice.append(element("span", "mb-badge mb-quick-badge mb-quick-warning", "missing"));
    } else {
      choice.setAttribute("aria-label", `Add ${row.path}`);
      choice.title = row.path;
      choice.append(element("span", "mb-quick-name", row.title), element("span", "mb-quick-path", row.path));
      if (row.badge) choice.append(element("span", "mb-badge mb-quick-badge", row.badge));
    }
    choice.addEventListener("pointermove", () => highlight(index));
    // A Preset Stack is applied from its preview, after choosing the mode.
    choice.addEventListener("click", (event) => (row.type === "stack" ? highlight(index) : activate(row, event.shiftKey)));
    return choice;
  };

  const emptyText = () => {
    if (tab === "Recipes") return loading ? "Loading…" : listError ? "Recipes unavailable" : query() ? "No recipes match this search." : "No recipes yet.";
    if (tab === STACKS) return loading ? "Loading…" : listError ? "Preset Stacks unavailable" : query() ? "No Preset Stacks match this search." : "No Preset Stacks yet. Make one in MooBox LM.";
    if (family !== "Any" && !library) return libraryError ? `The LoRAs of family ${family} are unavailable.` : "Loading…";
    if (family !== "Any" && (!recentOnly || recent.length)) return query() ? `No matches in family ${family}` : `No LoRAs in family ${family} here.`;
    if (recentOnly) return "No recently added LoRAs yet. Add one from Quick Pick to build the list.";
    if (browsing()) return libraryError ? "Folder view unavailable. Use the Flat view." : !library ? "Loading folders…" : "This folder is empty.";
    return loading ? "Searching…" : listError ? "Search unavailable" : "No matching LoRAs";
  };

  const actions = (primary, label, keep) => {
    const row = element("div", "mb-quick-actions");
    row.append(button(label, label, () => primary(false)), button(keep, keep, () => primary(true)));
    return row;
  };

  const recipePreview = (row) => {
    if (row.preview) {
      const image = element("img", "mb-info-preview");
      image.alt = "";
      image.addEventListener("error", () => image.remove());
      image.classList.toggle("mb-mature", blurred(content("loras").policy, row.level));
      image.src = row.preview;
      preview.append(image);
    }
    const lines = row.loras.map((lora) => {
      const line = element("div", "mb-quick-lora");
      line.dataset.status = lora.status;
      const name = element("span", "mb-name", lora.title);
      name.title = lora.name;
      line.append(name, element("span", "mb-muted", lora.status === "ready" ? lora.strength.toFixed(2) : `${lora.strength.toFixed(2)} · ${lora.status}`));
      return line;
    });
    const skipped = row.loras.length - recipeEntries(row).length;
    preview.append(element("span", "mb-name", row.title), element("span", "mb-muted", recipeMeta(row)),
      infoSection(`LoRAs (${row.loras.length})`, ...(lines.length ? lines : [element("span", "mb-muted", "This recipe has no LoRAs.")])));
    if (skipped) preview.append(element("span", "mb-muted", `${plural(skipped, "LoRA")} not in the library will be skipped.`));
    preview.append(actions((keepOpen) => activate(row, keepOpen), "Append", "Append, keep open"),
      element("span", "mb-muted", "The recipe is only read; its checkpoint and prompt are not applied."));
  };

  const stackPreview = (row) => {
    const modes = element("div", "mb-joined");
    modes.setAttribute("role", "group");
    modes.setAttribute("aria-label", "Apply mode");
    const help = element("span", "mb-muted");
    const warning = element("span", "mb-badge mb-quick-warning", "Replaces the list");
    const setMode = (mode) => {
      stackMode = mode;
      for (const choice of modes.children) choice.setAttribute("aria-pressed", String(choice.dataset.mode === mode));
      help.textContent = `${STACK_MODES.find((item) => item.mode === mode).help} LoRAs already in the list are updated in place.`;
      warning.hidden = mode !== "replace";
    };
    for (const { mode, label } of STACK_MODES) {
      const choice = button(label, `${label} mode`, () => setMode(mode));
      choice.dataset.mode = mode;
      modes.append(choice);
    }
    setMode(stackMode);
    const apply = element("div", "mb-quick-actions");
    const applyButton = button("Apply", `Apply ${row.name}`, () => activate(row));
    applyButton.dataset.focus = "Apply";
    apply.append(applyButton);
    preview.append(element("span", "mb-name", row.name), element("span", "mb-muted", row.detail));
    if (row.missing) preview.append(element("span", "mb-badge mb-quick-warning", `${plural(row.missing, "LoRA")} missing, skipped`));
    preview.append(infoSection("Mode", modes, warning, help), apply);
  };

  const renderPreview = () => keepFocus(preview, buildPreview, input);
  const buildPreview = () => {
    detail?.abort();
    const row = rows[highlighted];
    preview.replaceChildren();
    if (!row) preview.append(element("span", "mb-muted", tab === "Recipes" ? "Select a recipe to see its LoRAs." : tab === STACKS ? "Select a Preset Stack to apply it." : "Select a LoRA to see its details."));
    else if (row.type === "folder") preview.append(element("span", "mb-name", row.name), element("span", "mb-muted", `${plural(row.count, "LoRA")}. Enter or Right opens the folder.`));
    else if (row.type === "stack") stackPreview(row);
    else if (row.type === "recipe") recipePreview(row);
    else {
      detail = new AbortController();
      const { signal } = detail;
      const buttons = actions((keepOpen) => activate(row, keepOpen), "Add", "Add, keep open");
      const link = managerLink(row.path, "Full details");
      preview.append(element("span", "mb-muted", "Loading details…"), buttons, link);
      const fill = (...parts) => { if (!signal.aborted) keepFocus(preview, () => preview.replaceChildren(...parts), input); };
      json(`/lm/loras/details?name=${encodeURIComponent(stem(row.path))}`, { signal }).then((data) => {
        fill(...overviewPanel(loraDetails(data.metadata, row.path), row.path, status), buttons, link);
      }, () => {
        fill(element("span", "mb-name", row.title), element("span", "mb-muted", "Details unavailable"), buttons);
      });
    }
  };

  const renderList = () => {
    if (browsing() && library && !folderRows(tree(), folder)) folder = "";
    rows = pickerRows(currentRows(), JSON.parse(widget.value), widget.fits.file);
    highlighted = Math.max(0, Math.min(highlighted, rows.length - 1));
    rowElements = rows.map(rowElement);
    list.replaceChildren();
    if (browsing()) {
      const nav = element("div", "mb-quick-nav");
      if (folder) {
        const back = button("", "Back to the parent folder", () => openFolder(parentFolder(folder), folder), "ghost");
        back.append(glyph("prev"), element("span", "", "Back"));
        nav.append(back);
      }
      nav.append(element("span", "mb-muted", folder || "All"));
      list.append(nav);
    }
    list.append(...rowElements);
    if (!rows.length) list.append(element("div", "mb-empty", emptyText()));
    for (const choice of layout.children) choice.setAttribute("aria-pressed", String(choice.dataset.mode === view));
    recentButton.setAttribute("aria-pressed", String(recentOnly));
    filters.setAttribute("aria-pressed", String(filtered));
    filters.textContent = filterLabel(activeFilters);
    filters.title = activeFilters ? `MooBox has ${plural(activeFilters, "active filter")}` : "No active filters are set in MooBox";
    status.textContent = summary();
    renderPreview();
  };

  const loadSearch = async () => {
    search?.abort();
    search = new AbortController();
    const { signal } = search;
    const current = tab;
    const text = encodeURIComponent(query());
    // With a family the list searches the library itself.
    loading = tab !== "LoRAs" || family === "Any";
    listError = false;
    if (!loading) highlighted = 0;
    renderList();
    if (!loading) return;
    try {
      // The Preset Stacks are listed once per opening of their tab and searched in the list.
      const data = await json(current === "Recipes" ? `/lm/recipes?page=1&page_size=30&sort_by=date&search=${text}`
        : current === STACKS ? "/lm/stacks"
        : `/lm/loras/relative-paths?search=${text}&limit=60&match_model_name=true&include_model_name=true${filtered ? "&use_active_filters=true" : ""}`, { signal });
      if (signal.aborted) return;
      if (current === "Recipes") recipes = recipeRows(data.items);
      else if (current === STACKS) stacks = stackRows(data.stacks).map((row) => ({ type: "stack", ...row }));
      else found = libraryRows(data.items);
    } catch {
      if (signal.aborted) return;
      listError = true;
      if (current === "Recipes") recipes = []; else if (current === STACKS) stacks = []; else found = [];
    }
    loading = false;
    highlighted = 0;
    renderList();
  };

  const loadLibrary = async () => {
    loads?.abort();
    loads = new AbortController();
    const { signal } = loads;
    library = undefined;
    libraryError = false;
    json("/lm/loras/active-filters", { signal }).then((data) => {
      if (signal.aborted) return;
      activeFilters = filterCount(data.filters);
      renderList();
    }, () => {});
    try {
      const [data, paths] = await Promise.all([json(`/lm/loras/folder-index${filtered ? "?use_active_filters=true" : ""}`, { signal }),
        family === "Any" ? undefined : members ?? familyLoras(family, signal)]);
      if (signal.aborted) return;
      members = paths;
      library = paths ? filterIndex(data.root, (item) => paths.has(pathKey(item.relative_path))) : data.root;
    } catch {
      if (signal.aborted) return;
      libraryError = true;
    }
    renderList();
  };

  const setTab = (name) => {
    tab = name;
    title.textContent = TAB_TITLES[name];
    target.textContent = `Add to ${node.title || "MooBox LoRA Loader"} (#${node.id})${name === "LoRAs" && family !== "Any" ? ` · Family: ${family}` : ""}`;
    dialog.setAttribute("aria-label", title.textContent);
    for (const choice of tabs.children) choice.setAttribute("aria-selected", String(choice.textContent === name));
    options.hidden = name !== "LoRAs";
    input.placeholder = name === "Recipes" ? "Search recipes, tags, LoRA names…" : name === STACKS ? "Search Preset Stacks…" : "Search file or model name…";
    input.setAttribute("aria-label", name === "Recipes" ? "Search recipes" : name === STACKS ? "Search Preset Stacks" : "Search LoRAs");
    hints.textContent = HINTS[name];
    input.value = "";
    highlighted = 0;
    clearTimeout(timer);
    loadSearch();
    input.focus();
  };
  tabs.append(...Object.keys(HINTS).map((name) => {
    const choice = button(name, name, () => setTab(name), "ghost");
    choice.setAttribute("role", "tab");
    return choice;
  }));

  input.addEventListener("input", () => {
    clearTimeout(timer);
    if (tab === STACKS) { highlighted = 0; renderList(); return; }
    search?.abort();
    timer = setTimeout(loadSearch, 180);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      highlight(Math.max(0, Math.min(rows.length - 1, highlighted + (event.key === "ArrowDown" ? 1 : -1))));
    } else if (browsing() && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
      event.preventDefault();
      if (event.key === "ArrowLeft" && folder) openFolder(parentFolder(folder), folder);
      else if (event.key === "ArrowRight" && rows[highlighted]?.type === "folder") openFolder(rows[highlighted].path);
    } else if (event.key === "Enter" && rows[highlighted]) {
      event.preventDefault();
      activate(rows[highlighted], event.shiftKey);
    }
  });
  // Keys typed in the dialog stay out of ComfyUI's shortcuts.
  dialog.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); close(); anchor.focus(); }
    keepTab(dialog, event);
  });
  backdrop.addEventListener("pointerdown", (event) => {
    if (event.target === backdrop) close();
  });
  document.body.append(backdrop);
  anchor.setAttribute("aria-expanded", "true");
  quickPick = { owner: widget, close };
  readContent("loras", true).then(() => { if (!closed) renderList(); });
  loadLibrary();
  setTab("LoRAs");
}

// `triggers` makes it the LoRA Loader + Triggers widget: every card also holds the trigger words of its LoRA.
function loaderWidget(node, name, triggers = false) {
  const root = element("div", "mb mb-loras");
  const searchArea = element("div", "mb-search-area");
  const search = element("input", "mb-input mb-search");
  search.type = "search";
  search.placeholder = "Search LoRAs to add…";
  search.setAttribute("aria-label", "Search LoRAs to add");
  search.autocomplete = "off";
  const results = element("div", "mb-results");
  const topbar = element("div", "mb-joined");
  topbar.append(search);
  const addManagerButtons = () => {
    const quickAdd = button("", "Quick Pick from MooBox", () => openQuickPick(node, widget, quickAdd));
    quickAdd.setAttribute("aria-haspopup", "dialog");
    quickAdd.append(glyph("plus"), element("span", "", "Add"));
    topbar.append(quickAdd, managerLink(""));
  };
  searchArea.append(topbar, results);
  const status = element("div", "mb-status");
  status.setAttribute("role", "status");
  const searchPanel = element("div", "mb-panel mb-search-panel");
  searchPanel.append(searchArea, status);
  const list = element("div", "mb-list");
  const listHeading = element("div", "mb-section-head");
  const listPanel = element("div", "mb-panel mb-list-panel");
  listPanel.append(listHeading, list);
  root.append(searchPanel, listPanel);
  const output = element("div", "mb-panel mb-output");
  const copied = element("span", "mb-muted");
  copied.setAttribute("role", "status");
  if (triggers) root.append(output);
  let timer, controller, disposed = false, selecting = false, searching = false;
  let widget, synced;
  let selected = 0;
  let dragFrom = -1;
  const expanded = new Set();
  // LoRAs whose preview did not load: their cards leave the picture out, so the name moves up to the switch.
  const noPreview = new Set();
  const fits = fitLabels(node, () => (widget ? JSON.parse(widget.value).map((entry) => entry.name) : []));
  root.addEventListener("pointerenter", fits.refresh);

  const isListed = (name) => loraIndex(JSON.parse(widget.value), name, fits.file) >= 0;
  const select = async (name) => {
    if (selecting) return;
    selecting = true;
    status.textContent = "Adding LoRA…";
    try {
      const listed = isListed(name);
      if (!listed) {
        const entry = await newLora(name);
        if (disposed) return;
        change(node, widget, addLora(JSON.parse(widget.value), entry));
      }
      search.value = "";
      search.focus();
      results.replaceChildren();
      status.textContent = listed ? "Already in the list" : "";
    } catch (error) {
      if (!disposed) status.textContent = `Could not add LoRA: ${error.message}`;
    } finally {
      selecting = false;
    }
  };

  const showInfo = (anchor, entry) => {
    if (popover?.anchor === anchor) { closePopover(); return; }
    const box = element("div", "mb-popup mb-popover");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", `Details for ${entry.name}`);
    const tabs = element("div", "mb-tabs");
    tabs.setAttribute("role", "tablist");
    const body = element("div", "mb-info-body", "Loading details…");
    const note = element("div", "mb-status");
    note.setAttribute("role", "status");
    box.append(tabs, body, note, managerLink(entry.name, "Full details"));
    // Closing, opening another popover or removing the node aborts the requests of this one.
    const request = new AbortController();
    const { signal } = request;
    openPopover(anchor, box, widget, () => request.abort());
    box.focus({ preventScroll: true });
    const lora = encodeURIComponent(stem(entry.name));
    // Notes are shown read-only: saving them would write MooBox's model metadata.
    Promise.all([
      json(`/lm/loras/details?name=${lora}`, { signal }),
      json(`/lm/loras/block-weight-schema?name=${lora}`, { signal }).then((data) => blockGroups(data.schema.blocks), () => []),
      json(`/lm/loras/get-notes?name=${lora}`, { signal }).then((data) => data.notes || "", () => ""),
    ]).then(([details, blocks, notes]) => {
      if (!signal.aborted) showTabs(tabs, body, infoTabs(blocks), infoPanels(entry, details.metadata, blocks, notes, note));
    }, () => {
      if (!signal.aborted) body.textContent = "Details unavailable";
    });
  };

  const move = (from, to) => {
    const current = JSON.parse(widget.value);
    if (from === to || to < 0 || to >= current.length) return;
    current.splice(to, 0, current.splice(from, 1)[0]);
    change(node, widget, current);
  };

  const wordCloud = (entry, index, defaultActive) => {
    const scope = ` of ${entry.name}`;
    const save = (next) => {
      const current = JSON.parse(widget.value);
      current[index] = next(current[index]);
      change(node, widget, current);
    };
    const cloud = element("div", "mb-pills mb-lora-words");
    const groups = loraSelection(entry, defaultActive).groups.filter((group) => group.present);
    groups.forEach((group, position) => {
      const mutate = (action) => save((saved) => {
        const selection = loraSelection(saved, defaultActive);
        action(selection.groups[position]);
        return { ...saved, selection };
      });
      const pills = wordPills(group, mutate, scope);
      // A group of several words gets its own switch and weight; a single word is its own group.
      let holder = pills[0];
      if (pills.length > 1) {
        holder = element("div", "mb-word-group");
        holder.setAttribute("role", "group");
        holder.setAttribute("aria-label", `Group ${group.text}${scope}`);
        holder.dataset.active = String(group.active);
        holder.append(toggle(group.active, `Enable group ${group.text}${scope}`, (active) => mutate((value) => { value.active = active; })), ...pills,
          field("Group", number(group.strength, `Group weight ${group.text}${scope}`, (strength) => mutate((value) => { value.strength = strength; }))));
      }
      if (group.custom) {
        const remove = button("", `Remove word ${group.text}${scope}`, () => save((saved) => removeWords(saved, group.text)), "ghost");
        remove.classList.add("mb-word-remove");
        remove.append(glyph("close"));
        holder.append(remove);
      }
      cloud.append(holder);
    });
    if (!groups.length) cloud.append(element("span", "mb-muted", "No trigger words"));
    return cloud;
  };

  const render = (entries) => keepFocus(root, () => build(entries));
  const build = (entries) => {
    const scroll = list.scrollTop;
    const defaultActive = startsActive(node);
    const hideWords = app.ui.settings.getSettingValue(HIDE_WORDS_SETTING);
    hidePreview();
    list.replaceChildren();
    const enabled = entries.filter((entry) => entry.active !== false).length;
    listHeading.replaceChildren(element("span", "mb-label", "Added LoRAs"), element("span", "mb-badge", `${enabled}/${entries.length} on`), fits.pill);
    if (entries.length) listHeading.append(button(enabled === entries.length ? "Disable all" : "Enable all", "Toggle all LoRAs", () => {
      change(node, widget, JSON.parse(widget.value).map((entry) => ({ ...entry, active: enabled !== entries.length })));
    }, "ghost"));
    if (!entries.length) {
      const empty = element("div", "mb-empty");
      empty.append(element("strong", "", "Build your LoRA list"), element("span", "", triggers
        ? "Search above and choose a result to add your first LoRA. Use the eye button on its card to show its trigger words and switch them on."
        : "Search above and choose a result to add your first LoRA."));
      list.append(empty);
    }
    // A CLIP strength that differs shows beside the model strength. Then every card has the slot, so the controls stay in columns.
    const clips = entries.map(clipText);
    const clipSlots = clips.some(Boolean);
    const sizes = fits.tags(entries.map((entry) => entry.name));
    entries.forEach((entry, index) => {
      const card = element("div", "mb-card mb-lora");
      const update = (patch) => {
        const current = JSON.parse(widget.value);
        current[index] = { ...current[index], ...patch };
        change(node, widget, current);
      };
      const linked = entry.linked ?? Number(entry.strength) === Number(entry.clipStrength);
      const open = expanded.has(entry.name);

      const handle = element("span", "mb-grip");
      handle.append(glyph("grip"));
      handle.title = "Drag to reorder";
      handle.draggable = true;
      handle.addEventListener("dragstart", (event) => {
        dragFrom = index;
        hidePreview();
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", entry.name);
        event.dataTransfer.setDragImage(card, 12, 12);
        card.classList.add("mb-dragging");
      });
      handle.addEventListener("dragend", () => {
        dragFrom = -1;
        card.classList.remove("mb-dragging");
        list.querySelectorAll(".mb-drop-before, .mb-drop-after").forEach((item) => item.classList.remove("mb-drop-before", "mb-drop-after"));
      });
      card.addEventListener("dragover", (event) => {
        if (dragFrom < 0) return;
        event.preventDefault();
        const rect = card.getBoundingClientRect();
        const after = event.clientY > rect.top + rect.height / 2;
        card.classList.toggle("mb-drop-after", after);
        card.classList.toggle("mb-drop-before", !after);
      });
      card.addEventListener("dragleave", () => card.classList.remove("mb-drop-before", "mb-drop-after"));
      card.addEventListener("drop", (event) => {
        if (dragFrom < 0) return;
        event.preventDefault();
        const after = card.classList.contains("mb-drop-after");
        const from = dragFrom;
        dragFrom = -1;
        let to = index + (after ? 1 : 0);
        if (from < to) to--;
        move(from, to);
      });
      const order = element("div", "mb-order");
      const up = button("", `Move ${entry.name} up`, () => move(index, index - 1), "ghost");
      const down = button("", `Move ${entry.name} down`, () => move(index, index + 1), "ghost");
      up.append(glyph("up"));
      down.append(glyph("down"));
      up.disabled = index === 0;
      down.disabled = index === entries.length - 1;
      order.append(up, down);

      const { title, folder } = loraLabel(entry.name);
      const label = element("span", "mb-name", title);
      label.title = entry.name;
      const identity = element("div", "mb-identity");
      const details = element("div", "mb-lora-details");
      details.append(sizes[index].el, sizes[index].clip, sizes[index].missing);
      identity.append(label, details);
      const thumb = element("img", "mb-thumb mb-lora-thumb");
      thumb.addEventListener("pointerenter", () => showPreview(thumb, entry.name));
      thumb.addEventListener("pointerleave", hidePreview);
      thumb.alt = "";
      thumb.loading = "lazy";
      thumb.hidden = noPreview.has(entry.name);
      thumb.addEventListener("error", () => { noPreview.add(entry.name); thumb.hidden = true; });
      thumb.classList.toggle("mb-mature", loraBlur(entry.name));
      thumb.src = previewUrl(entry.name);
      if (folder) details.append(element("span", "mb-muted mb-lora-folder", folder));

      const settings = button("", `${open ? "Hide" : "Show"} link and CLIP settings for ${entry.name}`, () => {
        if (expanded.has(entry.name)) expanded.delete(entry.name); else expanded.add(entry.name);
        render(JSON.parse(widget.value));
      }, "ghost");
      settings.classList.add("mb-icon");
      settings.dataset.focus = `settings ${entry.name}`;
      settings.append(glyph("settings"));
      settings.setAttribute("aria-expanded", String(open));
      settings.classList.toggle("mb-attention", !linked);
      const wordsShown = !(entry.wordsHidden ?? hideWords);
      const wordsToggle = button("", `${wordsShown ? "Hide" : "Show"} trigger words of ${entry.name}`, () => update({ wordsHidden: wordsShown }), "ghost");
      wordsToggle.classList.add("mb-icon");
      wordsToggle.dataset.focus = `words ${entry.name}`;
      wordsToggle.append(glyph(wordsShown ? "eye" : "eyeoff"));
      wordsToggle.setAttribute("aria-pressed", String(!wordsShown));
      const words = triggers ? loraSelection(entry, defaultActive).groups.filter((group) => group.present).flatMap((group) => group.items.map((item) => group.active && item.active)) : [];
      // Without words the count stays as an empty slot, so the controls line up over all cards.
      const wordCount = element("span", "mb-muted mb-word-count", words.length ? `${words.filter(Boolean).length}/${words.length}` : "");
      if (words.length) wordCount.title = "Trigger words switched on";
      const remove = button("", `Remove ${entry.name}`, () => change(node, widget, JSON.parse(widget.value).filter((item) => item.name !== entry.name)), "ghost");
      remove.classList.add("mb-icon");
      remove.append(glyph("trash"));

      const row = element("div", "mb-card-head");
      row.append(handle, order, toggle(entry.active !== false, `Enable ${entry.name}`, (active) => update({ active })), thumb, identity,
        number(entry.strength, `Model strength ${entry.name}`, (strength) => update({ strength, ...(linked ? { clipStrength: strength } : {}) })),
        ...(clipSlots ? [clipSlot(clips[index], entry)] : []), settings, ...(triggers ? [wordCount, wordsToggle] : []));
      if (managerFound()) {
        const info = button("", `Show details for ${entry.name}`, () => showInfo(info, entry), "ghost");
        info.classList.add("mb-icon");
        info.append(glyph("info"));
        info.setAttribute("aria-expanded", "false");
        row.append(info);
      }
      row.append(remove);
      card.dataset.active = String(entry.active !== false);
      card.append(row);

      if (open) {
        const link = button("", `Link model and CLIP for ${entry.name}`, () => update({ linked: !linked, ...(!linked ? { clipStrength: entry.strength } : {}) }));
        link.append(glyph("link"), element("span", "", linked ? "Linked" : "Link"));
        link.setAttribute("aria-pressed", String(linked));
        link.classList.add("mb-link-strengths");
        const extra = element("div", "mb-extra mb-joined");
        extra.append(element("span", "mb-addon", "CLIP"), number(entry.clipStrength, `CLIP strength ${entry.name}`, (clipStrength) => update({ clipStrength, ...(linked ? { strength: clipStrength } : {}) })), link);
        card.append(extra);
      }
      if (triggers && wordsShown) card.append(wordCloud(entry, index, defaultActive));
      list.append(card);
    });
    list.scrollTop = scroll;
    if (triggers) {
      output.hidden = !entries.length;
      const { text, loras, words } = triggerOutput(entries, defaultActive);
      const copy = copyButton("trigger words", text, copied);
      copy.disabled = !text;
      const collapsed = node.properties?.outputCollapsed === true;
      const fold = button("", `${collapsed ? "Show" : "Hide"} the output`, () => {
        node.properties ??= {};
        node.properties.outputCollapsed = !collapsed;
        render(JSON.parse(widget.value));
      }, "ghost");
      fold.classList.add("mb-icon", "mb-output-fold");
      fold.dataset.focus = "output";
      fold.append(glyph(collapsed ? "down" : "up"));
      fold.setAttribute("aria-expanded", String(!collapsed));
      const head = element("div", "mb-section-head");
      head.append(fold, element("span", "mb-label", "Output"), element("span", "mb-muted", `${loras} ${loras === 1 ? "LoRA" : "LoRAs"} on · ${words} ${words === 1 ? "word" : "words"} active`), copied, copy);
      copied.textContent = "";
      output.replaceChildren(head, ...(collapsed ? [] : [element("div", text ? "mb-output-text" : "mb-output-text mb-muted", text || "No trigger words are switched on.")]));
      return;
    }
    const words = activeWords(entries, node.mode);
    if (words !== synced) syncConnected(node, words);
    synced = words;
  };
  const result = makeWidget(node, name, root, readEntries, render);
  widget = result.widget;
  widget.fits = fits;
  if (triggers) {
    triggerLoaders.add(widget);
    widget.rerender = () => render(JSON.parse(widget.value));
  }
  // A loader created before the manager probe answered renders once more when it does.
  if (managerFound()) addManagerButtons();
  else managerAvailable().then((found) => {
    if (!found || disposed) return;
    addManagerButtons();
    render(JSON.parse(widget.value));
  });
  // The thumbnails of the cards blur once the manager's levels are known.
  readContent("loras").then((known) => { if (known.policy.blur && !disposed) render(JSON.parse(widget.value)); });
  // Status texts that are not about the search, such as the skipped LoRAs of a Preset Stack, stay.
  const closeResults = () => {
    clearTimeout(timer);
    controller?.abort();
    results.replaceChildren();
    if (searching) status.textContent = "";
    searching = false;
  };
  const runSearch = async () => {
    searching = true;
    controller?.abort();
    controller = new AbortController();
    const request = controller;
    const query = search.value.trim();
    results.replaceChildren();
    if (!query) { status.textContent = ""; return; }
    status.textContent = "Searching…";
    try {
      const family = nodeFamily(node);
      // MooBox returns at most 50 matches, so a family filter searches the full list here instead.
      const native = !managerFound() || family !== "Any";
      selected = 0;
      let offset = 0;
      let more;
      const known = readContent("loras");
      const ranked = fits.blocks ? `&model_blocks=${fits.blocks}` : "";
      let labelled = Promise.resolve();
      do {
        const data = await json(native
          ? nativeSearch(query, family, offset, ranked)
          : `/lm/loras/relative-paths?search=${encodeURIComponent(query)}&limit=50`, { signal: request.signal });
        const { policy, levels } = await known;
        if (disposed || request.signal.aborted || query !== search.value.trim()) return;
        const names = data.names || data.relative_paths || [];
        // MooBox LM does not know the model, so its page is ordered here.
        const sizes = !native && ranked ? await fits.ask(names, request.signal).catch(() => ({})) : undefined;
        if (request.signal.aborted) return;
        const page = (sizes ? orderByFit(names, sizes) : names).filter((name) => !hidden(policy, levelOf(levels, name).nsfw)).map((name) => ({ name, tag: fits.tag() }));
        const label = (answer) => page.forEach(({ name, tag }) => fits.fill(tag, answer[name]));
        if (sizes) label(sizes);
        // One page at a time, behind the results; they stay without labels when it fails.
        else if (page.length) labelled = labelled.then(() => fits.ask(page.map(({ name }) => name), request.signal)).then(label, () => {});
        // Later pages append without touching the highlighted result.
        results.append(...page.map(({ name, tag }) => resultChoice(name, isListed(name) ? "Added" : "", tag, () => select(name))));
        if (!offset) results.children[0]?.classList.add("mb-selected");
        offset += names.length;
        more = native && names.length > 0 && offset < data.total;
        const count = results.children.length;
        status.textContent = more ? `Showing ${offset} of ${data.total}…`
          : !count ? (family === "Any" ? "No matching LoRAs" : `No matches in family ${family}`)
          : `${native ? `${count} ${count === 1 ? "match" : "matches"}. ` : ""}Choose a result or press Enter to add it.`;
      } while (more);
    } catch (error) {
      if (!disposed && error.name !== "AbortError") status.textContent = "Search unavailable. Try again.";
    }
  };
  search.addEventListener("focus", () => {
    readContent("loras", true);
    fits.refresh();
    if (search.value.trim() && !results.children.length) runSearch();
  });
  searchArea.addEventListener("focusout", (event) => { if (!searchArea.contains(event.relatedTarget)) closeResults(); });
  // A press on a result or the scrollbar of the results leaves the focus in the search field.
  results.addEventListener("mousedown", (event) => event.preventDefault());
  search.addEventListener("input", () => {
    searching = true;
    controller?.abort();
    results.replaceChildren();
    clearTimeout(timer);
    timer = setTimeout(runSearch, 180);
  });
  search.addEventListener("keydown", (event) => {
    const choices = [...results.children];
    if (event.key === "Escape") { closeResults(); return; }
    if (!choices.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault(); event.stopPropagation();
      choices[selected]?.classList.remove("mb-selected");
      selected = (selected + (event.key === "ArrowDown" ? 1 : choices.length - 1)) % choices.length;
      choices[selected].classList.add("mb-selected");
      choices[selected].scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter") {
      event.preventDefault(); event.stopPropagation(); choices[selected].click();
    }
  });
  widget.closePopover = () => {
    closePopover(widget);
    if (quickPick?.owner === widget) quickPick.close();
  };
  const removed = widget.onRemove;
  widget.onRemove = function () {
    disposed = true; triggerLoaders.delete(widget); clearTimeout(timer); controller?.abort(); fits.stop(); hidePreview(); widget.closePopover();
    return removed?.apply(this, arguments);
  };
  // Results that were closed are searched again, with the family of that moment, when the field gets the focus.
  widget.refreshSearch = () => {
    if (!searchArea.contains(document.activeElement)) return;
    clearTimeout(timer);
    runSearch();
  };
  // Send to ComfyUI and Preset Stacks from Quick Pick: one undoable change, then the new entries get ComfyUI's file name and their words.
  widget.applyCode = (code, mode, note = "") => {
    const before = JSON.parse(widget.value);
    const after = mergeLoraCode(before, code, mode, fits.file);
    change(node, widget, after);
    status.textContent = note;
    widget.completeSent(after.filter((entry) => !before.some((saved) => saved.name === entry.name)).map((entry) => entry.name));
  };
  widget.refreshWords = () => render(JSON.parse(widget.value));
  // Sent LoRAs are added at once under MooBox's name; this swaps in ComfyUI's file name and reads their trigger words.
  // It belongs to the step that added them, so it is not an undo step of its own.
  widget.completeSent = async (sentNames) => {
    for (const sent of sentNames) {
      let name = sent, words = [];
      try {
        if (!isLoraFile(sent)) name = await comfyName(sent);
        words = await loraWords(name);
      } catch (error) {
        if (!disposed) status.textContent = `Could not complete ${sent}: ${error.message}`;
      }
      if (disposed) return;
      widget.value = JSON.stringify(JSON.parse(widget.value).map((entry) => entry.name === sent ? { ...entry, name, words } : entry));
      node.graph?.setDirtyCanvas(true, true);
    }
  };
  return result;
}

function triggerWidget(node, name) {
  const root = element("div", "mb mb-triggers");
  let widget;
  let previousList;
  // A value in API format can have a source with words that no group names; they follow default_active until something is chosen.
  const listed = (value) => (value.source ? reconcileWords(value, value.source, startsActive(node)) : value);
  const render = (value) => keepFocus(root, () => build(listed(value)));
  const build = (state) => {
    const scroll = previousList?.scrollTop ?? 0;
    root.replaceChildren();
    const visible = state.groups.filter((group) => group.present !== false);
    const count = visible.reduce((sum, group) => sum + group.items.filter((item) => group.active && item.active).length, 0);
    const total = visible.reduce((sum, group) => sum + group.items.length, 0);
    const pills = state.view === "pills";
    const mutate = (index, action) => {
      const value = listed(JSON.parse(widget.value));
      action(value.groups[index]);
      change(node, widget, value);
    };
    const heading = element("div", "mb-section-head");
    const views = element("div", "mb-joined mb-views");
    for (const [view, text] of [["groups", "Groups"], ["pills", "Pills"]]) {
      const choice = button(text, `Show trigger words as ${view}`, () => change(node, widget, { ...JSON.parse(widget.value), view }));
      choice.setAttribute("aria-pressed", String(pills === (view === "pills")));
      views.append(choice);
    }
    heading.append(element("span", "mb-label", "Trigger words"), element("span", "mb-badge", `${count}/${total} active`), views);
    root.append(heading);
    const absent = state.groups.length - visible.length;
    const list = element("div", "mb-list");
    if (!visible.length) {
      const empty = element("div", "mb-empty");
      empty.append(element("strong", "", "Ready for trigger words"), element("span", "", "Connect your loader’s trigger_words output, or enter words below."));
      list.append(empty);
    }
    // Groups the source no longer produces stay editable in a dashed section until the user forgets them.
    const parked = element("div", "mb-absent");
    if (absent) {
      const title = element("div", "mb-section-head");
      title.append(element("span", "mb-label", `Not in source (${absent})`), button("Forget all", "Remove saved selections of groups the source no longer contains", () => {
        const value = listed(JSON.parse(widget.value));
        change(node, widget, { ...value, groups: value.groups.filter((group) => group.present !== false) });
      }, "ghost"));
      parked.append(title);
    }
    for (const [target, present] of [[list, true], [parked, false]]) {
      const groups = [...state.groups.entries()].filter(([, group]) => (group.present !== false) === present);
      if (pills && groups.length) {
        const cloud = element("div", "mb-pills");
        for (const [index, group] of groups) cloud.append(...wordPills(group, (action) => mutate(index, action)));
        target.append(cloud);
      }
      for (const [index, group] of pills ? [] : groups) {
        const box = element("div", "mb-card mb-group");
        box.dataset.active = String(group.active);
        const update = (action) => mutate(index, action);
        const row = element("div", "mb-card-head");
        const identity = element("div", "mb-identity");
        const label = element("span", "mb-name", group.text);
        label.title = group.text;
        identity.append(label);
        row.append(toggle(group.active, `Enable group ${group.text}`, (active) => update((item) => { item.active = active; })), identity,
          field("Weight", number(group.strength, `Group strength ${group.text}`, (strength) => update((item) => { item.strength = strength; }))));
        const words = element("div", "mb-pills");
        words.append(...wordPills(group, update));
        box.append(row, words);
        target.append(box);
      }
    }
    if (absent) list.append(parked);
    root.append(list);
    list.scrollTop = scroll;
    previousList = list;
    const editor = element("details", "mb-source-editor");
    const connected = node.inputs?.some((input) => input.name === "trigger_words" && input.link != null) || false;
    editor.open = !connected && !state.source;
    editor.append(element("summary", "", connected ? "Source · connected to loader" : "Edit source words"));
    const manual = element("textarea", "mb-input mb-source");
    manual.placeholder = "One group per line. Separate words within a group with commas.";
    manual.setAttribute("aria-label", "Trigger words");
    manual.readOnly = connected;
    manual.value = splitWords(state.source, true).join("\n");
    manual.addEventListener("change", () => {
      change(node, widget, reconcileWords(state, manual.value.trim().replace(/\s*\n+\s*/g, ",, "), startsActive(node)));
    });
    editor.append(textField(manual, "trigger words", () => `trigger words · ${node.title}`));
    root.append(editor);
  };
  const result = makeWidget(node, name, root, readSelection, render);
  widget = result.widget;
  widget.refreshWords = () => {
    const sync = widget.lastSync;
    if (sync?.after !== widget.value) { render(JSON.parse(widget.value)); return; }
    widget.value = sync.before;
    setTriggerSource(node, sync.source);
  };
  // ComfyUI drops the trigger_words input when the connected loader is bypassed or muted; the saved source must not stand in for it then.
  widget.serializeValue = () => {
    const value = JSON.parse(widget.value);
    return JSON.stringify(node.inputs?.some((input) => input.name === "trigger_words" && input.link != null) ? { ...value, source: "" } : value);
  };
  const removed = widget.onRemove;
  widget.onRemove = function () {
    closeEditor(root);
    return removed?.apply(this, arguments);
  };
  return result;
}

// MooBox LM's Send to ComfyUI: append and prepend switch a listed LoRA on with the sent strengths, replace keeps only the sent ones.
for (const comfyClass of [LOADER, COMBINED]) registerLoraHandler(comfyClass, {
  applyLoraCode(node, code, mode) {
    node.widgets.find((item) => item.name === "loras").applyCode(code, mode);
  },
});

app.registerExtension({
  name: "MooBox.LoRAToolkit",
  settings: [{
    id: HIDE_WORDS_SETTING, category: ["MooBox", "LoRA Loader + Triggers", "Hide trigger words"], name: "Hide trigger words by default",
    tooltip: "A LoRA card whose eye button you have not used follows this setting.",
    type: "boolean", defaultValue: true, onChange: () => triggerLoaders.forEach((widget) => widget.rerender()),
  }],
  getCustomWidgets() {
    return {
      MOOBOX_LORAS: (node, name) => loaderWidget(node, name),
      MOOBOX_LORATRIGGERS: (node, name) => loaderWidget(node, name, true),
      MOOBOX_TRIGGERS: triggerWidget,
    };
  },
  beforeRegisterNodeDef(type, data) {
    if (data.name !== LOADER && data.name !== TRIGGERS && data.name !== COMBINED) return;
    const previous = type.prototype.onExecuted;
    type.prototype.onExecuted = function (message) {
      previous?.apply(this, arguments);
      if (data.name === LOADER && message.trigger_words) syncConnected(this, message.trigger_words[0]);
      if (data.name === TRIGGERS && message.source) setTriggerSource(this, message.source[0]);
      // An entry saved without words gets the ones the run read from its file, so they show up as pills.
      if (data.name === COMBINED && message.file_words?.length) {
        const widget = this.widgets.find((item) => item.name === "loras");
        const read = new Map(message.file_words);
        widget.value = JSON.stringify(JSON.parse(widget.value).map((entry) => (entry.words?.length || !read.has(entry.name) ? entry : { ...entry, words: read.get(entry.name) })));
      }
    };
    const wordsOf = (node) => node.widgets?.find((item) => item.name === (data.name === TRIGGERS ? "selection" : "loras"));
    if (data.name !== LOADER) {
      const created = type.prototype.onNodeCreated;
      type.prototype.onNodeCreated = function () {
        created?.apply(this, arguments);
        const defaultActive = this.widgets?.find((item) => item.name === "default_active");
        if (!defaultActive) return;
        const changed = defaultActive.callback;
        defaultActive.callback = (...args) => { changed?.(...args); wordsOf(this).refreshWords(); };
      };
      // A saved workflow sets default_active after the words and without a callback.
      const configured = type.prototype.onConfigure;
      type.prototype.onConfigure = function () {
        configured?.apply(this, arguments);
        wordsOf(this)?.refreshWords();
      };
    }
    if (data.name !== TRIGGERS) {
      followModel(type, "loras");
      const created = type.prototype.onNodeCreated;
      type.prototype.onNodeCreated = function () {
        created?.apply(this, arguments);
        const family = this.widgets?.find((item) => item.name === "family");
        const loras = this.widgets?.find((item) => item.name === "loras");
        if (family && loras) {
          const changed = family.callback;
          family.callback = (...args) => { changed?.(...args); loras.refreshSearch(); };
        }
      };
      const removed = type.prototype.onRemoved;
      type.prototype.onRemoved = function () {
        removed?.apply(this, arguments);
        this.widgets?.find((item) => item.name === "loras")?.closePopover();
      };
    }
    if (data.name === LOADER) {
      const connected = type.prototype.onConnectionsChange;
      type.prototype.onConnectionsChange = function () {
        connected?.apply(this, arguments);
        const widget = this.widgets?.find((item) => item.name === "loras");
        if (widget) syncConnected(this, activeWords(JSON.parse(widget.value), this.mode));
      };
    }
  },
});
