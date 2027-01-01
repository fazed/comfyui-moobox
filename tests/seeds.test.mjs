import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as icons from '../web/icons.js';
import * as seedstate from '../web/seedstate.js';

const { afterRun, readSeeds, savedNode, stepSeed, validSeed } = seedstate;

// Loads seeds.js with a fake api whose queuePrompt succeeds or fails, and one Seeds node with id 3.
async function queueHarness(queue) {
  let value = JSON.stringify([{ seed: -1, last: null }, { seed: 10, mode: 'increment', last: null }]);
  const widget = { name: 'seeds', get value() { return value; }, set value(next) { value = next; } };
  const api = { queuePrompt: queue };
  const app = { registerExtension() {}, rootGraph: { getNodeById: (id) => (id === 3 ? { widgets: [widget] } : undefined) } };
  const url = new URL('../web/seeds.js', import.meta.url);
  const context = vm.createContext({ document: {}, JSON, Number, Math });
  const module = new vm.SourceTextModule(await readFile(url, 'utf8'), { context, initializeImportMeta: (meta) => { meta.url = url.href; } });
  const mocks = { '../../scripts/app.js': { app }, '../../scripts/api.js': { api }, './icons.js': icons, './seedstate.js': seedstate, './styles.js': {} };
  await module.link((specifier) => new vm.SyntheticModule(Object.keys(mocks[specifier]), function () {
    for (const [name, item] of Object.entries(mocks[specifier])) this.setExport(name, item);
  }, { context }));
  await module.evaluate();
  const prompt = () => ({ output: { 3: { class_type: 'MooBoxSeeds', inputs: { seeds: '[-1,10]' } } }, workflow: { nodes: [{ id: 3, widgets_values: ['old'] }] } });
  return { api, widget, prompt };
}

test('seeds advance only after the prompt was accepted', async () => {
  const failing = await queueHarness(async () => { throw new Error('400 invalid prompt'); });
  const before = failing.widget.value;
  const rejected = failing.prompt();
  await assert.rejects(failing.api.queuePrompt(0, rejected));
  assert.equal(failing.widget.value, before);

  let sent;
  const ok = await queueHarness(async (index, prompt) => { sent = prompt; return { prompt_id: 'x' }; });
  const accepted = ok.prompt();
  await ok.api.queuePrompt(0, accepted);
  const used = JSON.parse(sent.output[3].inputs.seeds);
  assert.ok(used[0] >= 0);
  assert.equal(used[1], 10);
  assert.deepEqual(JSON.parse(accepted.workflow.nodes[0].widgets_values[0]).map((entry) => entry.seed), used);
  const after = JSON.parse(ok.widget.value);
  assert.deepEqual(after.map((entry) => entry.seed), [-1, 11]);
  assert.deepEqual(after.map((entry) => entry.last), used);
});

class Element extends EventTarget {
  children = [];
  dataset = {};
  style = {};
  attributes = {};
  classList = { add() {} };
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  remove() {}
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getBoundingClientRect() { return { right: 0, bottom: 0 }; }
}
const all = (el) => [el, ...el.children.filter((child) => child instanceof Element).flatMap(all)];

// Two seeds rows drawn by the widget; `steps` holds the value ComfyUI's undo sees at the end of each step.
async function rowsHarness() {
  const steps = [];
  let open = 0;
  let extension;
  const app = {
    registerExtension: (value) => { extension = value; },
    canvas: { emitBeforeChange() { open++; }, emitAfterChange() { if (--open === 0) steps.push(JSON.parse(widget.value)); } },
  };
  const document = { body: new Element(), createElement: () => new Element(), addEventListener() {}, removeEventListener() {} };
  const url = new URL('../web/seeds.js', import.meta.url);
  const context = vm.createContext({ document, window: { innerWidth: 1200, innerHeight: 800 }, JSON, Number, Math });
  const module = new vm.SourceTextModule(await readFile(url, 'utf8'), { context, initializeImportMeta: (meta) => { meta.url = url.href; } });
  const mocks = { '../../scripts/app.js': { app }, '../../scripts/api.js': { api: { queuePrompt: async () => ({}) } }, './icons.js': { glyph: () => new Element() }, './seedstate.js': seedstate, './styles.js': {} };
  await module.link((specifier) => new vm.SyntheticModule(Object.keys(mocks[specifier]), function () {
    for (const [name, item] of Object.entries(mocks[specifier])) this.setExport(name, item);
  }, { context }));
  await module.evaluate();
  const node = {
    outputs: [{}], size: [320, 100], setSize() {}, computeSize: () => [320, 100],
    addOutput(name) { this.outputs.push({ name }); }, removeOutput() { this.outputs.pop(); },
    addDOMWidget(name, type, element, options) {
      const item = { name, element, options };
      return Object.defineProperty(item, 'value', { get: options.getValue, set: options.setValue });
    },
  };
  const { widget } = extension.getCustomWidgets().MOOBOX_SEEDS(node, 'seeds');
  widget.value = JSON.stringify([{ seed: 5, last: 3 }, { seed: 10, last: 8 }]);
  const click = (title) => all(widget.element).find((el) => el.title?.startsWith(title)).dispatchEvent(new Event('click'));
  return { node, widget, steps, click, document, input: () => all(widget.element).find((el) => el.type === 'text') };
}

