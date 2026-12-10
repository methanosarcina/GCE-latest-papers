const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const base = 'https://gallery.example/GCE-latest-papers/';
const controls = ['paper-search', 'year', 'sort', 'only-images', 'only-abstracts', 'sources', 'export'];
const topics = [
  { id: 'gce-core', name: '遗传密码子拓展', nameEn: 'Genetic Code Expansion',
    query: 'TITLE_ABS:"genetic code expansion"', description: 'GCE papers.' },
  { id: 'directed-evolution', name: '蛋白质定向进化', nameEn: 'Directed Evolution',
    query: 'TITLE_ABS:"directed evolution"', description: 'Directed evolution papers.' },
];
const index = { updated: '2026-11-02', topics: {
  'gce-core': { file: 'data/topics/gce-core.json', total: 2, paperCount: 1 },
  'directed-evolution': { file: 'data/topics/directed-evolution.json', total: 1, paperCount: 1 },
  all: { file: 'data/topics/all.json', paperCount: 2 },
} };
const categories = { version: 2, unknownId: 'unknown', unknownLabel: '未明确',
  dimensions: [
    { id: 'type', label: '文献类型', categories: [
      { id: 'review', label: '综述' }, { id: 'research', label: '研究论文' }, { id: 'method', label: '方法' }] },
    { id: 'host', label: '宿主', categories: [
      { id: 'ecoli', label: '大肠杆菌' }, { id: 'yeast', label: '酵母' }] },
  ],
  topics: { 'gce-core': ['type', 'host'], 'directed-evolution': ['type', 'host'] } };
function paper(topic, title) {
  return { id: 'DOI:10.1234/' + topic.id, doi: '10.1234/' + topic.id,
    title, year: '2026', publicationDate: '2026-10-28', authors: 'Some Author',
    topics: [topic.id],
    categories: { type: [topic.id === 'gce-core' ? 'review' : 'research'],
      host: [topic.id === 'gce-core' ? 'ecoli' : 'yeast'] },
    citations: 0, journal: 'Test journal', url: 'https://doi.org/10.1234/' + topic.id };
}
const shards = {
  all: { papers: [paper(topics[0], 'GCE paper'), paper(topics[1], 'Evolution paper')],
    total: null, complete: true, updated: '2026-11-02', query: 'all topics' },
  'gce-core': { papers: [paper(topics[0], 'GCE paper')],
    total: 2, complete: true, updated: '2026-11-02', query: topics[0].query },
  'directed-evolution': { papers: [paper(topics[1], 'Evolution paper')],
    total: 1, complete: true, updated: '2026-11-02', query: topics[1].query },
};

function response(payload) {
  return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(payload)) };
}
function normalResponse(path) {
  if (path === 'topics.json') return response(topics);
  if (path === 'categories.json') return response(categories);
  if (path === 'data/catalog-index.json') return response(index);
  const match = /^data\/topics\/(all|gce-core|directed-evolution)\.json$/.exec(path);
  if (match) return response(shards[match[1]]);
  throw Error('Unexpected request: ' + path);
}
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
async function flush() {
  // All mocked network and JSON work uses promises; no wall-clock sleeps.
  for (let i = 0; i < 40; i += 1) await Promise.resolve();
}
function app({ hash = '', route = normalResponse, abortController = false } = {}) {
  const nodes = new Map(), calls = [], timers = new Map();
  let timerId = 0;
  function node(id) {
    if (!nodes.has(id)) {
      const attributes = new Map();
      nodes.set(id, { id, value: id === 'sort' ? 'new' : '', checked: false,
        disabled: false, hidden: id === 'load-error', innerHTML: '',
        textContent: id === 'name' ? 'GCE 最新论文库' : id === 'result-count' ? '正在读取文献…' : '',
        dataset: {}, listeners: {}, style: {},
        addEventListener(type, listener) { this.listeners[type] = listener; },
        querySelectorAll() { return []; },
        querySelector() { return node('nested'); },
        setAttribute(name, value) { attributes.set(name, String(value)); },
        getAttribute(name) { return attributes.has(name) ? attributes.get(name) : null; },
        removeAttribute(name) { attributes.delete(name); },
        insertAdjacentHTML() {}, click() { if (this.onclick) return this.onclick(); },
        appendChild() {},
        classList: { add() {}, remove() {}, toggle() {} },
      });
    }
    return nodes.get(id);
  }
  const document = { baseURI: base, documentElement: node('documentElement'),
    getElementById: node, createElement: () => node('created'),
    querySelectorAll(selector) { return /toolbar/.test(selector) ? controls.map(node) : []; },
  };
  const context = vm.createContext({ document, URL, Blob, console,
    location: { hash }, history: { replaceState() {} },
    fetch(url, options) {
      const path = new URL(String(url), base).pathname.replace('/GCE-latest-papers/', '');
      calls.push(path);
      return Promise.resolve().then(() => route(path, options));
    },
    setTimeout(callback, delay) { const id = ++timerId; timers.set(id, { callback, delay }); return id; },
    clearTimeout(id) { timers.delete(id); },
  });
  context.window = context;
  if (abortController) context.AbortController = AbortController;
  vm.runInContext(readFileSync(join(__dirname, '../app.js'), 'utf8'), context);
  const run = code => vm.runInContext(code, context);
  return { run, node, calls, ready: run('startup'),
    expireRequests() {
      for (const [id, timer] of Array.from(timers)) {
        if (timer.delay >= 20000) { timers.delete(id); timer.callback(); }
      }
    },
  };
}
function assertReady(instance, name) {
  assert.equal(instance.node('name').textContent, name);
  assert.equal(instance.node('load-error').hidden, true);
  assert.equal(instance.node('documentElement').getAttribute('data-gallery-state'), 'ready');
  assert.doesNotMatch(instance.node('result-count').textContent, /正在读取/);
  for (const id of controls) assert.equal(instance.node(id).disabled, false, id);
}
function assertLoadError(instance) {
  assert.equal(instance.node('load-error').hidden, false);
  assert.ok(instance.node('load-error-message').textContent.trim());
  assert.equal(instance.node('retry-load').disabled, false);
  assert.doesNotMatch(instance.node('result-count').textContent, /正在读取/);
}

