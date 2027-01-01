import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { managerAvailable, managerFound } from "./bridge.js";
import { glyph } from "./icons.js";
import { followButtonSetting, openManagerLink } from "./launcher.js";
import { baseModels, comboOptions, entryLabel, fileKind, folderView, libraryFile, listedName, matchNames, missingReason, modelEntry, modelKind, modelNotes, modelRows, recentRows, rememberModel, sizeBadge } from "./loaderstate.js";
import { managerAppUrl } from "./modernui.js";
import { blurred, hidden, levelOf, parentFolder, searchRows } from "./state.js";
import { addWidget, button, closePopover, content, element, json, keepFocus, keepTab, openPopover, readContent } from "./widgets.js";
import "./styles.js";

const LOADERS = ["MooBoxCheckpointLoader", "MooBoxDiffusionModelLoader", "MooBoxCombinedLoader"];
const COMBINED = "MooBoxCombinedLoader";
// The fields of Load Combined that show only for some models.
const isAnima = (family) => family?.anima === true;
const MODEL_FIELDS = { shift: isAnima, sampling: isAnima, qwen35_name: (family) => family?.connector === "v2" };
// The text encoder and VAE fields of Load Combined, which the notes can set: the model folder, the title of the notes' Choose button and the words in labels.
const NOTE_FIELDS = {
  clip_name: { folder: "text_encoders", title: "Choose a fitting text encoder", label: "Text encoder", many: "text encoders" },
  vae_name: { folder: "vae", title: "Choose a fitting VAE", label: "VAE", many: "VAEs" },
  qwen35_name: { folder: "text_encoders", title: "Choose a Qwen3.5 4B encoder", label: "Qwen3.5 encoder", many: "Qwen3.5 encoders" },
};
// Per model folder: the library page, the manager's sub type and the words in labels.
const KINDS = {
  checkpoints: { page: "checkpoints", type: "checkpoint", one: "checkpoint", many: "checkpoints" },
  diffusion_models: { page: "checkpoints", type: "diffusion_model", one: "diffusion model", many: "diffusion models" },
};
const FREE_ENCODERS_SETTING = "MooBox.Anima.FreeEncoders";
const HINTS = "Up/Down Navigate · Left/Right Folder · Enter Open/Use · Esc Close";
// One picker at a time, appended to the body; it closes on Escape, its close button, the backdrop, a pick or node removal.
let picker;

function previewUrl(folder, name) {
  return api.apiURL(`/moobox-model/preview?folder=${encodeURIComponent(folder)}&name=${encodeURIComponent(name)}`);
}

// The model's page in MooBox LM.
function detailsUrl(kind, filePath) {
  return `${managerAppUrl(import.meta.url)}${kind.page}?open=${encodeURIComponent(filePath.replaceAll("\\", "/"))}`;
}

// Chrome keeps drawing its broken-image icon after a failed picture, also without a src; only a picture that loads clears it.
const BLANK = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";

export function showBlank(thumb) {
  thumb.dataset.empty = "true";
  thumb.src = BLANK;
}

export function thumbnail(src, mature = false) {
  const thumb = element("img", "mb-thumb");
  thumb.alt = "";
  thumb.classList.toggle("mb-mature", mature);
  thumb.loading = "lazy";
  thumb.addEventListener("error", () => showBlank(thumb));
  thumb.addEventListener("load", () => { if (thumb.src !== BLANK) delete thumb.dataset.empty; });
  if (src) thumb.src = src;
  else showBlank(thumb);
  return thumb;
}

// Hovering a row shows its picture enlarged beside it; a model without a picture shows none.
let largePreview;

function hideLargePreview() {
  largePreview?.remove();
  largePreview = undefined;
}

