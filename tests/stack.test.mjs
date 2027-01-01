import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import { managerAppUrl } from '../web/modernui.js';
import * as animastate from '../web/animastate.js';
import * as previewstate from '../web/previewstate.js';
import * as stackstate from '../web/stackstate.js';
import * as state from '../web/state.js';

class Element extends EventTarget {
  children = [];
  attributes = {};
  dataset = {};
  style = {};
  classes = new Set();
  classList = {
    add: (...names) => names.forEach((name) => this.classes.add(name)),
    remove: (...names) => names.forEach((name) => this.classes.delete(name)),
    toggle: (name, force = !this.classes.has(name)) => { if (force) this.classes.add(name); else this.classes.delete(name); return force; },
    contains: (name) => this.classes.has(name),
  };
  append(...items) { items.forEach((item) => { item.parentNode = this; }); this.children.push(...items); }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((child) => child !== this); }
  getBoundingClientRect() { return { left: 0, right: 30, top: 0, bottom: 30 }; }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return this.attributes[name] ?? null; }
  click() { this.dispatchEvent(new Event('click')); }
  focus() { this.document.activeElement = this; }
  contains(target) { return this === target || this.children.some((child) => child.contains(target)); }
  querySelectorAll() { return []; }
  matches() { return false; }
}

const find = (root, predicate) => {
  if (predicate(root)) return root;
  for (const child of root.children || []) {
    const found = find(child, predicate);
    if (found) return found;
  }
};
const texts = (root) => [root.textContent, ...(root.children || []).flatMap(texts)].filter((text) => typeof text === 'string' && text);
const labelled = (root, name) => find(root, (el) => el.attributes?.['aria-label'] === name);
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

const SNAPSHOT = { id: 'a'.repeat(32), name: 'Portrait', revision: 2, loras: [
  { name: 'styles/film.safetensors', strength: 0.8, clipStrength: 0.5, active: true },
  { name: 'gone.safetensors', strength: 1, clipStrength: 1, active: false },
] };
const detail = (revision, extra = {}) => ({ stack: { id: SNAPSHOT.id, name: 'Portrait', revision, entries: [
  { name: 'styles/film.safetensors', current_name: 'moved/film.safetensors', strength: 0.7, clip_strength: 0.7, active: true, missing: false },
  { name: 'gone.safetensors', current_name: null, strength: 1, clip_strength: 1, active: false, missing: true },
], ...extra } });
const answer = (body, status = 200) => ({ ok: status < 400, status, json: async () => body });

// `fetchApi(path, options)` answers every request; `manager` is the answer of the manager probe.
// `fit` answers the requests for the size labels, which `requests` leaves out.
async function harness(fetchApi, manager = false, fit) {
  const requests = [];
  const listeners = new Set();
  const document = {
    head: new Element(),
    body: new Element(),
    createElement: (tag) => { const el = new Element(); el.tagName = tag.toUpperCase(); el.document = document; return el; },
    addEventListener: (type, listener) => listeners.add(listener),
    removeEventListener: (type, listener) => listeners.delete(listener),
  };
  const context = vm.createContext({ document, window: { innerWidth: 1200, innerHeight: 800 }, URL, AbortController, AbortSignal, Event, setTimeout, clearTimeout, queueMicrotask, console });
  const synthetic = (exports) => new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
  }, { context });
  let found = manager === true;
  const bridge = { managerAvailable: () => Promise.resolve(manager).then((value) => (found = value)), managerFound: () => found, registerLoraHandler() {} };
  const extensions = {};
  const canvasEvents = [];
  const canvas = { emitBeforeChange: () => canvasEvents.push('before'), emitAfterChange: () => canvasEvents.push('after') };
  const api = { fetchApi: (path, options) => { if (path === '/moobox-lora/fit') return Promise.resolve(fit ? fit(JSON.parse(options.body)) : { ok: false }); requests.push({ path, signal: options?.signal, ...(options?.method ? { method: options.method, headers: options.headers } : {}) }); return fetchApi(path, options); }, apiURL: (path) => path };
  const common = {
    '../../scripts/app.js': { app: { canvas, registerExtension: (value) => { extensions[value.name] = value; }, nodeOutputs: {} } },
    '../../scripts/api.js': { api },
    './bridge.js': bridge,
    './icons.js': { glyph: () => new Element() },
    './launcher.js': { followButtonSetting: (link) => { link.followsSetting = true; } },
    './state.js': state,
    './animastate.js': animastate,
    './previewstate.js': previewstate,
    './styles.js': {},
    './textfield.js': { closeEditor() {}, textField: (area) => area },
  };
  const load = async (file, mocks) => {
    const module = new vm.SourceTextModule(await readFile(new URL(`../web/${file}`, import.meta.url), 'utf8'), {
      context,
      initializeImportMeta: (meta) => { meta.url = `http://127.0.0.1:8188/extensions/comfyui-moobox/${file}`; },
    });
    await module.link((specifier) => mocks[specifier] instanceof vm.Module ? mocks[specifier] : synthetic(mocks[specifier]));
    await module.evaluate();
    return module;
  };
  common['./animafit.js'] = await load('animafit.js', common);
  const widgets = await load('widgets.js', { ...common, './stackstate.js': stackstate });
  const modules = { ...common, './widgets.js': widgets, './modernui.js': { managerAppUrl }, './stackstate.js': stackstate };
  modules['./librarywidget.js'] = await load('librarywidget.js', modules);
  await load('stack.js', modules);
  const extension = extensions['MooBox.LoraStack'];
  const type = { prototype: {} };
  extension.beforeRegisterNodeDef(type, { name: 'MooBoxLoraStackLoader' });
  let changes = 0;
  const node = {
    widgets: [],
    size: [200, 100],
    setSize(size) { this.size = size; },
    graph: { beforeChange() { changes++; }, afterChange() {} },
    addDOMWidget(name, kind, element, options) {
      const widget = { name, element, options };
      Object.defineProperty(widget, 'value', { get: options.getValue, set: options.setValue });
      this.widgets.push(widget);
      return widget;
    },
  };
  const { widget } = extension.getCustomWidgets().MOOBOX_LORASTACK(node, 'stack');
  type.prototype.onNodeCreated.call(node);
  // Loading a workflow sets the saved value, then calls onConfigure.
  const configure = (value) => { widget.value = JSON.stringify(value); type.prototype.onConfigure.call(node); };
  return { node, widget, type, configure, document, listeners, requests, canvasEvents, changes: () => changes };
}

