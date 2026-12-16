import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { managerAvailable, managerFound } from "./bridge.js";
import { glyph } from "./icons.js";
import { comboOptions, completeNames, entryLabel, folderView, matchNames, modelEntry, modelRows, partsLabel, recentRows, rememberModel, searchRows } from "./loaderstate.js";
import { managerAppUrl } from "./modernui.js";
import { blurred, hidden, levelOf, parentFolder } from "./state.js";
import { addWidget, button, closePopover, content, element, json, openPopover, readContent } from "./widgets.js";
import "./styles.js";

const LOADERS = ["MooBoxCheckpointLoader", "MooBoxDiffusionModelLoader", "MooBoxCombinedLoader"];
const COMBINED = "MooBoxCombinedLoader";
const AURA_WIDGETS = ["shift", "sampling"];
// Per model folder: the library page, the manager's sub type and the words in labels.
const KINDS = {
  checkpoints: { page: "checkpoints", type: "checkpoint", one: "checkpoint", many: "checkpoints" },
  diffusion_models: { page: "checkpoints", type: "diffusion_model", one: "diffusion model", many: "diffusion models" },
};
const HINTS = "Up/Down Navigate · Left/Right Folder · Enter Open/Use · Esc Close";
// Text encoder and VAE per checkpoint name, read when the first Load Checkpoint list appears and again on Refresh.
let checkpointParts = {}, partsRequest;
// "Only complete checkpoints" in the checkpoint list; kept while the page is open.
let completeOnly = false;
// One picker at a time, appended to the body; it closes on Escape, its close button, the backdrop, a pick or node removal.
let picker;

function previewUrl(folder, name) {
  return api.apiURL(`/moobox-model/preview?folder=${encodeURIComponent(folder)}&name=${encodeURIComponent(name)}`);
}

function readParts(fresh = false) {
  if (!partsRequest || fresh) partsRequest = json("/moobox-model/parts").catch(() => ({})).then((parts) => { checkpointParts = parts; });
  return partsRequest;
}

function thumbnail(src, mature = false) {
  const thumb = element("img", "mb-thumb");
  thumb.alt = "";
  thumb.classList.toggle("mb-mature", mature);
  thumb.loading = "lazy";
  thumb.addEventListener("error", () => { thumb.dataset.empty = "true"; });
  thumb.addEventListener("load", () => { delete thumb.dataset.empty; });
  if (src) thumb.src = src;
  else thumb.dataset.empty = "true";
  return thumb;
}

// Hovering a row shows its picture enlarged beside it; a model without a picture shows none.
let largePreview;

function hideLargePreview() {
  largePreview?.remove();
  largePreview = undefined;
}

function hoverPreview(row, thumb) {
  row.addEventListener("pointerenter", () => {
    hideLargePreview();
    if (thumb.dataset.empty || !thumb.complete || !thumb.currentSrc) return;
    const shown = element("img", "mb-popup mb-model-preview");
    largePreview = shown;
    shown.alt = "";
    shown.classList.toggle("mb-mature", thumb.classList.contains("mb-mature"));
    shown.style.visibility = "hidden";
    // The size is known once the picture has loaded; until then it stays invisible.
    shown.addEventListener("load", () => {
      const rect = row.getBoundingClientRect();
      const left = rect.right + 12 + shown.offsetWidth <= window.innerWidth ? rect.right + 12 : Math.max(8, rect.left - 12 - shown.offsetWidth);
      shown.style.left = `${left}px`;
      shown.style.top = `${Math.max(8, Math.min(rect.top, window.innerHeight - shown.offsetHeight - 8))}px`;
      shown.style.visibility = "";
    });
    shown.src = thumb.currentSrc;
    document.body.append(shown);
  });
  row.addEventListener("pointerleave", hideLargePreview);
}

function readRecent(key) {
  try {
    return JSON.parse(localStorage.getItem(key)) || [];
  } catch {
    return [];
  }
}

function writeRecent(key, recent) {
  try {
    localStorage.setItem(key, JSON.stringify(recent));
  } catch {
    // Recent picks are a convenience; blocked storage only loses the list.
  }
}

