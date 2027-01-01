import { readJson } from "./state.js";

export const MAX_SEEDS = 16;
const MODES = ["fixed", "increment", "decrement", "randomize"];
const MAX_RANDOM = 2 ** 50;

export const randomSeed = () => Math.floor(Math.random() * MAX_RANDOM);

// Only -1 means "random each time"; other negative values are not seeds.
export const validSeed = (value) => Number.isSafeInteger(value) && value >= -1;

// The rows of the widget. The saved workflow holds objects, the API format plain numbers. What is no seed becomes -1, so the seeds after it keep their output.
// Seeds of other programs go up to 2^64; above 2^53 JavaScript rounds them, as it does in every seed field of ComfyUI.
export function readSeeds(value) {
  const rows = readJson(value);
  const isSeed = (seed) => Number.isInteger(seed) && seed >= -1 && seed < 2 ** 64;
  const seeds = (Array.isArray(rows) ? rows : []).slice(0, MAX_SEEDS).map((row) => {
    const entry = typeof row === "object" && row ? row : { seed: row };
    return {
      ...entry, seed: isSeed(entry.seed) ? entry.seed : -1, last: isSeed(entry.last) ? entry.last : null,
      ...(entry.mode === undefined || MODES.includes(entry.mode) ? {} : { mode: "fixed" }),
    };
  });
  return seeds.length ? seeds : [{ seed: -1, last: null }];
}

// The seed after the stepper's - or + button; returns the seed itself when the step cannot change it.
// -1 stays random on minus and becomes 0 on plus, and no seed goes below 0.
export function stepSeed(seed, step) {
  const next = Math.max(0, seed + step);
  return (seed === -1 && step < 0) || !validSeed(next) ? seed : next;
}

export function afterRun({ seed, mode }, used) {
  if (seed === -1) return -1;
  if (mode === "increment") return used + 1;
  if (mode === "decrement") return Math.max(0, used - 1);
  if (mode === "randomize") return randomSeed();
  return seed;
}

// The serialized node for a prompt id such as "12" or "12:34" (node 34 inside the subgraph of node 12).
export function savedNode(workflow, id) {
  const parts = String(id).split(":");
  let nodes = workflow?.nodes;
  for (const part of parts.slice(0, -1)) {
    const holder = nodes?.find((node) => String(node.id) === part);
    nodes = workflow.definitions?.subgraphs?.find((subgraph) => subgraph.id === holder?.type)?.nodes;
  }
  return nodes?.find((node) => String(node.id) === parts.at(-1));
}
