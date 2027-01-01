import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { bareLabel, characterRows, characterStatus, coverBlurred, coverPath, readCharacter, tagParts, takeCharacter } from "./characterstate.js";
import { followLibrary, libraryWidget } from "./librarywidget.js";
import { showBlank, thumbnail } from "./loaders.js";
import { content, element, readContent } from "./widgets.js";
import "./styles.js";

const NODE = "MooBoxCharacter";
const WIDGET = "character_data";

const coverUrl = (id, cover) => { const path = coverPath(id, cover); return path && api.apiURL(path); };
const mature = (cover) => coverBlurred(content("characters").policy, cover);

// The cover of a character in a list, by its row {id, cover}.
export const coverThumb = (row) => thumbnail(coverUrl(row.id, row.cover), mature(row.cover));

// A change of the outfit is one undo step and needs no manager.
function outfitField(state, save) {
  const select = element("select", "mb-input");
  select.dataset.focus = "Outfit";
  select.append(...[{ id: "", name: bareLabel(state) }, ...state.outfits].map(({ id, name }) => Object.assign(element("option", "", name), { value: id })));
  select.value = state.outfit;
  select.addEventListener("change", () => save({ ...state, outfit: select.value }));
  const field = element("label", "mb-field mb-character-outfit");
  field.append(element("span", "mb-label", "Outfit"), select);
  return field;
}

function tagLines(state) {
  const parts = tagParts(state);
  if (!parts.length) return [];
  const box = element("div", "mb-character-tags");
  box.append(...parts.map(({ label, tags }) => {
    const line = element("div", "mb-muted mb-character-line");
    line.title = `${label}: ${tags}`;
    line.append(element("span", "mb-label", label), element("span", "", tags));
    return line;
  }));
  return [box];
}

function characterWidget(node, name) {
  // One image element for the life of the widget, so a render does not load the cover again. It waits for the blur setting.
  const cover = thumbnail("");
  cover.classList.add("mb-character-cover");
  let shown = "", ready = false;
  return libraryWidget(node, name, {
    noun: "character", page: "characters", key: "character", className: "mb-character", empty: "This character has no LoRAs.",
    read: readCharacter, take: takeCharacter, status: characterStatus, rows: characterRows,
    prepare: (fresh) => readContent("characters", fresh).then(() => { ready = true; }),
    lead(state, manager) {
      const url = manager && ready ? coverUrl(state.id, state.cover) : "";
      cover.classList.toggle("mb-mature", mature(state.cover));
      if (url !== shown) {
        shown = url;
        if (url) cover.src = url;
        else showBlank(cover);
      }
      return cover;
    },
    controls: (state, save) => (state.outfits.length ? [outfitField(state, save)] : []),
    intro: tagLines,
    thumb: coverThumb,
  });
}

app.registerExtension({
  name: "MooBox.Character",
  getCustomWidgets() {
    return { MOOBOX_CHARACTER_DATA: characterWidget };
  },
  beforeRegisterNodeDef(type, data) {
    if (data.name !== NODE) return;
    const created = type.prototype.onNodeCreated;
    type.prototype.onNodeCreated = function () {
      created?.apply(this, arguments);
      this.setSize([Math.max(this.size[0], 360), Math.max(this.size[1], 420)]);
    };
    followLibrary(type, WIDGET);
  },
});