test('the snapshot is restored after loading and serialised unchanged', async () => {
  const { widget, configure } = await harness(async () => { throw new Error('no requests expected'); });
  configure(SNAPSHOT);
  assert.deepEqual(JSON.parse(widget.serializeValue()), SNAPSHOT);
  const shown = texts(widget.element);
  for (const text of ['Portrait', 'film', 'styles', '0.8 / 0.5', 'gone', 'off']) assert.ok(shown.includes(text), text);
  widget.value = '{broken';
  assert.deepEqual(JSON.parse(widget.value), stackstate.EMPTY_STACK);
  widget.onRemove();
});

test('without the manager there is no chooser, no link and no request to /lm/', async () => {
  const { widget, configure, requests } = await harness(async () => { throw new Error('no requests expected'); }, false);
  configure(SNAPSHOT);
  await tick();
  configure(SNAPSHOT);
  await tick();
  assert.deepEqual(requests, []);
  assert.equal(labelled(widget.element, 'Choose a Preset Stack'), undefined);
  assert.equal(labelled(widget.element, 'Refresh from MooBox LM'), undefined);
  assert.equal(find(widget.element, (el) => el.tagName === 'A'), undefined);
  assert.ok(texts(widget.element).includes('MooBox LM is off; the saved copy is used.'));
  widget.onRemove();
});

test('loading compares revisions once and marks missing LoRAs without changing the snapshot', async () => {
  const { widget, configure, requests, changes } = await harness(async () => answer(detail(3)), true);
  configure(SNAPSHOT);
  await tick();
  assert.deepEqual(requests.map((item) => item.path), [`/lm/stacks/${SNAPSHOT.id}`]);
  assert.deepEqual(JSON.parse(widget.value), SNAPSHOT);
  assert.equal(changes(), 0);
  const shown = texts(widget.element);
  assert.ok(shown.includes('changed in library'));
  assert.ok(shown.includes('missing'));
  const edit = find(widget.element, (el) => el.tagName === 'A');
  assert.equal(edit.href, `http://127.0.0.1:8188/lm-ui/stacks?open=${SNAPSHOT.id}`);
  assert.equal(edit.rel, 'noopener noreferrer');
  assert.equal(edit.target, '_blank');
  assert.equal(edit.followsSetting, true);
  widget.onRemove();
});

test('Refresh replaces the snapshot as one undoable change and clears the badge', async () => {
  const { widget, configure, requests, canvasEvents, changes } = await harness(async () => answer(detail(3)), true);
  configure(SNAPSHOT);
  await tick();
  labelled(widget.element, 'Refresh from MooBox LM').click();
  await tick();
  // The check on load is not a use; the Refresh that took the stack into the node is, and says so once.
  assert.deepEqual(requests.map((item) => [item.method ?? 'GET', item.path]), [['GET', `/lm/stacks/${SNAPSHOT.id}`], ['GET', `/lm/stacks/${SNAPSHOT.id}`], ['POST', `/lm/stacks/${SNAPSHOT.id}/used`]]);
  assert.equal(requests[2].headers['X-LM-Client'], 'moobox-canvas');
  assert.equal(changes(), 1);
  assert.deepEqual(canvasEvents, ['before', 'after']);
  assert.deepEqual(JSON.parse(widget.value), { id: SNAPSHOT.id, name: 'Portrait', revision: 3, loras: [
    { name: 'moved/film.safetensors', strength: 0.7, clipStrength: 0.7, active: true },
    { name: 'gone.safetensors', strength: 1, clipStrength: 1, active: false },
  ] });
  assert.ok(!texts(widget.element).includes('changed in library'));
  assert.ok(texts(widget.element).includes('Refreshed Portrait from MooBox LM.'));
  widget.onRemove();
});