test('initial loading works without structuredClone and shows the merged topic first', async () => {
  const instance = app();
  assert.equal(instance.run('typeof structuredClone'), 'undefined');
  await instance.ready;
  assertReady(instance, '全部主题 · All Topics');
  assert.equal(instance.run('entry.papers.length'), 2);
  assert.equal(instance.run('entry.papers[0].title'), 'GCE paper');
});

test('a topic deep link requests only its shard and never the complete catalog', async () => {
  const instance = app({ hash: '#directed-evolution' });
  await instance.ready;
  assertReady(instance, '蛋白质定向进化 · Directed Evolution');
  assert.deepEqual(instance.calls, ['topics.json', 'categories.json', 'data/catalog-index.json', 'data/topics/directed-evolution.json']);
  assert.ok(!instance.calls.includes('data/catalog.json'));
});

test('HTTP failure stops the initial spinner, shows an error, and retry restores the topic', async () => {
  let failures = 1;
  const instance = app({ route(path) {
    if (path === 'data/topics/all.json' && failures-- > 0) return { ok: false, status: 404 };
    return normalResponse(path);
  } });
  await instance.ready;
  assertLoadError(instance);
  await instance.node('retry-load').onclick();
  await flush();
  assertReady(instance, '全部主题 · All Topics');
});

test('invalid index JSON is visible and retry can restart the index request', async () => {
  let failures = 1;
  const instance = app({ route(path) {
    if (path === 'data/catalog-index.json' && failures-- > 0) {
      return { ok: true, status: 200, json: async () => { throw new SyntaxError('Invalid JSON'); } };
    }
    return normalResponse(path);
  } });
  await instance.ready;
  assertLoadError(instance);
  await instance.node('retry-load').onclick();
  await flush();
  assertReady(instance, '全部主题 · All Topics');
  assert.equal(instance.calls.filter(path => path === 'data/catalog-index.json').length, 2);
});

test('a stalled request times out and retries even without AbortController', async () => {
  let failures = 1;
  const instance = app({ route(path) {
    if (path === 'data/topics/all.json' && failures-- > 0) return new Promise(() => {});
    return normalResponse(path);
  } });
  await flush();
  assert.ok(instance.calls.includes('data/topics/all.json'));
  assert.equal(instance.run('typeof AbortController'), 'undefined');
  instance.expireRequests();
  await instance.ready;
  assertLoadError(instance);
  await instance.node('retry-load').onclick();
  await flush();
  assertReady(instance, '全部主题 · All Topics');
});

test('late responses from a previous topic cannot overwrite a newer selection', async () => {
  const oldRequest = deferred();
  const instance = app({ route(path) {
    return path === 'data/topics/all.json' ? oldRequest.promise : normalResponse(path);
  } });
  await flush();
  assert.ok(instance.calls.includes('data/topics/all.json'));
  await instance.run("select('directed-evolution')");
  assertReady(instance, '蛋白质定向进化 · Directed Evolution');
  oldRequest.resolve(response(shards.all));
  await instance.ready;
  assertReady(instance, '蛋白质定向进化 · Directed Evolution');
  assert.equal(instance.run('entry.papers[0].title'), 'Evolution paper');
});

test('category filters show for each single topic and filter its papers', async () => {
  const instance = app({ hash: '#gce-core' });
  await instance.ready;
  await flush();
  assertReady(instance, '遗传密码子拓展 · Genetic Code Expansion');
  assert.equal(instance.node('cat-filters').hidden, false);
  assert.equal(instance.run('entry.papers.length'), 1);
  instance.node('cat-type').value = 'review';
  instance.run('render()');
  assert.equal(instance.node('result-count').textContent, '1 篇当前可见 · 筛选仅作用于已载入论文');
  instance.node('cat-type').value = 'research';
  instance.run('render()');
  assert.equal(instance.node('result-count').textContent, '0 篇当前可见 · 筛选仅作用于已载入论文');
  await instance.run("select('directed-evolution')");
  assert.equal(instance.node('cat-filters').hidden, false);
  instance.node('cat-type').value = 'research';
  instance.run('render()');
  assert.equal(instance.node('result-count').textContent, '1 篇当前可见 · 筛选仅作用于已载入论文');
  instance.node('cat-type').value = 'review';
  instance.run('render()');
  assert.equal(instance.node('result-count').textContent, '0 篇当前可见 · 筛选仅作用于已载入论文');
  await instance.run("select('all')");
  assert.equal(instance.node('cat-filters').hidden, true);
});

test('render and export are harmless before the first dataset is ready', async () => {
  const roster = deferred();
  const instance = app({ route(path) { return path === 'topics.json' ? roster.promise : normalResponse(path); } });
  for (const id of controls) assert.equal(instance.node(id).disabled, true, id);
  assert.doesNotThrow(() => instance.run('render()'));
  assert.doesNotThrow(() => instance.node('export').onclick());
  roster.resolve(response(topics));
  await instance.ready;
  assertReady(instance, '全部主题 · All Topics');
});
