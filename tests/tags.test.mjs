import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as tagsModule from '../web/tags.js';
import { browseTags, bumpUsage, catalogReady, catalogRows, completion, currentToken, formatTags, groupRows, inGroup, parseTags, promptTags, searchTags, slotGroups, tagSearchPath, tidyWhitespace, toggleTag } from '../web/tags.js';

test('formatTags matches the Python format_tags on the shared cases', async () => {
  for (const [text, expected] of JSON.parse(await readFile(new URL('./format_cases.json', import.meta.url), 'utf8'))) assert.equal(formatTags(text), expected);
});

test('completion matches the web app on the shared tag format cases', async () => {
  for (const { tag, spaces, escape, expected } of JSON.parse(await readFile(new URL('./fixtures/tag-format.json', import.meta.url), 'utf8'))) {
    assert.equal(completion('', tag, { spaces, escape, comma: false }), expected, `${tag} spaces=${spaces} escape=${escape}`);
  }
});

test('the token at the caret and the completion match the web app on the shared cases', async () => {
  const { tokens, completions } = JSON.parse(await readFile(new URL('./fixtures/tag-token.json', import.meta.url), 'utf8'));
  for (const { before, token, start, group } of tokens) {
    assert.deepEqual(currentToken(before), token === null ? null : { token, start }, before);
    assert.equal(inGroup(before), group, before);
  }
  for (const { after, tag, comma, expected } of completions) assert.equal(completion(after, tag, { spaces: true, escape: true, comma }), expected, `${tag} before "${after}"`);
});

const entries = parseTags('long_hair,0,200,"nagahair,lh"\n1girl,0,900,\nsolo,50\nhair_ornament,0,10,null\nlong_sleeves\n"quoted,tag",5');

test('parses plain, counted and a1111 rows sorted by count', () => {
  assert.deepEqual(entries.map((entry) => entry.tag), ['1girl', 'long_hair', 'solo', 'hair_ornament', 'quoted,tag', 'long_sleeves']);
  assert.deepEqual(entries.find((entry) => entry.tag === 'long_hair').aliases, ['nagahair', 'lh']);
  assert.deepEqual(entries.find((entry) => entry.tag === 'hair_ornament').aliases, []);
});

test('prefix and alias matches come before substring matches', () => {
  assert.deepEqual(searchTags(entries, 'long h', 10).map((hit) => hit.tag), ['long_hair']);
  assert.deepEqual(searchTags(entries, 'hair', 10).map((hit) => hit.tag), ['hair_ornament', 'long_hair']);
  assert.deepEqual(searchTags(entries, 'lh', 10), [{ tag: 'long_hair', count: 200, alias: 'lh' }]);
  assert.equal(searchTags(entries, 'o', 1).length, 1);
  assert.deepEqual(searchTags(entries, '  ', 10), []);
});

test('artist-only search keeps the a1111 artist type and skips other tags', () => {
  const list = parseTags('greg_rutkowski,1,500,\ngreg_hair,0,900,\nsolo,50\nghibli_style,3,70,');
  assert.deepEqual(searchTags(list, 'gre', 10, true), [{ tag: 'greg_rutkowski', count: 500 }]);
  assert.deepEqual(searchTags(list, 'gre', 10).map((hit) => hit.tag), ['greg_hair', 'greg_rutkowski']);
  assert.deepEqual(searchTags(list, 'solo', 10, true), []);
  assert.equal(currentToken('1girl, @gre').token, '@gre');
});

test('finds the token before the caret and skips lora syntax and weights', () => {
  assert.deepEqual(currentToken('1girl, long ha'), { token: 'long ha', start: 7 });
  assert.deepEqual(currentToken('(solo:1.2), bl'), { token: 'bl', start: 12 });
  assert.equal(currentToken('1girl, '), null);
  assert.equal(currentToken('<lora:abc'), null);
  assert.equal(currentToken('(solo:1.'), null);
  assert.deepEqual(currentToken('(@gre'), { token: '@gre', start: 1 });
  assert.deepEqual(currentToken('1girl, hatsune miku \\(voc'), { token: 'hatsune miku \\(voc', start: 7 });
});

test('finds a tag typed with escaped brackets and adds no comma inside a weight group', () => {
  const list = parseTags('hatsune_miku_(vocaloid),4,50,\nwlop,1,90,');
  assert.deepEqual(searchTags(list, 'hatsune miku \\(voc', 5).map((hit) => hit.tag), ['hatsune_miku_(vocaloid)']);
  assert.equal(inGroup('1girl, (@wl'), true);
  assert.equal(inGroup('(solo:1.2), wl'), false);
  assert.equal(inGroup('miku \\(vocaloid\\), wl'), false);
  const on = { spaces: true, escape: true, comma: true };
  assert.equal(completion(':1.5)', 'wlop', on), 'wlop');
  assert.equal(completion(')', 'wlop', on), 'wlop');
});

test('tidies spaces around commas and at line edges without touching tags or line breaks', () => {
  assert.equal(tidyWhitespace('a ,  b,c   d  ,'), 'a, b, c d,');
  assert.equal(tidyWhitespace('  a,\t b  \n   (c ,  d:1.2) , e  '), 'a, b\n(c, d:1.2), e');
  assert.equal(tidyWhitespace('<lora:x:0.8>,  @greg   rutkowski'), '<lora:x:0.8>, @greg rutkowski');
  assert.equal(tidyWhitespace('a, b'), 'a, b');
});

