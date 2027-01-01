import assert from 'node:assert/strict';
import { readdir, readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as animastate from '../web/animastate.js';
import * as previewstate from '../web/previewstate.js';
import * as stackstate from '../web/stackstate.js';
import * as state from '../web/state.js';

class Element extends EventTarget {
  children = [];
  attributes = {};
  dataset = {};
  value = '';
  style = {};
  offsetHeight = 0;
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
  click() { this.dispatchEvent(new Event('click')); }
  focus() { this.document.activeElement = this; }
  scrollIntoView() {}
  matches(selector) { return selector === ':hover' && this.hovered === true; }
  contains(target) { return this === target || this.children.some((child) => child.contains(target)); }
  // Only the two selectors of widgets.js: the data-focus controls, or a list of tags.
  querySelectorAll(selector) {
    const tags = selector.split(', ').map((part) => part.replace('[href]', '').toUpperCase());
    return this.children.flatMap((child) => [...((selector === '[data-focus]' ? child.dataset.focus : tags.includes(child.tagName)) ? [child] : []), ...child.querySelectorAll(selector)]);
  }
  getClientRects() { return this.hidden || this.parentNode?.getClientRects().length === 0 ? [] : [{}]; }
  compareDocumentPosition(other) {
    let root = this;
    while (root.parentNode) root = root.parentNode;
    const order = (el) => [el, ...el.children.flatMap(order)];
    return order(root).indexOf(other) < order(root).indexOf(this) ? 2 : other === this ? 0 : 4;
  }
  get valueAsNumber() { return Number(this.value); }
}

function find(root, predicate) {
  if (predicate(root)) return root;
  for (const child of root.children) {
    const found = find(child, predicate);
    if (found) return found;
  }
}
const labelled = (root, name) => find(root, (el) => el.attributes['aria-label'] === name);
// With a manager the loader reads its content settings and LoRA levels (settings, then the folder index); most checks leave those reads out.
// The content reads are shared by every loader of the page, so removing one node does not abort them.
const contentRead = (path, options) => path === '/lm/settings' || (path === '/lm/loras/folder-index' && !options?.signal);
const withoutContent = (paths) => paths.filter((path, index) => path !== '/lm/settings' && !(path === '/lm/loras/folder-index' && paths[index - 1] === '/lm/settings'));

// `manager` is the answer of the manager probe: true, false, or a promise of either.
// `fit` answers the requests for the size labels; without it they fail, which leaves every other check without labels.
async function harness(fetchApi, manager = false, { fit, nodeOutputs = {} } = {}) {
  let extension;
  const loraHandlers = new Map();
  const hideWords = { value: false };
  let found = manager === true;
  const probe = Promise.resolve(manager).then((answer) => { found = answer; return answer; });
  const listeners = new Set();
  const document = {
    head: new Element(),
    body: new Element(),
    listeners,
    createElement: (tag) => { const el = new Element(); el.tagName = tag.toUpperCase(); if (['a', 'button', 'input'].includes(tag)) el.tabIndex = 0; el.document = document; return el; },
    addEventListener: (type, listener) => listeners.add(listener),
    removeEventListener: (type, listener) => listeners.delete(listener),
  };
  const window = { innerWidth: 1200, innerHeight: 800 };
  // Saves an undo step like ComfyUI: when the outermost change ends and something is different.
  const steps = [];
  let open = 0;
  const canvas = {
    emitBeforeChange() { open++; },
    emitAfterChange() {
      const saved = node.widgets.map((widget) => widget.value).join();
      if (!--open && steps.at(-1) !== saved) steps.push(saved);
    },
  };
  const navigator = { copied: [], clipboard: { writeText: async (text) => { navigator.copied.push(text); } } };
  const localStorage = { items: {}, getItem(name) { return this.items[name] ?? null; }, setItem(name, value) { this.items[name] = String(value); } };
  const context = vm.createContext({ document, window, navigator, localStorage, URL, AbortController, AbortSignal, Event, structuredClone, queueMicrotask, setTimeout, clearTimeout, console, Node: { DOCUMENT_POSITION_PRECEDING: 2, DOCUMENT_POSITION_FOLLOWING: 4 } });
  const synthetic = (exports) => new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
  }, { context });
  const source = await readFile(new URL('../web/widgets.js', import.meta.url), 'utf8');
  const request = (path, options) => (path !== '/moobox-lora/fit' ? fetchApi(path, options) : fit ? fit(JSON.parse(options.body), options) : Promise.resolve({ ok: false }));
  const module = new vm.SourceTextModule(source, {
    context,
    initializeImportMeta: (meta) => { meta.url = new URL('../web/widgets.js', import.meta.url).href; },
  });
  const mocks = {
    '../../scripts/app.js': { app: { canvas, registerExtension: (value) => { extension = value; }, nodeOutputs, ui: { settings: { getSettingValue: () => hideWords.value } } } },
    '../../scripts/api.js': { api: { fetchApi: request, apiURL: (path) => path } },
    './bridge.js': {
      managerAvailable: () => probe,
      managerFound: () => found,
      registerLoraHandler: (comfyClass, handler) => loraHandlers.set(comfyClass, handler),
    },
    './animastate.js': animastate,
    './previewstate.js': previewstate,
    './icons.js': { glyph: () => new Element() },
    './launcher.js': { followButtonSetting: (link, before) => { link.followsSetting = before; } },
    './stackstate.js': stackstate,
    './state.js': state,
    './styles.js': {},
    './textfield.js': { closeEditor() {}, textField: (area) => area },
  };
  const link = (specifier) => synthetic(mocks[specifier]);
  const fits = new vm.SourceTextModule(await readFile(new URL('../web/animafit.js', import.meta.url), 'utf8'), { context });
  await fits.link(link);
  await fits.evaluate();
  await module.link((specifier) => (specifier === './animafit.js' ? fits : link(specifier)));
  await module.evaluate();
  const node = {
    mode: 0,
    widgets: [],
    outputs: [],
    graph: { beforeChange() {}, afterChange() {}, setDirtyCanvas() {} },
    addDOMWidget(name, type, element, options) {
      const widget = { name, type, element, options };
      Object.defineProperty(widget, 'value', { get: options.getValue, set: options.setValue });
      this.widgets.push(widget);
      return widget;
    },
  };
  return { node, document, navigator, localStorage, extension, loraHandlers, hideWords, steps };
}

test('loader factory restores state synchronously and removes selected rows permanently', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const entries = [{ name: 'alpha', active: false, strength: 0.4, clipStrength: 0.6, words: [] }];
  widget.value = JSON.stringify(entries);
  const root = widget.element;
  const search = find(root, (el) => el.type === 'search');
  assert.equal(search.value, '');
  search.value = 'new query';
  assert.equal(JSON.parse(widget.serializeValue())[0].active, false);
  labelled(root, 'Remove alpha').click();
  assert.deepEqual(JSON.parse(widget.value), []);
  widget.value = widget.serializeValue();
  assert.ok(find(root, (el) => el.textContent === 'Build your LoRA list'));
  widget.onRemove();
});

test('optional manager metadata failures do not prevent native LoRA selection', async () => {
  const { node, document, extension } = await harness(async (path) => {
    if (path.includes('/search')) return { ok: true, json: async () => ({ names: ['alpha.safetensors'] }) };
    if (path.includes('/words')) return { ok: true, json: async () => ({ words: [] }) };
    throw new Error('MooBox not installed');
  });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  const results = find(widget.element, (el) => el.className === 'mb-results');
  search.value = 'alpha';
  search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  results.children[0].click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(JSON.parse(widget.value)[0].name, 'alpha.safetensors');
  assert.equal(search.value, '');
  assert.equal(document.activeElement, search);
  widget.onRemove();
});

test('late search responses cannot replace results for a newer query', async () => {
  let resolveOld;
  const { node, extension } = await harness(async (path) => {
    if (path.endsWith('q=old')) return new Promise((resolve) => { resolveOld = resolve; });
    return { ok: true, json: async () => ({ names: ['new.safetensors'] }) };
  });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  const results = find(widget.element, (el) => el.className === 'mb-results');
  search.value = 'old'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  search.value = 'new'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  resolveOld({ ok: true, json: async () => ({ names: ['old.safetensors'] }) });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(results.children[0].children[1].textContent, 'new');
  widget.onRemove();
});

test('native search sends the chosen family and a family change refreshes the results', async () => {
  const paths = [];
  const { node, extension } = await harness(async (path) => {
    paths.push(path);
    return { ok: true, json: async () => ({ names: [path.includes('family=SDXL') ? 'sdxl.safetensors' : 'any.safetensors'] }) };
  });
  const type = { prototype: {} };
  extension.beforeRegisterNodeDef(type, { name: 'MooBoxLoraLoader' });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const family = { name: 'family', value: 'Any', callback: () => { family.changed = true; } };
  node.widgets.push(family);
  type.prototype.onNodeCreated.call(node);
  const search = find(widget.element, (el) => el.type === 'search');
  search.focus();
  const results = find(widget.element, (el) => el.className === 'mb-results');
  search.value = 'style'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  assert.equal(paths.at(-1), '/moobox-lora/search?q=style');
  family.value = 'SDXL';
  family.callback('SDXL');
  assert.equal(family.changed, true);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(paths.at(-1), '/moobox-lora/search?q=style&family=SDXL');
  assert.equal(results.children[0].children[1].textContent, 'sdxl');
  family.value = 'Krea 2';
  family.callback('Krea 2');
  assert.equal(paths.at(-1), '/moobox-lora/search?q=style&family=Krea%202');
  widget.onRemove();
});

test('with the manager reachable the search uses it, and the full native search when a family is chosen', async () => {
  const paths = [];
  const { node, extension } = await harness(async (path) => {
    paths.push(path);
    return { ok: true, json: async () => (path.startsWith('/lm/') ? { relative_paths: ['manager.safetensors'] } : { names: ['sdxl.safetensors'] }) };
  }, true);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const family = { name: 'family', value: 'Any' };
  node.widgets.push(family);
  const search = find(widget.element, (el) => el.type === 'search');
  const results = find(widget.element, (el) => el.className === 'mb-results');
  search.value = 'concept'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  assert.equal(paths.at(-1), '/lm/loras/relative-paths?search=concept&limit=50');
  assert.equal(results.children[0].children[1].textContent, 'manager');
  family.value = 'SDXL';
  search.focus();
  widget.refreshSearch();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(paths.at(-1), '/moobox-lora/search?q=concept&family=SDXL');
  assert.equal(results.children[0].children[1].textContent, 'sdxl');
  widget.onRemove();
});

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const key = (target, name) => target.dispatchEvent(Object.assign(new Event('keydown'), { key: name }));
const pageOf = (path, total) => {
  const offset = Number(new URL(path, 'http://local').searchParams.get('offset') ?? 0);
  return { names: Array.from({ length: Math.max(0, Math.min(50, total - offset)) }, (_, index) => `lora_${offset + index}.safetensors`), total };
};

test('native search appends every page in order and keeps the highlighted result', async () => {
  const paths = [];
  let release;
  const { node, extension } = await harness(async (path) => {
    if (path.includes('/words')) return { ok: true, json: async () => ({ words: [] }) };
    paths.push(path);
    if (path.endsWith('offset=50')) await new Promise((resolve) => { release = resolve; });
    return { ok: true, json: async () => pageOf(path, 120) };
  });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  const results = find(widget.element, (el) => el.className === 'mb-results');
  const status = find(widget.element, (el) => el.className === 'mb-status');
  search.value = 'lora'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  assert.equal(results.children.length, 50);
  assert.equal(status.textContent, 'Showing 50 of 120…');
  key(search, 'ArrowDown'); key(search, 'ArrowDown');
  release();
  for (let index = 0; index < 5; index++) await tick();
  assert.deepEqual(paths, ['/moobox-lora/search?q=lora', '/moobox-lora/search?q=lora&offset=50', '/moobox-lora/search?q=lora&offset=100']);
  assert.equal(results.children.length, 120);
  assert.equal(results.children[119].children[1].textContent, 'lora_119');
  assert.equal(status.textContent, '120 matches. Choose a result or press Enter to add it.');
  key(search, 'Enter');
  await tick();
  assert.equal(JSON.parse(widget.value)[0].name, 'lora_2.safetensors');
  widget.onRemove();
});

test('changing the query stops loading the pages of the old query', async () => {
  const paths = [];
  let release;
  const { node, extension } = await harness(async (path) => {
    paths.push(path);
    if (path.endsWith('q=old&offset=50')) await new Promise((resolve) => { release = resolve; });
    return { ok: true, json: async () => pageOf(path, path.includes('q=old') ? 200 : 3) };
  });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  const results = find(widget.element, (el) => el.className === 'mb-results');
  search.value = 'old'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  search.value = 'new'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  release();
  for (let index = 0; index < 5; index++) await tick();
  assert.deepEqual(paths, ['/moobox-lora/search?q=old', '/moobox-lora/search?q=old&offset=50', '/moobox-lora/search?q=new']);
  assert.equal(results.children.length, 3);
  widget.onRemove();
});

test('MooBox search without a family stays a single page of 50', async () => {
  const paths = [];
  const { node, extension } = await harness(async (path) => {
    paths.push(path);
    return { ok: true, json: async () => ({ relative_paths: pageOf('/?offset=0', 50).names, total: 300 }) };
  }, true);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  const results = find(widget.element, (el) => el.className === 'mb-results');
  search.value = 'concept'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  await tick();
  assert.deepEqual(withoutContent(paths), ['/lm/loras/relative-paths?search=concept&limit=50']);
  assert.equal(results.children.length, 50);
  widget.onRemove();
});

test('trigger factory restores groups before interaction and preserves child switches', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection');
  const value = state.reconcileWords({ groups: [] }, 'alpha, beta');
  value.groups[0].active = true;
  value.groups[0].items[1].active = false;
  widget.value = JSON.stringify(value);
  const group = find(widget.element, (el) => el.className === 'mb-card mb-group');
  const words = find(group, (el) => el.className === 'mb-pills');
  assert.deepEqual(words.children.map((pill) => pill.dataset.active), ['true', 'false']);
  labelled(group, 'Toggle word alpha').click();
  assert.deepEqual(JSON.parse(widget.value).groups[0].items.map((item) => item.active), [false, false]);
  assert.equal(JSON.parse(widget.value).groups[0].active, true);
});

test('trigger words take a per-word weight that defaults to 1', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection');
  widget.value = JSON.stringify(state.reconcileWords({ groups: [] }, 'alpha, beta'));
  const weight = labelled(widget.element, 'Word weight beta');
  assert.equal(weight.value, 1);
  weight.value = '0.7';
  weight.dispatchEvent(new Event('change'));
  assert.equal(JSON.parse(widget.value).groups[0].items[1].strength, 0.7);
});

test('LoRAs can be reordered with the move buttons', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1 }, { name: 'beta', strength: 1 }]);
  labelled(widget.element, 'Move alpha down').click();
  assert.deepEqual(JSON.parse(widget.value).map((entry) => entry.name), ['beta', 'alpha']);
});


test('model and CLIP controls can be linked without changing saved values on restore', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', active: true, strength: 0.4, clipStrength: 0.6, words: [] }]);
  assert.equal(JSON.parse(widget.value)[0].clipStrength, 0.6);
  assert.equal(labelled(widget.element, 'Link model and CLIP for alpha'), undefined);
  labelled(widget.element, 'Show link and CLIP settings for alpha').click();
  labelled(widget.element, 'Link model and CLIP for alpha').click();
  assert.equal(JSON.parse(widget.value)[0].clipStrength, 0.4);
  const strength = labelled(widget.element, 'Model strength alpha');
  strength.value = '0.8';
  strength.dispatchEvent(new Event('change'));
  assert.equal(JSON.parse(widget.value)[0].clipStrength, 0.8);
  widget.onRemove();
});

