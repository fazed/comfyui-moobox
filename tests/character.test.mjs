import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import { promptWidget, usageBody } from '../web/bridgestate.js';
import { managerAppUrl } from '../web/modernui.js';
import * as animastate from '../web/animastate.js';
import * as characterstate from '../web/characterstate.js';
import * as loaderstate from '../web/loaderstate.js';
import * as previewstate from '../web/previewstate.js';
import * as stackstate from '../web/stackstate.js';
import * as state from '../web/state.js';
import { all, createDocument, find } from './dom_support.mjs';

const NO_WORDS = { build_tags: '', build_text: '', base_tags: '', base_text: '' };
const WORDS = { build_tags: 'wide hips', build_text: 'The body has wide hips.', base_tags: 'nude', base_text: 'The character is nude.' };
const EMPTY = { id: '', name: '', revision: 0, outfit: '', cover: null, face: '', body: '', description: '', negative: '', ...NO_WORDS, outfits: [], loras: [], images: [] };
const ID = 'a'.repeat(32), OTHER = 'b'.repeat(32), FRONT = 'c'.repeat(64), SIDE = 'd'.repeat(64);
const RAIN = { id: '11111111', name: 'Raincoat', tags: 'yellow raincoat, boots', description: 'She wears a raincoat.' };
const GALA = { id: '22222222', name: 'Gala', tags: 'evening gown', description: '' };
const SNAPSHOT = {
  id: ID, name: 'Mira', revision: 2, outfit: RAIN.id, cover: { id: FRONT, nsfw_level: 1 }, face: 'red hair, green eyes', body: 'tall', description: 'A tall woman.', negative: 'hat', ...NO_WORDS,
  outfits: [RAIN, GALA],
  loras: [{ name: 'people/mira.safetensors', strength: 0.8, clipStrength: 0.5, active: true }, { name: 'gone.safetensors', strength: 1, clipStrength: 1, active: false }],
  images: [{ id: FRONT, role: 'face', outfit: '', nsfw_level: 1 }],
};
// The answer of GET /lm/characters/{id}, with the keys a workflow must not get.
const character = (extra = {}) => ({
  id: ID, name: 'Mira', revision: 3, created: 1, modified: 2, pinned: true, tags: ['private label'], notes: 'private note', face: 'red hair', body: 'tall', description: 'A tall woman.', negative: 'hat',
  outfits: [{ ...RAIN, extra: 1 }, GALA], default_outfit: GALA.id,
  loras: [
    { sha256: 'e'.repeat(64), name: 'people/mira.safetensors', current_name: 'moved/mira.safetensors', strength: 0.7, clip_strength: 0.7, active: true, missing: false, selection: { groups: [{ text: 'a', active: false, items: [{ text: 'a', active: true }] }] } },
    { sha256: '', name: 'gone.safetensors', current_name: null, strength: 1, clip_strength: 1, active: false, missing: true },
  ],
  images: [{ id: FRONT, role: 'face', outfit: '', nsfw_level: 1, width: 8, height: 8, size: 9 }, { id: SIDE, role: 'sheet', outfit: RAIN.id, nsfw_level: 8, width: 8, height: 8, size: 9 }],
  cover: SIDE, missing: 1, text: {}, ...extra,
});
const answer = (body, status = 200) => ({ ok: status < 400, status, json: async () => body });
const settle = async () => { for (let turn = 0; turn < 4; turn++) await new Promise((resolve) => setTimeout(resolve, 0)); };
const texts = (root) => all(root).map((el) => el.textContent).filter((text) => typeof text === 'string' && text);
const labelled = (root, name) => all(root).find((el) => el.attributes['aria-label'] === name);
const classed = (root, name) => find(root, (el) => el.classList.contains(name));
const change = (select, value) => { select.value = value; select.dispatch('change'); };