test('formats the accepted tag', () => {
  const on = { spaces: true, escape: true, comma: true };
  assert.equal(completion('', 'hatsune_miku_(cosplay)', on), 'hatsune miku \\(cosplay\\), ');
  assert.equal(completion(', solo', 'long_hair', on), 'long hair');
  assert.equal(completion('', '^_^', on), '^_^, ');
  assert.equal(completion('', 'score_9', on), 'score_9, ');
  assert.equal(completion('', 'long_hair', { spaces: false, escape: false, comma: false }), 'long_hair');
});

test('browses the most popular tags, filtered and in the prompt format', () => {
  const format = (tag) => tag.replaceAll('_', ' ');
  assert.deepEqual(browseTags(entries, {}, '', false, 2, format), [{ text: '1girl', count: 900 }, { text: 'long hair', count: 200 }]);
  assert.deepEqual(browseTags(entries, {}, ' hair', false, 5, format).map((hit) => hit.text), ['hair ornament', 'long hair']);
  assert.deepEqual(browseTags(entries, {}, 'hair', false, 5, format, 'popular').map((hit) => hit.text), ['long hair', 'hair ornament']);
  assert.deepEqual(browseTags(entries, {}, 'hair', false, 5, format, 'rare').map((hit) => hit.text), ['hair ornament', 'long hair']);
  assert.deepEqual(browseTags(entries, {}, '', false, 2, format, 'rare').map((hit) => hit.count), [0, 5]);
  assert.equal(entries[0].tag, '1girl');
});

test('browses the most used tags by count and filters them', () => {
  const usage = { 'long hair': 2, solo: 5, 'short hair': 1 };
  assert.deepEqual(browseTags(entries, usage, '', true, 2, String), [{ text: 'solo', count: 5 }, { text: 'long hair', count: 2 }]);
  assert.deepEqual(browseTags(entries, usage, 'HAIR', true, 9, String).map((hit) => hit.text), ['long hair', 'short hair']);
  assert.deepEqual(browseTags(entries, {}, '', true, 9, String), []);
});

test('usage counts grow and drop the least used tags past the cap', () => {
  assert.deepEqual(bumpUsage({ a: 1 }, 'a', 5), { a: 2 });
  assert.deepEqual(bumpUsage({ a: 3, b: 2 }, 'c', 2), { a: 3, b: 2 });
  assert.deepEqual(bumpUsage({ a: 3, b: 1 }, 'c', 2), { a: 3, b: 1 });
});

test('toggling a tag adds it once and removes it again, ignoring case', () => {
  assert.equal(toggleTag('', 'solo'), 'solo');
  assert.equal(toggleTag('1girl, solo', 'long hair'), '1girl, solo, long hair');
  assert.equal(toggleTag('1girl, Solo', 'solo'), '1girl');
  assert.equal(toggleTag('hat \\(red\\), solo', 'hat \\(red\\)'), 'solo');
  assert.deepEqual(promptTags('a,\nb, a'), ['a', 'b']);
});

class Element extends EventTarget {
  children = [];
  dataset = {};
  style = {};
  value = '';
  append(...items) { items.forEach((item) => { item.parentNode = this; }); this.children.push(...items); }
  prepend(...items) { items.forEach((item) => { item.parentNode = this; }); this.children.unshift(...items); }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((child) => child !== this); }
  attributes = {};
  classList = { add() {}, remove() {} };
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  focus() {}
  closest() { return null; }
  contains(target) { return this === target; }
  scrollIntoView() {}
  getBoundingClientRect() { return { left: 0, top: 0, width: 0, height: 0 }; }
}
class HTMLTextAreaElement extends Element {}
class HTMLInputElement extends Element {}

// Stands in for web/textfield.js: the field is a head and the textarea.
const textfieldMock = (closedEditors = []) => ({
  closeEditor: (owner) => closedEditors.push(owner),
  textField: (area) => { const root = new Element(); root.append(new Element(), area); return root; },
});

// Loads a web/ module with a fake document that records its document listeners and counts the timers it starts.
async function load(file, mocks, globals) {
  const listeners = [];
  const timers = [];
  const document = {
    body: new Element(),
    createElement: (tag) => (tag === 'textarea' ? new HTMLTextAreaElement() : tag === 'input' ? new HTMLInputElement() : new Element()),
    addEventListener: (type, listener, options) => listeners.push({ type, listener, options }),
    removeEventListener: () => assert.fail('no listener is removed'),
  };
  const timer = (kind) => (...args) => { timers.push(kind); return setTimeout(...args); };
  const context = vm.createContext({ document, HTMLTextAreaElement, HTMLInputElement, Event, CustomEvent, getComputedStyle: () => ({}), innerWidth: 1200, innerHeight: 800,
    setTimeout: timer('timeout'), setInterval: timer('interval'), requestAnimationFrame: timer('frame'), ...globals });
  const url = new URL(`../web/${file}`, import.meta.url);
  const module = new vm.SourceTextModule(await readFile(url, 'utf8'), { context, initializeImportMeta: (meta) => { meta.url = url.href; } });
  await module.link((specifier) => new vm.SyntheticModule(Object.keys(mocks[specifier]), function () {
    for (const [name, item] of Object.entries(mocks[specifier])) this.setExport(name, item);
  }, { context }));
  await module.evaluate();
  return { module: module.namespace, document, listeners, timers };
}