const MANAGER = true;
const ok = (data) => ({ ok: true, json: async () => data });

const tabNames = (box) => find(box, (el) => el.attributes.role === 'tablist').children.map((tab) => tab.textContent);
const selectedTab = (box) => find(box, (el) => el.attributes.role === 'tablist').children.find((tab) => tab.attributes['aria-selected'] === 'true').textContent;

test('the info popover shows read-only details in tabs and links to the exact manager lookup', async () => {
  const paths = [];
  const { node, document, navigator, extension } = await harness(async (path) => {
    paths.push(path);
    if (path.startsWith('/lm/loras/details')) return ok({ success: true, metadata: {
      model_name: 'Alpha Style', base_model: 'SDXL 1.0', preview_url: '/previews/alpha.png',
      civitai: { trainedWords: ['alpha, ink,', ' bold '] }, usage_tips: '{"strength": 0.8, "clip_skip": 2}', description: '<p>Bold <b>lines</b> &amp; ink</p><script>x</script>',
    } });
    if (path.startsWith('/lm/loras/get-notes')) return ok({ success: true, notes: '  Use at 0.7\n  with ink  ' });
    return ok({ success: true, schema: { kind: 'unet', groups: ['IN'], blocks: [{ id: 'IN01', group: 'IN', index: 1 }, { id: 'IN02', group: 'IN', index: 2 }] } });
  }, MANAGER);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'styles/alpha & beta.safetensors', strength: 0.7, clipStrength: 0.7 }]);
  assert.equal(labelled(widget.element, 'Open styles/alpha & beta.safetensors in MooBox'), undefined);
  const info = labelled(widget.element, 'Show details for styles/alpha & beta.safetensors');
  info.click();
  await tick();
  const box = document.body.children[0];
  assert.equal(document.body.children.length, 1);
  assert.equal(info.attributes['aria-expanded'], 'true');
  const lora = 'styles%2Falpha%20%26%20beta';
  assert.deepEqual(withoutContent(paths), [`/lm/loras/details?name=${lora}`, `/lm/loras/block-weight-schema?name=${lora}`, `/lm/loras/get-notes?name=${lora}`]);
  assert.deepEqual(tabNames(box), ['Overview', 'Description', 'Blocks', 'Notes']);
  assert.equal(selectedTab(box), 'Overview');
  assert.ok(find(box, (el) => el.textContent === 'Alpha Style'));
  assert.ok(find(box, (el) => el.textContent === 'SDXL 1.0'));
  assert.equal(find(box, (el) => el.className === 'mb-info-preview').src, '/previews/alpha.png');
  assert.ok(find(box, (el) => el.textContent === 'Recommended strength 0.8'));
  assert.equal(find(box, (el) => el.textContent === 'Bold lines & ink\nx'), undefined);
  const status = find(box, (el) => el.attributes.role === 'status');
  labelled(box, 'Copy alpha, ink').click();
  await tick();
  assert.equal(status.textContent, 'Copied alpha, ink');
  labelled(box, 'Copy all trigger words').click();
  await tick();
  assert.deepEqual(navigator.copied, ['alpha, ink', 'alpha, ink, bold']);
  assert.equal(status.textContent, 'Copied all trigger words');
  const tablist = find(box, (el) => el.attributes.role === 'tablist');
  key(tablist, 'ArrowRight');
  assert.equal(selectedTab(box), 'Description');
  assert.equal(document.activeElement, tablist.children[1]);
  assert.ok(find(box, (el) => el.textContent === 'Bold lines & ink\nx'));
  assert.equal(find(box, (el) => el.textContent === 'Alpha Style'), undefined);
  labelled(box, 'Blocks').click();
  assert.ok(find(box, (el) => el.textContent === 'IN: IN01, IN02'));
  assert.ok(find(box, (el) => el.textContent === 'Every block uses the row strength 0.7.'));
  key(tablist, 'ArrowRight');
  assert.equal(selectedTab(box), 'Notes');
  assert.equal(find(box, (el) => el.className === 'mb-info-text mb-info-notes').textContent, 'Use at 0.7\n  with ink');
  key(tablist, 'ArrowRight');
  assert.equal(selectedTab(box), 'Overview');
  key(tablist, 'ArrowLeft');
  assert.equal(selectedTab(box), 'Notes');
  assert.equal(withoutContent(paths).length, 3);
  const link = labelled(box, 'Open styles/alpha & beta.safetensors in MooBox');
  assert.equal(new URL(link.href).searchParams.get('name'), 'styles/alpha & beta.safetensors');
  assert.equal(link.target, '_blank');
  assert.ok(link.rel.includes('noopener'));
  // A click that the overlay or the sidebar panel takes first closes the popover it would cover.
  link.followsSetting();
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  info.click();
  key(document.body.children[0], 'Escape');
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  assert.equal(widget.computeLayoutSize().minHeight, 340);
  widget.onRemove();
});

test('the info popover says details are unavailable and closes on outside clicks and node removal', async () => {
  const { node, document, extension } = await harness(async () => ({ ok: false, status: 404 }), MANAGER);
  const type = { prototype: {} };
  extension.beforeRegisterNodeDef(type, { name: 'MooBoxLoraLoader' });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }]);
  labelled(widget.element, 'Show details for alpha').click();
  await tick();
  assert.ok(find(document.body.children[0], (el) => el.textContent === 'Details unavailable'));
  const [dismiss] = document.listeners;
  dismiss({ target: document.body.children[0].children[0] });
  assert.equal(document.body.children.length, 1);
  dismiss({ target: new Element() });
  assert.equal(document.body.children.length, 0);
  labelled(widget.element, 'Show details for alpha').click();
  type.prototype.onRemoved.call(node);
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  labelled(widget.element, 'Show details for alpha').click();
  widget.onRemove();
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
});

test('the description tab renders markdown as elements and never as links, images or HTML', async () => {
  const description = '## Usage\n\nUse **bold** and *soft*.\n- one\n- two\n\n| a | b |\n| :-- | --: |\n| [x](https://evil.test) | &lt;img src=x onerror=alert(1)&gt; |\n\n![pic](https://evil.test/p.png)';
  const { node, document, extension } = await harness(async (path) => {
    if (path.startsWith('/lm/loras/details')) return ok({ success: true, metadata: { civitai: { trainedWords: ['alpha'] }, description } });
    if (path.startsWith('/lm/loras/block-weight-schema')) return ok({ success: true, schema: { blocks: [] } });
    return { ok: false, status: 404 };
  }, MANAGER);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }]);
  labelled(widget.element, 'Show details for alpha').click();
  await tick();
  const box = document.body.children[0];
  labelled(box, 'Description').click();
  const body = find(box, (el) => el.className === 'mb-info-body');
  const tag = (name) => find(body, (el) => el.tagName === name);
  const textOf = (el) => el.textContent ?? el.children.map(textOf).join('');
  assert.equal(textOf(tag('H4')), 'Usage');
  assert.equal(textOf(tag('STRONG')), 'bold');
  assert.equal(textOf(tag('EM')), 'soft');
  assert.equal(tag('UL').children.length, 2);
  const table = tag('TABLE');
  assert.equal(table.children[0].children[0].dataset.align, 'left');
  assert.equal(table.children[0].children[1].dataset.align, 'right');
  assert.equal(textOf(table.children[1].children[0]), 'x');
  assert.equal(textOf(table.children[1].children[1]), '<img src=x onerror=alert(1)>');
  assert.equal(find(body, (el) => el.tagName === 'IMG' || el.tagName === 'A'), undefined);
  assert.equal(find(body, (el) => el.attributes.href !== undefined || el.attributes.src !== undefined), undefined);
  assert.ok(find(body, (el) => el.tagName === 'P' && textOf(el) === 'pic'));
});

test('the info popover hides the Blocks tab without blocks and says when there is no description or notes', async () => {
  const { node, document, navigator, extension } = await harness(async (path) => {
    if (path.startsWith('/lm/loras/details')) return ok({ success: true, metadata: { civitai: { trainedWords: ['alpha'] } } });
    if (path.startsWith('/lm/loras/block-weight-schema')) return ok({ success: true, schema: { blocks: [] } });
    return { ok: false, status: 404 };
  }, MANAGER);
  navigator.clipboard.writeText = async () => { throw new Error('denied'); };
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }]);
  labelled(widget.element, 'Show details for alpha').click();
  await tick();
  const box = document.body.children[0];
  assert.deepEqual(tabNames(box), ['Overview', 'Description', 'Notes']);
  labelled(box, 'Copy all trigger words').click();
  await tick();
  assert.equal(find(box, (el) => el.attributes.role === 'status').textContent, 'Could not copy all trigger words');
  labelled(box, 'Description').click();
  assert.ok(find(box, (el) => el.textContent === 'No description'));
  labelled(box, 'Notes').click();
  assert.ok(find(box, (el) => el.textContent === 'No notes'));
  widget.onRemove();
  assert.equal(document.body.children.length, 0);
});

test('closing the info popover, opening another or removing the node aborts its requests', async () => {
  const signals = [];
  const pending = [];
  const { node, document, extension } = await harness((path, options) => {
    signals.push(options.signal);
    return new Promise((resolve) => pending.push(resolve));
  }, MANAGER);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }, { name: 'beta', strength: 1, clipStrength: 1 }]);
  const alpha = labelled(widget.element, 'Show details for alpha');
  alpha.click();
  const first = document.body.children[0];
  assert.equal(signals.length, 3);
  alpha.click();
  assert.ok(signals.every((signal) => signal.aborted));
  pending.forEach((resolve) => resolve(ok({ success: true, metadata: {}, schema: { blocks: [] }, notes: '' })));
  await tick();
  assert.equal(find(first, (el) => el.attributes.role === 'tablist').children.length, 0);
  alpha.click();
  labelled(widget.element, 'Show details for beta').click();
  assert.ok(signals.slice(3, 6).every((signal) => signal.aborted));
  assert.ok(signals.slice(6).every((signal) => !signal.aborted));
  widget.onRemove();
  assert.equal(signals.length, 9);
  assert.ok(signals.every((signal) => signal.aborted));
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
});

async function addByWords(manager, answers) {
  const paths = [];
  const { node, extension } = await harness(async (path) => {
    paths.push(path);
    if (path.startsWith('/moobox-lora/search')) return ok({ names: ['alpha.safetensors'], total: 1 });
    if (path.startsWith('/moobox-lora/words')) return ok({ words: ['native'] });
    return answers(path);
  }, manager);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  node.widgets.push({ name: 'family', value: 'SDXL' });
  const search = find(widget.element, (el) => el.type === 'search');
  search.value = 'alpha'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  find(widget.element, (el) => el.className === 'mb-results').children[0].click();
  await settle();
  widget.onRemove();
  const [{ words, strength, clipStrength, linked }] = JSON.parse(widget.value);
  return { words, strengths: [strength, clipStrength, linked], paths: paths.filter((path) => !path.includes('/search')) };
}

test('added LoRAs take their trigger words from a reachable manager', async () => {
  const { words, paths } = await addByWords(true, () => ok({ success: true, trigger_words: ['managed'] }));
  assert.deepEqual(words, ['managed']);
  assert.deepEqual(withoutContent(paths), ['/lm/loras/details?name=alpha', '/lm/loras/get-trigger-words?name=alpha']);
});

test('added LoRAs start at the strengths MooBox LM recommends, else at 1 / 1', async () => {
  const withTips = (usage_tips) => (path) => (path.includes('/details') ? ok({ success: true, metadata: { usage_tips } }) : ok({ success: true, trigger_words: [] }));
  const strengths = async (manager, answers) => (await addByWords(manager, answers)).strengths;
  assert.deepEqual(await strengths(true, withTips('{"strength": 0.8, "clip_strength": 0.4}')), [0.8, 0.4, false]);
  assert.deepEqual(await strengths(true, withTips('{"strength": "0.7"}')), [0.7, 0.7, true]);
  for (const tips of ['{}', '', undefined, '{broken']) assert.deepEqual(await strengths(true, withTips(tips)), [1, 1, true]);
  // A failing request for the tips costs neither the LoRA nor its words.
  const failed = await addByWords(true, (path) => (path.includes('/details') ? { ok: false, status: 500 } : ok({ success: true, trigger_words: ['managed'] })));
  assert.deepEqual([failed.strengths, failed.words], [[1, 1, true], ['managed']]);
  assert.deepEqual(await strengths(false, () => { throw new Error('no manager'); }), [1, 1, true]);
});

test('a manager that does not answer does not keep a LoRA from being added', async () => {
  const waits = [];
  const original = AbortSignal.timeout;
  AbortSignal.timeout = (wait) => { waits.push(wait); return original.call(AbortSignal, 1); };
  try {
    const { node, extension } = await harness((path, options) => {
      if (path.startsWith('/moobox-lora/words')) return Promise.resolve(ok({ words: ['native'] }));
      if (path.startsWith('/lm/loras/relative-paths')) return Promise.resolve(ok({ relative_paths: ['alpha.safetensors'] }));
      if (!options?.signal || !/details|trigger-words/.test(path)) return Promise.resolve({ ok: false });
      return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(options.signal.reason)));
    }, true);
    const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
    const search = find(widget.element, (el) => el.type === 'search');
    search.value = 'alpha'; search.dispatchEvent(new Event('input'));
    await new Promise((resolve) => setTimeout(resolve, 220));
    find(widget.element, (el) => el.className === 'mb-results').children[0].click();
    for (let index = 0; index < 200 && widget.value === '[]'; index++) await new Promise((resolve) => setTimeout(resolve, 5));
    assert.deepEqual(JSON.parse(widget.value), [{ name: 'alpha.safetensors', strength: 1, clipStrength: 1, linked: true, active: true, words: ['native'] }]);
    assert.deepEqual(waits, [2000]);
    widget.onRemove();
  } finally {
    AbortSignal.timeout = original;
  }
});

test('a CLIP strength that differs shows in the row, in a slot that every card then has', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const slots = () => every(widget.element, 'mb-clip-slot').map((slot) => slot.children.map((child) => child.textContent).join(' '));
  const entry = (name, strength, clipStrength) => ({ name, strength, clipStrength, active: true, words: [] });
  widget.value = JSON.stringify([entry('a', 0.8, 0.8), entry('b', 1, 1)]);
  assert.deepEqual(slots(), []);
  widget.value = JSON.stringify([entry('a', 0.8, 0.8), entry('b', 1, 1 / 3), entry('c', 1, 0)]);
  assert.deepEqual(slots(), ['', 'CLIP 0.333', 'CLIP 0']);
  // Linking again makes them equal, and the slots go.
  widget.value = JSON.stringify([entry('a', 0.8, 0.4)]);
  labelled(widget.element, 'Show link and CLIP settings for a').click();
  labelled(widget.element, 'Link model and CLIP for a').click();
  assert.deepEqual([slots(), JSON.parse(widget.value)[0].clipStrength], [[], 0.8]);
  widget.onRemove();
});

test('added LoRAs fall back to the native words when the manager cannot read them or is unreachable', async () => {
  assert.deepEqual((await addByWords(true, () => ok({ success: false }))).words, ['native']);
  assert.deepEqual((await addByWords(true, () => ({ ok: false, status: 500 }))).words, ['native']);
  const { words, paths } = await addByWords(false, () => { throw new Error('no manager'); });
  assert.deepEqual(words, ['native']);
  assert.deepEqual(paths, ['/moobox-lora/words?name=alpha.safetensors']);
});

