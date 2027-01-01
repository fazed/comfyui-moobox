import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as addcharacterstate from '../web/addcharacterstate.js';
import * as animastate from '../web/animastate.js';
import * as characterstate from '../web/characterstate.js';
import * as loaderstate from '../web/loaderstate.js';
import { managerAppUrl } from '../web/modernui.js';
import * as previewstate from '../web/previewstate.js';
import * as stackstate from '../web/stackstate.js';
import * as state from '../web/state.js';
import { all, attached, createDocument, find } from './dom_support.mjs';

const MIRA = 'a'.repeat(32), ANN = 'b'.repeat(32), COVER = 'c'.repeat(64);
const file = (filename, type = 'output', subfolder = '') => ({ filename, subfolder, type });
const ROWS = [
  { id: ANN, name: 'Ann', pinned: false, outfits: 0, loras: 0, missing: 0, cover: null },
  { id: MIRA, name: 'Mira', pinned: true, outfits: 2, loras: 1, missing: 0, cover: { id: COVER, nsfw_level: 8 } },
];
const DETAILS = {
  [MIRA]: { id: MIRA, name: 'Mira', revision: 4, outfits: [{ id: 'rain', name: 'Raincoat' }, { id: 'gala', name: 'Gala' }], default_outfit: 'gala' },
  [ANN]: { id: ANN, name: 'Ann', revision: 1, outfits: [], default_outfit: '' },
};
const answer = (body, status = 200) => ({ ok: status < 400, status, json: async () => body, blob: async () => new Blob(['picture']) });
const settle = async () => { for (let turn = 0; turn < 6; turn++) await new Promise((resolve) => setTimeout(resolve, 0)); };
const labelled = (root, name) => all(root).find((el) => el.attributes['aria-label'] === name);

// `respond(path, options)` may answer a request itself; without an answer the library above does.
async function harness({ manager = true, settings = {}, respond = () => undefined } = {}) {
  const requests = [], toasts = [], extensions = {}, frames = new Map();
  let frame = 0;
  const document = createDocument();
  const canvas = document.createElement('canvas');
  const app = {
    canvas: { canvas }, nodeOutputs: {}, extensionManager: { toast: { add: (toast) => toasts.push(toast) } },
    registerExtension: (value) => { extensions[value.name] = value; },
  };
  const context = vm.createContext({
    document, window: {}, URL, URLSearchParams, AbortController, FormData, Node: { DOCUMENT_POSITION_PRECEDING: 2, DOCUMENT_POSITION_FOLLOWING: 4 }, queueMicrotask, console,
    requestAnimationFrame: (run) => { frames.set(++frame, run); return frame; }, cancelAnimationFrame: (id) => frames.delete(id),
  });
  const synthetic = (exports) => new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
  }, { context });
  const library = (path, options) => {
    if (path === '/lm/settings') return answer({ settings });
    if (path === '/lm/characters') return answer({ characters: ROWS });
    if (path.startsWith('/view?')) return answer({});
    const id = path.split('/')[3];
    return options?.method === 'POST' ? answer({ character: DETAILS[id], errors: [], added: ['x'] }) : answer({ character: DETAILS[id] });
  };
  const modules = {
    '../../scripts/app.js': { app },
    '../../scripts/api.js': { api: {
      apiURL: (path) => `/prefix${path}`,
      async fetchApi(path, options) {
        requests.push({ path, options });
        return (await respond(path, options)) ?? library(path, options);
      },
    } },
    './bridge.js': { managerAvailable: async () => manager, managerFound: () => manager, registerLoraHandler() {} },
    './icons.js': { glyph: () => document.createElement('svg') }, './launcher.js': { followButtonSetting() {}, openManagerLink() {} }, './modernui.js': { managerAppUrl },
    './addcharacterstate.js': addcharacterstate, './animastate.js': animastate, './characterstate.js': characterstate, './loaderstate.js': loaderstate, './previewstate.js': previewstate,
    './stackstate.js': stackstate, './state.js': state, './styles.js': {}, './textfield.js': { closeEditor() {}, textField: (area) => area },
  };
  for (const name of ['animafit.js', 'widgets.js', 'loaders.js', 'librarywidget.js', 'character.js', 'addcharacter.js', 'preview.js']) {
    const module = new vm.SourceTextModule(await readFile(new URL(`../web/${name}`, import.meta.url), 'utf8'), {
      context, initializeImportMeta: (meta) => { meta.url = `http://127.0.0.1:8188/extensions/comfyui-moobox/${name}`; },
    });
    await module.link((specifier) => (modules[specifier] instanceof vm.Module ? modules[specifier] : synthetic(modules[specifier])));
    await module.evaluate();
    modules[`./${name}`] = module;
  }
  const node = { id: 7, title: 'Save', graph: { isRootGraph: true } };
  const menu = (target = node) => [...extensions['MooBox.AddToCharacter'].getNodeMenuItems(target)];
  const open = async (images = [file('one.png')], target = node) => {
    app.nodeOutputs[previewstate.outputKey(target)] = { images };
    menu(target)[0].callback();
    await settle();
  };
  const choose = async (name) => { labelled(document.body, `Choose ${name}`).click(); await settle(); };
  const selects = () => find(document.body, (el) => el.tagName === 'select');
  const addButton = () => labelled(document.body, 'Add the picture to the character');
  const status = () => all(document.body).find((el) => el.attributes.role === 'status').textContent;
  const uploads = () => requests.filter(({ options }) => options?.method === 'POST');
  const isOpen = () => document.body.children.length > 0;
  return { app, canvas, document, node, menu, open, choose, selects, addButton, status, uploads, isOpen, requests, toasts, frames, extensions, widgets: modules['./widgets.js'].namespace };
}

