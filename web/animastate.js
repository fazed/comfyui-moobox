// Pure logic of the Anima size labels: which model a node is connected to and what a label says. The server decides how a LoRA fits (logic.py).
const SIZES = { 28: "2B", 40: "2.9B", 52: "3.8B" };

export const modelSize = (blocks) => SIZES[blocks] ?? `${blocks} blocks`;

// The label of one LoRA from its entry of /moobox-lora/fit and the blocks of the model it was asked for; nothing for a LoRA that is not Anima.
export function fitLabel(fit, blocks) {
  if (!fit?.size) return undefined;
  const size = fit.exact === false ? `${fit.size}?` : fit.size;
  const guess = fit.exact === false ? " The size is a guess, because this LoRA uses only a few blocks." : "";
  const model = modelSize(blocks);
  const label = (text, tone, title) => ({ text, tone, title: title + guess });
  if (fit.fit === "same") return label(size, "muted", `Made for Anima ${fit.size}, the size of the connected model.`);
  if (fit.fit === "remap") return label(`${size} → ${model}`, "accent", `Made for Anima ${fit.size}; renumbered for the connected Anima ${model} model when it loads.`);
  if (fit.fit === "partial") return label(`${size} → ${model} · ${fit.applied}/${fit.used}`, "warn",
    `Made for Anima ${fit.size}. ${fit.used - fit.applied} of its ${fit.used} blocks have no place in the connected Anima ${model} model and are left out.`);
  if (fit.fit === "mismatch") return label(`${size} ≠ ${model}`, "bad", `Made for Anima ${fit.size}, but ${SIZES[blocks]
    ? "auto_remap is off" : "this model has a size MooBox cannot renumber for"}: it is applied to the wrong blocks of the connected Anima ${model} model.`);
  return label(size, "muted", `Made for Anima ${fit.size}.`);
}

const RANK = { same: 0, remap: 1, partial: 2 };

// The order of /moobox-lora/search with model_blocks, for names from another search.
export function orderByFit(names, fits) {
  const rank = (name) => RANK[fits[name]?.fit] ?? 3;
  return [...names].sort((a, b) => rank(a) - rank(b));
}

const MUTED = 2;
const BYPASSED = 4;
// The origin_id of a link that comes from the inputs of the subgraph itself; the frontend has node ids both as numbers and as strings.
const SUBGRAPH_INPUT = -10;
// Ends loops too; real chains are far shorter.
const MAX_STEPS = 200;

const modelInput = (node) => node.inputs?.find((input) => input.name === "model") ?? node.inputs?.find((input) => input.type === "MODEL")
  ?? (node.inputs?.length === 1 && node.inputs[0].type === "*" ? node.inputs[0] : undefined);

function instancesOf(subgraph) {
  const root = subgraph.rootGraph;
  return [root, ...root.subgraphs.values()].flatMap((graph) => graph.nodes).filter((node) => node.isSubgraphNode?.() && node.subgraph === subgraph);
}

// The model file the `model` input of a node leads to, as {name, folder} with the folder /moobox-model/family wants; undefined when the way there
// ends, passes a muted node or gives several answers. A subgraph is followed inwards through its output and outwards at every instance of it.
export function findModel(node) {
  let steps = 0;
  // `entered` holds the instances the walk went into, so it leaves a subgraph where it came in.
  const follow = (graph, linkId, entered) => {
    const link = linkId == null || ++steps > MAX_STEPS ? undefined : graph.getLink(linkId);
    if (!link) return undefined;
    if (Number(link.origin_id) !== SUBGRAPH_INPUT) return leave(graph.getNodeById(link.origin_id), link.origin_slot, entered);
    const inside = entered.at(-1);
    const found = (inside ? [inside] : instancesOf(graph)).map((instance) => follow(instance.graph, instance.inputs[link.origin_slot]?.link, entered.slice(0, -1)));
    return found.every((model) => model && model.name === found[0].name && model.folder === found[0].folder) ? found[0] : undefined;
  };
  const leave = (origin, slot, entered) => {
    if (!origin || origin.mode === MUTED) return undefined;
    if (origin.mode !== BYPASSED) {
      if (origin.isSubgraphNode?.()) return follow(origin.subgraph, origin.subgraph.outputs[slot]?.linkIds[0], [...entered, origin]);
      const file = origin.widgets?.find((widget) => widget.name === "unet_name" || widget.name === "ckpt_name");
      // A name that comes in through a link is not the one the widget shows.
      if (file) return origin.inputs?.some((input) => input.widget?.name === file.name && input.link != null) || !file.value ? undefined
        : { name: file.value, folder: file.name === "ckpt_name" ? "checkpoints" : "" };
    }
    return follow(origin.graph, modelInput(origin)?.link, entered);
  };
  return node.graph ? follow(node.graph, node.inputs?.find((input) => input.name === "model")?.link, []) : undefined;
}
