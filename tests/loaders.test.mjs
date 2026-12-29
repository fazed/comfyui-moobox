import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as loaderstate from '../web/loaderstate.js';
import * as state from '../web/state.js';
import { createDocument, find, text } from './dom_support.mjs';
import { CHECKPOINT_ENTRY, comboName, comboOptions, entryLabel, folderView, libraryFile, matchNames, missingReason, modelEntry, modelNotes, modelRows, recentRows, rememberModel, searchRows, sizeBadge } from '../web/loaderstate.js';

const names = ['flat.safetensors', 'Family\\one\\Alpha.safetensors', 'Family\\one\\Beta.safetensors', 'Family\\two\\Gamma.safetensors', 'SDXL/Pony.ckpt'];

test('combo options come from V3 and legacy node definitions', () => {
  assert.deepEqual(comboOptions({ input: { required: { unet_name: ['COMBO', { options: ['a', 'b'] }] } } }, 'unet_name'), ['a', 'b']);
  assert.deepEqual(comboOptions({ input: { required: { ckpt_name: [['c'], {}] } } }, 'ckpt_name'), ['c']);
  assert.deepEqual(comboOptions({ input: { optional: { sampling: ['COMBO', { options: ['flow'] }] } } }, 'sampling'), ['flow']);
  assert.equal(comboOptions({ input: { required: { shift: ['FLOAT', {}] } } }, 'shift'), undefined);
  assert.equal(comboOptions(undefined, 'ckpt_name'), undefined);
});

test('the dropdown search needs every word and ignores the slash kind', () => {
  assert.deepEqual(matchNames(names, 'one'), ['Family\\one\\Alpha.safetensors', 'Family\\one\\Beta.safetensors']);
  assert.deepEqual(matchNames(names, 'family/two gamma'), ['Family\\two\\Gamma.safetensors']);
  assert.deepEqual(matchNames(names, 'PONY'), ['SDXL/Pony.ckpt']);
  assert.deepEqual(matchNames(names, '  '), names);
  assert.deepEqual(matchNames(names, 'missing'), []);
});

test('manager items map to the combo name or are left out', () => {
  assert.equal(comboName({ folder: 'Family/one', file_path: 'D:/models/diffusion_models/Family/one/Alpha.safetensors' }, names), 'Family\\one\\Alpha.safetensors');
  assert.equal(comboName({ folder: '', file_path: 'D:/m/flat.safetensors' }, names), 'flat.safetensors');
  assert.equal(comboName({ folder: 'sdxl', file_path: 'D:\\m\\SDXL\\pony.ckpt' }, names), 'SDXL/Pony.ckpt');
  assert.equal(comboName({ folder: '', file_path: 'D:/m/model.gguf' }, names), undefined);
  const rows = modelRows([
    { folder: 'Family/one', file_path: 'D:/m/Family/one/Beta.safetensors', model_name: 'Beta', preview_url: '/api/lm/previews?path=x', preview_nsfw_level: 4, base_model: 'Family' },
    { folder: '', file_path: 'D:/m/flat.safetensors' },
    { folder: '', file_path: 'D:/m/model.gguf', model_name: 'Not loadable' },
    null,
  ], names);
  assert.deepEqual(rows, [
    { type: 'model', path: 'Family\\one\\Beta.safetensors', title: 'Beta', folder: 'Family/one', preview: '/api/lm/previews?path=x', level: 4, baseModel: 'Family', filePath: 'D:/m/Family/one/Beta.safetensors' },
    { type: 'model', path: 'flat.safetensors', title: 'flat', folder: '', preview: '', level: undefined, baseModel: '', filePath: 'D:/m/flat.safetensors' },
  ]);
});

const row = (folder, title) => ({ type: 'model', path: `${folder}/${title}`, title, folder });

test('folder view lists subfolders with counts, then the models of the folder', () => {
  const rows = [row('Family/one', 'Alpha'), row('Family/one', 'Beta'), row('Family/two', 'Gamma'), row('', 'flat'), row('SDXL', 'Pony')];
  assert.deepEqual(folderView(rows, '').map((item) => [item.type, item.name ?? item.title, item.count]), [['folder', 'Family', 3], ['folder', 'SDXL', 1], ['model', 'flat', undefined]]);
  assert.deepEqual(folderView(rows, 'Family').map((item) => [item.name, item.path, item.count]), [['one', 'Family/one', 2], ['two', 'Family/two', 1]]);
  assert.deepEqual(folderView(rows, 'Family/one').map((item) => item.title), ['Alpha', 'Beta']);
  assert.deepEqual(folderView(rows, 'Fam'), []);
  assert.deepEqual(folderView(rows, 'gone'), []);
});

