import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';
import vm from 'node:vm';
import * as bridgestate from '../web/bridgestate.js';
import * as modernui from '../web/modernui.js';

const fixture = JSON.parse(await readFile(new URL('./manager/fixtures/bridge/canvas_cases.json', import.meta.url), 'utf8'));
const D64 = 'd'.repeat(64);
const settle = async () => { for (let index = 0; index < 6; index++) await new Promise((resolve) => setTimeout(resolve, 0)); };
// Values made inside the bridge's realm compare by their JSON.
const plain = (value) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value)));
const ok = (data) => ({ ok: true, status: 200, json: async () => data });

function comboValues(comfyClass, name) {
  const inputs = { ...fixture.node_defs[comfyClass]?.input?.required, ...fixture.node_defs[comfyClass]?.input?.optional };
  const [type, options] = inputs[name] ?? [];
  return Array.isArray(type) ? type : type === 'COMBO' ? options.options : null;
}

function buildGraph(extra = {}) {
  const makeGraph = (spec, isRootGraph, subgraphs = {}) => {
    const graph = {
      id: spec.id, name: spec.name, isRootGraph, extra: isRootGraph ? extra : {}, revision: 0, changes: { before: 0, after: 0, dirty: 0 },
      getNodeById(id) { return this.nodes.find((node) => node.id === id) ?? null; },
      beforeChange() { this.changes.before++; },
      afterChange() { this.changes.after++; },
      setDirtyCanvas() { this.changes.dirty++; },
      serialize() {
        return { nodes: this.nodes.map((node) => ({ id: node.id, type: node.comfyClass, widgets_values: node.widgets.map((widget) => widget.value) })), links: [], groups: [], definitions: { subgraphs: [] }, extra: this.extra, revision: ++this.revision };
      },
    };
    graph.nodes = spec.nodes.map((item) => {
      const node = { id: item.id, comfyClass: item.comfyClass, title: item.title, mode: item.mode, properties: structuredClone(item.properties), inputs: structuredClone(item.inputs), graph };
      if (item.subgraph) node.subgraph = subgraphs[item.subgraph];
      node.widgets = item.widgets.map(({ name, value, values_fn }) => {
        const values = comboValues(item.comfyClass, name);
        return { name, value, calls: [], callback(argument) { this.calls.push(argument); }, options: values ? { values: values_fn ? () => values : values } : {} };
      });
      return node;
    });
    return graph;
  };
  const subgraphs = Object.fromEntries(Object.entries(fixture.graph.subgraphs).map(([id, spec]) => [id, makeGraph(spec, false)]));
  return makeGraph(fixture.graph, true, subgraphs);
}

function fakeTimers() {
  let now = 0, next = 0;
  const pending = new Map();
  return {
    pending,
    setTimeout: (fn, ms) => { pending.set(++next, { at: now + ms, fn }); return next; },
    clearTimeout: (id) => { pending.delete(id); },
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        await settle();
        const [id, due] = [...pending].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0] ?? [];
        if (!id) break;
        pending.delete(id);
        now = due.at;
        due.fn();
        await settle();
      }
      now = end;
      await settle();
    },
  };
}

function listenerHost() {
  const listeners = new Map();
  return {
    listeners,
    addEventListener(type, listener) { if (!listeners.has(type)) listeners.set(type, new Set()); listeners.get(type).add(listener); },
    removeEventListener(type, listener) { listeners.get(type)?.delete(listener); },
    count: () => [...listeners.values()].reduce((sum, set) => sum + set.size, 0),
    dispatch(type, detail) { for (const listener of [...(listeners.get(type) ?? [])]) listener({ type, detail }); },
  };
}

async function harness({ clientId = 'tab-a', available = true, respond } = {}) {
  let extension;
  const timers = fakeTimers();
  const window = listenerHost();
  const requests = [];
  const api = {
    ...listenerHost(),
    clientId,
    respond: respond ?? (() => ok({ success: true })),
    fetchApi(path, options = {}) {
      requests.push({ path, options, body: options.body === undefined ? undefined : JSON.parse(options.body) });
      return Promise.resolve().then(() => api.respond(path, options));
    },
  };
  const loads = [];
  const undo = [];
  const app = {
    canvas: { emitBeforeChange: () => undo.push('before'), emitAfterChange: () => undo.push(app.rootGraph.serialize().nodes) },
    rootGraph: buildGraph(),
    loadThrows: null,
    registerExtension: (value) => { extension = value; },
    loadGraphData(...args) { loads.push(['loadGraphData', args]); if (app.loadThrows) throw new Error(app.loadThrows); },
    loadApiJson(...args) { loads.push(['loadApiJson', args]); if (app.loadThrows) throw new Error(app.loadThrows); },
  };
  const context = vm.createContext({ window, console, setTimeout: timers.setTimeout, clearTimeout: timers.clearTimeout });
  const synthetic = (exports) => new vm.SyntheticModule(Object.keys(exports), function () {
    for (const [name, value] of Object.entries(exports)) this.setExport(name, value);
  }, { context });
  const mocks = { '../../scripts/app.js': { app }, '../../scripts/api.js': { api }, './bridgestate.js': bridgestate, './modernui.js': modernui };
  const module = new vm.SourceTextModule(await readFile(new URL('../web/bridge.js', import.meta.url), 'utf8'), { context });
  await module.link((specifier) => synthetic(mocks[specifier]));
  await module.evaluate();
  for (const [name, def] of Object.entries(fixture.node_defs)) extension.beforeRegisterNodeDef({ prototype: {} }, { name, ...def });
  const handlerCalls = [];
  const handler = { throwFor: null, applyLoraCode(node, code, mode) {
    const key = node.graph.isRootGraph ? String(node.id) : `${node.graph.id}:${node.id}`;
    if (key === handler.throwFor) throw new Error(handler.error);
    handlerCalls.push({ node: key, code, mode });
  } };
  module.namespace.registerLoraHandler('MooBoxLoraLoader', handler);
  const bridge = module.namespace.createBridge(available);
  await settle();
  const sent = (path) => requests.filter((request) => request.path === path);
  return { api, app, onWorkflowOpening: module.namespace.onWorkflowOpening, window, timers, requests, sent, extension, bridge, handler, handlerCalls, loads, undo, reports: () => sent('/lm/register-nodes') };
}