// `library(path, options)` answers the requests under /lm/characters; /lm/settings gives `settings`.
async function harness(library = async () => { throw new Error('no requests expected'); }, { manager = true, settings = {} } = {}) {
  const requests = [], canvasEvents = [], extensions = {};
  const document = createDocument();
  const context = vm.createContext({ document, window: { innerWidth: 1200, innerHeight: 800 }, URL, AbortController, queueMicrotask, console });
  const synthetic = (exports) => new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
  }, { context });
  let found = false;
  const modules = {
    '../../scripts/app.js': { app: {
      canvas: { emitBeforeChange: () => canvasEvents.push('before'), emitAfterChange: () => canvasEvents.push('after') },
      registerExtension: (value) => { extensions[value.name] = value; }, nodeOutputs: {},
    } },
    '../../scripts/api.js': { api: {
      apiURL: (path) => `/prefix${path}`,
      async fetchApi(path, options) {
        if (path === '/moobox-lora/fit') return answer({}, 500);
        requests.push({ path, signal: options?.signal });
        return path === '/lm/settings' ? answer({ settings }) : library(path, options);
      },
    } },
    './bridge.js': { managerAvailable: async () => (found = manager), managerFound: () => found, registerLoraHandler() {} },
    './icons.js': { glyph: () => document.createElement('svg') },
    './launcher.js': { followButtonSetting: (link) => { link.followsSetting = true; }, openManagerLink() {} },
    './modernui.js': { managerAppUrl }, './animastate.js': animastate, './characterstate.js': characterstate, './loaderstate.js': loaderstate,
    './previewstate.js': previewstate, './stackstate.js': stackstate, './state.js': state, './styles.js': {}, './textfield.js': { closeEditor() {}, textField: (area) => area },
  };
  for (const file of ['animafit.js', 'widgets.js', 'loaders.js', 'librarywidget.js', 'character.js']) {
    const module = new vm.SourceTextModule(await readFile(new URL(`../web/${file}`, import.meta.url), 'utf8'), {
      context, initializeImportMeta: (meta) => { meta.url = `http://127.0.0.1:8188/extensions/comfyui-moobox/${file}`; },
    });
    await module.link((specifier) => (modules[specifier] instanceof vm.Module ? modules[specifier] : synthetic(modules[specifier])));
    await module.evaluate();
    modules[`./${file}`] = module;
  }
  const type = { prototype: {} };
  extensions['MooBox.Character'].beforeRegisterNodeDef(type, { name: 'MooBoxCharacter' });
  const node = {
    widgets: [], size: [200, 100],
    setSize(size) { this.size = size; },
    addDOMWidget(name, kind, element, options) {
      const widget = { name, element, options };
      Object.defineProperty(widget, 'value', { get: options.getValue, set: options.setValue });
      this.widgets.push(widget);
      return widget;
    },
  };
  const { widget } = extensions['MooBox.Character'].getCustomWidgets().MOOBOX_CHARACTER_DATA(node, 'character_data');
  type.prototype.onNodeCreated.call(node);
  const configure = (value) => { widget.value = JSON.stringify(value); type.prototype.onConfigure.call(node); };
  const saved = () => JSON.parse(widget.serializeValue());
  const cover = () => classed(widget.element, 'mb-character-cover')[0];
  const select = () => all(widget.element).find((el) => el.tagName === 'select');
  return { node, widget, type, document, requests, canvasEvents, configure, saved, cover, select };
}

test('a saved value is read with every key of the contract, and anything else gives the empty character', () => {
  assert.deepEqual(characterstate.readCharacter(JSON.stringify(SNAPSHOT)), SNAPSHOT);
  for (const value of [undefined, '', '{broken', '[]', 'null', '{"outfits":5,"loras":{},"images":"x","cover":[],"face":3}']) assert.deepEqual(characterstate.readCharacter(value), EMPTY);
  assert.equal(characterstate.readCharacter({ ...SNAPSHOT, outfit: 'unknown' }).outfit, '');
});

test('a snapshot holds only the keys of the contract: no notes, labels or image data', () => {
  const { snapshot, note } = characterstate.takeCharacter(character(), EMPTY);
  assert.deepEqual(snapshot, {
    id: ID, name: 'Mira', revision: 3, outfit: GALA.id, cover: { id: SIDE, nsfw_level: 8 }, face: 'red hair', body: 'tall', description: 'A tall woman.', negative: 'hat', ...NO_WORDS, outfits: [RAIN, GALA],
    loras: [{ name: 'moved/mira.safetensors', strength: 0.7, clipStrength: 0.7, active: true, selection: character().loras[0].selection }, { name: 'gone.safetensors', strength: 1, clipStrength: 1, active: false }],
    images: [{ id: FRONT, role: 'face', outfit: '', nsfw_level: 1 }, { id: SIDE, role: 'sheet', outfit: RAIN.id, nsfw_level: 8 }],
  });
  assert.equal(note, '');
  assert.ok(!JSON.stringify(snapshot).includes('private'));
  assert.equal(characterstate.takeCharacter(character({ cover: '' }), EMPTY).snapshot.cover, null);
});

