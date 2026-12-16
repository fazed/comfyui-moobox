import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CHECKPOINT_ENTRY, comboName, comboOptions, completeNames, entryLabel, folderView, matchNames, modelEntry, modelRows, partsLabel, recentRows, rememberModel, searchRows } from '../web/loaderstate.js';

const names = ['flat.safetensors', 'Family\\one\\Alpha.safetensors', 'Family\\one\\Beta.safetensors', 'Family\\two\\Gamma.safetensors', 'SDXL/Pony.ckpt'];

test('combo options come from V3 and legacy node definitions', () => {
  assert.deepEqual(comboOptions({ input: { required: { unet_name: ['COMBO', { options: ['a', 'b'] }] } } }, 'unet_name'), ['a', 'b']);
  assert.deepEqual(comboOptions({ input: { required: { ckpt_name: [['c'], {}] } } }, 'ckpt_name'), ['c']);
  assert.deepEqual(comboOptions({ input: { optional: { sampling: ['COMBO', { options: ['flow'] }] } } }, 'sampling'), ['flow']);
  assert.equal(comboOptions({ input: { required: { shift: ['FLOAT', {}] } } }, 'shift'), undefined);
  assert.equal(comboOptions(undefined, 'ckpt_name'), undefined);
});

test('the dropdown search needs every word and ignores the slash kind', () => {
  assert.deepEqual(matchNames(names, 'one'), ['Family\\one\\Alpha.safetensors', 'Family\\one\\Beta.safetensors']);
  assert.deepEqual(matchNames(names, 'family/two gamma'), ['Family\\two\\Gamma.safetensors']);
  assert.deepEqual(matchNames(names, 'PONY'), ['SDXL/Pony.ckpt']);
  assert.deepEqual(matchNames(names, '  '), names);
  assert.deepEqual(matchNames(names, 'missing'), []);
});

test('manager items map to the combo name or are left out', () => {
  assert.equal(comboName({ folder: 'Family/one', file_path: 'D:/models/diffusion_models/Family/one/Alpha.safetensors' }, names), 'Family\\one\\Alpha.safetensors');
  assert.equal(comboName({ folder: '', file_path: 'D:/m/flat.safetensors' }, names), 'flat.safetensors');
  assert.equal(comboName({ folder: 'sdxl', file_path: 'D:\\m\\SDXL\\pony.ckpt' }, names), 'SDXL/Pony.ckpt');
  assert.equal(comboName({ folder: '', file_path: 'D:/m/model.gguf' }, names), undefined);
  const rows = modelRows([
    { folder: 'Family/one', file_path: 'D:/m/Family/one/Beta.safetensors', model_name: 'Beta', preview_url: '/api/lm/previews?path=x', preview_nsfw_level: 4, base_model: 'Family' },
    { folder: '', file_path: 'D:/m/flat.safetensors' },
    { folder: '', file_path: 'D:/m/model.gguf', model_name: 'Not loadable' },
    null,
  ], names);
  assert.deepEqual(rows, [
    { type: 'model', path: 'Family\\one\\Beta.safetensors', title: 'Beta', folder: 'Family/one', preview: '/api/lm/previews?path=x', level: 4, baseModel: 'Family', filePath: 'D:/m/Family/one/Beta.safetensors' },
    { type: 'model', path: 'flat.safetensors', title: 'flat', folder: '', preview: '', level: undefined, baseModel: '', filePath: 'D:/m/flat.safetensors' },
  ]);
});

const row = (folder, title) => ({ type: 'model', path: `${folder}/${title}`, title, folder });