const byKey = (nodes) => [...nodes].sort((a, b) => `${a.graph_id}:${a.id}`.localeCompare(`${b.graph_id}:${b.id}`));
const nodeAt = (graph, { node_id, graph_id }) => bridgestate.findNode(graph, node_id, graph_id);

test('class facts: model combos of both definition forms and multiline inputs; samplers and empty lists are no model combos', () => {
  for (const [name, expected] of Object.entries(fixture.class_facts)) {
    if (name === '_how') continue;
    assert.deepEqual(bridgestate.classFacts(fixture.node_defs[name]), expected, name);
  }
});

test('capabilities: a linked combo is no widget name and a linked text sets text_widget_connected', () => {
  const graph = buildGraph();
  const facts = (name) => bridgestate.classFacts(fixture.node_defs[name]);
  assert.deepEqual(bridgestate.nodeCapabilities(graph.getNodeById(10), facts('VAELoader')).widget_names, []);
  assert.deepEqual(bridgestate.nodeCapabilities(graph.getNodeById(3), facts('CLIPTextEncode')), { supports_lora: false, widget_names: [], has_text_widget: true, text_widget_connected: true });
});

test('the report of the fixture graph equals the expected body', async () => {
  const { reports, timers } = await harness();
  assert.equal(reports().length, 0);
  await timers.advance(300);
  assert.equal(reports().length, 1);
  const [{ body, options }] = reports();
  const expected = fixture.report.body;
  assert.equal(options.method, 'POST');
  assert.equal(options.headers['X-LM-Client'], 'moobox-canvas');
  assert.deepEqual({ ...body, nodes: byKey(body.nodes) }, { ...expected, nodes: byKey(expected.nodes) });
});

// ComfyUI frontend 1.59 keeps node ids as text ("5"); the backend takes integer ids only and rejects the whole report otherwise.
test('text node ids are reported as integers and a W1 still finds the node', async () => {
  const { api, app, handlerCalls, reports, sent, timers } = await harness();
  for (const { graph } of bridgestate.graphsOf(app.rootGraph)) {
    for (const node of graph.nodes) node.id = String(node.id);
    graph.getNodeById = function (id) { return this.nodes.find((node) => node.id === String(id)) ?? null; };
  }
  await timers.advance(300);
  const expected = fixture.report.body;
  assert.deepEqual(byKey(reports()[0].body.nodes), byKey(expected.nodes));
  api.dispatch('moobox_lm.lora_code', { request_id: 'r1', targets: [{ node_id: 5, graph_id: null }, { node_id: 5, graph_id: 'sg-1' }], code: '<lora:a:1>', mode: 'append' });
  await settle();
  assert.deepEqual(handlerCalls.map((call) => call.node), ['5', 'sg-1:5']);
  assert.ok(sent('/lm/bridge/reply')[0].body.results.every((result) => result.success));
});

test('report timing: one post per burst, unchanged reports are not re-posted', async () => {
  const { api, app, reports, timers } = await harness();
  await timers.advance(300);
  app.rootGraph.getNodeById(2).title = 'Positive prompt';
  for (let index = 0; index < 3; index++) { if (index) await timers.advance(50); api.dispatch('graphChanged', {}); }
  await timers.advance(299);
  assert.equal(reports().length, 1);
  await timers.advance(1);
  assert.equal(reports().length, 2);
  assert.ok(reports()[1].body.nodes.some((node) => node.title === 'Positive prompt'));
  api.dispatch('graphChanged', {});
  await timers.advance(300);
  assert.equal(reports().length, 2);
});

test('focus and reconnected always post the same report again', async () => {
  const { api, window, reports, timers } = await harness();
  await timers.advance(300);
  window.dispatch('focus');
  await timers.advance(300);
  api.dispatch('reconnected');
  await timers.advance(300);
  assert.equal(reports().length, 3);
  assert.deepEqual(reports()[2].body, reports()[0].body);
});

test('without a client id nothing is posted until the first status event', async () => {
  const { api, reports, timers } = await harness({ clientId: '' });
  await timers.advance(1000);
  api.dispatch('graphChanged', {});
  await timers.advance(1000);
  assert.equal(reports().length, 0);
  api.clientId = 'tab-a';
  api.dispatch('status', { exec_info: {} });
  await timers.advance(299);
  assert.equal(reports().length, 0);
  await timers.advance(1);
  assert.equal(reports().length, 1);
  assert.equal(reports()[0].body.client_id, 'tab-a');
  assert.equal(api.listeners.get('status').size, 0);
  api.dispatch('status', {});
  await timers.advance(1000);
  assert.equal(reports().length, 1);
});

test('a failed post is not retried and the next trigger posts again', async () => {
  let fail = true;
  const { api, reports, timers } = await harness({ respond: () => (fail ? Promise.reject(new TypeError('offline')) : ok({ success: true })) });
  await timers.advance(5300);
  assert.equal(reports().length, 1);
  fail = false;
  api.dispatch('graphChanged', {});
  await timers.advance(300);
  assert.equal(reports().length, 2);
  api.respond = () => ({ ok: false, status: 500 });
  api.dispatch('reconnected');
  await timers.advance(5300);
  assert.equal(reports().length, 3);
  api.respond = () => ok({ success: true });
  api.dispatch('graphChanged', {});
  await timers.advance(300);
  assert.equal(reports().length, 4);
});

