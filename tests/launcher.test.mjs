import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { afterEach, beforeEach, test } from 'node:test';
import vm from 'node:vm';
import { createDocument, find, frames, text } from './dom_support.mjs';
import * as embedpanel from '../web/embedpanel.js';
import * as launchermenu from '../web/launchermenu.js';

const { closeOverlay, mountPanel, overlayOpen } = embedpanel;
const { BUTTON_MODES, REOPEN_MODES, buttonMode, closeMenu, menuOpen, menuPosition, toggleMenu } = launchermenu;
const MODULE = 'http://127.0.0.1:8188/extensions/comfyui-moobox/launcher.js';
const URL_ROOT = 'http://127.0.0.1:8188/lm-ui/?embed=1';
const TAB_ARGS = ['http://127.0.0.1:8188/lm-ui/', '_blank', 'noopener'];

let document, saved;
beforeEach(() => {
  saved = { document: globalThis.document, window: globalThis.window };
  document = createDocument();
  globalThis.document = document;
  globalThis.window = { innerWidth: 1400 };
});
afterEach(() => {
  closeMenu();
  closeOverlay();
  // Opening without keep drops a frame that a test left parked.
  mountPanel(document.createElement('div'), URL_ROOT, false)();
  globalThis.document = saved.document;
  globalThis.window = saved.window;
});

const menus = () => find(document.body, (item) => item.attributes.role === 'menu');
const items = () => find(document.body, (item) => item.attributes.role === 'menuitem');
const entries = (calls = []) => ['Overlay', 'Sidebar', 'Tab'].map((label, index) => ({ label, note: index === 1 ? 'default' : '', run: () => calls.push(label) }));
function anchorAt(rect) {
  const anchor = document.createElement('button');
  anchor.rect = rect;
  document.body.append(anchor);
  return anchor;
}

test('the button setting has three values and anything else means the first one', () => {
  assert.deepEqual(BUTTON_MODES, ['Overlay', 'Sidebar', 'New tab']);
  for (const mode of BUTTON_MODES) assert.equal(buttonMode(mode), mode);
  for (const value of [undefined, null, '', 'overlay', 'new tab', 'Panel', 0, {}]) assert.equal(buttonMode(value), 'Overlay');
});

test('the menu hangs below its anchor with the right edges aligned, and stays inside the window', () => {
  assert.deepEqual(menuPosition({ right: 1000, bottom: 40 }, 1400), { left: 760, top: 44 });
  // An anchor at the far right or the far left keeps the margin of the window.
  assert.deepEqual(menuPosition({ right: 1400, bottom: 40 }, 1400), { left: 1152, top: 44 });
  assert.deepEqual(menuPosition({ right: 30, bottom: 40 }, 1400), { left: 8, top: 44 });
  // Without an anchor: below the top bar at the right edge.
  assert.deepEqual(menuPosition(undefined, 1400), { left: 1152, top: 48 });
  // A window narrower than the menu keeps the left margin.
  assert.deepEqual(menuPosition({ right: 200, bottom: 40 }, 200), { left: 8, top: 44 });
});

test('the menu lists every way to open the manager, marks the default and focuses the first entry', () => {
  const anchor = anchorAt({ right: 1000, bottom: 40 });
  assert.equal(menuOpen(), false);
  assert.equal(toggleMenu(anchor, entries()), true);
  assert.equal(menuOpen(), true);
  const [menu] = menus();
  assert.equal(menu.attributes['aria-label'], 'Open MooBox LM');
  assert.match(menu.className, /\bmb-popup\b/);
  assert.deepEqual([menu.style.left, menu.style.top], ['760px', '44px']);
  assert.deepEqual(items().map(text), ['Overlay', 'Sidebardefault', 'Tab']);
  assert.ok(items().every((item) => item.type === 'button'));
  assert.equal(document.activeElement, items()[0]);
  assert.deepEqual(document.listeners.map((item) => [item.type, item.options]), [['pointerdown', true]]);
});

test('choosing an entry closes the menu first and then runs it once', () => {
  const calls = [];
  toggleMenu(anchorAt({ right: 1000, bottom: 40 }), entries(calls).map((entry) => ({ ...entry, run: () => { calls.push(menuOpen()); entry.run(); } })));
  items()[2].dispatch('click');
  assert.deepEqual(calls, [false, 'Tab']);
  assert.equal(menus().length, 0);
  assert.equal(document.listeners.length, 0);
});