test('every action on the seeds is one undo step, also for all rows at once; loading is none', async () => {
  const { steps, click, document, input } = await rowsHarness();
  const seeds = () => steps.at(-1).map((entry) => entry.seed);
  assert.equal(steps.length, 0, 'a loaded value is no step');
  click('Use last used seeds');
  assert.deepEqual([steps.length, seeds()], [1, [3, 8]]);
  click('Random each time: set every seed');
  assert.deepEqual([steps.length, seeds()], [2, [-1, -1]]);
  click('Increase seed by 1');
  assert.deepEqual([steps.length, seeds()], [3, [0, -1]]);
  input().value = '42';
  assert.equal(steps.length, 3, 'typing is no step');
  input().dispatchEvent(new Event('change'));
  assert.deepEqual([steps.length, seeds()], [4, [42, -1]]);
  input().value = 'text';
  input().dispatchEvent(new Event('change'));
  assert.equal(steps.length, 4, 'a refused value is no step');
  click('Fixed');
  all(document.body).find((el) => el.title === 'Adds 1 after each run').dispatchEvent(new Event('click'));
  assert.deepEqual([steps.length, steps.at(-1)[0].mode], [5, 'increment']);
  click('Add a seed');
  assert.deepEqual([steps.length, seeds().length], [6, 3]);
  click('Remove seed 1');
  assert.deepEqual([steps.length, seeds()], [7, [-1, -1]]);
});

test('a workflow in API format shows its seeds, sends them again and keeps the links to seed_2 and up', async () => {
  const { node, widget, input } = await rowsHarness();
  // A new node holds one seed; ComfyUI tries a link again after all values are set when its output is not there yet.
  widget.value = '[-1]';
  assert.deepEqual([input().value, widget.serializeValue(), node.outputs.length], [-1, '[-1]', 1]);
  const connect = () => Boolean(node.outputs[2]);
  assert.equal(connect(), false);
  widget.value = '[-1,42,7]';
  assert.equal(connect(), true);
  assert.deepEqual(node.outputs.slice(1).map((output) => output.name), ['seed_2', 'seed_3']);
  assert.equal(widget.serializeValue(), '[-1,42,7]');
  assert.deepEqual(JSON.parse(widget.value), [{ seed: -1, last: null }, { seed: 42, last: null }, { seed: 7, last: null }]);
});

test('saved rows stay as they are, and what is no seed becomes a random one in its own place', () => {
  const saved = [{ seed: 5, last: 3, mode: 'increment' }, { seed: -1, last: null }];
  assert.deepEqual(readSeeds(JSON.stringify(saved)), saved);
  assert.deepEqual(readSeeds('[null, "7", -5, 1.5, {}, [], 9]').map((entry) => entry.seed), [-1, -1, -1, -1, -1, -1, 9]);
  assert.deepEqual(readSeeds([{ seed: 4, last: 'x', mode: 'sideways' }]), [{ seed: 4, last: null, mode: 'fixed' }]);
  for (const junk of ['', 'no json', 'null', '{}', '[]', undefined, 5]) assert.deepEqual(readSeeds(junk), [{ seed: -1, last: null }]);
  assert.equal(readSeeds(JSON.stringify(Array(20).fill(1))).length, 16);
  assert.ok(readSeeds('[18000000000000000000]')[0].seed > 2 ** 53, 'a big seed of another program is not replaced');
});

test('after a run a seed follows its mode, and -1 stays random', () => {
  assert.equal(afterRun({ seed: -1, mode: 'increment' }, 41), -1);
  assert.equal(afterRun({ seed: 5, mode: 'increment' }, 5), 6);
  assert.equal(afterRun({ seed: 0, mode: 'decrement' }, 0), 0);
  assert.equal(afterRun({ seed: 7, mode: 'fixed' }, 7), 7);
  assert.equal(afterRun({ seed: 7 }, 7), 7);
  const next = afterRun({ seed: 7, mode: 'randomize' }, 7);
  assert.ok(Number.isSafeInteger(next) && next >= 0);
});

test('the stepper moves a seed by one, never below 0, and keeps -1 random on minus', () => {
  assert.equal(stepSeed(41, 1), 42);
  assert.equal(stepSeed(41, -1), 40);
  assert.equal(stepSeed(1, -1), 0);
  assert.equal(stepSeed(0, -1), 0);
  assert.equal(stepSeed(-1, -1), -1);
  assert.equal(stepSeed(-1, 1), 0);
  assert.equal(stepSeed(Number.MAX_SAFE_INTEGER, 1), Number.MAX_SAFE_INTEGER);
});

test('only -1 and non-negative integers are seeds', () => {
  assert.equal(validSeed(-1), true);
  assert.equal(validSeed(0), true);
  assert.equal(validSeed(-2), false);
  assert.equal(validSeed(1.5), false);
  assert.equal(validSeed(2 ** 60), false);
});

test('finds root and subgraph nodes of a prompt id in the saved workflow', () => {
  const workflow = {
    nodes: [{ id: 3, type: 'MooBoxSeeds' }, { id: 12, type: 'sub-a' }],
    definitions: { subgraphs: [
      { id: 'sub-a', nodes: [{ id: 34, type: 'MooBoxSeeds' }, { id: 8, type: 'sub-b' }] },
      { id: 'sub-b', nodes: [{ id: 2, type: 'MooBoxSeeds' }] },
    ] },
  };
  assert.equal(savedNode(workflow, '3'), workflow.nodes[0]);
  assert.equal(savedNode(workflow, '12:34'), workflow.definitions.subgraphs[0].nodes[0]);
  assert.equal(savedNode(workflow, '12:8:2'), workflow.definitions.subgraphs[1].nodes[0]);
  assert.equal(savedNode(workflow, '12:99'), undefined);
  assert.equal(savedNode(undefined, '3'), undefined);
});