test('the entry shows for still pictures of the last run, in the root graph and in a subgraph', async () => {
  const { app, menu, node } = await harness();
  const shows = (output, target = node) => { app.nodeOutputs = { [previewstate.outputKey(target)]: output }; return menu(target).map((item) => item.content); };
  const entry = ['Add to character…'];
  assert.deepEqual(shows({ images: [file('a.png')] }), entry);
  assert.deepEqual(shows({ previews: [{ name: 'a.png', subfolder: '', type: 'temp' }] }), entry);
  assert.deepEqual(shows({ images: [file('a.webp')], animated: [false] }), entry);
  const inner = { id: 3, graph: { isRootGraph: false, id: 'sub' } };
  assert.deepEqual(shows({ images: [file('a.png')] }, inner), entry);
  for (const output of [undefined, {}, { images: [] }, { images: [file('a.webp')], animated: [true] }, { images: [file('a.mp4')] }, { images: [null, {}] }]) assert.deepEqual(shows(output), []);
  assert.deepEqual(menu({ id: 9, graph: null }), []);
});

test('without the manager there is no entry', async () => {
  const { app, menu } = await harness({ manager: false });
  app.nodeOutputs[7] = { images: [file('a.png')] };
  assert.deepEqual(menu(), []);
});

test('the shown picture is the enlarged one of the node; an index of an earlier run counts as none', () => {
  const output = { images: [file('a.png'), file('b.png'), file('c.png', 'output', 'x')] };
  const shown = (node, from = output) => addcharacterstate.lastPictures(node, from).shown;
  const src = (name, subfolder = '') => ({ src: `http://127.0.0.1/api/view?filename=${name}&type=output&subfolder=${subfolder}&rand=0.5` });
  const classic = [src('a.png'), src('b.png'), src('c.png', 'x')];
  assert.equal(shown({ imgs: classic, imageIndex: 2 }), 2);
  assert.equal(shown({ imgs: classic, imageIndex: null }), -1);
  assert.equal(shown({ imgs: [src('b.png')], imageIndex: 1 }), 1, 'Nodes 2.0 keeps only the enlarged picture');
  assert.equal(shown({ imgs: [src('old.png')], imageIndex: 1 }), -1);
  assert.equal(shown({}), -1);
  assert.equal(shown({}, { images: [file('a.png')] }), 0);
  assert.equal(shown({ enlargedImage: () => 1 }, { previews: [{ name: 'a.png' }, { name: 'b.png' }] }), 1);
});

test('the list has pinned characters first, blurs a mature cover and filters by name', async () => {
  const { open, document } = await harness({ settings: { blur_mature_content: true } });
  await open();
  const rows = () => find(document.body, (el) => el.attributes.role === 'option' && !el.hidden);
  assert.deepEqual(rows().map((row) => row.title), ['Choose Mira', 'Choose Ann']);
  const [mira, ann] = rows().map((row) => row.children[0]);
  assert.equal(mira.src, `/prefix/lm/characters/${MIRA}/images/${COVER}?thumb=1`);
  assert.deepEqual([mira, ann].map((cover) => cover.classList.contains('mb-mature')), [true, false]);
  const input = labelled(document.body, 'Filter characters');
  input.value = 'an';
  input.dispatch('input');
  assert.deepEqual(rows().map((row) => row.title), ['Choose Ann']);
  input.dispatch('keydown', { key: 'ArrowDown', preventDefault() {} });
  assert.equal(rows()[0].attributes['aria-selected'], 'true');
  input.value = 'zzz';
  input.dispatch('input');
  assert.ok(find(document.body, (el) => el.textContent === 'No characters match.' && !el.hidden).length);
});

