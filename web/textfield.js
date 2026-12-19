import { release } from "./autocomplete.js";
import { glyph } from "./icons.js";
import "./styles.js";

function element(tag, className, text) {
  const el = document.createElement(tag);
  el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function iconButton(icon, title) {
  const button = element("button", "mb-btn mb-icon");
  button.type = "button";
  button.dataset.variant = "ghost";
  button.title = title;
  button.setAttribute("aria-label", title);
  button.append(glyph(icon));
  return button;
}

// One editor at a time, appended to the body; it closes on Escape, its close button, the backdrop or removal of its field.
let editor;

// `owner` is the field itself or an element around it.
export function closeEditor(owner) {
  if (editor && (editor.area === owner || owner.contains(editor.area))) editor.close();
}

function openEditor(area, title, anchor) {
  editor?.close();
  const backdrop = element("div", "mb-popup mb-quick-backdrop");
  const dialog = element("div", "mb-quick mb-editor");
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-label", title);
  const text = element("textarea", "mb-input mb-editor-text");
  text.value = area.value;
  text.placeholder = area.placeholder;
  text.readOnly = area.readOnly;
  text.spellcheck = false;
  text.setAttribute("aria-label", title);
  // Tag autocomplete follows the field: on for tags and prompts, off for sentences.
  Object.assign(text.dataset, area.dataset);
  const full = iconButton("expand", "Fill the window");
  full.setAttribute("aria-pressed", "false");
  full.addEventListener("click", () => {
    const on = dialog.toggleAttribute("data-full");
    full.setAttribute("aria-pressed", String(on));
    full.replaceChildren(glyph(on ? "shrink" : "expand"));
    text.focus();
  });
  const closeButton = iconButton("close", "Close");
  const head = element("div", "mb-quick-head");
  head.append(element("strong", "mb-quick-title mb-identity", title), full, closeButton);
  dialog.append(head, text);
  backdrop.append(dialog);

  const close = () => {
    editor = undefined;
    release(text);
    backdrop.remove();
    if (text.value === area.value) return;
    area.value = text.value;
    area.dispatchEvent(new Event("change", { bubbles: true }));
  };
  // Keys typed in the editor stay out of ComfyUI's shortcuts.
  dialog.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); close(); anchor.focus(); }
  });
  closeButton.addEventListener("click", () => { close(); anchor.focus(); });
  backdrop.addEventListener("pointerdown", (event) => {
    if (event.target === backdrop) close();
  });
  document.body.append(backdrop);
  editor = { area, close };
  text.focus();
}

// A multiline field in the look of ComfyUI's own: the label above the text and Expand, which opens the text in a large editor.
export function textField(area, label, title) {
  const expand = iconButton("expand", "Expand");
  expand.addEventListener("click", () => openEditor(area, title(), expand));
  const head = element("div", "mb-textfield-head");
  head.append(element("span", "", label), expand);
  const root = element("div", "mb-textfield");
  root.append(head, area);
  return root;
}