test('one report in flight at most; triggers meanwhile post once after it', async () => {
  let answer;
  const { api, app, reports, timers } = await harness({ respond: () => new Promise((resolve) => { answer = resolve; }) });
  await timers.advance(300);
  assert.equal(reports().length, 1);
  app.rootGraph.getNodeById(2).title = 'Changed';
  api.dispatch('graphChanged', {});
  api.dispatch('graphChanged', {});
  await timers.advance(1000);
  assert.equal(reports().length, 1);
  api.respond = () => ok({ success: true });
  answer(ok({ success: true }));
  await timers.advance(1000);
  assert.equal(reports().length, 2);
  await timers.advance(1000);
  assert.equal(reports().length, 2);
});

test('nothing is posted while the manager probe answered 404', async () => {
  modernui.resetManagerProbe();
  const available = modernui.managerProbe(async () => ({ ok: false, status: 404 }));
  const { api, window, requests, timers } = await harness({ available, respond: (path) => (path.startsWith('/history/') ? ok(fixture.usage.cases[0].history) : ok({ success: true })) });
  await timers.advance(1000);
  api.dispatch('graphChanged', {});
  window.dispatch('focus');
  api.dispatch('execution_success', { prompt_id: 'p-1' });
  await timers.advance(1000);
  assert.deepEqual(requests, []);
  modernui.resetManagerProbe();
});

test('dispose leaves no listener and no timer; later events do nothing', async () => {
  const { api, window, timers, requests, bridge } = await harness();
  assert.ok(api.count() > 0);
  assert.equal(window.count(), 1);
  api.dispatch('graphChanged', {});
  assert.equal(timers.pending.size, 1);
  bridge.dispose();
  assert.equal(api.count(), 0);
  assert.equal(window.count(), 0);
  assert.equal(timers.pending.size, 0);
  api.dispatch('graphChanged', {});
  window.dispatch('focus');
  await timers.advance(1000);
  assert.deepEqual(requests, []);

  const waiting = await harness({ clientId: '' });
  assert.equal(waiting.api.listeners.get('status').size, 1);
  waiting.bridge.dispose();
  assert.equal(waiting.api.count(), 0);
  assert.equal(waiting.window.count(), 0);
});

test('the menu hook offers Mark as with both toggles; choosing sets, clears or replaces the marker', async () => {
  const { app, extension, timers, reports } = await harness();
  await timers.advance(300);
  const { labels } = fixture.marker_menu;
  const entry = (node) => extension.getNodeMenuItems(node).find((item) => item?.content === labels.entry);
  for (const item of fixture.marker_menu.cases) {
    const node = app.rootGraph.getNodeById(item.node);
    if (item.expect_options) {
      assert.deepEqual(plain(entry(node).submenu.options.map((option) => option.content)), item.expect_options);
      continue;
    }
    const { before, after } = app.rootGraph.changes;
    const count = reports().length;
    entry(node).submenu.options.find((option) => option.content.startsWith(labels[item.choose])).callback();
    assert.equal(node.properties.moobox_send, item.expect_property ?? undefined);
    assert.equal('moobox_send' in node.properties, item.expect_property !== null);
    assert.deepEqual([app.rootGraph.changes.before, app.rootGraph.changes.after], [before + 1, after + 1]);
    assert.equal(timers.pending.size, 1);
    await timers.advance(300);
    assert.equal(reports().length, count + 1);
  }
});

for (const item of fixture.lora_code) {
  test(`W1: ${item.name}`, async () => {
    const { api, handler, handlerCalls, sent, timers } = await harness();
    handler.throwFor = item.handler_throws_for ?? null;
    handler.error = item.handler_error;
    api.dispatch('moobox_lm.lora_code', item.event);
    await settle();
    if (item.handler_calls) assert.deepEqual(handlerCalls, item.handler_calls);
    const replies = sent('/lm/bridge/reply');
    assert.equal(replies.length, 1);
    assert.equal(replies[0].options.method, 'POST');
    assert.deepEqual(replies[0].body, item.reply.body);
    assert.equal(timers.pending.size, 1);
  });
}

for (const [index, item] of fixture.set_widget.cases.entries()) {
  test(`W2 set_widget ${index + 1}: ${item.widget_name} = ${item.value} on ${item.target.node_id}`, async () => {
    const { api, app, sent } = await harness();
    const node = nodeAt(app.rootGraph, item.target);
    const widget = node?.widgets.find((entry) => entry.name === item.widget_name);
    const before = widget?.value;
    api.dispatch('moobox_lm.widget', { request_id: `s${index}`, targets: [item.target], action: 'set_widget', widget_name: item.widget_name, value: item.value });
    await settle();
    const [reply] = sent('/lm/bridge/reply');
    assert.deepEqual(reply.body, { request_id: `s${index}`, client_id: 'tab-a', results: [{ ...item.target, ...item.result }] });
    if (widget) assert.equal(widget.value, 'value_after' in item ? item.value_after : before);
    if (widget) assert.deepEqual(widget.calls, item.result.success ? [item.value_after] : []);
  });
}

for (const [index, item] of fixture.inject_text.cases.entries()) {
  test(`W2 inject_text ${index + 1}: ${item.mode} ${item.value} on ${item.target.node_id}`, async () => {
    const { api, app, sent } = await harness();
    const node = nodeAt(app.rootGraph, item.target);
    const widget = item.widget && node.widgets.find((entry) => entry.name === item.widget);
    if (item.text_before !== undefined) widget.value = item.text_before;
    const texts = node.widgets.map((entry) => entry.value);
    api.dispatch('moobox_lm.widget', { request_id: `i${index}`, targets: [item.target], action: 'inject_text', value: item.value, mode: item.mode });
    await settle();
    const [reply] = sent('/lm/bridge/reply');
    assert.deepEqual(reply.body.results, [{ ...item.target, ...item.result }]);
    if (!widget) { assert.deepEqual(node.widgets.map((entry) => entry.value), texts); return; }
    assert.equal(widget.value, item.text_after);
    const unchanged = item.text_before === item.text_after;
    assert.deepEqual(widget.calls, unchanged ? [] : [item.text_after]);
  });
}

