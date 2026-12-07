import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { afterEach, beforeEach, test } from 'node:test';
import { attached, createDocument, find, frames } from './dom_support.mjs';
import { closeOverlay, embedUrl, mountPanel, overlayOpen, toggleOverlay } from '../web/embedpanel.js';

const MODULE = 'http://127.0.0.1:8188/extensions/comfyui-moobox/launcher.js';
const URL_ROOT = 'http://127.0.0.1:8188/lm-ui/?embed=1';

let document, saved;
beforeEach(() => {
  saved = globalThis.document;
  document = createDocument();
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

test('the sidebar panel shows the app in one named frame', () => {
  const el = document.createElement('div');
  el.append(document.createElement('p'));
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
  const el = document.createElement('div');
  const first = mountPanel(el, URL_ROOT);
  const [frame] = frames(el);
  const second = mountPanel(el, URL_ROOT);
  assert.equal(second, first);
  assert.deepEqual(frames(el), [frame]);
});

test('closing the panel removes the frame; closing twice and reopening are safe', () => {
  const el = document.createElement('div');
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
  const el = document.createElement('div');
  const stale = mountPanel(el, URL_ROOT);
  el.replaceChildren();
  mountPanel(el, URL_ROOT);
  const [frame] = frames(el);
  stale();
  assert.deepEqual(frames(el), [frame]);
});

test('two containers each get their own frame', () => {
  const [a, b] = [document.createElement('div'), document.createElement('div')];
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
  const opener = document.createElement('button');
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
  const opener = document.createElement('button');
  document.body.append(opener);
  opener.focus();
  toggleOverlay(URL_ROOT);
  const [close] = find(document.body, (item) => item.tagName === 'button' && item !== opener);
  opener.remove();
  closeOverlay();
  assert.equal(document.activeElement, close);
});

test('the panel and the overlay start no timer and no document or window listener', async () => {
  const source = await readFile(new URL('../web/embedpanel.js', import.meta.url), 'utf8');
  assert.doesNotMatch(source, /setInterval|setTimeout|document\.addEventListener|window\.addEventListener/);
});
