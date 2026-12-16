// MooBox LM inside ComfyUI: the web app (lm-ui/) in an iframe, as a sidebar panel and as an overlay. No ComfyUI imports.
//
// There is one frame. The overlay shows it while it is open, otherwise the sidebar panel does, and it goes from one to
// the other with moveBefore, which keeps the app in it running. When both are closed the frame is removed or, with keep,
// parked off screen in a holder on the body, so the next opening finds the app as it was left. The app pauses its
// refreshing while its frame is off screen (ui/src/utils/embed.ts). A browser without moveBefore cannot move a frame
// without reloading it: there every opening makes a new frame, and the app itself opens its last page again. A link to
// one page of the app (overlayAt, panelAt) replaces the frame, on show or parked, by a new one at that page.
import { glyph } from "./icons.js";

const TITLE = "MooBox LM";

// moduleUrl is import.meta.url of a script in this folder, which ComfyUI serves two levels below its root; the relative
// path keeps a reverse-proxy prefix. ?embed=1 switches the app to embed mode and fresh=1 makes it start on its first
// page instead of the last one.
export const embedUrl = (moduleUrl, fresh) => new URL(`../../lm-ui/?embed=1${fresh ? "&fresh=1" : ""}`, moduleUrl).href;

// The address of a link to MooBox LM (an lm-ui/ page or open-manager.html) as a frame shows it.
export function embedLink(href) {
  const url = new URL(href);
  url.searchParams.set("embed", "1");
  return url.href;
}

let frame = null;
// The holder of a parked frame; it exists only while it holds one.
let park = null;
// The address the next showing gives a new frame, from a link to one page of the app.
let page = null;

// Puts the frame in host. A frame that is on show elsewhere moves there, a parked one only with keep; otherwise, and
// when host is not part of the page, where nothing can move to, host gets a new frame.
function showFrame(host, url, keep) {
  if (!page && frame?.isConnected && host.isConnected && host.moveBefore && (keep || !park)) {
    host.moveBefore(frame, null);
    frame.style.width = frame.style.height = "";
  } else {
    frame?.remove();
    frame = document.createElement("iframe");
    frame.className = "mb-embed-frame";
    frame.title = TITLE;
    frame.src = page ?? url;
    host.append(frame);
  }
  page = null;
  park?.remove();
  park = null;
}

// Takes the frame out of host. A parked frame keeps the size it had, so the app does not lay itself out again and
// keeps its scroll position.
function hideFrame(host, keep) {
  if (frame?.parentNode !== host) return;
  if (keep && frame.isConnected && host.moveBefore) {
    const { width, height } = frame.getBoundingClientRect();
    frame.style.width = `${width}px`;
    frame.style.height = `${height}px`;
    park = document.createElement("div");
    park.className = "mb-embed-park";
    park.inert = true;
    document.body.append(park);
    park.moveBefore(frame, null);
  } else {
    frame.remove();
    frame = null;
  }
}

// The sidebar panel. ComfyUI may render a panel that is already there again; it is then kept as it is. ComfyUI hands the
// container over just before it puts it in the page, so the frame follows once that has happened. Returns what closes
// the panel.
let panel = null;

// Shows the frame at link in the open panel and returns true, or keeps link for the panel that opens next and returns
// false. An open overlay closes first, so the panel is what shows the page.
export function panelAt(link, url, keep) {
  closeOverlay();
  page = link;
  if (!panel?.root.isConnected) return false;
  showFrame(panel.root, url, keep);
  return true;
}

export function mountPanel(el, url, keep) {
  if (panel?.el === el && panel.root.parentNode === el) return panel.remove;
  const root = document.createElement("div");
  root.className = "mb-embed-panel";
  const remove = () => {
    if (panel?.root !== root) return;
    panel = null;
    hideFrame(root, keep);
    root.remove();
  };
  panel = { el, root, remove };
  el.replaceChildren(root);
  const show = () => {
    if (panel?.root === root && !overlay) showFrame(root, url, keep);
  };
  if (root.isConnected) show();
  else queueMicrotask(show);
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
// The frame goes back to the sidebar panel when that is open behind the overlay.
export function toggleOverlay(url, keep, onClose) {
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
  dialog.append(header);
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
  const instance = { close, show: () => showFrame(dialog, url, keep) };
  function close() {
    if (overlay !== instance) return;
    overlay = null;
    dialog.removeEventListener("keydown", onKey);
    backdrop.removeEventListener("pointerdown", onPress);
    closeButton.removeEventListener("click", close);
    if (panel) showFrame(panel.root, url, keep);
    else hideFrame(dialog, keep);
    backdrop.remove();
    if (opener?.isConnected !== false) opener?.focus?.();
    onClose?.();
  }
  dialog.addEventListener("keydown", onKey);
  backdrop.addEventListener("pointerdown", onPress);
  closeButton.addEventListener("click", close);
  overlay = instance;
  document.body.append(backdrop);
  showFrame(dialog, url, keep);
  closeButton.focus();
  return true;
}

// Shows the overlay with a new frame at link: an open overlay stays and only gets the new frame. Returns whether the
// overlay opened now, like toggleOverlay.
export function overlayAt(link, url, keep, onClose) {
  page = link;
  if (!overlay) return toggleOverlay(url, keep, onClose);
  overlay.show();
  return false;
}