function hoverPreview(row, thumb, type = "pointerenter") {
  row.addEventListener(type, () => {
    if (largePreview || thumb.dataset.empty || !thumb.complete || !thumb.currentSrc) return;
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

// What the model lists say about each model, by model folder: the last answers, so a list that opens again has its labels at once.
const animaSizes = new Map();
const libraryBases = new Map();
// The kind and precision of each text encoder and VAE, by folder.
const fileKinds = new Map();

// Keeps what the server read from the file headers of a folder. A failed request leaves the last answer.
async function readHeaders(answers, folder, path, part, signal, changed) {
  let answer;
  try {
    answer = await json(path, { signal });
  } catch {
    return;
  }
  if (signal.aborted) return;
  answers.set(folder, answer[part]);
  changed();
}

const readSizes = (folder, signal, changed) => readHeaders(animaSizes, folder, `/moobox-model/sizes${folder === "checkpoints" ? "?folder=checkpoints" : ""}`, "sizes", signal, changed);
const readKinds = (folder, signal, changed) => readHeaders(fileKinds, folder, `/moobox-model/kinds?folder=${folder}`, "kinds", signal, changed);

// The base models from the manager's library, for the names in `values`.
async function readBases(folder, values, signal, changed) {
  if (!await managerAvailable() || signal.aborted) return;
  const listed = Object.keys(KINDS).filter((of) => values.some((value) => modelEntry(value, folder).folder === of));
  let answers;
  try {
    answers = await Promise.all(listed.map((of) => libraryItems(KINDS[of], signal)));
  } catch {
    return;
  }
  if (signal.aborted) return;
  libraryBases.set(folder, Object.assign({}, ...answers.map((items, index) => baseModels(items, values, folder, listed[index]))));
  changed();
}

// The second line of a model field and of a row in the model lists, as on a LoRA card: the pills and then the folder.
function modelDetails(...parts) {
  const details = element("span", "mb-model-details");
  details.append(...parts);
  return details;
}

// What follows the name in a row of a model list: the second line and, with `bases`, the base model or precision in a column at the right, which is there when it is empty too.
// Returns the function that shows a later answer of `kind`.
function kindLabels(row, where, current, bases, kind) {
  const size = element("span", "mb-fit");
  const base = element("span", "mb-model-base");
  row.append(modelDetails(...(current ? [element("span", "mb-badge", "Current")] : []), size, where), ...(bases ? [base] : []));
  const show = () => {
    const known = kind();
    size.hidden = !known.size;
    size.textContent = known.size?.text ?? "";
    size.title = known.size?.title ?? "";
    base.textContent = base.title = known.base;
    // The row has a label of its own, so a screen reader does not read these texts.
    row.setAttribute("aria-description", [size.title, base.title].filter(Boolean).join(", "));
  };
  show();
  return show;
}

// Browse the manager's library of one model kind: folders, search, preview and recent picks. `current` is the listed name of the widget's value. Picking sets the widget only.
function openPicker(node, widget, anchor, folder, current, choose) {
  closePopover();
  // Opened with the keyboard, the field can still be under the pointer.
  hideLargePreview();
  picker?.close();
  const kind = KINDS[folder];
  const recentKey = `moobox.modelPick.recent.${folder}`;
  let view = "folders", path = "", recentOnly = false, closed = false, loading = true, failed = false;
  let library = [], recent = readRecent(recentKey), rows = [], rowElements = [], labels = [], highlighted = 0;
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
  // The arrow keys of the search field drive the rows; without its own tabIndex the browser makes a scrolling list a Tab stop.
  list.tabIndex = -1;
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

  const renderPreview = () => keepFocus(preview, buildPreview, input);
  const buildPreview = () => {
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
    details.dataset.focus = "Full details";
    details.append(glyph("external"), element("span", "", "Full details"));
    details.href = detailsUrl(kind, row.filePath);
    details.target = "_blank";
    details.rel = "noopener noreferrer";
    followButtonSetting(details, close);
    const actions = element("div", "mb-quick-actions");
    const useButton = button("Use", `Use ${row.title}`, () => use(row));
    useButton.dataset.focus = "Use";
    actions.append(useButton, details);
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
    choice.tabIndex = -1;
    choice.setAttribute("role", "option");
    choice.setAttribute("aria-selected", String(index === highlighted));
    if (index === highlighted) choice.classList.add("mb-selected");
    if (row.type === "folder") {
      choice.setAttribute("aria-label", `Open folder ${row.name}, ${plural(row.count, kind.one, kind.many)}`);
      choice.append(glyph("folder"), element("span", "mb-quick-name", row.name), element("span", "mb-muted", String(row.count)), glyph("next"));
    } else {
      choice.setAttribute("aria-label", `Use ${row.path}`);
      choice.title = row.path;
      choice.append(thumbnail(row.preview, blurred(content(kind.page).policy, row.level)), element("span", "mb-quick-name", row.title));
      labels.push(kindLabels(choice, element("span", "mb-quick-path", row.path), row.path === current, true, () => modelKind(row.path, animaSizes.get(folder) ?? {}, row.baseModel)));
    }
    choice.addEventListener("pointermove", () => highlight(index));
    // The focus stays in the search field.
    choice.addEventListener("mousedown", (event) => event.preventDefault());
    choice.addEventListener("click", () => activate(row));
    return choice;
  };

  const renderList = () => {
    if (browsing() && !folderView(library, path).length) path = "";
    rows = recentOnly ? searchRows(recentRows(recent, library), query()) : browsing() ? folderView(library, path) : searchRows(library, query());
    highlighted = Math.max(0, Math.min(highlighted, rows.length - 1));
    labels = [];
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
    if (!rows.length) list.append(element("div", "mb-empty", loading ? "Loading…" : failed ? `The ${kind.many} of MooBox are unavailable.` : recentOnly ? (recentRows(recent, library).length ? `No matching recently picked ${kind.many}` : `No recently picked ${kind.many} yet.`) : `No matching ${kind.many}`));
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
    keepTab(dialog, event);
  });
  backdrop.addEventListener("pointerdown", (event) => {
    if (event.target === backdrop) close();
  });
  document.body.append(backdrop);
  anchor.setAttribute("aria-expanded", "true");
  picker = { owner: widget, close };
  renderList();
  input.focus();
  readSizes(folder, request.signal, () => labels.forEach((show) => show()));
  // The manager's list already leaves out hidden models; its settings decide the blur.
  Promise.all([libraryItems(kind, request.signal), readContent(kind.page, true)]).then(([items]) => {
    library = modelRows(items, widget.options.values || []);
  }, () => {
    failed = true;
  }).finally(() => {
    if (closed) return;
    loading = false;
    // Start at the current model, unless the user already searches or switched the view.
    const start = browsing() && library.find((row) => row.path === current);
    if (start) {
      path = start.folder;
      highlighted = folderView(library, path).indexOf(start);
    }
    renderList();
    if (start) rowElements[highlighted].scrollIntoView({ block: "nearest" });
  });
}

// One undo step. ComfyUI's undo listens to the canvas events; without them a click in a widget is saved only at the next one.
function setField(node, widget, value) {
  node.graph?.beforeChange?.();
  app.canvas.emitBeforeChange();
  widget.value = value;
  widget.callback?.(value);
  node.graph?.afterChange?.();
  app.canvas.emitAfterChange();
  node.setDirtyCanvas?.(true, true);
}

// The button of a field; a click opens its list or closes it again.
function pickButton(className, openList) {
  const pick = element("button", `mb-btn ${className}`);
  pick.type = "button";
  pick.setAttribute("aria-haspopup", "listbox");
  pick.setAttribute("aria-expanded", "false");
  pick.addEventListener("click", (event) => {
    event.stopPropagation();
    if (pick.getAttribute("aria-expanded") === "true") closePopover();
    else openList();
  });
  return pick;
}

function chevron() {
  const icon = glyph("down");
  icon.classList.add("mb-model-chevron");
  return icon;
}

// The searchable list under a field. `names` and `current` are read again at every fill; without `thumb` the rows have no picture; `kind` gives their labels and `bases` the column at the right.
// Its signal aborts when the list closes.
function openNameList(widget, pick, { title, many, names, current, label, thumb, kind, bases, choose }) {
  const box = element("div", "mb-popup mb-popover mb-model-menu");
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-label", title);
  const search = element("input", "mb-input mb-search");
  search.type = "search";
  search.autocomplete = "off";
  search.placeholder = `Search ${many}…`;
  search.setAttribute("aria-label", `Search ${many}`);
  const list = element("div", "mb-model-list");
  list.setAttribute("role", "listbox");
  box.append(search, list);
  let choices = [], labels = [], highlighted = 0;
  const highlight = (index) => {
    choices[highlighted].classList.remove("mb-selected");
    choices[highlighted].setAttribute("aria-selected", "false");
    highlighted = index;
    choices[index].classList.add("mb-selected");
    choices[index].setAttribute("aria-selected", "true");
  };
  const fill = (moved = current()) => {
    const chosen = current();
    const matches = matchNames(names(), search.value);
    highlighted = Math.max(0, matches.indexOf(moved));
    labels = [];
    choices = matches.map((item, index) => {
      const entry = label(item);
      const choice = button("", item, () => { closePopover(widget); choose(item); pick.focus(); }, "ghost");
      choice.classList.add("mb-result");
      choice.setAttribute("role", "option");
      choice.setAttribute("aria-selected", String(index === highlighted));
      choice.classList.toggle("mb-selected", index === highlighted);
      if (thumb) {
        const picture = thumb(item);
        // After an arrow key hid the picture, the next move over the same row shows it again.
        hoverPreview(choice, picture, "pointermove");
        choice.append(picture);
      } else {
        choice.classList.add("mb-component-choice");
      }
      choice.addEventListener("pointermove", () => highlight(index));
      choice.append(element("span", "mb-result-name", entry.title));
      labels.push(kindLabels(choice, element("span", "mb-result-folder", entry.where), item === chosen, bases, () => kind(item)));
      return choice;
    });
    // A row that is removed under the pointer gets no pointerleave.
    hideLargePreview();
    list.replaceChildren(...choices);
    if (!choices.length) list.append(element("div", "mb-empty", `No matching ${many}`));
    choices[highlighted]?.scrollIntoView({ block: "nearest" });
  };
  search.addEventListener("input", () => fill());
  search.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!choices.length) return;
      hideLargePreview();
      highlight((highlighted + (event.key === "ArrowDown" ? 1 : choices.length - 1)) % choices.length);
      choices[highlighted].scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter" && choices[highlighted]) {
      event.preventDefault();
      choices[highlighted].click();
    }
  });
  const closing = new AbortController();
  openPopover(pick, box, widget, () => { closing.abort(); hideLargePreview(); });
  const rect = pick.getBoundingClientRect();
  const width = Math.min(Math.max(rect.width, 320), window.innerWidth - 16);
  box.style.width = `${width}px`;
  box.style.left = `${Math.max(8, Math.min(rect.left, window.innerWidth - width - 8))}px`;
  fill();
  search.focus({ preventScroll: true });
  // Filling again keeps the row the user moved to; its title is the name.
  return { refill: () => fill(choices[highlighted]?.title), signal: closing.signal, showLabels: () => labels.forEach((show) => show()) };
}

