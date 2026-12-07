// Pure logic of the Load LoRA Stack widget. The saved value is a snapshot {id, name, revision, loras}; its entries use the
// keys of the LoRA Loader's list (name, strength, clipStrength, active, and `selection` when trigger words were chosen in
// MooBox LM), so the node loads them the same way.
export const EMPTY_STACK = { id: "", name: "", revision: 0, loras: [] };

export function readStack(value) {
  let state;
  try {
    state = typeof value === "string" ? JSON.parse(value) : value;
  } catch {
    return { ...EMPTY_STACK };
  }
  if (!state || typeof state !== "object" || Array.isArray(state)) return { ...EMPTY_STACK };
  return {
    id: typeof state.id === "string" ? state.id : "",
    name: typeof state.name === "string" ? state.name : "",
    revision: Number.isInteger(state.revision) ? state.revision : 0,
    loras: Array.isArray(state.loras) ? state.loras.filter((entry) => entry && typeof entry.name === "string") : [],
  };
}

// The snapshot of a stack from GET /lm/stacks/{id}. A LoRA the library found keeps ComfyUI's current name of the file.
export function snapshotOf(stack) {
  return {
    id: stack.id,
    name: stack.name,
    revision: stack.revision,
    loras: stack.entries.map((entry) => ({ name: entry.current_name || entry.name, strength: entry.strength, clipStrength: entry.clip_strength, active: entry.active !== false,
      ...(entry.selection ? { selection: entry.selection } : {}) })),
  };
}

// Trigger words an entry's selection switches off: a switched-off group counts all its words. Without a selection all words are on.
export function wordsOff(entry) {
  return (entry.selection?.groups || []).reduce((count, group) => count + (group.active === false ? Math.max(group.items?.length || 0, 1) : (group.items || []).filter((item) => item.active === false).length), 0);
}

const key = (name) => String(name).replaceAll("\\", "/").toLowerCase();

// What the library says about a snapshot: changed since it was taken, gone, and which of its LoRAs have no file.
export function libraryStatus(snapshot, stack) {
  if (!stack) return { gone: true, changed: false, missing: new Set() };
  return { gone: false, changed: stack.revision !== snapshot.revision, missing: new Set(stack.entries.filter((entry) => entry.missing).map((entry) => key(entry.name))) };
}

export const isMissing = (status, entry) => status.missing.has(key(entry.name));

export function strengthText(entry) {
  const strength = Number(entry.strength ?? 1);
  const clip = Number(entry.clipStrength ?? strength);
  return clip === strength ? `${strength}` : `${strength} / ${clip}`;
}

export function stackRows(stacks) {
  return (stacks || []).map((stack) => ({
    id: stack.id,
    name: stack.name,
    missing: stack.missing || 0,
    detail: `${stack.count} ${stack.count === 1 ? "LoRA" : "LoRAs"}${stack.missing ? `, ${stack.missing} missing` : ""}`,
  }));
}

// How Quick Pick applies a Preset Stack to a loader; the values are the modes of mergeLoraCode in state.js.
export const STACK_MODES = [
  { mode: "append", label: "Append", help: "New LoRAs go after the list." },
  { mode: "prepend", label: "Prepend", help: "New LoRAs go before the list." },
  { mode: "replace", label: "Overwrite", help: "Only the LoRAs of this stack stay." },
];

const SKIP_REASONS = { inactive: "off", missing: "missing" };

// The `skipped` list of GET /lm/stacks/{id}/syntax as one short sentence; empty when nothing was skipped.
export function skippedNote(skipped) {
  if (!skipped?.length) return "";
  const names = skipped.map((item) => `${String(item.name).replaceAll("\\", "/").split("/").pop().replace(/\.(safetensors|ckpt|pt|bin)$/i, "")} (${SKIP_REASONS[item.reason] ?? item.reason})`);
  return `Skipped ${skipped.length} ${skipped.length === 1 ? "LoRA" : "LoRAs"}: ${names.join(", ")}.`;
}
