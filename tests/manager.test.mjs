import assert from 'node:assert/strict';
import { readdir, readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import { managerMatches } from '../web/manager.js';
import * as modernui from '../web/modernui.js';

const ROOT = 'http://127.0.0.1:8188/';

test('manager navigation matches exact filenames and folder boundaries', () => {
  const models = [
    { file_name: 'alpha', folder: 'art', file_path: 'C:/models/art/alpha.safetensors' },
    { file_name: 'alpha', folder: 'fanart', file_path: 'C:/models/fanart/alpha.safetensors' },
    { file_name: 'alphabet', folder: 'art' },
  ];
  assert.deepEqual(managerMatches(models, 'art\\alpha.safetensors'), [models[0]]);
  assert.deepEqual(managerMatches(models, 'alpha'), [models[0], models[1]]);
  assert.deepEqual(managerMatches(models, 'missing'), []);
  assert.deepEqual(managerMatches(models, 'Windows\\alpha.safetensors'), [models[0], models[1]], 'a folder of another system');
  assert.deepEqual(managerMatches(models, 'Windows\\alphabet'), [models[2]]);
});

// Runs openManagerPage() of web/manager.js as open-manager.html does, with a fake page and fetch.
async function openPage(search, fetch) {
  const replaced = [];
  const elements = Object.fromEntries(['status', 'choices', 'library'].map((id) => [id, { id, textContent: '', href: '', children: [], listeners: {}, append(...items) { this.children.push(...items); }, addEventListener(type, listener) { this.listeners[type] = listener; } }]));
  const document = {
    getElementById: (id) => elements[id],
    createElement: () => ({ listeners: {}, addEventListener(type, listener) { this.listeners[type] = listener; } }),
  };
  const window = { location: { search, replace: (url) => replaced.push(url) } };
  const context = vm.createContext({ window, document, fetch, URL, URLSearchParams });
  const source = await readFile(new URL('../web/manager.js', import.meta.url), 'utf8');
  const module = new vm.SourceTextModule(source, { context, initializeImportMeta: (meta) => { meta.url = `${ROOT}extensions/comfyui-moobox/manager.js`; } });
  await module.link(() => new vm.SyntheticModule(Object.keys(modernui), function () {
    for (const [name, value] of Object.entries(modernui)) this.setExport(name, value);
  }, { context }));
  await module.evaluate();
  await module.namespace.openManagerPage();
  return { replaced, elements };
}

const listing = (items) => async (url) => {
  assert.match(String(url), /^http:\/\/127\.0\.0\.1:8188\/api\/lm\/loras\/list\?/);
  return { ok: true, json: async () => ({ items, total_pages: 1 }) };
};

test('without a name the page goes to the library of the web app', async () => {
  const { replaced } = await openPage('', async () => assert.fail('no request'));
  assert.deepEqual(replaced, [`${ROOT}lm-ui/loras`]);
});

test('one match goes to the web app with the file path; no hash is needed', async () => {
  const { replaced, elements } = await openPage('?name=art%5Calpha.safetensors', listing([{ file_name: 'alpha', folder: 'art', file_path: 'C:\\models\\art\\alpha.safetensors' }]));
  assert.deepEqual(replaced, [`${ROOT}lm-ui/loras?open=C%3A%2Fmodels%2Fart%2Falpha.safetensors`]);
  assert.equal(elements.library.href, `${ROOT}lm-ui/loras`);
});

test('in the frame of the overlay or sidebar panel every address keeps embed=1 and the library link replaces the page', async () => {
  const { replaced, elements } = await openPage('?name=alpha&embed=1', listing([{ file_name: 'alpha', folder: 'art', file_path: 'C:/m/art/alpha.safetensors' }]));
  assert.deepEqual(replaced, [`${ROOT}lm-ui/loras?open=C%3A%2Fm%2Fart%2Falpha.safetensors&embed=1`]);
  assert.equal(elements.library.href, `${ROOT}lm-ui/loras?embed=1`);
  let prevented = false;
  elements.library.listeners.click({ preventDefault: () => { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(replaced.at(-1), `${ROOT}lm-ui/loras?embed=1`);
  assert.deepEqual((await openPage('?embed=1', async () => assert.fail('no request'))).replaced, [`${ROOT}lm-ui/loras?embed=1`]);
  // Outside a frame the library link is a plain link.
  const plain = await openPage('?name=alpha', listing([{ file_name: 'alpha', folder: 'art', file_path: 'C:/m/art/alpha.safetensors' }]));
  assert.deepEqual(plain.elements.library.listeners, {});
});

test('several matches offer a choice, none says the LoRA is not indexed', async () => {
  const two = [{ file_name: 'alpha', folder: 'art', file_path: 'C:/m/art/alpha.safetensors' }, { file_name: 'alpha', folder: 'fanart', file_path: 'C:/m/fanart/alpha.safetensors' }];
  const several = await openPage('?name=alpha', listing(two));
  assert.deepEqual(several.elements.choices.children.map((choice) => choice.textContent), ['C:/m/art/alpha.safetensors', 'C:/m/fanart/alpha.safetensors']);
  several.elements.choices.children[1].listeners.click();
  assert.deepEqual(several.replaced, [`${ROOT}lm-ui/loras?open=C%3A%2Fm%2Ffanart%2Falpha.safetensors`]);
  const none = await openPage('?name=beta', listing(two));
  assert.match(none.elements.status.textContent, /not indexed/);
  assert.deepEqual(none.replaced, []);
});

for (const [label, fetch] of [
  ['a failed answer', async () => ({ ok: false, status: 404 })],
  ['a network error', async () => { throw new TypeError('Failed to fetch'); }],
]) {
  test(`${label} of the list says the manager is not running`, async () => {
    const { elements, replaced } = await openPage('?name=alpha', fetch);
    assert.equal(elements.status.textContent, 'MooBox LM is not running. Start ComfyUI without MOOBOX_MANAGER=0.');
    assert.deepEqual(replaced, []);
  });
}

test('the manager page loads moobox.css', async () => {
  const web = new URL('../web/', import.meta.url);
  const read = (path) => readFile(new URL(path, web), 'utf8');
  assert.match(await read('open-manager.html'), /href="\.\/moobox\.css"/);
  assert.match(await read('moobox.css'), /css\/manager\.css/);
  assert.doesNotMatch(await read('css/manager.css'), /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(|\b(white|black)\b(?!-)/i);
  assert.doesNotMatch(await read('styles.js'), /styles\.css/);
});

test('the pack has no kt-, mbj- or kc- classes, old sheets or colours outside tokens.css', async () => {
  const web = new URL('../web/', import.meta.url);
  const read = (path) => readFile(new URL(path, web), 'utf8');
  const files = (await readdir(web, { recursive: true })).map((name) => name.replaceAll('\\', '/'));
  for (const old of ['styles.css', 'jobs.css', 'compare.css']) assert.ok(!files.includes(old), old);
  assert.match(await read('moobox.css'), /css\/jobs\.css[\s\S]*css\/compare\.css/);
  for (const file of files.filter((name) => /\.(js|css|html)$/.test(name))) assert.doesNotMatch(await read(file), /\b(kt|mbj|kc)-/, file);
  for (const sheet of files.filter((name) => /^css\/.+\.css$/.test(name) && name !== 'css/tokens.css')) assert.doesNotMatch(await read(sheet), /#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(|\b(white|black)\b(?!-)/i, sheet);
});