// The combo value as a searchable list with a preview per model; the saved value stays ComfyUI's file name.
function modelWidget(node, name, [, spec]) {
  const folder = spec.modelFolder;
  const kind = KINDS[folder];
  let value = spec.default ?? spec.options?.[0] ?? "", disposed = false;
  const root = element("div", "mb mb-model mb-joined");
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  const pick = pickButton("mb-model-pick", () => openList());
  const thumb = thumbnail("");
  const label = element("span", "mb-result-name");
  const where = element("span", "mb-result-folder");
  hoverPreview(pick, thumb);
  const size = element("span", "mb-fit");
  size.hidden = true;
  pick.append(thumb, label, modelDetails(size, where), chevron());
  root.append(pick);
  const level = (item) => levelOf(content(kind.page).levels, modelEntry(item, folder).name);
  const mature = (item) => blurred(content(kind.page).policy, level(item).preview);
  // Why a saved checkpoint is not listed, asked once per value; a short note from the details button.
  let reasonFor, reason, notice = "";
  // The running request of the details button; it is only for the value it started with.
  let lookup;
  // The server's answer and the value it was asked for: the size label and the listed name, as a saved value can have the folder of another system.
  // Another value has no label and is not marked missing until its own answer came.
  let badge, file, answerFor;
  const listedValue = () => (answerFor === value && file) || value;
  const askReason = () => {
    const asked = (reasonFor = value);
    reason = undefined;
    json(`/moobox-model/parts?name=${encodeURIComponent(asked)}`).then((parts) => {
      if (disposed || asked !== value) return;
      reason = missingReason(parts);
      if (reason) render();
    }, () => {});
  };

  const render = () => {
    const names = widget.options.values || [];
    const entry = entryLabel(value || "", folder);
    const listed = names.includes(listedValue());
    const missing = Boolean(value) && !listed && answerFor === value;
    if (folder === "checkpoints" && missing && reasonFor !== value) askReason();
    label.textContent = value ? entry.title : `No ${kind.one}`;
    // The reason is too long for the line of a narrow node; the tooltip holds it in full.
    const incomplete = reasonFor === value && reason;
    const absent = incomplete || `Not found in ${entry.folder}`;
    where.textContent = notice || (!value ? "" : !missing ? entry.where : incomplete ? "Incomplete checkpoint" : absent);
    root.dataset.missing = String(missing);
    pick.title = missing ? `${value}\n${absent}` : listedValue() === value ? value : `${value}\nFound here as ${listedValue()}`;
    const sized = answerFor === value ? badge : undefined;
    size.hidden = !sized;
    size.textContent = sized?.text ?? "";
    size.title = sized?.title ?? "";
    pick.setAttribute("aria-label", `${kind.one}: ${value || "none"}${sized ? `, ${sized.title.split("\n")[0]}` : ""}`);
    thumb.classList.toggle("mb-mature", mature(listedValue()));
    if (value) thumb.src = previewUrl(entry.folder, entry.name);
    else showBlank(thumb);
  };

  const choose = (next) => setField(node, widget, next);

  const openList = () => {
    const list = openNameList(widget, pick, {
      title: `Choose a ${kind.one}`, many: kind.many, current: listedValue, choose,
      // With show_only_sfw hidden models leave the list; the chosen value always stays.
      names: () => widget.options.values.filter((item) => item === listedValue() || !hidden(content(kind.page).policy, level(item).nsfw)),
      label: (item) => entryLabel(item, folder),
      thumb: (item) => {
        const entry = modelEntry(item, folder);
        return thumbnail(previewUrl(entry.folder, entry.name), mature(item));
      },
      bases: managerFound(),
      kind: (item) => modelKind(item, animaSizes.get(folder) ?? {}, libraryBases.get(folder)?.[item]),
    });
    readSizes(folder, list.signal, list.showLabels);
    readBases(folder, widget.options.values, list.signal, list.showLabels);
    readContent(kind.page, true).then(() => {
      if (list.signal.aborted) return;
      list.refill();
      render();
    });
  };

  const widget = addWidget(node, name, root, {
    getValue: () => value,
    setValue: (next) => {
      if (next !== value) lookup?.abort();
      value = next;
      notice = "";
      render();
    },
    values: spec.options || [],
    serialize: true,
    hideInPanel: true,
    // One fixed 48px row (plus the margin) like a native combo; the node itself gets no minimum size.
    margin: 4,
    getMinHeight: () => 56,
    getMaxHeight: () => 56,
  });
  widget.serializeValue = () => value;

  // The chosen model's page in MooBox LM; the library is read when the button is pressed.
  const openDetails = async () => {
    lookup?.abort();
    lookup = new AbortController();
    const { signal } = lookup;
    notice = "Opening…";
    render();
    const entry = modelEntry(listedValue(), folder);
    let filePath, failed = false;
    try {
      filePath = value && libraryFile(await libraryItems(KINDS[entry.folder], signal), entry.name);
    } catch {
      failed = true;
    }
    if (signal.aborted) return;
    if (filePath) openManagerLink(detailsUrl(KINDS[entry.folder], filePath));
    notice = failed ? "MooBox LM is unavailable" : filePath ? "" : value ? "Not in the MooBox library yet" : `No ${kind.one} chosen`;
    render();
  };

  const addManagerButtons = () => {
    const browse = button("", `Browse ${kind.many} in MooBox`, () => openPicker(node, widget, browse, folder, listedValue(), choose));
    browse.classList.add("mb-icon", "mb-model-browse");
    browse.setAttribute("aria-haspopup", "dialog");
    browse.append(glyph("grid"));
    const details = button("", "Open details in MooBox LM", openDetails);
    details.classList.add("mb-icon", "mb-model-browse");
    details.append(glyph("external"));
    root.append(details, browse);
  };
  // Without a reachable manager there are no Details and Browse buttons; the list and its previews work on their own.
  if (managerFound()) addManagerButtons();
  else managerAvailable().then((found) => { if (found && !disposed) addManagerButtons(); });

  widget.closeMenus = () => {
    hideLargePreview();
    closePopover(widget);
    if (picker?.owner === widget) picker.close();
  };
  const removed = widget.onRemove;
  widget.onRemove = function () {
    disposed = true;
    lookup?.abort();
    widget.closeMenus();
    return removed?.apply(this, arguments);
  };
  widget.refreshList = render;
  widget.focusField = () => pick.focus({ preventScroll: true });
  widget.showAnswer = (nextBadge, nextFile) => { badge = nextBadge; file = nextFile; answerFor = value; render(); };
  render();
  readContent(kind.page).then((known) => { if (known.policy.blur && !disposed) render(); });
  return { widget };
}

