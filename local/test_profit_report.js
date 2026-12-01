'use strict';

const assert = require('node:assert/strict');
const {test} = require('node:test');
const {build} = require('./profit_report');

function interval({id, at, seconds, net = null, state, maps = 0, quote = 'C'}) {
  return {
    id, ts: Date.parse(at) / 1000, seconds, maps, quote, strategy: 'T17', scope: '通貨',
    scope_key: JSON.stringify(['通貨', ['chaos'], []]), valuation: {state, net},
  };
}

test('mixed profitable and unknown intervals count all effective time', () => {
  const rows = [
    interval({id: 1, at: '2026-12-01T02:00:00Z', seconds: 1800, net: 200, state: 'farming', maps: 2}),
    interval({id: 2, at: '2026-12-01T02:15:00Z', seconds: 900, state: 'unclassified'}),
    interval({id: 3, at: '2026-12-01T02:30:00Z', seconds: 900, state: 'incomplete'}),
    interval({id: 4, at: '2026-12-01T03:00:00Z', seconds: 1800, net: 0, state: 'farming'}),
    interval({id: 5, at: '2026-12-01T03:20:00Z', seconds: 600, state: 'discarded'}),
    interval({id: 6, at: '2026-12-01T03:21:00Z', seconds: 100, net: 80, state: 'farming', quote: 'D'}),
  ];
  const pending = interval({id: null, at: '2026-12-01T03:30:00Z', seconds: 600, state: 'unsnapped'});
  const result = build(rows, pending, 'C', 'Asia/Taipei');
  for (const report of [result.daily[0], result.strategies[0], result.totals]) {
    assert.equal(report.seconds, 6600);
    assert.equal(report.known, 3600);
    assert.equal(report.seconds - report.known, 3000);
    assert.equal(report.amount, 200);
    assert.equal(report.amount * 3600 / report.known, 200);
    assert.equal(report.intervals, 2);
    assert.equal(report.maps, 2);
  }
  assert.equal(result.history.length, 6);
  assert.deepEqual(result.points.map(point => point.slice(1)), [[200, false], [200, true]]);
});

test('a wholly unknown day has coverage but no numeric profit or curve', () => {
  const rows = [interval({id: 1, at: '2026-12-01T16:15:00Z', seconds: 1800, state: 'incomplete'})];
  const result = build(rows, null, 'C', 'Asia/Taipei');
  assert.equal(result.totals.known, 0);
  assert.equal(result.totals.seconds, 1800);
  assert.equal(result.daily[0].amount, null);
  assert.deepEqual(result.points, []);
});

test('cross-midnight interval belongs wholly to the end date in the configured time zone', () => {
  const rows = [
    interval({id: 1, at: '2026-12-01T15:45:00Z', seconds: 600, net: 100, state: 'farming'}),
    interval({id: 2, at: '2026-12-01T16:15:00Z', seconds: 1800, net: 200, state: 'farming'}),
  ];
  const taipei = build(rows, null, 'C', 'Asia/Taipei');
  assert.deepEqual(taipei.daily.map(row => [row.label[0], row.seconds, row.amount]),
    [['2026-12-02', 1800, 200], ['2026-12-01', 600, 100]]);
  const utc = build(rows, null, 'C', 'UTC');
  assert.deepEqual(utc.daily.map(row => [row.label[0], row.seconds, row.amount]),
    [['2026-12-01', 2400, 300]]);
});