test('a failed search says so without pointing at a loader setting', async () => {
  const { node, extension } = await harness(async () => ({ ok: false, status: 500 }), true);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  search.value = 'alpha'; search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  await tick();
  assert.equal(find(widget.element, (el) => el.className === 'mb-status').textContent, 'Search unavailable. Try again.');
  widget.onRemove();
});

test('without the manager the rows have no info button and the top bar no quick add or manager link', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }]);
  await tick();
  assert.equal(labelled(widget.element, 'Show details for alpha'), undefined);
  assert.equal(labelled(widget.element, 'Quick Pick from MooBox'), undefined);
  assert.equal(labelled(widget.element, 'Open MooBox'), undefined);
  widget.onRemove();
});

test('a loader created before the manager probe answered renders its manager buttons when it does', async () => {
  let answer;
  const { node, extension } = await harness(undefined, new Promise((resolve) => { answer = resolve; }));
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }]);
  assert.equal(labelled(widget.element, 'Show details for alpha'), undefined);
  assert.equal(labelled(widget.element, 'Open MooBox'), undefined);
  answer(true);
  await tick();
  assert.ok(labelled(widget.element, 'Show details for alpha'));
  assert.ok(labelled(widget.element, 'Quick Pick from MooBox'));
  assert.ok(labelled(widget.element, 'Open MooBox'));
  widget.onRemove();
});

test('a loader removed before the manager probe answered stays as it was', async () => {
  let answer;
  const { node, extension } = await harness(undefined, new Promise((resolve) => { answer = resolve; }));
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.onRemove();
  answer(true);
  await tick();
  assert.equal(labelled(widget.element, 'Open MooBox'), undefined);
});

const settle = async () => { for (let index = 0; index < 8; index++) await tick(); };
const rowLabels = (dialog) => find(dialog, (el) => el.className === 'mb-quick-list').children.filter((el) => el.attributes.role === 'option').map((el) => el.attributes['aria-label']);
const badgeOf = (row) => row.children.find((el) => el.className === 'mb-badge mb-quick-badge')?.textContent;
const LIBRARY = { count: 2, items: [{ relative_path: 'top', model_name: 'Top' }], folders: { styles: { count: 1, items: [{ relative_path: 'styles/ink', model_name: 'Ink' }], folders: {} } } };

function quickPickApi(paths, overrides = {}) {
  return async (path, options = {}) => {
    paths.push(path);
    assert.equal(options.method, undefined);
    for (const [prefix, data] of Object.entries(overrides)) if (path.startsWith(prefix)) return data;
    if (path.startsWith('/lm/loras/active-filters')) return ok({ success: true, filters: { activeFolder: 'styles', recursiveSearch: true, filters: {} } });
    if (path.startsWith('/lm/loras/folder-index')) return ok({ success: true, root: LIBRARY });
    if (path.startsWith('/lm/loras/relative-paths')) return ok({ success: true, items: [{ relative_path: 'styles\\ink.safetensors', model_name: 'Ink' }, { relative_path: 'new.safetensors', model_name: 'New' }] });
    if (path.startsWith('/lm/loras/details')) return ok({ success: true, metadata: { model_name: 'Ink Style', base_model: 'SDXL 1.0', preview_url: '/previews/ink.png', civitai: { trainedWords: ['ink, bold'] }, usage_tips: '{"strength": 0.8}' } });
    if (path.startsWith('/moobox-lora/search')) {
      const query = decodeURIComponent(path.split('q=')[1]);
      return ok({ names: ['pink.safetensors', 'styles\\ink.safetensors', 'new.safetensors', 'chars\\hero.safetensors'].filter((name) => name.includes(query)) });
    }
    if (path.startsWith('/moobox-lora/words')) return ok({ words: ['fresh'] });
    throw new Error(`unexpected ${path}`);
  };
}

async function openQuickPick(fetchApi, { family, recent } = {}) {
  const result = await harness(fetchApi, MANAGER);
  const { node, document, extension, localStorage } = result;
  Object.assign(node, { id: 5, title: 'MooBox LoRA Loader' });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  if (family) node.widgets.push({ name: 'family', value: family });
  if (recent) localStorage.items['moobox.quickPick.recent'] = JSON.stringify(recent);
  const anchor = labelled(widget.element, 'Quick Pick from MooBox');
  anchor.click();
  await settle();
  return { ...result, widget, anchor, dialog: document.body.children[0]?.children[0] };
}

test('Quick Pick browses folders, previews a LoRA and enables a saved LoRA instead of adding it twice', async () => {
  const paths = [];
  const { node, document, localStorage, widget, anchor, dialog } = await openQuickPick(quickPickApi(paths));
  widget.value = JSON.stringify([{ name: 'styles\\ink.safetensors', strength: 0.4, clipStrength: 0.4, linked: true, active: false, words: ['inked'] }]);
  assert.equal(document.body.children.length, 1);
  assert.equal(anchor.attributes['aria-expanded'], 'true');
  assert.equal(dialog.attributes['aria-label'], 'Quick Pick · LoRA');
  assert.ok(find(dialog, (el) => el.textContent === 'Add to MooBox LoRA Loader (#5)'));
  assert.deepEqual(tabNames(dialog), ['LoRAs', 'Recipes', 'Preset Stacks']);
  const input = labelled(dialog, 'Search LoRAs');
  assert.equal(document.activeElement, input);
  assert.deepEqual(withoutContent(paths), ['/lm/loras/active-filters', '/lm/loras/folder-index', '/lm/loras/relative-paths?search=&limit=60&match_model_name=true&include_model_name=true']);
  assert.equal(labelled(dialog, "Use MooBox's active filters").textContent, 'Filters · 1');
  assert.deepEqual(rowLabels(dialog), ['Open folder styles, 1 LoRA', 'Add top']);
  assert.ok(find(dialog, (el) => el.textContent === 'Up/Down Navigate · Left/Right Folder · Enter Open/Apply · Shift+Enter Keep open · Esc Close'));
  key(input, 'ArrowRight');
  await settle();
  assert.ok(labelled(dialog, 'Back to the parent folder'));
  assert.ok(find(dialog, (el) => el.textContent === 'styles'));
  const [row] = find(dialog, (el) => el.className === 'mb-quick-list').children.filter((el) => el.attributes.role === 'option');
  assert.equal(row.attributes['aria-label'], 'Add styles/ink');
  assert.equal(badgeOf(row), 'Off');
  assert.equal(paths.at(-1), '/lm/loras/details?name=styles%2Fink');
  const preview = find(dialog, (el) => el.className === 'mb-quick-preview');
  assert.ok(find(preview, (el) => el.textContent === 'Ink Style'));
  assert.ok(find(preview, (el) => el.textContent === 'SDXL 1.0'));
  assert.equal(find(preview, (el) => el.className === 'mb-info-preview').src, '/previews/ink.png');
  assert.ok(labelled(preview, 'Copy ink, bold'));
  assert.ok(labelled(preview, 'Copy all trigger words'));
  assert.ok(find(preview, (el) => el.textContent === 'Recommended strength 0.8'));
  key(input, 'ArrowLeft');
  assert.deepEqual(rowLabels(dialog), ['Open folder styles, 1 LoRA', 'Add top']);
  key(input, 'ArrowRight');
  key(input, 'Enter');
  await settle();
  assert.deepEqual(JSON.parse(widget.value), [{ name: 'styles\\ink.safetensors', strength: 0.4, clipStrength: 0.4, linked: true, active: true, words: ['inked'] }]);
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  assert.equal(document.activeElement, anchor);
  assert.equal(anchor.attributes['aria-expanded'], 'false');
  assert.deepEqual(JSON.parse(localStorage.items['moobox.quickPick.recent']), [{ type: 'lora', path: 'styles/ink', title: 'Ink' }]);
  widget.onRemove();
});

test('Quick Pick lists recent and flat results, keeps open with Shift+Enter and closes on Escape', async () => {
  const paths = [];
  const { document, localStorage, widget, anchor, dialog } = await openQuickPick(quickPickApi(paths));
  localStorage.items['moobox.quickPick.recent'] = JSON.stringify([{ type: 'lora', path: 'styles/ink', title: 'Ink' }]);
  widget.value = JSON.stringify([{ name: 'styles\\ink.safetensors', strength: 0.4, clipStrength: 0.4, linked: true, active: true, words: [] }]);
  key(dialog, 'Escape');
  assert.equal(document.body.children.length, 0);
  anchor.click();
  await settle();
  const again = document.body.children[0].children[0];
  labelled(again, 'Show recently added LoRAs').click();
  assert.deepEqual(rowLabels(again), ['Add styles/ink']);
  assert.equal(badgeOf(find(again, (el) => el.attributes['aria-label'] === 'Add styles/ink')), 'Added');
  labelled(again, 'Show recently added LoRAs').click();
  labelled(again, 'Flat view').click();
  assert.deepEqual(rowLabels(again), ['Add styles\\ink.safetensors', 'Add new.safetensors']);
  const input = labelled(again, 'Search LoRAs');
  key(input, 'ArrowDown');
  input.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Enter', shiftKey: true }));
  await settle();
  assert.deepEqual(JSON.parse(widget.value).map((entry) => [entry.name, entry.strength, entry.active, entry.words]), [['styles\\ink.safetensors', 0.4, true, []], ['new.safetensors', 0.8, true, ['fresh']]]);
  assert.equal(document.body.children.length, 1);
  assert.equal(find(again, (el) => el.attributes.role === 'status').textContent, 'Added New');
  assert.equal(badgeOf(find(again, (el) => el.attributes['aria-label'] === 'Add new.safetensors')), 'Added');
  assert.deepEqual(JSON.parse(localStorage.items['moobox.quickPick.recent']).map((item) => item.path), ['new.safetensors', 'styles/ink']);
  input.value = 'hero';
  input.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  const searches = () => paths.filter((path) => path.startsWith('/lm/loras/relative-paths'));
  assert.equal(searches().at(-1), '/lm/loras/relative-paths?search=hero&limit=60&match_model_name=true&include_model_name=true');
  labelled(again, "Use MooBox's active filters").click();
  await settle();
  assert.ok(paths.includes('/lm/loras/folder-index?use_active_filters=true'));
  assert.equal(searches().at(-1), '/lm/loras/relative-paths?search=hero&limit=60&match_model_name=true&include_model_name=true&use_active_filters=true');
  assert.equal(find(again, (el) => el.attributes.role === 'status').textContent, '2 results within active filters');
  labelled(again, 'Close Quick Pick').click();
  assert.equal(document.body.children.length, 0);
  assert.equal(document.activeElement, anchor);
  widget.onRemove();
});

test('the Recipes tab previews a recipe and appends the LoRAs that are in the library', async () => {
  const paths = [];
  const recipe = { id: 9, title: 'Hero ink', file_url: '/api/lm/recipes/9.webp', base_model: 'SDXL 1.0', loras: [
    { file_name: 'hero', modelName: 'Hero', strength: 0.7, inLibrary: true },
    { file_name: 'ink', strength: 0.5, inLibrary: true },
    { file_name: 'remote', strength: 1, inLibrary: false },
  ] };
  const { document, widget, dialog } = await openQuickPick(quickPickApi(paths, { '/lm/recipes': ok({ items: [recipe], total: 1 }) }));
  widget.value = JSON.stringify([{ name: 'styles\\ink.safetensors', strength: 0.4, clipStrength: 0.4, linked: true, active: false, words: [] }]);
  labelled(dialog, 'Recipes').click();
  await settle();
  assert.equal(dialog.attributes['aria-label'], 'Quick Pick · Recipe');
  assert.equal(paths.at(-1), '/lm/recipes?page=1&page_size=30&sort_by=date&search=');
  assert.equal(find(dialog, (el) => el.className === 'mb-quick-options').hidden, true);
  assert.deepEqual(rowLabels(dialog), ['Append recipe Hero ink']);
  const preview = find(dialog, (el) => el.className === 'mb-quick-preview');
  assert.equal(find(preview, (el) => el.className === 'mb-info-preview').src, '/api/lm/recipes/9.webp');
  assert.ok(find(preview, (el) => el.textContent === '3 LoRAs · SDXL 1.0'));
  assert.ok(find(preview, (el) => el.textContent === '1.00 · missing'));
  assert.ok(find(preview, (el) => el.textContent === '1 LoRA not in the library will be skipped.'));
  key(labelled(dialog, 'Search recipes'), 'Enter');
  await settle();
  assert.deepEqual(JSON.parse(widget.value).map((entry) => [entry.name, entry.strength, entry.clipStrength, entry.active, entry.words]), [
    ['styles\\ink.safetensors', 0.4, 0.4, true, []], ['chars\\hero.safetensors', 0.7, 0.7, true, ['fresh']],
  ]);
  assert.equal(document.body.children.length, 0);
  assert.ok(paths.every((path) => !path.startsWith('/lm/recipe/')));
  widget.onRemove();
});

test('the Recipes tab says when recipes are unavailable', async () => {
  const { widget, dialog } = await openQuickPick(quickPickApi([], { '/lm/recipes': { ok: false, status: 404 } }));
  labelled(dialog, 'Recipes').click();
  await settle();
  assert.ok(find(dialog, (el) => el.className === 'mb-empty' && el.textContent === 'Recipes unavailable'));
  assert.equal(rowLabels(dialog).length, 0);
  widget.onRemove();
});

const STACK_ID = 'f'.repeat(32);
const STACK_LIST = { success: true, stacks: [{ id: STACK_ID, name: 'Portrait', count: 4, missing: 1, revision: 2 }, { id: 'e'.repeat(32), name: 'Ink only', count: 1, missing: 0, revision: 1 }] };
const STACK_SYNTAX = { success: true, code: '<lora:styles/ink:0.7:0.7> <lora:chars/hero:0.5:0.5>', skipped: [{ name: 'gone.safetensors', reason: 'missing' }, { name: 'sub/off.safetensors', reason: 'inactive' }] };
const SAVED = [
  { name: 'styles\\ink.safetensors', strength: 0.4, clipStrength: 0.4, linked: true, active: false, words: ['inked'] },
  { name: 'old.safetensors', strength: 1, clipStrength: 1, linked: true, active: true, words: [] },
];
const loaderStatus = (widget) => find(widget.element, (el) => el.className === 'mb-status').textContent;
const stackApi = (paths, overrides = {}) => quickPickApi(paths, { [`/lm/stacks/${STACK_ID}/syntax`]: ok(STACK_SYNTAX), '/lm/stacks': ok(STACK_LIST), ...overrides });

async function openStacks(fetchApi) {
  const opened = await openQuickPick(fetchApi);
  opened.widget.value = JSON.stringify(SAVED);
  labelled(opened.dialog, 'Preset Stacks').click();
  await settle();
  return opened;
}