test('search and recent picks', () => {
  const rows = [row('Family/one', 'Alpha'), row('SDXL', 'Pony')];
  assert.deepEqual(searchRows(rows, 'sdxl pon').map((item) => item.title), ['Pony']);
  let recent = rememberModel([], rows[0]);
  recent = rememberModel(recent, rows[1]);
  recent = rememberModel(recent, rows[0]);
  assert.deepEqual(recent.map((item) => item.title), ['Alpha', 'Pony']);
  assert.equal(rememberModel(recent, row('x', 'y'), 2).length, 2);
  assert.deepEqual(recentRows([...recent, row('deleted', 'Gone')], [{ ...rows[1], title: 'Renamed' }]).map((item) => item.title), ['Renamed']);
});

test('Load Combined values point to a diffusion model or, after the prefix, a checkpoint', () => {
  assert.equal(CHECKPOINT_ENTRY, 'checkpoints:');
  assert.deepEqual(modelEntry('Anima\\a.safetensors', 'diffusion_models'), { folder: 'diffusion_models', name: 'Anima\\a.safetensors' });
  assert.deepEqual(modelEntry('checkpoints:Anima\\a.safetensors', 'diffusion_models'), { folder: 'checkpoints', name: 'Anima\\a.safetensors' });
  assert.deepEqual(modelEntry('checkpoints:x.safetensors', 'checkpoints'), { folder: 'checkpoints', name: 'checkpoints:x.safetensors' });
  assert.deepEqual(entryLabel('checkpoints:Anima\\a.safetensors', 'diffusion_models'), { folder: 'checkpoints', name: 'Anima\\a.safetensors', title: 'a', where: 'checkpoints / Anima' });
  assert.deepEqual(entryLabel('checkpoints:flat.safetensors', 'diffusion_models').where, 'checkpoints');
  assert.deepEqual(entryLabel('Family/one/Alpha.safetensors', 'diffusion_models'), { folder: 'diffusion_models', name: 'Family/one/Alpha.safetensors', title: 'Alpha', where: 'Family / one' });
  assert.equal(entryLabel('flat.safetensors', 'checkpoints').where, 'checkpoints');
});

test('a saved checkpoint outside the list says which part it lacks', () => {
  assert.equal(missingReason(null), undefined);
  assert.equal(missingReason(undefined), undefined);
  assert.equal(missingReason({ text_encoder: true, vae: true }), undefined);
  assert.equal(missingReason({ text_encoder: false, vae: false }), 'No text encoder or VAE: use the native Load Checkpoint');
  assert.equal(missingReason({ text_encoder: false, vae: true }), 'No text encoder: use the native Load Checkpoint');
  assert.equal(missingReason({ text_encoder: true, vae: false }), 'No VAE: use the native Load Checkpoint');
});

test('the details button finds the library file of the chosen name', () => {
  const items = [
    null,
    { folder: 'Family/one', file_path: 'D:/m/Family/one/Alpha.safetensors' },
    { folder: 'Anima', file_path: '/m/checkpoints/Anima/a.safetensors' },
    { folder: '', model_name: 'no path' },
  ];
  assert.equal(libraryFile(items, 'Family\\one\\Alpha.safetensors'), 'D:/m/Family/one/Alpha.safetensors');
  assert.equal(libraryFile(items, modelEntry('checkpoints:Anima/a.safetensors', 'diffusion_models').name), '/m/checkpoints/Anima/a.safetensors');
  assert.equal(libraryFile(items, 'new.safetensors'), undefined);
  assert.equal(libraryFile(undefined, 'new.safetensors'), undefined);
});

const anima = (extra) => ({ anima: true, blocks: 28, family: 'Anima', size: '2B', connector: null, kind: 'other', ...extra });
const PARTS = {
  text_encoder: { wanted: 'qwen3_06b', label: 'Qwen3 0.6B', files: { 'a.safetensors': 'qwen3_06b', 'q4.safetensors': 'qwen35_4b', 'q08.safetensors': 'qwen35_08b', 't5.safetensors': 'other', 'x.gguf': null } },
  vae: { wanted: 'wan21_vae', label: 'Qwen Image VAE', files: { 'v1.safetensors': 'wan21_vae', 'sub/v2.safetensors': 'wan21_vae', 'sdxl.safetensors': 'other', pixel_space: null } },
  connector_encoder: { wanted: 'qwen35_4b', label: 'Qwen3.5 4B', files: { 'a.safetensors': 'qwen3_06b', 'q4.safetensors': 'qwen35_4b', 'q08.safetensors': 'qwen35_08b', 't5.safetensors': 'other', 'x.gguf': null } },
};
const notes = (family, encoder = 'a.safetensors', vae = 'v1.safetensors', parts = PARTS) => modelNotes(family, parts, encoder, vae, 'none');

