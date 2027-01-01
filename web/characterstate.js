// Pure logic of the Character widget. The saved value holds the whole character without image data, so the node and the outfit choice work without
// MooBox LM. A workflow gets shared: the notes and own tags of a character never go into it.
import { libraryStatus, snapshotOf } from "./stackstate.js";
import { blurred } from "./state.js";

const TEXTS = ["face", "body", "description", "negative"];
// What the proportions and a nude base give to a prompt. MooBox LM makes these words; the copy holds them, so a later version with other words changes no saved workflow.
const WORDS = ["build_tags", "build_text", "base_tags", "base_text"];
const text = (value) => (typeof value === "string" ? value : "");
const level = (value) => (Number.isInteger(value) ? value : 0);
const withId = (items) => (Array.isArray(items) ? items.filter((item) => item && typeof item.id === "string") : []);
const outfitsOf = (items) => withId(items).map((outfit) => ({ id: outfit.id, name: text(outfit.name), tags: text(outfit.tags), description: text(outfit.description) }));
const imagesOf = (items) => withId(items).map((image) => ({ id: image.id, role: text(image.role), outfit: text(image.outfit), nsfw_level: level(image.nsfw_level) }));
const textsOf = (source) => Object.fromEntries(TEXTS.map((key) => [key, text(source[key])]));
const wordsOf = (source) => Object.fromEntries(WORDS.map((key) => [key, text(source?.[key])]));
// An id that names no outfit counts as no outfit.
const knownOutfit = (outfits, id) => (outfits.some((outfit) => outfit.id === id) ? id : "");

export function readCharacter(value) {
  let state;
  try {
    state = typeof value === "string" ? JSON.parse(value) : value;
  } catch { /* the empty character below */ }
  if (!state || typeof state !== "object" || Array.isArray(state)) state = {};
  const outfits = outfitsOf(state.outfits);
  return {
    id: text(state.id),
    name: text(state.name),
    revision: level(state.revision),
    outfit: knownOutfit(outfits, state.outfit),
    cover: state.cover && typeof state.cover.id === "string" ? { id: state.cover.id, nsfw_level: level(state.cover.nsfw_level) } : null,
    ...textsOf(state),
    ...wordsOf(state),
    outfits,
    loras: Array.isArray(state.loras) ? state.loras.filter((entry) => entry && typeof entry.name === "string") : [],
    images: imagesOf(state.images),
  };
}

export const outfitOf = (state) => state.outfits.find((outfit) => outfit.id === state.outfit);

// The snapshot of a character from GET /lm/characters/{id}. The character that is in the node already keeps its outfit choice, "no outfit" included;
// another one starts at its default outfit, and so does one whose chosen outfit was removed, which `note` tells.
export function takeCharacter(character, state) {
  const outfits = outfitsOf(character.outfits);
  const images = imagesOf(character.images);
  const cover = images.find((image) => image.id === character.cover);
  const same = character.id === state.id;
  const keep = same && (!state.outfit || knownOutfit(outfits, state.outfit) !== "");
  const outfit = keep ? state.outfit : knownOutfit(outfits, character.default_outfit);
  const { id, name, revision, loras } = snapshotOf({ ...character, entries: character.loras });
  const snapshot = { id, name, revision, outfit, cover: cover ? { id: cover.id, nsfw_level: cover.nsfw_level } : null, ...textsOf(character), ...wordsOf(character.words), outfits, loras, images };
  return { snapshot, note: same && !keep
    ? `The outfit ${outfitOf(state).name} is gone; ${outfit ? `the default outfit ${outfitOf(snapshot).name}` : "no outfit"} is chosen now.` : "" };
}

export const characterStatus = (snapshot, character) => libraryStatus(snapshot, character && { ...character, entries: character.loras });

// The tags the node gives for its choice, by part; parts without tags are left out. Without an outfit the base shows, which has words only when it is nude.
export function tagParts(state) {
  const outfit = outfitOf(state);
  return [["Face", state.face], ["Body", state.body], ["Build", state.build_tags], outfit ? ["Outfit", outfit.tags] : ["Base", state.base_tags]]
    .map(([label, tags]) => ({ label, tags: (tags ?? "").replace(/[,\s]+$/, "") })).filter(({ tags }) => tags);
}

// The texts the node sends into prompts for its choice.
export function promptTexts(state) {
  const outfit = outfitOf(state);
  return [state.face, state.body, state.build_tags, outfit ? outfit.tags : state.base_tags, state.description, state.build_text, outfit ? outfit.description : state.base_text, state.negative].filter(Boolean);
}

// The name of the choice without an outfit, which says so when the base of the character is nude.
export const bareLabel = (state) => (state.base_tags ? "No outfit (nude)" : "No outfit");

const counted = (count, one) => `${count} ${count === 1 ? one : `${one}s`}`;

// The rows of the Choose list: pinned characters first, otherwise in the order of the library.
export function characterRows(characters) {
  return [...(characters || [])].sort((a, b) => Number(b.pinned === true) - Number(a.pinned === true)).map((character) => ({
    id: character.id,
    name: character.name,
    cover: character.cover,
    detail: `${counted(character.outfits, "outfit")}, ${counted(character.loras, "LoRA")}${character.missing ? `, ${character.missing} missing` : ""}`,
  }));
}

export const coverPath = (id, cover) => (id && cover ? `/lm/characters/${encodeURIComponent(id)}/images/${encodeURIComponent(cover.id)}?thumb=1` : "");

// As on the Characters page, show_only_sfw blurs a mature cover too: a character is not hidden for it.
export const coverBlurred = (policy, cover) => blurred({ blur: policy.blur || policy.hide }, cover?.nsfw_level);