test('the Preset Stacks tab lists the stacks when opened and applies one in Append mode as one undo step', async () => {
  const paths = [];
  let found;
  const { node, document, widget, anchor, dialog } = await openStacks(stackApi(paths, { '/moobox-lora/search': new Promise((resolve) => { found = resolve; }) }));
  assert.equal(dialog.attributes['aria-label'], 'Quick Pick · Preset Stack');
  assert.equal(paths.filter((path) => path.startsWith('/lm/stacks')).length, 1);
  assert.equal(find(dialog, (el) => el.className === 'mb-quick-options').hidden, true);
  assert.deepEqual(rowLabels(dialog), ['Preset Stack Portrait, 4 LoRAs, 1 missing', 'Preset Stack Ink only, 1 LoRA']);
  assert.ok(find(dialog, (el) => el.className === 'mb-badge mb-quick-badge mb-quick-warning' && el.textContent === 'missing'));
  const input = labelled(dialog, 'Search Preset Stacks');
  input.value = 'ink';
  input.dispatchEvent(new Event('input'));
  assert.deepEqual(rowLabels(dialog), ['Preset Stack Ink only, 1 LoRA']);
  input.value = '';
  input.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  assert.equal(paths.filter((path) => path.startsWith('/lm/stacks')).length, 1);
  // Clicking a stack only selects it; its preview holds the mode and the Apply button.
  find(dialog, (el) => el.attributes['aria-label'] === 'Preset Stack Portrait, 4 LoRAs, 1 missing').click();
  const preview = find(dialog, (el) => el.className === 'mb-quick-preview');
  assert.equal(labelled(preview, 'Append mode').attributes['aria-pressed'], 'true');
  assert.equal(find(preview, (el) => el.textContent === 'Replaces the list').hidden, true);
  assert.ok(find(preview, (el) => el.textContent === '1 LoRA missing, skipped'));
  labelled(preview, 'Overwrite mode').click();
  assert.equal(find(preview, (el) => el.textContent === 'Replaces the list').hidden, false);
  labelled(preview, 'Append mode').click();
  assert.equal(labelled(preview, 'Overwrite mode').attributes['aria-pressed'], 'false');
  assert.equal(paths.filter((path) => path.includes('/syntax')).length, 0);
  let changes = 0;
  node.graph.afterChange = () => changes++;
  labelled(preview, 'Apply Portrait').click();
  await settle();
  assert.equal(paths.filter((path) => path.startsWith('/lm/stacks')).at(-1), `/lm/stacks/${STACK_ID}/syntax`);
  assert.equal(changes, 1);
  assert.deepEqual(JSON.parse(widget.value).map((entry) => [entry.name, entry.strength, entry.active, entry.words]), [
    ['styles\\ink.safetensors', 0.7, true, ['inked']], ['old.safetensors', 1, true, []], ['chars/hero', 0.5, true, []],
  ]);
  assert.equal(document.body.children.length, 0);
  assert.equal(document.activeElement, anchor);
  assert.equal(loaderStatus(widget), 'Skipped 2 LoRAs: gone (missing), off (off).');
  // Only the new LoRA is completed with ComfyUI's file name and its words.
  found(ok({ names: ['chars\\hero.safetensors'] }));
  await settle();
  assert.deepEqual(JSON.parse(widget.value)[2], { name: 'chars\\hero.safetensors', words: ['fresh'], strength: 0.5, clipStrength: 0.5, linked: true, active: true });
  assert.ok(paths.every((path) => !path.includes('search?q=ink')));
  widget.onRemove();
});

test('Prepend puts new LoRAs first and Overwrite keeps only the stack, both updating saved LoRAs in place', async () => {
  for (const [label, names] of [['Prepend', ['chars\\hero.safetensors', 'styles\\ink.safetensors', 'old.safetensors']], ['Overwrite', ['styles\\ink.safetensors', 'chars\\hero.safetensors']]]) {
    const { widget, dialog } = await openStacks(stackApi([]));
    labelled(dialog, `${label} mode`).click();
    key(labelled(dialog, 'Search Preset Stacks'), 'Enter');
    await settle();
    const saved = JSON.parse(widget.value);
    assert.deepEqual(saved.map((entry) => entry.name), names, label);
    assert.deepEqual(saved.find((entry) => entry.name === 'styles\\ink.safetensors'), { ...SAVED[0], strength: 0.7, clipStrength: 0.7, active: true }, label);
    widget.onRemove();
  }
});

test('a Preset Stack with nothing to apply leaves the list alone and a failing list says so', async () => {
  const paths = [];
  const { widget, dialog, document } = await openStacks(stackApi(paths, { [`/lm/stacks/${STACK_ID}/syntax`]: ok({ success: true, code: '', skipped: [{ name: 'gone.safetensors', reason: 'missing' }] }) }));
  key(labelled(dialog, 'Search Preset Stacks'), 'Enter');
  await settle();
  assert.deepEqual(JSON.parse(widget.value), SAVED);
  assert.equal(document.body.children.length, 1);
  assert.equal(find(dialog, (el) => el.className === 'mb-status').textContent, 'Nothing to apply. Skipped 1 LoRA: gone (missing).');
  widget.onRemove();
  const failing = await openStacks(stackApi([], { '/lm/stacks': { ok: false, status: 500 } }));
  assert.ok(find(failing.dialog, (el) => el.className === 'mb-empty' && el.textContent === 'Preset Stacks unavailable'));
  failing.widget.onRemove();
});

test('removing the node while a Preset Stack is being applied leaves nothing behind and changes nothing', async () => {
  const signals = [];
  let answer;
  const fetchApi = stackApi([], { [`/lm/stacks/${STACK_ID}/syntax`]: undefined });
  const { node, document, extension, widget, dialog } = await openStacks((path, options = {}) => {
    if (path.endsWith('/syntax')) { signals.push(options.signal); return new Promise((resolve) => { answer = resolve; }); }
    return fetchApi(path, options);
  });
  const loader = { prototype: {} };
  extension.beforeRegisterNodeDef(loader, { name: 'MooBoxLoraLoader' });
  key(labelled(dialog, 'Search Preset Stacks'), 'Enter');
  loader.prototype.onRemoved.call(node);
  widget.onRemove();
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  assert.ok(signals.length === 1 && signals[0].aborted);
  answer(ok(STACK_SYNTAX));
  await settle();
  assert.deepEqual(JSON.parse(widget.value), SAVED);
});

test('without the manager there is no Quick Pick, so no Preset Stacks tab and no request to /lm/', async () => {
  const paths = [];
  const { node, extension } = await harness(async (path) => { paths.push(path); throw new Error(`unexpected ${path}`); }, false);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORATRIGGERS(node, 'loras');
  await settle();
  assert.equal(labelled(widget.element, 'Quick Pick from MooBox'), undefined);
  assert.deepEqual(paths, []);
  widget.onRemove();
});

test('closing Quick Pick or removing the node aborts its requests and stops the debounce', async () => {
  const paths = [];
  const signals = [];
  const pending = (path, options) => {
    if (contentRead(path, options)) return new Promise(() => {});
    paths.push(path); signals.push(options.signal); return new Promise(() => {});
  };
  const { node, document, extension, widget, anchor, dialog } = await openQuickPick(pending);
  assert.equal(signals.length, 3);
  const input = labelled(dialog, 'Search LoRAs');
  input.value = 'ink';
  input.dispatchEvent(new Event('input'));
  widget.onRemove();
  assert.ok(signals.every((signal) => signal.aborted));
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  await new Promise((resolve) => setTimeout(resolve, 220));
  assert.equal(paths.length, 3);
  const loader = { prototype: {} };
  extension.beforeRegisterNodeDef(loader, { name: 'MooBoxLoraLoader' });
  anchor.click();
  loader.prototype.onRemoved.call(node);
  assert.equal(document.body.children.length, 0);
  assert.ok(signals.every((signal) => signal.aborted));
  anchor.click();
  const backdrop = document.body.children[0];
  backdrop.children[0].dispatchEvent(new Event('pointerdown'));
  assert.equal(document.body.children.length, 1);
  backdrop.dispatchEvent(new Event('pointerdown'));
  assert.equal(document.body.children.length, 0);
  assert.ok(signals.every((signal) => signal.aborted));
  assert.equal(document.listeners.size, 0);
});

test('a connected trigger node never sends its saved source, an unconnected one does', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection');
  widget.value = JSON.stringify(state.reconcileWords({ groups: [] }, 'alpha,, beta', true));
  node.inputs = [{ name: 'trigger_words', link: null }];
  assert.equal(JSON.parse(widget.serializeValue()).source, 'alpha,, beta');
  node.inputs[0].link = 3;
  assert.equal(JSON.parse(widget.serializeValue()).source, '');
  assert.equal(JSON.parse(widget.serializeValue()).groups.length, 2);
  assert.equal(JSON.parse(widget.value).source, 'alpha,, beta');
});

test('absent groups can be forgotten on request', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection');
  widget.value = JSON.stringify(state.reconcileWords(state.reconcileWords({ groups: [] }, 'alpha,, beta'), 'alpha'));
  assert.ok(find(widget.element, (el) => el.textContent === 'Not in source (1)'));
  const list = find(widget.element, (el) => el.className === 'mb-list');
  assert.deepEqual(list.children.map((box) => box.className), ['mb-card mb-group', 'mb-absent']);
  const parked = list.children[1];
  assert.equal(labelled(parked, 'Enable group alpha'), undefined);
  assert.ok(labelled(parked, 'Toggle word beta'));
  const enable = labelled(parked, 'Enable group beta');
  enable.checked = !enable.checked;
  enable.dispatchEvent(new Event('change'));
  const beta = JSON.parse(widget.value).groups[1];
  assert.deepEqual([beta.text, beta.active, beta.present], ['beta', enable.checked, false]);
  labelled(widget.element, 'Remove saved selections of groups the source no longer contains').click();
  assert.deepEqual(JSON.parse(widget.value).groups.map((group) => group.text), ['alpha']);
  assert.equal(labelled(widget.element, 'Remove saved selections of groups the source no longer contains'), undefined);
});

test('pill view keeps absent pills editable in their own section and can forget them', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection');
  const value = state.reconcileWords(state.reconcileWords({ groups: [] }, 'alpha,, beta, gamma'), 'alpha');
  widget.value = JSON.stringify({ ...value, view: 'pills' });
  const parked = find(widget.element, (el) => el.className === 'mb-absent');
  labelled(parked, 'Toggle word gamma').click();
  const beta = JSON.parse(widget.value).groups[1];
  assert.deepEqual([beta.active, beta.present, beta.items.map((item) => item.active)], [true, false, [false, true]]);
  labelled(widget.element, 'Remove saved selections of groups the source no longer contains').click();
  assert.deepEqual(JSON.parse(widget.value).groups.map((group) => group.text), ['alpha']);
  assert.equal(find(widget.element, (el) => el.className === 'mb-absent'), undefined);
});

test('absent groups sit in a separate section after the present ones in both views', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection');
  const value = state.reconcileWords(state.reconcileWords({ groups: [] }, 'alpha,, beta, gamma,, delta'), 'alpha,, delta');
  const absentSection = () => find(widget.element, (el) => el.className === 'mb-absent');

  widget.value = JSON.stringify({ ...value, view: 'pills' });
  const list = find(widget.element, (el) => el.className === 'mb-list');
  assert.deepEqual(list.children.map((el) => el.className), ['mb-pills', 'mb-absent']);
  const words = (el) => el.children.map((pill) => pill.children[0].textContent);
  assert.deepEqual(words(list.children[0]), ['alpha', 'delta']);
  assert.ok(find(absentSection(), (el) => el.textContent === 'Not in source (1)'));
  assert.ok(labelled(absentSection(), 'Remove saved selections of groups the source no longer contains'));
  assert.deepEqual(words(find(absentSection(), (el) => el.className === 'mb-pills')), ['beta', 'gamma']);
  assert.equal(find(widget.element, (el) => el.className === 'mb-badge').textContent, '0/2 active');

  widget.value = JSON.stringify({ ...value, view: 'groups' });
  const cards = find(widget.element, (el) => el.className === 'mb-list').children;
  assert.deepEqual(cards.map((el) => el.className), ['mb-card mb-group', 'mb-card mb-group', 'mb-absent']);
  const name = (el) => find(el, (child) => child.className === 'mb-name').textContent;
  assert.deepEqual(cards.slice(0, 2).map(name), ['alpha', 'delta']);
  assert.equal(name(cards[2]), 'beta, gamma');
  assert.ok(find(cards[2], (el) => el.textContent === 'Not in source (1)'));

  widget.value = JSON.stringify({ ...state.reconcileWords({ groups: [] }, 'alpha'), view: 'pills' });
  assert.equal(absentSection(), undefined);
  widget.value = JSON.stringify({ ...state.reconcileWords({ groups: [] }, 'alpha'), view: 'groups' });
  assert.equal(absentSection(), undefined);
});

test('loader re-renders only rewrite connected trigger nodes when the words change', async () => {
  const { node, extension } = await harness();
  let writes = 0;
  const target = { comfyClass: 'MooBoxTriggerWords', widgets: [{ name: 'selection', get value() { return '{"source":"","groups":[]}'; }, set value(_) { writes++; } }] };
  node.outputs = [{}, {}, { links: [1] }];
  Object.assign(node.graph, { links: { 1: { target_id: 7 } }, getNodeById: () => target });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1, words: ['a'] }]);
  const before = writes;
  labelled(widget.element, 'Show link and CLIP settings for alpha').click();
  assert.equal(writes, before);
  const enable = labelled(widget.element, 'Enable alpha');
  enable.checked = false;
  enable.dispatchEvent(new Event('change'));
  assert.equal(writes, before + 1);
  widget.onRemove();
});

test('a sent LoRA code is added at once and then completes its file name and trigger words', async () => {
  let changes = 0;
  const { node, extension, loraHandlers, steps } = await harness(async (path) => {
    if (path.includes('/search?q=ink')) return { ok: true, json: async () => ({ names: ['pink.safetensors', 'style\\ink.safetensors'], total: 2 }) };
    if (path.includes('/words?name=style%5Cink.safetensors')) return { ok: true, json: async () => ({ words: ['inked'] }) };
    throw new Error(`unexpected ${path}`);
  });
  assert.deepEqual([...loraHandlers.keys()], ['MooBoxLoraLoader', 'MooBoxLoraTriggers']);
  const handler = loraHandlers.get('MooBoxLoraLoader');
  node.graph.afterChange = () => changes++;
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'old.safetensors', strength: 1, clipStrength: 1, linked: true, active: true, words: [] }]);
  handler.applyLoraCode(node, '<lora:style/ink:0.6>', 'append');
  assert.equal(changes, 1);
  assert.deepEqual(JSON.parse(widget.value).map((entry) => entry.name), ['old.safetensors', 'style/ink']);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(JSON.parse(widget.value)[1], { name: 'style\\ink.safetensors', words: ['inked'], strength: 0.6, clipStrength: 0.6, linked: true, active: true });
  assert.equal(steps.length, 1);
  handler.applyLoraCode(node, '<lora:ink:0.9>', 'replace');
  assert.deepEqual(JSON.parse(widget.value), [{ name: 'style\\ink.safetensors', words: ['inked'], strength: 0.9, clipStrength: 0.9, linked: true, active: true }]);
  widget.onRemove();
});

test('a sent LoRA code with a whole file name keeps that name and reads its words', async () => {
  const { node, extension, loraHandlers } = await harness(async (path) => {
    if (path.includes('/words?name=one.safetensors')) return { ok: true, json: async () => ({ words: ['first'] }) };
    throw new Error(`unexpected ${path}`);
  });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'twins/one.safetensors', strength: 1, clipStrength: 1, linked: true, active: true, words: [] }]);
  loraHandlers.get('MooBoxLoraLoader').applyLoraCode(node, '<lora:one.safetensors:0.6:0.6>', 'append');
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(JSON.parse(widget.value).map((entry) => [entry.name, entry.words]), [['twins/one.safetensors', []], ['one.safetensors', ['first']]]);
  widget.onRemove();
});