test('the words of the build and the base go into the copy as MooBox LM made them, not the measures', () => {
  const { snapshot } = characterstate.takeCharacter(character({ words: WORDS, proportions: { figure: 'female', measures: { hips: 'wide' } }, palette: { hair: '#aa0000' }, base: 'nude' }), EMPTY);
  assert.deepEqual([snapshot.build_tags, snapshot.build_text, snapshot.base_tags, snapshot.base_text], Object.values(WORDS));
  assert.ok(!('proportions' in snapshot) && !('palette' in snapshot) && !('base' in snapshot));
  assert.deepEqual(characterstate.readCharacter(JSON.stringify(snapshot)), snapshot);
  assert.deepEqual(characterstate.readCharacter({ ...SNAPSHOT, build_tags: 3, base_tags: ['nude'] }), SNAPSHOT);
});

test('without an outfit the node shows and sends the base, with an outfit it does not', () => {
  const state = { ...SNAPSHOT, ...WORDS, outfit: '' };
  assert.deepEqual(characterstate.tagParts(state).map(({ label, tags }) => `${label}: ${tags}`), ['Face: red hair, green eyes', 'Body: tall', 'Build: wide hips', 'Base: nude']);
  assert.deepEqual(characterstate.promptTexts(state), ['red hair, green eyes', 'tall', 'wide hips', 'nude', 'A tall woman.', 'The body has wide hips.', 'The character is nude.', 'hat']);
  const worn = { ...state, outfit: RAIN.id };
  assert.deepEqual(characterstate.tagParts(worn).map(({ label }) => label), ['Face', 'Body', 'Build', 'Outfit']);
  assert.ok(!characterstate.promptTexts(worn).some((text) => text.includes('nude')));
  assert.deepEqual([characterstate.bareLabel(state), characterstate.bareLabel(SNAPSHOT)], ['No outfit (nude)', 'No outfit']);
});

test('the same character keeps its outfit, another one starts at its default', () => {
  const take = (extra, outfit, id = ID) => { const { snapshot, note } = characterstate.takeCharacter(character(extra), { ...SNAPSHOT, id, outfit }); return [snapshot.outfit, note]; };
  assert.deepEqual(take({}, RAIN.id), [RAIN.id, '']);
  assert.deepEqual(take({}, ''), ['', '']);
  assert.deepEqual(take({}, RAIN.id, OTHER), [GALA.id, '']);
  assert.deepEqual(take({ outfits: [GALA] }, RAIN.id), [GALA.id, 'The outfit Raincoat is gone; the default outfit Gala is chosen now.']);
  assert.deepEqual(take({ outfits: [GALA], default_outfit: '' }, RAIN.id), ['', 'The outfit Raincoat is gone; no outfit is chosen now.']);
});

test('list rows put pinned characters first and a mature cover follows both settings', () => {
  const rows = characterstate.characterRows([{ id: '1', name: 'Ann', outfits: 1, loras: 0, missing: 0, cover: null }, { id: '2', name: 'Bea', pinned: true, outfits: 2, loras: 1, missing: 1, cover: { id: FRONT, nsfw_level: 4 } }]);
  assert.deepEqual(rows.map((row) => [row.name, row.detail]), [['Bea', '2 outfits, 1 LoRA, 1 missing'], ['Ann', '1 outfit, 0 LoRAs']]);
  const shown = (settings, level) => characterstate.coverBlurred(state.nsfwPolicy(settings), { id: FRONT, nsfw_level: level });
  assert.deepEqual([shown({}, 8), shown({ blur_mature_content: true }, 8), shown({ show_only_sfw: true }, 8), shown({ blur_mature_content: true }, 2)], [false, true, true, false]);
  assert.equal(characterstate.coverBlurred(state.nsfwPolicy({ blur_mature_content: true }), null), false);
});