const SETTINGS = { Enabled: true, MinChars: 2, MaxResults: 10, ReplaceUnderscores: true, EscapeBrackets: true, AppendComma: true, TrimWhitespace: true };
const autocomplete = () => load('autocomplete.js', {
  '../../scripts/app.js': { app: { registerExtension() {}, extensionManager: { setting: { get: (id) => SETTINGS[id.split('.').pop()] } } } },
  '../../scripts/api.js': { api: { fetchApi: async () => ({ ok: true, text: async () => 'long_hair,0,200\n' }) } },
  './tags.js': tagsModule,
  './styles.js': {},
});

test('autocomplete keeps one fixed set of capturing document listeners and starts no timer', async () => {
  const { listeners, timers } = await autocomplete();
  assert.deepEqual(listeners.map(({ type }) => type), ['input', 'keydown', 'focusout', 'pointerdown', 'wheel']);
  assert.ok(listeners.every(({ options }) => options === true || options.capture));
  assert.deepEqual(timers, []);
});

test('releasing a removed field takes its suggestion popup out of the page', async () => {
  const { module, document, listeners, timers } = await autocomplete();
  const on = (type, event) => listeners.find((entry) => entry.type === type).listener(event);
  const field = document.createElement('textarea');
  field.dataset.mbTagField = '1';
  field.value = 'long';
  field.selectionStart = field.selectionEnd = 4;
  document.activeElement = field;
  on('input', { target: field, isComposing: false });
  await new Promise((resolve) => setTimeout(resolve, 0));
  const popup = document.body.children.find((child) => child.className === 'mb-popup mb-menu mb-tag-popup');
  assert.ok(popup, 'the suggestions are open');
  module.release(document.createElement('textarea'));
  assert.ok(document.body.children.includes(popup), 'another field leaves the popup alone');
  module.release(field);
  assert.deepEqual(document.body.children, []);
  assert.deepEqual(timers, []);
});

test('removing a tag prompt widget releases its fields and closes its tag browser and editor', async () => {
  const released = [];
  const closed = [];
  const editors = [];
  let extension;
  const { listeners, timers } = await load('tagprompt.js', {
    '../../scripts/api.js': { api: {} },
    '../../scripts/app.js': { app: { registerExtension(value) { extension = value; } } },
    './autocomplete.js': { release: (el) => released.push(el) },
    './icons.js': { glyph: () => new Element() },
    './tagmodal.js': { closeTagBrowser: (area) => closed.push(area), openTagBrowser() {}, recordTag() {} },
    './tags.js': tagsModule,
    './textfield.js': textfieldMock(editors),
  });
  const node = { addDOMWidget: (name, type, element, options) => ({ name, element, options }) };
  const { widget } = extension.getCustomWidgets().MOOBOX_TAGS(node, 'tags');
  widget.onRemove();
  const [picker, area] = [widget.element.children[0].children[0], widget.element.children[1].children[1]];
  assert.deepEqual(released, [picker, area]);
  assert.deepEqual([closed, editors], [[area], [area]]);
  assert.deepEqual([listeners, timers], [[], []]);
});

test('Expand edits the text of a field in a large editor, which leaves nothing behind', async () => {
  const released = [];
  const { module, document, listeners, timers } = await load('textfield.js', {
    './autocomplete.js': { release: (el) => released.push(el) },
    './icons.js': { glyph: () => new Element() },
    './styles.js': {},
  });
  const open = () => document.body.children[0]?.children[0];
  const area = new HTMLTextAreaElement();
  area.value = '1girl';
  area.dataset.mbTagField = '1';
  let changes = 0;
  area.addEventListener('change', () => { changes += 1; });
  const root = module.textField(area, 'tags', () => 'tags · Anima Prompt');
  const [head, field] = root.children;
  assert.deepEqual([head.children[0].textContent, field], ['tags', area]);
  const expand = head.children[1];

  expand.dispatchEvent(new Event('click'));
  const text = open().children[1];
  assert.deepEqual([open().attributes['aria-label'], text.value, { ...text.dataset }], ['tags · Anima Prompt', '1girl', { mbTagField: '1' }]);
  text.value = '1girl, solo';
  const escape = Object.assign(new Event('keydown'), { key: 'Escape' });
  open().dispatchEvent(escape);
  assert.deepEqual([document.body.children, area.value, changes, released], [[], '1girl, solo', 1, [text]]);

  // Closing without a change reports none; removal of the field closes the editor too.
  expand.dispatchEvent(new Event('click'));
  open().children[0].children[2].dispatchEvent(new Event('click'));
  assert.deepEqual([document.body.children, changes], [[], 1]);
  expand.dispatchEvent(new Event('click'));
  module.closeEditor(new Element());
  assert.equal(document.body.children.length, 1);
  module.closeEditor(area);
  assert.deepEqual([document.body.children, listeners, timers], [[], [], []]);
});

test('the text widget is a field with the editor; sentences get no tag autocomplete', async () => {
  const released = [];
  const editors = [];
  let extension;
  const { listeners, timers } = await load('tagprompt.js', {
    '../../scripts/api.js': { api: {} },
    '../../scripts/app.js': { app: { registerExtension(value) { extension = value; } } },
    './autocomplete.js': { release: (el) => released.push(el) },
    './icons.js': { glyph: () => new Element() },
    './tagmodal.js': { closeTagBrowser() {}, openTagBrowser() {}, recordTag() {} },
    './tags.js': tagsModule,
    './textfield.js': textfieldMock(editors),
  });
  const node = { addDOMWidget: (name, type, element, options) => ({ name, element, options }) };
  const make = (name) => extension.getCustomWidgets().MOOBOX_TEXT(node, name).widget;
  const text = make('text');
  const area = text.element.children[1];
  text.options.setValue('a {red|blue} hat');
  assert.deepEqual([text.options.getValue(), { ...area.dataset }], ['a {red|blue} hat', { mbTextField: '1' }]);
  assert.deepEqual({ ...make('natural_text').element.children[1].dataset }, { mbNoAc: '1' });
  text.onRemove();
  assert.deepEqual([released, editors, listeners, timers], [[area], [area], [], []]);
});