test('no script in web/ imports from another pack', async () => {
  const web = new URL('../web/', import.meta.url);
  for (const file of (await readdir(web)).filter((name) => name.endsWith('.js'))) {
    assert.doesNotMatch(await readFile(new URL(file, web), 'utf8'), /\/extensions\/|lora_node_adapters/, file);
  }
});

test('the loader keeps working without the manager', async () => {
  const { node, extension } = await harness();
  assert.equal(extension.setup, undefined);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', active: true, strength: 1, clipStrength: 1, words: [] }]);
  labelled(widget.element, 'Remove alpha').click();
  assert.deepEqual(JSON.parse(widget.value), []);
  widget.onRemove();
});

test('pill view toggles single words and keeps other words in a disabled group off', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection');
  widget.value = JSON.stringify({ ...state.reconcileWords({ groups: [] }, 'alpha, beta'), view: 'pills' });
  assert.equal(find(widget.element, (el) => el.className?.startsWith('mb-card')), undefined);
  labelled(widget.element, 'Toggle word beta').click();
  const saved = JSON.parse(widget.value);
  assert.equal(saved.view, 'pills');
  assert.equal(saved.groups[0].active, true);
  assert.deepEqual(saved.groups[0].items.map((item) => item.active), [false, true]);
  const weight = labelled(widget.element, 'Word weight beta');
  weight.value = '0.6';
  weight.dispatchEvent(new Event('change'));
  assert.equal(JSON.parse(widget.value).groups[0].items[1].strength, 0.6);
  labelled(widget.element, 'Toggle word beta').click();
  assert.equal(JSON.parse(widget.value).groups[0].items[1].active, false);
});

const STACK = [
  { name: 'styles/ink.safetensors', strength: 0.8, clipStrength: 0.8, linked: true, active: true, words: ['ink wash, mono', 'sumi-e'] },
  { name: 'neon.safetensors', strength: 1, clipStrength: 1, linked: true, active: true, words: ['neon'] },
];
const combined = async (fetchApi, manager) => {
  const result = await harness(fetchApi, manager);
  const type = { prototype: {} };
  result.extension.beforeRegisterNodeDef(type, { name: 'MooBoxLoraTriggers' });
  const { widget } = result.extension.getCustomWidgets().MOOBOX_LORATRIGGERS(result.node, 'loras', ['STRING', {}], {});
  const defaultActive = { name: 'default_active', value: true };
  result.node.widgets.push(defaultActive);
  type.prototype.onNodeCreated.call(result.node);
  const output = () => find(widget.element, (el) => el.className?.startsWith('mb-output-text')).textContent;
  const counter = () => find(find(widget.element, (el) => el.className === 'mb-panel mb-output'), (el) => el.className === 'mb-muted').textContent;
  return { ...result, type, widget, defaultActive, output, counter };
};

