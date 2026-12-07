import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { afterEach, beforeEach, test } from 'node:test';
import vm from 'node:vm';
import * as embedpanel from '../web/embedpanel.js';

const { BUTTON_MODES, closeOverlay, embedUrl, mountPanel, opensOverlay, overlayOpen, toggleOverlay } = embedpanel;
const MODULE = 'http://127.0.0.1:8188/extensions/comfyui-moobox/launcher.js';
const URL_ROOT = 'http://127.0.0.1:8188/lm-ui/?embed=1';

// A DOM that is just big enough: a tree, attributes and a count of the listeners that are still attached.
class Element {
  children = [];
  parentNode = null;
  attributes = {};
  dataset = {};
  listeners = [];
  constructor(tag) { this.tagName = tag; }
  get isConnected() { return this === document.body || Boolean(this.parentNode?.isConnected); }
  adopt(children) {
    return children.map((item) => {
      const child = typeof item === 'string' ? Object.assign(new Element('#text'), { textContent: item }) : item;
      child.parentNode?.drop(child);
      child.parentNode = this;
      return child;
    });
  }
  drop(child) { this.children = this.children.filter((item) => item !== child); child.parentNode = null; }
  append(...children) { this.children.push(...this.adopt(children)); }
  replaceChildren(...children) {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    this.append(...children);
  }
  remove() { this.parentNode?.drop(this); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(type, listener) { this.listeners.push({ type, listener }); }
  removeEventListener(type, listener) { this.listeners = this.listeners.filter((item) => item.type !== type || item.listener !== listener); }
  dispatch(type, event = {}) { for (const item of [...this.listeners]) if (item.type === type) item.listener({ target: this, ...event }); }
  focus() { document.activeElement = this; }
}
const all = (node) => [node, ...node.children.flatMap(all)];
const find = (node, test) => all(node).filter(test);
const frames = (node) => find(node, (item) => item.tagName === 'iframe');
const attached = (node) => all(node).reduce((count, item) => count + item.listeners.length, 0);

let document, saved;
beforeEach(() => {
  saved = globalThis.document;
  document = { body: new Element('body'), activeElement: null, createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag) };
  globalThis.document = document;
});
afterEach(() => {
  closeOverlay();
  globalThis.document = saved;
});

test('the embedded app is lm-ui/ at the ComfyUI root with the embed flag, behind a proxy prefix too', () => {
  assert.equal(embedUrl(MODULE), URL_ROOT);
  assert.equal(embedUrl('https://example.test/comfy/extensions/comfyui-moobox/launcher.js'), 'https://example.test/comfy/lm-ui/?embed=1');
  assert.equal(embedUrl('http://[::1]:8188/extensions/another-folder-name/launcher.js'), 'http://[::1]:8188/lm-ui/?embed=1');
});

test('only an explicit "New tab" keeps the button on a browser tab', () => {
  assert.deepEqual(BUTTON_MODES, ['Overlay', 'New tab']);
  assert.equal(opensOverlay('Overlay'), true);
  assert.equal(opensOverlay('New tab'), false);
  for (const value of [undefined, null, '', 'new tab', 'Panel', 0]) assert.equal(opensOverlay(value), true);
});

test('the sidebar panel shows the app in one named frame', () => {
  const el = new Element('div');
  el.append(new Element('p'));
  mountPanel(el, URL_ROOT);
  assert.equal(el.children.length, 1);
  assert.equal(el.children[0].className, 'mb-embed-panel');
  const [frame] = frames(el);
  assert.equal(frames(el).length, 1);
  assert.equal(frame.src, URL_ROOT);
  assert.equal(frame.title, 'MooBox LM');
  assert.equal(attached(el), 0);
});

test('rendering a panel that is already there keeps its frame, so the app does not reload', () => {
  const el = new Element('div');
  const first = mountPanel(el, URL_ROOT);
  const [frame] = frames(el);
  const second = mountPanel(el, URL_ROOT);
  assert.equal(second, first);
  assert.deepEqual(frames(el), [frame]);
});

test('closing the panel removes the frame; closing twice and reopening are safe', () => {
  const el = new Element('div');
  const remove = mountPanel(el, URL_ROOT);
  const [frame] = frames(el);
  remove();
  assert.equal(frames(el).length, 0);
  assert.equal(el.children.length, 0);
  assert.equal(frame.isConnected, false);
  remove();
  mountPanel(el, URL_ROOT);
  assert.equal(frames(el).length, 1);
  assert.notEqual(frames(el)[0], frame);
});

test('a container that ComfyUI emptied gets a new frame, and the old cleanup leaves it alone', () => {
  const el = new Element('div');
  const stale = mountPanel(el, URL_ROOT);
  el.replaceChildren();
  mountPanel(el, URL_ROOT);
  const [frame] = frames(el);
  stale();
  assert.deepEqual(frames(el), [frame]);
});

test('two containers each get their own frame', () => {
  const [a, b] = [new Element('div'), new Element('div')];
  const removeA = mountPanel(a, URL_ROOT);
  mountPanel(b, URL_ROOT);
  removeA();
  assert.equal(frames(a).length, 0);
  assert.equal(frames(b).length, 1);
});