test('Sort writes the order of the node into the field, on the ordering nodes only', async () => {
  const requests = [];
  let extension;
  let answer = { ok: true, json: async () => ({ tags: '1girl, @wlop' }) };
  await load('tagprompt.js', {
    '../../scripts/api.js': { api: { fetchApi: async (path, init) => { requests.push([path, JSON.parse(init.body)]); return answer; } } },
    '../../scripts/app.js': { app: { registerExtension(value) { extension = value; }, canvas: { emitBeforeChange() {}, emitAfterChange() {} } } },
    './autocomplete.js': { release() {} },
    './icons.js': { glyph: () => new Element() },
    './tagmodal.js': { closeTagBrowser() {}, openTagBrowser() {}, recordTag() {} },
    './tags.js': tagsModule,
    './textfield.js': textfieldMock(),
  });
  const make = (comfyClass) => {
    const node = { comfyClass, widgets: [{ name: 'unknown_tags', value: 'after series' }], setDirtyCanvas() {}, addDOMWidget: (name, type, element, options) => ({ name, element, options }) };
    return extension.getCustomWidgets().MOOBOX_TAGS(node, 'tags').widget.element;
  };
  assert.equal(make('MooBoxTagPrompt').children[0].children.length, 2);
  const illustrious = make('MooBoxIllustriousTags');
  assert.deepEqual([illustrious.children[0].children.length, illustrious.children[1].children[1].dataset.mbTagField], [3, '1']);
  // Anima Prompt has the tag field above its tools.
  const root = make('MooBoxAnimaPrompt');
  const [area, sort] = [root.children[0].children[1], root.children[1].children[2]];
  assert.equal(area.dataset.mbTagField, '1');
  area.value = 'wlop, 1girl';
  sort.dispatchEvent(new Event('click'));
  await settle();
  assert.deepEqual(requests, [['/moobox-tags/order', { node: 'MooBoxAnimaPrompt', tags: 'wlop, 1girl', unknown_tags: 'after series' }]]);
  assert.deepEqual([area.value, sort.disabled], ['1girl, @wlop', false]);
  answer = { ok: false, status: 500 };
  sort.dispatchEvent(new Event('click'));
  await settle();
  assert.deepEqual([area.value, sort.disabled, sort.title], ['1girl, @wlop', false, 'Could not sort the tags: HTTP 500']);
});

test('Sort, an added tag and each committed edit are one undo step', async () => {
  const steps = [];
  let extension;
  let watched;
  await load('tagprompt.js', {
    '../../scripts/api.js': { api: { fetchApi: async () => ({ ok: true, json: async () => ({ tags: 'solo, 1girl' }) }) } },
    '../../scripts/app.js': { app: { registerExtension(value) { extension = value; }, canvas: { emitBeforeChange() { steps.push('before'); }, emitAfterChange() { steps.push(watched.value); } } } },
    './autocomplete.js': { release() {} },
    './icons.js': { glyph: () => new Element() },
    './tagmodal.js': { closeTagBrowser() {}, openTagBrowser() {}, recordTag() {} },
    './tags.js': tagsModule,
    './textfield.js': textfieldMock(),
  });
  const node = { comfyClass: 'MooBoxIllustriousTags', widgets: [], setDirtyCanvas() {}, addDOMWidget: (name, type, element, options) => ({ name, element, options }) };
  const taken = () => steps.splice(0);
  const { widget } = extension.getCustomWidgets().MOOBOX_TAGS(node, 'tags');
  const [picker, , sort] = widget.element.children[0].children;
  const area = watched = widget.element.children[1].children[1];
  widget.options.setValue('1girl');
  assert.deepEqual(taken(), [], 'a loaded value is no step');
  picker.dispatchEvent(new CustomEvent('mb-tag', { detail: 'solo' }));
  assert.deepEqual(taken(), ['before', '1girl, solo']);
  sort.dispatchEvent(new Event('click'));
  await settle();
  assert.deepEqual(taken(), ['before', 'solo, 1girl']);
  area.value = 'solo,1girl ,smile';
  area.dispatchEvent(new Event('input'));
  assert.deepEqual(taken(), [], 'typing is no step');
  // ComfyUI saves only what differs, so the same text at change and blur is one step.
  area.dispatchEvent(new Event('change'));
  area.dispatchEvent(new Event('blur'));
  assert.deepEqual(taken(), ['before', 'solo, 1girl, smile', 'before', 'solo, 1girl, smile']);

  const text = extension.getCustomWidgets().MOOBOX_TEXT(node, 'natural_text').widget;
  watched = text.element.children[1];
  watched.value = 'A girl smiles.';
  watched.dispatchEvent(new Event('input'));
  assert.deepEqual(taken(), []);
  watched.dispatchEvent(new Event('focusout'));
  assert.deepEqual(taken(), ['before', 'A girl smiles.']);
  // The editor reports its text with a change event.
  watched.value = 'A girl laughs.';
  watched.dispatchEvent(new Event('change'));
  assert.deepEqual(taken(), ['before', 'A girl laughs.']);
});