test('a deleted stack or a failing manager keeps the snapshot and shows a short note', async () => {
  let reply = () => answer({ success: false }, 404);
  const { widget, configure, changes, requests } = await harness(async () => reply(), true);
  configure(SNAPSHOT);
  await tick();
  assert.ok(texts(widget.element).includes('not in library'));
  labelled(widget.element, 'Refresh from MooBox LM').click();
  await tick();
  assert.deepEqual(JSON.parse(widget.value), SNAPSHOT);
  assert.equal(changes(), 0);
  assert.ok(requests.every((item) => !item.method));
  reply = () => { throw new Error('offline'); };
  labelled(widget.element, 'Refresh from MooBox LM').click();
  await tick();
  assert.deepEqual(JSON.parse(widget.value), SNAPSHOT);
  assert.ok(texts(widget.element).includes('MooBox LM did not answer; the saved copy is used.'));
  widget.onRemove();
});

test('a failing "used" call changes nothing in the node and shows no error', async () => {
  for (const failure of [() => { throw new Error('offline'); }, async () => { throw new Error('offline'); }, async () => answer({ success: false }, 403)]) {
    const { widget, configure, changes } = await harness((path, options) => options?.method === 'POST' ? failure() : Promise.resolve(answer(detail(3))), true);
    configure(SNAPSHOT);
    await tick();
    labelled(widget.element, 'Refresh from MooBox LM').click();
    await tick();
    await tick();
    assert.equal(changes(), 1);
    assert.equal(JSON.parse(widget.value).revision, 3);
    assert.ok(texts(widget.element).includes('Refreshed Portrait from MooBox LM.'));
    widget.onRemove();
  }
});

test('the chooser lists the stacks when opened and a pick loads one', async () => {
  const { widget, document, requests, listeners } = await harness(async (path) => path === '/lm/stacks'
    ? answer({ stacks: [{ id: SNAPSHOT.id, name: 'Portrait', count: 2, missing: 1, revision: 3 }] })
    : answer(detail(3)), true);
  await tick();
  assert.deepEqual(requests, []);
  labelled(widget.element, 'Choose a Preset Stack').click();
  await tick();
  assert.equal(listeners.size, 2);
  const choice = labelled(document.body, 'Use Portrait');
  assert.ok(texts(choice).includes('2 LoRAs, 1 missing'));
  choice.click();
  await tick();
  assert.deepEqual(requests.map((item) => item.path), ['/lm/stacks', `/lm/stacks/${SNAPSHOT.id}`, `/lm/stacks/${SNAPSHOT.id}/used`]);
  assert.equal(JSON.parse(widget.value).revision, 3);
  assert.equal(document.body.children.length, 0);
  assert.equal(listeners.size, 0);
  widget.onRemove();
});

test('removing the node with the chooser open leaves no listener, popup or request behind', async () => {
  const pending = [];
  const { node, widget, type, document, listeners, requests, configure } = await harness((path) => new Promise((resolve) => pending.push(resolve)), true);
  configure(SNAPSHOT);
  labelled(widget.element, 'Choose a Preset Stack').click();
  assert.equal(document.body.children.length, 1);
  assert.equal(listeners.size, 2);
  type.prototype.onRemoved.call(node);
  assert.equal(document.body.children.length, 0);
  assert.equal(listeners.size, 0);
  assert.ok(requests.length >= 2 && requests.every((item) => item.signal.aborted));
  pending.forEach((resolve) => resolve(answer(detail(9))));
  await tick();
  assert.deepEqual(JSON.parse(widget.value), SNAPSHOT);
});