// A text encoder or VAE field in the look of ComfyUI's own combo (loaders.css). The list is that of the model field without pictures.
function componentWidget(node, name, [, spec]) {
  const folder = spec.modelFolder;
  const { label, many } = NOTE_FIELDS[name];
  let value = spec.default ?? spec.options?.[0] ?? "";
  const root = element("div", "mb mb-component");
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  const kindOf = (item) => fileKind(fileKinds.get(folder)?.[item]);
  const pick = pickButton("mb-component-pick", () => {
    const list = openNameList(widget, pick, {
      title: label, many, names: () => widget.options.values, current: listedValue, label: nameLabel, bases: true, kind: kindOf, choose: (next) => setField(node, widget, next),
    });
    readKinds(folder, list.signal, () => { list.showLabels(); render(); });
  });
  const caption = element("span", "mb-component-label");
  if (spec.tooltip) caption.title = spec.tooltip;
  const title = element("span", "mb-component-value");
  const badge = element("span", "mb-fit");
  pick.append(caption, element("span", "mb-component-absent", "Not found"), title, badge, chevron());
  root.append(pick);
  const listedValue = () => listedName(value, widget.options.values);
  const nameLabel = (item) => (!item || item === "none" ? { title: "None", where: "" } : entryLabel(item, folder));

  const render = () => {
    const listed = listedValue();
    const missing = Boolean(value) && !widget.options.values.includes(listed);
    caption.textContent = widget.label || name;
    title.textContent = nameLabel(value).title;
    root.dataset.missing = String(missing);
    // A file that is gone can still be in the last answer.
    const known = missing ? fileKind() : kindOf(listed);
    const facts = [known.size?.text, known.base].filter(Boolean).join(", ");
    badge.hidden = !known.size;
    badge.textContent = known.size?.text ?? "";
    pick.title = [value, ...(missing ? [`Not found in ${folder}`] : listed === value ? [] : [`Found here as ${listed}`]), ...(facts ? [facts] : [])].join("\n");
    pick.setAttribute("aria-label", `${label}: ${value || "none"}${facts && `, ${facts}`}`);
  };

  const widget = addWidget(node, name, root, {
    getValue: () => value,
    setValue: (next) => { value = next; render(); },
    values: spec.options || [],
    serialize: true,
    hideInPanel: true,
    // The row of ComfyUI's own combo in both views.
    margin: 0,
    getMinHeight: () => 24,
    getMaxHeight: () => 24,
  });
  widget.serializeValue = () => value;
  widget.closeMenus = () => closePopover(widget);
  const removed = widget.onRemove;
  widget.onRemove = function () {
    widget.closeMenus();
    return removed?.apply(this, arguments);
  };
  widget.refreshList = render;
  render();
  return { widget };
}