test('the loader factories ignore the input data ComfyUI passes and only the combined one shows trigger words', async () => {
  const { node, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras', ['STRING', {}], {});
  widget.value = JSON.stringify(STACK);
  assert.equal(labelled(widget.element, 'Toggle word neon of neon.safetensors'), undefined);
  assert.equal(find(widget.element, (el) => el.className === 'mb-panel mb-output'), undefined);
  widget.onRemove();
});

test('a card whose preview does not load leaves the picture out, also after the list is rebuilt, in both loaders', async () => {
  const plain = await harness();
  const loader = plain.extension.getCustomWidgets().MOOBOX_LORAS(plain.node, 'loras').widget;
  for (const { widget, document } of [await combined(), { widget: loader, document: plain.document }]) {
    widget.value = JSON.stringify(STACK);
    const thumbs = () => { const all = []; (function collect(el) { if (el.className === 'mb-thumb mb-lora-thumb') all.push(el); el.children.forEach(collect); })(widget.element); return all; };
    assert.deepEqual(thumbs().map((thumb) => thumb.hidden), [false, false]);
    thumbs()[0].dispatchEvent(new Event('error'));
    assert.deepEqual(thumbs().map((thumb) => thumb.hidden), [true, false]);
    widget.value = JSON.stringify(STACK);
    assert.deepEqual(thumbs().map((thumb) => thumb.hidden), [true, false]);
    assert.equal(thumbs()[1].src, '/moobox-lora/preview?name=neon.safetensors');
    thumbs()[1].dispatchEvent(new Event('pointerenter'));
    assert.deepEqual(document.body.children.map((el) => el.src), ['/moobox-lora/preview?name=neon.safetensors']);
    widget.onRemove();
    assert.equal(document.body.children.length, 0);
  }
});

test('LoRA Loader + Triggers shows the words of each LoRA as pills and outputs the ones that are on', async () => {
  const { widget, output, counter } = await combined();
  widget.value = JSON.stringify(STACK);
  assert.equal(output(), 'ink wash, mono, sumi-e, neon');
  assert.equal(counter(), '2 LoRAs on · 4 words active');
  assert.equal(find(widget.element, (el) => el.className === 'mb-thumb mb-lora-thumb').src, '/moobox-lora/preview?name=styles%2Fink.safetensors');
  assert.ok(find(widget.element, (el) => el.className === 'mb-muted mb-lora-folder' && el.textContent === 'styles'));
  labelled(widget.element, 'Toggle word mono of styles/ink.safetensors').click();
  const weight = labelled(widget.element, 'Word weight sumi-e of styles/ink.safetensors');
  weight.value = '1.3';
  weight.dispatchEvent(new Event('change'));
  const saved = JSON.parse(widget.value);
  assert.deepEqual(saved[0].selection.groups.map((group) => [group.text, group.active, group.items.map((item) => [item.active, item.strength])]),
    [['ink wash, mono', true, [[true, undefined], [false, undefined]]], ['sumi-e', true, [[true, 1.3]]]]);
  assert.equal(saved[1].selection, undefined);
  assert.deepEqual(saved[0].words, STACK[0].words);
  assert.equal(output(), 'ink wash, (sumi-e:1.3), neon');
  assert.equal(counter(), '2 LoRAs on · 3 words active');
  const enable = labelled(widget.element, 'Enable styles/ink.safetensors');
  enable.checked = false;
  enable.dispatchEvent(new Event('change'));
  assert.equal(output(), 'neon');
  assert.equal(counter(), '1 LoRA on · 1 word active');
  assert.equal(find(widget.element, (el) => el.className === 'mb-card mb-lora').dataset.active, 'false');
  assert.equal(JSON.parse(widget.value)[0].selection.groups[1].items[0].strength, 1.3);
  widget.onRemove();
});

test('a group of several words has its own switch and weight, a single word does not', async () => {
  const { widget, output } = await combined();
  widget.value = JSON.stringify(STACK);
  assert.equal(labelled(widget.element, 'Enable group sumi-e of styles/ink.safetensors'), undefined);
  const group = find(widget.element, (el) => el.attributes['aria-label'] === 'Group ink wash, mono of styles/ink.safetensors');
  assert.equal(group.attributes.role, 'group');
  const weight = labelled(group, 'Group weight ink wash, mono of styles/ink.safetensors');
  weight.value = '0.5';
  weight.dispatchEvent(new Event('change'));
  assert.equal(output(), '(ink wash, mono:0.5), sumi-e, neon');
  const enable = labelled(widget.element, 'Enable group ink wash, mono of styles/ink.safetensors');
  enable.checked = false;
  enable.dispatchEvent(new Event('change'));
  assert.equal(output(), 'sumi-e, neon');
  labelled(widget.element, 'Toggle word mono of styles/ink.safetensors').click();
  assert.equal(output(), '(mono:0.5), sumi-e, neon');
  widget.onRemove();
});

test('the copy button copies the output and is disabled without active words', async () => {
  const { navigator, widget, defaultActive, output } = await combined();
  widget.value = JSON.stringify(STACK);
  labelled(widget.element, 'Copy trigger words').click();
  await tick();
  assert.deepEqual(navigator.copied, ['ink wash, mono, sumi-e, neon']);
  assert.ok(find(widget.element, (el) => el.attributes.role === 'status' && el.textContent === 'Copied trigger words'));
  defaultActive.value = false;
  defaultActive.callback(false);
  assert.equal(output(), 'No trigger words are switched on.');
  assert.equal(labelled(widget.element, 'Copy trigger words').disabled, true);
  widget.onRemove();
});

test('default_active only decides groups without a saved choice and its change re-renders the pills', async () => {
  const { widget, defaultActive, output } = await combined();
  widget.value = JSON.stringify(STACK);
  labelled(widget.element, 'Toggle word neon of neon.safetensors').click();
  labelled(widget.element, 'Toggle word neon of neon.safetensors').click();
  assert.equal(output(), 'ink wash, mono, sumi-e, neon');
  defaultActive.value = false;
  defaultActive.callback(false);
  assert.equal(output(), 'neon');
  assert.equal(labelled(widget.element, 'Toggle word sumi-e of styles/ink.safetensors').attributes['aria-pressed'], 'false');
  labelled(widget.element, 'Toggle word sumi-e of styles/ink.safetensors').click();
  assert.equal(output(), 'sumi-e, neon');
  assert.deepEqual(JSON.parse(widget.value)[0].selection.groups.map((group) => group.active), [false, true]);
  widget.onRemove();
});

test('a saved own word is output, keeps its remove button and there is no field to add one', async () => {
  const { widget, output } = await combined();
  const group = (text, extra) => ({ text, active: true, strength: 1, present: true, items: [{ text, active: true }], ...extra });
  widget.value = JSON.stringify([{ ...STACK[1], words: ['neon', 'blue eyes'], selection: { groups: [group('neon'), group('blue eyes', { custom: true })] } }]);
  assert.equal(output(), 'neon, blue eyes');
  assert.equal(labelled(widget.element, 'Add a trigger word to neon.safetensors'), undefined);
  assert.equal(labelled(widget.element, 'Remove word neon of neon.safetensors'), undefined);
  labelled(widget.element, 'Toggle word neon of neon.safetensors').click();
  labelled(widget.element, 'Remove word blue eyes of neon.safetensors').click();
  const [saved] = JSON.parse(widget.value);
  assert.deepEqual([saved.words, saved.selection.groups.map((item) => item.text)], [['neon'], ['neon']]);
  assert.equal(labelled(widget.element, 'Toggle word blue eyes of neon.safetensors'), undefined);
  widget.onRemove();
});

test('a LoRA without words says so and an empty list hides the output', async () => {
  const { widget, output } = await combined();
  widget.value = JSON.stringify([{ name: 'plain.safetensors', strength: 1, clipStrength: 1, active: true, words: [] }]);
  assert.ok(find(widget.element, (el) => el.textContent === 'No trigger words'));
  assert.equal(output(), 'No trigger words are switched on.');
  assert.equal(find(widget.element, (el) => el.className === 'mb-panel mb-output').hidden, false);
  widget.value = '[]';
  assert.ok(find(widget.element, (el) => el.textContent === 'Search above and choose a result to add your first LoRA. Use the eye button on its card to show its trigger words and switch them on.'));
  assert.equal(find(widget.element, (el) => el.className === 'mb-panel mb-output').hidden, true);
  widget.onRemove();
});

test('LoRA Loader + Triggers never writes to connected Trigger Words nodes', async () => {
  const { node, type, widget } = await combined();
  let writes = 0;
  const target = { comfyClass: 'MooBoxTriggerWords', widgets: [{ name: 'selection', get value() { return '{"source":"","groups":[]}'; }, set value(_) { writes++; } }] };
  node.outputs = [{}, {}, { links: [1] }];
  Object.assign(node.graph, { links: { 1: { target_id: 7 } }, getNodeById: () => target });
  widget.value = JSON.stringify(STACK);
  labelled(widget.element, 'Toggle word neon of neon.safetensors').click();
  type.prototype.onExecuted.call(node, { file_words: [] });
  type.prototype.onConnectionsChange.call(node, 1, 0, true);
  assert.equal(writes, 0);
  widget.onRemove();
});

test('a run fills in the words read from the file only for entries without words', async () => {
  const { node, type, widget, output } = await combined();
  node.graph.afterChange = () => assert.fail('a run is not an undo step');
  widget.value = JSON.stringify([{ name: 'bare', strength: 1, active: true, words: [] }, { name: 'kept', strength: 1, active: true, words: ['mine'] }]);
  type.prototype.onExecuted.call(node, {});
  type.prototype.onExecuted.call(node, { file_words: [] });
  type.prototype.onExecuted.call(node, { file_words: [['gone', ['x']], ['kept', ['other']]] });
  assert.deepEqual(JSON.parse(widget.value).map((entry) => entry.words), [[], ['mine']]);
  type.prototype.onExecuted.call(node, { file_words: [['bare', ['from file', 'two']]] });
  assert.deepEqual(JSON.parse(widget.value).map((entry) => entry.words), [['from file', 'two'], ['mine']]);
  assert.equal(output(), 'from file, two, mine');
  assert.ok(labelled(widget.element, 'Toggle word two of bare'));
  widget.onRemove();
});

test('a sent LoRA code reaches LoRA Loader + Triggers and keeps the choices of LoRAs that stay', async () => {
  const { node, widget, loraHandlers, output } = await combined(async (path) => {
    if (path.includes('/search?q=ink')) return ok({ names: ['style\\ink.safetensors'], total: 1 });
    if (path.includes('/words?name=style%5Cink.safetensors')) return ok({ words: ['inked'] });
    throw new Error(`unexpected ${path}`);
  });
  widget.value = JSON.stringify([STACK[1]]);
  labelled(widget.element, 'Toggle word neon of neon.safetensors').click();
  loraHandlers.get('MooBoxLoraTriggers').applyLoraCode(node, '<lora:neon:0.5><lora:style/ink:0.6>', 'append');
  await settle();
  const saved = JSON.parse(widget.value);
  assert.deepEqual(saved.map((entry) => [entry.name, entry.strength, entry.words]), [['neon.safetensors', 0.5, ['neon']], ['style\\ink.safetensors', 0.6, ['inked']]]);
  assert.equal(saved[0].selection.groups[0].items[0].active, false);
  assert.equal(output(), 'inked');
  widget.onRemove();
});

test('a prepended LoRA code puts new LoRAs first in one undo step, completes only those and starts their words by default_active', async () => {
  const paths = [];
  const { node, widget, defaultActive, loraHandlers, output } = await combined(async (path) => {
    paths.push(path);
    if (path.includes('/search?q=ink')) return ok({ names: ['style\\ink.safetensors'], total: 1 });
    if (path.includes('/words?name=style%5Cink.safetensors')) return ok({ words: ['inked'] });
    throw new Error(`unexpected ${path}`);
  });
  let changes = 0;
  node.graph.afterChange = () => changes++;
  defaultActive.value = false;
  widget.value = JSON.stringify([STACK[1]]);
  labelled(widget.element, 'Toggle word neon of neon.safetensors').click();
  changes = 0;
  paths.length = 0;
  loraHandlers.get('MooBoxLoraTriggers').applyLoraCode(node, '<lora:style/ink:0.6><lora:neon:0.5>', 'prepend');
  assert.equal(changes, 1);
  await settle();
  const saved = JSON.parse(widget.value);
  assert.deepEqual(saved.map((entry) => [entry.name, entry.strength, entry.words]), [['style\\ink.safetensors', 0.6, ['inked']], ['neon.safetensors', 0.5, ['neon']]]);
  assert.ok(paths.every((path) => !path.includes('neon')));
  assert.equal(saved[1].selection.groups[0].items[0].active, true);
  assert.equal(output(), 'neon');
  widget.onRemove();
});

test('removing LoRA Loader + Triggers leaves nothing behind: popover, Quick Pick, preview, requests and timers', async () => {
  const paths = [];
  const signals = [];
  const { node, document, type, widget } = await combined((path, options = {}) => {
    if (contentRead(path, options)) return new Promise(() => {});
    paths.push(path);
    signals.push(options.signal);
    return new Promise(() => {});
  }, MANAGER);
  widget.value = JSON.stringify(STACK);
  const thumb = find(widget.element, (el) => el.className === 'mb-thumb mb-lora-thumb');
  const removeNode = () => { type.prototype.onRemoved.call(node); widget.onRemove(); };

  thumb.dispatchEvent(new Event('pointerenter'));
  assert.deepEqual(document.body.children.map((el) => el.className), ['mb-popup mb-preview']);
  thumb.dispatchEvent(new Event('pointerleave'));
  assert.equal(document.body.children.length, 0);

  thumb.dispatchEvent(new Event('pointerenter'));
  labelled(widget.element, 'Show details for neon.safetensors').click();
  const search = find(widget.element, (el) => el.type === 'search');
  search.value = 'ink';
  search.dispatchEvent(new Event('input'));
  assert.equal(document.body.children.length, 2);
  assert.equal(document.listeners.size, 2);
  removeNode();
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  assert.ok(signals.length > 0 && signals.every((signal) => signal.aborted));
  const requests = paths.length;
  await new Promise((resolve) => setTimeout(resolve, 220));
  assert.equal(paths.length, requests);

  labelled(widget.element, 'Quick Pick from MooBox').click();
  assert.equal(document.body.children.length, 1);
  removeNode();
  assert.equal(document.body.children.length, 0);
  assert.equal(document.listeners.size, 0);
  assert.ok(signals.every((signal) => signal.aborted));
});

const LEVELS = { count: 4, items: [{ relative_path: 'top', model_name: 'Top', nsfw: 1, preview_nsfw_level: 1 }], folders: {
  styles: { count: 2, items: [{ relative_path: 'styles\\ink.safetensors', model_name: 'Ink', nsfw: 8, preview_nsfw_level: 8 }, { relative_path: 'styles\\soft.safetensors', model_name: 'Soft', nsfw: 2, preview_nsfw_level: 2 }], folders: {} },
  adult: { count: 1, items: [{ relative_path: 'adult\\x.safetensors', model_name: 'X', nsfw: 16, preview_nsfw_level: 16 }], folders: {} },
} };
const contentApi = (paths, settings) => quickPickApi(paths, {
  '/lm/settings': settings ? ok({ settings }) : { ok: false, status: 500 },
  '/lm/loras/folder-index': ok({ success: true, root: LEVELS }),
  '/lm/loras/relative-paths': ok({ success: true, relative_paths: ['styles\\ink.safetensors', 'new.safetensors'],
    items: [{ relative_path: 'styles\\ink.safetensors', model_name: 'Ink' }, { relative_path: 'new.safetensors', model_name: 'New' }] }),
});
const inlineSearch = async (widget, text) => {
  const search = find(widget.element, (el) => el.type === 'search');
  search.value = text;
  search.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  await settle();
  return find(widget.element, (el) => el.className === 'mb-results').children;
};

test('show_only_sfw hides NSFW LoRAs from the search, Quick Pick folders and search but keeps a chosen one', async () => {
  const paths = [];
  const { widget, dialog } = await openQuickPick(contentApi(paths, { show_only_sfw: true, blur_mature_content: true }));
  widget.value = JSON.stringify([{ name: 'styles\\ink.safetensors', strength: 1, clipStrength: 1, words: [] }]);
  assert.ok(labelled(widget.element, 'Remove styles\\ink.safetensors'));
  assert.deepEqual(rowLabels(dialog), ['Open folder styles, 1 LoRA', 'Add top']);
  const input = labelled(dialog, 'Search LoRAs');
  input.value = 'i';
  input.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  await settle();
  assert.deepEqual(rowLabels(dialog), ['Add new.safetensors']);
  const results = await inlineSearch(widget, 'i');
  assert.deepEqual(results.map((choice) => choice.attributes['aria-label']), ['Add new.safetensors']);
  widget.onRemove();
});

test('blur_mature_content blurs mature previews of cards, results and the hover preview only', async () => {
  const paths = [];
  const { document, widget } = await combined(contentApi(paths, { show_only_sfw: false, blur_mature_content: true }), MANAGER);
  widget.value = JSON.stringify(STACK);
  await settle();
  const cardThumbs = [];
  (function collect(el) { if (el.className === 'mb-thumb mb-lora-thumb') cardThumbs.push(el); el.children.forEach(collect); })(widget.element);
  assert.deepEqual(cardThumbs.map((thumb) => thumb.classes.has('mb-mature')), [true, false]);
  cardThumbs[0].dispatchEvent(new Event('pointerenter'));
  assert.equal(document.body.children[0].classes.has('mb-mature'), true);
  cardThumbs[1].dispatchEvent(new Event('pointerenter'));
  assert.equal(document.body.children[0].classes.has('mb-mature'), false);
  cardThumbs[1].dispatchEvent(new Event('pointerleave'));
  const results = await inlineSearch(widget, 'i');
  assert.deepEqual(results.map((choice) => [choice.attributes['aria-label'], choice.children[0].classes.has('mb-mature')]), [['Add styles\\ink.safetensors', true], ['Add new.safetensors', false]]);
  widget.onRemove();
});

test('without the content settings nothing is hidden or blurred', async () => {
  const paths = [];
  const { widget } = await combined(contentApi(paths), MANAGER);
  widget.value = JSON.stringify(STACK);
  await settle();
  const results = await inlineSearch(widget, 'i');
  assert.deepEqual(results.map((choice) => [choice.attributes['aria-label'], choice.children[0].classes.has('mb-mature')]), [['Add styles\\ink.safetensors', false], ['Add new.safetensors', false]]);
  assert.equal(find(widget.element, (el) => el.className === 'mb-thumb mb-lora-thumb').classes.has('mb-mature'), false);
  widget.onRemove();
});
test('trigger words of a LoRA card follow the hide setting until its eye button is used', async () => {
  const { node, extension, hideWords } = await harness();
  hideWords.value = true;
  const { widget } = extension.getCustomWidgets().MOOBOX_LORATRIGGERS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', active: true, strength: 1, clipStrength: 1, words: ['one'] }, { name: 'beta', active: true, strength: 1, clipStrength: 1, words: ['two'], wordsHidden: false }]);
  const root = widget.element;
  assert.equal(labelled(root, 'Toggle word one of alpha'), undefined);
  assert.ok(labelled(root, 'Toggle word two of beta'));
  labelled(root, 'Show trigger words of alpha').click();
  assert.equal(JSON.parse(widget.value)[0].wordsHidden, false);
  assert.ok(labelled(root, 'Toggle word one of alpha'));
  widget.onRemove();
});

const FIT = { family: 'Anima', size: '2B', exact: true, fit: 'remap', applied: 28, used: 28 };
const every = (root, className) => [...(root.className === className ? [root] : []), ...root.children.flatMap((child) => every(child, className))];
const tags = (widget) => every(widget.element, 'mb-fit').map((el) => (el.hidden ? '' : el.textContent));
const answered = (body) => ({ ok: true, json: async () => body });

// A loader whose model input comes from a Load Combined node with `model.name`; `asked` collects the bodies of the label requests.
async function connected({ type = 'MooBoxLoraTriggers', fetchApi, manager, fit, nodeOutputs, name = 'big.safetensors' } = {}) {
  const asked = [], paths = [], signals = [];
  const made = await harness(async (path, options) => {
    paths.push(path);
    if (path.startsWith('/moobox-model/family')) return answered(path.includes('big') ? { anima: true, blocks: 52 } : path.includes('sdxl') ? { anima: false, blocks: null } : { anima: true, blocks: 28 });
    return fetchApi(path);
  }, manager, { nodeOutputs, fit: async (body, options) => {
    asked.push(body);
    signals.push(options.signal);
    return fit ? fit(body) : answered({ loras: Object.fromEntries(body.names.map((item) => [item, body.auto_remap ? FIT : { ...FIT, fit: 'mismatch' }])) });
  } });
  const { node, extension } = made;
  const model = { name: 'unet_name', value: name };
  const origin = { id: 1, mode: 0, graph: node.graph, inputs: [], widgets: [model] };
  Object.assign(node, { id: 2, inputs: [{ name: 'model', type: 'MODEL', link: 5 }], setDirtyCanvas() {} });
  Object.assign(node.graph, { isRootGraph: true, getLink: (id) => (id === 5 ? { origin_id: 1, origin_slot: 0 } : undefined), getNodeById: (id) => (id === 1 ? origin : null) });
  const nodeType = { prototype: {} };
  extension.beforeRegisterNodeDef(nodeType, { name: type });
  const { widget } = extension.getCustomWidgets()[type === 'MooBoxLoraLoader' ? 'MOOBOX_LORAS' : 'MOOBOX_LORATRIGGERS'](node, 'loras');
  const remap = { name: 'auto_remap', value: true };
  node.widgets.push(remap);
  nodeType.prototype.onNodeCreated.call(node);
  const pill = () => { const el = find(widget.element, (item) => item.className === 'mb-badge mb-model-size'); return el.hidden ? '' : `${el.textContent} | ${el.title}`; };
  return { ...made, widget, type: nodeType.prototype, model, remap, asked, paths, signals, pill };
}
const LORA = (name) => ({ name, active: true, strength: 1, clipStrength: 1, words: ['w'] });

test('the cards show the size labels and the size of the connected model, with one request per change', async () => {
  for (const type of ['MooBoxLoraLoader', 'MooBoxLoraTriggers']) {
    const { widget, model, remap, asked, paths, pill } = await connected({ type });
    await settle();
    assert.deepEqual([asked.length, pill()], [0, 'Anima 3.8B | Size of the connected model: big.safetensors'], 'no request without LoRAs');
    widget.value = JSON.stringify([LORA('b'), LORA('a')]);
    await settle();
    const card = find(widget.element, (el) => el.className === 'mb-card mb-lora');
    assert.deepEqual(tags(widget), ['2B → 3.8B', '2B → 3.8B']);
    assert.deepEqual(asked, [{ names: ['a', 'b'], model_blocks: 52, auto_remap: true }]);
    // Another order, a strength or the pointer entering asks nothing.
    labelled(widget.element, 'Move b down').click();
    widget.element.dispatchEvent(new Event('pointerenter'));
    await settle();
    assert.equal(asked.length, 1);
    remap.value = false;
    remap.callback(false);
    await settle();
    assert.deepEqual([asked.length, asked[1].auto_remap, tags(widget)[0]], [2, false, '2B ≠ 3.8B']);
    const same = find(widget.element, (el) => el.className === 'mb-card mb-lora');
    model.value = 'small.safetensors';
    widget.element.dispatchEvent(new Event('pointerenter'));
    await settle();
    assert.deepEqual([asked.length, asked[2].model_blocks, pill().slice(0, 8)], [3, 28, 'Anima 2B']);
    assert.equal(find(widget.element, (el) => el.className === 'mb-card mb-lora'), same, 'labels change in place');
    assert.notEqual(card, undefined);
    assert.equal(paths.filter((path) => path.startsWith('/moobox-model/')).length, 2, 'one request per model name');
    widget.onRemove();
  }
});

test('No CLIP shows only for a LoRA that is known to have no text encoder part', async () => {
  const parts = { a: false, b: true, c: null };
  const { widget } = await connected({ fit: (body) => answered({ loras: Object.fromEntries(body.names.map((name) => [name, { ...FIT, text_encoder: parts[name] }])) }) });
  widget.value = JSON.stringify([LORA('a'), LORA('b'), LORA('c'), LORA('d')]);
  const hidden = () => [0, 1, 2, 3].map((index) => every(widget.element, 'mb-lora-details')[index].children.find((el) => el.className?.endsWith('mb-no-clip')).hidden);
  assert.deepEqual(hidden(), [true, true, true, true], 'nothing before the answer');
  await settle();
  assert.deepEqual(hidden(), [false, true, true, true]);
  widget.onRemove();
});

test('a failing label request and a model that is not Anima leave the cards without labels', async () => {
  const failing = await connected({ fit: () => ({ ok: false, status: 404 }) });
  failing.widget.value = JSON.stringify([LORA('a')]);
  await settle();
  assert.deepEqual(tags(failing.widget), ['']);
  failing.widget.onRemove();
  // The last run does not stand in for a model that was found and is not Anima.
  const other = await connected({ name: 'sdxl.safetensors', nodeOutputs: { 2: { anima: [{ blocks: 52, loras: [] }] } } });
  other.widget.value = JSON.stringify([LORA('a')]);
  other.type.onConfigure.call(other.node);
  await settle();
  assert.deepEqual([other.pill(), other.asked.at(-1).model_blocks], ['', null]);
  other.widget.onRemove();
});

test('without a model in the graph the last run tells the size, also after undo, until another model is connected', async () => {
  const { node, widget, type, asked, pill } = await connected({ nodeOutputs: { 2: { anima: [{ blocks: 40, loras: [] }] } } });
  node.inputs[0].link = null;
  widget.value = JSON.stringify([LORA('a')]);
  type.onConfigure.call(node);
  await settle();
  assert.deepEqual([pill(), asked.at(-1).model_blocks], ['Anima 2.9B | Size of the connected model: from the last run', 40]);
  type.onExecuted.call(node, { anima: [{ blocks: 28, loras: [] }] });
  await settle();
  assert.equal(pill().slice(0, 8), 'Anima 2B');
  type.onConnectionsChange.call(node, 1, 0, false);
  await settle();
  assert.deepEqual([pill(), asked.at(-1).model_blocks], ['', null]);
  node.inputs[0].link = 5;
  type.onExecuted.call(node, { anima: [{ blocks: 28, loras: [] }] });
  await settle();
  assert.equal(pill().slice(0, 10), 'Anima 3.8B');
  widget.onRemove();
});

test('removing the node aborts the label request and later events ask nothing', async () => {
  let release;
  const { node, widget, type, asked, signals } = await connected({ fit: () => new Promise((resolve) => { release = resolve; }) });
  widget.value = JSON.stringify([LORA('a')]);
  await settle();
  widget.onRemove();
  assert.equal(signals[0].aborted, true);
  release(answered({ loras: { a: FIT } }));
  widget.element.dispatchEvent(new Event('pointerenter'));
  type.onExecuted.call(node, { anima: [{ blocks: 28, loras: [] }] });
  await settle();
  assert.deepEqual([asked.length, tags(widget)], [1, ['']]);
});

test('the search passes the model size and labels its results; a page of MooBox LM is ordered by fit', async () => {
  const kinds = { 'none.safetensors': null, 'cut.safetensors': 'partial', 'map.safetensors': 'remap', 'fit.safetensors': 'same' };
  const names = Object.keys(kinds);
  const fit = (body) => answered({ loras: Object.fromEntries(body.names.map((name) => [name, { ...FIT, size: kinds[name] && '2B', fit: kinds[name], applied: 20 }])) });
  const native = await connected({ fit, fetchApi: async () => answered({ names, total: names.length }) });
  await settle();
  await inlineSearch(native.widget, 'x');
  await settle();
  assert.ok(native.paths.includes('/moobox-lora/search?q=x&model_blocks=52'));
  const shown = (widget) => find(widget.element, (el) => el.className === 'mb-results').children.map((choice) => [choice.attributes['aria-label'], tags({ element: choice })[0]]);
  assert.deepEqual(shown(native.widget), [['Add none.safetensors', ''], ['Add cut.safetensors', '2B → 3.8B · 20/28'], ['Add map.safetensors', '2B → 3.8B'], ['Add fit.safetensors', '2B']]);
  native.widget.onRemove();
  const managed = await connected({ fit, manager: true, fetchApi: async (path) => (path.startsWith('/lm/loras/relative-paths') ? answered({ relative_paths: names }) : { ok: false }) });
  await settle();
  await inlineSearch(managed.widget, 'x');
  await settle();
  assert.deepEqual(shown(managed.widget).map(([name]) => name), ['Add fit.safetensors', 'Add map.safetensors', 'Add cut.safetensors', 'Add none.safetensors']);
  managed.widget.onRemove();
});

test('a re-render keeps the focus in the widget, on the same control when it is still there', async () => {
  const { node, document, extension } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORATRIGGERS(node, 'loras');
  const root = widget.element;
  widget.value = JSON.stringify([LORA('a'), LORA('b')]);
  const use = (name, act = (el) => el.click()) => { const el = labelled(root, name); el.focus(); act(el); return el; };
  const old = use('Enable a', (el) => { el.checked = false; el.dispatchEvent(new Event('change')); });
  assert.equal(document.activeElement, labelled(root, 'Enable a'));
  assert.notEqual(document.activeElement, old);
  use('Hide trigger words of a');
  assert.equal(document.activeElement, labelled(root, 'Show trigger words of a'));
  use('Show link and CLIP settings for a');
  assert.equal(document.activeElement, labelled(root, 'Hide link and CLIP settings for a'));
  use('Hide the output');
  assert.equal(document.activeElement, labelled(root, 'Show the output'));
  use('Remove a');
  assert.equal(document.activeElement, root);
  // A changed field reports its change after the focus left it.
  document.activeElement = document.body;
  widget.value = JSON.stringify([LORA('b')]);
  assert.equal(document.activeElement, document.body);
  root.hovered = true;
  widget.value = JSON.stringify([LORA('b')]);
  assert.equal(document.activeElement, root);
  // The focus of something else on the page is left alone.
  const elsewhere = document.createElement('input');
  elsewhere.focus();
  widget.value = JSON.stringify([LORA('b')]);
  assert.equal(document.activeElement, elsewhere);
  widget.onRemove();
  const words = extension.getCustomWidgets().MOOBOX_TRIGGERS(node, 'selection').widget;
  words.value = JSON.stringify(state.reconcileWords({ groups: [] }, 'one, two'));
  labelled(words.element, 'Toggle word one').focus();
  labelled(words.element, 'Toggle word one').click();
  assert.equal(document.activeElement, labelled(words.element, 'Toggle word one'));
  words.onRemove();
});

const press = (target, name, type = 'keydown') => target.dispatchEvent(Object.assign(new Event(type), { key: name }));

test('every action in a LoRA node is its own undo step and a held arrow key is one', async () => {
  const { node, extension, steps } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([LORA('a'), LORA('b')]);
  const root = widget.element;
  const toggle = labelled(root, 'Enable a');
  toggle.checked = false;
  toggle.dispatchEvent(new Event('change'));
  assert.equal(steps.length, 1);
  labelled(root, 'Remove b').click();
  assert.equal(steps.length, 2);
  assert.equal(JSON.parse(steps[0]).length, 2);
  const typed = labelled(root, 'Model strength a');
  typed.value = '0.5';
  typed.dispatchEvent(new Event('change'));
  assert.equal(steps.length, 3);
  for (let index = 0; index < 4; index++) {
    const strength = labelled(root, 'Model strength a');
    // A real field holds text.
    let text = String(strength.value);
    Object.defineProperty(strength, 'value', { get: () => text, set: (value) => { text = String(value); } });
    press(strength, 'ArrowUp');
  }
  assert.equal(steps.length, 3);
  press(labelled(root, 'Model strength a'), 'ArrowUp', 'keyup');
  assert.equal(steps.length, 4);
  assert.equal(JSON.parse(steps[3])[0].strength, 0.7);
  widget.onRemove();
});

test('an invalid strength goes back to the last valid one and the tooltip names the arrow keys', async () => {
  const { node, extension, steps } = await harness();
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ ...LORA('a'), strength: 0.8, clipStrength: 0.8 }]);
  const strength = labelled(widget.element, 'Model strength a');
  assert.equal(strength.title, 'Model strength a · Up/Down: 0.05');
  for (const text of ['', 'abc']) {
    strength.value = text;
    strength.dispatchEvent(new Event('change'));
    assert.equal(strength.value, 0.8);
  }
  assert.equal(JSON.parse(widget.value)[0].strength, 0.8);
  assert.equal(steps.length, 0);
  widget.onRemove();
});