test('a send to several nodes is one undo step, also when a widget callback throws', async () => {
  const { api, app, undo, sent } = await harness();
  const nodes = [2, 3].map((id) => app.rootGraph.getNodeById(id));
  nodes[1].inputs = [];
  nodes[0].widgets[0].callback = () => { throw new Error('broken node'); };
  api.dispatch('moobox_lm.widget', { request_id: 'u1', targets: [{ node_id: 2, graph_id: null }, { node_id: 3, graph_id: null }], action: 'inject_text', value: 'a fennec girl', mode: 'replace' });
  await settle();
  assert.deepEqual(sent('/lm/bridge/reply')[0].body.results.map((result) => result.success), [false, true]);
  assert.equal(undo.length, 2);
  assert.equal(undo[0], 'before');
  assert.deepEqual([2, 3].map((id) => undo[1].find((node) => node.id === id).widgets_values[0]), ['a fennec girl', 'a fennec girl']);

  undo.length = 0;
  api.dispatch('moobox_lm.lora_code', { request_id: 'u2', targets: [{ node_id: 5, graph_id: null }, { node_id: 5, graph_id: 'sg-1' }], code: '<lora:a:1>', mode: 'append' });
  assert.equal(undo.length, 2);
});

for (const item of fixture.open_workflow) {
  test(`W3: ${item.name}`, async () => {
    const { api, app, loads, sent, reports, timers } = await harness();
    app.loadThrows = item.load_throws ?? null;
    api.dispatch('moobox_lm.open_workflow', item.event);
    await settle();
    if (item.expect_call) {
      assert.equal(loads.length, 1);
      assert.equal(loads[0][0], item.expect_call.function);
      if (item.expect_call.args) assert.deepEqual(loads[0][1], item.expect_call.args);
    }
    assert.deepEqual(plain(app.rootGraph.extra.moobox_lm), item.marker_after ?? undefined);
    const replies = sent('/lm/bridge/reply');
    assert.equal(replies.length, 1);
    assert.deepEqual(replies[0].body, item.reply.body ?? item.reply);
    await timers.advance(300);
    assert.deepEqual(reports().at(-1).body.workflow, item.marker_after);
  });
}

// A workflow store as ComfyUI has it: a load with a name makes that tab active, and a name that is in use takes the tab or file of that name.
function withStore(app, names, active) {
  const entry = (name) => ({ path: `workflows/${name}.json`, filename: name.split('/').pop() });
  const workflows = names.map(entry);
  const store = { workflows, openWorkflows: workflows.slice(), activeWorkflow: workflows.find((item) => item.path === entry(active).path) };
  app.extensionManager = { workflow: store };
  app.activate = (name) => { store.activeWorkflow = entry(name); };
  return store;
}

test('a free name: cleaned, unused among open and saved workflows, and never empty', () => {
  const known = [{ filename: 'Lighthouse' }, { filename: 'lighthouse (2)' }, {}];
  for (const [name, expected] of [['lighthouse', 'lighthouse (3)'], ['Harbour.json', 'Harbour'], ['../../etc/pass:wd', 'etc pass wd'], ['a\\b', 'a b'], ['.JSON', 'Workflow'], ['  ', 'Workflow'], [null, 'Workflow'],
    ['v1.5 test', 'v1.5 test'], ['tab\u0007\nname', 'tab name'], ['x'.repeat(300), 'x'.repeat(80)]]) assert.equal(bridgestate.freeName(name, known), expected);
});

test('missing types: names and objects, each once and at most 100', () => {
  assert.deepEqual(bridgestate.missingTypes(['Gone', { type: 'Gone' }, { type: 'Lost', nodeId: '5:3' }]), ['Gone', 'Lost']);
  assert.deepEqual(bridgestate.missingTypes(undefined), []);
  assert.equal(bridgestate.missingTypes(Array.from({ length: 300 }, (_, index) => `n${index}`)).length, 100);
});

for (const format of ['ui', 'api']) {
  test(`a workflow without a library file opens under a free name and reports missing nodes (${format})`, async () => {
    const { api, app, extension, loads, sent } = await harness();
    withStore(app, ['Lighthouse', 'sub/Lighthouse (2)'], 'Lighthouse');
    const load = (name) => { extension.afterConfigureGraph(['Gone', { type: 'Gone' }]); app.activate(name); };
    app.loadApiJson = async (...args) => { loads.push(['loadApiJson', args]); load(args[1]); };
    app.loadGraphData = async (...args) => { loads.push(['loadGraphData', args]); load(args[3]); return {}; };
    const workflow = format === 'api' ? { 1: { class_type: 'Gone', inputs: {} } } : { nodes: [], links: [], extra: { ds: 1, moobox_lm: { file_path: 'D:/wf/other.json' } } };
    api.dispatch('moobox_lm.open_workflow', { request_id: 'n1', workflow, format, name: 'lighthouse.json', file_path: null, sha256: null });
    await settle();
    const [[name, args]] = loads;
    if (format === 'api') assert.deepEqual([name, plain(args)], ['loadApiJson', [workflow, 'lighthouse (3)', { newWorkflow: true }]]);
    else assert.deepEqual([name, plain(args)], ['loadGraphData', [{ nodes: [], links: [], extra: { ds: 1 } }, true, true, 'lighthouse (3)', { newWorkflow: true }]]);
    assert.deepEqual(sent('/lm/bridge/reply')[0].body, { request_id: 'n1', client_id: 'tab-a', opened: true, name: 'lighthouse (3)', missing_nodes: ['Gone'] });
    assert.equal(app.rootGraph.extra.moobox_lm, undefined);
  });
}

