import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { ROLES, lastPictures, suggestedOutfit } from "./addcharacterstate.js";
import { managerFound } from "./bridge.js";
import { coverThumb } from "./character.js";
import { characterRows } from "./characterstate.js";
import { glyph } from "./icons.js";
import { choiceRow } from "./librarywidget.js";
import { thumbnail } from "./loaders.js";
import { outputKey, viewPath } from "./previewstate.js";
import { searchRows } from "./state.js";
import { button, element, keepTab, readContent } from "./widgets.js";
import "./styles.js";

const ROUTE = "/lm/characters";
const GONE = "The picture is gone, probably because ComfyUI restarted. Run the workflow again.";
// One dialog at a time, appended to the body; it closes on Escape, its close button, the backdrop, a picture that was added or node removal.
let closeOpen;

// Errors with a status hold words for the user; any other one means that no answer came.
const refused = (status, text) => Object.assign(new Error(text), { status });

async function ask(path, options) {
  const response = await api.fetchApi(path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw refused(response.status, body.error || `Request failed (${response.status})`);
  return body;
}

async function readPicture(file, signal) {
  const response = await api.fetchApi(viewPath(file), { signal });
  if (!response.ok) throw refused(response.status, response.status === 404 ? GONE : `ComfyUI could not give the picture (${response.status}).`);
  return response.blob();
}

// The revision is read just before the upload; a change made elsewhere in between is read once more.
async function upload(id, { role, outfit, name, blob }, signal, again = true) {
  const route = `${ROUTE}/${encodeURIComponent(id)}`;
  const { character } = await ask(route, { signal });
  const body = new FormData();
  body.append("revision", String(character.revision));
  body.append("role", role);
  body.append("outfit", outfit);
  body.append("files", blob, name);
  try {
    return await ask(`${route}/images`, { method: "POST", headers: { "X-LM-Client": "moobox-canvas" }, body, signal });
  } catch (error) {
    if (error.status !== 409 || !again) throw error;
    return upload(id, { role, outfit, name, blob }, signal, false);
  }
}

function choices(label, options) {
  const select = element("select", "mb-input");
  const fill = (items) => select.replaceChildren(...items.map(([value, text]) => Object.assign(element("option", "", text), { value })));
  fill(options);
  const field = element("label", "mb-field mb-add-field");
  field.append(element("span", "mb-label", label), select);
  return { select, field, fill };
}

function openDialog(node, pictures, shown) {
  closeOpen?.();
  let picture = shown, rows = [], visible = [], selected = null, character = null, ownOutfit = false, busy = false, frame = 0, reading;
  const opened = new AbortController();
  const { signal } = opened;
  const backdrop = element("div", "mb-popup mb-quick-backdrop");
  const dialog = element("div", "mb-quick mb-add-character");
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-label", "Add to character");
  dialog.tabIndex = -1;

  const close = () => {
    if (signal.aborted) return;
    closeOpen = undefined;
    opened.abort();
    reading?.abort();
    cancelAnimationFrame(frame);
    if (node.onRemoved === removed) node.onRemoved = before;
    backdrop.remove();
  };
  // The menu the dialog was opened from is gone, so the focus returns to the canvas.
  const leave = () => { close(); app.canvas.canvas.focus({ preventScroll: true }); };
  const before = node.onRemoved;
  const removed = function () {
    close();
    return before?.apply(this, arguments);
  };
  node.onRemoved = removed;

  const heading = element("div", "mb-identity");
  heading.append(element("strong", "mb-quick-title", "Add to character"), element("span", "mb-muted", `From ${node.title || "the node"} (#${node.id})`));
  const closeButton = button("", "Close", leave, "ghost");
  closeButton.classList.add("mb-icon");
  closeButton.append(glyph("close"));
  const head = element("div", "mb-quick-head");
  head.append(heading, closeButton);
  const input = element("input", "mb-input mb-search");
  input.type = "search";
  input.autocomplete = "off";
  input.placeholder = "Filter characters…";
  input.setAttribute("aria-label", "Filter characters");
  const tools = element("div", "mb-quick-tools");
  tools.append(input);
  const list = element("div", "mb-quick-list");
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", "Characters");
  // The arrow keys of the filter field drive the rows, which stay out of the Tab order.
  list.tabIndex = -1;
  const empty = element("div", "mb-empty", "Loading…");
  list.append(empty);

  const large = thumbnail("");
  large.classList.add("mb-add-picture");
  large.alt = "The picture to add";
  const pick = element("div", "mb-muted", "Pick the picture to add.");
  const thumbs = element("div", "mb-images-grid mb-add-pictures");
  const thumbButtons = pictures.length < 2 ? [] : pictures.map((file, index) => {
    const choice = button("", `Picture ${index + 1}`, () => { picture = index; say(""); update(); });
    choice.className = "mb-images-thumb";
    const image = element("img");
    image.alt = "";
    image.loading = "lazy";
    image.src = api.apiURL(viewPath(file, true));
    choice.append(image);
    return choice;
  });
  thumbs.append(...thumbButtons);
  const role = choices("Role", ROLES);
  role.select.value = "other";
  const outfit = choices("Outfit", []);
  const addButton = button("Add", "Add the picture to the character", () => add());
  const side = element("aside", "mb-quick-preview");
  side.append(large, pick, ...(thumbButtons.length ? [thumbs] : []), role.field, outfit.field, addButton);
  const body = element("div", "mb-quick-body");
  body.append(list, side);
  const status = element("span", "mb-status");
  status.setAttribute("role", "status");
  const foot = element("div", "mb-quick-foot");
  foot.append(status, element("span", "mb-quick-hints", "Type to filter · Up/Down Choose · Esc Close"));
  dialog.append(head, tools, body, foot);
  backdrop.append(dialog);

  function say(text, state = "") {
    status.textContent = text;
    status.dataset.state = state;
  }

  const showOutfits = () => {
    outfit.fill([["", "No outfit"], ...(character?.outfits ?? []).map(({ id, name }) => [id, name])]);
    outfit.select.value = character ? suggestedOutfit(character, role.select.value) : "";
  };

  let source;
  function update() {
    const file = pictures[picture];
    large.hidden = !file;
    pick.hidden = Boolean(file);
    if (file && file !== source) large.src = api.apiURL(viewPath(file, true));
    source = file;
    thumbButtons.forEach((choice, index) => choice.setAttribute("aria-pressed", String(index === picture)));
    rows.forEach((row) => row.choice.setAttribute("aria-selected", String(row === selected)));
    outfit.select.disabled = !character?.outfits.length;
    addButton.disabled = !file || !character;
    // A disabled button would drop the focus out of the dialog, and Escape with it.
    addButton.setAttribute("aria-disabled", String(busy));
  }

  const select = async (row) => {
    if (row === selected && character) return;
    reading?.abort();
    const current = (reading = new AbortController());
    selected = row;
    character = null;
    ownOutfit = false;
    say("");
    showOutfits();
    update();
    try {
      const answer = await ask(`${ROUTE}/${encodeURIComponent(row.id)}`, { signal: current.signal });
      if (current.signal.aborted) return;
      character = answer.character;
      showOutfits();
      update();
    } catch (error) {
      if (!current.signal.aborted) say(error.status ? error.message : "MooBox LM did not answer. Choose the character again.", "error");
    }
  };

  const filter = () => {
    visible = searchRows(rows, input.value);
    for (const row of rows) row.choice.hidden = !visible.includes(row);
    empty.hidden = visible.length > 0;
    if (rows.length) empty.textContent = "No characters match.";
  };

  async function add() {
    if (busy) return;
    busy = true;
    say("Adding…");
    update();
    const file = pictures[picture];
    const wanted = { role: role.select.value, outfit: outfit.select.value, name: file.filename };
    const { id } = character;
    let problem;
    try {
      const answer = await upload(id, { ...wanted, blob: await readPicture(file, signal) }, signal);
      if (signal.aborted) return;
      if (!answer.errors.length) {
        leave();
        app.extensionManager?.toast?.add({ severity: "success", summary: `Added to ${answer.character.name}.`, life: 3000 });
        return;
      }
      problem = answer.errors.join(" ");
    } catch (error) {
      if (signal.aborted) return;
      problem = error.status ? error.message : "No answer came. Check that ComfyUI is running and try again.";
    }
    busy = false;
    say(problem, "error");
    update();
  }

  role.select.addEventListener("change", () => {
    if (character && !ownOutfit) outfit.select.value = suggestedOutfit(character, role.select.value);
  });
  outfit.select.addEventListener("change", () => { ownOutfit = true; });
  input.addEventListener("input", filter);
  input.addEventListener("keydown", (event) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const at = visible.indexOf(selected);
    const row = visible[at < 0 ? 0 : Math.max(0, Math.min(visible.length - 1, at + step))];
    if (!row) return;
    select(row);
    row.choice.scrollIntoView({ block: "nearest" });
  });
  // Keys typed in the dialog stay out of ComfyUI's shortcuts.
  dialog.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Escape") { event.preventDefault(); leave(); }
    else keepTab(dialog, event);
  });
  // The context menu gives the focus back to the page when it is gone, which is after the dialog opened. Waiting for the
  // next frame keeps this from fighting with a menu that still holds the focus.
  dialog.addEventListener("focusout", (event) => {
    if (!event.relatedTarget || dialog.contains(event.relatedTarget)) return;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => { if (!dialog.contains(document.activeElement)) event.target.focus({ preventScroll: true }); });
  });
  backdrop.addEventListener("pointerdown", (event) => {
    if (event.target === backdrop) leave();
  });
  closeOpen = close;
  showOutfits();
  update();
  document.body.append(backdrop);
  input.focus();

  // The blur setting of the covers is read before the first one is drawn.
  Promise.all([ask(ROUTE, { signal }), readContent("characters", true)]).then(([{ characters }]) => {
    if (signal.aborted) return;
    rows = characterRows(characters).map((row) => {
      const entry = { ...row, title: row.name, path: "" };
      entry.choice = choiceRow(row, `Choose ${row.name}`, false, coverThumb(row), () => select(entry));
      entry.choice.tabIndex = -1;
      return entry;
    });
    list.append(...rows.map((row) => row.choice));
    empty.textContent = "No characters yet. Make one in MooBox LM.";
    filter();
  }, () => {
    if (!signal.aborted) empty.textContent = "The characters of MooBox LM are unavailable.";
  });
}

app.registerExtension({
  name: "MooBox.AddToCharacter",
  // Bridge registers first, so this entry comes right after its "Mark as".
  getNodeMenuItems(node) {
    const { pictures, shown } = managerFound() ? lastPictures(node, app.nodeOutputs[outputKey(node)]) : { pictures: [] };
    return pictures.length ? [{ content: "Add to character…", callback: () => openDialog(node, pictures, shown) }] : [];
  },
});