test('folder view lists subfolders with counts, then the models of the folder', () => {
  const rows = [row('Family/one', 'Alpha'), row('Family/one', 'Beta'), row('Family/two', 'Gamma'), row('', 'flat'), row('SDXL', 'Pony')];
  assert.deepEqual(folderView(rows, '').map((item) => [item.type, item.name ?? item.title, item.count]), [['folder', 'Family', 3], ['folder', 'SDXL', 1], ['model', 'flat', undefined]]);
  assert.deepEqual(folderView(rows, 'Family').map((item) => [item.name, item.path, item.count]), [['one', 'Family/one', 2], ['two', 'Family/two', 1]]);
  assert.deepEqual(folderView(rows, 'Family/one').map((item) => item.title), ['Alpha', 'Beta']);
  assert.deepEqual(folderView(rows, 'Fam'), []);
  assert.deepEqual(folderView(rows, 'gone'), []);
});

test('search and recent picks', () => {
  const rows = [row('Family/one', 'Alpha'), row('SDXL', 'Pony')];
  assert.deepEqual(searchRows(rows, 'sdxl pon').map((item) => item.title), ['Pony']);
  let recent = rememberModel([], rows[0]);
  recent = rememberModel(recent, rows[1]);
  recent = rememberModel(recent, rows[0]);
  assert.deepEqual(recent.map((item) => item.title), ['Alpha', 'Pony']);
  assert.equal(rememberModel(recent, row('x', 'y'), 2).length, 2);
  assert.deepEqual(recentRows([...recent, row('deleted', 'Gone')], [{ ...rows[1], title: 'Renamed' }]).map((item) => item.title), ['Renamed']);
});

test('Load Combined values point to a diffusion model or, after the prefix, a checkpoint', () => {
  assert.equal(CHECKPOINT_ENTRY, 'checkpoints:');
  assert.deepEqual(modelEntry('Anima\\a.safetensors', 'diffusion_models'), { folder: 'diffusion_models', name: 'Anima\\a.safetensors' });
  assert.deepEqual(modelEntry('checkpoints:Anima\\a.safetensors', 'diffusion_models'), { folder: 'checkpoints', name: 'Anima\\a.safetensors' });
  assert.deepEqual(modelEntry('checkpoints:x.safetensors', 'checkpoints'), { folder: 'checkpoints', name: 'checkpoints:x.safetensors' });
  assert.deepEqual(entryLabel('checkpoints:Anima\\a.safetensors', 'diffusion_models'), { folder: 'checkpoints', name: 'Anima\\a.safetensors', title: 'a', where: 'checkpoints / Anima' });
  assert.deepEqual(entryLabel('checkpoints:flat.safetensors', 'diffusion_models').where, 'checkpoints');
  assert.deepEqual(entryLabel('Family/one/Alpha.safetensors', 'diffusion_models'), { folder: 'diffusion_models', name: 'Family/one/Alpha.safetensors', title: 'Alpha', where: 'Family / one' });
  assert.equal(entryLabel('flat.safetensors', 'checkpoints').where, 'checkpoints');
});

test('checkpoint badges and the complete-only filter follow the parts read from the header', () => {
  assert.equal(partsLabel(undefined), undefined);
  assert.equal(partsLabel({ text_encoder: true, vae: true }), undefined);
  assert.equal(partsLabel({ text_encoder: false, vae: false }).text, 'Model only');
  assert.match(partsLabel({ text_encoder: false, vae: true }).hint, /no text encoder: load one with Load CLIP/);
  assert.equal(partsLabel({ text_encoder: false, vae: true }).text, 'No text encoder');
  assert.equal(partsLabel({ text_encoder: true, vae: false }).text, 'No VAE');
  const parts = { 'full.safetensors': { text_encoder: true, vae: true }, 'model.safetensors': { text_encoder: false, vae: false }, 'novae.safetensors': { text_encoder: true, vae: false } };
  const all = ['full.safetensors', 'model.safetensors', 'novae.safetensors', 'old.ckpt'];
  assert.deepEqual(completeNames(all, parts, ''), ['full.safetensors', 'old.ckpt']);
  assert.deepEqual(completeNames(all, parts, 'model.safetensors'), ['full.safetensors', 'model.safetensors', 'old.ckpt']);
  assert.deepEqual(completeNames(all, {}, ''), all);
});