test('Anima Prompt reads values saved in its earlier widget order by name', async () => {
  let extension;
  await load('tagprompt.js', {
    '../../scripts/api.js': { api: {} },
    '../../scripts/app.js': { app: { registerExtension(value) { extension = value; } } },
    './autocomplete.js': { release() {} },
    './icons.js': { glyph: () => new Element() },
    './tagmodal.js': { closeTagBrowser() {}, openTagBrowser() {}, recordTag() {} },
    './tags.js': tagsModule,
    './textfield.js': textfieldMock(),
  });
  const [anima, other] = [{ name: 'MooBoxAnimaPrompt' }, { name: 'MooBoxIllustriousTags' }];
  extension.beforeRegisterNodeDef({}, anima);
  extension.beforeRegisterNodeDef({}, other);
  assert.deepEqual([...anima.fallbackWidgetsValuesNames], ['tags', 'unknown_tags', 'sort', 'natural_text']);
  assert.equal('fallbackWidgetsValuesNames' in other, false);
});

test('the catalog search asks for general tags by relevance, one page at an offset', () => {
  assert.equal(tagSearchPath(' looking back ', 96, 0), '/lm/tags/search?q=looking+back&category=all&sort=relevance&limit=96&offset=0');
  assert.equal(tagSearchPath('a&b', 96, 96), '/lm/tags/search?q=a%26b&category=all&sort=relevance&limit=96&offset=96');
  assert.equal(tagSearchPath('', 96, 0, 'popular', 'clothing:headwear'), '/lm/tags/search?q=&category=all&sort=popular&limit=96&offset=0&slot=clothing%3Aheadwear');
});

test('only a ready or outdated catalog answers the filter', () => {
  assert.deepEqual(['missing', 'building', 'ready', 'outdated'].map((state) => catalogReady({ success: true, state })), [false, false, true, true]);
  assert.equal(catalogReady(undefined), false);
});

test('catalog hits become browser rows in the prompt format', () => {
  const items = [
    { name: 'looking_back', category: 'general', postCount: 7, summary: 'Head turned to the viewer.', slot: 'pose:posture', slotLabel: 'Pose · Posture' },
    { name: 'kimono', category: 'general', slot: 'other:unclassified', slotLabel: 'Other · Unsorted', summary: null },
    { name: 'fennec_girl', category: 'character', slot: 'other:character', slotLabel: 'Other · Character', summary: '' },
    { name: 'solo', category: 'general', slot: null, slotLabel: null, summary: '' },
  ];
  assert.deepEqual(catalogRows(items, (tag) => tag.replaceAll('_', ' ')), [
    { text: 'looking back', count: 7, summary: 'Head turned to the viewer.', slot: 'pose:posture', group: 'Pose · Posture' },
    { text: 'kimono', count: 0, summary: '', slot: 'other:unclassified', group: '' },
    { text: 'fennec girl', count: 0, summary: '', slot: 'other:character', group: '' },
    { text: 'solo', count: 0, summary: '', slot: null, group: '' },
  ]);
});

const answer = (body, status = 200) => ({ ok: status < 300, status, json: async () => body });
const found = (...names) => answer({ success: true, items: names.map((name) => ({ name, postCount: 3, summary: `About ${name}.` })), hasMore: false });
const settle = () => new Promise((resolve) => setImmediate(resolve));

// Opens the tag browser over the local list `entries`; `search` answers the catalog search and the debounce runs when `type` is called.
async function tagBrowser({ manager = true, state = 'ready', search = () => found('looking_back'), slots = [], node = { id: 1 }, area = new Element() } = {}) {
  const requests = [];
  const pending = new Map();
  let lastTimer = 0;
  const { module, document } = await load('tagmodal.js', {
    '../../scripts/api.js': { api: { fetchApi: async (path, { signal }) => {
      if (path.startsWith('/lm/tags/slots')) return answer({ success: true, slots });
      requests.push({ path, signal });
      return path === '/lm/tag-catalog/status' ? answer({ success: true, state }) : search(path, signal);
    } } },
    './autocomplete.js': { tagList: async () => entries, tagText: (tag) => tag.replaceAll('_', ' ') },
    './bridge.js': { managerAvailable: async () => manager },
    './icons.js': { glyph: () => new Element() },
    './tags.js': tagsModule,
    './styles.js': {},
  }, { AbortController, URLSearchParams, localStorage: { getItem: () => null, setItem() {} }, getComputedStyle: () => ({ gridTemplateColumns: '1fr 1fr' }),
    setTimeout: (run) => { pending.set(++lastTimer, run); return lastTimer; }, clearTimeout: (id) => pending.delete(id) });
  module.openTagBrowser(node, area, new Element());
  await settle();
  const [, tabs, tools, body, foot] = document.body.children[0].children[0].children;
  const [rail, list] = body.children;
  const [input, order] = tools.children[0].children;
  const edit = (text) => { input.value = text; input.dispatchEvent(new Event('input')); };
  return {
    module, document, area, requests, pending, input, rail, order, tabs, edit,
    groups: () => rail.children.map((row) => row.children.map((part) => part.textContent).join(' ')),
    current: () => rail.children.filter((row) => row.getAttribute('aria-current') === 'true').map((row) => row.children[0].textContent),
    async pick(label) {
      rail.children.find((row) => row.children[0].textContent === label).dispatchEvent(new Event('click'));
      await settle();
    },
    chips: () => list.children[0].children,
    names: () => list.children[0].children.map((chip) => chip.children[0].textContent),
    status: () => foot.children[0].textContent,
    async type(text) {
      edit(text);
      for (const run of [...pending.values()]) run();
      pending.clear();
      await settle();
    },
  };
}

