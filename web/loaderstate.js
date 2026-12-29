// Pure logic of the model loaders (Load Checkpoint, Load Diffusion Model, Load Combined), tested without ComfyUI.
import { loraLabel } from "./state.js";

const slashes = (path) => String(path).replaceAll("\\", "/");

// The options of a combo input in a node definition: ["COMBO", {options}] (V3) or [[...options], {...}] (legacy).
export function comboOptions(nodeDef, name) {
  const spec = nodeDef?.input?.required?.[name] ?? nodeDef?.input?.optional?.[name];
  if (Array.isArray(spec?.[0])) return spec[0];
  return spec?.[0] === "COMBO" && Array.isArray(spec[1]?.options) ? spec[1].options : undefined;
}

// Every word of the query must occur in the name; folders count, either slash matches.
export function matchNames(names, query) {
  const words = slashes(query).toLowerCase().split(/\s+/).filter(Boolean);
  return names.filter((name) => {
    const lower = slashes(name).toLowerCase();
    return words.every((word) => lower.includes(word));
  });
}

// The manager lists a model by its folder below the model root; ComfyUI's combo names the same path with the system separator.
export function comboName(item, names) {
  const wanted = [item.folder, slashes(item.file_path).split("/").pop()].filter(Boolean).join("/").toLowerCase();
  return names.find((name) => slashes(name).toLowerCase() === wanted);
}

// Manager list items as picker rows; models the loader cannot load (not in its combo) are left out.
export function modelRows(items, names) {
  return (items || []).flatMap((item) => {
    const name = item?.file_path ? comboName(item, names) : undefined;
    if (!name) return [];
    return [{ type: "model", path: name, title: item.model_name || loraLabel(name).title, folder: slashes(item.folder || ""),
      preview: item.preview_url || "", level: item.preview_nsfw_level, baseModel: item.base_model || "", filePath: item.file_path }];
  });
}

// One folder level: its subfolders (with the number of models below them) and then its own models.
export function folderView(rows, folder) {
  const prefix = folder ? `${folder}/` : "";
  const folders = new Map();
  const files = [];
  for (const row of rows) {
    if (row.folder === folder) files.push(row);
    else if (row.folder.startsWith(prefix)) {
      const name = row.folder.slice(prefix.length).split("/")[0];
      folders.set(name, (folders.get(name) || 0) + 1);
    }
  }
  const sorted = [...folders].sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }));
  return [...sorted.map(([name, count]) => ({ type: "folder", name, path: prefix + name, count })), ...files];
}

export function rememberModel(recent, row, limit = 20) {
  return [row, ...recent.filter((item) => item.path !== row.path)].slice(0, limit);
}

// Recent picks that the loader can still load, refreshed from the current library rows.
export function recentRows(recent, rows) {
  return recent.map((item) => rows.find((row) => row.path === item.path)).filter(Boolean);
}

// Load Combined lists the checkpoints after its diffusion models under this prefix (CHECKPOINT_ENTRY in loaders.py).
export const CHECKPOINT_ENTRY = "checkpoints:";

// The model folder and file name a list value points to.
export function modelEntry(value, folder) {
  return folder === "diffusion_models" && value.startsWith(CHECKPOINT_ENTRY) ? { folder: "checkpoints", name: value.slice(CHECKPOINT_ENTRY.length) } : { folder, name: value };
}

// The title and folder line of a list value; an entry of another folder names that folder first.
export function entryLabel(value, folder) {
  const entry = modelEntry(value, folder);
  const { title, folder: sub } = loraLabel(entry.name);
  return { ...entry, title, where: entry.folder === folder ? sub || folder : [entry.folder, sub].filter(Boolean).join(" / ") };
}

// The folder line of a saved checkpoint that Load Checkpoint no longer lists because its header lacks a part.
export function missingReason(parts) {
  if (!parts || (parts.text_encoder && parts.vae)) return undefined;
  const lacking = !parts.text_encoder && !parts.vae ? "No text encoder or VAE" : parts.vae ? "No text encoder" : "No VAE";
  return `${lacking}: use the native Load Checkpoint`;
}

// The library file path of one combo name, for its page in MooBox LM.
export function libraryFile(items, name) {
  return (items || []).find((item) => item?.file_path && comboName(item, [name]))?.file_path;
}

// The base models the library knows, by list value. `items` are the manager's models of the folder `of`; Load Combined lists two folders.
export function baseModels(items, values, folder, of) {
  const names = new Map(values.map((value) => [modelEntry(value, folder), value]).filter(([entry]) => entry.folder === of).map(([entry, value]) => [entry.name, value]));
  return Object.fromEntries(modelRows(items, [...names.keys()]).map((row) => [names.get(row.path), row.baseModel]));
}

// What the lists say about a model: the size of an Anima model and the base model, empty when it is not known.
export function modelKind(name, sizes, base) {
  const size = Object.hasOwn(sizes, name) ? { text: sizes[name] ?? "Anima ?", title: sizes[name] ? `Anima ${sizes[name]}` : "Anima, unknown size" } : undefined;
  return { size, base: base && base.toLowerCase() !== "unknown" ? base : "" };
}

// The same for a text encoder or VAE, from its entry in /moobox-model/kinds: its kind and, in the place of the base model, its precision.
export function fileKind(known) {
  return { size: known?.kind ? { text: known.kind, title: known.kind } : undefined, base: known?.precision ?? "" };
}

