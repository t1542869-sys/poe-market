'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');

function screen() {
  class Element {
    constructor(value = '') {
      this.value = value;
      this.children = [];
      this.textContent = '';
      this.hidden = false;
      this.valid = true;
    }
    addEventListener() {}
    append(...children) { this.children.push(...children); }
    replaceChildren() { this.children = []; }
    checkValidity() { return this.valid; }
  }
  const fields = new Map(Object.entries({
    arbAmount: '1', arbReturn: '0', arbMultiple: '20', arbSort: 'return', arbWindow: '0', arbLimit: '20',
  }).map(([id, initial]) => [id, new Element(initial)]));
  const field = id => {
    if (!fields.has(id)) fields.set(id, new Element());
    return fields.get(id);
  };
  const change = (id, value, event) => {
    field(id).value = value;
    field(id)[event]({target: {id}});
  };
  const requests = [], window = {};
  runInNewContext(readFileSync(join(__dirname, 'exchanges.js'), 'utf8'), {
    window, document: {hidden: false, createElement: () => new Element(), addEventListener() {}},
    $: field, URLSearchParams, ItemNames: {label: (_, id) => id, search: (_, ids) => ids},
    textElement: (tag, text) => Object.assign(new Element(), {tag, textContent: text}),
    options: (_, ids, selected) => { assert(ids.includes(selected)); }, fmt: String, table: () => {},
    fetch: url => new Promise(resolve => requests.push({url: new URL(url, 'http://localhost'), resolve})),
  });
  window.showExchangePage('arbitrage');
  window.exchangeContext('poe1', 'Fixture', 3600);
  async function answer(index = requests.length - 1) {
    const start = requests[index].url.searchParams.get('from');
    const currencies = start ? [start] : ['C', 'D'];
    requests[index].resolve({ok: true, json: async () => ({
      status: 'ok', hour: 3600, amount: 1, total: currencies.length, items: ['C', 'D'],
      groups: currencies.map(currency => ({currency, total: 1})),
      rows: currencies.map(currency => ({path: [currency, 'X', 'Y', currency], ratio: 2, volume: 50})),
    })});
    await new Promise(setImmediate);
  }
  return {field, change, window, requests, answer, apply: () => field('arbFilter').onclick()};
}

test('edited filters hide previous results and become effective only on apply', async () => {
  const {field, change, requests, answer, apply} = screen();
  await answer();
  assert.deepEqual(field('arbResults').children.filter(child => child.tag === 'h3').map(child => child.textContent),
    ['C', 'D']);
  const filters = [
    ['arbStart', 'C', 'from'], ['arbSort', 'stability', 'sort'], ['arbLimit', '50', 'limit'],
    ['arbWindow', '4', 'window'], ['arbReturn', '10', 'return'], ['arbMultiple', '5', 'multiple'],
    ['arbAmount', '3', 'amount', 'oninput'], ['arbVolume', '25', 'volume', 'oninput'],
    ['arbStability', '2', 'stability', 'oninput'],
  ];
  for (const [id, value, parameter, event = 'onchange'] of filters) {
    const before = requests.length;
    change(id, value, event);
    assert.equal(field('arbResults').hidden, true, id);
    assert.match(field('arbPending').textContent, /已變更/, id);
    assert.equal(requests.length, before, id);
    const applied = apply();
    assert.equal(requests.at(-1).url.searchParams.get(parameter), value, id);
    await answer();
    await applied;
    assert.equal(field('arbResults').hidden, false, id);
    assert.equal(field('arbPending').hidden, true, id);
  }
});

test('invalid and racing filter edits cannot restore stale results', async () => {
  const {field, change, window, requests, answer, apply} = screen();
  for (const preset of ['arbReturn', 'arbMultiple']) {
    change(preset, 'custom', 'onchange');
    assert.match(field('arbPending').textContent, /無效/);
    const before = requests.length;
    await apply();
    assert.equal(requests.length, before);
    assert.equal(field('arbResults').hidden, true);
    change(preset + 'Custom', '10', 'oninput');
    assert.match(field('arbPending').textContent, /已變更/);
  }
  await answer(0);
  assert.equal(field('arbResults').hidden, true);
  const applied = apply();
  change('arbAmount', '', 'oninput');
  window.exchangeContext('poe1', 'Fixture', 7200);
  assert.equal(requests.length, 2);
  await answer();
  await applied;
  assert.equal(field('arbResults').hidden, true);
  assert.match(field('arbPending').textContent, /無效/);
  assert.equal(field('arbStatus').textContent, '');
});

test('switching scope hides the route and manual quote before new data arrives', async () => {
  const {field, window, requests, answer, apply} = screen();
  await answer();
  field('arbManual').hidden = false;
  field('arbManualResult').textContent = 'previous league';
  window.clearExchangeScope();
  assert.equal(field('arbResults').hidden, true);
  assert.equal(field('arbManual').hidden, true);
  assert.equal(field('arbManualResult').textContent, '');
  await apply();
  assert.equal(requests.length, 1);
  window.exchangeContext('poe2', 'Another League', 7200);
  assert.equal(requests.at(-1).url.searchParams.get('realm'), 'poe2');
  assert.equal(requests.at(-1).url.searchParams.get('league'), 'Another League');
  await answer();
  assert.equal(field('arbResults').hidden, false);
});