test('the overlay is a labelled modal dialog on the body with the app in a frame and the focus on Close', () => {
  assert.equal(overlayOpen(), false);
  assert.equal(toggleOverlay(URL_ROOT), true);
  assert.equal(overlayOpen(), true);
  assert.equal(document.body.children.length, 1);
  const [backdrop] = document.body.children;
  assert.match(backdrop.className, /\bmb-popup\b/);
  const [dialog] = find(backdrop, (item) => item.attributes.role === 'dialog');
  assert.equal(dialog.attributes['aria-modal'], 'true');
  assert.equal(dialog.attributes['aria-label'], 'MooBox LM');
  assert.equal(frames(dialog).length, 1);
  assert.equal(frames(dialog)[0].src, URL_ROOT);
  const [close] = find(dialog, (item) => item.tagName === 'button');
  assert.equal(close.attributes['aria-label'], 'Close MooBox LM');
  assert.equal(close.type, 'button');
  assert.equal(document.activeElement, close);
});

test('a second toggle closes the overlay: nothing is left on the body, no listener stays and the focus returns', () => {
  const opener = new Element('button');
  document.body.append(opener);
  opener.focus();
  let closed = 0;
  toggleOverlay(URL_ROOT, () => closed++);
  const backdrop = document.body.children[1];
  assert.ok(attached(backdrop) > 0);
  assert.equal(toggleOverlay(URL_ROOT, () => assert.fail('a closing toggle opens nothing')), false);
  assert.equal(overlayOpen(), false);
  assert.deepEqual(document.body.children, [opener]);
  assert.equal(attached(backdrop), 0);
  assert.equal(frames(backdrop)[0].isConnected, false);
  assert.equal(document.activeElement, opener);
  assert.equal(closed, 1);
  closeOverlay();
  assert.equal(closed, 1);
});

test('Escape on the overlay closes it; other keys do not', () => {
  toggleOverlay(URL_ROOT);
  const [dialog] = find(document.body, (item) => item.attributes.role === 'dialog');
  let prevented = 0, stopped = 0;
  const key = (name) => dialog.dispatch('keydown', { key: name, preventDefault: () => prevented++, stopPropagation: () => stopped++ });
  for (const name of ['Enter', 'Tab', 'a', 'Esc']) key(name);
  assert.equal(overlayOpen(), true);
  assert.equal(prevented, 0);
  key('Escape');
  assert.equal(overlayOpen(), false);
  assert.deepEqual([prevented, stopped], [1, 1]);
  assert.equal(document.body.children.length, 0);
});

test('a press on the backdrop closes the overlay, a press inside it does not', () => {
  toggleOverlay(URL_ROOT);
  const [backdrop] = document.body.children;
  const [dialog] = find(backdrop, (item) => item.attributes.role === 'dialog');
  backdrop.dispatch('pointerdown', { target: dialog });
  backdrop.dispatch('pointerdown', { target: frames(dialog)[0] });
  assert.equal(overlayOpen(), true);
  backdrop.dispatch('pointerdown');
  assert.equal(overlayOpen(), false);
});

test('the close button closes the overlay once, also when it is pressed again afterwards', () => {
  let closed = 0;
  toggleOverlay(URL_ROOT, () => closed++);
  const [close] = find(document.body, (item) => item.tagName === 'button');
  const [press] = close.listeners.filter((item) => item.type === 'click');
  press.listener();
  press.listener();
  assert.equal(overlayOpen(), false);
  assert.equal(closed, 1);
});

test('there is one overlay at a time and closing without one does nothing', () => {
  closeOverlay();
  assert.equal(document.body.children.length, 0);
  toggleOverlay(URL_ROOT);
  toggleOverlay(URL_ROOT);
  toggleOverlay(URL_ROOT);
  assert.equal(document.body.children.length, 1);
  assert.equal(frames(document.body).length, 1);
});

test('the focus is not sent to an opener that left the page', () => {
  const opener = new Element('button');
  document.body.append(opener);
  opener.focus();
  toggleOverlay(URL_ROOT);
  const [close] = find(document.body, (item) => item.tagName === 'button' && item !== opener);
  opener.remove();
  closeOverlay();
  assert.equal(document.activeElement, close);
});

test('the panel and the overlay start no timer and no document or window listener', async () => {
  for (const file of ['embedpanel.js', 'launcher.js']) {
    const source = await readFile(new URL(`../web/${file}`, import.meta.url), 'utf8');
    assert.doesNotMatch(source, /setInterval|setTimeout|document\.addEventListener|window\.addEventListener/, file);
  }
});

