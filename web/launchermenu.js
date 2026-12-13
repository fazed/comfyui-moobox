// The ways the MooBox LM top bar button can open the manager, and the options menu next to that button. No ComfyUI imports.

// The values of the setting "The MooBox LM button opens"; the first one is the default.
export const BUTTON_MODES = ["Overlay", "Sidebar", "New tab"];

// A value that is not one of the modes (the setting was not read yet, or comes from another version) means the default.
export const buttonMode = (value) => (BUTTON_MODES.includes(value) ? value : BUTTON_MODES[0]);

// The values of the setting "When the overlay or sidebar panel opens again"; the first one is the default.
export const REOPEN_MODES = ["Continue where I left off", "Start on the home page"];

const WIDTH = 240;
const MARGIN = 8;
const GAP = 4;
// Where the menu goes without a button to hang it on: below the top bar, at the right edge.
const BELOW_BAR = 48;

// The menu hangs below its anchor, right edges aligned, and stays inside the window.
export function menuPosition(rect, viewportWidth) {
  const right = rect ? rect.right : viewportWidth - MARGIN;
  return {
    left: Math.max(MARGIN, Math.min(right - WIDTH, viewportWidth - WIDTH - MARGIN)),
    top: rect ? rect.bottom + GAP : BELOW_BAR,
  };
}

// One menu at a time, appended to the body. It closes on a choice, Escape, Tab, a press outside it and a second toggle;
// the document listener exists only while the menu is open.
let menu = null;

export const menuOpen = () => menu !== null;

export function closeMenu() {
  menu?.close();
}

// Opens the menu at the anchor (an element, or nothing when ComfyUI did not say which button was pressed), or closes the
// one that is open there. entries: [{ label, note, run }]. Returns whether the menu is open now.
export function toggleMenu(anchor, entries) {
  if (menu) {
    const same = menu.anchor === anchor;
    menu.close();
    if (same) return false;
  }
  const box = document.createElement("div");
  box.className = "mb-popup mb-menu mb-launcher-menu";
  box.setAttribute("role", "menu");
  box.setAttribute("aria-label", "Open MooBox LM");
  const title = document.createElement("div");
  title.className = "mb-menu-title";
  title.textContent = "Open MooBox LM";
  const items = entries.map((entry) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "mb-menu-item";
    item.setAttribute("role", "menuitem");
    const label = document.createElement("span");
    label.textContent = entry.label;
    item.append(label);
    if (entry.note) {
      const note = document.createElement("span");
      note.className = "mb-menu-note";
      note.textContent = entry.note;
      item.append(note);
    }
    item.addEventListener("click", () => {
      close();
      entry.run();
    });
    return item;
  });
  box.append(title, ...items);

  const onKey = (event) => {
    // Keys typed in the menu stay out of ComfyUI's shortcuts.
    event.stopPropagation();
    if (event.key === "Escape") {
      event.preventDefault();
      close();
      anchor?.focus?.();
      return;
    }
    if (event.key === "Tab") {
      close();
      return;
    }
    const current = items.indexOf(document.activeElement);
    const next = { ArrowDown: current + 1, ArrowUp: current - 1, Home: 0, End: items.length - 1 }[event.key];
    if (next === undefined || !items.length) return;
    event.preventDefault();
    items[(next + items.length) % items.length].focus();
  };
  // A press on the anchor is left to its own click, which toggles the menu.
  const onPress = (event) => {
    if (!box.contains(event.target) && !anchor?.contains?.(event.target)) close();
  };
  const instance = { anchor, close };
  function close() {
    if (menu !== instance) return;
    menu = null;
    document.removeEventListener("pointerdown", onPress, true);
    box.remove();
  }
  const { left, top } = menuPosition(anchor?.getBoundingClientRect?.(), window.innerWidth);
  box.style.left = `${left}px`;
  box.style.top = `${top}px`;
  box.addEventListener("keydown", onKey);
  menu = instance;
  document.body.append(box);
  document.addEventListener("pointerdown", onPress, true);
  items[0]?.focus();
  return true;
}
