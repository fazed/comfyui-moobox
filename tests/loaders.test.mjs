import assert from 'node:assert/strict';
import { test } from 'node:test';
import { comboName, comboOptions, folderView, matchNames, modelRows, recentRows, rememberModel, searchRows } from '../web/loaderstate.js';

const names = ['flat.safetensors', 'Anima\\anime\\Pearly.safetensors', 'Anima\\anime\\Hooch.safetensors', 'Anima\\3d\\Berry.safetensors', 'SDXL/Pony.ckpt'];

test('combo options come from V3 and legacy node definitions', () => {
  assert.deepEqual(comboOptions({ input: { required: { unet_name: ['COMBO', { options: ['a', 'b'] }] } } }, 'unet_name'), ['a', 'b']);
  assert.deepEqual(comboOptions({ input: { required: { ckpt_name: [['c'], {}] } } }, 'ckpt_name'), ['c']);
  assert.deepEqual(comboOptions({ input: { optional: { sampling: ['COMBO', { options: ['flow'] }] } } }, 'sampling'), ['flow']);
  assert.equal(comboOptions({ input: { required: { shift: ['FLOAT', {}] } } }, 'shift'), undefined);
  assert.equal(comboOptions(undefined, 'ckpt_name'), undefined);
});

test('the dropdown search needs every word and ignores the slash kind', () => {
  assert.deepEqual(matchNames(names, 'anime'), ['Anima\\anime\\Pearly.safetensors', 'Anima\\anime\\Hooch.safetensors']);
  assert.deepEqual(matchNames(names, 'anima/3d berry'), ['Anima\\3d\\Berry.safetensors']);
  assert.deepEqual(matchNames(names, 'PONY'), ['SDXL/Pony.ckpt']);
  assert.deepEqual(matchNames(names, '  '), names);
  assert.deepEqual(matchNames(names, 'missing'), []);
});

test('manager items map to the combo name or are left out', () => {
  assert.equal(comboName({ folder: 'Anima/anime', file_path: 'D:/models/diffusion_models/Anima/anime/Pearly.safetensors' }, names), 'Anima\\anime\\Pearly.safetensors');
  assert.equal(comboName({ folder: '', file_path: 'D:/m/flat.safetensors' }, names), 'flat.safetensors');
  assert.equal(comboName({ folder: 'sdxl', file_path: 'D:\\m\\SDXL\\pony.ckpt' }, names), 'SDXL/Pony.ckpt');
  assert.equal(comboName({ folder: '', file_path: 'D:/m/model.gguf' }, names), undefined);
  const rows = modelRows([
    { folder: 'Anima/anime', file_path: 'D:/m/Anima/anime/Hooch.safetensors', model_name: 'Hooch Anima', preview_url: '/api/lm/previews?path=x', preview_nsfw_level: 4, base_model: 'Anima' },
    { folder: '', file_path: 'D:/m/flat.safetensors' },
    { folder: '', file_path: 'D:/m/model.gguf', model_name: 'Not loadable' },
    null,
  ], names);
  assert.deepEqual(rows, [
    { type: 'model', path: 'Anima\\anime\\Hooch.safetensors', title: 'Hooch Anima', folder: 'Anima/anime', preview: '/api/lm/previews?path=x', level: 4, baseModel: 'Anima', filePath: 'D:/m/Anima/anime/Hooch.safetensors' },
    { type: 'model', path: 'flat.safetensors', title: 'flat', folder: '', preview: '', level: undefined, baseModel: '', filePath: 'D:/m/flat.safetensors' },
  ]);
});

const row = (folder, title) => ({ type: 'model', path: `${folder}/${title}`, title, folder });

test('folder view lists subfolders with counts, then the models of the folder', () => {
  const rows = [row('Anima/anime', 'Pearly'), row('Anima/anime', 'Hooch'), row('Anima/3d', 'Berry'), row('', 'flat'), row('SDXL', 'Pony')];
  assert.deepEqual(folderView(rows, '').map((item) => [item.type, item.name ?? item.title, item.count]), [['folder', 'Anima', 3], ['folder', 'SDXL', 1], ['model', 'flat', undefined]]);
  assert.deepEqual(folderView(rows, 'Anima').map((item) => [item.name, item.path, item.count]), [['3d', 'Anima/3d', 1], ['anime', 'Anima/anime', 2]]);
  assert.deepEqual(folderView(rows, 'Anima/anime').map((item) => item.title), ['Pearly', 'Hooch']);
  assert.deepEqual(folderView(rows, 'Ani'), []);
  assert.deepEqual(folderView(rows, 'gone'), []);
});

test('search and recent picks', () => {
  const rows = [row('Anima/anime', 'Pearly'), row('SDXL', 'Pony')];
  assert.deepEqual(searchRows(rows, 'sdxl pon').map((item) => item.title), ['Pony']);
  let recent = rememberModel([], rows[0]);
  recent = rememberModel(recent, rows[1]);
  recent = rememberModel(recent, rows[0]);
  assert.deepEqual(recent.map((item) => item.title), ['Pearly', 'Pony']);
  assert.equal(rememberModel(recent, row('x', 'y'), 2).length, 2);
  assert.deepEqual(recentRows([...recent, row('deleted', 'Gone')], [{ ...rows[1], title: 'Renamed' }]).map((item) => item.title), ['Renamed']);
});
