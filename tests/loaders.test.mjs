import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as loaderstate from '../web/loaderstate.js';
import * as state from '../web/state.js';
import { createDocument, find, text } from './dom_support.mjs';
import { baseModels, CHECKPOINT_ENTRY, comboName, comboOptions, entryLabel, fileKind, folderView, libraryFile, listedName, matchNames, missingReason, modelEntry, modelKind, modelNotes, modelRows, recentRows, rememberModel, sizeBadge } from '../web/loaderstate.js';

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
  assert.deepEqual(state.searchRows(rows, 'sdxl pon').map((item) => item.title), ['Pony']);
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

test('a saved name stands for its own file, else for the only file with its name', () => {
  const listed = ['Here/one.safetensors', 'a/dup.safetensors', 'b/dup.safetensors', 'pixel_space'];
  for (const name of [...listed, 'gone.safetensors', 'Win\\dup.safetensors', 'none']) assert.equal(listedName(name, listed), name);
  assert.equal(listedName('Win\\sub\\One.safetensors', listed), 'Here/one.safetensors');
  assert.equal(listedName('b\\dup.safetensors', listed), 'b/dup.safetensors');
});

test('the library names the base model of each list value, checkpoint entries included', () => {
  const values = ['Anima\\a.safetensors', 'flat.safetensors', 'checkpoints:flat.safetensors'];
  const items = [{ folder: 'anima', file_path: '/m/anima/a.safetensors', base_model: 'Anima' }, { folder: '', file_path: '/m/flat.safetensors', base_model: 'Pony' }, { folder: '', file_path: '/m/new.safetensors', base_model: 'Pony' }];
  assert.deepEqual(baseModels(items, values, 'diffusion_models', 'diffusion_models'), { 'Anima\\a.safetensors': 'Anima', 'flat.safetensors': 'Pony' });
  assert.deepEqual(baseModels(items, values, 'diffusion_models', 'checkpoints'), { 'checkpoints:flat.safetensors': 'Pony' });
});

test('a list row has the Anima size and the base model, each when it is known', () => {
  const sizes = { 'a.safetensors': '2.9B', 'odd.safetensors': null };
  assert.deepEqual(modelKind('a.safetensors', sizes, 'Anima'), { size: { text: '2.9B', title: 'Anima 2.9B' }, base: 'Anima' });
  assert.equal(modelKind('odd.safetensors', sizes, 'Anima').size.text, 'Anima ?');
  assert.deepEqual(modelKind('x.safetensors', sizes, 'Illustrious'), { size: undefined, base: 'Illustrious' });
  for (const base of [undefined, '', 'Unknown']) assert.deepEqual(modelKind('x.safetensors', sizes, base), { size: undefined, base: '' });
});

test('a text encoder or VAE has its kind and precision, each when it is known', () => {
  assert.deepEqual(fileKind({ kind: 'T5 XXL', precision: 'fp8' }), { size: { text: 'T5 XXL', title: 'T5 XXL' }, base: 'fp8' });
  assert.deepEqual(fileKind({ kind: null, precision: 'bf16' }), { size: undefined, base: 'bf16' });
  for (const known of [undefined, { kind: null, precision: null }]) assert.deepEqual(fileKind(known), { size: undefined, base: '' });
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
  // The field itself reports a saved name that is gone.
  assert.deepEqual(notes(anima(), 'gone.safetensors', 'gone.safetensors'), []);
});

test('the notes judge the file that a name with a folder of another system stands for', () => {
  assert.deepEqual(notes(anima(), 'Win\\a.safetensors', 'Win\\v2.safetensors'), []);
  assert.equal(notes(anima(), 'Win\\t5.safetensors')[0].text, 'This text encoder does not fit Anima. Anima needs Qwen3 0.6B.');
  assert.deepEqual(connectorNotes('Win\\q4.safetensors', 'Win\\a.safetensors'), ON);
});