test('the tag browser filters the local list when the manager is off', async () => {
  const browser = await tagBrowser({ manager: false });
  await browser.type('hair');
  assert.deepEqual(browser.names(), ['hair ornament', 'long hair']);
  assert.match(browser.status(), /· Searching names$/);
  assert.deepEqual(browser.requests, []);
});

test('the tag browser filters the local list while the catalog is missing or building', async () => {
  for (const state of ['missing', 'building']) {
    const browser = await tagBrowser({ state });
    await browser.type('hair');
    assert.deepEqual(browser.names(), ['hair ornament', 'long hair']);
    assert.match(browser.status(), /· Searching names$/);
    assert.deepEqual(browser.requests.map(({ path }) => path), ['/lm/tag-catalog/status']);
  }
});

test('with a catalog the Popular filter shows the search hits with their summary and adds them as before', async () => {
  const browser = await tagBrowser({ state: 'outdated' });
  assert.deepEqual(browser.names().slice(0, 2), ['1girl', 'long hair']);
  assert.doesNotMatch(browser.status(), /Searching/);
  await browser.type('turned head');
  assert.deepEqual(browser.requests.map(({ path }) => path), ['/lm/tag-catalog/status', '/lm/tags/search?q=turned+head&category=all&sort=relevance&limit=96&offset=0']);
  assert.deepEqual(browser.names(), ['looking back']);
  const [chip] = browser.chips();
  assert.deepEqual([chip.title, chip.children[2].textContent, chip.children[2].className], ['About looking_back.', 'About looking_back.', 'mb-tag-summary']);
  assert.match(browser.status(), /^1 shown · 0 in prompt · Searching names and descriptions$/);
  chip.dispatchEvent(new Event('click'));
  assert.equal(browser.area.value, 'looking back');
  assert.equal(chip.getAttribute('aria-pressed'), 'true');
  browser.input.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Enter' }));
  assert.equal(browser.area.value, '');

  browser.tabs.children[1].dispatchEvent(new Event('click'));
  await browser.type('');
  browser.tabs.children[0].dispatchEvent(new Event('click'));
  assert.equal(browser.requests.length, 2, 'Most used and an empty filter never ask the manager');
  assert.deepEqual(browser.names().slice(0, 2), ['1girl', 'long hair']);
});

test('each tag switched in the tag browser is one undo step; opening, filtering and closing are none', async () => {
  const steps = [];
  let extension, area, opened, redraws = 0;
  await load('tagprompt.js', {
    '../../scripts/api.js': { api: {} },
    '../../scripts/app.js': { app: { registerExtension(value) { extension = value; }, canvas: { emitBeforeChange() { steps.push('before'); }, emitAfterChange() { steps.push(area.value); } } } },
    './autocomplete.js': { release() {} },
    './icons.js': { glyph: () => new Element() },
    './tagmodal.js': { closeTagBrowser() {}, openTagBrowser: (...args) => { opened = args; }, recordTag() {} },
    './tags.js': tagsModule,
    './textfield.js': textfieldMock(),
  });
  const node = { id: 1, setDirtyCanvas() { redraws++; }, addDOMWidget: (name, type, element, options) => ({ name, element, options }) };
  const { widget } = extension.getCustomWidgets().MOOBOX_TAGS(node, 'tags');
  widget.element.children[0].children[1].dispatchEvent(new Event('click'));
  area = opened[1];
  const browser = await tagBrowser({ manager: false, node: opened[0], area });
  await browser.type('hair');
  assert.deepEqual([steps, redraws], [[], 0]);
  const [ornament, long] = browser.chips();
  ornament.dispatchEvent(new Event('click'));
  assert.deepEqual([steps.splice(0), redraws], [['before', 'hair ornament'], 1]);
  long.dispatchEvent(new Event('click'));
  assert.deepEqual([steps.splice(0), redraws], [['before', 'hair ornament, long hair'], 2]);
  browser.input.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Enter' }));
  assert.deepEqual([steps.splice(0), redraws], [['before', 'hair ornament'], 3]);
  await browser.type('');
  browser.module.closeTagBrowser(area);
  assert.deepEqual([steps, redraws, browser.document.body.children], [[], 3, []]);
});

const SLOTS = [
  { slot: 'clothing:accents', groupLabel: 'Clothing', label: 'Accessories', count: 1200, examples: ['gloves', 'bow'] },
  { slot: 'clothing:top', groupLabel: 'Clothing', label: 'Top', count: 800, examples: ['shirt'] },
  { slot: 'pose:expression', groupLabel: 'Pose', label: 'Expression', count: 383, examples: ['smile', 'blush'] },
  { slot: 'pose:posture', groupLabel: 'Pose', label: 'Posture', count: 100, examples: ['standing'] },
  { slot: 'creature:animal', groupLabel: 'Creatures', label: 'Animals', count: 505, examples: ['bird'] },
];