test('the size label names the size, the parts the family needs and the connector', () => {
  assert.equal(sizeBadge(undefined), undefined);
  assert.equal(sizeBadge({ anima: false, blocks: null, size: null }), undefined);
  assert.deepEqual(sizeBadge(anima({ blocks: 52, size: '3.8B' }), PARTS), { text: '3.8B',
    title: 'Anima 3.8B, 52 blocks\nText encoder: Qwen3 0.6B\nVAE: Qwen Image VAE\nNo Qwen3.5 4B connector in this file.' });
  assert.deepEqual(sizeBadge(anima({ blocks: 30, size: null, connector: 'v2' })), { text: 'Anima ?',
    title: 'Anima, 30 blocks, unknown size\nHas a Qwen3.5 4B connector. Load Combined (MooBox) can use it with a Qwen3.5 4B encoder.' });
  assert.match(sizeBadge(anima({ connector: 'quantised' })).title, /Has a connector MooBox cannot use\.$/);
  assert.match(sizeBadge(anima({ connector: 'unsupported' })).title, /\nHas a Qwen3\.5 4B connector that this ComfyUI version cannot run\.$/);
});

test('no note for a model that fits, another family or an unknown answer', () => {
  assert.deepEqual(notes(anima()), []);
  assert.deepEqual(notes(undefined), []);
  assert.deepEqual(notes({ anima: false, family: null, kind: 'other' }, 't5.safetensors', 'sdxl.safetensors'), []);
});

const withFiles = (files) => ({ ...PARTS, connector_encoder: { ...PARTS.connector_encoder, files } });
const connectorNotes = (qwen35, encoder = 'a.safetensors', parts = PARTS) => modelNotes(anima({ connector: 'v2' }), parts, encoder, 'v1.safetensors', qwen35);
const CHOOSE = 'This model has a Qwen3.5 4B connector. Choose a Qwen3.5 encoder to use it; now it runs on Qwen3 0.6B.';
const ON = [{ text: 'Qwen3.5 4B connector on. Encode the prompt with Prompt Encode (MooBox).', tone: 'accent' }];
const OFF = { text: 'The Qwen3.5 4B connector is off: it needs Qwen3 0.6B as text encoder.', tone: 'warn' };

test('a connector without a chosen encoder offers the Qwen3.5 4B files', () => {
  assert.deepEqual(connectorNotes('none'), [{ text: CHOOSE, tone: 'accent', action: { field: 'qwen35_name', names: ['q4.safetensors'] } }]);
  assert.deepEqual(connectorNotes('none', 'a.safetensors', withFiles({ 'q4.safetensors': 'qwen35_4b', 'sub/q4b.safetensors': 'qwen35_4b' }))[0].action.names, ['q4.safetensors', 'sub/q4b.safetensors']);
  assert.deepEqual(modelNotes(anima({ connector: 'v2' }), undefined, 't5.safetensors', 'sdxl.safetensors', 'none'), [{ text: CHOOSE, tone: 'accent' }], 'no button before the parts are known');
});

test('a connector without a Qwen3.5 4B file says where it is missing', () => {
  assert.deepEqual(connectorNotes('none', 'a.safetensors', withFiles({ 'q08.safetensors': 'qwen35_08b' })),
    [{ text: 'This model has a Qwen3.5 4B connector, but there is no Qwen3.5 4B encoder in models/text_encoders. It runs on Qwen3 0.6B.', tone: 'accent' }]);
});

test('a chosen Qwen3.5 4B encoder switches the connector on', () => {
  assert.deepEqual(connectorNotes('q4.safetensors'), ON);
  assert.deepEqual(connectorNotes('q4.safetensors', null), ON, 'a linked text encoder is not judged');
  assert.deepEqual(modelNotes(anima({ connector: 'v2' }), undefined, 't5.safetensors', 'v1.safetensors', 'q4.safetensors'), ON, 'the parts are not known yet');
});

test('a linked Qwen3.5 field counts as a chosen encoder', () => {
  assert.deepEqual(connectorNotes(null), ON);
});

test('the connector is off with another text encoder, whose own note follows', () => {
  const [off, encoder] = connectorNotes('q4.safetensors', 't5.safetensors');
  assert.deepEqual(off, OFF);
  assert.deepEqual([encoder.text, encoder.action.field], ['This text encoder does not fit Anima. Anima needs Qwen3 0.6B.', 'clip_name']);
  // The server does not use the connector with a file it cannot read either.
  assert.deepEqual(connectorNotes('q4.safetensors', 'x.gguf'), [OFF, { text: 'Cannot check this text encoder.', tone: 'muted' }]);
});