test('without a fitting file the note says where it is missing and has no button', () => {
  const none = { ...PARTS, text_encoder: { ...PARTS.text_encoder, files: { 't5.safetensors': 'other' } }, vae: { ...PARTS.vae, files: {} } };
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
  const pack = { hold: false, parts: PARTS, waiting: [], sent: [], listeners: {}, opened: [], tabs: [], kept: [], library: async () => ({ items: [] }), sizes: async () => ({ sizes: {} }), kinds: async () => ({ kinds: {} }), freeEncoders: false, observers, requests, popovers, undo, document };
  const json = (path, { signal } = {}) => {
    requests.push(path);
    if (path.startsWith('/moobox-model/components')) return Promise.resolve(pack.parts);
    if (path.startsWith('/moobox-model/sizes')) return pack.sizes(path, signal);
    if (path.startsWith('/moobox-model/kinds')) return pack.kinds(path, signal);
    if (path.startsWith('/lm/')) return pack.library(path, signal);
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
    readContent: async () => { await pack.content; return { policy: {}, levels: new Map() }; },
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
  const { MOOBOX_MODEL, MOOBOX_COMPONENT } = extension.getCustomWidgets();
  const encoders = [...Object.keys(PARTS.text_encoder.files), 'sub/q4b.safetensors'];
  const COMPONENTS = {
    clip_name: { modelFolder: 'text_encoders', options: encoders },
    vae_name: { modelFolder: 'vae', options: Object.keys(PARTS.vae.files) },
    qwen35_name: { modelFolder: 'text_encoders', options: ['none', ...encoders], default: 'none', tooltip: 'For a connector' },
  };
  const FIELDS = { MooBoxCheckpointLoader: ['ckpt_name'], MooBoxDiffusionModelLoader: ['unet_name', 'weight_dtype'], MooBoxCombinedLoader: ['unet_name', 'weight_dtype', 'clip_name', 'type', 'vae_name', 'device', 'shift', 'sampling', 'qwen35_name'] };
  pack.add = (comfyClass, values, labels = {}) => {
    class Node {}
    Object.assign(Node.prototype, {
      onNodeCreated() {
        const [model, ...others] = FIELDS[comfyClass];
        MOOBOX_MODEL(this, model, ['COMBO', { modelFolder: model === 'ckpt_name' ? 'checkpoints' : 'diffusion_models', options: Object.keys(families) }]);
        for (const name of others) {
          if (COMPONENTS[name]) MOOBOX_COMPONENT(this, name, ['COMBO', COMPONENTS[name]]);
          else this.widgets.push({ name, value: '' });
          this.widgets.at(-1).label = labels[name];
        }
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
  pack.refresh = (defs = {}) => extension.refreshComboInNodes(defs);
  pack.remove = (node) => { node.onRemoved(); for (const widget of node.widgets) widget.onRemove?.(); node.graph = null; };
  pack.set = (node, name, value) => { const widget = node.widgets.find((item) => item.name === name); widget.value = value; if (!widget.element) widget.callback?.(value); };
  pack.notes = (node) => node.widgets.at(-1);
  pack.badge = (node) => find(node.widgets[0].element, (item) => item.className === 'mb-fit')[0];
  return pack;
}

const MODELS = { 'small.safetensors': anima(), 'big.safetensors': anima({ blocks: 52, size: '3.8B', connector: 'v2' }), 'flux.safetensors': { anima: false, blocks: null, family: null, size: null, connector: null, kind: 'other' } };

const KIND_REQUESTS = ['/moobox-model/kinds?folder=text_encoders', '/moobox-model/kinds?folder=vae'];

test('one family request per change, the parts once per page and again after Refresh', async () => {
  const pack = await loaders(MODELS);
  const first = pack.add('MooBoxCombinedLoader', { unet_name: 'big.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors' });
  const second = pack.add('MooBoxCheckpointLoader', { ckpt_name: 'small.safetensors' });
  await settle();
  assert.deepEqual(pack.requests, [...KIND_REQUESTS, '/moobox-model/family?name=big.safetensors', '/moobox-model/family?name=small.safetensors&folder=checkpoints', '/moobox-model/components?family=Anima']);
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
  assert.deepEqual(pack.requests, [...KIND_REQUESTS, '/moobox-model/family?name=flux.safetensors', '/moobox-model/family?name=small.safetensors&folder=checkpoints', '/moobox-model/components?family=Anima']);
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

const COMPONENT_FIELDS = ['clip_name', 'vae_name', 'qwen35_name'];
const pickOf = (node, name) => find(field(node, name).element, (item) => item.tagName === 'button')[0];
const partOf = (node, name, part) => find(pickOf(node, name), (item) => item.className === `mb-component-${part}`)[0].textContent;
const lineOf = (node, name) => [partOf(node, name, 'label'), partOf(node, name, 'value')];
const openField = (pack, node, name) => { pickOf(node, name).dispatch('click', { stopPropagation() {} }); return pack.popovers[0].box; };
const rowsOf = (box) => find(box, (item) => item.attributes.role === 'option');

async function combined(values = {}) {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'big.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors', ...values });
  await settle();
  return { pack, node };
}

test('the text encoder and VAE fields show their input name and the title of their file', async () => {
  const { pack, node } = await combined({ vae_name: 'sub/v2.safetensors' });
  assert.deepEqual(COMPONENT_FIELDS.map((name) => lineOf(node, name)), [['clip_name', 'a'], ['vae_name', 'v2'], ['qwen35_name', 'None']]);
  assert.deepEqual(COMPONENT_FIELDS.map((name) => field(node, name).serializeValue()), ['a.safetensors', 'sub/v2.safetensors', 'none']);
  for (const name of COMPONENT_FIELDS) {
    const { options, element } = field(node, name);
    assert.deepEqual([options.getMinHeight(), options.getMaxHeight(), options.margin, element.dataset.missing], [24, 24, 0, 'false']);
    assert.equal(find(element, (item) => item.tagName === 'button').length, 1, 'no Details or Browse button');
  }
  const pick = pickOf(node, 'clip_name');
  assert.deepEqual([pick.title, pick.attributes['aria-label'], pick.attributes['aria-haspopup'], pick.attributes['aria-expanded']], ['a.safetensors', 'Text encoder: a.safetensors', 'listbox', 'false']);
  assert.equal(pickOf(node, 'qwen35_name').children[0].title, 'For a connector');
  assert.deepEqual(node.widgets.filter((item) => item.showAnswer || item.focusField).map((item) => item.name), ['unet_name']);
  assert.deepEqual(pack.requests.filter((path) => !path.startsWith('/moobox-model/')), []);
});

test('the label of a text encoder or VAE field is the label of its widget', async () => {
  const pack = await loaders(MODELS);
  // As ComfyUI does it: the label is there only after the widget was made.
  const node = pack.add('MooBoxCombinedLoader', { vae_name: 'v1.safetensors' }, { clip_name: 'Encoder' });
  assert.deepEqual(['clip_name', 'vae_name'].map((name) => partOf(node, name, 'label')), ['Encoder', 'vae_name']);
  // Rename Widget in ComfyUI: the label, then the callback with the unchanged value. An empty name takes the label away.
  const widget = field(node, 'vae_name');
  const rename = (label) => { widget.label = label; widget.callback(widget.value); };
  rename('My VAE');
  assert.deepEqual(lineOf(node, 'vae_name'), ['My VAE', 'v1']);
  assert.equal(pickOf(node, 'vae_name').attributes['aria-label'], 'VAE: v1.safetensors');
  rename(undefined);
  assert.deepEqual([partOf(node, 'vae_name', 'label'), widget.value, pack.undo], ['vae_name', 'v1.safetensors', []]);
});

test('a text encoder or VAE with a folder of another system shows as the file found here and stays saved', async () => {
  const saved = { clip_name: 'Win\\a.safetensors', vae_name: 'Win\\V2.safetensors', qwen35_name: 'Win\\q4.safetensors' };
  const found = { clip_name: 'a.safetensors', vae_name: 'sub/v2.safetensors', qwen35_name: 'q4.safetensors' };
  const { pack, node } = await combined(saved);
  for (const name of COMPONENT_FIELDS) {
    assert.equal(field(node, name).element.dataset.missing, 'false', name);
    assert.equal(pickOf(node, name).title, `${saved[name]}\nFound here as ${found[name]}`);
    const current = rowsOf(openField(pack, node, name)).filter((item) => text(item).includes('Current'));
    assert.deepEqual(current.map((item) => [item.title, item.attributes['aria-selected']]), [[found[name], 'true']]);
    pack.closePopover();
    assert.equal(field(node, name).value, saved[name]);
  }
  assert.deepEqual(pack.undo, []);
});

test('a text encoder or VAE that is absent or has several files of its name is missing until Refresh finds it', async () => {
  const { pack, node } = await combined({ clip_name: 'gone.safetensors', vae_name: 'Win\\dup.safetensors' });
  field(node, 'vae_name').options.values = ['a/dup.safetensors', 'b/dup.safetensors'];
  field(node, 'vae_name').refreshList();
  const shown = (name) => [field(node, name).element.dataset.missing, partOf(node, name, 'value'), pickOf(node, name).title];
  assert.deepEqual(shown('clip_name'), ['true', 'gone', 'gone.safetensors\nNot found in text_encoders']);
  assert.deepEqual(shown('vae_name'), ['true', 'dup', 'Win\\dup.safetensors\nNot found in vae']);
  pack.refresh({ MooBoxCombinedLoader: { input: { required: { clip_name: ['COMBO', { options: ['gone.safetensors'] }], vae_name: ['COMBO', { options: ['a/dup.safetensors'] }] } } } });
  assert.deepEqual(shown('clip_name'), ['false', 'gone', 'gone.safetensors']);
  assert.equal(shown('vae_name')[2], 'Win\\dup.safetensors\nFound here as a/dup.safetensors');
});

test('the list of a text encoder or VAE field searches, has no pictures and sets the field in one undo step', async () => {
  const { pack, node } = await combined();
  const box = openField(pack, node, 'vae_name');
  assert.equal(find(box, (item) => item.tagName === 'img').length, 0);
  assert.deepEqual(rowsOf(box).map((item) => item.title), Object.keys(PARTS.vae.files));
  const [search] = find(box, (item) => item.tagName === 'input');
  assert.equal(search.placeholder, 'Search VAEs…');
  search.value = 'sdxl';
  search.dispatch('input');
  const calls = [], { callback } = field(node, 'vae_name');
  field(node, 'vae_name').callback = (value) => { calls.push(value); callback(value); };
  search.dispatch('keydown', { key: 'Enter', preventDefault() {} });
  assert.deepEqual([field(node, 'vae_name').value, lineOf(node, 'vae_name')[1], pack.popovers.length], ['sdxl.safetensors', 'sdxl', 0]);
  assert.deepEqual([...new Set(calls)], ['sdxl.safetensors']);
  assert.deepEqual(pack.undo, ['before', 'emit before', 'after', 'emit after']);
  assert.match(text(pack.notes(node).element), /This VAE does not fit/);
  assert.equal(pack.document.activeElement, pickOf(node, 'vae_name'));
  const [none] = rowsOf(openField(pack, node, 'qwen35_name'));
  assert.deepEqual([none.children[0].textContent, detailsOf(none).map((item) => item.textContent), baseOf(none).textContent], ['None', ['Current', ''], '']);
});

test('Use shows the new file in the field', async () => {
  const { pack, node } = await combined({ clip_name: 't5.safetensors', unet_name: 'small.safetensors' });
  noteButtons(pack, node)[0].dispatch('click');
  assert.deepEqual([field(node, 'clip_name').value, lineOf(node, 'clip_name')[1]], ['a.safetensors', 'a']);
});

test('removing the node closes the list of each text encoder and VAE field', async () => {
  for (const name of COMPONENT_FIELDS) {
    for (const remove of [(node) => node.onRemoved(), (node) => field(node, name).onRemove()]) {
      const { pack, node } = await combined();
      openField(pack, node, name);
      assert.equal(pack.popovers.length, 1);
      remove(node);
      assert.equal(pack.popovers.length, 0, name);
      pack.remove(node);
      assert.deepEqual([pack.observers.size, pack.document.listeners.length, pack.document.body.children.length], [0, 0, 0]);
    }
  }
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

// The model list of a new loader with the pointer on its last row, whose picture has loaded.
async function hoveredRow() {
  const pack = await loaders(MODELS);
  const node = pack.add('MooBoxDiffusionModelLoader', { unet_name: 'small.safetensors' });
  await settle();
  find(node.widgets[0].element, (item) => item.tagName === 'button')[0].dispatch('click', { stopPropagation() {} });
  await settle();
  const { box } = pack.popovers[0];
  const row = find(box, (item) => item.tagName === 'button').at(-1);
  const thumb = find(row, (item) => item.tagName === 'img')[0];
  Object.assign(thumb, { complete: true, currentSrc: thumb.src });
  row.dispatch('pointermove');
  const previews = () => find(pack.document.body, (item) => item.className?.includes('mb-model-preview')).length;
  assert.equal(previews(), 1);
  return { pack, node, box, row, previews };
}

test('choosing a hovered row removes its enlarged picture', async () => {
  const { pack, node, row, previews } = await hoveredRow();
  row.dispatch('click');
  assert.deepEqual([field(node, 'unet_name').value, pack.popovers.length, previews()], ['flux.safetensors', 0, 0]);
});

test('closing the model list removes the enlarged picture of the hovered row', async () => {
  const { pack, previews } = await hoveredRow();
  pack.closePopover();
  assert.deepEqual([pack.popovers.length, previews()], [0, 0]);
});

test('searching the model list removes the enlarged picture of the replaced row', async () => {
  const { pack, box, previews } = await hoveredRow();
  const search = find(box, (item) => item.tagName === 'input')[0];
  search.value = 'big';
  search.dispatch('input');
  assert.deepEqual([pack.popovers.length, previews()], [1, 0]);
});

test('the arrow keys hide the enlarged picture of the hovered row until the pointer moves again', async () => {
  const { box, row, previews } = await hoveredRow();
  find(box, (item) => item.tagName === 'input')[0].dispatch('keydown', { key: 'ArrowDown', preventDefault() {} });
  assert.equal(previews(), 0);
  row.dispatch('pointermove');
  row.dispatch('pointermove');
  assert.equal(previews(), 1);
});

test('a picture that does not load leaves an empty box with a blank picture, and one that loads later fills it', async () => {
  const { pack, node, row, previews } = await hoveredRow();
  row.dispatch('pointerleave');
  const thumbOf = (root) => find(root, (item) => item.tagName === 'img')[0];
  for (const root of [row, node.widgets[0].element]) {
    const thumb = thumbOf(root);
    thumb.dispatch('error');
    assert.match(thumb.src, /^data:image\/gif/);
    // The blank picture loads as well.
    Object.assign(thumb, { complete: true, currentSrc: thumb.src });
    thumb.dispatch('load');
    assert.equal(thumb.dataset.empty, 'true');
  }
  row.dispatch('pointermove');
  assert.equal(previews(), 0, 'nothing to enlarge');
  pack.set(node, 'unet_name', 'big.safetensors');
  const thumb = thumbOf(node.widgets[0].element);
  assert.match(thumb.src, /name=big\.safetensors$/);
  thumb.dispatch('load');
  assert.equal(thumb.dataset.empty, undefined);
  pack.set(node, 'unet_name', '');
  thumb.dispatch('load');
  assert.deepEqual([thumb.src.startsWith('data:image/gif'), thumb.dataset.empty], [true, 'true'], 'no model chosen');
});

test('the pointer moves the highlight of the model list, and the arrow keys and Enter go on from there', async () => {
  const { pack, node, box, row, previews } = await hoveredRow();
  const rows = find(box, (item) => item.attributes.role === 'option');
  const selected = () => rows.flatMap((item, index) => (item.attributes['aria-selected'] === 'true' ? [index] : []));
  const press = (key) => find(box, (item) => item.tagName === 'input')[0].dispatch('keydown', { key, preventDefault() {} });
  assert.deepEqual(selected(), [2]);
  press('ArrowDown');
  assert.deepEqual(selected(), [0]);
  row.dispatch('pointermove');
  assert.deepEqual([selected(), box.contains(row), previews()], [[2], true, 1], 'the rows and the enlarged picture stay');
  press('ArrowUp');
  assert.deepEqual(selected(), [1]);
  row.dispatch('pointermove');
  press('Enter');
  assert.deepEqual([field(node, 'unet_name').value, pack.popovers.length], ['flux.safetensors', 0]);
});

const LIBRARY = { 'root.safetensors': anima(), 'Family/one/Alpha.safetensors': anima(), 'Family/one/Beta.safetensors': anima(), 'Family/two/Gamma.safetensors': anima() };
const libraryAnswer = { items: Object.keys(LIBRARY).map((name) => ({ file_path: `/models/${name}`, folder: name.split('/').slice(0, -1).join('/'), preview_url: '/preview.png' })) };

// A loader with the manager's buttons; `answer` and `fail` settle the pending request for the library.
async function managedLoader(value, recent) {
  const pack = await loaders(LIBRARY, { manager: true, recent });
  pack.library = () => new Promise((resolve, reject) => { pack.answer = () => resolve(libraryAnswer); pack.fail = () => reject(new Error('offline')); });
  const node = pack.add('MooBoxDiffusionModelLoader', { unet_name: value });
  await settle();
  const [pick, details, browse] = find(node.widgets[0].element, (item) => item.tagName === 'button');
  return { pack, node, pick, details, browse, notice: () => find(pick, (item) => item.className === 'mb-result-folder')[0].textContent };
}

async function openedPicker(value, { recent, before } = {}) {
  const loader = await managedLoader(value, recent);
  loader.browse.dispatch('click');
  const { body } = loader.pack.document;
  const input = find(body, (item) => item.tagName === 'input')[0];
  const press = (label) => find(body, (item) => item.tagName === 'button' && item.textContent === label)[0].dispatch('click');
  const search = (words) => { input.value = words; input.dispatch('input'); };
  before?.({ press, search });
  loader.pack.answer();
  await settle();
  const rows = () => find(body, (item) => item.attributes.role === 'option');
  const names = () => rows().map((item) => text(find(item, (part) => part.className === 'mb-quick-name')[0]));
  const selected = () => rows().findIndex((item) => item.attributes['aria-selected'] === 'true');
  const empty = () => find(body, (item) => item.className === 'mb-empty').map(text);
  return { ...loader, body, press, search, rows, names, selected, empty };
}

const hover = (row) => {
  const thumb = find(row, (item) => item.tagName === 'img')[0];
  Object.assign(thumb, { complete: true, currentSrc: thumb.src });
  thumb.dispatch('load');
  row.dispatch('pointerenter');
};
const enlarged = (pack) => find(pack.document.body, (item) => item.className?.includes('mb-model-preview')).length;

test('hovering a row of the Browse picker shows no enlarged picture over the detail panel', async () => {
  const { pack, rows } = await openedPicker('Family/one/Beta.safetensors');
  hover(rows()[0]);
  assert.equal(enlarged(pack), 0);
});

test('opening the Browse picker removes the enlarged picture of the model field', async () => {
  const { pack, pick, browse } = await managedLoader('root.safetensors');
  hover(pick);
  assert.equal(enlarged(pack), 1);
  browse.dispatch('click');
  assert.equal(enlarged(pack), 0);
});

test('the Browse picker opens at the folder and row of the current model', async () => {
  const { pack, names, rows, selected, search } = await openedPicker('Family/one/Beta.safetensors');
  assert.deepEqual([names(), selected()], [['Alpha', 'Beta'], 1]);
  assert.equal(pack.scrolled, rows()[1]);
  // Only on opening: a search starts at its first row.
  search('family');
  assert.deepEqual([names(), selected()], [['Alpha', 'Beta', 'Gamma'], 0]);
});

test('Tab skips the rows of the Browse picker, and the search field keeps the keys after a click on a folder', async () => {
  const { pack, node, body, names, rows, selected } = await openedPicker('');
  const input = find(body, (item) => item.tagName === 'input')[0];
  const press = (key) => input.dispatch('keydown', { key, preventDefault() {} });
  const list = find(body, (item) => item.attributes.role === 'listbox')[0];
  assert.deepEqual([list.tabIndex, rows().map((item) => item.tabIndex)], [-1, [-1, -1]]);
  let kept = false;
  rows()[0].dispatch('mousedown', { preventDefault: () => { kept = true; } });
  assert.equal(kept, true, 'pressing a row does not move the focus to it');
  rows()[0].dispatch('click');
  assert.deepEqual([names(), pack.document.activeElement === input], [['one', 'two'], true]);
  press('ArrowRight');
  press('ArrowDown');
  assert.deepEqual([names(), selected()], [['Alpha', 'Beta'], 1]);
  press('Enter');
  assert.equal(field(node, 'unet_name').value, 'Family/one/Beta.safetensors');
});

test('the Browse picker hands its keys to the function that keeps Tab inside', async () => {
  const { pack, body } = await openedPicker('');
  const dialog = find(body, (item) => item.attributes.role === 'dialog')[0];
  dialog.dispatch('keydown', { key: 'Tab', stopPropagation() {} });
  assert.deepEqual([pack.tabs.length, pack.tabs[0][0] === dialog, pack.tabs[0][1]], [1, true, 'Tab']);
});

test('the Browse picker opens at the root without a current model in the library', async () => {
  for (const value of ['', 'gone.safetensors']) {
    const { names, selected } = await openedPicker(value);
    assert.deepEqual([names(), selected()], [['Family', 'root'], 0]);
  }
});

test('a search or view chosen while the Browse picker loads stays', async () => {
  const value = 'Family/one/Beta.safetensors';
  const searched = await openedPicker(value, { before: ({ search }) => search('family') });
  assert.deepEqual([searched.names(), searched.selected()], [['Alpha', 'Beta', 'Gamma'], 0]);
  const flat = await openedPicker(value, { before: ({ press }) => press('Flat') });
  assert.deepEqual([flat.names().length, flat.selected()], [4, 0]);
  const recent = await openedPicker(value, { recent: [{ path: 'root.safetensors' }], before: ({ press }) => press('Recent') });
  assert.deepEqual([recent.names(), recent.selected()], [['root'], 0]);
});

test('Recent tells an empty list from a search without a match', async () => {
  const none = await openedPicker('');
  none.press('Recent');
  assert.deepEqual(none.empty(), ['No recently picked diffusion models yet.']);
  none.search('alpha');
  assert.deepEqual(none.empty(), ['No recently picked diffusion models yet.']);
  const some = await openedPicker('', { recent: [{ path: 'root.safetensors' }] });
  some.press('Recent');
  assert.deepEqual([some.names(), some.empty()], [['root'], []]);
  some.search('alpha');
  assert.deepEqual(some.empty(), ['No matching recently picked diffusion models']);
});

test('the details button says Opening… until the page opens or the request fails', async () => {
  const { pack, details, notice } = await managedLoader('Family/one/Beta.safetensors');
  assert.equal(notice(), 'Family / one');
  details.dispatch('click');
  assert.deepEqual([notice(), pack.opened.length], ['Opening…', 0]);
  pack.answer();
  await settle();
  assert.deepEqual([notice(), pack.opened], ['Family / one', ['checkpoints?open=%2Fmodels%2FFamily%2Fone%2FBeta.safetensors']]);
  details.dispatch('click');
  assert.equal(notice(), 'Opening…');
  pack.fail();
  await settle();
  assert.deepEqual([notice(), pack.opened.length], ['MooBox LM is unavailable', 1]);
});

test('the details button still says when the library does not hold the model', async () => {
  const { pack, details, notice } = await managedLoader('root.safetensors');
  details.dispatch('click');
  pack.library = async () => ({ items: [] });
  details.dispatch('click');
  await settle();
  assert.deepEqual([notice(), pack.opened.length], ['Not in the MooBox library yet', 0]);
});

// `Win\\Beta.safetensors` is no list value; the server says which file it stands for.
const SAVED = 'Win\\Beta.safetensors';
const savedElsewhere = { 'root.safetensors': anima(), 'Family/one/Beta.safetensors': anima(), [SAVED]: anima({ file: 'Family/one/Beta.safetensors' }) };
async function savedLoader(families = savedElsewhere, options = {}) {
  const pack = await loaders(families, options);
  pack.library = async () => libraryAnswer;
  pack.hold = true;
  const node = pack.add('MooBoxDiffusionModelLoader', { unet_name: SAVED });
  node.widgets[0].options.values = ['root.safetensors', 'Family/one/Beta.safetensors'];
  node.widgets[0].refreshList();
  await settle();
  const root = node.widgets[0].element;
  return { pack, node, root, pick: find(root, (item) => item.tagName === 'button')[0] };
}

test('a value with a folder of another system shows as the file the server found, and stays saved', async () => {
  const { pack, node, root, pick } = await savedLoader(savedElsewhere, { manager: true });
  assert.equal(root.dataset.missing, 'false', 'not marked before the answer');
  pack.waiting[0].answer();
  await settle();
  assert.deepEqual([root.dataset.missing, pack.badge(node).textContent, node.widgets[0].value], ['false', '2B', SAVED]);
  assert.equal(pick.title, `${SAVED}\nFound here as Family/one/Beta.safetensors`);
  assert.match(find(pick, (item) => item.tagName === 'img')[0].src, /name=Win%5CBeta\.safetensors$/);
  pick.dispatch('click', { stopPropagation() {} });
  const current = find(pack.popovers[0].box, (item) => item.attributes['aria-selected'] === 'true')[0];
  assert.equal(current.title, 'Family/one/Beta.safetensors');
  pack.closePopover();
  find(root, (item) => item.title === 'Open details in MooBox LM')[0].dispatch('click');
  await settle();
  assert.deepEqual(pack.opened, ['checkpoints?open=%2Fmodels%2FFamily%2Fone%2FBeta.safetensors']);
});

test('a value the server does not find is marked missing', async () => {
  const { pack, root, pick } = await savedLoader({});
  pack.waiting[0].answer();
  await settle();
  assert.deepEqual([root.dataset.missing, pick.title], ['true', `${SAVED}\nNot found in diffusion_models`]);
});

test('a late answer about a saved folder is ignored after another choice and after removal', async () => {
  const { pack, node, root, pick } = await savedLoader();
  pack.set(node, 'unet_name', 'root.safetensors');
  await settle();
  const [late, current] = pack.waiting;
  assert.equal(late.signal.aborted, true);
  current.answer();
  late.answer();
  await settle();
  assert.deepEqual([root.dataset.missing, pick.title], ['false', 'root.safetensors']);
  pack.set(node, 'unet_name', SAVED);
  await settle();
  pack.remove(node);
  assert.equal(pack.waiting.at(-1).signal.aborted, true);
});

test('the details button opens nothing when another model was chosen meanwhile', async () => {
  for (const outcome of ['answer', 'fail']) {
    const { pack, node, details, notice } = await managedLoader('Family/one/Beta.safetensors');
    details.dispatch('click');
    pack.set(node, 'unet_name', 'root.safetensors');
    assert.equal(notice(), 'diffusion_models');
    pack[outcome]();
    await settle();
    assert.deepEqual([notice(), pack.opened], ['diffusion_models', []]);
    details.dispatch('click');
    pack.answer();
    await settle();
    assert.deepEqual(pack.opened, ['checkpoints?open=%2Fmodels%2Froot.safetensors']);
  }
});

test('setting the same model again does not stop the details button', async () => {
  const { pack, node, details } = await managedLoader('root.safetensors');
  details.dispatch('click');
  pack.set(node, 'unet_name', 'root.safetensors');
  pack.answer();
  await settle();
  assert.equal(pack.opened.length, 1);
});

test('removing the node stops the details button', async () => {
  const { pack, node, details } = await managedLoader('root.safetensors');
  details.dispatch('click');
  pack.remove(node);
  pack.answer();
  await settle();
  assert.deepEqual(pack.opened, []);
});

test('the Browse picker rebuilds its detail panel through the function that keeps the focus, with the same controls for every model', async () => {
  const { pack, body, rows } = await openedPicker('Family/one/Beta.safetensors');
  const input = find(body, (item) => item.tagName === 'input')[0];
  const panel = find(body, (item) => item.className === 'mb-quick-preview')[0];
  const controls = () => find(panel, (item) => item.dataset.focus).map((item) => item.dataset.focus);
  assert.deepEqual(controls(), ['Use', 'Full details']);
  pack.kept.length = 0;
  rows()[0].dispatch('pointermove');
  assert.deepEqual([pack.kept.length, pack.kept[0][0] === panel, pack.kept[0][1] === input], [1, true, true]);
  assert.deepEqual([controls(), find(panel, (item) => item.textContent === 'Use')[0].title], [['Use', 'Full details'], 'Use Alpha']);
});

const detailsOf = (row) => find(row, (item) => item.className === 'mb-model-details')[0].children.filter((item) => !item.hidden);
const baseOf = (row) => row.children.find((item) => item.className === 'mb-model-base');
// Per row the size and the base model; a row without the base model column has only the size.
const labelsOf = (box) => rowsOf(box).map((item) => [detailsOf(item).find((part) => part.className === 'mb-fit')?.textContent ?? '', ...(baseOf(item) ? [baseOf(item).textContent] : [])].join('|'));
const BASES = { items: [{ folder: '', file_path: '/m/small.safetensors', base_model: 'Anima' }, { folder: '', file_path: '/m/flux.safetensors', base_model: 'Flux.1 D' }] };
const SIZES = { sizes: { 'small.safetensors': '2B', 'big.safetensors': '3.8B' } };

// An opened model list whose requests wait: `sizes` and `library` are the waiting requests.
async function labelledList({ manager = true, comfyClass = 'MooBoxDiffusionModelLoader' } = {}) {
  const pack = await loaders(MODELS, { manager });
  const waiting = { sizes: [], library: [] };
  for (const kind of ['sizes', 'library']) pack[kind] = (path, signal) => new Promise((answer, fail) => waiting[kind].push({ path, signal, answer, fail }));
  const name = comfyClass === 'MooBoxCheckpointLoader' ? 'ckpt_name' : 'unet_name';
  const node = pack.add(comfyClass, { [name]: 'small.safetensors' });
  await settle();
  const open = async () => { pickOf(node, name).dispatch('click', { stopPropagation() {} }); await settle(); return pack.popovers[0].box; };
  return { pack, node, ...waiting, open, box: await open() };
}

test('the rows of the model list get their label when the answers arrive, in the same rows', async () => {
  const { pack, sizes, library, open, box } = await labelledList();
  const rows = rowsOf(box);
  assert.deepEqual(labelsOf(box), ['|', '|', '|'], 'usable before the answers');
  find(box, (item) => item.tagName === 'input')[0].dispatch('keydown', { key: 'ArrowDown', preventDefault() {} });
  library[0].answer(BASES);
  await settle();
  assert.deepEqual(labelsOf(box), ['|Anima', '|', '|Flux.1 D']);
  sizes[0].answer(SIZES);
  await settle();
  assert.deepEqual(labelsOf(box), ['2B|Anima', '3.8B|', '|Flux.1 D']);
  assert.deepEqual(rows.map((item) => detailsOf(item).map((part) => part.textContent)), [['Current', '2B', 'diffusion_models'], ['3.8B', 'diffusion_models'], ['diffusion_models']]);
  assert.deepEqual([baseOf(rows[2]).title, ...rows.map((item) => item.attributes['aria-description'])], ['Flux.1 D', 'Anima 2B, Anima', 'Anima 3.8B', 'Flux.1 D']);
  assert.ok(rowsOf(box).every((item, index) => item === rows[index]), 'no row is rebuilt');
  assert.equal(rows[1].attributes['aria-selected'], 'true', 'the highlight stays');
  const search = find(box, (item) => item.tagName === 'input')[0];
  search.value = 'flux';
  search.dispatch('input');
  assert.deepEqual(labelsOf(box), ['|Flux.1 D']);
  // The next opening has the last answer at once and takes the new one.
  pack.closePopover();
  const again = await open();
  assert.deepEqual(labelsOf(again), ['2B|Anima', '3.8B|', '|Flux.1 D']);
  sizes[1].answer({ sizes: { 'big.safetensors': '2.9B' } });
  await settle();
  assert.deepEqual(labelsOf(again), ['|Anima', '2.9B|', '|Flux.1 D']);
});

test('the highlight stays where the user moved it when the content settings arrive', async () => {
  const { pack, open } = await labelledList();
  pack.closePopover();
  let arrive;
  pack.content = new Promise((resolve) => { arrive = resolve; });
  const box = await open();
  const [before] = rowsOf(box);
  find(box, (item) => item.tagName === 'input')[0].dispatch('keydown', { key: 'ArrowDown', preventDefault() {} });
  arrive();
  await settle();
  assert.deepEqual([rowsOf(box)[0] === before, rowsOf(box).map((item) => item.attributes['aria-selected'])], [false, ['false', 'true', 'false']]);
});

test('the size of the chosen model stands before the folder in the field, also when the field has something to say', async () => {
  const { pack, node, details } = await managedLoader('root.safetensors');
  const line = () => detailsOf(node.widgets[0].element).map((part) => part.textContent);
  assert.deepEqual(line(), ['2B', 'diffusion_models']);
  details.dispatch('click');
  assert.deepEqual(line(), ['2B', 'Opening…']);
  pack.set(node, 'unet_name', 'gone.safetensors');
  await settle();
  assert.deepEqual(line(), ['Not found in diffusion_models']);
});

test('without the manager the model list has the Anima sizes only', async () => {
  const { sizes, library, box } = await labelledList({ manager: false, comfyClass: 'MooBoxCheckpointLoader' });
  sizes[0].answer(SIZES);
  await settle();
  assert.deepEqual([labelsOf(box), library.length, sizes[0].path], [['2B', '3.8B', ''], 0, '/moobox-model/sizes?folder=checkpoints']);
});

test('Load Combined asks the library for the checkpoints in its list too', async () => {
  const { pack, node, sizes, library, open } = await labelledList({ comfyClass: 'MooBoxCombinedLoader' });
  assert.deepEqual([sizes[0].path, library.length], ['/moobox-model/sizes', 1]);
  pack.closePopover();
  field(node, 'unet_name').options.values = ['small.safetensors', 'checkpoints:flux.safetensors'];
  const box = await open();
  const asked = library.slice(1);
  assert.deepEqual(asked.map(({ path }) => new URLSearchParams(path.split('?')[1]).get('model_type')).sort(), ['checkpoint', 'diffusion_model']);
  for (const { answer } of asked) answer(BASES);
  await settle();
  assert.deepEqual(labelsOf(box), ['|Anima', '|Flux.1 D']);
});

test('a failed request leaves the rows without a label and usable', async () => {
  const { pack, node, sizes, library, box } = await labelledList();
  sizes[0].fail(new Error('offline'));
  library[0].fail(new Error('offline'));
  await settle();
  assert.deepEqual(labelsOf(box), ['|', '|', '|']);
  rowsOf(box)[2].dispatch('click');
  assert.equal(field(node, 'unet_name').value, 'flux.safetensors');
});

test('closing the model list or removing the node stops the requests for the labels', async () => {
  for (const close of [(pack) => pack.closePopover(), (pack, node) => pack.remove(node)]) {
    const { pack, node, sizes, library, box } = await labelledList();
    close(pack, node);
    assert.deepEqual([sizes[0].signal.aborted, library[0].signal.aborted], [true, true]);
    sizes[0].answer(SIZES);
    library[0].answer(BASES);
    await settle();
    assert.deepEqual(labelsOf(box), ['|', '|', '|']);
  }
});

test('the rows of the Browse picker have the same labels', async () => {
  const loader = await managedLoader('root.safetensors');
  let request;
  loader.pack.sizes = (path, signal) => new Promise((answer) => { request = { signal, answer }; });
  loader.pack.library = async () => ({ items: libraryAnswer.items.map((item) => ({ ...item, base_model: 'Pony' })) });
  loader.browse.dispatch('click');
  await settle();
  const { body } = loader.pack.document;
  find(body, (item) => item.tagName === 'button' && item.textContent === 'Flat')[0].dispatch('click');
  assert.deepEqual(labelsOf(body), ['|Pony', '|Pony', '|Pony', '|Pony']);
  request.answer({ sizes: { 'root.safetensors': '2B' } });
  await settle();
  assert.deepEqual(labelsOf(body), ['2B|Pony', '|Pony', '|Pony', '|Pony']);
  assert.deepEqual(detailsOf(rowsOf(body)[0]).map((part) => part.textContent), ['Current', '2B', 'root.safetensors']);
  loader.pack.remove(loader.node);
  assert.equal(request.signal.aborted, true);
});

const FILE_KINDS = {
  text_encoders: { 'a.safetensors': { kind: 'Qwen3 0.6B', precision: 'bf16' }, 'q4.safetensors': { kind: 'Qwen3.5 4B', precision: 'fp8' }, 't5.safetensors': { kind: null, precision: 'fp16' }, 'x.gguf': { kind: null, precision: null } },
  vae: { 'v1.safetensors': { kind: 'Qwen Image / Wan 2.1', precision: 'fp16' }, 'sdxl.safetensors': { kind: 'SD / SDXL', precision: 'fp32' } },
};
const pillOf = (node, name) => { const [pill] = find(pickOf(node, name), (item) => item.className === 'mb-fit'); return pill.hidden ? '' : pill.textContent; };

// A Load Combined whose requests for the kinds wait in `asked`.
async function waitingKinds(values = {}) {
  const pack = await loaders(MODELS);
  const asked = [];
  pack.kinds = (path, signal) => new Promise((answer, fail) => {
    const folder = new URLSearchParams(path.split('?')[1]).get('folder');
    asked.push({ folder, signal, fail, answer: (kinds = FILE_KINDS[folder]) => answer({ kinds }) });
  });
  const node = pack.add('MooBoxCombinedLoader', { unet_name: 'small.safetensors', clip_name: 'a.safetensors', vae_name: 'v1.safetensors', ...values });
  await settle();
  return { pack, node, asked };
}

test('the text encoder and VAE fields show the kind of their file before its name, asked once per folder and again after Refresh', async () => {
  const { pack, node, asked } = await waitingKinds();
  assert.equal(field(node, 'qwen35_name').hidden, true);
  assert.deepEqual([asked.map((item) => item.folder), pillOf(node, 'clip_name')], [['text_encoders', 'vae'], '']);
  asked.forEach(({ answer }) => answer());
  await settle();
  assert.deepEqual(COMPONENT_FIELDS.map((name) => pillOf(node, name)), ['Qwen3 0.6B', 'Qwen Image / Wan 2.1', '']);
  const pick = pickOf(node, 'clip_name');
  assert.deepEqual(pick.children.slice(1, 4).map((item) => item.className), ['mb-component-absent', 'mb-fit', 'mb-component-value']);
  assert.deepEqual([pick.title, pick.attributes['aria-label']], ['a.safetensors\nQwen3 0.6B, bf16', 'Text encoder: a.safetensors, Qwen3 0.6B, bf16']);
  const { options } = field(node, 'clip_name');
  assert.deepEqual([options.getMinHeight(), options.getMaxHeight(), options.margin], [24, 24, 0]);
  const shown = (name) => { pack.set(node, 'clip_name', name); return [pillOf(node, 'clip_name'), pick.title]; };
  assert.deepEqual(shown('t5.safetensors'), ['', 't5.safetensors\nfp16']);
  assert.deepEqual(shown('x.gguf'), ['', 'x.gguf']);
  assert.deepEqual(shown('Win\\q4.safetensors'), ['Qwen3.5 4B', 'Win\\q4.safetensors\nFound here as q4.safetensors\nQwen3.5 4B, fp8']);
  // Gone from the list, still in the last answer.
  field(node, 'clip_name').options.values = ['t5.safetensors'];
  assert.deepEqual(shown('a.safetensors'), ['', 'a.safetensors\nNot found in text_encoders']);
  assert.equal(asked.length, 2, 'a change asks nothing');
  pack.refresh();
  assert.deepEqual(asked.slice(2).map((item) => item.folder), ['text_encoders', 'vae']);
  asked[3].answer({ 'v1.safetensors': { kind: 'Wan 2.2', precision: 'fp16' } });
  await settle();
  assert.equal(pillOf(node, 'vae_name'), 'Wan 2.2');
});

test('the rows of a text encoder or VAE list have the layout of the model rows, with the precision at the right', async () => {
  const { pack, node, asked } = await waitingKinds();
  const box = openField(pack, node, 'vae_name');
  const rows = rowsOf(box);
  assert.deepEqual(labelsOf(box), ['|', '|', '|', '|'], 'usable before the answer');
  asked[2].answer();
  await settle();
  assert.deepEqual(labelsOf(box), ['Qwen Image / Wan 2.1|fp16', '|', 'SD / SDXL|fp32', '|']);
  assert.deepEqual(rows.slice(0, 3).map((item) => detailsOf(item).map((part) => part.textContent)), [['Current', 'Qwen Image / Wan 2.1', 'vae'], ['sub'], ['SD / SDXL', 'vae']]);
  assert.equal(rows[2].attributes['aria-description'], 'SD / SDXL, fp32');
  assert.ok(rowsOf(box).every((item, index) => item === rows[index]), 'no row is rebuilt');
  assert.equal(pillOf(node, 'vae_name'), 'Qwen Image / Wan 2.1', 'the field takes the answer too');
  pack.closePopover();
  assert.deepEqual(labelsOf(openField(pack, node, 'vae_name'))[2], 'SD / SDXL|fp32', 'the last answer is there at once');
});

test('a failed request for the kinds leaves the fields and rows as they are', async () => {
  const { pack, node, asked } = await waitingKinds();
  const box = openField(pack, node, 'vae_name');
  asked.forEach(({ fail }) => fail(new Error('offline')));
  await settle();
  assert.deepEqual([labelsOf(box), pillOf(node, 'vae_name'), pickOf(node, 'vae_name').title], [['|', '|', '|', '|'], '', 'v1.safetensors']);
  rowsOf(box)[2].dispatch('click');
  assert.equal(field(node, 'vae_name').value, 'sdxl.safetensors');
});

test('closing the list stops its request for the kinds, and removing the node stops them all', async () => {
  const { pack, node, asked } = await waitingKinds();
  openField(pack, node, 'vae_name');
  pack.closePopover();
  assert.deepEqual(asked.map(({ signal }) => signal.aborted), [false, false, true]);
  openField(pack, node, 'clip_name');
  pack.remove(node);
  assert.deepEqual(asked.map(({ signal }) => signal.aborted), [true, true, true, true]);
  asked.forEach(({ answer }) => answer());
  await settle();
  assert.equal(pillOf(node, 'clip_name'), '');
});
