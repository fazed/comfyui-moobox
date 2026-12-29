import { api } from "../../scripts/api.js";
import { tagList, tagText } from "./autocomplete.js";
import { managerAvailable } from "./bridge.js";
import { glyph } from "./icons.js";
import { TAG_SORTS, browseTags, bumpUsage, catalogReady, catalogRows, groupRows, promptTags, slotGroups, tagSearchPath, toggleTag } from "./tags.js";
import "./styles.js";

const USAGE_KEY = "moobox.tagUsage";
const USAGE_CAP = 300;
const PAGE = 96;
const MODES = [["popular", "Popular"], ["used", "Most used"]];
const NAMES = "Searching names", DESCRIBED = "Searching names and descriptions";
const HINTS = "Type to filter · Arrows Move · Alt+Up/Down Group · Enter Add/Remove · Tab Popular/Most used · Esc Close";
// One tag browser at a time, appended to the body; it closes on Escape, its close button, the backdrop or node removal.
let browser;

function element(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function readUsage() {
  try {
    return JSON.parse(localStorage.getItem(USAGE_KEY)) || {};
  } catch {
    return {};
  }
}

// Counts the tags added from the picker and the browser; "Most used" is built from them.
export function recordTag(text) {
  try {
    localStorage.setItem(USAGE_KEY, JSON.stringify(bumpUsage(readUsage(), text, USAGE_CAP)));
  } catch {
    // Usage counts are a convenience; blocked storage only loses them.
  }
}

export function closeTagBrowser(owner) {
  if (browser?.owner === owner) browser.close();
}

export function openTagBrowser(node, area, anchor) {
  browser?.close();
  let mode = "popular", shown = PAGE, hits = [], chips = [], active = 0, entries = [], timer, closed = false, ready = false;
  // With the manager's tag catalog the filter of Popular is answered by its search; `request` is the one still in flight.
  let catalog = false, source = "", hasMore = false, remote = false, request;
  // The taxonomy group or slot the list is limited to ("clothing", "clothing:headwear") and the groups of the catalog.
  let slot = "", groups = [];
  const opened = new AbortController();
  const backdrop = element("div", "mb-popup mb-quick-backdrop");
  const dialog = element("div", "mb-quick");
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-label", "Browse tags");
  dialog.tabIndex = -1;
  const heading = element("div", "mb-identity");
  heading.append(element("strong", "mb-quick-title", "Browse tags"), element("span", "mb-muted", `Add to ${node.title || "MooBox Tag Prompt"} (#${node.id})`));
  const closeButton = element("button", "mb-btn mb-icon");
  closeButton.type = "button";
  closeButton.dataset.variant = "ghost";
  closeButton.title = "Close";
  closeButton.setAttribute("aria-label", "Close");
  closeButton.append(glyph("close"));
  const head = element("div", "mb-quick-head");
  head.append(heading, closeButton);
  const tabs = element("div", "mb-tabs");
  tabs.setAttribute("role", "tablist");
  const input = element("input", "mb-input mb-search");
  input.type = "search";
  input.autocomplete = "off";
  input.placeholder = "Filter tags…";
  input.setAttribute("aria-label", "Filter tags");
  // Orders Popular by post count; Most used keeps its own order.
  const order = element("select", "mb-input");
  order.title = "Sort";
  order.setAttribute("aria-label", "Sort");
  for (const [value, text] of TAG_SORTS) {
    const option = element("option", "", text);
    option.value = value;
    order.append(option);
  }
  order.value = "relevance";
  const filter = element("div", "mb-joined");
  filter.append(input, order);
  const tools = element("div", "mb-quick-tools");
  tools.append(filter);
  const grid = element("div", "mb-tag-grid");
  const list = element("div", "mb-quick-list");
  list.append(grid);
  // The taxonomy groups of the catalog (poses, clothing, …) beside the tags; hidden until the catalog answers.
  const rail = element("nav", "mb-tag-groups");
  rail.setAttribute("aria-label", "Groups");
  rail.hidden = true;
  const body = element("div", "mb-tag-body");
  body.append(rail, list);
  const status = element("span", "mb-status");
  status.setAttribute("role", "status");
  const foot = element("div", "mb-quick-foot");
  foot.append(status, element("span", "mb-quick-hints", HINTS));
  dialog.append(head, tabs, tools, body, foot);
  backdrop.append(dialog);

  const close = () => {
    if (closed) return;
    closed = true;
    browser = undefined;
    clearTimeout(timer);
    opened.abort();
    request?.abort();
    request = undefined;
    backdrop.remove();
    anchor.setAttribute("aria-expanded", "false");
  };

  const updateStatus = () => {
    const total = mode === "popular" && !remote && !input.value.trim() ? ` of ${entries.length.toLocaleString("en")}` : "";
    status.textContent = ready ? `${hits.length.toLocaleString("en")}${total} shown · ${promptTags(area.value).length} in prompt${source && ` · ${source}`}` : "Loading tags…";
  };

  const fill = (from) => {
    const current = new Set(promptTags(area.value).map((tag) => tag.toLowerCase()));
    const added = hits.slice(from).map((hit, offset) => {
      // Inside its own slot a tag does not repeat the name of it.
      const group = hit.group && hit.slot !== slot ? hit.group : "";
      const chip = element("button", hit.summary || group ? "mb-btn mb-tag-chip mb-tag-described" : "mb-btn mb-tag-chip");
      chip.type = "button";
      chip.tabIndex = -1;
      chip.setAttribute("aria-pressed", String(current.has(hit.text.toLowerCase())));
      chip.append(element("span", "mb-quick-name", hit.text), element("span", "mb-muted", hit.count.toLocaleString("en")));
      if (hit.summary || group) {
        chip.title = [group, hit.summary].filter(Boolean).join("\n");
        const summary = element("span", "mb-tag-summary", hit.summary);
        if (group) summary.prepend(element("span", "mb-tag-group", group));
        chip.append(summary);
      }
      chip.addEventListener("mousedown", (event) => event.preventDefault());
      chip.addEventListener("click", () => { setActive(from + offset); toggle(from + offset); input.focus(); });
      return chip;
    });
    chips.push(...added);
    grid.append(...added);
  };

  const show = (rows, hint) => {
    shown = PAGE;
    active = 0;
    hits = rows;
    source = hint;
    chips = [];
    grid.replaceChildren();
    if (!hits.length && ready) {
      grid.append(element("p", "mb-muted mb-tag-empty", input.value.trim() ? "No tags match." : mode === "used" ? "Nothing here yet. Tags you add from this window or the Add a tag field show up here." : "No tag list yet. Download one under Settings, MooBox, Tag autocomplete."));
    }
    fill(0);
    setActive(0);
    list.scrollTop = 0;
    updateStatus();
  };

  const local = () => {
    remote = false;
    show(browseTags(entries, readUsage(), input.value, mode === "used", PAGE, tagText, order.value), mode === "popular" && input.value.trim() ? NAMES : "");
  };

  // An answer that is no longer the newest request is dropped; without a usable answer the local list is searched.
  const search = async (offset) => {
    const abort = request = new AbortController();
    let answer;
    try {
      const response = await api.fetchApi(tagSearchPath(input.value, PAGE, offset, order.value, slot), { signal: abort.signal });
      if (response.status === 409) {
        catalog = false;
        slot = "";
        rail.hidden = true;
      }
      else if (response.ok) answer = await response.json();
    } catch {
      // Handled below like an answer without success.
    }
    if (request !== abort) return;
    request = undefined;
    if (!answer?.success) {
      if (offset) hasMore = false;
      else local();
      return;
    }
    const rows = catalogRows(answer.items, tagText);
    hasMore = answer.hasMore && rows.length > 0;
    if (!offset) {
      remote = true;
      return show(rows, slotName() || DESCRIBED);
    }
    const from = hits.length;
    hits = hits.concat(rows);
    fill(from);
    updateStatus();
  };

  const render = () => {
    request?.abort();
    request = undefined;
    if (catalog && mode === "popular" && (slot || (order.value === "relevance" && input.value.trim()))) search(0);
    else local();
  };

  const more = () => {
    if (remote) {
      if (hasMore && !request) search(hits.length);
      return false;
    }
    const next = browseTags(entries, readUsage(), input.value, mode === "used", shown + PAGE, tagText, order.value);
    if (next.length === hits.length) return false;
    shown += PAGE;
    const from = hits.length;
    hits = next;
    fill(from);
    updateStatus();
    return true;
  };

  function setActive(index) {
    while (index >= chips.length && more());
    index = Math.max(0, Math.min(chips.length - 1, index));
    chips[active]?.classList.remove("mb-selected");
    active = index;
    chips[index]?.classList.add("mb-selected");
    chips[index]?.scrollIntoView({ block: "nearest" });
  }

  function toggle(index) {
    const hit = hits[index];
    if (!hit) return;
    const wasAdded = chips[index].getAttribute("aria-pressed") === "true";
    area.value = toggleTag(area.value, hit.text);
    // The field makes this an undo step and redraws the canvas.
    area.dispatchEvent(new Event("change", { bubbles: true }));
    if (!wasAdded) recordTag(hit.text);
    chips[index].setAttribute("aria-pressed", String(!wasAdded));
    updateStatus();
  }

  const slotName = () => {
    const group = groups.find((entry) => entry.group === slot.split(":")[0]);
    const child = group?.slots.find((entry) => entry.slot === slot);
    return child && group.slots.length > 1 ? `${group.label} · ${child.label}` : group?.label || "";
  };

  // A group is a slot prefix: its row lists the whole group and opens its slots below it. Most used has no groups.
  function fillRail() {
    let current;
    rail.replaceChildren(...groupRows(groups, slot).map(({ value, label, count, examples, open, child }) => {
      const row = element("button", child ? "mb-btn mb-tag-group-row mb-tag-slot" : "mb-btn mb-tag-group-row");
      row.type = "button";
      row.dataset.variant = "ghost";
      row.disabled = mode === "used";
      row.setAttribute("aria-current", String(value === slot));
      if (value === slot) current = row;
      if (open !== undefined) row.setAttribute("aria-expanded", String(open));
      row.append(element("span", "mb-quick-name", label));
      if (count !== undefined) row.append(element("span", "mb-muted", count.toLocaleString("en")));
      if (examples) row.title = `Such as ${examples.join(", ")}`;
      row.addEventListener("mousedown", (event) => event.preventDefault());
      row.addEventListener("click", () => { setSlot(value); input.focus(); });
      return row;
    }));
    current.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  function setSlot(value) {
    slot = value;
    fillRail();
    render();
  }

  // Alt+Up and Alt+Down in the filter walk the rows of the group list.
  function stepSlot(step) {
    if (rail.hidden || mode === "used") return;
    const values = groupRows(groups, slot).map((row) => row.value);
    setSlot(values[Math.max(0, Math.min(values.length - 1, values.indexOf(slot) + step))]);
  }

  const setMode = (name) => {
    mode = name;
    for (const choice of tabs.children) choice.setAttribute("aria-selected", String(choice.dataset.mode === name));
    order.disabled = name === "used";
    fillRail();
    render();
  };
  for (const [name, text] of MODES) {
    const choice = element("button", "mb-btn", text);
    choice.type = "button";
    choice.dataset.variant = "ghost";
    choice.dataset.mode = name;
    choice.setAttribute("role", "tab");
    choice.addEventListener("click", () => { setMode(name); input.focus(); });
    tabs.append(choice);
  }

  const columns = () => getComputedStyle(grid).gridTemplateColumns.split(" ").length;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(render, 120);
  });
  input.addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: columns(), ArrowUp: -columns() }[event.key];
    if (step && event.altKey) stepSlot(Math.sign(step));
    else if (step) setActive(active + step);
    else if (event.key === "Enter") toggle(active);
    else if (event.key === "Tab") setMode(mode === "popular" ? "used" : "popular");
    else return;
    event.preventDefault();
  });
  order.addEventListener("change", () => { render(); input.focus(); });
  list.addEventListener("scroll", () => {
    if (list.scrollTop + list.clientHeight > list.scrollHeight - 200) more();
  });
  // Keys typed in the dialog stay out of ComfyUI's shortcuts.
  dialog.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); close(); anchor.focus(); }
  });
  closeButton.addEventListener("click", () => { close(); anchor.focus(); });
  backdrop.addEventListener("pointerdown", (event) => {
    if (event.target === backdrop) close();
  });
  document.body.append(backdrop);
  anchor.setAttribute("aria-expanded", "true");
  browser = { owner: area, close };
  setMode("popular");
  input.focus();
  tagList().then((all) => {
    if (closed) return;
    entries = all;
    ready = true;
    render();
  });
  const fillGroups = async () => {
    const response = await api.fetchApi("/lm/tags/slots?category=general", { signal: opened.signal });
    if (!response.ok || closed) return;
    groups = slotGroups((await response.json()).slots);
    rail.hidden = false;
    fillRail();
  };
  managerAvailable().then(async (found) => {
    if (!found || closed) return;
    const response = await api.fetchApi("/lm/tag-catalog/status", { signal: opened.signal });
    catalog = response.ok && catalogReady(await response.json());
    if (!catalog || closed) return;
    if (input.value.trim()) render();
    await fillGroups();
  }).catch(() => {
    // Without the catalog status the filter keeps searching the local list.
  });
}