test('another file in the Qwen3.5 field does not fit the connector', () => {
  const text = 'This is not the Qwen3.5 4B encoder the connector needs.';
  for (const name of ['a.safetensors', 'q08.safetensors', 't5.safetensors', 'x.gguf']) {
    assert.deepEqual(connectorNotes(name), [{ text, tone: 'warn', action: { field: 'qwen35_name', names: ['q4.safetensors'] } }], name);
  }
  assert.deepEqual(connectorNotes('t5.safetensors', 'a.safetensors', withFiles({ 't5.safetensors': 'other' })), [{ text, tone: 'warn' }]);
});

test('a connector MooBox cannot use has one note', () => {
  for (const connector of ['unverified', 'quantised']) {
    assert.deepEqual(notes(anima({ connector })), [{ text: 'This file has a connector MooBox cannot use. It runs on Qwen3 0.6B.', tone: 'accent' }]);
  }
});

test('a connector this ComfyUI cannot run has the same note in both loaders', () => {
  const expected = [{ text: 'This ComfyUI version cannot run the Qwen3.5 4B connector of this model. It runs on Qwen3 0.6B.', tone: 'accent' }];
  assert.deepEqual(notes(anima({ connector: 'unsupported' })), expected);
  assert.deepEqual(modelNotes(anima({ connector: 'unsupported' }), PARTS), expected, 'Load Diffusion Model');
});

test('a text encoder that does not fit offers the files that do', () => {
  const action = { field: 'clip_name', names: ['a.safetensors'] };
  for (const name of ['q4.safetensors', 'q08.safetensors']) {
    assert.deepEqual(notes(anima(), name), [{ text: 'This Qwen3.5 encoder does not work here. Anima needs Qwen3 0.6B in this field.', tone: 'warn', action }]);
  }
  assert.deepEqual(notes(anima(), 't5.safetensors'), [{ text: 'This text encoder does not fit Anima. Anima needs Qwen3 0.6B.', tone: 'warn', action }]);
});

test('a VAE that does not fit offers the files that do', () => {
  assert.deepEqual(notes(anima(), 'a.safetensors', 'sdxl.safetensors'), [{ text: 'This VAE does not fit Anima. Anima needs the Qwen Image VAE.', tone: 'warn',
    action: { field: 'vae_name', names: ['v1.safetensors', 'sub/v2.safetensors'] } }]);
});

test('an unreadable header is unknown, never wrong', () => {
  assert.deepEqual(notes(anima(), 'x.gguf', 'pixel_space'), [{ text: 'Cannot check this text encoder.', tone: 'muted' }, { text: 'Cannot check this VAE.', tone: 'muted' }]);
  // A saved name that is gone is reported by ComfyUI itself.
  assert.deepEqual(notes(anima(), 'gone.safetensors', 'gone.safetensors'), []);
});

test('without a fitting file the note says where it is missing and has no button', () => {
  const none = { text_encoder: { ...PARTS.text_encoder, files: { 't5.safetensors': 'other' } }, vae: { ...PARTS.vae, files: {} } };
  assert.deepEqual(notes(anima(), 't5.safetensors', '', none), [
    { text: 'This text encoder does not fit Anima. Anima needs Qwen3 0.6B.', tone: 'warn' },
    { text: 'No Qwen3 0.6B text encoder found in models/text_encoders.', tone: 'warn' },
    { text: 'No Qwen Image VAE found in models/vae.', tone: 'warn' },
  ]);
});

test('a text encoder or VAE chosen as the model is named', () => {
  const chosen = (kind) => notes({ anima: false, blocks: null, family: null, kind });
  assert.deepEqual(chosen('qwen35_4b'), [{ text: 'This file is a text encoder (Qwen3.5 4B), not a diffusion model.', tone: 'bad' }]);
  assert.equal(chosen('wan21_vae')[0].text, 'This file is a VAE (Qwen Image or Wan 2.1), not a diffusion model.');
});

test('Load Diffusion Model has no encoder or VAE field, so it gets only the notes about the model', () => {
  assert.deepEqual(modelNotes(anima(), PARTS, undefined, undefined), []);
  assert.deepEqual(modelNotes(anima({ connector: 'v2' }), PARTS), [{ text: 'Load this model with Load Combined (MooBox) to use its Qwen3.5 4B connector.', tone: 'accent' }]);
});

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

