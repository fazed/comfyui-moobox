export function splitWords(text, groups = false) {
  const result = [];
  let current = "", depth = 0, escaped = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (escaped) { current += char; escaped = false; }
    else if (char === "\\") { current += char; escaped = true; }
    else if (char === "(") { depth++; current += char; }
    else if (char === ")") { depth = Math.max(0, depth - 1); current += char; }
    else if (char === "," && depth === 0 && (!groups || text.slice(i, i + 2) === ",,")) {
      if (current.trim()) result.push(current.trim());
      current = "";
      while (text[i + 1] === ",") i++;
    } else current += char;
  }
  if (current.trim()) result.push(current.trim());
  return result;
}

// The value a widget is given as JSON text; undefined when it is no JSON.
export function readJson(value) {
  try {
    return typeof value === "string" ? JSON.parse(value) : value;
  } catch {
    return undefined;
  }
}

const numberOr = (value, fallback) => (value === null || value === "" || !Number.isFinite(Number(value)) ? fallback : Number(value));
const isOn = (value) => value === undefined || Boolean(value);

// Saved word choices with what may be left out filled in as filter_groups in logic.py reads it: a group is on, and so is a word that is not named.
function readGroups(selection) {
  if (!Array.isArray(selection?.groups)) return [];
  return selection.groups.filter((group) => typeof group?.text === "string").map((group) => {
    const saved = Array.isArray(group.items) ? [...group.items] : [];
    const items = splitWords(group.text).map((text) => {
      const index = saved.findIndex((item) => item?.text === text);
      const item = index < 0 ? {} : saved.splice(index, 1)[0];
      return { ...item, text, active: isOn(item.active), ...(item.strength === undefined ? {} : { strength: numberOr(item.strength, 1) }) };
    });
    return { ...group, active: isOn(group.active), strength: numberOr(group.strength, 1), items };
  });
}

// The LoRA list of a widget. A workflow in API format can leave out everything but the name; the defaults are those of load_loras in nodes.py.
export function readEntries(value) {
  const entries = readJson(value);
  if (!Array.isArray(entries)) return [];
  return entries.filter((entry) => typeof entry?.name === "string").map((entry) => {
    const strength = numberOr(entry.strength, 1);
    return {
      ...entry, strength, clipStrength: numberOr(entry.clipStrength, strength), active: isOn(entry.active),
      ...(entry.words === undefined ? {} : { words: Array.isArray(entry.words) ? entry.words.filter((word) => typeof word === "string") : [] }),
      ...(entry.selection === undefined ? {} : { selection: { groups: readGroups(entry.selection) } }),
    };
  });
}

// The value of Trigger Words, completed in the same way.
export function readSelection(value) {
  const state = readJson(value);
  return { ...(typeof state === "object" && !Array.isArray(state) ? state : {}), source: typeof state?.source === "string" ? state.source : "", groups: readGroups(state) };
}

export function addLora(entries, entry) {
  return entries.some((saved) => saved.name === entry.name) ? entries : [...entries, entry];
}

const NUMBER = String.raw`[-+]?(?:\d+(?:\.\d*)?|\.\d+)`;
const LORA_TAG = new RegExp(`<lora:([^>]+?)(?::(${NUMBER}))?(?::(${NUMBER}))?>`, "gi");
const loraPath = (name) => name.replaceAll("\\", "/").replace(/\.(safetensors|ckpt|pt|bin)$/i, "");

// MooBox sends file names without extension, with folders only when the name alone is ambiguous.
export function sameLora(name, sent) {
  const path = loraPath(name), wanted = loraPath(sent);
  return path === wanted || path.endsWith(`/${wanted}`);
}

// A sent name with its extension is the exact name of one file in ComfyUI's list (an agent sends it); it never stands for a file in another folder.
export const isLoraFile = (name) => loraPath(name) !== name.replaceAll("\\", "/");

const asSaved = (name) => name;