test('the snapshot carries the word choices and the node counts the words they switch off', async () => {
  const selection = { groups: [
    { text: 'a, b', active: false, strength: 1, items: [{ text: 'a', active: true }, { text: 'b', active: true }] },
    { text: 'c, d', active: true, strength: 1, items: [{ text: 'c', active: false }, { text: 'd', active: true }] },
  ] };
  const stack = detail(3).stack;
  stack.entries[0].selection = selection;
  const snapshot = stackstate.snapshotOf(stack);
  assert.deepEqual(snapshot.loras.map((entry) => entry.selection), [selection, undefined]);
  assert.ok(!('selection' in snapshot.loras[1]));
  assert.equal(stackstate.wordsOff(snapshot.loras[0]), 3);
  assert.equal(stackstate.wordsOff(snapshot.loras[1]), 0);
  assert.equal(stackstate.wordsOff({ selection: { groups: [{ text: 'x', active: false, items: [] }] } }), 1);
  const { widget, configure } = await harness(async () => answer(detail(3)));
  configure(snapshot);
  assert.ok(texts(widget.element).includes('3 words off'));
  assert.deepEqual(JSON.parse(widget.value), snapshot);
  widget.onRemove();
});

test('stack state helpers', () => {
  assert.deepEqual(stackstate.readStack('{"id":5,"loras":[{"name":"a"},null,{"x":1}]}'), { id: '', name: '', revision: 0, loras: [{ name: 'a', strength: 1, clipStrength: 1, active: true }] });
  assert.deepEqual(stackstate.readStack('[]'), stackstate.EMPTY_STACK);
  const status = stackstate.libraryStatus(SNAPSHOT, detail(2).stack);
  assert.equal(status.changed, false);
  assert.equal(stackstate.isMissing(status, { name: 'GONE.safetensors' }), true);
  assert.equal(stackstate.isMissing(status, SNAPSHOT.loras[0]), false);
  assert.deepEqual(stackstate.libraryStatus(SNAPSHOT, null).gone, true);
  assert.equal(stackstate.strengthText({ strength: 1 }), '1');
  assert.equal(stackstate.strengthText({ strength: 0.8, clipStrength: 0.5 }), '0.8 / 0.5');
  assert.deepEqual(stackstate.stackRows([{ id: 'x', name: 'One', count: 1, missing: 0 }]), [{ id: 'x', name: 'One', missing: 0, detail: '1 LoRA' }]);
});

test('a stack in API format shows and sends its LoRAs with only a name and strength, and counts the words of a group without items', async () => {
  const { widget } = await harness(async () => { throw new Error('no requests expected'); });
  const selection = { groups: [{ text: 'pen lines, hatching', active: false }, { text: 'mono' }] };
  widget.value = JSON.stringify({ loras: [{ name: 'ink.safetensors', strength: 0.8 }, { name: 'film.safetensors', strength: 'much', selection }] });
  assert.ok(texts(widget.element).includes('0.8') && texts(widget.element).includes('2 words off'));
  assert.ok(!texts(widget.element).some((text) => /undefined|null|NaN/.test(text)));
  const sent = JSON.parse(widget.serializeValue());
  assert.deepEqual(sent.loras.map((entry) => [entry.strength, entry.clipStrength, entry.active]), [[0.8, 0.8, true], [1, 1, true]]);
  widget.onRemove();
});

test('a LoRA the library misses is not marked when ComfyUI finds its file in another folder', async () => {
  for (const [loras, hidden] of [[{}, false], [{ 'gone.safetensors': { file: 'moved/gone.safetensors', family: 'SDXL', size: null, fit: null } }, true]]) {
    const { widget, configure } = await harness(async () => answer(detail(2)), true, () => answer({ loras }));
    configure(SNAPSHOT);
    for (let turn = 0; turn < 5; turn++) await tick();
    assert.equal(find(widget.element, (el) => el.textContent === 'missing').hidden, hidden);
    widget.onRemove();
  }
});

test('the rows show the Anima size of their LoRA and the list takes the wheel', async () => {
  const asked = [];
  const { widget, configure } = await harness(async () => answer({}), false, (body) => {
    asked.push(body);
    return answer({ loras: { 'styles/film.safetensors': { family: 'Anima', size: '2B', exact: true, fit: null, applied: null, used: null, text_encoder: false }, 'gone.safetensors': { family: 'SDXL', size: null, fit: null } } });
  });
  configure(SNAPSHOT);
  for (let turn = 0; turn < 5; turn++) await tick();
  const rows = find(widget.element, (el) => el.className === 'mb-list mb-stack-list').children;
  assert.deepEqual(rows.map((row) => find(row, (el) => el.className?.endsWith('mb-no-clip')).hidden), [false, true]);
  assert.deepEqual(rows.map((row) => find(row, (el) => el.className === 'mb-fit')).map((el) => (el.hidden ? '' : el.textContent)), ['2B', '']);
  assert.deepEqual(asked, [{ names: ['gone.safetensors', 'styles/film.safetensors'], model_blocks: null, auto_remap: true }]);
  assert.equal(find(widget.element, (el) => el.textContent === 'missing'), undefined, 'only the library says missing here');
  assert.equal(widget.element.dataset.captureWheel, 'true');
  widget.onRemove();
});