test('the nodes of an opened workflow are reported before the answer, so a canvas read right after it is not of the tab before', async () => {
  const { api, app, requests } = await harness();
  withStore(app, ['Lighthouse'], 'Lighthouse');
  app.loadGraphData = async (...args) => { app.activate(args[3]); return {}; };
  const before = requests.length;
  api.dispatch('moobox_lm.open_workflow', { request_id: 'n3', workflow: { nodes: [], links: [] }, format: 'ui', name: 'Harbour', file_path: null, sha256: null });
  await settle();
  const [report, reply] = requests.slice(before);
  assert.deepEqual([report.path, report.body.workflow_name, reply.path], ['/lm/register-nodes', 'Harbour', '/lm/bridge/reply']);
});

test('a load that ComfyUI gives up on is an error, which says when a tab was left behind', async () => {
  for (const [load, expected] of [
    [async () => false, /^ComfyUI could not load this workflow\.$/],
    [async () => undefined, /^ComfyUI could not load this workflow\.$/],
    [async (app, name) => { app.activate(name); throw new Error('Broken link.'); }, /^Broken link\. A new tab was opened, but .* incomplete\.$/],
  ]) {
    const { api, app, sent } = await harness();
    withStore(app, ['Lighthouse'], 'Lighthouse');
    app.loadGraphData = (workflow, clean, view, name) => load(app, name);
    api.dispatch('moobox_lm.open_workflow', { request_id: 'n2', workflow: { nodes: [], links: [] }, format: 'ui', name: 'Harbour', file_path: null, sha256: null });
    await settle();
    assert.match(sent('/lm/bridge/reply')[0].body.error, expected);
  }
});

const LIBRARY_FILE = 'D:/wf/lighthouse.json';
const markerOf = (file_path, dirty = false) => ({ file_path, sha256: D64, dirty });
const libraryEvent = (extra = {}) => ({ request_id: 'l1', workflow: { nodes: [], links: [] }, format: 'ui', name: 'Lighthouse', file_path: LIBRARY_FILE, sha256: D64, discard: false, ...extra });

test('where a library file opens: its own tab, a question, a free name or its name', () => {
  const tab = (filename, link, isTemporary = true, path = `workflows/${filename}.json`) => ({ filename, path, isTemporary, link });
  const target = (open, saved = [], discard) => bridgestate.libraryTarget({ name: 'Lighthouse', file_path: LIBRARY_FILE, discard }, open, saved, (item) => item.link ?? null);
  const own = (unsaved) => tab('lighthouse', { file_path: LIBRARY_FILE, unsaved });
  const clean = own(false), edited = own(true);
  const free = { name: 'Lighthouse (2)', fresh: true };
  assert.deepEqual(target([tab('Harbour')]), { name: 'Lighthouse' });
  assert.equal(target([tab('Harbour'), clean]).tab, clean);
  assert.deepEqual(target([edited]), { conflict: true });
  assert.deepEqual(target([edited], [], 'yes'), { conflict: true });
  assert.equal(target([edited], [], true).tab, edited);
  // Another file of that name, the user's own workflow, one saved in ComfyUI, a frontend that does not say whether it is saved, and a saved workflow that is not open.
  assert.deepEqual(target([tab('Lighthouse', { file_path: 'D:/wf/sub/lighthouse.json', unsaved: true })], [], true), free);
  assert.deepEqual(target([tab('Lighthouse')]), free);
  assert.deepEqual(target([tab('Lighthouse', { file_path: LIBRARY_FILE, unsaved: false }, false)]), free);
  assert.deepEqual(target([{ filename: 'Lighthouse', link: { file_path: LIBRARY_FILE, unsaved: false } }]), free);
  assert.deepEqual(target([], [tab('Lighthouse', null, false)]), free);
  assert.deepEqual(bridgestate.libraryTarget({ name: 'sea/Lighthouse', file_path: LIBRARY_FILE }, [], [tab('Lighthouse', null, false, 'workflows/sea/Lighthouse.json')], () => null), { name: 'sea Lighthouse', fresh: true });
});

// Opens the library file Lighthouse in a ComfyUI whose tabs are `tabs`: {name, marker, temporary, state}; the first one is active. A load shows
// the tab it names, as ComfyUI does: with a new graph that has no marker, or with the given tab's own content.
async function openLibraryFile(tabs, event = {}, edit = () => {}) {
  const context = await harness();
  const { app, api, extension, loads, sent, timers } = context;
  const store = withStore(app, tabs.map((item) => item.name), tabs[0].name);
  store.workflows.forEach((item, index) => Object.assign(item, { isTemporary: tabs[index].temporary !== false, activeState: tabs[index].unread ? null : { nodes: [], extra: { moobox_lm: tabs[index].marker } } }, tabs[index].extra));
  store.openWorkflows = store.workflows.filter((_, index) => tabs[index].open !== false);
  app.rootGraph = buildGraph(tabs[0].marker ? { moobox_lm: tabs[0].marker } : {});
  extension.afterLoadGraph();
  await timers.advance(300);
  const show = (workflow, name) => {
    const tab = typeof name === 'object' ? name : null;
    app.rootGraph = buildGraph(tab ? plain(workflow.extra) : {});
    if (tab) store.activeWorkflow = tab;
    else app.activate(name);
    extension.afterLoadGraph();
  };
  app.loadGraphData = async (...args) => { loads.push(['loadGraphData', args]); show(args[0], args[3]); };
  app.loadApiJson = async (...args) => { loads.push(['loadApiJson', args]); show(args[0], args[1]); };
  edit(app);
  const before = app.rootGraph;
  api.dispatch('moobox_lm.open_workflow', libraryEvent(event));
  await settle();
  return { ...context, store, before, answer: sent('/lm/bridge/reply').at(-1).body, names: loads.map(([, args]) => (args.length > 2 && typeof args[1] === 'boolean' ? args[3] : args[1])).map((name) => name.filename ?? name) };
}