test('the outfit follows the role until the user chooses one', async () => {
  const { open, choose, selects } = await harness();
  await open();
  const [role, outfit] = selects();
  const pick = (select, value) => { select.value = value; select.dispatch('change'); };
  assert.deepEqual(role.children.map((option) => [option.value, option.textContent]), [['sheet', 'Character sheet'], ['face', 'Face'], ['full_body', 'Full body'], ['other', 'Other']]);
  assert.equal(outfit.disabled, true);
  await choose('Mira');
  assert.deepEqual(outfit.children.map((option) => option.textContent), ['No outfit', 'Raincoat', 'Gala']);
  assert.deepEqual([role.value, outfit.value, outfit.disabled], ['other', 'gala', false]);
  for (const [value, expected] of [['sheet', ''], ['full_body', 'gala'], ['face', '']]) { pick(role, value); assert.equal(outfit.value, expected); }
  pick(outfit, 'rain');
  pick(role, 'full_body');
  assert.equal(outfit.value, 'rain');
  await choose('Ann');
  assert.deepEqual([outfit.value, outfit.disabled], ['', true]);
});

test('Add uploads the original picture with a fresh revision, closes and tells it', async () => {
  const { open, choose, addButton, uploads, requests, toasts, isOpen, document, canvas, selects } = await harness();
  await open([file('one.png', 'output', 'day 1')]);
  assert.equal(addButton().disabled, true);
  await choose('Mira');
  selects()[0].value = 'sheet';
  selects()[0].dispatch('change');
  const start = requests.length;
  addButton().click();
  addButton().click();
  await settle();
  assert.deepEqual(requests.slice(start).map(({ path }) => path), ['/view?filename=one.png&subfolder=day+1&type=output', `/lm/characters/${MIRA}`, `/lm/characters/${MIRA}/images`], 'a double click adds once');
  const { body, headers } = uploads()[0].options;
  assert.deepEqual(['revision', 'role', 'outfit'].map((key) => body.get(key)), ['4', 'sheet', '']);
  assert.equal(body.get('files').name, 'one.png');
  assert.equal(await body.get('files').text(), 'picture');
  assert.equal(headers['X-LM-Client'], 'moobox-canvas', 'the manager refuses a POST over plain http without it');
  assert.deepEqual(toasts.map(({ severity, summary }) => [severity, summary]), [['success', 'Added to Mira.']]);
  assert.equal(isOpen(), false);
  assert.equal(document.activeElement, canvas);
});

test('with several pictures and none enlarged the user picks one first', async () => {
  const { open, choose, addButton, uploads, document } = await harness();
  await open([file('one.png'), file('two.png')]);
  await choose('Ann');
  assert.equal(addButton().disabled, true);
  labelled(document.body, 'Picture 2').click();
  assert.equal(addButton().disabled, false);
  assert.deepEqual([1, 2].map((number) => labelled(document.body, `Picture ${number}`).attributes['aria-pressed']), ['false', 'true']);
  addButton().click();
  await settle();
  assert.equal(uploads()[0].options.body.get('files').name, 'two.png');
});

test('a conflict reads the character again and tries once more, not more often', async () => {
  for (const conflicts of [1, 2]) {
    let revision = 4, left = conflicts;
    const { open, choose, addButton, uploads, status, isOpen } = await harness({ respond: (path, options) => {
      if (path === `/lm/characters/${MIRA}`) return answer({ character: { ...DETAILS[MIRA], revision: revision++ } });
      if (options?.method === 'POST' && left-- > 0) return answer({ error: 'The character was changed elsewhere.' }, 409);
    } });
    await open();
    await choose('Mira');
    addButton().click();
    await settle();
    assert.deepEqual(uploads().map(({ options }) => options.body.get('revision')), ['5', '6']);
    assert.equal(isOpen(), conflicts === 2);
    if (conflicts === 2) assert.equal(status(), 'The character was changed elsewhere.');
  }
});

test('what goes wrong is told in the dialog, and Add works again', async () => {
  const cases = [
    [(path) => path.startsWith('/view?') && answer({}, 404), /picture is gone.*Run the workflow again/],
    [(path) => path.startsWith('/view?') && answer({}, 500), /could not give the picture \(500\)/],
    [(path, options) => options?.method === 'POST' && answer({ character: DETAILS[MIRA], errors: ['one.png: this image is already in the character'], added: [] }), /already in the character/],
    [(path, options) => { if (options?.method === 'POST') throw new TypeError('Failed to fetch'); }, /No answer came/],
  ];
  for (const [fails, text] of cases) {
    let failing = true;
    const { open, choose, addButton, status, isOpen, toasts } = await harness({ respond: (path, options) => (failing && fails(path, options)) || undefined });
    await open();
    await choose('Mira');
    addButton().click();
    await settle();
    assert.match(status(), text);
    assert.deepEqual([isOpen(), toasts.length], [true, 0]);
    failing = false;
    addButton().click();
    await settle();
    assert.deepEqual([isOpen(), toasts.length], [false, 1]);
  }
});

