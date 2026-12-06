import assert from 'node:assert/strict';
import { test } from 'node:test';
import { managerAppUrl, managerFound, managerProbe, modernLoraPath, resetManagerProbe } from '../web/modernui.js';

const BASE = 'http://127.0.0.1:8188/proxy/';
const served = (status) => async () => ({ ok: status >= 200 && status < 300, status });

test('modern LoRA links use forward slashes and encode every special character', () => {
  const cases = [
    ['C:\\models\\loras\\art\\ink.safetensors', 'C%3A%2Fmodels%2Floras%2Fart%2Fink.safetensors'],
    ['D:/My Models/a&b #1?.safetensors', 'D%3A%2FMy%20Models%2Fa%26b%20%231%3F.safetensors'],
    ['/home/me/lora/ünïcødé 日本.safetensors', '%2Fhome%2Fme%2Flora%2F%C3%BCn%C3%AFc%C3%B8d%C3%A9%20%E6%97%A5%E6%9C%AC.safetensors'],
  ];
  for (const [path, encoded] of cases) {
    const url = new URL(modernLoraPath(path), BASE);
    assert.equal(url.href, `${BASE}lm-ui/loras?open=${encoded}`);
    assert.equal(url.searchParams.get('open'), path.replaceAll('\\', '/'));
    assert.equal(url.hash, '');
  }
  assert.equal(modernLoraPath(''), null);
  assert.equal(modernLoraPath(undefined), null);
});

test('the MooBox LM button opens lm-ui/ at the ComfyUI root, behind a proxy prefix too', () => {
  assert.equal(managerAppUrl('http://127.0.0.1:8188/extensions/comfyui-moobox/launcher.js'), 'http://127.0.0.1:8188/lm-ui/');
  assert.equal(managerAppUrl(`${BASE}extensions/comfyui-moobox/launcher.js`), `${BASE}lm-ui/`);
});

test('a 2xx health check means the manager is there; the probe runs once per page load', async () => {
  resetManagerProbe();
  const calls = [];
  const fetchApi = async (path, options) => { calls.push([path, options]); return { ok: true, status: 200 }; };
  const first = managerProbe(fetchApi);
  assert.equal(managerFound(), false);
  assert.equal(await first, true);
  assert.equal(managerFound(), true);
  assert.equal(await managerProbe(fetchApi), true);
  assert.deepEqual(calls, [['/lm/health-check', undefined]]);
});

for (const [label, fetchApi] of [
  ['404', served(404)],
  ['503', served(503)],
  ['a network error', async () => { throw new TypeError('Failed to fetch'); }],
  ['a synchronous throw', () => { throw new TypeError('no api'); }],
]) {
  test(`${label} counts as no manager`, async () => {
    resetManagerProbe();
    assert.equal(await managerProbe(fetchApi), false);
    assert.equal(managerFound(), false);
  });
}