test('a library file opens under a free name next to a tab or saved workflow that is not its own, with its marker', async () => {
  for (const [tabs, name] of [
    [[{ name: 'Lighthouse' }], 'Lighthouse (2)'],
    [[{ name: 'Lighthouse', marker: markerOf('D:/wf/sub/lighthouse.json', true) }], 'Lighthouse (2)'],
    [[{ name: 'Lighthouse', marker: markerOf(LIBRARY_FILE), temporary: false }], 'Lighthouse (2)'],
    [[{ name: 'Harbour' }, { name: 'Lighthouse', temporary: false, open: false }], 'Lighthouse (2)'],
    [[{ name: 'Harbour' }, { name: 'Lighthouse', unread: true, extra: { load: async () => { throw new Error('gone'); } } }], 'Lighthouse (2)'],
    [[{ name: 'Harbour', marker: markerOf(LIBRARY_FILE, true) }], 'Lighthouse'],
  ]) {
    for (const format of ['ui', 'api']) {
      const { app, answer, names, loads, api, sent } = await openLibraryFile(tabs, { format });
      assert.deepEqual([names, answer.opened], [[name], true]);
      assert.deepEqual(plain(loads[0][1].at(-1)), name === 'Lighthouse' ? name : { newWorkflow: true });
      assert.deepEqual(plain(app.rootGraph.extra.moobox_lm), markerOf(LIBRARY_FILE));
      // The marker, not the name of the tab, leads an update back to the file.
      api.dispatch('moobox_lm.capture_workflow', { request_id: 'l2', file_path: LIBRARY_FILE });
      await settle();
      assert.ok(sent('/lm/bridge/reply').at(-1).body.workflow);
    }
  }
});

test('the tab of a library file without unsaved changes is used again, also when another tab is active', async () => {
  const own = { name: 'Lighthouse', marker: markerOf(LIBRARY_FILE) };
  assert.deepEqual((await openLibraryFile([own])).names, ['Lighthouse']);
  for (const format of ['ui', 'api']) {
    const { names, app, loads, store } = await openLibraryFile([{ name: 'Harbour' }, own], { format });
    assert.deepEqual(names, ['Lighthouse', 'Lighthouse']);
    assert.equal(loads[0][1][3], store.workflows[1]);
    assert.deepEqual(plain(app.rootGraph.extra.moobox_lm), markerOf(LIBRARY_FILE));
  }
});

test('unsaved changes of a library file are kept until the user agrees to discard them', async () => {
  const own = (dirty, extra) => ({ name: 'Lighthouse', marker: markerOf(LIBRARY_FILE, dirty), ...extra });
  const unread = { unread: true, extra: { load() { this.activeState = { extra: { moobox_lm: markerOf(LIBRARY_FILE, true) } }; return Promise.resolve(this); } } };
  const unrecorded = (app) => { app.rootGraph.getNodeById(2).widgets[0].value = 'not recorded yet'; };
  for (const [tabs, edit] of [[[own(true)]], [[own(false)], unrecorded], [[own(null)]], [[{ name: 'Harbour' }, own(true)]], [[{ name: 'Harbour' }, own(false, unread)]]]) {
    const { app, before, answer, loads } = await openLibraryFile(tabs, {}, edit);
    assert.deepEqual(answer, { request_id: 'l1', client_id: 'tab-a', conflict: true });
    assert.equal(loads.length, 0);
    assert.equal(app.rootGraph, before);
    const again = await openLibraryFile(tabs, { discard: true }, edit);
    assert.equal(again.answer.opened, true);
    assert.equal(again.names.at(-1), 'Lighthouse');
    assert.deepEqual(plain(again.app.rootGraph.extra.moobox_lm), markerOf(LIBRARY_FILE));
  }
});

test('a tab that ComfyUI does not bring to the front is not replaced', async () => {
  const { api, app, sent, loads } = await openLibraryFile([{ name: 'Harbour' }, { name: 'Lighthouse', marker: markerOf(LIBRARY_FILE, true) }]);
  app.loadGraphData = async (...args) => { loads.push(args); return false; };
  api.dispatch('moobox_lm.open_workflow', libraryEvent({ discard: true }));
  await settle();
  assert.equal(loads.length, 1);
  assert.match(sent('/lm/bridge/reply').at(-1).body.error, /could not show the tab/);
  assert.equal(app.rootGraph.extra.moobox_lm, undefined);
});

test('the state ComfyUI keeps of a tab says that it was edited, so the tab is asked about when it is not active', async () => {
  const { api, app, extension } = await harness();
  app.rootGraph = buildGraph({ moobox_lm: markerOf(LIBRARY_FILE) });
  extension.afterLoadGraph();
  app.rootGraph.getNodeById(2).widgets[0].value = 'a dog';
  const kept = plain(app.rootGraph.serialize());
  api.dispatch('graphChanged', kept);
  assert.equal(kept.extra.moobox_lm.dirty, true);
});

test('a moved reroute is a change, another view is not', () => {
  const key = (extra) => bridgestate.contentKey({ nodes: [], links: [], extra });
  assert.equal(key({ ds: { scale: 2 }, moobox_lm: markerOf(LIBRARY_FILE) }), key({}));
  assert.notEqual(key({ reroutes: [{ id: 1, pos: [0, 0] }] }), key({ reroutes: [{ id: 1, pos: [9, 0] }] }));
});