// Asks for the kinds that the text encoder and VAE fields show, once per folder: clip_name and qwen35_name share theirs.
function askKinds(node) {
  node.mooboxKindRequest?.abort();
  const { signal } = (node.mooboxKindRequest = new AbortController());
  const fields = node.widgets.filter((item) => NOTE_FIELDS[item.name]);
  const folderOf = (widget) => NOTE_FIELDS[widget.name].folder;
  for (const folder of new Set(fields.map(folderOf))) {
    readKinds(folder, signal, () => { for (const widget of fields) if (folderOf(widget) === folder) widget.refreshList(); });
  }
}

// The notes about the chosen model, under the fields. Always the last widget and never saved: `serialize` keeps it out of widgets_values, the option out of the prompt.
function notesWidget(node) {
  let family, parts, shown = "[]", height = 0;
  const root = element("div", "mb mb-notes");
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  const list = element("div", "mb-notes-list");
  list.setAttribute("role", "status");
  root.append(list);
  const widget = addWidget(node, "model_notes", root, { serialize: false, hideInPanel: true, margin: 4, getMinHeight: () => height + 8, getMaxHeight: () => height + 8 });
  widget.serialize = false;
  widget.hidden = true;
  // The text wraps with the width of the node. The canvas makes a node that is too small for it taller and never makes one smaller.
  const observer = new ResizeObserver(() => {
    if (!list.offsetWidth || list.offsetHeight === height) return;
    height = list.offsetHeight;
    node.setDirtyCanvas?.(true, true);
  });
  observer.observe(list);

  const field = (name) => node.widgets.find((item) => item.name === name);
  // A field that gets its value through a link says nothing about the file that is used.
  const fieldValue = (name) => (node.inputs?.some((input) => input.widget?.name === name && input.link != null) ? null : field(name)?.value);
  // The note goes away with its focused button, so the focus moves to the model field.
  const use = (name, value) => {
    setField(node, field(name), value);
    node.widgets.find((item) => item.focusField).focusField();
  };

  const openChoices = (anchor, { field: name, names }) => {
    if (anchor.getAttribute("aria-expanded") === "true") { closePopover(widget); return; }
    const box = element("div", "mb-popup mb-popover mb-model-menu");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", anchor.title);
    const choices = element("div", "mb-model-list");
    choices.append(...names.map((item) => {
      const entry = entryLabel(item, NOTE_FIELDS[name].folder);
      const choice = button("", item, () => { closePopover(widget); use(name, item); }, "ghost");
      choice.classList.add("mb-result", "mb-notes-choice");
      choice.append(element("span", "mb-result-name", entry.title), element("span", "mb-result-folder", entry.where));
      return choice;
    }));
    box.append(choices);
    openPopover(anchor, box, widget);
    choices.children[0].focus({ preventScroll: true });
  };

  const noteElement = ({ text, tone, action }) => {
    const note = element("div", "mb-note");
    note.dataset.tone = tone;
    note.append(element("span", "", text));
    if (action?.names.length === 1) {
      const [name] = action.names;
      const only = button("", `Use ${name}`, () => use(action.field, name));
      only.append(element("span", "mb-name", `Use ${entryLabel(name, "").title}`));
      note.append(only);
    } else if (action) {
      const several = button("Choose…", NOTE_FIELDS[action.field].title, () => openChoices(several, action));
      several.setAttribute("aria-haspopup", "dialog");
      several.setAttribute("aria-expanded", "false");
      note.append(several);
    }
    return note;
  };

  widget.refreshNotes = () => {
    const notes = modelNotes(family, parts, fieldValue("clip_name"), fieldValue("vae_name"), fieldValue("qwen35_name"));
    if (JSON.stringify(notes) === shown) return;
    shown = JSON.stringify(notes);
    closePopover(widget);
    list.replaceChildren(...notes.map(noteElement));
    widget.hidden = !notes.length;
    if (!notes.length) height = 0;
    node.setDirtyCanvas?.(true, true);
  };
  // Until the new answer came, the same family keeps the parts it had.
  widget.showNotes = (nextFamily, nextParts) => {
    parts = nextParts ?? (nextFamily?.family === family?.family ? parts : undefined);
    family = nextFamily;
    widget.refreshNotes();
  };
  widget.closeMenus = () => closePopover(widget);
  const removed = widget.onRemove;
  widget.onRemove = function () {
    observer.disconnect();
    widget.closeMenus();
    return removed?.apply(this, arguments);
  };
}