// All models of one sub type from the manager's list, a page of 500 at a time.
async function libraryItems(kind, signal) {
  const items = [];
  for (let page = 1, pages = 1; page <= pages; page++) {
    const data = await json(`/lm/${kind.page}/list?model_type=${kind.type}&sort_by=name&page_size=500&page=${page}`, { signal });
    items.push(...(data.items || []));
    pages = data.total_pages || 1;
  }
  return items;
}

// Browse the manager's library of one model kind: folders, search, preview and recent picks. Picking sets the widget only.
function openPicker(node, widget, anchor, folder, choose) {
  closePopover();
  picker?.close();
  const kind = KINDS[folder];
  const recentKey = `moobox.modelPick.recent.${folder}`;
  let view = "folders", path = "", recentOnly = false, closed = false, loading = true, failed = false;
  let library = [], recent = readRecent(recentKey), rows = [], rowElements = [], highlighted = 0;
  const request = new AbortController();
  const backdrop = element("div", "mb-popup mb-quick-backdrop");
  const dialog = element("div", "mb-quick");
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-label", `Pick a ${kind.one}`);
  dialog.tabIndex = -1;
  const heading = element("div", "mb-identity");
  heading.append(element("strong", "mb-quick-title", `Pick a ${kind.one}`), element("span", "mb-muted", `For ${node.title || "the loader"} (#${node.id})`));
  const closeButton = button("", "Close", () => { close(); anchor.focus(); }, "ghost");
  closeButton.classList.add("mb-icon");
  closeButton.append(glyph("close"));
  const head = element("div", "mb-quick-head");
  head.append(heading, closeButton);
  const input = element("input", "mb-input mb-search");
  input.type = "search";
  input.autocomplete = "off";
  input.placeholder = "Search file or model name…";
  input.setAttribute("aria-label", `Search ${kind.many}`);
  const layout = element("div", "mb-joined");
  for (const [mode, text] of [["folders", "Folder"], ["flat", "Flat"]]) {
    const choice = button(text, `${text} view`, () => { view = mode; highlighted = 0; renderList(); input.focus(); });
    choice.dataset.mode = mode;
    layout.append(choice);
  }
  const recentButton = button("Recent", `Show recently picked ${kind.many}`, () => { recentOnly = !recentOnly; highlighted = 0; renderList(); input.focus(); });
  const options = element("div", "mb-quick-options");
  options.append(layout, recentButton);
  const tools = element("div", "mb-quick-tools");
  tools.append(input, options);
  const list = element("div", "mb-quick-list");
  list.setAttribute("role", "listbox");
  const preview = element("aside", "mb-quick-preview");
  const body = element("div", "mb-quick-body");
  body.append(list, preview);
  const status = element("span", "mb-status");
  status.setAttribute("role", "status");
  const foot = element("div", "mb-quick-foot");
  foot.append(status, element("span", "mb-quick-hints", HINTS));
  dialog.append(head, tools, body, foot);
  backdrop.append(dialog);

  const close = () => {
    if (closed) return;
    closed = true;
    picker = undefined;
    hideLargePreview();
    request.abort();
    backdrop.remove();
    anchor.setAttribute("aria-expanded", "false");
  };
  const query = () => input.value.trim();
  const browsing = () => view === "folders" && !recentOnly && !query();
  const plural = (count, one, many) => `${count} ${count === 1 ? one : many}`;

  const use = (row) => {
    recent = rememberModel(recent, row);
    writeRecent(recentKey, recent);
    choose(row.path);
    close();
    anchor.focus();
  };

  const openFolder = (next, from = "") => {
    path = next;
    highlighted = Math.max(0, folderView(library, next).findIndex((row) => row.type === "folder" && row.path === from));
    renderList();
    input.focus();
  };
  const activate = (row) => (row.type === "folder" ? openFolder(row.path) : use(row));

  const renderPreview = () => {
    const row = rows[highlighted];
    preview.replaceChildren();
    if (!row) { preview.append(element("span", "mb-muted", `Select a ${kind.one} to see its details.`)); return; }
    if (row.type === "folder") {
      preview.append(element("span", "mb-name", row.name), element("span", "mb-muted", `${plural(row.count, kind.one, kind.many)}. Enter or Right opens the folder.`));
      return;
    }
    if (row.preview) {
      const video = /\.(mp4|webm|mov)(\?|$)/i.test(row.preview);
      const image = element(video ? "video" : "img", "mb-info-preview");
      if (video) Object.assign(image, { muted: true, loop: true, autoplay: true, playsInline: true });
      else image.alt = "";
      image.addEventListener("error", () => image.remove());
      image.classList.toggle("mb-mature", blurred(content(kind.page).policy, row.level));
      image.src = row.preview;
      preview.append(image);
    }
    const name = element("span", "mb-name", row.title);
    name.title = row.path;
    const details = element("a", "mb-btn mb-manager-link");
    details.append(glyph("external"), element("span", "", "Full details"));
    details.href = `${managerAppUrl(import.meta.url)}${kind.page}?open=${encodeURIComponent(row.filePath.replaceAll("\\", "/"))}`;
    details.target = "_blank";
    details.rel = "noopener noreferrer";
    const actions = element("div", "mb-quick-actions");
    actions.append(button("Use", `Use ${row.title}`, () => use(row)), details);
    preview.append(name, element("span", "mb-muted", row.baseModel || "Base model unknown"), element("span", "mb-quick-path", row.path), actions);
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

  const rowElement = (row, index) => {
    const choice = element("button", `mb-btn mb-quick-row mb-quick-${row.type === "folder" ? "folder" : "model"}`);
    choice.type = "button";
    choice.setAttribute("role", "option");
    choice.setAttribute("aria-selected", String(index === highlighted));
    if (index === highlighted) choice.classList.add("mb-selected");
    if (row.type === "folder") {
      choice.setAttribute("aria-label", `Open folder ${row.name}, ${plural(row.count, kind.one, kind.many)}`);
      choice.append(glyph("folder"), element("span", "mb-quick-name", row.name), element("span", "mb-muted", String(row.count)), glyph("next"));
    } else {
      choice.setAttribute("aria-label", `Use ${row.path}`);
      choice.title = row.path;
      const thumb = thumbnail(row.preview, blurred(content(kind.page).policy, row.level));
      hoverPreview(choice, thumb);
      choice.append(thumb, element("span", "mb-quick-name", row.title), element("span", "mb-quick-path", row.path));
      if (row.path === widget.value) choice.append(element("span", "mb-badge mb-quick-badge", "Current"));
    }
    choice.addEventListener("pointermove", () => highlight(index));
    choice.addEventListener("click", () => activate(row));
    return choice;
  };

  const renderList = () => {
    if (browsing() && !folderView(library, path).length) path = "";
    rows = recentOnly ? searchRows(recentRows(recent, library), query()) : browsing() ? folderView(library, path) : searchRows(library, query());
    highlighted = Math.max(0, Math.min(highlighted, rows.length - 1));
    rowElements = rows.map(rowElement);
    list.replaceChildren();
    if (browsing()) {
      const nav = element("div", "mb-quick-nav");
      if (path) {
        const back = button("", "Back to the parent folder", () => openFolder(parentFolder(path), path), "ghost");
        back.append(glyph("prev"), element("span", "", "Back"));
        nav.append(back);
      }
      nav.append(element("span", "mb-muted", path || "All"));
      list.append(nav);
    }
    list.append(...rowElements);
    if (!rows.length) list.append(element("div", "mb-empty", loading ? "Loading…" : failed ? `The ${kind.many} of MooBox are unavailable.` : recentOnly ? `No recently picked ${kind.many} yet.` : `No matching ${kind.many}`));
    for (const choice of layout.children) choice.setAttribute("aria-pressed", String(choice.dataset.mode === view));
    recentButton.setAttribute("aria-pressed", String(recentOnly));
    status.textContent = loading ? "Loading…" : failed ? "Library unavailable" : plural(rows.reduce((sum, row) => sum + (row.type === "folder" ? row.count : 1), 0), kind.one, kind.many) + (browsing() ? " in this folder" : "");
    renderPreview();
  };

  input.addEventListener("input", () => { highlighted = 0; renderList(); });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      highlight(Math.max(0, Math.min(rows.length - 1, highlighted + (event.key === "ArrowDown" ? 1 : -1))));
    } else if (browsing() && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
      event.preventDefault();
      if (event.key === "ArrowLeft" && path) openFolder(parentFolder(path), path);
      else if (event.key === "ArrowRight" && rows[highlighted]?.type === "folder") openFolder(rows[highlighted].path);
    } else if (event.key === "Enter" && rows[highlighted]) {
      event.preventDefault();
      activate(rows[highlighted]);
    }
  });
  // Keys typed in the dialog stay out of ComfyUI's shortcuts.
  dialog.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); close(); anchor.focus(); }
  });
  backdrop.addEventListener("pointerdown", (event) => {
    if (event.target === backdrop) close();
  });
  document.body.append(backdrop);
  anchor.setAttribute("aria-expanded", "true");
  picker = { owner: widget, close };
  renderList();
  input.focus();
  // The manager's list already leaves out hidden models; its settings decide the blur.
  Promise.all([libraryItems(kind, request.signal), readContent(kind.page, true)]).then(([items]) => {
    library = modelRows(items, widget.options.values || []);
  }, () => {
    failed = true;
  }).finally(() => {
    if (closed) return;
    loading = false;
    renderList();
  });
}

