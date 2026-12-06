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

export function searchRows(rows, query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return rows.filter((row) => {
    const text = `${row.title} ${slashes(row.path)}`.toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

export function rememberModel(recent, row, limit = 20) {
  return [row, ...recent.filter((item) => item.path !== row.path)].slice(0, limit);
}

// Recent picks that the loader can still load, refreshed from the current library rows.
export function recentRows(recent, rows) {
  return recent.map((item) => rows.find((row) => row.path === item.path)).filter(Boolean);
}