test('the saved copy shows its tags and LoRAs, and is serialised unchanged', async () => {
  const { widget, configure, saved, node } = await harness(async () => answer({ character: character({ revision: 2 }) }));
  configure(SNAPSHOT);
  await settle();
  assert.deepEqual(saved(), SNAPSHOT);
  const shown = texts(widget.element);
  for (const text of ['Mira', 'Face', 'red hair, green eyes', 'Body', 'tall', 'yellow raincoat, boots', 'mira', '0.8 / 0.5', 'off', 'missing']) assert.ok(shown.includes(text), text);
  assert.ok(!shown.includes('changed in library'));
  assert.ok(node.size[0] >= 320);
  assert.equal(widget.options.getMinHeight(), 150, 'no larger than that of Load LoRA Stack, so small saved nodes keep their size');
  widget.value = '{broken';
  assert.deepEqual(saved(), EMPTY);
  widget.onRemove();
});

test('without the manager the copy works, the outfit can change and nothing under /lm/ is asked', async () => {
  const { widget, configure, saved, requests, canvasEvents, cover, select } = await harness(undefined, { manager: false });
  configure(SNAPSHOT);
  await settle();
  configure(SNAPSHOT);
  await settle();
  assert.equal(labelled(widget.element, 'Choose a character'), undefined);
  assert.equal(all(widget.element).find((el) => el.tagName === 'a'), undefined);
  assert.ok(texts(widget.element).includes('MooBox LM is off; the saved copy is used.'));
  assert.equal(cover().dataset.empty, 'true');
  assert.match(cover().src, /^data:/);
  assert.deepEqual(select().children.map((option) => [option.value, option.textContent]), [['', 'No outfit'], [RAIN.id, 'Raincoat'], [GALA.id, 'Gala']]);
  assert.equal(select().value, RAIN.id);
  change(select(), '');
  assert.deepEqual(canvasEvents, ['before', 'after']);
  assert.deepEqual(saved(), { ...SNAPSHOT, outfit: '' });
  assert.ok(!texts(widget.element).includes('yellow raincoat, boots'));
  change(select(), GALA.id);
  assert.ok(texts(widget.element).includes('evening gown'));
  assert.equal(canvasEvents.length, 4);
  assert.deepEqual(requests, []);
  widget.onRemove();
});

test('loading compares revisions without changing the copy; Edit opens the character', async () => {
  const { widget, configure, saved, requests, canvasEvents } = await harness(async () => answer({ character: character() }));
  configure(SNAPSHOT);
  await settle();
  assert.deepEqual(requests.map((item) => item.path).filter((path) => path !== '/lm/settings'), [`/lm/characters/${ID}`]);
  assert.deepEqual([saved(), canvasEvents], [SNAPSHOT, []]);
  assert.ok(texts(widget.element).includes('changed in library'));
  const edit = labelled(widget.element, 'Edit Mira in MooBox LM');
  assert.equal(edit.href, `http://127.0.0.1:8188/lm-ui/characters?open=${ID}`);
  assert.equal(edit.followsSetting, true);
  widget.onRemove();
});

test('Refresh is one undo step, keeps the outfit and says when it is gone', async () => {
  let reply = character();
  const { widget, configure, saved, canvasEvents, select } = await harness(async () => answer({ character: reply }));
  configure(SNAPSHOT);
  await settle();
  const refresh = async () => { labelled(widget.element, 'Refresh from MooBox LM').click(); await settle(); };
  await refresh();
  assert.deepEqual(canvasEvents, ['before', 'after']);
  assert.deepEqual([saved().revision, saved().outfit, saved().face], [3, RAIN.id, 'red hair']);
  assert.ok(texts(widget.element).includes('Refreshed Mira from MooBox LM.'));
  assert.ok(!texts(widget.element).includes('changed in library'));
  change(select(), '');
  await refresh();
  assert.equal(saved().outfit, '');
  change(select(), RAIN.id);
  reply = character({ outfits: [GALA] });
  await refresh();
  assert.equal(saved().outfit, GALA.id);
  assert.ok(texts(widget.element).includes('Refreshed Mira from MooBox LM. The outfit Raincoat is gone; the default outfit Gala is chosen now.'));
  widget.onRemove();
});