test('the group list stands beside the tags, opens the slots of a group and lists its tags without a query', async () => {
  const browser = await tagBrowser({ slots: SLOTS, search: (path) => (path.includes('slot=pose') ? found('smile') : found('hat')) });
  assert.equal(browser.rail.hidden, false);
  assert.deepEqual(browser.groups(), ['All groups', 'Clothing 2,000', 'Pose 483', 'Creatures 505']);
  assert.deepEqual(browser.current(), ['All groups']);
  assert.equal(browser.rail.children[1].title, 'Such as gloves, shirt');
  await browser.pick('Pose');
  assert.deepEqual(browser.requests.map(({ path }) => path).slice(1), ['/lm/tags/search?q=&category=all&sort=relevance&limit=96&offset=0&slot=pose']);
  assert.deepEqual(browser.groups(), ['All groups', 'Clothing 2,000', 'Pose 483', 'Expression 383', 'Posture 100', 'Creatures 505']);
  assert.deepEqual([browser.rail.children[2].getAttribute('aria-expanded'), browser.rail.children[1].getAttribute('aria-expanded'), browser.rail.children[5].getAttribute('aria-expanded')], ['true', 'false', null]);
  assert.match(browser.status(), /^1 shown · 0 in prompt · Pose$/, 'the size of the local list says nothing about a group');
  await browser.pick('Expression');
  assert.match(browser.requests.at(-1).path, /slot=pose%3Aexpression$/);
  assert.deepEqual([browser.current(), browser.names(), browser.rail.children[3].title], [['Expression'], ['smile'], 'Such as smile, blush']);
  assert.match(browser.status(), /· Pose · Expression$/);
  browser.order.value = 'popular';
  browser.order.dispatchEvent(new Event('change'));
  await settle();
  assert.match(browser.requests.at(-1).path, /sort=popular.*slot=pose%3Aexpression$/);
  browser.tabs.children[1].dispatchEvent(new Event('click'));
  assert.ok(browser.rail.children.every((row) => row.disabled), 'Most used has no groups');
  browser.tabs.children[0].dispatchEvent(new Event('click'));
  assert.ok(browser.rail.children.every((row) => !row.disabled));
  await browser.pick('All groups');
  assert.deepEqual(browser.names().slice(0, 2), ['1girl', 'long hair'], 'without a group an empty filter is the local list again');
  assert.deepEqual(browser.groups(), ['All groups', 'Clothing 2,000', 'Pose 483', 'Creatures 505']);
});

test('Alt with the up and down arrows walks the group list from the filter field', async () => {
  const browser = await tagBrowser({ slots: SLOTS });
  const press = async (key) => {
    browser.input.dispatchEvent(Object.assign(new Event('keydown'), { key, altKey: true }));
    await settle();
  };
  await press('ArrowDown');
  assert.deepEqual(browser.current(), ['Clothing']);
  await press('ArrowDown');
  assert.deepEqual(browser.current(), ['Accessories']);
  assert.match(browser.requests.at(-1).path, /slot=clothing%3Aaccents$/);
  await press('ArrowUp');
  await press('ArrowUp');
  await press('ArrowUp');
  assert.deepEqual(browser.current(), ['All groups']);
  browser.tabs.children[1].dispatchEvent(new Event('click'));
  await press('ArrowDown');
  assert.deepEqual(browser.current(), ['All groups'], 'Most used has no groups');
});

test('a search hit names its group, except inside that group and for unsorted tags', async () => {
  const items = [
    { name: 'gloves', category: 'general', postCount: 3, summary: 'A covering for the hands.', slot: 'clothing:accents', slotLabel: 'Clothing · Accessories' },
    { name: 'kimono', category: 'general', postCount: 2, summary: '', slot: 'other:unclassified', slotLabel: 'Other · Unsorted' },
    { name: 'bow_(weapon)', category: 'general', postCount: 1, summary: '', slot: 'equipment:weapon', slotLabel: 'Objects · Weapons' },
  ];
  const browser = await tagBrowser({ slots: SLOTS, search: () => answer({ success: true, items, hasMore: false }) });
  await browser.type('bow');
  const [gloves, kimono, weapon] = browser.chips();
  assert.deepEqual([gloves.title, gloves.children[2].children[0].textContent, gloves.children[2].children[0].className], ['Clothing · Accessories\nA covering for the hands.', 'Clothing · Accessories', 'mb-tag-group']);
  assert.deepEqual([kimono.children.length, kimono.className], [2, 'mb-btn mb-tag-chip']);
  assert.deepEqual([weapon.title, weapon.className], ['Objects · Weapons', 'mb-btn mb-tag-chip mb-tag-described']);
  await browser.pick('Clothing');
  await browser.pick('Accessories');
  assert.deepEqual(browser.chips()[0].children[2].children, [], 'inside its own slot a tag does not repeat the name');
});

test('the group list stays hidden without a catalog and goes when the catalog is gone', async () => {
  const missing = await tagBrowser({ state: 'missing', slots: SLOTS });
  assert.equal(missing.rail.hidden, true);
  const gone = await tagBrowser({ slots: SLOTS, search: () => answer({ success: false, code: 'no_catalog' }, 409) });
  await gone.pick('Creatures');
  assert.equal(gone.rail.hidden, true);
  assert.match(gone.status(), /in prompt$/, 'the local list, with no group named');
});