// `fileOf` gives ComfyUI's file for a saved name (`file` in animafit.js), so a LoRA saved with the folder of another system is recognised.
// A LoRA is never listed twice: one already in the node is updated in place. New ones go after the kept entries in code order,
// before them for prepend; replace keeps only the sent ones. Any other mode acts as append.
export function mergeLoraCode(entries, code, mode, fileOf = asSaved) {
  const result = mode === "replace" ? [] : [...entries], kept = result.length;
  for (const [, sent, model, clip] of code.matchAll(LORA_TAG)) {
    const strength = model === undefined ? 1 : Number(model);
    const clipStrength = clip === undefined ? strength : Number(clip);
    const patch = { strength, clipStrength, linked: strength === clipStrength, active: true };
    const same = isLoraFile(sent) ? (name) => loraPath(name) === loraPath(sent) : (name) => sameLora(name, sent);
    const isSent = (entry) => same(entry.name) || same(fileOf(entry.name));
    const index = result.findIndex(isSent);
    if (index >= 0) result[index] = { ...result[index], ...patch };
    else result.push({ name: sent, words: [], ...entries.find(isSent), ...patch });
  }
  return mode === "prepend" ? [...result.slice(kept), ...result.slice(0, kept)] : result;
}

export function activeLoraNames(entries) {
  return entries.filter((entry) => entry.active !== false).map((entry) => entry.name);
}

export function loraLabel(name) {
  const parts = name.replaceAll("\\", "/").split("/");
  return { title: parts.pop().replace(/\.(safetensors|ckpt|pt|bin)$/i, ""), folder: parts.join(" / ") };
}

// MooBox's relative paths use forward slashes; ComfyUI names may use the system separator.
export function loraIndex(entries, name, fileOf = asSaved) {
  const wanted = loraPath(name);
  return entries.findIndex((entry) => loraPath(entry.name) === wanted || loraPath(fileOf(entry.name)) === wanted);
}

// Picking a LoRA that is already in the list switches it on and keeps its saved strengths.
export function pickLora(entries, entry, fileOf = asSaved) {
  const index = loraIndex(entries, entry.name, fileOf);
  return index < 0 ? [...entries, entry] : entries.map((saved, i) => (i === index ? { ...saved, active: true } : saved));
}

// MooBox's search and folder index list LoRAs as { relative_path, model_name }.
export function libraryRows(items) {
  return (items || []).filter((item) => item?.relative_path).map((item) => ({ type: "lora", path: item.relative_path, title: item.model_name || loraLabel(item.relative_path).title }));
}

// The folder index nests { count, folders, items } per folder; a folder that is gone yields null.
export function folderRows(root, folder) {
  let node = root;
  for (const part of folder.split("/").filter(Boolean)) node = node?.folders?.[part];
  if (!node) return null;
  return [
    ...Object.entries(node.folders || {}).map(([name, child]) => ({ type: "folder", name, path: folder ? `${folder}/${name}` : name, count: child.count || 0 })),
    ...libraryRows(node.items),
  ];
}

// The manager's content settings on Civitai levels (1 PG, 2 PG-13, 4 R, 8 X, 16 XXX): show_only_sfw hides a model
// from R up, blur_mature_content blurs a preview from R up. Without the settings or a level nothing changes.
export const MATURE_LEVEL = 4;

export function nsfwPolicy(settings) {
  return { hide: settings?.show_only_sfw === true, blur: settings?.blur_mature_content === true };
}

export const hidden = (policy, level) => policy.hide && Number(level) >= MATURE_LEVEL;
export const blurred = (policy, level) => policy.blur && Number(level) >= MATURE_LEVEL;

export const pathKey = (path) => path.replaceAll("\\", "/").toLowerCase();

// MooBox's relative paths and folder index items carry the model level (nsfw) and the preview level.
export function nsfwLevels(items) {
  return new Map((items || []).filter((item) => item?.relative_path).map((item) => [pathKey(item.relative_path), { nsfw: item.nsfw, preview: item.preview_nsfw_level }]));
}

export function levelOf(levels, path) {
  return levels.get(pathKey(path)) ?? {};
}

// Whether the preview of a saved LoRA is blurred. A name the library does not have, such as one with the folder of another system, follows the files with its file name.
export function loraBlurred(policy, levels, name) {
  if (!policy.blur) return false;
  const exact = levels.get(pathKey(name));
  if (exact) return blurred(policy, exact.preview);
  const file = (path) => pathKey(loraPath(path)).split("/").pop();
  const wanted = file(name);
  return [...levels].some(([path, level]) => blurred(policy, level.preview) && file(path) === wanted);
}

export function indexItems(node) {
  return [...(node?.items || []), ...Object.values(node?.folders || {}).flatMap(indexItems)];
}

// The folder index with only the items keep accepts; folders left empty disappear and counts follow.
export function filterIndex(node, keep) {
  const folders = {};
  let count = 0;
  for (const [name, child] of Object.entries(node.folders || {})) {
    const kept = filterIndex(child, keep);
    if (kept.count) { folders[name] = kept; count += kept.count; }
  }
  const items = (node.items || []).filter(keep);
  return { count: count + items.length, items, folders };
}

