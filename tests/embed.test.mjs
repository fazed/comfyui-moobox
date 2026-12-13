import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { afterEach, beforeEach, test } from 'node:test';
import { attached, createDocument, Element, find, frames } from './dom_support.mjs';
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
  // Opening without keep drops a frame that a test left parked or on show.
  mountPanel(document.createElement('div'), URL_ROOT, false)();
  globalThis.document = saved;
});

const parks = () => find(document.body, (item) => item.className === 'mb-embed-park');
// A container that is part of the page, as ComfyUI's sidebar panel is.
function container() {
  const el = document.createElement('div');
  document.body.append(el);
  return el;
}
// A browser that cannot move a frame without reloading it.
function withoutMoveBefore(run) {
  const moveBefore = Element.prototype.moveBefore;
  delete Element.prototype.moveBefore;
  try {
    run();
  } finally {
    Element.prototype.moveBefore = moveBefore;
  }
}

test('the embedded app is lm-ui/ at the ComfyUI root with the embed flag, behind a proxy prefix too', () => {
  assert.equal(embedUrl(MODULE), URL_ROOT);
  assert.equal(embedUrl('https://example.test/comfy/extensions/comfyui-moobox/launcher.js'), 'https://example.test/comfy/lm-ui/?embed=1');
  assert.equal(embedUrl('http://[::1]:8188/extensions/another-folder-name/launcher.js'), 'http://[::1]:8188/lm-ui/?embed=1');
});

test('a fresh start is asked for in the address of the frame', () => {
  assert.equal(embedUrl(MODULE, false), URL_ROOT);
  assert.equal(embedUrl(MODULE, true), `${URL_ROOT}&fresh=1`);
});

test('the sidebar panel shows the app in one named frame', () => {
  const el = container();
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
  const el = container();
  const first = mountPanel(el, URL_ROOT);
  const [frame] = frames(el);
  const second = mountPanel(el, URL_ROOT);
  assert.equal(second, first);
  assert.deepEqual(frames(el), [frame]);
});

test('closing the panel removes the frame; closing twice and reopening are safe', () => {
  const el = container();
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
  const el = container();
  const stale = mountPanel(el, URL_ROOT);
  el.replaceChildren();
  mountPanel(el, URL_ROOT);
  const [frame] = frames(el);
  stale();
  assert.deepEqual(frames(el), [frame]);
});

test('a second container takes the panel over, with the frame, and the first cleanup leaves it alone', () => {
  const [a, b] = [container(), container()];
  const removeA = mountPanel(a, URL_ROOT);
  const [frame] = frames(a);
  mountPanel(b, URL_ROOT);
  removeA();
  assert.equal(frames(a).length, 0);
  assert.deepEqual(frames(b), [frame]);
});

test('keep: a closed panel parks its frame off screen at the size it had, and the next panel shows the same frame', () => {
  const el = container();
  const remove = mountPanel(el, URL_ROOT, true);
  const [frame] = frames(el);
  frame.rect = { width: 420, height: 900 };
  remove();
  assert.equal(el.children.length, 0);
  const [park] = parks();
  assert.equal(park.parentNode, document.body);
  assert.equal(park.inert, true);
  assert.deepEqual(park.children, [frame]);
  assert.equal(frame.isConnected, true);
  assert.deepEqual([frame.style.width, frame.style.height], ['420px', '900px']);
  assert.equal(attached(document.body), 0);
  remove();
  assert.equal(parks().length, 1);
  mountPanel(el, URL_ROOT, true);
  assert.deepEqual(frames(document.body), [frame]);
  assert.deepEqual(frames(el), [frame]);
  assert.deepEqual([frame.style.width, frame.style.height], ['', '']);
  assert.equal(parks().length, 0);
});

test('keep: the overlay and the panel show the same frame, one after the other', () => {
  toggleOverlay(URL_ROOT, true);
  const [frame] = frames(document.body);
  closeOverlay();
  assert.deepEqual(parks()[0].children, [frame]);
  assert.equal(document.body.children.length, 1);
  const el = container();
  const remove = mountPanel(el, URL_ROOT, true);
  assert.deepEqual(frames(el), [frame]);
  remove();
  toggleOverlay(URL_ROOT, true);
  const [dialog] = find(document.body, (item) => item.attributes.role === 'dialog');
  assert.deepEqual(frames(dialog), [frame]);
  assert.deepEqual(frames(document.body), [frame]);
  assert.equal(parks().length, 0);
});