test('listeners hear of a workflow that opens, not of one held back for a question', async () => {
  const { api, app, onWorkflowOpening } = await harness();
  let opened = 0;
  const stop = onWorkflowOpening(() => { opened++; });
  const open = async (event) => { api.dispatch('moobox_lm.open_workflow', libraryEvent(event)); await settle(); };
  await open();
  assert.equal(opened, 1);
  const store = withStore(app, ['Lighthouse'], 'Lighthouse');
  store.workflows[0].isTemporary = true;
  app.rootGraph.extra.moobox_lm.dirty = true;
  await open();
  assert.equal(opened, 1);
  await open({ discard: true });
  assert.equal(opened, 2);
  stop();
  await open({ file_path: null, sha256: null });
  assert.equal(opened, 2);
});

test('switching to another workflow tab, which configures no graph, reports that workflow', async () => {
  const { app, extension, reports, timers } = await harness();
  const store = withStore(app, ['Lighthouse', 'Harbour'], 'Lighthouse');
  await timers.advance(300);
  app.rootGraph = buildGraph({ moobox_lm: { file_path: 'D:/wf/harbour.json', sha256: '', dirty: false } });
  app.rootGraph.nodes = app.rootGraph.nodes.slice(0, 1);
  store.activeWorkflow = store.workflows[1];
  extension.afterLoadGraph();
  await timers.advance(300);
  const { body } = reports().at(-1);
  assert.deepEqual([body.workflow_name, body.nodes.length, body.workflow.file_path], ['Harbour', 1, 'D:/wf/harbour.json']);
});

test('a library file that does not load leaves the workflow of the tab untracked', async () => {
  const { api, app, sent } = await harness();
  app.loadGraphData = async () => false;
  api.dispatch('moobox_lm.open_workflow', fixture.open_workflow[0].event);
  await settle();
  assert.equal(app.rootGraph.extra.moobox_lm, undefined);
  assert.match(sent('/lm/bridge/reply')[0].body.error, /could not load/);
});

test('reading the canvas answers with the prompt and changes nothing', async () => {
  const { api, app, sent, undo, timers } = await harness();
  await timers.advance(300);
  const output = { '5:3': { class_type: 'MooBoxSeeds', inputs: { seeds: '[-1]' } } };
  app.graphToPrompt = async () => ({ workflow: {}, output });
  const before = JSON.stringify(app.rootGraph.serialize().nodes);
  api.dispatch('moobox_lm.read_canvas', { request_id: 'c1' });
  await settle();
  assert.deepEqual(sent('/lm/bridge/reply').map((item) => item.body), [{ request_id: 'c1', client_id: 'tab-a', prompt: output }]);
  assert.equal(JSON.stringify(app.rootGraph.serialize().nodes), before);
  assert.deepEqual([undo.length, timers.pending.size], [0, 0]);
});

test('a canvas without a valid prompt, or one the manager refuses, gives an error instead of silence', async () => {
  const { api, app, sent } = await harness();
  app.graphToPrompt = async () => { throw new Error('No webcam image captured'); };
  api.dispatch('moobox_lm.read_canvas', { request_id: 'c2' });
  await settle();
  assert.deepEqual(sent('/lm/bridge/reply').at(-1).body, { request_id: 'c2', client_id: 'tab-a', error: 'No webcam image captured' });
  app.graphToPrompt = async () => ({ output: {} });
  api.respond = () => ({ ok: false, status: 413 });
  api.dispatch('moobox_lm.read_canvas', { request_id: 'c3' });
  await settle();
  assert.match(sent('/lm/bridge/reply').at(-1).body.error, /too large/);
});

test('dirty tracking and W4 write-back follow the fixture steps 1-8', async () => {
  const { api, app, sent, reports, timers } = await harness();
  const open = fixture.open_workflow[0].event;
  api.dispatch('moobox_lm.open_workflow', open);
  await timers.advance(300);
  const marker = () => plain(app.rootGraph.extra.moobox_lm);
  const posted = () => reports().length;
  const graphChanged = (detail = app.rootGraph.serialize()) => api.dispatch('graphChanged', detail);
  const edit = (text) => { app.rootGraph.getNodeById(2).widgets[0].value = text; };
  const capture = async (requestId, filePath, answer) => {
    api.respond = (path) => (path === '/lm/bridge/reply' ? answer : ok({ success: true }));
    api.dispatch('moobox_lm.capture_workflow', { request_id: requestId, file_path: filePath });
    await settle();
    api.respond = () => ok({ success: true });
    return sent('/lm/bridge/reply').at(-1).body;
  };

  // 1: other view state and revision only
  let count = posted();
  graphChanged({ ...app.rootGraph.serialize(), extra: { ds: { scale: 2 } }, revision: 99 });
  await timers.advance(300);
  assert.equal(marker().dirty, false);
  assert.equal(posted(), count);

  // 2: a changed widget value
  edit('a dog');
  graphChanged();
  assert.deepEqual(marker(), { file_path: open.file_path, sha256: open.sha256, dirty: true });
  await timers.advance(300);
  assert.equal(posted(), count + 1);
  assert.equal(reports().at(-1).body.workflow.dirty, true);

  // 3: nothing is compared while dirty
  let reads = 0;
  const detail = app.rootGraph.serialize();
  Object.defineProperty(detail, 'nodes', { get() { reads++; return []; } });
  graphChanged(detail);
  assert.equal(reads, 0);

  // 4: another file
  assert.deepEqual(await capture('c1', 'D:/wf/other.json', ok({ success: true })), { request_id: 'c1', client_id: 'tab-a', error: 'not_open' });
  assert.equal(marker().dirty, true);

  // 5: saved
  count = posted();
  const saved = await capture('c2', open.file_path, ok({ success: true, saved: true, sha256: D64 }));
  assert.equal(saved.request_id, 'c2');
  assert.equal(saved.client_id, 'tab-a');
  assert.equal('moobox_lm' in saved.workflow.extra, false);
  assert.equal(saved.workflow.nodes.find((node) => node.id === 2).widgets_values[0], 'a dog');
  assert.ok(app.rootGraph.extra.moobox_lm);
  assert.deepEqual(marker(), { file_path: open.file_path, sha256: D64, dirty: false });
  await timers.advance(300);
  assert.equal(posted(), count + 1);

  // 6: the baseline was taken again after the save
  graphChanged();
  assert.equal(marker().dirty, false);

  // 7: no_changes
  edit('a bird');
  graphChanged();
  assert.equal(marker().dirty, true);
  await capture('c3', open.file_path, ok({ success: true, saved: false, error: 'no_changes' }));
  assert.deepEqual(marker(), { file_path: open.file_path, sha256: D64, dirty: false });

  // 8: a failed reply changes nothing
  edit('a fish');
  graphChanged();
  await capture('c4', open.file_path, { ok: false, status: 500, json: async () => ({ success: false }) });
  assert.equal(marker().dirty, true);
});