test('the results close when the focus leaves the search and on Escape, and open again on focus', async () => {
  const paths = [];
  const { node, extension } = await harness(async (path) => { paths.push(path); return ok({ names: ['a.safetensors'], total: 1 }); });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  const area = find(widget.element, (el) => el.className === 'mb-search-area');
  const results = find(widget.element, (el) => el.className === 'mb-results');
  const leave = (relatedTarget) => area.dispatchEvent(Object.assign(new Event('focusout'), { relatedTarget }));
  const wait = () => new Promise((resolve) => setTimeout(resolve, 220));
  await inlineSearch(widget, 'a');
  assert.equal(loaderStatus(widget), '1 match. Choose a result or press Enter to add it.');
  leave(results.children[0]);
  assert.equal(results.children.length, 1);
  leave(widget.element);
  assert.equal(results.children.length, 0);
  assert.equal(loaderStatus(widget), '');
  // A family chosen meanwhile does not open them over the list.
  widget.refreshSearch();
  await settle();
  assert.equal(results.children.length, 0);
  search.dispatchEvent(new Event('focus'));
  await settle();
  assert.equal(results.children.length, 1);
  press(search, 'Escape');
  assert.equal(results.children.length, 0);
  assert.equal(loaderStatus(widget), '');
  const asked = paths.length;
  for (const close of [() => press(search, 'Escape'), () => leave(null), () => widget.onRemove()]) {
    search.dispatchEvent(new Event('input'));
    close();
    await wait();
    assert.equal(paths.length, asked);
    assert.equal(results.children.length, 0);
  }
});

test('removing the node aborts the search that the focus opened again', async () => {
  const signals = [];
  const { node, extension } = await harness((path, { signal }) => { signals.push(signal); return new Promise(() => {}); });
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const search = find(widget.element, (el) => el.type === 'search');
  search.value = 'a';
  search.dispatchEvent(new Event('focus'));
  assert.deepEqual(signals.map((signal) => signal.aborted), [false]);
  widget.onRemove();
  assert.deepEqual(signals.map((signal) => signal.aborted), [true]);
});

test('leaving the search keeps a status text that is not about the search', async () => {
  const { widget, dialog } = await openStacks(stackApi([]));
  key(labelled(dialog, 'Search Preset Stacks'), 'Enter');
  await settle();
  const note = loaderStatus(widget);
  assert.match(note, /^Skipped 2 LoRAs/);
  find(widget.element, (el) => el.className === 'mb-search-area').dispatchEvent(Object.assign(new Event('focusout'), { relatedTarget: null }));
  assert.equal(loaderStatus(widget), note);
  widget.onRemove();
});

test('both loaders show the folder of a LoRA on its card', async () => {
  for (const kind of ['MOOBOX_LORAS', 'MOOBOX_LORATRIGGERS']) {
    const { node, extension } = await harness();
    const { widget } = extension.getCustomWidgets()[kind](node, 'loras');
    widget.value = JSON.stringify([LORA('sdxl/styles/ink.safetensors'), LORA('top.safetensors')]);
    const folders = [];
    (function collect(el) { if (el.className === 'mb-muted mb-lora-folder') folders.push(el.textContent); el.children.forEach(collect); })(widget.element);
    assert.deepEqual(folders, ['sdxl / styles'], kind);
    widget.onRemove();
  }
});

test('a search without matches names the family filter', async () => {
  const { node, extension } = await harness(async () => ok({ names: [], total: 0 }));
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  const family = { name: 'family', value: 'Any' };
  node.widgets.push(family);
  await inlineSearch(widget, 'x');
  assert.equal(loaderStatus(widget), 'No matching LoRAs');
  family.value = 'SDXL';
  await inlineSearch(widget, 'x');
  assert.equal(loaderStatus(widget), 'No matches in family SDXL');
  widget.onRemove();
});

test('picking a LoRA that is already in the list says so and changes nothing', async () => {
  const { node, document, extension, steps } = await harness(async () => ok({ names: ['a.safetensors'], total: 1 }));
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([LORA('a.safetensors')]);
  const before = widget.value;
  (await inlineSearch(widget, 'a'))[0].click();
  await settle();
  assert.equal(loaderStatus(widget), 'Already in the list');
  assert.equal(widget.value, before);
  assert.equal(steps.length, 0);
  assert.equal(find(widget.element, (el) => el.className === 'mb-results').children.length, 0);
  assert.equal(document.activeElement, find(widget.element, (el) => el.type === 'search'));
  widget.onRemove();
});

const missing = (widget) => every(widget.element, 'mb-badge mb-stack-missing').map((el) => !el.hidden);

test('a card says missing only when a successful answer leaves its LoRA out, and no longer once the file is back', async () => {
  for (const type of ['MooBoxLoraLoader', 'MooBoxLoraTriggers']) {
    const pending = [];
    const { widget } = await connected({ type, fit: (body) => new Promise((resolve) => { pending.push({ body, resolve }); }) });
    const reply = async (names) => { pending.at(-1).resolve(answered({ loras: Object.fromEntries(names.map((name) => [name, { family: 'SDXL', size: null, fit: null }])) })); await settle(); };
    const saved = JSON.stringify([LORA('here'), LORA('gone')]);
    widget.value = saved;
    await settle();
    assert.deepEqual(missing(widget), [false, false], 'not while the answer is pending');
    await reply(['here']);
    assert.deepEqual(missing(widget), [false, true]);
    assert.equal(widget.value, saved);
    // A LoRA the last answer was not asked for is unknown, not missing.
    widget.value = JSON.stringify([LORA('here'), LORA('gone'), LORA('new')]);
    await settle();
    assert.deepEqual(missing(widget), [false, true, false]);
    await reply(['here', 'new']);
    assert.deepEqual(missing(widget), [false, true, false]);
    const asked = pending.length;
    widget.element.dispatchEvent(new Event('pointerenter'));
    await settle();
    assert.equal(pending.length, asked + 1, 'asked again while a file is missing');
    await reply(['here', 'gone', 'new']);
    assert.deepEqual(missing(widget), [false, false, false]);
    widget.element.dispatchEvent(new Event('pointerenter'));
    await settle();
    assert.equal(pending.length, asked + 1);
    widget.onRemove();
  }
});

test('a LoRA saved with the folder of another system counts as listed under the file ComfyUI finds', async () => {
  const saved = { ...LORA('Win\\ink.safetensors'), strength: 0.5, clipStrength: 0.5 };
  const { widget } = await connected({ fit: (body) => answered({ loras: Object.fromEntries(body.names.map((name) => [name, { file: name === saved.name ? 'styles/ink.safetensors' : name, family: 'SDXL', size: null, fit: null }])) }) });
  widget.value = JSON.stringify([saved]);
  await settle();
  widget.applyCode('<lora:styles/ink:0.9:0.9>', 'append');
  const entries = JSON.parse(widget.value);
  assert.deepEqual(entries.map((entry) => [entry.name, entry.strength]), [[saved.name, 0.9]]);
  assert.deepEqual(missing(widget), [false]);
  widget.onRemove();
});

test('a failed request never marks a LoRA as missing', async () => {
  for (const fit of [() => ({ ok: false, status: 500 }), () => { throw new Error('offline'); }]) {
    const { widget, asked } = await connected({ fit });
    widget.value = JSON.stringify([LORA('a')]);
    await settle();
    assert.deepEqual([asked.length, missing(widget)], [1, [false]]);
    widget.onRemove();
  }
});

test('a card with words counts the ones that are on, also while they are hidden', async () => {
  const { node, extension, hideWords } = await harness(async (path) => ok(path.startsWith('/moobox-lora/words') ? { words: ['late, later'] } : { names: ['sent.safetensors'] }));
  hideWords.value = true;
  const { widget } = extension.getCustomWidgets().MOOBOX_LORATRIGGERS(node, 'loras');
  const counts = () => every(widget.element, 'mb-muted mb-word-count').map((el) => el.textContent);
  widget.value = JSON.stringify([{ ...STACK[0], name: 'ink' }, { ...STACK[1], name: 'plain', words: [] }]);
  assert.deepEqual(counts(), ['0/3', ''], 'an empty slot without words');
  assert.deepEqual(every(widget.element, 'mb-muted mb-word-count').map((el) => el.title || ''), ['Trigger words switched on', '']);
  labelled(widget.element, 'Show trigger words of ink').click();
  assert.deepEqual(counts(), ['0/3', '']);
  labelled(widget.element, 'Toggle word sumi-e of ink').click();
  assert.deepEqual(counts(), ['1/3', '']);
  const group = labelled(widget.element, 'Enable group ink wash, mono of ink');
  group.checked = true;
  group.dispatchEvent(new Event('change'));
  assert.deepEqual(counts(), ['3/3', '']);
  labelled(widget.element, 'Hide trigger words of ink').click();
  assert.deepEqual(counts(), ['3/3', '']);
  widget.applyCode('<lora:sent:1:1>', 'append');
  assert.deepEqual(counts(), ['3/3', '', '']);
  await settle();
  assert.deepEqual(counts(), ['3/3', '', '0/2']);
  widget.onRemove();
  const loader = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras').widget;
  loader.value = JSON.stringify(STACK);
  assert.deepEqual(every(loader.element, 'mb-muted mb-word-count'), []);
  loader.onRemove();
});

test('a popover opens above its button when it does not fit below and there is more room above', async () => {
  const { node, document, extension } = await harness(async () => ({ ok: false, status: 404 }), MANAGER);
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }]);
  const make = document.createElement;
  // The window is 800px high.
  const place = (top, height) => {
    document.createElement = (tag) => Object.assign(make(tag), { offsetHeight: height });
    const info = labelled(widget.element, 'Show details for alpha');
    info.getBoundingClientRect = () => ({ left: 0, right: 30, top, bottom: top + 30 });
    info.click();
    const { style } = document.body.children[0];
    info.click();
    assert.equal(document.body.children.length, 0);
    return [style.top, style.bottom, style.maxHeight];
  };
  assert.deepEqual(place(100, 300), ['134px', undefined, '480px'], 'no higher than 480px');
  assert.deepEqual(place(500, 100), ['534px', undefined, '258px']);
  assert.deepEqual(place(500, 300), [undefined, '304px', '480px']);
  assert.deepEqual(place(740, 40), [undefined, '64px', '480px'], 'a box that still has to fill up');
  assert.deepEqual(place(300, 900), ['334px', undefined, '458px'], 'more room below');
  widget.onRemove();
});