// The text encoders and VAEs of a model family with what they are, asked once per page and again after Refresh.
const components = new Map();

function familyComponents(family) {
  if (!components.has(family)) {
    components.set(family, json(`/moobox-model/components?family=${encodeURIComponent(family)}`).catch(() => { components.delete(family); }));
  }
  return components.get(family);
}

// Everything that follows the chosen model: its size label, the notes and, in Load Combined, the fields of MODEL_FIELDS (the server decides again when the node runs).
// Loading a workflow and picking a model report the same change more than once in one go, so the question waits until that is done.
function modelChanged(node) {
  node.mooboxModelRequest?.abort();
  const { signal } = (node.mooboxModelRequest = new AbortController());
  queueMicrotask(async () => {
    if (signal.aborted || !node.graph) return;
    const model = node.widgets.find((item) => item.showAnswer);
    const notes = node.widgets.find((item) => item.showNotes);
    const folder = model.name === "ckpt_name" ? "&folder=checkpoints" : "";
    const family = model.value ? await json(`/moobox-model/family?name=${encodeURIComponent(model.value)}${folder}`, { signal }).catch(() => undefined) : undefined;
    if (signal.aborted) return;
    const show = (parts) => { model.showAnswer(sizeBadge(family, parts), family?.file); notes?.showNotes(family, parts); };
    if (node.comfyClass === COMBINED) showFields(node, family);
    show();
    if (!family?.family) return;
    const parts = await familyComponents(family.family);
    if (parts && !signal.aborted) show(parts);
  });
}