// loaders.js on a small DOM. `families` answers /moobox-model/family by model name; a family request waits in `waiting` while `hold` is set.
// With `manager` the field has its Details and Browse buttons, and `library` answers the manager's model list.
async function loaders(families, { manager = false, recent = [] } = {}) {
  const document = createDocument();
  const create = document.createElement;
  document.createElement = (tag) => {
    const el = create(tag);
    el.classList = { add() {}, remove() {}, toggle() {}, contains: () => false };
    el.scrollIntoView = () => { pack.scrolled = el; };
    el.click = () => el.dispatch('click');
    if (tag === 'input') el.value = '';
    el.getAttribute = (name) => el.attributes[name] ?? null;
    el.removeAttribute = (name) => { delete el[name]; };
    return el;
  };
  const observers = new Set(), requests = [], popovers = [], undo = [];
  class ResizeObserver {
    constructor(callback) { this.callback = callback; }
    observe(target) { this.target = target; observers.add(this); }
    disconnect() { observers.delete(this); }
  }
  const element = (tag, className, content) => Object.assign(document.createElement(tag), { className, textContent: content });
  const pack = { hold: false, parts: PARTS, waiting: [], sent: [], listeners: {}, opened: [], tabs: [], kept: [], library: async () => ({ items: [] }), freeEncoders: false, observers, requests, popovers, undo, document };
  const json = (path, { signal } = {}) => {
    requests.push(path);
    if (path.startsWith('/moobox-model/components')) return Promise.resolve(pack.parts);
    if (path.startsWith('/lm/')) return pack.library();
    const answer = families[new URLSearchParams(path.split('?')[1]).get('name')];
    if (!pack.hold) return Promise.resolve(answer);
    return new Promise((resolve, reject) => {
      pack.waiting.push({ path, signal, answer: () => resolve(answer) });
      signal.addEventListener('abort', () => reject(new Error('aborted')));
    });
  };
  const closePopover = (owner) => { const at = popovers.findIndex((item) => !owner || item.owner === owner); if (at >= 0) popovers.splice(at, 1)[0].onClose?.(); };
  const widgets = {
    addWidget(node, name, root, options) {
      const widget = { name, options, element: root, get value() { return options.getValue?.() ?? ''; }, set value(next) { options.setValue?.(next); this.callback?.(next); } };
      node.widgets.push(widget);
      return widget;
    },
    button(label, title, action) { const el = element('button', 'mb-btn', label); el.title = title; el.addEventListener('click', action); return el; },
    closePopover, element, json, keepTab: (dialog, { key }) => pack.tabs.push([dialog, key]), keepFocus: (root, rebuild, fallback) => { pack.kept.push([root, fallback]); rebuild(); }, content: () => ({ policy: {}, levels: new Map() }),
    openPopover(anchor, box, owner, onClose) { closePopover(); popovers.push({ box, owner, onClose }); },
    readContent: async () => ({ policy: {}, levels: new Map() }),
  };
  let extension;
  const graph = { nodes: [], beforeChange: () => undo.push('before'), afterChange: () => undo.push('after') };
  const api = {
    apiURL: (path) => path, addEventListener: (type, listener) => { pack.listeners[type] = listener; },
    fetchApi: async (path, { method, headers, body }) => { pack.sent.push([method, path, headers['X-LM-Client'], JSON.parse(body)]); throw new Error('offline'); },
  };
  const app = { ui: { settings: { getSettingValue: (id) => (id === 'MooBox.Anima.FreeEncoders' ? pack.freeEncoders : undefined) } }, rootGraph: graph, canvas: { emitBeforeChange: () => undo.push('emit before'), emitAfterChange: () => undo.push('emit after') }, registerExtension: (value) => { extension = value; } };
  const context = vm.createContext({ document, ResizeObserver, AbortController, queueMicrotask, window: {}, localStorage: { getItem: () => JSON.stringify(recent), setItem() {} }, encodeURIComponent });
  const module = new vm.SourceTextModule(await readFile(new URL('../web/loaders.js', import.meta.url), 'utf8'), { context, initializeImportMeta: (meta) => { meta.url = 'http://127.0.0.1/extensions/moobox/loaders.js'; } });
  const mocks = {
    '../../scripts/app.js': { app }, '../../scripts/api.js': { api }, './bridge.js': { managerAvailable: async () => manager, managerFound: () => manager },
    './icons.js': { glyph: () => document.createElement('svg') }, './launcher.js': { followButtonSetting() {}, openManagerLink: (url) => pack.opened.push(url) }, './loaderstate.js': loaderstate,
    './modernui.js': { managerAppUrl: () => '' }, './state.js': state, './widgets.js': widgets, './styles.js': {},
  };
  await module.link((specifier) => new vm.SyntheticModule(Object.keys(mocks[specifier]), function () {
    for (const [name, item] of Object.entries(mocks[specifier])) this.setExport(name, item);
  }, { context }));
  await module.evaluate();
  pack.extension = extension;
  pack.closePopover = closePopover;
  const { MOOBOX_MODEL } = extension.getCustomWidgets();
  const FIELDS = { MooBoxCheckpointLoader: ['ckpt_name'], MooBoxDiffusionModelLoader: ['unet_name', 'weight_dtype'], MooBoxCombinedLoader: ['unet_name', 'weight_dtype', 'clip_name', 'type', 'vae_name', 'device', 'shift', 'sampling', 'qwen35_name'] };
  pack.add = (comfyClass, values) => {
    class Node {}
    Object.assign(Node.prototype, {
      onNodeCreated() {
        const [model, ...others] = FIELDS[comfyClass];
        MOOBOX_MODEL(this, model, ['COMBO', { modelFolder: model === 'ckpt_name' ? 'checkpoints' : 'diffusion_models', options: Object.keys(families) }]);
        this.widgets.push(...others.map((name) => ({ name, value: name === 'qwen35_name' ? 'none' : '' })));
      },
      setSize(size) { this.size = size; }, computeSize: () => [320, 100], setDirtyCanvas() {},
    });
    extension.beforeRegisterNodeDef(Node, { name: comfyClass });
    const node = Object.assign(new Node(), { comfyClass, widgets: [], inputs: [], size: [320, 100], id: 1 });
    node.onNodeCreated();
    node.graph = graph;
    graph.nodes.push(node);
    node.onAdded();
    for (const [name, value] of Object.entries(values)) node.widgets.find((item) => item.name === name).value = value;
    node.onConfigure();
    return node;
  };
  pack.refresh = () => extension.refreshComboInNodes({});
  pack.remove = (node) => { node.onRemoved(); for (const widget of node.widgets) widget.onRemove?.(); node.graph = null; };
  pack.set = (node, name, value) => { const widget = node.widgets.find((item) => item.name === name); widget.value = value; if (!widget.element) widget.callback?.(value); };
  pack.notes = (node) => node.widgets.at(-1);
  pack.badge = (node) => find(node.widgets[0].element, (item) => item.className === 'mb-fit')[0];
  return pack;
}