test('a second toggle on the same button closes the menu; another button moves it', () => {
  const [first, second] = [anchorAt({ right: 1000, bottom: 40 }), anchorAt({ right: 500, bottom: 60 })];
  toggleMenu(first, entries());
  assert.equal(toggleMenu(first, entries()), false);
  assert.equal(menus().length, 0);
  assert.equal(document.listeners.length, 0);
  toggleMenu(first, entries());
  assert.equal(toggleMenu(second, entries()), true);
  assert.equal(menus().length, 1);
  assert.deepEqual([menus()[0].style.left, menus()[0].style.top], ['260px', '64px']);
  assert.equal(document.listeners.length, 1);
});

test('without a button to hang on, the menu opens below the top bar and a second toggle closes it', () => {
  assert.equal(toggleMenu(null, entries()), true);
  assert.deepEqual([menus()[0].style.left, menus()[0].style.top], ['1152px', '48px']);
  assert.equal(toggleMenu(null, entries()), false);
  assert.equal(menus().length, 0);
});

test('a press outside closes the menu; a press inside it or on its button does not', () => {
  const anchor = anchorAt({ right: 1000, bottom: 40 });
  const icon = document.createElement('i');
  anchor.append(icon);
  const elsewhere = document.createElement('canvas');
  document.body.append(elsewhere);
  toggleMenu(anchor, entries());
  for (const target of [menus()[0], items()[1], anchor, icon]) document.dispatch('pointerdown', { target });
  assert.equal(menuOpen(), true);
  document.dispatch('pointerdown', { target: elsewhere });
  assert.equal(menuOpen(), false);
  assert.equal(menus().length, 0);
  assert.equal(document.listeners.length, 0);
});

test('Escape closes the menu and returns the focus; Tab closes it; the arrow keys walk the entries and wrap', () => {
  const anchor = anchorAt({ right: 1000, bottom: 40 });
  let prevented = 0, stopped = 0;
  const key = (name) => menus()[0].dispatch('keydown', { key: name, preventDefault: () => prevented++, stopPropagation: () => stopped++ });
  toggleMenu(anchor, entries());
  const order = [];
  for (const name of ['ArrowDown', 'ArrowDown', 'ArrowDown', 'ArrowUp', 'End', 'Home', 'ArrowUp']) {
    key(name);
    order.push(items().indexOf(document.activeElement));
  }
  assert.deepEqual(order, [1, 2, 0, 2, 2, 0, 2]);
  assert.equal(prevented, 7);
  key('a');
  assert.equal(menuOpen(), true);
  assert.equal(prevented, 7);
  key('Escape');
  assert.equal(menuOpen(), false);
  assert.equal(document.activeElement, anchor);
  assert.equal(prevented, 8);
  // Every key typed in the menu stays out of ComfyUI's shortcuts.
  assert.equal(stopped, 9);

  toggleMenu(anchor, entries());
  key('Tab');
  assert.equal(menuOpen(), false);
  assert.equal(document.listeners.length, 0);
});

test('an empty menu opens and closes without an error', () => {
  toggleMenu(null, []);
  menus()[0].dispatch('keydown', { key: 'ArrowDown', preventDefault() {}, stopPropagation() {} });
  assert.equal(items().length, 0);
  closeMenu();
  closeMenu();
  assert.equal(menuOpen(), false);
});