export const sfwIndex = (node) => filterIndex(node, (item) => !hidden({ hide: true }, item.nsfw));

// Every word must be in the title or the path, whatever the slashes or case.
export function searchRows(rows, query) {
  const words = pathKey(query).split(/\s+/).filter(Boolean);
  return rows.filter((row) => {
    const text = pathKey(`${row.title} ${row.path}`);
    return words.every((word) => text.includes(word));
  });
}

export function parentFolder(path) {
  return path.split("/").slice(0, -1).join("/");
}

export function pickerRows(rows, entries, fileOf = asSaved) {
  return rows.map((row) => {
    if (row.type !== "lora") return row;
    const saved = entries[loraIndex(entries, row.path, fileOf)];
    return { ...row, badge: !saved ? "" : saved.active === false ? "Off" : "Added" };
  });
}

export function rememberRecent(recent, row, limit = 20) {
  return [{ type: "lora", path: row.path, title: row.title }, ...recent.filter((item) => item.path !== row.path)].slice(0, limit);
}

// Counts like MooBox's Filters badge: base models, tags, auto tags, licenses, model types and a folder scope.
export function filterCount(snapshot) {
  const filters = snapshot?.filters || {};
  const keys = (value) => (value && typeof value === "object" ? Object.keys(value).length : 0);
  const baseModels = Array.isArray(filters.baseModel) ? filters.baseModel.filter((name) => name && name !== "__EMPTY_WILDCARD_RESULT__").length : 0;
  const scope = (snapshot?.activeFolder && snapshot.activeFolder !== "null") || snapshot?.recursiveSearch === false ? 1 : 0;
  return baseModels + keys(filters.tags) + keys(filters.autoTags) + keys(filters.license) + keys(filters.modelTypes) + scope;
}

export function filterLabel(count) {
  return count ? `Filters · ${count}` : "Filters";
}

// Recipe lists already carry each LoRA's file name, strength and library state.
export function recipeRows(items) {
  return (items || []).filter((item) => item?.id !== undefined).map((item) => ({
    type: "recipe",
    id: String(item.id),
    title: item.title || item.name || item.file_name || "Untitled recipe",
    preview: item.file_url || "",
    level: item.preview_nsfw_level,
    baseModel: item.base_model || "",
    loras: (item.loras || []).filter((lora) => lora && !lora.exclude && (lora.file_name || lora.name)).map((lora) => {
      const strength = Number(lora.strength ?? lora.weight);
      return {
        name: lora.file_name || lora.name,
        title: lora.modelName || lora.model_name || lora.file_name || lora.name,
        strength: Number.isFinite(strength) ? strength : 1,
        status: lora.isDeleted ? "deleted" : lora.inLibrary === false ? lora.possiblePath ? "same name only" : "missing" : "ready",
      };
    }),
  }));
}

export function recipeMeta(recipe) {
  return [`${recipe.loras.length} LoRA${recipe.loras.length === 1 ? "" : "s"}`, recipe.baseModel].filter(Boolean).join(" · ");
}

// Only LoRAs in the library can be added; their names still have to be matched to ComfyUI's files.
export function recipeEntries(recipe) {
  return recipe.loras.filter((lora) => lora.status === "ready")
    .map(({ name, strength }) => ({ name, strength, clipStrength: strength, linked: true, active: true, words: [] }));
}

const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: "\"", "#39": "'", nbsp: " " };

