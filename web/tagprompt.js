import { api } from "../../scripts/api.js";
import { app } from "../../scripts/app.js";
import { release } from "./autocomplete.js";
import { glyph } from "./icons.js";
import { closeTagBrowser, openTagBrowser, recordTag } from "./tagmodal.js";
import { formatTags } from "./tags.js";
import { closeEditor, textField } from "./textfield.js";

const MIN_HEIGHT = 120;
// The minimum of ComfyUI's own multiline widget, so nodes saved with one keep their size.
const TEXT_MIN_HEIGHT = 50;
// The nodes that order their tags when they run; Sort writes that order into the field.
const ORDERING = ["MooBoxIllustriousTags", "MooBoxAnimaPrompt"];
const ORDER_OPTIONS = ["quality_tags", "unknown_tags", "artist_tags"];

function element(tag, className) {
  const el = document.createElement(tag);
  el.className = className;
  return el;
}

// One undo step: ComfyUI's undo listens to the canvas events.
function write(node, area, value) {
  node.graph?.beforeChange?.();
  app.canvas.emitBeforeChange();
  area.value = value;
  node.graph?.afterChange?.();
  app.canvas.emitAfterChange();
  node.setDirtyCanvas(true, true);
}

function tagWidget(node, name) {
  const root = element("div", "mb-tagbox");
  const picker = element("input", "mb-input");
  picker.type = "text";
  picker.placeholder = "Add a tag…";
  picker.autocomplete = "off";
  picker.spellcheck = false;
  picker.dataset.mbTagPicker = "1";
  const area = element("textarea", "mb-input mb-tag-area");
  area.placeholder = "tag, tag, …";
  area.spellcheck = false;
  area.dataset.mbTagField = "1";
  const browse = element("button", "mb-btn mb-tag-browse");
  browse.type = "button";
  browse.title = "Browse popular and most used tags";
  browse.setAttribute("aria-label", browse.title);
  browse.setAttribute("aria-haspopup", "dialog");
  browse.append(glyph("tag"), element("span", "", "Browse"));
  browse.addEventListener("click", () => openTagBrowser(node, area, browse));
  const bar = element("div", "mb-joined");
  bar.append(picker, browse);
  const kind = node.comfyClass ?? node.type;
  // Anima Prompt reads top down: sentences, tags, then the tools for the tags.
  const field = textField(area, name, () => `${name} · ${node.title}`);
  root.append(...(kind === "MooBoxAnimaPrompt" ? [field, bar] : [bar, field]));

  if (ORDERING.includes(kind)) {
    const sort = element("button", "mb-btn mb-tag-sort");
    sort.type = "button";
    sort.title = "Put the tags in the order this node sends them";
    sort.setAttribute("aria-label", sort.title);
    sort.append(glyph("sort"));
    sort.addEventListener("click", async () => {
      const body = { node: kind, tags: area.value };
      for (const name of ORDER_OPTIONS) body[name] = node.widgets.find((widget) => widget.name === name)?.value;
      sort.disabled = true;
      try {
        const response = await api.fetchApi("/moobox-tags/order", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const { tags } = await response.json();
        write(node, area, tags);
        sort.title = "Put the tags in the order this node sends them";
      } catch (error) {
        sort.title = `Could not sort the tags: ${error.message}`;
      }
      sort.disabled = false;
    });
    bar.append(sort);
  }

  picker.addEventListener("mb-tag", (event) => {
    write(node, area, formatTags(`${area.value}, ${event.detail}`));
    recordTag(event.detail);
  });
  // Both format the text, so a browser that sends change and then blur still makes one undo step.
  const commit = () => write(node, area, formatTags(area.value));
  area.addEventListener("change", commit);
  area.addEventListener("blur", commit);
  root.dataset.captureWheel = "true";
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  root.addEventListener("wheel", (event) => event.stopPropagation());

  const widget = node.addDOMWidget(name, "custom", root, {
    getValue: () => area.value,
    setValue: (value) => { area.value = value; },
    serialize: true,
    hideInPanel: true,
    getMinHeight: () => MIN_HEIGHT,
  });
  widget.computeLayoutSize = () => ({ minHeight: MIN_HEIGHT, minWidth: 300 });
  widget.serializeValue = () => formatTags(area.value);
  const removed = widget.onRemove;
  widget.onRemove = function () {
    release(picker);
    release(area);
    closeTagBrowser(area);
    closeEditor(area);
    return removed?.apply(this, arguments);
  };
  return { widget, minWidth: 300, minHeight: MIN_HEIGHT };
}

// The multiline text inputs of the MooBox nodes: the same field and editor as the tags, with tag autocomplete except for sentences.
function textWidget(node, name) {
  const area = element("textarea", "mb-input");
  area.spellcheck = false;
  area.dataset[name === "natural_text" ? "mbNoAc" : "mbTextField"] = "1";
  const root = textField(area, name, () => `${name} · ${node.title}`);
  // Autocomplete tidies the text on focusout, after the browser's own change event; the editor sends only a change.
  const commit = () => write(node, area, area.value);
  area.addEventListener("focusout", commit);
  area.addEventListener("change", (event) => { if (!event.isTrusted) commit(); });
  root.dataset.captureWheel = "true";
  root.addEventListener("pointerdown", (event) => event.stopPropagation());
  root.addEventListener("wheel", (event) => event.stopPropagation());
  const widget = node.addDOMWidget(name, "custom", root, {
    getValue: () => area.value,
    setValue: (value) => { area.value = value; },
    serialize: true,
    hideInPanel: true,
    getMinHeight: () => TEXT_MIN_HEIGHT,
  });
  widget.computeLayoutSize = () => ({ minHeight: TEXT_MIN_HEIGHT, minWidth: 200 });
  const removed = widget.onRemove;
  widget.onRemove = function () {
    release(area);
    closeEditor(area);
    return removed?.apply(this, arguments);
  };
  return { widget, minWidth: 200, minHeight: TEXT_MIN_HEIGHT };
}

app.registerExtension({
  name: "MooBox.TagPrompt",
  // Workflows saved before natural_text moved to the top hold their values in this order.
  beforeRegisterNodeDef(nodeType, nodeData) {
    if (nodeData.name === "MooBoxAnimaPrompt") nodeData.fallbackWidgetsValuesNames = ["tags", "unknown_tags", "sort", "natural_text"];
  },
  getCustomWidgets() {
    return { MOOBOX_TAGS: tagWidget, MOOBOX_TEXT: textWidget };
  },
});