test('a deleted character or a failing manager keeps the copy', async () => {
  let reply = async () => answer({}, 404);
  const { widget, configure, saved, canvasEvents } = await harness(() => reply());
  configure(SNAPSHOT);
  await settle();
  assert.ok(texts(widget.element).includes('not in library'));
  labelled(widget.element, 'Refresh from MooBox LM').click();
  await settle();
  assert.ok(texts(widget.element).includes('This character is no longer in MooBox LM; the saved copy stays.'));
  reply = async () => { throw new Error('offline'); };
  labelled(widget.element, 'Refresh from MooBox LM').click();
  await settle();
  assert.ok(texts(widget.element).includes('MooBox LM did not answer; the saved copy is used.'));
  assert.deepEqual([saved(), canvasEvents], [SNAPSHOT, []]);
  widget.onRemove();
});

test('the chooser shows small covers and a pick starts at the default outfit, without a "used" call', async () => {
  const summaries = [
    { id: ID, name: 'Mira', pinned: false, outfits: 2, loras: 2, missing: 1, cover: null },
    { id: OTHER, name: 'Nora', pinned: true, outfits: 1, loras: 0, missing: 0, cover: { id: SIDE, nsfw_level: 8 } },
  ];
  const { widget, configure, saved, document, requests, canvasEvents, cover } = await harness(async (path) => answer(path === '/lm/characters' ? { characters: summaries }
    : { character: path.endsWith(OTHER) ? character({ id: OTHER, name: 'Nora' }) : character({ revision: 2 }) }), { settings: { blur_mature_content: true } });
  configure(SNAPSHOT);
  await settle();
  assert.equal(cover().classList.contains('mb-mature'), false);
  const choose = labelled(widget.element, 'Choose a character');
  choose.click();
  await settle();
  assert.equal(labelled(widget.element, 'Choose a character'), choose, 'the open list keeps its button');
  const choices = find(document.body, (el) => el.attributes.role === 'option');
  assert.deepEqual(choices.map((choice) => texts(choice).slice(0, 2)), [['Nora', '1 outfit, 0 LoRAs'], ['Mira', '2 outfits, 2 LoRAs, 1 missing']]);
  const thumbs = choices.map((choice) => classed(choice, 'mb-thumb')[0]);
  assert.equal(thumbs[0].src, `/prefix/lm/characters/${OTHER}/images/${SIDE}?thumb=1`);
  assert.deepEqual(thumbs.map((thumb) => thumb.classList.contains('mb-mature')), [true, false]);
  assert.equal(thumbs[1].dataset.empty, 'true');
  choices[0].click();
  await settle();
  assert.deepEqual([saved().id, saved().outfit], [OTHER, GALA.id]);
  assert.deepEqual(canvasEvents, ['before', 'after']);
  assert.equal(cover().src, `/prefix/lm/characters/${OTHER}/images/${SIDE}?thumb=1`);
  assert.equal(cover().classList.contains('mb-mature'), true);
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.length, 0);
  assert.ok(!requests.some((item) => item.path.endsWith('/used')));
  widget.onRemove();
});

test('a cover that fails shows an empty placeholder, and a next one is tried again', async () => {
  let reply = character({ revision: 2 });
  const { widget, configure, cover, select } = await harness(async () => answer({ character: reply }));
  configure(SNAPSHOT);
  await settle();
  const url = (image) => `/prefix/lm/characters/${ID}/images/${image}?thumb=1`;
  assert.equal(cover().src, url(FRONT));
  cover().dispatch('load');
  assert.equal(cover().dataset.empty, undefined);
  cover().dispatch('error');
  assert.equal(cover().dataset.empty, 'true');
  assert.match(cover().src, /^data:image\/gif/);
  const image = cover();
  change(select(), '');
  assert.equal(cover(), image);
  assert.match(cover().src, /^data:image\/gif/, 'another render does not ask for it again');
  reply = character();
  labelled(widget.element, 'Refresh from MooBox LM').click();
  await settle();
  assert.equal(cover().src, url(SIDE));
  widget.onRemove();
});

