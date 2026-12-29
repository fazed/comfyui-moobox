import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { fitLabels, followModel } from "./animafit.js";
import { managerAvailable, managerFound } from "./bridge.js";
import { glyph } from "./icons.js";
import { followButtonSetting } from "./launcher.js";
import { managerAppUrl } from "./modernui.js";
import { EMPTY_STACK, isMissing, libraryStatus, readStack, snapshotOf, stackRows, strengthText, wordsOff } from "./stackstate.js";
import { loraLabel } from "./state.js";
import { addWidget, button, captureWheel, closePopover, element, keepFocus, openPopover } from "./widgets.js";
import "./styles.js";

const NODE = "MooBoxLoraStackLoader";
const UNKNOWN = { gone: false, changed: false, missing: new Set() };

// A stack the library no longer has answers 404, which gives null; other failures throw.
async function stackJson(path, signal) {
  const response = await api.fetchApi(path, { signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Request failed (${response.status})`);
  return response.json();
}

// Tells MooBox LM that the stack was taken into a node (its "last used" time). The node never waits for it and works the same when it fails.
async function noteUsed(id) {
  try {
    await api.fetchApi(`/lm/stacks/${encodeURIComponent(id)}/used`, { method: "POST", headers: { "X-LM-Client": "moobox-canvas" } });
  } catch {
    // Only the sort order "Last used" of MooBox LM misses this use.
  }
}

// The node runs from the snapshot saved in this widget. The manager is asked only when the node is created or loaded
// (to compare revisions), when the stack list opens and on Refresh; a new snapshot replaces the old one only on a pick or Refresh,
// and only then the manager is told that the stack was used.
function stackWidget(node, name) {
  let state = readStack(EMPTY_STACK), status = UNKNOWN, manager = managerFound(), probed = manager, disposed = false, request;
  const root = element("div", "mb mb-stack");
  captureWheel(root);
  const fits = fitLabels(node, () => state.loras.map((entry) => entry.name));
  root.addEventListener("pointerenter", fits.refresh);
  const head = element("div", "mb-stack-head");
  const list = element("div", "mb-list mb-stack-list");
  const note = element("div", "mb-status");
  note.setAttribute("role", "status");
  root.append(head, list, note);
  const say = (text) => { note.textContent = text; };

  const withStack = (id, done) => {
    request?.abort();
    const current = (request = new AbortController());
    stackJson(`/lm/stacks/${encodeURIComponent(id)}`, current.signal).then((data) => {
      if (!current.signal.aborted && !disposed) done(data ? data.stack : null);
    }, () => {
      if (!current.signal.aborted && !disposed) say("MooBox LM did not answer; the saved copy is used.");
    });
  };

  const check = () => {
    if (!manager || !state.id) return;
    withStack(state.id, (stack) => { status = libraryStatus(state, stack); render(); });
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

  const load = (id, refresh) => withStack(id, (stack) => {
    if (!stack) {
      if (refresh) { status = libraryStatus(state, null); render(); }
      say(refresh ? "This Preset Stack is no longer in MooBox LM; the saved copy stays." : "This Preset Stack is no longer in MooBox LM.");
      return;
    }
    replace(snapshotOf(stack));
    noteUsed(stack.id);
    status = libraryStatus(state, stack);
    render();
    say(`${refresh ? "Refreshed" : "Loaded"} ${stack.name} from MooBox LM.`);
  });

  const openList = (anchor) => {
    if (anchor.getAttribute("aria-expanded") === "true") { closePopover(widget); return; }
    const box = element("div", "mb-popup mb-popover mb-stack-menu");
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-label", "Choose a Preset Stack");
    const choices = element("div", "mb-stack-choices");
    choices.setAttribute("role", "listbox");
    choices.append(element("div", "mb-empty", "Loading…"));
    box.append(choices);
    const listing = new AbortController();
    openPopover(anchor, box, widget, () => listing.abort());
    box.focus({ preventScroll: true });
    stackJson("/lm/stacks", listing.signal).then((data) => {
      if (listing.signal.aborted) return;
      const rows = stackRows(data?.stacks);
      choices.replaceChildren(...rows.map((row) => {
        const choice = button("", `Use ${row.name}`, () => { closePopover(widget); load(row.id, false); anchor.focus(); }, "ghost");
        choice.classList.add("mb-stack-choice");
        choice.setAttribute("role", "option");
        choice.setAttribute("aria-selected", String(row.id === state.id));
        choice.append(element("span", "mb-result-name", row.name), element("span", "mb-result-folder", row.detail));
        if (row.id === state.id) choice.append(element("span", "mb-badge", "Current"));
        return choice;
      }));
      if (!rows.length) choices.append(element("div", "mb-empty", "No Preset Stacks yet. Make one in MooBox LM."));
    }, () => {
      if (!listing.signal.aborted) choices.replaceChildren(element("div", "mb-empty", "The Preset Stacks of MooBox LM are unavailable."));
    });
  };

  const tools = () => {
    const box = element("div", "mb-stack-tools");
    const pick = button("", "Choose a Preset Stack", () => openList(pick));
    pick.setAttribute("aria-haspopup", "dialog");
    pick.setAttribute("aria-expanded", "false");
    pick.append(element("span", "", "Choose"), glyph("down"));
    const refresh = button("", "Refresh from MooBox LM", () => load(state.id, true));
    refresh.classList.add("mb-icon");
    refresh.append(glyph("refresh"));
    refresh.disabled = !state.id;
    box.append(pick, refresh);
    if (state.id) {
      const edit = element("a", "mb-btn mb-manager-link");
      edit.append(glyph("external"), element("span", "", "Edit"));
      edit.href = `${managerAppUrl(import.meta.url)}stacks?open=${encodeURIComponent(state.id)}`;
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
    const title = element("span", "mb-name", state.name || "No Preset Stack");
    title.title = state.name;
    const badges = element("div", "mb-stack-badges");
    badges.append(element("span", "mb-label", "Preset Stack"));
    if (status.changed) badges.append(element("span", "mb-badge", "changed in library"));
    if (status.gone) badges.append(element("span", "mb-badge mb-stack-missing", "not in library"));
    identity.append(badges, title);
    head.replaceChildren(identity);
    if (manager) head.append(tools());
    else if (probed) head.append(element("span", "mb-muted mb-stack-off-note", "MooBox LM is off; the saved copy is used."));
    const sizes = fits.tags(state.loras.map((entry) => entry.name));
    list.replaceChildren(...state.loras.map((entry, index) => {
      const active = entry.active !== false;
      const card = element("div", "mb-card mb-stack-row");
      card.dataset.active = String(active);
      const { title: lora, folder } = loraLabel(entry.name);
      const label = element("div", "mb-identity");
      const nameEl = element("span", "mb-name", lora);
      nameEl.title = entry.name;
      const details = element("div", "mb-lora-details");
      details.append(sizes[index].el);
      if (folder) details.append(element("span", "mb-muted mb-lora-folder", folder));
      label.append(nameEl, details);
      const strength = element("span", "mb-stack-strength", strengthText(entry));
      strength.title = "Model / CLIP strength";
      card.append(label, strength);
      // Words are chosen on the Preset Stacks page of MooBox LM; the node only says how many it leaves out.
      const off = wordsOff(entry);
      if (off) {
        const words = element("span", "mb-badge mb-stack-off", `${off} ${off === 1 ? "word" : "words"} off`);
        words.title = "Trigger words switched off in MooBox LM";
        card.append(words);
      }
      if (!active) card.append(element("span", "mb-badge mb-stack-off", "off"));
      // The library looks in the saved folder only; the badge hides itself when ComfyUI finds the file in another one.
      if (isMissing(status, entry)) card.append(sizes[index].missing);
      return card;
    }));
    if (!state.loras.length) list.append(element("div", "mb-empty", state.id ? "This Preset Stack is empty." : manager ? "Choose a Preset Stack from MooBox LM." : "No Preset Stack saved in this node."));
  };

  const widget = addWidget(node, name, root, {
    getValue: () => JSON.stringify(state),
    setValue: (value) => {
      const next = readStack(value);
      if (next.id !== state.id) status = UNKNOWN;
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
  // Without a reachable manager (MOOBOX_MANAGER=0) the widget shows the snapshot only and never asks /lm/.
  if (!probed) managerAvailable().then((found) => {
    if (disposed) return;
    manager = found;
    probed = true;
    render();
    check();
  });
  render();
  return { widget, minWidth: 320, minHeight: 150 };
}

const stackOf = (node) => node.widgets?.find((item) => item.name === "stack");

app.registerExtension({
  name: "MooBox.LoraStack",
  getCustomWidgets() {
    return { MOOBOX_LORASTACK: stackWidget };
  },
  beforeRegisterNodeDef(type, data) {
    if (data.name !== NODE) return;
    followModel(type, "stack");
    const created = type.prototype.onNodeCreated;
    type.prototype.onNodeCreated = function () {
      created?.apply(this, arguments);
      this.setSize([Math.max(this.size[0], 320), this.size[1]]);
    };
    // Loading a workflow (also undo and paste) compares the snapshot with the library once.
    const configured = type.prototype.onConfigure;
    type.prototype.onConfigure = function () {
      configured?.apply(this, arguments);
      stackOf(this)?.checkLibrary?.();
    };
    const removed = type.prototype.onRemoved;
    type.prototype.onRemoved = function () {
      removed?.apply(this, arguments);
      stackOf(this)?.onRemove?.();
    };
  },
});
