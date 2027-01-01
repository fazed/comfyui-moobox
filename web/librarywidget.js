import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { fitLabels } from "./animafit.js";
import { managerAvailable, managerFound } from "./bridge.js";
import { glyph } from "./icons.js";
import { followButtonSetting } from "./launcher.js";
import { managerAppUrl } from "./modernui.js";
import { isMissing, strengthText, wordsOff } from "./stackstate.js";
import { loraLabel } from "./state.js";
import { addWidget, button, captureWheel, closePopover, element, keepFocus, openPopover } from "./widgets.js";

const UNKNOWN = { gone: false, changed: false, missing: new Set() };

// An item the library no longer has answers 404, which gives null; other failures throw.
async function libraryJson(path, signal) {
  const response = await api.fetchApi(path, { signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json();
}

// The read-only row of one saved LoRA; `size` is its entry of fits.tags.
function loraRow(entry, size, status) {
  const active = entry.active !== false;
  const card = element("div", "mb-card mb-stack-row");
  card.dataset.active = String(active);
  const { title, folder } = loraLabel(entry.name);
  const label = element("div", "mb-identity");
  const name = element("span", "mb-name", title);
  name.title = entry.name;
  const details = element("div", "mb-lora-details");
  details.append(size.el, size.clip);
  if (folder) details.append(element("span", "mb-muted mb-lora-folder", folder));
  label.append(name, details);
  const strength = element("span", "mb-stack-strength", strengthText(entry));
  strength.title = "Model / CLIP strength";
  card.append(label, strength);
  // Words are chosen in MooBox LM; the node only says how many it leaves out.
  const off = wordsOff(entry);
  if (off) {
    const words = element("span", "mb-badge mb-stack-off", `${off} ${off === 1 ? "word" : "words"} off`);
    words.title = "Trigger words switched off in MooBox LM";
    card.append(words);
  }
  if (!active) card.append(element("span", "mb-badge mb-stack-off", "off"));
  // The library looks in the saved folder only; the badge hides itself when ComfyUI finds the file in another one.
  if (isMissing(status, entry)) card.append(size.missing);
  return card;
}

// One {name, detail} of a list to choose from, with its picture when it has one.
export function choiceRow({ name, detail }, title, selected, thumb, action) {
  const choice = button("", title, action, "ghost");
  choice.classList.add("mb-stack-choice");
  choice.setAttribute("role", "option");
  choice.setAttribute("aria-selected", String(selected));
  if (thumb) choice.append(thumb);
  choice.append(element("span", "mb-result-name", name), element("span", "mb-result-folder", detail));
  return choice;
}

// The widget of a node that runs from a saved copy of a library item (a Preset Stack, a character). The manager is asked only when the node is
// created or loaded (to compare revisions), when the list opens and on Refresh; a new snapshot replaces the old one only on a pick or Refresh.
//
// `kind` describes the item:
//   noun, page          its name in texts; the page of MooBox LM, which is also its route under /lm/ and the key of the list
//   key                 the key of one item in the answer of its route
//   read(value)         the state {id, name, loras, ...} of a saved value; anything unreadable gives the empty one
//   take(item, state)   {snapshot, note} for an item taken into the node; `note` is added to the status line
//   status(state, item) what the library says about the saved copy (libraryStatus)
//   rows(items)         the rows {id, name, detail} of the list
//   empty               the text for an item without LoRAs
// and optionally:
//   className           an extra class of the root
//   taken(id)           called after an item was taken into the node
//   prepare(fresh)      reads what the pictures need; a promise
//   lead(state, manager), controls(state, save), intro(state)   elements before the name, below the head and on top of the list
//   thumb(row)          the picture of a list row
export function libraryWidget(node, name, kind) {
  let state = kind.read(), status = UNKNOWN, manager = managerFound(), probed = manager, disposed = false, request;
  const { noun } = kind;
  const route = `/lm/${kind.page}`;
  const root = element("div", `mb mb-stack${kind.className ? ` ${kind.className}` : ""}`);
  captureWheel(root);
  const fits = fitLabels(node, () => state.loras.map((entry) => entry.name));
  root.addEventListener("pointerenter", fits.refresh);
  const head = element("div", "mb-stack-head");
  const controls = element("div", "mb-stack-controls");
  const list = element("div", "mb-list mb-stack-list");
  const note = element("div", "mb-status");
  note.setAttribute("role", "status");
  root.append(head, controls, list, note);
  const say = (text) => { note.textContent = text; };

  const withItem = (id, done) => {
    request?.abort();
    const current = (request = new AbortController());
    libraryJson(`${route}/${encodeURIComponent(id)}`, current.signal).then((data) => {
      if (!current.signal.aborted && !disposed) done(data ? data[kind.key] : null);
    }, () => {
      if (!current.signal.aborted && !disposed) say("MooBox LM did not answer; the saved copy is used.");
    });
  };

  const check = () => {
    if (!manager || !state.id) return;
    withItem(state.id, (item) => { status = kind.status(state, item); render(); });
  };

  // One undo step: ComfyUI's undo listens to the canvas events.
  const replace = (snapshot) => {
    node.graph?.beforeChange?.();
    app.canvas.emitBeforeChange();
    widget.value = JSON.stringify(snapshot);
    widget.callback?.(widget.value);
    node.graph?.afterChange?.();
    app.canvas.emitAfterChange();
    node.setDirtyCanvas?.(true, true);
  };
  const save = (snapshot) => { say(""); replace(snapshot); };

  const load = (id, refresh) => withItem(id, (item) => {
    if (!item) {
      if (refresh) { status = kind.status(state, null); render(); }
      say(refresh ? `This ${noun} is no longer in MooBox LM; the saved copy stays.` : `This ${noun} is no longer in MooBox LM.`);
      return;
    }
    const taken = kind.take(item, state);
    replace(taken.snapshot);
    kind.taken?.(item.id);
    status = kind.status(state, item);
    render();
    say([`${refresh ? "Refreshed" : "Loaded"} ${item.name} from MooBox LM.`, taken.note].filter(Boolean).join(" "));
  });

  const openList = (anchor) => {
    if (anchor.getAttribute("aria-expanded") === "true") { closePopover(widget); return; }
    const box = element("div", "mb-popup mb-popover mb-stack-menu");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", `Choose a ${noun}`);
    const choices = element("div", "mb-stack-choices");
    choices.setAttribute("role", "listbox");
    choices.append(element("div", "mb-empty", "Loading…"));
    box.append(choices);
    const listing = new AbortController();
    openPopover(anchor, box, widget, () => listing.abort());
    box.focus({ preventScroll: true });
    const ready = kind.prepare?.(true).then(() => { if (!disposed) render(); });
    libraryJson(route, listing.signal).then(async (data) => {
      await ready;
      if (listing.signal.aborted) return;
      const rows = kind.rows(data?.[kind.page]);
      choices.replaceChildren(...rows.map((row) => {
        const choice = choiceRow(row, `Use ${row.name}`, row.id === state.id, kind.thumb?.(row), () => { closePopover(widget); load(row.id, false); anchor.focus(); });
        if (row.id === state.id) choice.append(element("span", "mb-badge", "Current"));
        return choice;
      }));
      if (!rows.length) choices.append(element("div", "mb-empty", `No ${noun}s yet. Make one in MooBox LM.`));
    }).catch(() => {
      if (!listing.signal.aborted) choices.replaceChildren(element("div", "mb-empty", `The ${noun}s of MooBox LM are unavailable.`));
    });
  };

  // One button for the life of the widget: an answer that renders while the list is open must not replace the anchor of the popover.
  const pick = button("", `Choose a ${noun}`, () => openList(pick));
  pick.setAttribute("aria-haspopup", "dialog");
  pick.setAttribute("aria-expanded", "false");
  pick.append(element("span", "", "Choose"), glyph("down"));
  const tools = () => {
    const box = element("div", "mb-stack-tools");
    const refresh = button("", "Refresh from MooBox LM", () => load(state.id, true));
    refresh.classList.add("mb-icon");
    refresh.append(glyph("refresh"));
    refresh.disabled = !state.id;
    box.append(pick, refresh);
    if (state.id) {
      const edit = element("a", "mb-btn mb-manager-link");
      edit.append(glyph("external"), element("span", "", "Edit"));
      edit.href = `${managerAppUrl(import.meta.url)}${kind.page}?open=${encodeURIComponent(state.id)}`;
      edit.target = "_blank";
      edit.rel = "noopener noreferrer";
      followButtonSetting(edit);
      edit.title = `Edit ${state.name} in MooBox LM`;
      edit.setAttribute("aria-label", edit.title);
      edit.addEventListener("click", (event) => event.stopPropagation());
      box.append(edit);
    }
    return box;
  };

  const render = () => keepFocus(root, build);
  const build = () => {
    const identity = element("div", "mb-identity");
    const title = element("span", "mb-name", state.name || `No ${noun}`);
    title.title = state.name;
    const badges = element("div", "mb-stack-badges");
    badges.append(element("span", "mb-label", noun));
    if (status.changed) badges.append(element("span", "mb-badge", "changed in library"));
    if (status.gone) badges.append(element("span", "mb-badge mb-stack-missing", "not in library"));
    identity.append(badges, title);
    head.replaceChildren(...(kind.lead ? [kind.lead(state, manager)] : []), identity);
    if (manager) head.append(tools());
    else if (probed) head.append(element("span", "mb-muted mb-stack-off-note", "MooBox LM is off; the saved copy is used."));
    const sizes = fits.tags(state.loras.map((entry) => entry.name));
    list.replaceChildren(...(kind.intro?.(state) ?? []), ...state.loras.map((entry, index) => loraRow(entry, sizes[index], status)));
    if (!state.loras.length) list.append(element("div", "mb-empty", state.id ? kind.empty : manager ? `Choose a ${noun} from MooBox LM.` : `No ${noun} saved in this node.`));
    controls.replaceChildren(...(kind.controls?.(state, save) ?? []));
  };

  const widget = addWidget(node, name, root, {
    getValue: () => JSON.stringify(state),
    setValue: (value) => {
      const next = kind.read(value);
      if (next.id !== state.id) {
        status = UNKNOWN;
        // An answer that is still to come is about the item that was here before.
        request?.abort();
      }
      state = next;
      render();
    },
    serialize: true,
    hideInPanel: true,
    getMinHeight: () => 150,
  });
  widget.serializeValue = () => JSON.stringify(state);
  widget.checkLibrary = check;
  widget.fits = fits;
  const removed = widget.onRemove;
  widget.onRemove = function () {
    disposed = true;
    request?.abort();
    fits.stop();
    closePopover(widget);
    return removed?.apply(this, arguments);
  };
  const prepare = () => { if (manager) kind.prepare?.(false).then(() => { if (!disposed) render(); }); };
  // Without a reachable manager (MOOBOX_MANAGER=0) the widget shows the snapshot only and never asks /lm/.
  if (probed) prepare();
  else managerAvailable().then((found) => {
    if (disposed) return;
    manager = found;
    probed = true;
    render();
    prepare();
    check();
  });
  render();
  return { widget, minWidth: 320, minHeight: 150 };
}

// Loading a workflow (also undo and paste) compares the snapshot with the library once; removing the node ends what its widget started.
export function followLibrary(type, widgetName) {
  const widgetOf = (node) => node.widgets?.find((item) => item.name === widgetName);
  const configured = type.prototype.onConfigure;
  type.prototype.onConfigure = function () {
    configured?.apply(this, arguments);
    widgetOf(this)?.checkLibrary?.();
  };
  const removed = type.prototype.onRemoved;
  type.prototype.onRemoved = function () {
    removed?.apply(this, arguments);
    widgetOf(this)?.onRemove?.();
  };
}