test('the menu starts no timer and keeps its document listener only while it is open', async () => {
  const source = await readFile(new URL('../web/launchermenu.js', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /setInterval|setTimeout|window\.addEventListener/);
  assert.equal(source.match(/document\.addEventListener/g).length, 1);
  assert.equal(source.match(/document\.removeEventListener/g).length, 1);
  const launcher = await readFile(new URL('../web/launcher.js', import.meta.url), 'utf8');
  assert.doesNotMatch(launcher, /setInterval|setTimeout|document\.addEventListener|window\.addEventListener/);
});

// launcher.js in a realm of its own, with ComfyUI's app and api replaced.
async function launcher({ found = true, mode, reopen } = {}) {
  const registered = [], tabs = [], opened = [], apiListeners = [], toggled = [];
  const menu = document.createElement('div');
  const app = {
    registerExtension: (extension) => registered.push(extension),
    ui: { menuContainer: menu, settings: { getSettingValue: (id) => (id === 'MooBox.Manager.Reopen' ? reopen : mode) } },
    extensionManager: { registerSidebarTab: (tab) => tabs.push(tab), sidebarTab: { toggleSidebarTab: (id) => toggled.push(id) } },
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
    './launchermenu.js': launchermenu,
    './modernui.js': { managerAppUrl: (moduleUrl) => new URL('../../lm-ui/', moduleUrl).href },
    './styles.js': {},
  };
  await module.link((specifier) => new vm.SyntheticModule(Object.keys(mocks[specifier]), function () {
    for (const [name, item] of Object.entries(mocks[specifier])) this.setExport(name, item);
  }, { context }));
  await module.evaluate();
  registered[0].setup();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const [main, options] = registered[1]?.actionBarButtons ?? [];
  return { app, registered, tabs, opened, apiListeners, toggled, menu, main, options, exports: module.namespace };
}

test('without the manager there is no button, panel, command or setting', async () => {
  const { registered, tabs, menu } = await launcher({ found: false });
  assert.equal(registered.length, 1);
  assert.deepEqual(Object.keys(registered[0]).sort(), ['name', 'setup']);
  assert.equal(tabs.length, 0);
  assert.equal(menu.children.length, 0);
});

test('with the manager: the button and its options button, classic ones too, a sidebar panel, two commands and two settings', async () => {
  const { registered, tabs, menu } = await launcher();
  const [, extension] = registered;
  // The arrays were made in the launcher's realm, so they are copied before they are compared.
  assert.deepEqual([...extension.actionBarButtons].map((button) => button.icon), ['mb-logo', 'mb-chevron']);
  assert.ok([...extension.actionBarButtons].every((button) => button.tooltip && typeof button.onClick === 'function'));
  assert.deepEqual([...extension.commands].map((command) => command.id), ['MooBox.Manager.ToggleOverlay', 'MooBox.Manager.OpenTab']);
  const [setting, reopen] = extension.settings;
  assert.equal(extension.settings.length, 2);
  assert.equal(setting.id, 'MooBox.Manager.Button');
  assert.equal(setting.type, 'combo');
  assert.deepEqual([...setting.options], ['Overlay', 'Sidebar', 'New tab']);
  assert.equal(setting.defaultValue, 'Overlay');
  assert.equal(reopen.id, 'MooBox.Manager.Reopen');
  assert.equal(reopen.type, 'combo');
  assert.deepEqual([...reopen.options], REOPEN_MODES);
  assert.equal(reopen.defaultValue, 'Continue where I left off');
  const classic = find(menu, (item) => item.tagName === 'button');
  assert.equal(classic.length, 2);
  assert.equal(classic[1].attributes['aria-haspopup'], 'menu');
  assert.ok(classic[1].attributes['aria-label']);
  assert.equal(tabs.length, 1);
  assert.deepEqual([tabs[0].id, tabs[0].type, tabs[0].title], ['moobox-lm', 'custom', 'MooBox LM']);
});

test('the button opens the overlay by default and listens for an opened workflow only while it is open', async () => {
  for (const mode of ['Overlay', undefined, 'something else']) {
    const { main, opened, apiListeners, toggled } = await launcher({ mode });
    main.onClick();
    assert.equal(overlayOpen(), true);
    assert.equal(frames(document.body)[0].src, URL_ROOT);
    assert.deepEqual(apiListeners.map((item) => item.type), ['moobox_lm.open_workflow']);
    main.onClick();
    assert.equal(overlayOpen(), false);
    assert.equal(apiListeners.length, 0);
    assert.equal(opened.length + toggled.length, 0);
  }
});

test('a workflow that the manager opens in this tab closes the overlay', async () => {
  const { registered, apiListeners } = await launcher();
  registered[1].commands[0].function();
  assert.equal(overlayOpen(), true);
  apiListeners[0].listener({ detail: { request_id: 'r1' } });
  assert.equal(overlayOpen(), false);
  assert.equal(apiListeners.length, 0);
  assert.equal(find(document.body, (item) => item.attributes.role === 'dialog').length, 0);
});

test('with the setting on "New tab" the buttons open lm-ui/ in a browser tab and leave the canvas alone', async () => {
  const { registered, main, opened, apiListeners, toggled, menu } = await launcher({ mode: 'New tab' });
  main.onClick();
  find(menu, (item) => item.tagName === 'button')[0].dispatch('click');
  assert.deepEqual(opened, [TAB_ARGS, TAB_ARGS]);
  assert.equal(overlayOpen(), false);
  assert.equal(apiListeners.length + toggled.length, 0);
  registered[1].commands[1].function();
  assert.equal(opened.length, 3);
});

test('with the setting on "Sidebar" the button toggles the MooBox LM sidebar tab', async () => {
  const { main, opened, toggled } = await launcher({ mode: 'Sidebar' });
  main.onClick();
  main.onClick();
  assert.deepEqual(toggled, ['moobox-lm', 'moobox-lm']);
  assert.equal(overlayOpen(), false);
  assert.equal(opened.length, 0);
});

test('a ComfyUI without a sidebar toggle does not break the Sidebar choice', async () => {
  const { app, main } = await launcher({ mode: 'Sidebar' });
  delete app.extensionManager.sidebarTab;
  assert.doesNotThrow(() => main.onClick());
});

test('the options button offers all three ways, whatever the setting, and marks the one the button uses', async () => {
  for (const [mode, marked] of [['Overlay', 0], ['Sidebar', 1], ['New tab', 2], [undefined, 0]]) {
    const { options } = await launcher({ mode });
    const anchor = anchorAt({ right: 1200, bottom: 36 });
    options.onClick({ currentTarget: anchor });
    assert.deepEqual(items().map((item) => text(item.children[0])), ['Overlay on the canvas', 'Sidebar panel', 'New browser tab']);
    assert.deepEqual(items().map((item) => text(item)).findIndex((label) => label.endsWith('default')), marked);
    assert.equal(items().filter((item) => text(item).endsWith('default')).length, 1);
    assert.deepEqual([menus()[0].style.left, menus()[0].style.top], ['960px', '40px']);
    options.onClick({ currentTarget: anchor });
    assert.equal(menuOpen(), false);
  }
});

test('each entry of the options menu opens the manager its own way, independent of the setting', async () => {
  const { options, opened, toggled, apiListeners } = await launcher({ mode: 'New tab' });
  const anchor = anchorAt({ right: 1200, bottom: 36 });
  const choose = (index) => { options.onClick({ currentTarget: anchor }); items()[index].dispatch('click'); };

  choose(0);
  assert.equal(overlayOpen(), true);
  assert.equal(menuOpen(), false);
  // The sidebar panel sits behind the overlay, so choosing it closes the overlay and its listener.
  choose(1);
  assert.equal(overlayOpen(), false);
  assert.equal(apiListeners.length, 0);
  assert.deepEqual(toggled, ['moobox-lm']);
  choose(2);
  assert.deepEqual(opened, [TAB_ARGS]);
  assert.equal(document.listeners.length, 0);
});

test('the options menu still opens when ComfyUI passes no click: below the action bar, or else at the right edge', async () => {
  const { options } = await launcher();
  document.found = anchorAt({ right: 900, bottom: 36 });
  options.onClick();
  assert.deepEqual([menus()[0].style.left, menus()[0].style.top], ['660px', '40px']);
  closeMenu();
  // A click whose target is not an element, and no action bar on the page.
  document.found = null;
  options.onClick({ target: {} });
  assert.deepEqual([menus()[0].style.left, menus()[0].style.top], ['1152px', '48px']);
});

test('the classic options button opens the same menu at itself', async () => {
  const { menu } = await launcher({ mode: 'Sidebar' });
  const [, classic] = find(menu, (item) => item.tagName === 'button');
  classic.rect = { right: 400, bottom: 30 };
  document.body.append(menu);
  classic.dispatch('click');
  assert.equal(items().length, 3);
  assert.deepEqual([menus()[0].style.left, menus()[0].style.top], ['160px', '34px']);
  classic.dispatch('click');
  assert.equal(menuOpen(), false);
});

test('the sidebar panel mounts the frame on render and removes it on destroy, in any order ComfyUI calls them', async () => {
  const { tabs } = await launcher();
  const [tab] = tabs;
  const el = document.createElement('div');
  document.body.append(el);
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

test('the reopen setting has two values', () => {
  assert.deepEqual(REOPEN_MODES, ['Continue where I left off', 'Start on the home page']);
});

test('by default, and with an unknown value, the overlay and the sidebar panel keep one app between them', async () => {
  for (const reopen of [undefined, 'Continue where I left off', 'something else']) {
    const { main, tabs } = await launcher({ reopen });
    main.onClick();
    const [frame] = frames(document.body);
    assert.equal(frame.src, URL_ROOT);
    main.onClick();
    assert.equal(overlayOpen(), false);
    assert.deepEqual(frames(document.body), [frame]);
    const el = document.createElement('div');
    document.body.append(el);
    tabs[0].render(el);
    assert.deepEqual(frames(el), [frame]);
    tabs[0].destroy();
    assert.deepEqual(frames(document.body), [frame]);
    assert.equal(frames(el).length, 0);
    main.onClick();
    assert.deepEqual(frames(document.body), [frame]);
    main.onClick();
    mountPanel(document.createElement('div'), URL_ROOT, false)();
    el.remove();
  }
});

test('with the setting on "Start on the home page" a closed overlay or panel leaves no frame and the next one starts fresh', async () => {
  const { main, tabs } = await launcher({ reopen: 'Start on the home page' });
  main.onClick();
  const [first] = frames(document.body);
  assert.equal(first.src, `${URL_ROOT}&fresh=1`);
  main.onClick();
  assert.equal(document.body.children.length, 0);
  const el = document.createElement('div');
  document.body.append(el);
  tabs[0].render(el);
  const [second] = frames(el);
  assert.notEqual(second, first);
  assert.equal(second.src, `${URL_ROOT}&fresh=1`);
  tabs[0].destroy();
  assert.deepEqual(document.body.children, [el]);
  assert.equal(el.children.length, 0);
});

const LINK = 'http://127.0.0.1:8188/lm-ui/checkpoints?open=%2Fm%2Fa.safetensors';
const EMBEDDED = `${LINK}&embed=1`;

test('a link opens the overlay on its page, an open overlay only gets the new frame, and an opened workflow still closes it', async () => {
  for (const mode of ['Overlay', undefined]) {
    const { exports, apiListeners, opened, toggled } = await launcher({ mode });
    exports.openManagerLink(LINK);
    assert.equal(overlayOpen(), true);
    assert.deepEqual(frames(document.body).map((frame) => frame.src), [EMBEDDED]);
    exports.openManagerLink(`${LINK}x`);
    assert.equal(overlayOpen(), true);
    assert.deepEqual(frames(document.body).map((frame) => frame.src), [`${LINK}x&embed=1`]);
    assert.equal(apiListeners.length, 1);
    apiListeners[0].listener({});
    assert.equal(overlayOpen(), false);
    assert.equal(apiListeners.length + opened.length + toggled.length, 0);
  }
});

test('a link in Sidebar mode opens the sidebar tab on its page, or shows the page in the open panel', async () => {
  const { exports, tabs, toggled, opened } = await launcher({ mode: 'Sidebar', reopen: 'Start on the home page' });
  exports.openManagerLink(LINK);
  assert.deepEqual(toggled, ['moobox-lm']);
  const el = document.createElement('div');
  document.body.append(el);
  tabs[0].render(el);
  assert.deepEqual(frames(el).map((frame) => frame.src), [EMBEDDED]);
  exports.openManagerLink(`${LINK}x`);
  assert.deepEqual(toggled, ['moobox-lm']);
  assert.deepEqual(frames(document.body).map((frame) => frame.src), [`${LINK}x&embed=1`]);
  assert.equal(opened.length, 0);
  tabs[0].destroy();
  assert.equal(frames(document.body).length, 0);
});

test('a link in New tab mode opens a browser tab and leaves the canvas alone', async () => {
  const { exports, opened, toggled, apiListeners } = await launcher({ mode: 'New tab' });
  exports.openManagerLink(LINK);
  assert.deepEqual(opened, [[LINK, '_blank', 'noopener']]);
  assert.equal(overlayOpen(), false);
  assert.equal(frames(document.body).length + toggled.length + apiListeners.length, 0);
});

test('an anchor keeps its tab for modified clicks and in New tab mode; a plain click follows the setting', async () => {
  const click = (link, event = {}) => {
    let prevented = false;
    link.dispatch('click', { button: 0, ...event, preventDefault: () => { prevented = true; } });
    return prevented;
  };
  const { exports, opened } = await launcher();
  const link = document.createElement('a');
  link.href = LINK;
  const before = [];
  exports.followButtonSetting(link, () => before.push('closed'));
  assert.equal(link.listeners.length, 1);
  for (const modified of [{ button: 1 }, { ctrlKey: true }, { metaKey: true }, { shiftKey: true }, { altKey: true }]) assert.equal(click(link, modified), false);
  assert.equal(overlayOpen(), false);
  assert.equal(click(link), true);
  assert.deepEqual(before, ['closed']);
  assert.deepEqual(frames(document.body).map((frame) => frame.src), [EMBEDDED]);
  assert.equal(opened.length, 0);
  closeOverlay();
  const tab = await launcher({ mode: 'New tab' });
  const plain = document.createElement('a');
  plain.href = LINK;
  tab.exports.followButtonSetting(plain);
  assert.equal(click(plain), false);
  assert.equal(overlayOpen(), false);
});