const MODELS = { 'small.safetensors': anima(), 'big.safetensors': anima({ blocks: 52, size: '3.8B', connector: 'v2' }), 'flux.safetensors': { anima: false, blocks: null, family: null, size: null, connector: null, kind: 'other' } };

test('one family request per change, the parts once per page and again after Refresh', async () => {
  const pack = await loaders(MODELS);
  const first = pack.add('MooBoxCombinedLoader', { unet_name: 'big.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors' });
  const second = pack.add('MooBoxCheckpointLoader', { ckpt_name: 'small.safetensors' });
  await settle();
  assert.deepEqual(pack.requests, ['/moobox-model/family?name=big.safetensors', '/moobox-model/family?name=small.safetensors&folder=checkpoints', '/moobox-model/components?family=Anima']);
  assert.equal(pack.badge(first).textContent, '3.8B');
  assert.match(pack.badge(second).title, /^Anima 2B, 28 blocks\nText encoder: Qwen3 0\.6B/);
  assert.equal(second.widgets.length, 1, 'Load Checkpoint has no notes');
  pack.requests.length = 0;
  pack.set(first, 'clip_name', 't5.safetensors');
  pack.set(first, 'vae_name', 'sdxl.safetensors');
  assert.match(text(pack.notes(first).element), /does not fit Anima.*Use a.*This VAE does not fit.*Choose…/);
  assert.deepEqual(pack.requests, []);
  pack.set(first, 'unet_name', 'flux.safetensors');
  await settle();
  assert.deepEqual(pack.requests, ['/moobox-model/family?name=flux.safetensors']);
  assert.equal(pack.badge(first).hidden, true);
  assert.equal(pack.notes(first).hidden, true);
  assert.deepEqual(first.widgets.filter((item) => ['shift', 'sampling'].includes(item.name)).map((item) => item.hidden), [true, true]);
  pack.requests.length = 0;
  pack.refresh();
  await settle();
  assert.deepEqual(pack.requests, ['/moobox-model/family?name=flux.safetensors', '/moobox-model/family?name=small.safetensors&folder=checkpoints', '/moobox-model/components?family=Anima']);
});

test('a late answer for an earlier model is ignored', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxDiffusionModelLoader', { unet_name: 'small.safetensors' });
  await settle();
  pack.hold = true;
  pack.set(node, 'unet_name', 'big.safetensors');
  await settle();
  assert.equal(pack.badge(node).hidden, true, 'the size of the earlier model is gone at once');
  pack.set(node, 'unet_name', 'flux.safetensors');
  await settle();
  const [late, current] = pack.waiting;
  current.answer();
  late.answer();
  await settle();
  assert.equal(late.signal.aborted, true);
  assert.equal(pack.badge(node).hidden, true);
  assert.equal(pack.notes(node).hidden, true);
});

