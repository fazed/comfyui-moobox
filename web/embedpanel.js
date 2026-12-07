// MooBox LM inside ComfyUI: the web app (lm-ui/) in an iframe, as a sidebar panel and as an overlay. No ComfyUI imports.
//
// The frame is made when a panel opens and removed when it closes. The app pauses its own refreshing only while the
// whole browser tab is hidden, so a frame that is merely hidden would keep working in the background. The app itself
// remembers its last page (ui/src/utils/embed.ts), so a panel opens where it was closed.
import { glyph } from "./icons.js";

const TITLE = "MooBox LM";

export const BUTTON_MODES = ["Overlay", "New tab"];

// Anything but an explicit "New tab" opens the overlay, also while the setting was not read yet.
export const opensOverlay = (mode) => mode !== "New tab";

// moduleUrl is import.meta.url of a script in this folder, which ComfyUI serves two levels below its root; the relative
// path keeps a reverse-proxy prefix. ?embed=1 switches the app to embed mode.
export const embedUrl = (moduleUrl) => new URL("../../lm-ui/?embed=1", moduleUrl).href;

function frame(url) {
  const el = document.createElement("iframe");
  el.className = "mb-embed-frame";
  el.title = TITLE;
  el.src = url;
  return el;
}

const panels = new WeakMap();

// The sidebar panel. ComfyUI may render a panel that is already there again; the frame is then kept, so the app does not
// reload. Returns what removes the frame.
export function mountPanel(el, url) {
  const mounted = panels.get(el);
  if (mounted && mounted.root.parentNode === el) return mounted.remove;
  const root = document.createElement("div");
  root.className = "mb-embed-panel";
  root.append(frame(url));
  const remove = () => {
    if (panels.get(el)?.root !== root) return;
    panels.delete(el);
    root.remove();
  };
  panels.set(el, { root, remove });
  el.replaceChildren(root);
  return remove;
}

// One overlay at a time, appended to the body. It closes on its close button, a press on the backdrop, Escape while the
// focus is on the overlay itself (keys typed inside the frame belong to the app) and a second toggle.
let overlay = null;

export const overlayOpen = () => overlay !== null;

export function closeOverlay() {
  overlay?.close();
}

// Opens the overlay, or closes the one that is open. Returns whether it is open now; onClose runs once when it closes.
export function toggleOverlay(url, onClose) {
  if (overlay) {
    overlay.close();
    return false;
  }
  const opener = document.activeElement;
  const backdrop = document.createElement("div");
  backdrop.className = "mb-popup mb-embed-backdrop";
  const dialog = document.createElement("div");
  dialog.className = "mb-embed-dialog";
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-label", TITLE);
  dialog.tabIndex = -1;
  const header = document.createElement("div");
  header.className = "mb-embed-header";
  const logo = document.createElement("i");
  logo.className = "mb-logo";
  logo.setAttribute("aria-hidden", "true");
  const title = document.createElement("span");
  title.className = "mb-embed-title";
  title.textContent = TITLE;
  const closeButton = document.createElement("button");
  closeButton.type = "button";
  closeButton.className = "mb-btn";
  closeButton.dataset.variant = "ghost";
  closeButton.title = `Close ${TITLE}`;
  closeButton.setAttribute("aria-label", closeButton.title);
  closeButton.append(glyph("close"));
  header.append(logo, title, closeButton);
  dialog.append(header, frame(url));
  backdrop.append(dialog);

  const onKey = (event) => {
    if (event.key !== "Escape") return;
    event.preventDefault();
    event.stopPropagation();
    close();
  };
  const onPress = (event) => {
    if (event.target === backdrop) close();
  };
  const instance = { close };
  function close() {
    if (overlay !== instance) return;
    overlay = null;
    dialog.removeEventListener("keydown", onKey);
    backdrop.removeEventListener("pointerdown", onPress);
    closeButton.removeEventListener("click", close);
    backdrop.remove();
    if (opener?.isConnected !== false) opener?.focus?.();
    onClose?.();
  }
  dialog.addEventListener("keydown", onKey);
  backdrop.addEventListener("pointerdown", onPress);
  closeButton.addEventListener("click", close);
  overlay = instance;
  document.body.append(backdrop);
  closeButton.focus();
  return true;
}