// The combo value as a searchable list with a preview per model; the saved value stays ComfyUI's file name.
function modelWidget(node, name, [, spec]) {
  const folder = spec.modelFolder;
  const kind = KINDS[folder];
  let value = spec.default ?? spec.options?.[0] ?? "", disposed = false, highlighted = 0;
  const root = element("div", "mb mb-model");
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  const pick = element("button", "mb-btn mb-model-pick");
  pick.type = "button";
  pick.setAttribute("aria-haspopup", "listbox");
  pick.setAttribute("aria-expanded", "false");
  const thumb = thumbnail("");
  const label = element("span", "mb-result-name");
  const where = element("span", "mb-result-folder");
  const badge = element("span", "mb-badge mb-parts-badge");
  badge.hidden = true;
  const chevron = glyph("down");
  chevron.classList.add("mb-model-chevron");
  hoverPreview(pick, thumb);
  pick.append(thumb, label, where, badge, chevron);
  root.append(pick);
  const level = (item) => levelOf(content(kind.page).levels, modelEntry(item, folder).name);
  const mature = (item) => blurred(content(kind.page).policy, level(item).preview);
  const parts = (item) => (folder === "checkpoints" ? partsLabel(checkpointParts[item]) : undefined);

  const render = () => {
    const names = widget.options.values || [];
    const entry = entryLabel(value || "", folder);
    const missing = parts(value);
    label.textContent = value ? entry.title : `No ${kind.one}`;
    where.textContent = !value ? "" : names.includes(value) ? entry.where : `Not found in ${entry.folder}`;
    root.dataset.missing = String(Boolean(value) && !names.includes(value));
    badge.hidden = !missing;
    badge.textContent = missing?.text ?? "";
    pick.title = missing ? `${value}\n${missing.hint}` : value;
    pick.setAttribute("aria-label", `${kind.one}: ${value || "none"}${missing ? `, ${missing.text}` : ""}`);
    thumb.classList.toggle("mb-mature", mature(value));
    if (value) thumb.src = previewUrl(entry.folder, entry.name);
    else { thumb.removeAttribute("src"); thumb.dataset.empty = "true"; }
  };

  const choose = (next) => {
    node.graph?.beforeChange?.();
    widget.value = next;
    widget.callback?.(next);
    node.graph?.afterChange?.();
    node.setDirtyCanvas?.(true, true);
  };

  const openList = () => {
    if (pick.getAttribute("aria-expanded") === "true") { closePopover(widget); return; }
    const box = element("div", "mb-popup mb-popover mb-model-menu");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", `Choose a ${kind.one}`);
    const search = element("input", "mb-input mb-search");
    search.type = "search";
    search.autocomplete = "off";
    search.placeholder = `Search ${kind.many}…`;
    search.setAttribute("aria-label", `Search ${kind.many}`);
    const list = element("div", "mb-model-list");
    list.setAttribute("role", "listbox");
    box.append(search);
    if (folder === "checkpoints") {
      const complete = button("Only complete checkpoints", "Leave out checkpoints without a text encoder or VAE", () => {
        completeOnly = !completeOnly;
        complete.setAttribute("aria-pressed", String(completeOnly));
        fill();
        search.focus({ preventScroll: true });
      });
      complete.classList.add("mb-model-complete");
      complete.setAttribute("aria-pressed", String(completeOnly));
      box.append(complete);
    }
    box.append(list);
    let choices = [], open = true;
    // With show_only_sfw hidden models leave the list; the chosen value always stays.
    const fill = () => {
      const { policy } = content(kind.page);
      const names = widget.options.values || [];
      const shown = folder === "checkpoints" && completeOnly ? completeNames(names, checkpointParts, value) : names;
      const matches = matchNames(shown, search.value).filter((item) => item === value || !hidden(policy, level(item).nsfw));
      highlighted = Math.max(0, matches.indexOf(value));
      choices = matches.map((item, index) => {
        const entry = entryLabel(item, folder);
        const missing = parts(item);
        const choice = button("", item, () => { closePopover(widget); choose(item); pick.focus(); }, "ghost");
        choice.classList.add("mb-result");
        choice.setAttribute("role", "option");
        choice.setAttribute("aria-selected", String(index === highlighted));
        choice.classList.toggle("mb-selected", index === highlighted);
        const thumb = thumbnail(previewUrl(entry.folder, entry.name), mature(item));
        hoverPreview(choice, thumb);
        choice.append(thumb, element("span", "mb-result-name", entry.title), element("span", "mb-result-folder", entry.where));
        const badges = element("span", "mb-result-add mb-result-badges");
        if (missing) {
          badges.append(element("span", "mb-badge mb-parts-badge", missing.text));
          choice.title = `${item}\n${missing.hint}`;
          choice.setAttribute("aria-label", `${item}, ${missing.text}`);
        }
        if (item === value) badges.append(element("span", "mb-badge", "Current"));
        if (badges.childElementCount) choice.append(badges);
        return choice;
      });
      list.replaceChildren(...choices);
      if (!choices.length) list.append(element("div", "mb-empty", `No matching ${kind.many}`));
      choices[highlighted]?.scrollIntoView({ block: "nearest" });
    };
    search.addEventListener("input", fill);
    search.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!choices.length) return;
        choices[highlighted]?.classList.remove("mb-selected");
        choices[highlighted]?.setAttribute("aria-selected", "false");
        highlighted = (highlighted + (event.key === "ArrowDown" ? 1 : choices.length - 1)) % choices.length;
        choices[highlighted].classList.add("mb-selected");
        choices[highlighted].setAttribute("aria-selected", "true");
        choices[highlighted].scrollIntoView({ block: "nearest" });
      } else if (event.key === "Enter" && choices[highlighted]) {
        event.preventDefault();
        choices[highlighted].click();
      }
    });
    openPopover(pick, box, widget, () => { open = false; });
    const rect = pick.getBoundingClientRect();
    const width = Math.min(Math.max(rect.width, 320), window.innerWidth - 16);
    box.style.width = `${width}px`;
    box.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))}px`;
    fill();
    search.focus({ preventScroll: true });
    readContent(kind.page, true).then(() => {
      if (!open) return;
      fill();
      render();
    });
    if (folder === "checkpoints") readParts().then(() => { if (open) fill(); });
  };
  pick.addEventListener("click", (event) => { event.stopPropagation(); openList(); });

  const widget = addWidget(node, name, root, {
    getValue: () => value,
    setValue: (next) => { value = next; render(); },
    values: spec.options || [],
    serialize: true,
    hideInPanel: true,
    // One fixed 48px row (plus the margin) like a native combo; the node itself gets no minimum size.
    margin: 4,
    getMinHeight: () => 56,
    getMaxHeight: () => 56,
  });
  widget.serializeValue = () => value;

  const addBrowse = () => {
    const browse = button("", `Browse ${kind.many} in MooBox`, () => openPicker(node, widget, browse, folder, choose));
    browse.classList.add("mb-icon", "mb-model-browse");
    browse.setAttribute("aria-haspopup", "dialog");
    browse.append(glyph("grid"));
    root.append(browse);
  };
  // Without a reachable manager there is no Browse button; the list and its previews work on their own.
  if (managerFound()) addBrowse();
  else managerAvailable().then((found) => { if (found && !disposed) addBrowse(); });

  widget.closeMenus = () => {
    hideLargePreview();
    closePopover(widget);
    if (picker?.owner === widget) picker.close();
  };
  const removed = widget.onRemove;
  widget.onRemove = function () {
    disposed = true;
    widget.closeMenus();
    return removed?.apply(this, arguments);
  };
  widget.refreshList = render;
  render();
  readContent(kind.page).then((known) => { if (known.policy.blur && !disposed) render(); });
  if (folder === "checkpoints") readParts().then(() => { if (!disposed) render(); });
  return { widget };
}

// The editor shows shift and sampling only for an Anima model; the server decides again when the node runs.
async function updateAura(node) {
  const model = node.widgets?.find((item) => item.name === "unet_name")?.value;
  const check = (node.mooboxAuraCheck = (node.mooboxAuraCheck || 0) + 1);
  let anima = false;
  if (model) {
    try {
      anima = (await json(`/moobox-model/family?name=${encodeURIComponent(model)}`)).anima === true;
    } catch {
      anima = false;
    }
  }
  if (check !== node.mooboxAuraCheck || !node.graph) return;
  showAura(node, anima);
}

function showAura(node, visible) {
  let changed = false;
  for (const widget of node.widgets || []) {
    if (!AURA_WIDGETS.includes(widget.name) || widget.hidden === !visible) continue;
    widget.hidden = !visible;
    changed = true;
  }
  if (!changed) return;
  // Showing the fields may need more room; a saved size that already fits stays as it is.
  if (visible) node.setSize([node.size[0], Math.max(node.size[1], node.computeSize()[1])]);
  node.setDirtyCanvas?.(true, true);
}

function forEachLoader(graph, action) {
  for (const node of graph?.nodes || []) {
    if (LOADERS.includes(node.comfyClass)) action(node);
  }
}

app.registerExtension({
  name: "MooBox.Loaders",
  getCustomWidgets() {
    return { MOOBOX_MODEL: modelWidget };
  },
  // Refresh (R) updates ComfyUI's own combos only; the model lists of these loaders follow here.
  refreshComboInNodes(defs) {
    const graphs = [app.rootGraph, ...(app.rootGraph?.subgraphs?.values?.() || [])];
    const refreshed = [];
    for (const graph of graphs) forEachLoader(graph, (node) => {
      for (const widget of node.widgets || []) {
        const options = widget.refreshList && comboOptions(defs[node.comfyClass], widget.name);
        if (!options) continue;
        widget.options.values = options;
        widget.refreshList();
        refreshed.push(widget);
      }
    });
    // The parts are read again only when a checkpoint list already asked for them.
    if (partsRequest) readParts(true).then(() => { for (const widget of refreshed) widget.refreshList(); });
  },
  beforeRegisterNodeDef(type, data) {
    if (!LOADERS.includes(data.name)) return;
    const created = type.prototype.onNodeCreated;
    type.prototype.onNodeCreated = function () {
      created?.apply(this, arguments);
      this.setSize([Math.max(this.size[0], 320), this.size[1]]);
      if (data.name !== COMBINED) return;
      showAura(this, false);
      const model = this.widgets?.find((item) => item.name === "unet_name");
      if (model) {
        const changed = model.callback;
        model.callback = (...args) => { changed?.(...args); updateAura(this); };
      }
      updateAura(this);
    };
    const configured = type.prototype.onConfigure;
    type.prototype.onConfigure = function () {
      configured?.apply(this, arguments);
      if (data.name === COMBINED) updateAura(this);
    };
    const removed = type.prototype.onRemoved;
    type.prototype.onRemoved = function () {
      removed?.apply(this, arguments);
      for (const widget of this.widgets || []) widget.closeMenus?.();
    };
  },
});