test('an overlay over an open panel borrows its frame and gives it back, with and without keep', () => {
  for (const keep of [true, false]) {
    const el = container();
    const remove = mountPanel(el, URL_ROOT, keep);
    const [frame] = frames(el);
    toggleOverlay(URL_ROOT, keep);
    const [dialog] = find(document.body, (item) => item.attributes.role === 'dialog');
    assert.deepEqual(frames(dialog), [frame]);
    assert.equal(frames(el).length, 0);
    closeOverlay();
    assert.deepEqual(frames(el), [frame]);
    assert.equal(parks().length, 0);
    remove();
    assert.equal(frames(el).length, 0);
    assert.equal(parks().length, keep ? 1 : 0);
    el.remove();
  }
});

test('a panel that closes behind the overlay leaves the frame with the overlay', () => {
  const el = container();
  const remove = mountPanel(el, URL_ROOT, true);
  const [frame] = frames(el);
  toggleOverlay(URL_ROOT, true);
  remove();
  assert.equal(overlayOpen(), true);
  assert.equal(frame.isConnected, true);
  assert.equal(parks().length, 0);
  closeOverlay();
  assert.deepEqual(parks()[0].children, [frame]);
});

test('a panel that opens behind the overlay gets the frame when the overlay closes', () => {
  toggleOverlay(URL_ROOT, true);
  const [frame] = frames(document.body);
  const el = container();
  mountPanel(el, URL_ROOT, true);
  assert.equal(frames(el).length, 0);
  closeOverlay();
  assert.deepEqual(frames(el), [frame]);
});

test('a parked frame is dropped when the next opening does not keep', () => {
  toggleOverlay(URL_ROOT, true);
  const [parked] = frames(document.body);
  closeOverlay();
  toggleOverlay(`${URL_ROOT}&fresh=1`, false);
  const [frame] = frames(document.body);
  assert.notEqual(frame, parked);
  assert.equal(frame.src, `${URL_ROOT}&fresh=1`);
  assert.equal(parked.isConnected, false);
  assert.equal(parks().length, 0);
  closeOverlay();
  assert.equal(document.body.children.length, 0);
});

test('a container that is not in the page yet gets its frame, the parked one too, right after ComfyUI put it there', async () => {
  toggleOverlay(URL_ROOT, true);
  const [frame] = frames(document.body);
  closeOverlay();
  const el = document.createElement('div');
  mountPanel(el, URL_ROOT, true);
  assert.equal(frames(el).length, 0);
  document.body.append(el);
  await Promise.resolve();
  assert.deepEqual(frames(el), [frame]);
  assert.equal(parks().length, 0);
});

test('a container that closes, or stays out of the page, before its frame came does not get the parked one', async () => {
  toggleOverlay(URL_ROOT, true);
  const [frame] = frames(document.body);
  closeOverlay();
  const el = document.createElement('div');
  mountPanel(el, URL_ROOT, true)();
  await Promise.resolve();
  assert.equal(el.children.length, 0);
  assert.deepEqual(parks()[0].children, [frame]);
  mountPanel(el, URL_ROOT, true);
  await Promise.resolve();
  assert.notEqual(frames(el)[0], frame);
  assert.equal(frames(el).length, 1);
  assert.equal(frame.isConnected, false);
});

test('keep: a frame whose panel already left the page is dropped, not parked', () => {
  const el = container();
  const remove = mountPanel(el, URL_ROOT, true);
  const [frame] = frames(el);
  el.remove();
  remove();
  assert.equal(parks().length, 0);
  assert.equal(frame.parentNode, null);
  const next = container();
  mountPanel(next, URL_ROOT, true);
  assert.notEqual(frames(next)[0], frame);
});

test('without moveBefore nothing is parked: every opening makes a new frame and the panel behind an overlay gets one back', () => {
  withoutMoveBefore(() => {
    const el = container();
    const remove = mountPanel(el, URL_ROOT, true);
    const [first] = frames(el);
    toggleOverlay(URL_ROOT, true);
    assert.equal(first.isConnected, false);
    assert.equal(frames(document.body).length, 1);
    closeOverlay();
    const [second] = frames(el);
    assert.notEqual(second, first);
    assert.deepEqual(frames(document.body), [second]);
    remove();
    assert.equal(second.isConnected, false);
    assert.equal(parks().length, 0);
    mountPanel(el, URL_ROOT, true);
    assert.notEqual(frames(el)[0], second);
  });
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
  toggleOverlay(URL_ROOT, false, () => closed++);
  const backdrop = document.body.children[1];
  const [frame] = frames(backdrop);
  assert.ok(attached(backdrop) > 0);
  assert.equal(toggleOverlay(URL_ROOT, false, () => assert.fail('a closing toggle opens nothing')), false);
  assert.equal(overlayOpen(), false);
  assert.deepEqual(document.body.children, [opener]);
  assert.equal(attached(backdrop), 0);
  assert.equal(frame.isConnected, false);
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
  toggleOverlay(URL_ROOT, false, () => closed++);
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