test('the wheel closes a popover except inside it, and its listener goes with the popover', async () => {
  const { node, document, extension } = await harness(async () => ({ ok: false, status: 404 }), MANAGER);
  const wheels = new Set();
  const { addEventListener, removeEventListener } = document;
  document.addEventListener = (type, listener, options) => { if (type === 'wheel') wheels.add(listener); addEventListener(type, listener, options); };
  document.removeEventListener = (type, listener, options) => { if (type === 'wheel') wheels.delete(listener); removeEventListener(type, listener, options); };
  const { widget } = extension.getCustomWidgets().MOOBOX_LORAS(node, 'loras');
  widget.value = JSON.stringify([{ name: 'alpha', strength: 1, clipStrength: 1 }]);
  const info = labelled(widget.element, 'Show details for alpha');
  assert.equal(wheels.size, 0);
  for (const target of [new Element(), info]) {
    info.click();
    assert.equal(wheels.size, 1);
    const [wheel] = wheels;
    wheel({ target: document.body.children[0].children[0] });
    assert.equal(document.body.children.length, 1);
    wheel({ target });
    assert.deepEqual([document.body.children.length, wheels.size, document.listeners.size], [0, 0, 0]);
  }
  info.click();
  widget.onRemove();
  assert.deepEqual([wheels.size, document.listeners.size], [0, 0]);
});

test('the rows of Quick Pick are no Tab stops and leave the focus in the search field', async () => {
  const { document, widget, dialog } = await openQuickPick(quickPickApi([]));
  const input = labelled(dialog, 'Search LoRAs');
  const list = find(dialog, (el) => el.className === 'mb-quick-list');
  const rows = list.children.filter((el) => el.attributes.role === 'option');
  assert.deepEqual([list, ...rows].map((el) => el.tabIndex), [-1, -1, -1]);
  const press = new Event('mousedown', { cancelable: true });
  rows[1].dispatchEvent(press);
  assert.equal(press.defaultPrevented, true);
  key(input, 'ArrowDown');
  assert.equal(document.activeElement, input);
  assert.equal(rows[1].attributes['aria-selected'], 'true');
  rows[1].dispatchEvent(Object.assign(new Event('click'), { shiftKey: true }));
  await settle();
  assert.equal(document.body.children.length, 1);
  assert.equal(JSON.parse(widget.value).length, 1);
  assert.equal(document.activeElement, input);
  widget.onRemove();
});

test('Tab and Shift+Tab stay inside Quick Pick, also when its buttons come and go', async () => {
  const { document, widget, dialog } = await openQuickPick(quickPickApi([]));
  const input = labelled(dialog, 'Search LoRAs');
  const first = labelled(dialog, 'Close Quick Pick');
  const recent = labelled(dialog, 'Show recently added LoRAs');
  // Whether the dialog moved the focus itself, and where it is then; else the browser moves it.
  const tab = (from, shiftKey = false) => {
    from.focus();
    const event = Object.assign(new Event('keydown', { cancelable: true }), { key: 'Tab', shiftKey });
    dialog.dispatchEvent(event);
    return [event.defaultPrevented, document.activeElement];
  };
  // A folder is selected, so the preview has no buttons.
  assert.deepEqual(tab(recent), [true, first]);
  assert.deepEqual(tab(first, true), [true, recent]);
  assert.deepEqual(tab(dialog, true), [true, recent], 'from the dialog itself');
  assert.deepEqual(tab(input), [false, input]);
  assert.deepEqual(tab(input, true), [false, input]);
  key(input, 'ArrowDown');
  await settle();
  const last = find(dialog, (el) => el.tagName === 'A');
  assert.deepEqual(tab(recent), [false, recent]);
  assert.deepEqual(tab(last), [true, first]);
  assert.deepEqual(tab(first, true), [true, last]);
  // The Preset Stacks tab hides the view buttons, and without stacks the search field is the last control.
  find(dialog, (el) => el.textContent === 'Preset Stacks').click();
  await settle();
  assert.deepEqual(tab(input), [true, first]);
  assert.deepEqual(tab(first, true), [true, input]);
  widget.onRemove();
});

const lora = (path, model_name) => ({ relative_path: path, model_name });
const FAMILIES = { count: 4, items: [lora('top.safetensors', 'Top')], folders: {
  mixed: { count: 2, items: [lora('mixed/anima.safetensors', 'Soft light'), lora('mixed/sdxl.safetensors', 'Soft SDXL')], folders: {} },
  sdxl: { count: 1, items: [lora('sdxl/other.safetensors', 'Other')], folders: {} },
} };
// The names come from ComfyUI in pages, with the separator of the system.
const familyApi = (paths, names) => {
  const other = quickPickApi(paths, { '/lm/loras/folder-index': ok({ success: true, root: FAMILIES }), '/lm/recipes': ok({ items: [] }) });
  return async (path, options) => {
    if (!path.startsWith('/moobox-lora/search?q=&family=')) return other(path, options);
    paths.push(path);
    const offset = Number(new URL(path, 'http://local').searchParams.get('offset') ?? 0);
    return ok({ names: names.slice(offset, offset + 1), total: names.length });
  };
};
const typeIn = async (input, text) => {
  input.value = text;
  input.dispatchEvent(new Event('input'));
  await new Promise((resolve) => setTimeout(resolve, 220));
  await settle();
};

test('Quick Pick shows only LoRAs of the family of its node in folders, flat view, search and Recent', async () => {
  const paths = [];
  const recent = [{ type: 'lora', path: 'sdxl/other.safetensors', title: 'Other' }, { type: 'lora', path: 'mixed/anima.safetensors', title: 'Soft light' }];
  const { widget, dialog } = await openQuickPick(familyApi(paths, ['top.safetensors', 'mixed\\anima.safetensors']), { family: 'Anima', recent });
  const status = find(dialog, (el) => el.attributes.role === 'status');
  const empty = () => find(dialog, (el) => el.className === 'mb-empty')?.textContent;
  const subtitle = () => find(dialog, (el) => el.textContent?.startsWith('Add to ')).textContent;
  assert.deepEqual(paths.filter((path) => path.includes('family')), ['/moobox-lora/search?q=&family=Anima', '/moobox-lora/search?q=&family=Anima&offset=1']);
  assert.equal(subtitle(), 'Add to MooBox LoRA Loader (#5) · Family: Anima');
  assert.deepEqual(rowLabels(dialog), ['Open folder mixed, 1 LoRA', 'Add top.safetensors']);
  assert.equal(status.textContent, '2 LoRAs in this folder');
  const input = labelled(dialog, 'Search LoRAs');
  key(input, 'ArrowRight');
  assert.deepEqual(rowLabels(dialog), ['Add mixed/anima.safetensors']);
  await typeIn(input, 'soft');
  assert.deepEqual(rowLabels(dialog), ['Add mixed/anima.safetensors'], 'the model name counts too');
  await typeIn(input, 'other');
  assert.deepEqual([rowLabels(dialog), empty()], [[], 'No matches in family Anima']);
  await typeIn(input, '');
  labelled(dialog, 'Flat view').click();
  assert.deepEqual(rowLabels(dialog), ['Add top.safetensors', 'Add mixed/anima.safetensors']);
  labelled(dialog, 'Show recently added LoRAs').click();
  assert.deepEqual(rowLabels(dialog), ['Add mixed/anima.safetensors']);
  assert.equal(paths.some((path) => path.startsWith('/lm/loras/relative-paths')), false);
  find(dialog, (el) => el.textContent === 'Recipes').click();
  assert.equal(subtitle(), 'Add to MooBox LoRA Loader (#5)');
  // Back before the recipes came: their request does not keep the list on Searching….
  find(dialog, (el) => el.textContent === 'LoRAs').click();
  labelled(dialog, 'Show recently added LoRAs').click();
  assert.equal(status.textContent, '2 results');
  widget.onRemove();
});

test('Quick Pick names the family when it has no LoRAs and when its list cannot be read', async () => {
  const none = await openQuickPick(familyApi([], []), { family: 'Krea 2' });
  assert.equal(find(none.dialog, (el) => el.className === 'mb-empty').textContent, 'No LoRAs in family Krea 2 here.');
  none.widget.onRemove();
  const failed = await openQuickPick(quickPickApi([], { '/moobox-lora/search': { ok: false, status: 500 } }), { family: 'Krea 2' });
  assert.deepEqual(rowLabels(failed.dialog), []);
  assert.equal(find(failed.dialog, (el) => el.className === 'mb-empty').textContent, 'The LoRAs of family Krea 2 are unavailable.');
  failed.widget.onRemove();
});

test('with family on Any Quick Pick asks for no family and shows none', async () => {
  const paths = [];
  const { widget, dialog } = await openQuickPick(quickPickApi(paths), { family: 'Any' });
  assert.equal(paths.some((path) => path.startsWith('/moobox-lora/search')), false);
  assert.ok(find(dialog, (el) => el.textContent === 'Add to MooBox LoRA Loader (#5)'));
  widget.onRemove();
});

test('the focus stays in Quick Pick when the pointer selects another row', async () => {
  const { document, widget, dialog } = await openQuickPick(familyApi([], ['top.safetensors', 'mixed/anima.safetensors']), { family: 'Anima' });
  labelled(dialog, 'Flat view').click();
  await settle();
  const input = labelled(dialog, 'Search LoRAs');
  const preview = find(dialog, (el) => el.className === 'mb-quick-preview');
  const row = (index) => find(dialog, (el) => el.className === 'mb-quick-list').children.filter((el) => el.attributes.role === 'option')[index];
  const over = (index) => row(index).dispatchEvent(new Event('pointermove'));
  for (const text of ['Add', 'Add, keep open', 'Full details']) {
    const control = () => find(preview, (el) => el.dataset.focus === text);
    const before = control();
    before.focus();
    over(row(0).attributes['aria-selected'] === 'true' ? 1 : 0);
    assert.notEqual(control(), before);
    assert.equal(document.activeElement, control(), `${text}, while the details load`);
    await settle();
    assert.equal(document.activeElement, control(), `${text}, with the details`);
  }
  // A folder has no such control.
  labelled(dialog, 'Folder view').click();
  key(input, 'ArrowDown');
  await settle();
  find(preview, (el) => el.dataset.focus === 'Add').focus();
  over(0);
  assert.equal(document.activeElement, input);
  // A focus outside the panel is left alone.
  const recent = labelled(dialog, 'Show recently added LoRAs');
  recent.focus();
  over(1);
  await settle();
  assert.equal(document.activeElement, recent);
  widget.onRemove();
});

const shownValues = (root) => [root.value, root.textContent, root.attributes?.['aria-label'], ...root.children.flatMap(shownValues)];

test('a LoRA list in API format with only names and strengths shows and sends complete entries in both loaders', async () => {
  const { node, extension } = await harness();
  for (const factory of ['MOOBOX_LORAS', 'MOOBOX_LORATRIGGERS']) {
    const { widget } = extension.getCustomWidgets()[factory](node, 'loras');
    widget.value = '[{"name":"ink.safetensors","strength":0.8},{"name":"film.safetensors"},null,{"strength":1},{"name":"neon.safetensors","strength":null,"words":null,"selection":null}]';
    labelled(widget.element, 'Show link and CLIP settings for ink.safetensors').click();
    assert.equal(labelled(widget.element, 'CLIP strength ink.safetensors').value, 0.8);
    assert.equal(labelled(widget.element, 'Link model and CLIP for ink.safetensors').attributes['aria-pressed'], 'true');
    assert.ok(!shownValues(widget.element).some((value) => value === undefined ? false : /undefined|null|NaN/.test(String(value))));
    const sent = () => JSON.parse(widget.serializeValue()).map((entry) => [entry.name, entry.strength, entry.clipStrength, entry.active]);
    assert.deepEqual(sent(), [['ink.safetensors', 0.8, 0.8, true], ['film.safetensors', 1, 1, true], ['neon.safetensors', 1, 1, true]]);
    const strength = labelled(widget.element, 'Model strength ink.safetensors');
    strength.value = '0.5';
    strength.dispatchEvent(new Event('change'));
    assert.deepEqual(sent()[0], ['ink.safetensors', 0.5, 0.5, true]);
    for (const junk of ['no json', 'null', '{}']) { widget.value = junk; assert.equal(widget.serializeValue(), '[]'); }
    widget.onRemove();
  }
});

test('word choices in API format count as on where they say nothing, as in the node', async () => {
  const { widget, output } = await combined();
  widget.value = JSON.stringify([{ name: 'ink.safetensors', strength: 1, words: ['pen lines, hatching, mono', 'inksketch'],
    selection: { groups: [{ text: 'pen lines, hatching, mono', items: [{ text: 'hatching', active: false }, { text: 'mono', strength: 1.2 }] }, { text: 'inksketch' }] } }]);
  assert.equal(output(), 'pen lines, (mono:1.2), inksketch');
  assert.equal(labelled(widget.element, 'Toggle word pen lines of ink.safetensors').attributes['aria-pressed'], 'true');
  widget.onRemove();
});

// Trigger Words with its default_active, as ComfyUI makes the node.
const triggerNode = async () => {
  const result = await harness();
  const type = { prototype: {} };
  result.extension.beforeRegisterNodeDef(type, { name: 'MooBoxTriggerWords' });
  const { widget } = result.extension.getCustomWidgets().MOOBOX_TRIGGERS(result.node, 'selection');
  const defaultActive = { name: 'default_active', value: false };
  result.node.widgets.push(defaultActive);
  result.node.comfyClass = 'MooBoxTriggerWords';
  type.prototype.onNodeCreated.call(result.node);
  const setDefault = (value) => { defaultActive.value = value; defaultActive.callback(value); };
  const on = () => JSON.parse(widget.serializeValue()).groups.map((group) => [group.text, group.active]);
  return { ...result, type, widget, defaultActive, setDefault, on };
};

test('a Trigger Words selection in API format lists the words of its source, which follow default_active until one is chosen', async () => {
  const { widget, setDefault, on, type, node, defaultActive } = await triggerNode();
  widget.value = '{"source":"pen lines, hatching,, mono"}';
  const pressed = () => labelled(widget.element, 'Toggle word mono').attributes['aria-pressed'];
  assert.equal(pressed(), 'false');
  setDefault(true);
  assert.equal(pressed(), 'true');
  assert.deepEqual(on(), [], 'the node still decides about words that nobody chose');
  // Opening it again as a saved workflow sets default_active without a callback.
  defaultActive.value = false;
  type.prototype.onConfigure.call(node);
  assert.equal(pressed(), 'false');
  labelled(widget.element, 'Toggle word mono').click();
  assert.deepEqual(on(), [['pen lines, hatching', false], ['mono', true]]);
  widget.value = '{"groups":[{"text":"pen lines, hatching"}]}';
  assert.equal(labelled(widget.element, 'Group strength pen lines, hatching').value, 1);
  assert.equal(labelled(widget.element, 'Toggle word hatching').attributes['aria-pressed'], 'true');
  for (const junk of ['no json', 'null', '[]', '{"groups":[null,{}]}']) { widget.value = junk; assert.deepEqual(JSON.parse(widget.serializeValue()), { source: '', groups: [] }); }
});

test('words that a link brings before default_active is set start as it says, later ones keep their state', async () => {
  const { node, extension, setDefault, on } = await triggerNode();
  const loader = { mode: 0, widgets: [{ name: 'loras', value: JSON.stringify([{ name: 'ink.safetensors', words: ['mono'] }]) }], outputs: [{}, {}, { links: [1] }],
    graph: { links: { 1: { target_id: 7 } }, getNodeById: () => node } };
  const type = { prototype: {} };
  extension.beforeRegisterNodeDef(type, { name: 'MooBoxLoraLoader' });
  type.prototype.onConnectionsChange.call(loader);
  assert.deepEqual(on(), [['mono', false]]);
  setDefault(true);
  assert.deepEqual(on(), [['mono', true]]);
  await tick();
  setDefault(false);
  assert.deepEqual(on(), [['mono', true]]);
});