test('an answer about a character that is no longer in the node is aborted and ignored', async () => {
  const pending = [];
  const { widget, configure, saved, requests } = await harness((path) => new Promise((resolve) => pending.push(() => resolve(answer({ character: character() })))));
  configure(SNAPSHOT);
  await settle();
  labelled(widget.element, 'Refresh from MooBox LM').click();
  const [check, refresh] = requests.filter((item) => item.path !== '/lm/settings');
  assert.deepEqual([check.signal.aborted, refresh.signal.aborted], [true, false]);
  widget.value = JSON.stringify({ ...SNAPSHOT, id: OTHER, name: 'Nora' });
  assert.equal(refresh.signal.aborted, true);
  pending.forEach((resolve) => resolve());
  await settle();
  assert.equal(saved().name, 'Nora');
  assert.ok(!texts(widget.element).includes('changed in library'));
  widget.onRemove();
});

test('removing the node with the chooser open leaves no listener, popup or request behind', async () => {
  const pending = [];
  const { node, widget, type, configure, saved, document, requests } = await harness(() => new Promise((resolve) => pending.push(resolve)));
  configure(SNAPSHOT);
  await settle();
  labelled(widget.element, 'Choose a character').click();
  assert.equal(document.body.children.length, 1);
  assert.equal(document.listeners.length, 2);
  type.prototype.onRemoved.call(node);
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.length, 0);
  const asked = requests.filter((item) => item.path !== '/lm/settings');
  assert.deepEqual(asked.map((item) => [item.path, item.signal.aborted]), [[`/lm/characters/${ID}`, true], ['/lm/characters', true]]);
  pending.forEach((resolve) => resolve(answer({ character: character(), characters: [] })));
  await settle();
  assert.deepEqual(saved(), SNAPSHOT);
});

test('a character value written for an agent is what choosing it in the node would save', async () => {
  const { character: item, value } = JSON.parse(await readFile(new URL('./fixtures/agent_character_value.json', import.meta.url), 'utf8'));
  assert.deepEqual(characterstate.takeCharacter(item, characterstate.readCharacter('')).snapshot, value);
  assert.deepEqual(characterstate.readCharacter(JSON.stringify(value)), value);
  for (const outfit of ['', ...item.outfits.map(({ id }) => id)]) assert.deepEqual(characterstate.takeCharacter(item, { ...value, outfit }).snapshot, { ...value, outfit });
});

test('usage counts the LoRAs of a character only through its LORA_STACK output, and the embeddings of the chosen outfit', () => {
  const data = (extra = {}) => JSON.stringify({ ...SNAPSHOT, ...extra });
  const body = (inputs, character_data = data()) => usageBody('run', { '5:2': { class_type: 'MooBoxCharacter', inputs: { character_data } }, 9: { class_type: 'Any', inputs } });
  assert.deepEqual(body({ lora_stack: ['5:2', 1] }).loras, ['people/mira.safetensors']);
  for (const inputs of [{}, { character: ['5:2', 0], text: ['5:2', 2] }, { lora_stack: ['5', 1] }]) assert.deepEqual(body(inputs).loras, []);
  assert.deepEqual(body({ lora_stack: ['5:2', 1] }, 'not json').loras, []);
  const worn = data({ face: 'red hair, embedding:mira', outfits: [{ ...RAIN, tags: 'embedding:rain, boots' }, { ...GALA, tags: 'gown, embedding:gala' }] });
  assert.deepEqual(body({}, worn).embeddings, ['mira', 'rain']);
});

test('a Character node marked as prompt target never gets text written over its data', () => {
  assert.equal(promptWidget({ properties: { moobox_send: 'prompt' }, widgets: [{ name: 'character_data', value: '{}' }] }), null);
});

test('the parts of the choice show no loose comma and leave out empty parts', () => {
  const state = { face: 'red hair, freckles, ', body: ' , ', outfit: 'a', outfits: [{ id: 'a', tags: 'black jeans,' }] };
  assert.deepEqual(characterstate.tagParts(state), [{ label: 'Face', tags: 'red hair, freckles' }, { label: 'Outfit', tags: 'black jeans' }]);
});
