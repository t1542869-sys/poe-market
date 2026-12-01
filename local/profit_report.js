'use strict';

const profitReport = (() => {
  function dayFormatter(timeZone) {
    const format = zone => new Intl.DateTimeFormat('sv-SE', {
      timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit',
    });
    try {
      return format(timeZone);
    } catch {
      return format('Asia/Taipei');
    }
  }

  function summary(label) {
    return {label, seconds: 0, known: 0, maps: 0, amount: null, intervals: 0};
  }

  function add(row, record) {
    row.seconds += record.seconds;
    if (record.valuation.net == null) return;
    row.known += record.seconds;
    row.maps += record.maps;
    row.amount = (row.amount ?? 0) + record.valuation.net;
    row.intervals++;
  }

  function group(groups, key, label, record) {
    if (!groups.has(key)) groups.set(key, summary(label));
    add(groups.get(key), record);
  }

  function build(saved, pending, quote, timeZone) {
    const history = [pending, ...saved].filter(record => record?.quote === quote)
      .sort((a, b) => b.ts - a.ts || (b.id || 0) - (a.id || 0));
    const intervals = history.filter(record => record.seconds > 0);
    const daily = new Map();
    const strategies = new Map();
    const totals = summary([]);
    const dates = dayFormatter(timeZone);
    for (const record of intervals) {
      const day = dates.format(record.ts * 1000);
      add(totals, record);
      group(daily, day, [day], record);
      const scope = JSON.parse(record.scope_key);
      const key = JSON.stringify([scope, record.strategy]);
      group(strategies, key, [record.strategy, record.scope, scope[1].length], record);
    }

    let cumulative = 0;
    let gap = false;
    const points = [];
    for (const record of intervals.reverse()) {
      if (record.valuation.net == null) gap = true;
      else {
        cumulative += record.valuation.net;
        points.push([record.ts, cumulative, gap]);
        gap = false;
      }
    }
    return {history, daily: [...daily.values()], strategies: [...strategies.values()], totals, points};
  }

  return {build};
})();

if (typeof module !== 'undefined') module.exports = profitReport;
