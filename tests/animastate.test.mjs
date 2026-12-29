import assert from 'node:assert/strict';
import { test } from 'node:test';
import { findModel, fitLabel, orderByFit } from '../web/animastate.js';

const fit = (kind, extra) => ({ family: 'Anima', size: '2B', exact: true, fit: kind, applied: 28, used: 28, ...extra });

test('the label says the size and how it goes on the model', () => {
  const short = (...args) => { const label = fitLabel(...args); return label && [label.text, label.tone]; };
  assert.deepEqual(short(fit(null)), ['2B', 'muted']);
  assert.deepEqual(short(fit('same'), 28), ['2B', 'muted']);
  assert.deepEqual(short(fit('remap'), 52), ['2B → 3.8B', 'accent']);
  assert.deepEqual(short(fit('partial', { size: '2.9B', used: 40 }), 28), ['2.9B → 2B · 28/40', 'warn']);
  assert.match(fitLabel(fit('partial', { size: '2.9B', used: 40 }), 28).title, /12 of its 40 blocks .* left out/);
  assert.deepEqual(short(fit('mismatch'), 52), ['2B ≠ 3.8B', 'bad']);
  assert.match(fitLabel(fit('mismatch'), 52).title, /auto_remap is off: it is applied to the wrong blocks/);
  assert.deepEqual(short(fit('mismatch'), 36), ['2B ≠ 36 blocks', 'bad']);
  assert.doesNotMatch(fitLabel(fit('mismatch'), 36).title, /auto_remap/);
});

test('a guessed size is marked and a LoRA of another family has no label', () => {
  const label = fitLabel(fit('remap', { exact: false }), 52);
  assert.equal(label.text, '2B? → 3.8B');
  assert.match(label.title, /guess/);
  assert.equal(fitLabel({ family: 'SDXL', size: null, exact: null, fit: null }, 52), undefined);
  assert.equal(fitLabel(undefined, 52), undefined);
});

test('names are ordered by fit and keep their order inside a group', () => {
  assert.deepEqual(orderByFit(['a', 'b', 'c', 'd', 'e', 'f'], { a: fit(null), b: fit('partial'), c: fit('remap'), d: fit('same'), e: fit('remap') }), ['d', 'c', 'e', 'b', 'a', 'f']);
});

// A graph of plain objects: nodes by id and links as [id, origin id, origin slot].
function graph(rootGraph) {
  const nodes = [], links = new Map();
  const made = { nodes, subgraphs: new Map(), getLink: (id) => links.get(id), getNodeById: (id) => nodes.find((node) => node.id === id) };
  made.rootGraph = rootGraph ?? made;
  rootGraph?.subgraphs.set(rootGraph.subgraphs.size, made);
  made.add = (id, extra = {}) => { const node = { id, mode: 0, graph: made, inputs: [], widgets: [], ...extra }; nodes.push(node); return node; };
  made.link = (id, origin, slot = 0) => { links.set(id, { origin_id: origin, origin_slot: slot }); return id; };
  return made;
}
const model = (link, name = 'model') => [{ name, type: 'MODEL', link }];
const file = (value, name = 'unet_name') => ({ widgets: [{ name, value }] });
const instance = (subgraph, inputs = []) => ({ isSubgraphNode: () => true, subgraph, inputs });

test('the model is found directly, through other nodes and through a reroute', () => {
  const root = graph();
  root.add(1, file('big'));
  assert.deepEqual(findModel(root.add(2, { inputs: model(root.link(1, 1)) })), { name: 'big', folder: '' });
  root.add(3, { inputs: [{ name: 'clip', type: 'CLIP', link: null }, ...model(root.link(2, 1), 'unet')] });
  root.add(4, { inputs: [{ name: '', type: '*', link: root.link(3, 3) }] });
  assert.deepEqual(findModel(root.add(5, { inputs: model(root.link(4, 4)) })), { name: 'big', folder: '' });
  root.add(6, file('ckpt', 'ckpt_name'));
  assert.deepEqual(findModel(root.add(7, { inputs: model(root.link(5, 6)) })), { name: 'ckpt', folder: 'checkpoints' });
});

test('nothing connected, a muted node, a loop and a linked file name give no model', () => {
  const root = graph();
  assert.equal(findModel({ inputs: model(1) }), undefined, 'a cloned node has no graph');
  assert.equal(findModel(root.add(1, { inputs: model(null) })), undefined);
  root.add(2, { ...file('big'), mode: 2 });
  assert.equal(findModel(root.add(3, { inputs: model(root.link(1, 2)) })), undefined);
  root.add(4, { ...file('big'), mode: 4 });
  assert.equal(findModel(root.add(5, { inputs: model(root.link(2, 4)) })), undefined, 'a bypassed loader');
  root.add(6, { inputs: model(root.link(3, 7)) });
  assert.equal(findModel(root.add(7, { inputs: model(root.link(4, 6)) })), undefined);
  root.add(8, { ...file('shown'), inputs: [{ name: 'unet_name', type: 'COMBO', widget: { name: 'unet_name' }, link: 9 }] });
  assert.equal(findModel(root.add(9, { inputs: model(root.link(5, 8)) })), undefined);
});

test('a loader inside a subgraph is found through its output, also when the model passes through it', () => {
  const root = graph(), loaders = graph(root), pass = graph(root);
  loaders.add(1, file('big'));
  loaders.outputs = [{ linkIds: [] }, { linkIds: [loaders.link(1, 1)] }];
  root.add(1, instance(loaders));
  assert.deepEqual(findModel(root.add(2, { inputs: model(root.link(1, 1, 1)) })), { name: 'big', folder: '' });
  pass.add(1, { inputs: model(pass.link(1, -10)) });
  pass.outputs = [{ linkIds: [pass.link(2, 1)] }];
  root.add(3, file('other'));
  root.add(4, instance(pass, model(root.link(2, 1, 1))));
  root.add(5, instance(pass, model(root.link(3, 3))));
  // Each instance leads on from its own input.
  assert.equal(findModel(root.add(6, { inputs: model(root.link(4, 4)) })).name, 'big');
  assert.equal(findModel(root.add(7, { inputs: model(root.link(5, 5)) })).name, 'other');
});

test('a node inside a subgraph finds the model of its instances, unless they differ', () => {
  const root = graph(), loras = graph(root), outer = graph(root);
  const inside = loras.add(1, { inputs: model(loras.link(1, -10, 1)) });
  root.add(1, file('big'));
  root.add(2, file('small'));
  const clip = { name: 'clip', type: 'CLIP', link: null };
  assert.equal(findModel(inside), undefined, 'no instance');
  // The only instance sits in another subgraph.
  outer.add(1, instance(loras, [clip, ...model(outer.link(1, '-10'))]));
  root.add(3, instance(outer, model(root.link(1, 1))));
  assert.equal(findModel(inside).name, 'big');
  const second = root.add(4, instance(loras, [clip, ...model(root.link(2, 1))]));
  assert.equal(findModel(inside).name, 'big');
  second.inputs[1].link = root.link(3, 2);
  assert.equal(findModel(inside), undefined);
});