test('the notes are the last widget, are never saved and take no room when empty', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'small.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors' });
  await settle();
  const widget = pack.notes(node);
  assert.equal(widget.name, 'model_notes');
  assert.deepEqual([widget.serialize, widget.options.serialize, widget.hidden], [false, false, true]);
  pack.set(node, 'clip_name', 't5.safetensors');
  assert.equal(widget.hidden, false);
  const [observer] = pack.observers;
  Object.assign(observer.target, { offsetWidth: 0, offsetHeight: 900 });
  observer.callback();
  assert.equal(widget.options.getMinHeight(), 8, 'a list without a width is not measured');
  Object.assign(observer.target, { offsetWidth: 300, offsetHeight: 40 });
  observer.callback();
  assert.deepEqual([widget.options.getMinHeight(), widget.options.getMaxHeight()], [48, 48]);
  pack.set(node, 'clip_name', 'a.safetensors');
  assert.deepEqual([widget.hidden, widget.options.getMinHeight()], [true, 8]);
  // A linked field says nothing about the file in use.
  pack.set(node, 'clip_name', 't5.safetensors');
  node.inputs = [{ widget: { name: 'clip_name' }, link: 3 }];
  node.onConnectionsChange();
  assert.equal(widget.hidden, true);
});

test('Use and Choose set the field in one undo step, and nothing changes without a click', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'small.safetensors', clip_name: 't5.safetensors', vae_name: 'sdxl.safetensors' });
  await settle();
  const value = (name) => node.widgets.find((item) => item.name === name).value;
  const buttons = () => find(pack.notes(node).element, (item) => item.tagName === 'button');
  assert.deepEqual([value('clip_name'), value('vae_name'), pack.undo.length], ['t5.safetensors', 'sdxl.safetensors', 0]);
  buttons()[0].dispatch('click');
  assert.equal(value('clip_name'), 'a.safetensors');
  assert.deepEqual(pack.undo, ['before', 'emit before', 'after', 'emit after']);
  buttons()[0].dispatch('click');
  assert.equal(value('vae_name'), 'sdxl.safetensors');
  const choices = find(pack.popovers[0].box, (item) => item.tagName === 'button');
  assert.deepEqual(choices.map((item) => item.title), ['v1.safetensors', 'sub/v2.safetensors']);
  choices[1].dispatch('click');
  assert.equal(value('vae_name'), 'sub/v2.safetensors');
  assert.equal(pack.popovers.length, 0);
  assert.equal(pack.notes(node).hidden, true);
});

test('after Use and Choose the focus is on the model field, and notes that change on their own leave it alone', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'small.safetensors', clip_name: 't5.safetensors', vae_name: 'sdxl.safetensors' });
  const [pick] = find(node.widgets[0].element, (item) => item.tagName === 'button');
  await settle();
  pack.set(node, 'clip_name', 'a.safetensors');
  pack.set(node, 'clip_name', 't5.safetensors');
  assert.equal(pack.document.activeElement, null);
  const press = (button) => { button.focus(); button.dispatch('click'); };
  press(noteButtons(pack, node)[0]);
  assert.equal(pack.document.activeElement, pick);
  press(noteButtons(pack, node)[0]);
  const [choice] = find(pack.popovers[0].box, (item) => item.tagName === 'button');
  assert.equal(pack.document.activeElement, choice);
  press(choice);
  assert.equal(pack.document.activeElement, pick);
});

const field = (node, name) => node.widgets.find((item) => item.name === name);
const noteButtons = (pack, node) => find(pack.notes(node).element, (item) => item.tagName === 'button');

test('the Qwen3.5 field shows only for a model with a usable connector, keeps its value and never shrinks the node', async () => {
  const pack = await loaders({ ...MODELS, 'merged.safetensors': anima({ connector: 'unverified' }), 'old.safetensors': anima({ connector: 'unsupported' }) });
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'small.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors' });
  const hidden = () => ['shift', 'sampling', 'qwen35_name'].map((name) => field(node, name).hidden);
  await settle();
  assert.deepEqual(hidden(), [false, false, true]);
  node.size = [400, 60];
  pack.set(node, 'unet_name', 'big.safetensors');
  await settle();
  assert.deepEqual([hidden(), [...node.size]], [[false, false, false], [400, 100]], 'the node grows to fit the field');
  pack.set(node, 'qwen35_name', 'q4.safetensors');
  node.size = [400, 700];
  for (const [model, expected] of [['flux.safetensors', [true, true, true]], ['merged.safetensors', [false, false, true]], ['old.safetensors', [false, false, true]], ['big.safetensors', [false, false, false]]]) {
    pack.set(node, 'unet_name', model);
    await settle();
    assert.deepEqual([hidden(), field(node, 'qwen35_name').value, [...node.size]], [expected, 'q4.safetensors', [400, 700]], model);
  }
  assert.match(text(pack.notes(node).element), /connector on/);
});

test('the Qwen3.5 field is the last saved widget', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'big.safetensors' });
  await settle();
  assert.deepEqual(node.widgets.filter((item) => item.serialize !== false).map((item) => item.name),
    ['unet_name', 'weight_dtype', 'clip_name', 'type', 'vae_name', 'device', 'shift', 'sampling', 'qwen35_name']);
  assert.equal(node.widgets.at(-1).name, 'model_notes');
});