test('the next page of catalog hits is asked for once while hasMore is set', async () => {
  const page = (name, hasMore) => answer({ success: true, items: [{ name, postCount: 1, summary: '' }], hasMore });
  const browser = await tagBrowser({ search: (path) => (path.endsWith('offset=0') ? page('long_hair', true) : page('solo', false)) });
  await browser.type('x');
  const right = () => browser.input.dispatchEvent(Object.assign(new Event('keydown'), { key: 'ArrowRight' }));
  right();
  right();
  await settle();
  assert.deepEqual(browser.requests.slice(2).map(({ path }) => path), ['/lm/tags/search?q=x&category=all&sort=relevance&limit=96&offset=1']);
  assert.deepEqual(browser.names(), ['long hair', 'solo']);
  right();
  await settle();
  assert.equal(browser.requests.length, 3);
});

test('a 409 answer or a failed request falls back to the local list without an error', async () => {
  const gone = await tagBrowser({ search: () => answer({ success: false, code: 'no_catalog' }, 409) });
  await gone.type('hair');
  assert.deepEqual(gone.names(), ['hair ornament', 'long hair']);
  assert.match(gone.status(), /· Searching names$/);
  await gone.type('long');
  assert.equal(gone.requests.length, 2, 'without a catalog the search is not asked again');

  for (const search of [() => { throw new TypeError('network'); }, () => answer({}, 500), () => answer({ success: false })]) {
    const failed = await tagBrowser({ search });
    await failed.type('hair');
    assert.deepEqual(failed.names(), ['hair ornament', 'long hair']);
    assert.match(failed.status(), /· Searching names$/);
  }
});

test('an answer to an older filter or from before a tab switch is dropped', async () => {
  const waiting = [];
  const browser = await tagBrowser({ search: () => new Promise((resolve) => waiting.push(resolve)) });
  await browser.type('first');
  await browser.type('second');
  assert.equal(browser.requests[1].signal.aborted, true);
  waiting[1](found('solo'));
  await settle();
  waiting[0](found('long_hair'));
  await settle();
  assert.deepEqual(browser.names(), ['solo']);

  await browser.type('third');
  browser.tabs.children[1].dispatchEvent(new Event('click'));
  assert.equal(browser.requests[3].signal.aborted, true);
  waiting[2](found('long_hair'));
  await settle();
  assert.match(browser.status(), /^0 shown · 0 in prompt$/);
});

test('closing the tag browser clears its timer and aborts the request in flight', async () => {
  let late;
  const browser = await tagBrowser({ search: () => new Promise((resolve) => { late = resolve; }) });
  await browser.type('first');
  browser.edit('second');
  assert.equal(browser.pending.size, 1);
  const before = browser.chips();
  browser.module.closeTagBrowser(browser.area);
  assert.equal(browser.pending.size, 0);
  assert.equal(browser.requests[1].signal.aborted, true);
  assert.deepEqual(browser.document.body.children, []);
  late(found('solo'));
  await settle();
  assert.equal(browser.chips(), before);
  assert.equal(browser.requests.length, 2);
});

test('closing the tag browser before the catalog status answered starts nothing', async () => {
  const requests = [];
  let reply;
  const { module, document } = await load('tagmodal.js', {
    '../../scripts/api.js': { api: { fetchApi: (path, { signal }) => { requests.push({ path, signal }); return new Promise((resolve) => { reply = resolve; }); } } },
    './autocomplete.js': { tagList: async () => entries, tagText: String },
    './bridge.js': { managerAvailable: async () => true },
    './icons.js': { glyph: () => new Element() },
    './tags.js': tagsModule,
    './styles.js': {},
  }, { AbortController, URLSearchParams, localStorage: { getItem: () => null, setItem() {} }, clearTimeout });
  const area = { value: '' };
  module.openTagBrowser({ id: 1, setDirtyCanvas() {} }, area, new Element());
  await settle();
  const input = document.body.children[0].children[0].children[2].children[0].children[0];
  input.value = 'hair';
  module.closeTagBrowser(area);
  assert.equal(requests[0].signal.aborted, true);
  reply(answer({ success: true, state: 'ready' }));
  await settle();
  assert.equal(requests.length, 1);
});

test('slotGroups gathers the slots of a group and groupRows lists them under the chosen group', () => {
  const groups = slotGroups(SLOTS);
  assert.deepEqual(groups.map(({ group, label, count, slots }) => [group, label, count, slots.map(({ slot }) => slot)]), [
    ['clothing', 'Clothing', 2000, ['clothing:accents', 'clothing:top']],
    ['pose', 'Pose', 483, ['pose:expression', 'pose:posture']],
    ['creature', 'Creatures', 505, ['creature:animal']],
  ]);
  assert.deepEqual(slotGroups([]), []);
  assert.deepEqual(groupRows(groups, '').map(({ value, open }) => [value, open]), [['', undefined], ['clothing', false], ['pose', false], ['creature', undefined]]);
  for (const slot of ['clothing', 'clothing:top']) {
    assert.deepEqual(groupRows(groups, slot).map(({ value }) => value), ['', 'clothing', 'clothing:accents', 'clothing:top', 'pose', 'creature']);
  }
  assert.deepEqual(groupRows(groups, 'clothing')[2], { value: 'clothing:accents', label: 'Accessories', count: 1200, examples: ['gloves', 'bow'], child: true });
  assert.deepEqual(groupRows(groups, 'creature').map(({ value }) => value), ['', 'clothing', 'pose', 'creature'], 'a group with one slot has no rows of its own');
  assert.deepEqual(groupRows([], ''), [{ value: '', label: 'All groups' }]);
});