// The name in a list that a saved name stands for, by the rule of resolve_model_name in logic.py: its folder can be one of another system. The name itself without a single match.
export function listedName(name, names) {
  if (names.includes(name)) return name;
  for (const key of [slashes, (path) => slashes(path).split("/").pop()]) {
    for (const fold of [String, (path) => path.toLowerCase()]) {
      const found = names.filter((item) => fold(key(item)) === fold(key(name)));
      if (found.length) return found.length === 1 ? found[0] : name;
    }
  }
  return name;
}

// The size label of an Anima model and its tooltip, from the answers of /moobox-model/family and, once it is there, /moobox-model/components; nothing for another model.
export function sizeBadge(family, parts) {
  if (!family?.anima) return undefined;
  const connector = !family.connector ? "No Qwen3.5 4B connector in this file."
    : family.connector === "v2" ? "Has a Qwen3.5 4B connector. Load Combined (MooBox) can use it with a Qwen3.5 4B encoder."
    : family.connector === "unsupported" ? "Has a Qwen3.5 4B connector that this ComfyUI version cannot run." : "Has a connector MooBox cannot use.";
  return { text: family.size ?? "Anima ?", title: [
    family.size ? `Anima ${family.size}, ${family.blocks} blocks` : `Anima, ${family.blocks} blocks, unknown size`,
    ...(parts ? [`Text encoder: ${parts.text_encoder.label}`, `VAE: ${parts.vae.label}`] : []),
    connector,
  ].join("\n") };
}

const COMPONENT_FILES = {
  qwen3_06b: "a text encoder (Qwen3 0.6B)",
  qwen35_4b: "a text encoder (Qwen3.5 4B)",
  qwen35_08b: "a text encoder (Qwen3.5 0.8B)",
  wan21_vae: "a VAE (Qwen Image or Wan 2.1)",
};

// The note about one field: a file that is known not to fit, or one whose header says nothing. A name the server does not list is the field's to report.
function partNotes({ wanted, files }, value, field, words) {
  const names = Object.keys(files).filter((name) => files[name] === wanted);
  const kind = files[value];
  if (kind === wanted) return [];
  if (kind === null) return [{ text: `Cannot check this ${words.one}.`, tone: "muted" }];
  const notes = [];
  if (kind) notes.push({ text: words.misfit(kind), tone: "warn", ...(names.length && { action: { field, names } }) });
  if (!names.length) notes.push({ text: words.none, tone: "warn" });
  return notes;
}

// The note about a connector MooBox can use. The server uses it only with a Qwen3.5 4B file in the field and Qwen3 0.6B as text encoder.
function connectorNote(parts, encoder, qwen35) {
  if (qwen35 === undefined) return { text: "Load this model with Load Combined (MooBox) to use its Qwen3.5 4B connector.", tone: "accent" };
  const { wanted, files } = parts?.connector_encoder ?? { files: {} };
  const names = Object.keys(files).filter((name) => files[name] === wanted);
  const action = names.length ? { action: { field: "qwen35_name", names } } : {};
  if (qwen35 === "none") {
    if (parts && !names.length) return { text: "This model has a Qwen3.5 4B connector, but there is no Qwen3.5 4B encoder in models/text_encoders. It runs on Qwen3 0.6B.", tone: "accent" };
    return { text: "This model has a Qwen3.5 4B connector. Choose a Qwen3.5 encoder to use it; now it runs on Qwen3 0.6B.", tone: "accent", ...action };
  }
  if (parts && qwen35 !== null && files[qwen35] !== wanted) return { text: "This is not the Qwen3.5 4B encoder the connector needs.", tone: "warn", ...action };
  if (parts && encoder !== null && parts.text_encoder.files[encoder] !== parts.text_encoder.wanted) {
    return { text: "The Qwen3.5 4B connector is off: it needs Qwen3 0.6B as text encoder.", tone: "warn" };
  }
  return { text: "Qwen3.5 4B connector on. Encode the prompt with Prompt Encode (MooBox).", tone: "accent" };
}

// What to say under the fields of a loader. `parts` is undefined until the server answered. A field value is undefined for a loader without that field and
// null when it comes through a link.
export function modelNotes(family, parts, encoder, vae, qwen35) {
  if (!family) return [];
  if (!family.anima) return COMPONENT_FILES[family.kind] ? [{ text: `This file is ${COMPONENT_FILES[family.kind]}, not a diffusion model.`, tone: "bad" }] : [];
  if (parts) {
    const listed = (part, name) => name && listedName(name, Object.keys(part.files));
    encoder = listed(parts.text_encoder, encoder);
    vae = listed(parts.vae, vae);
    qwen35 = listed(parts.connector_encoder, qwen35);
  }
  const notes = [];
  if (family.connector === "v2") notes.push(connectorNote(parts, encoder, qwen35));
  else if (family.connector === "unsupported") notes.push({ text: "This ComfyUI version cannot run the Qwen3.5 4B connector of this model. It runs on Qwen3 0.6B.", tone: "accent" });
  else if (family.connector) notes.push({ text: "This file has a connector MooBox cannot use. It runs on Qwen3 0.6B.", tone: "accent" });
  if (parts && encoder != null) {
    const { label } = parts.text_encoder;
    notes.push(...partNotes(parts.text_encoder, encoder, "clip_name", { one: "text encoder", none: `No ${label} text encoder found in models/text_encoders.`,
      misfit: (kind) => (kind.startsWith("qwen35") ? `This Qwen3.5 encoder does not work here. Anima needs ${label} in this field.` : `This text encoder does not fit Anima. Anima needs ${label}.`) }));
  }
  if (parts && vae != null) {
    const { label } = parts.vae;
    notes.push(...partNotes(parts.vae, vae, "vae_name", { one: "VAE", none: `No ${label} found in models/vae.`, misfit: () => `This VAE does not fit Anima. Anima needs the ${label}.` }));
  }
  return notes;
}