// launcher.js in a realm of its own, with ComfyUI's app and api replaced.
async function launcher({ found = true, mode } = {}) {
  const registered = [], tabs = [], opened = [], apiListeners = [];
  const menu = new Element('div');
  const app = {
    registerExtension: (extension) => registered.push(extension),
    ui: { menuContainer: menu, settings: { getSettingValue: () => mode } },
    extensionManager: { registerSidebarTab: (tab) => tabs.push(tab) },
  };
  const api = {
    addEventListener: (type, listener) => apiListeners.push({ type, listener }),
    removeEventListener: (type, listener) => apiListeners.splice(apiListeners.findIndex((item) => item.type === type && item.listener === listener), 1),
  };
  const context = vm.createContext({ document, window: { open: (...args) => opened.push(args) }, URL });
  const url = new URL('../web/launcher.js', import.meta.url);
  const module = new vm.SourceTextModule(await readFile(url, 'utf8'), { context, initializeImportMeta: (meta) => { meta.url = MODULE; } });
  const mocks = {
    '../../scripts/app.js': { app },
    '../../scripts/api.js': { api },
    './bridge.js': { managerAvailable: async () => found },
    './embedpanel.js': embedpanel,
    './modernui.js': { managerAppUrl: (moduleUrl) => new URL('../../lm-ui/', moduleUrl).href },
    './styles.js': {},
  };
  await module.link((specifier) => new vm.SyntheticModule(Object.keys(mocks[specifier]), function () {
    for (const [name, item] of Object.entries(mocks[specifier])) this.setExport(name, item);
  }, { context }));
  await module.evaluate();
  registered[0].setup();
  await new Promise((resolve) => setTimeout(resolve, 0));
  return { registered, tabs, opened, apiListeners, menu };
}

test('without the manager there is no button, panel, command or setting', async () => {
  const { registered, tabs, menu } = await launcher({ found: false });
  assert.equal(registered.length, 1);
  assert.deepEqual(Object.keys(registered[0]).sort(), ['name', 'setup']);
  assert.equal(tabs.length, 0);
  assert.equal(menu.children.length, 0);
});

test('with the manager: a top bar button, a classic button, a sidebar panel, two commands and the button setting', async () => {
  const { registered, tabs, menu } = await launcher();
  const [, extension] = registered;
  assert.equal(extension.actionBarButtons.length, 1);
  // The arrays were made in the launcher's realm, so they are copied before they are compared.
  assert.deepEqual([...extension.commands].map((command) => command.id), ['MooBox.Manager.ToggleOverlay', 'MooBox.Manager.OpenTab']);
  const [setting] = extension.settings;
  assert.equal(setting.id, 'MooBox.Manager.Button');
  assert.deepEqual([...setting.options], ['Overlay', 'New tab']);
  assert.equal(setting.defaultValue, 'Overlay');
  assert.equal(menu.children.length, 1);
  assert.equal(tabs.length, 1);
  assert.deepEqual([tabs[0].id, tabs[0].type, tabs[0].title], ['moobox-lm', 'custom', 'MooBox LM']);
});

test('the button opens the overlay by default and listens for an opened workflow only while it is open', async () => {
  for (const mode of ['Overlay', undefined]) {
    const { registered, opened, apiListeners } = await launcher({ mode });
    const [button] = registered[1].actionBarButtons;
    button.onClick();
    assert.equal(overlayOpen(), true);
    assert.equal(frames(document.body)[0].src, URL_ROOT);
    assert.deepEqual(apiListeners.map((item) => item.type), ['moobox_lm.open_workflow']);
    button.onClick();
    assert.equal(overlayOpen(), false);
    assert.equal(apiListeners.length, 0);
    assert.equal(opened.length, 0);
  }
});

test('a workflow that the manager opens in this tab closes the overlay', async () => {
  const { registered, apiListeners } = await launcher();
  registered[1].commands[0].function();
  assert.equal(overlayOpen(), true);
  apiListeners[0].listener({ detail: { request_id: 'r1' } });
  assert.equal(overlayOpen(), false);
  assert.equal(apiListeners.length, 0);
  assert.equal(document.body.children.length, 0);
});

test('with the setting on "New tab" the buttons open lm-ui/ in a browser tab and leave the canvas alone', async () => {
  const { registered, opened, apiListeners, menu } = await launcher({ mode: 'New tab' });
  registered[1].actionBarButtons[0].onClick();
  menu.children[0].dispatch('click');
  assert.deepEqual(opened, Array(2).fill(['http://127.0.0.1:8188/lm-ui/', '_blank', 'noopener']));
  assert.equal(overlayOpen(), false);
  assert.equal(apiListeners.length, 0);
  registered[1].commands[1].function();
  assert.equal(opened.length, 3);
});

test('the sidebar panel mounts the frame on render and removes it on destroy, in any order ComfyUI calls them', async () => {
  const { tabs } = await launcher();
  const [tab] = tabs;
  const el = new Element('div');
  tab.destroy();
  const cleanup = tab.render(el);
  const [frame] = frames(el);
  assert.equal(frame.src, URL_ROOT);
  tab.render(el);
  assert.deepEqual(frames(el), [frame]);
  tab.destroy();
  assert.equal(frames(el).length, 0);
  cleanup();
  tab.destroy();
  tab.render(el);
  assert.equal(frames(el).length, 1);
  tab.render(el)();
  assert.equal(frames(el).length, 0);
});