test('the connector note sets the Qwen3.5 encoder in one undo step', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'big.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors' });
  await settle();
  assert.deepEqual([field(node, 'qwen35_name').value, pack.undo.length], ['none', 0]);
  assert.equal(noteButtons(pack, node)[0].title, 'Use q4.safetensors');
  noteButtons(pack, node)[0].dispatch('click');
  assert.equal(field(node, 'qwen35_name').value, 'q4.safetensors');
  assert.deepEqual(pack.undo, ['before', 'emit before', 'after', 'emit after']);
  assert.match(text(pack.notes(node).element), /connector on/);
  assert.equal(noteButtons(pack, node).length, 0);
  // A link hides the value from the editor.
  pack.set(node, 'qwen35_name', 't5.safetensors');
  assert.match(text(pack.notes(node).element), /This is not the Qwen3\.5 4B encoder/);
  node.inputs = [{ widget: { name: 'qwen35_name' }, link: 3 }];
  node.onConnectionsChange();
  assert.match(text(pack.notes(node).element), /connector on/);
});

test('with more Qwen3.5 encoders the note lists them, and removal closes the list', async () => {
  const pack = await loaders(MODELS);
  pack.parts = withFiles({ 'q4.safetensors': 'qwen35_4b', 'sub/q4b.safetensors': 'qwen35_4b', 't5.safetensors': 'other' });
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'big.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors' });
  await settle();
  const [several] = noteButtons(pack, node);
  assert.deepEqual([several.textContent, several.title], ['Choose…', 'Choose a Qwen3.5 4B encoder']);
  several.dispatch('click');
  const choices = () => find(pack.popovers[0].box, (item) => item.tagName === 'button');
  assert.deepEqual(choices().map((item) => item.title), ['q4.safetensors', 'sub/q4b.safetensors']);
  assert.match(text(pack.popovers[0].box), /text_encoders/);
  choices()[1].dispatch('click');
  assert.equal(field(node, 'qwen35_name').value, 'sub/q4b.safetensors');
  pack.set(node, 'qwen35_name', 'none');
  noteButtons(pack, node)[0].dispatch('click');
  assert.equal(pack.popovers.length, 1);
  pack.remove(node);
  assert.deepEqual([pack.popovers.length, pack.observers.size, pack.document.listeners.length, pack.document.body.children.length], [0, 0, 0, 0]);
});

test('a late connector answer does not show the Qwen3.5 field for another model', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'small.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors' });
  await settle();
  pack.hold = true;
  pack.set(node, 'unet_name', 'big.safetensors');
  await settle();
  pack.set(node, 'unet_name', 'small.safetensors');
  await settle();
  const [late, current] = pack.waiting;
  current.answer();
  late.answer();
  await settle();
  assert.equal(field(node, 'qwen35_name').hidden, true);
  assert.equal(pack.notes(node).hidden, true);
});

test('removing a loader stops its request, observer and popover', async () => {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'small.safetensors', clip_name: 'a.safetensors', vae_name: 'sdxl.safetensors' });
  await settle();
  find(pack.notes(node).element, (item) => item.tagName === 'button')[0].dispatch('click');
  assert.deepEqual([pack.popovers.length, pack.observers.size], [1, 1]);
  pack.hold = true;
  pack.set(node, 'unet_name', 'big.safetensors');
  await settle();
  pack.remove(node);
  assert.equal(pack.waiting[0].signal.aborted, true);
  assert.deepEqual([pack.popovers.length, pack.observers.size, pack.document.listeners.length, pack.document.body.children.length], [0, 0, 0, 0]);
  // Removed again before its question was asked: no request at all.
  const asked = pack.requests.length;
  pack.remove(pack.add('MooBoxDiffusionModelLoader', { unet_name: 'big.safetensors' }));
  await settle();
  assert.equal(pack.requests.length, asked);
});

test('the setting to free the text encoders is off by default and reaches the server at setup, on change and after a reconnect', async () => {
  const pack = await loaders(MODELS);
  const setting = pack.extension.settings.find((item) => item.id === 'MooBox.Anima.FreeEncoders');
  assert.deepEqual([setting.type, setting.defaultValue, ...setting.category.slice(0, 2)], ['boolean', false, 'MooBox', 'Anima']);
  const request = (enabled) => ['POST', '/moobox-encode/free-encoders', 'moobox-canvas', { enabled }];
  pack.extension.setup();
  assert.deepEqual(pack.sent, [request(false)]);
  setting.onChange(true);
  assert.deepEqual(pack.sent.slice(1), [request(true)]);
  pack.freeEncoders = true;
  pack.listeners.reconnected();
  assert.deepEqual(pack.sent.slice(2), [request(true)]);
  // Every request above failed; an unhandled rejection would fail this test.
  await settle();
});