function showFields(node, family) {
  let changed = false, added = false;
  for (const widget of node.widgets || []) {
    const visible = MODEL_FIELDS[widget.name]?.(family);
    if (visible === undefined || widget.hidden === !visible) continue;
    widget.hidden = !visible;
    changed = true;
    added ||= visible;
  }
  if (!changed) return;
  // Showing the fields may need more room; a saved size that already fits stays as it is.
  if (added) node.setSize([node.size[0], Math.max(node.size[1], node.computeSize()[1])]);
  node.setDirtyCanvas?.(true, true);
}

function forEachLoader(graph, action) {
  for (const node of graph?.nodes || []) {
    if (LOADERS.includes(node.comfyClass)) action(node);
  }
}

// Prompt Encode runs on the server, which cannot read a browser setting and forgets the value when it restarts.
function sendFreeEncoders(enabled) {
  api.fetchApi("/moobox-encode/free-encoders", {
    method: "POST", headers: { "Content-Type": "application/json", "X-LM-Client": "moobox-canvas" }, body: JSON.stringify({ enabled }),
  }).catch(() => {});
}

app.registerExtension({
  name: "MooBox.Loaders",
  settings: [{
    id: FREE_ENCODERS_SETTING, category: ["MooBox", "Anima", "Free text encoders"], name: "Free the text encoders after Prompt Encode",
    tooltip: "For a model with a Qwen3.5 connector. Leaves about 9 GB of VRAM free while sampling; each new prompt takes a few seconds longer because the encoders load again.",
    type: "boolean", defaultValue: false, onChange: sendFreeEncoders,
  }],
  setup() {
    const send = () => sendFreeEncoders(app.ui.settings.getSettingValue(FREE_ENCODERS_SETTING));
    send();
    api.addEventListener("reconnected", send);
  },
  getCustomWidgets() {
    return { MOOBOX_MODEL: modelWidget, MOOBOX_COMPONENT: componentWidget };
  },
  // Refresh (R) updates ComfyUI's own combos only; the model lists of these loaders follow here.
  refreshComboInNodes(defs) {
    components.clear();
    const graphs = [app.rootGraph, ...(app.rootGraph?.subgraphs?.values?.() || [])];
    for (const graph of graphs) forEachLoader(graph, (node) => {
      for (const widget of node.widgets || []) {
        const options = widget.refreshList && comboOptions(defs[node.comfyClass], widget.name);
        if (!options) continue;
        widget.options.values = options;
        widget.refreshList();
      }
      askKinds(node);
      modelChanged(node);
    });
  },
  beforeRegisterNodeDef(type, data) {
    if (!LOADERS.includes(data.name)) return;
    const created = type.prototype.onNodeCreated;
    type.prototype.onNodeCreated = function () {
      created?.apply(this, arguments);
      this.setSize([Math.max(this.size[0], 320), this.size[1]]);
      if (data.name === COMBINED) showFields(this);
      if (data.name !== "MooBoxCheckpointLoader") notesWidget(this);
      const follow = (widget, action) => {
        const changed = widget.callback;
        widget.callback = (...args) => { changed?.(...args); action(); };
      };
      const notes = this.widgets.find((item) => item.showNotes);
      for (const widget of this.widgets) {
        if (widget.showAnswer) follow(widget, () => modelChanged(this));
        else if (NOTE_FIELDS[widget.name]) {
          // Renaming a field sets its label and then calls the callback with the same value.
          follow(widget, () => { widget.refreshList(); notes.refreshNotes(); });
          // ComfyUI sets the first label after making the widget, without a callback.
          widget.refreshList();
        }
      }
    };
    for (const hook of ["onAdded", "onConfigure"]) {
      const previous = type.prototype[hook];
      type.prototype[hook] = function () {
        previous?.apply(this, arguments);
        if (hook === "onAdded") askKinds(this);
        modelChanged(this);
      };
    }
    const connected = type.prototype.onConnectionsChange;
    type.prototype.onConnectionsChange = function () {
      connected?.apply(this, arguments);
      this.widgets?.find((item) => item.showNotes)?.refreshNotes();
    };
    const removed = type.prototype.onRemoved;
    type.prototype.onRemoved = function () {
      removed?.apply(this, arguments);
      this.mooboxModelRequest?.abort();
      this.mooboxKindRequest?.abort();
      for (const widget of this.widgets || []) widget.closeMenus?.();
    };
  },
});
