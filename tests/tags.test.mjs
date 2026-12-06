import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as tagsModule from '../web/tags.js';
import { browseTags, bumpUsage, completion, currentToken, formatTags, parseTags, promptTags, searchTags, tidyWhitespace, toggleTag } from '../web/tags.js';

test('formatTags matches the Python format_tags on the shared cases', async () => {
  for (const [text, expected] of JSON.parse(await readFile(new URL('./format_cases.json', import.meta.url), 'utf8'))) assert.equal(formatTags(text), expected);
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
  replaceChildren(...items) { this.children = []; this.append(...items); }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((child) => child !== this); }
  setAttribute() {}
  closest() { return null; }
  contains(target) { return this === target; }
  scrollIntoView() {}
  getBoundingClientRect() { return { left: 0, top: 0, width: 0, height: 0 }; }
}
class HTMLTextAreaElement extends Element {}
class HTMLInputElement extends Element {}

// Loads a web/ module with a fake document that records its document listeners and counts the timers it starts.
async function load(file, mocks) {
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
    setTimeout: timer('timeout'), setInterval: timer('interval'), requestAnimationFrame: timer('frame') });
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

test('removing a tag prompt widget releases its fields and closes its tag browser', async () => {
  const released = [];
  const closed = [];
  let extension;
  const { listeners, timers } = await load('tagprompt.js', {
    '../../scripts/app.js': { app: { registerExtension(value) { extension = value; } } },
    './autocomplete.js': { release: (el) => released.push(el) },
    './icons.js': { glyph: () => new Element() },
    './tagmodal.js': { closeTagBrowser: (area) => closed.push(area), openTagBrowser() {}, recordTag() {} },
    './tags.js': tagsModule,
  });
  const node = { addDOMWidget: (name, type, element, options) => ({ name, element, options }) };
  const { widget } = extension.getCustomWidgets().MOOBOX_TAGS(node, 'tags');
  widget.onRemove();
  const [picker, area] = [widget.element.children[0].children[0], widget.element.children[1]];
  assert.deepEqual(released, [picker, area]);
  assert.deepEqual(closed, [area]);
  assert.deepEqual([listeners, timers], [[], []]);
});