test('closing during the upload aborts it and nothing is told afterwards', async () => {
  let finish;
  const { open, choose, addButton, uploads, document, toasts, isOpen, canvas } = await harness({ respond: (path, options) => (options?.method === 'POST' ? new Promise((resolve) => { finish = resolve; }) : undefined) });
  await open();
  await choose('Mira');
  addButton().click();
  await settle();
  const dialog = find(document.body, (el) => el.attributes.role === 'dialog')[0];
  let stopped = 0;
  dialog.dispatch('keydown', { key: 'Escape', preventDefault() {}, stopPropagation: () => { stopped++; } });
  assert.deepEqual([isOpen(), uploads()[0].options.signal.aborted, stopped, document.activeElement === canvas], [false, true, 1, true]);
  finish(answer({ character: DETAILS[MIRA], errors: [] }));
  await settle();
  assert.deepEqual(toasts, []);
});

test('one dialog at a time; removing the node closes it and leaves nothing behind', async () => {
  const { open, document, node, requests, isOpen, frames } = await harness();
  let removed = 0;
  const own = node.onRemoved = () => { removed++; };
  await open();
  await open();
  assert.equal(document.body.children.length, 1);
  const dialog = find(document.body, (el) => el.attributes.role === 'dialog')[0];
  dialog.dispatch('focusout', { relatedTarget: document.createElement('canvas') });
  assert.equal(frames.size, 1);
  node.onRemoved();
  assert.deepEqual([isOpen(), removed, node.onRemoved === own, frames.size, document.listeners.length, attached(document.body)], [false, 1, true, 0, 0, 0]);
  assert.ok(requests.filter(({ path }) => path === '/lm/characters').every(({ options }) => options.signal.aborted));
});

test('focus that a closing menu takes away comes back to the dialog', async () => {
  const { open, document, frames } = await harness();
  await open();
  const input = labelled(document.body, 'Filter characters');
  const dialog = find(document.body, (el) => el.attributes.role === 'dialog')[0];
  const outside = document.createElement('canvas');
  outside.focus();
  dialog.dispatch('focusout', { target: input, relatedTarget: outside });
  for (const run of frames.values()) run();
  assert.equal(document.activeElement, input);
});

test('an empty or failing library says so', async () => {
  for (const [reply, text] of [[() => answer({ characters: [] }), 'No characters yet. Make one in MooBox LM.'], [() => answer({}, 500), 'The characters of MooBox LM are unavailable.']]) {
    const { open, document } = await harness({ respond: (path) => (path === '/lm/characters' ? reply() : undefined) });
    await open();
    assert.ok(all(document.body).some((el) => el.textContent === text && !el.hidden));
  }
});

test('Preview Images tells which picture is enlarged', async () => {
  const { extensions, app, menu, document, addButton, choose } = await harness();
  const type = { prototype: {} };
  extensions['MooBox.PreviewImages'].beforeRegisterNodeDef(type, { name: 'MooBoxPreviewImages' });
  let root;
  const node = Object.assign(Object.create(type.prototype), { id: 7, size: [1, 1], graph: { isRootGraph: true }, setSize() {}, addDOMWidget: (name, kind, element) => { root = element; } });
  node.onNodeCreated();
  const previews = ['a.png', 'b.png'].map((name) => ({ name, subfolder: '', type: 'temp' }));
  app.nodeOutputs[7] = { previews };
  node.onExecuted({ previews });
  assert.equal(node.enlargedImage(), -1);
  assert.equal(labelled(root, 'Image 2').children[0].src, '/prefix/view?filename=b.png&subfolder=&type=temp&preview=webp%3B80');
  labelled(root, 'Image 2').click();
  menu(node)[0].callback();
  await settle();
  await choose('Ann');
  assert.equal(labelled(document.body, 'Picture 2').attributes['aria-pressed'], 'true');
  assert.equal(addButton().disabled, false);
});

test('Tab in a dialog stops at its lists too', async () => {
  const { widgets, document } = await harness();
  const control = () => Object.assign(document.createElement('select'), { tabIndex: 0, getClientRects: () => [1] });
  const [role, outfit] = [control(), control()];
  role.compareDocumentPosition = () => 4;
  document.activeElement = role;
  const dialog = { querySelectorAll: (selector) => (selector.includes('select') ? [outfit] : []) };
  widgets.keepTab(dialog, { key: 'Tab', preventDefault() { assert.fail('the next list is skipped'); } });
});