// Descriptions come from Civitai as HTML; the info popover only shows their text.
export function plainText(html) {
  return html.replace(/<br\s*\/?>|<\/(p|div|li|h\d)>/gi, "\n").replace(/<[^>]*>/g, "")
    .replace(/&(amp|lt|gt|quot|#39|nbsp);/g, (_, name) => ENTITIES[name]).replace(/\n{3,}/g, "\n\n").trim();
}

// Escapes, `code`, links and images (label only), **bold**, __bold__, *italic* and _italic_ (word boundaries only).
const INLINE = /\\([\\*_])|(?<!`)`([^`\n]+)`(?!`)|!?\[([^\]]*)\]\([^)]*\)|\*\*(?=\S)((?:\\.|[^\\])+?)(?<=\S)\*\*|(?<!\w)__(?=\S)((?:\\.|[^\\])+?)(?<=\S)__(?!\w)|\*(?=\S)((?:\\.|[^\\])+?)(?<=\S)\*|(?<!\w)_(?=\S)((?:\\.|[^\\])+?)(?<=\S)_(?!\w)/g;
const TABLE_SEPARATOR = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

function addRun(runs, text, style) {
  const last = runs.at(-1);
  if (last?.text !== undefined && !last.code && !style.code && !!last.bold === !!style.bold && !!last.italic === !!style.italic) last.text += text;
  else runs.push({ text, ...style });
}

function inlineRuns(text, style = {}) {
  const runs = [];
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const [all, escaped, code, label, boldStar, boldUnder, italicStar, italicUnder] = match;
    if (match.index > last) addRun(runs, text.slice(last, match.index), style);
    if (escaped !== undefined) addRun(runs, escaped, style);
    else if (code !== undefined) runs.push({ text: code, ...style, code: true });
    else if (label !== undefined) addRun(runs, label, style);
    else if (boldStar !== undefined || boldUnder !== undefined) runs.push(...inlineRuns(boldStar ?? boldUnder, { ...style, bold: true }));
    else runs.push(...inlineRuns(italicStar ?? italicUnder, { ...style, italic: true }));
    last = match.index + all.length;
  }
  if (last < text.length) addRun(runs, text.slice(last), style);
  return runs;
}

const cells = (line) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
const alignOf = (cell) => (cell.startsWith(":") && cell.endsWith(":") ? "center" : cell.endsWith(":") ? "right" : cell.startsWith(":") ? "left" : null);

// Blocks for the description: headings (# to ###), paragraphs, bullet lists and pipe tables. Everything else stays text.
export function markdownBlocks(text) {
  const blocks = [];
  const lines = text.split(/\r?\n/);
  let paragraph = null;
  let list = null;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const next = lines[i + 1] ?? "";
    const heading = /^(#{1,3}) +(\S.*)$/.exec(line);
    const item = /^\s*[-*+] +(\S.*)$/.exec(line);
    if (!line.trim()) {
      paragraph = list = null;
    } else if (heading) {
      blocks.push({ type: "heading", level: heading[1].length, runs: inlineRuns(heading[2]) });
      paragraph = list = null;
    } else if (line.includes("|") && next.includes("|") && TABLE_SEPARATOR.test(next)) {
      const table = { type: "table", align: cells(next).map(alignOf), head: cells(line).map((cell) => inlineRuns(cell)), rows: [] };
      for (i += 2; i < lines.length && lines[i].includes("|"); i++) table.rows.push(cells(lines[i]).map((cell) => inlineRuns(cell)));
      blocks.push(table);
      i--;
      paragraph = list = null;
    } else if (item) {
      if (!list) blocks.push((list = { type: "list", items: [] }));
      list.items.push(inlineRuns(item[1]));
      paragraph = null;
    } else {
      list = null;
      if (!paragraph) blocks.push((paragraph = { type: "paragraph", runs: [] }));
      else addRun(paragraph.runs, "\n", {});
      for (const { text, ...style } of inlineRuns(line.trim())) addRun(paragraph.runs, text, style);
    }
  }
  return blocks;
}

function usageTips(value) {
  if (typeof value !== "string") return value || {};
  try {
    return JSON.parse(value) || {};
  } catch {
    return {};
  }
}

const tipNumber = (value) => { const number = Number.parseFloat(value); return Number.isFinite(number) ? number : undefined; };

// The strengths a LoRA starts with in a loader, from the usage tips of MooBox LM: 1 without a recommended strength, and the CLIP strength equal to the
// strength without a recommended one. At a recommended strength of 0 the CLIP strength has no proportion to it and is equal too (clipStrengthFor in ui/).
export function startStrengths(tips) {
  const { strength: model, clip_strength, clipStrength: other } = usageTips(tips);
  const strength = tipNumber(model) ?? 1;
  const clipStrength = (strength === 0 ? undefined : tipNumber(clip_strength ?? other)) ?? strength;
  return { strength, clipStrength, linked: strength === clipStrength };
}

// The CLIP strength to show beside the model strength, rounded for its narrow slot; empty when they are the same.
export const clipText = (entry) => (Number(entry.clipStrength) === Number(entry.strength) ? "" : String(Number(Number(entry.clipStrength).toFixed(3))));

export function loraDetails(metadata, name) {
  const tips = usageTips(metadata.usage_tips);
  const parts = [];
  if (tips.strength_min !== undefined || tips.strength_max !== undefined) parts.push(`Range ${tips.strength_min ?? "…"}–${tips.strength_max ?? "…"}`);
  else if (tips.strength_range) parts.push(`Range ${tips.strength_range}`);
  const clip = tips.clip_strength ?? tips.clipStrength;
  if (clip !== undefined) parts.push(`CLIP ${clip}`);
  if (tips.clip_skip !== undefined) parts.push(`CLIP skip ${tips.clip_skip}`);
  const strength = Number.parseFloat(tips.strength);
  return {
    title: metadata.model_name || loraLabel(name).title,
    preview: metadata.preview_url || "",
    level: metadata.preview_nsfw_level,
    baseModel: metadata.base_model || "Base model unknown",
    words: triggerGroups(metadata.civitai?.trainedWords || []),
    strength: Number.isFinite(strength) ? strength : undefined,
    tips: parts.join(" · "),
    description: plainText(metadata.description || metadata.modelDescription || ""),
  };
}

export function blockGroups(blocks) {
  const groups = new Map();
  for (const block of blocks) {
    if (!groups.has(block.group)) groups.set(block.group, []);
    groups.get(block.group).push(block.id);
  }
  return [...groups].map(([group, ids]) => ({ group, ids }));
}

export function infoTabs(blocks) {
  return ["Overview", "Description", ...(blocks.length ? ["Blocks"] : []), "Notes"];
}

const groupKey =(text) => text.replace(/^[\s,]+|[\s,]+$/g, "");

// Each trained-words entry is one prompt group; commas at its edges are not part of it.
export function triggerGroups(words) {
  return words.map(groupKey).filter(Boolean);
}

export function allWords(groups) {
  return groups.join(", ");
}

export function reconcileWords(state, source, defaultActive = false) {
  const groups = structuredClone(state.groups || []).map((group) => ({ ...group, present: false }));
  const queues = new Map();
  groups.forEach((group) => {
    const key = groupKey(group.text);
    if (!queues.has(key)) queues.set(key, []);
    queues.get(key).push(group);
  });
  const visible = [];
  for (const text of splitWords(source, true)) {
    let group = queues.get(groupKey(text))?.shift();
    if (!group) {
      group = { text, active: defaultActive, strength: 1, items: splitWords(text).map((word) => ({ text: word, active: true })) };
      groups.push(group);
    }
    group.text = text;
    group.present = true;
    visible.push(group);
  }
  const keys = new Set(visible.map((group) => groupKey(group.text)));
  return { ...state, source, groups: [...visible, ...groups.filter((group) => !group.present && !keys.has(groupKey(group.text)))] };
}

export function activeWords(entries, mode = 0) {
  if (mode !== 0 && mode !== 3) return "";
  return entries.filter((entry) => entry.active !== false).flatMap((entry) => entry.words || []).join(",, ");
}

// LoRA Loader + Triggers keeps the choices per LoRA next to its words; groups without a saved choice start as default_active says.
export function loraSelection(entry, defaultActive = false) {
  const words = (entry.words || []).map((word) => word.trim()).filter(Boolean);
  return { groups: reconcileWords(entry.selection || {}, [...new Set(words)].join(",, "), defaultActive).groups };
}

// Older versions let the user add own words to a LoRA (groups marked `custom`); they stay until removed.
export function removeWords(entry, text) {
  const kept = (item) => groupKey(item) !== groupKey(text);
  return { ...entry, words: (entry.words || []).filter(kept), selection: { groups: (entry.selection?.groups || []).filter((group) => kept(group.text)) } };
}

// Written like Python's "%g" so the node shows the text it will output.
const weighted = (text, strength = 1) => (Number(strength) === 1 ? text : `(${text}:${Number(Number(strength).toPrecision(6))})`);

// The text and counts LoRA Loader + Triggers outputs for its entries, as filter_words in logic.py builds them.
export function triggerOutput(entries, defaultActive = false) {
  const active = entries.filter((entry) => entry.active !== false);
  const parts = [];
  let words = 0;
  for (const entry of active) {
    const groups = loraSelection(entry, defaultActive).groups.filter((group) => group.present && group.active).map((group) => {
      const items = group.items.filter((item) => item.active !== false);
      words += items.length;
      return items.length ? weighted(items.map((item) => weighted(item.text, item.strength)).join(", "), group.strength) : "";
    });
    parts.push(groups.filter(Boolean).join(", "));
  }
  return { text: parts.filter(Boolean).join(", "), loras: active.length, words };
}