test('dirty steps 9-11: afterConfigureGraph reports the link of the loaded graph; a dirty link stays dirty', async () => {
  const { api, app, extension, reports, sent, timers } = await harness();
  await timers.advance(300);
  extension.afterConfigureGraph();
  await timers.advance(300);
  assert.equal(reports().at(-1).body.workflow, null);

  app.rootGraph = buildGraph({ moobox_lm: { file_path: 'D:/wf/portrait.json', sha256: D64, dirty: true } });
  extension.afterConfigureGraph();
  await timers.advance(300);
  assert.deepEqual(reports().at(-1).body.workflow, { file_path: 'D:/wf/portrait.json', sha256: D64, dirty: true });
  api.dispatch('graphChanged', app.rootGraph.serialize());
  assert.equal(app.rootGraph.extra.moobox_lm.dirty, true);

  app.rootGraph.extra.moobox_lm = 5;
  api.dispatch('moobox_lm.capture_workflow', { request_id: 'c5', file_path: 'D:/wf/portrait.json' });
  await settle();
  assert.deepEqual(sent('/lm/bridge/reply').at(-1).body, { request_id: 'c5', client_id: 'tab-a', error: 'not_open' });
  await timers.advance(300);
  assert.equal(reports().at(-1).body.workflow, null);
});

const asSets = (body) => body && { ...body, loras: [...body.loras].sort(), checkpoints: [...body.checkpoints].sort(), embeddings: [...body.embeddings].sort(), other: [...body.other].sort() };

for (const item of fixture.usage.cases.filter((entry) => !entry.repeat_of)) {
  test(`usage: ${item.name}`, async () => {
    const { api, sent } = await harness({ respond: (path) => {
      if (!path.startsWith('/history/')) return ok({ success: true });
      return item.history_status ? { ok: false, status: item.history_status } : ok(item.history);
    } });
    api.dispatch('execution_success', item.detail ?? { prompt_id: item.prompt_id });
    await settle();
    const posts = sent('/lm/usage/record');
    if (item.body === null) { assert.equal(posts.length, 0); return; }
    assert.equal(sent(`/history/${item.prompt_id}`).length, 1);
    assert.equal(posts.length, 1);
    assert.deepEqual(asSets(posts[0].body), asSets(item.body));
  });
}

test('usage: the same run twice is read and posted once', async () => {
  const first = fixture.usage.cases[0];
  const { api, sent } = await harness({ respond: (path) => (path.startsWith('/history/') ? ok(first.history) : ok({ success: true })) });
  api.dispatch('execution_success', { prompt_id: first.prompt_id });
  await settle();
  api.dispatch('execution_success', { prompt_id: first.prompt_id });
  await settle();
  assert.equal(sent(`/history/${first.prompt_id}`).length, 1);
  assert.equal(sent('/lm/usage/record').length, 1);
});

test('usageBody keeps lists de-duplicated in first-seen order and cut at 256', () => {
  const prompt = Object.fromEntries(Array.from({ length: 300 }, (_, index) => [String(index), { class_type: 'LoraLoader', inputs: { lora_name: `l${index % 280}.safetensors` } }]));
  const body = bridgestate.usageBody('run', prompt);
  assert.equal(body.loras.length, 256);
  assert.equal(body.loras[0], 'l0.safetensors');
  assert.equal(new Set(body.loras).size, 256);
});

test('usageBody reads the active LoRAs of both MooBox LoRA nodes', () => {
  const loras = JSON.stringify([{ name: 'on.safetensors' }, { name: 'off.safetensors', active: false }]);
  const body = bridgestate.usageBody('run', { 1: { class_type: 'MooBoxLoraLoader', inputs: { loras } }, 2: { class_type: 'MooBoxLoraTriggers', inputs: { loras: JSON.stringify([{ name: 'words.safetensors', words: ['a'] }]) } }, 3: { class_type: 'MooBoxLoraTriggers', inputs: { loras: 'not json' } } });
  assert.deepEqual(body.loras, ['on.safetensors', 'words.safetensors']);
});

test('usageBody reads the switched-on LoRAs of a Load LoRA Stack snapshot', () => {
  const stack = JSON.stringify({ id: 'x', name: 'S', revision: 1, loras: [{ name: 'on.safetensors', active: true }, { name: 'off.safetensors', active: false }] });
  const body = bridgestate.usageBody('run', { 1: { class_type: 'MooBoxLoraStackLoader', inputs: { stack } }, 2: { class_type: 'MooBoxLoraStackLoader', inputs: { stack: '{"loras":5}' } } });
  assert.deepEqual(body.loras, ['on.safetensors']);
});

test('an append of several tags adds only the ones the text does not hold', () => {
  assert.equal(bridgestate.injectText('1girl, long hair', 'long hair, smile, 1girl', 'append'), '1girl, long hair, smile');
  assert.equal(bridgestate.injectText('1girl, smile', 'smile, 1girl', 'append'), '1girl, smile');
  assert.equal(bridgestate.injectText('', 'smile, 1girl', 'append'), 'smile, 1girl');
});
