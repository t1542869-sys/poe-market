'use strict';
(() => {
  const hour = 3600;
  const routes = ['overview', 'rates', 'arbitrage'];
  let route, realm, league, contextKey, result, path, revision = 0;
  const label = id => ItemNames.label(realm, id);
  const value = id => $(id).value;
  const utc = seconds => new Date(seconds * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  const quantity = number => fmt(number, 6);
  const price = number => number != null && Math.abs(number) < 0.000001 ? number.toPrecision(4) : quantity(number);
  const percentage = number => fmt(number, 4) + '%';
  const order = ids => [...ids].sort((a, b) => label(a).localeCompare(label(b), 'zh-Hant'));
  const clearManualResult = () => { $('arbManualResult').textContent = ''; };

  function rateRows(data) {
    const latest = data.history.at(-1);
    $('rateStatus').textContent = (data.status === 'stale' ? '上次快取 ｜ ' : '') +
      utc(data.hour) + (!data.target ? ' ｜ 此聯盟沒有直接成交交易對' :
        latest?.hour !== data.hour ? ' ｜ 此交易對於該時段無資料' :
          latest.rate == null ? ' ｜ 此交易對於該時段零成交' : ' ｜ 顯示該時段直接成交均價');
    options($('rateFrom'), order(data.items), data.source, label);
    options($('rateTo'), order(data.targets), data.target, label);
    const source = data.source ? label(data.source) : '支付通貨';
    const target = data.target ? label(data.target) : '取得通貨';
    table('rateHistory', ['時間', target + '／' + source, source + '／' + target, source + ' 成交量', target + ' 成交量'],
      data.history.slice().reverse().map(row => [
        utc(row.hour), price(row.rate), price(row.rate == null ? null : 1 / row.rate),
        fmt(row.units, 0), fmt(row.received, 0),
      ]));
    chart('rateChart', target + '／' + source, data.history.filter(row => row.rate != null)
      .map(row => [row.hour, row.rate]), hour, utc);
  }

  function arbitrationRows() {
    const amount = Number(value('arbAmount'));
    const valid = Number.isInteger(amount) && amount > 0 && amount <= 1_000_000_000;
    table('arbResults', ['交換順序', '理論收益（起始幣）', '收益率', '成交量（起始幣）', '最大匯率波動', '各段成交量', '即時報價'],
      (result?.rows || []).map(row => {
        const recalculate = textElement('button', '輸入報價');
        recalculate.onclick = () => manual(row.path);
        return [row.path.map(label).join(' → '), valid ? quantity(amount * (row.ratio - 1)) : '—',
          percentage((row.ratio - 1) * 100), quantity(row.volume), row.stability == null ? '樣本不足' : percentage(row.stability),
          row.legs.map((leg, i) => fmt(leg[1], 0) + ' ' + label(row.path[i]) + '／' +
            fmt(leg[2], 0) + ' ' + label(row.path[i + 1])).join(' → '), recalculate];
      }));
  }

  function manual(selected) {
    path = selected;
    $('arbManual').hidden = false;
    clearManualResult();
    $('arbGold').value = '';
    $('arbLegs').replaceChildren(...selected.slice(0, -1).map((id, index) => {
      const group = document.createElement('div');
      for (const [title, currency] of [['支付', id], ['取得', selected[index + 1]]]) {
        const field = textElement('label', title + ' ' + label(currency));
        field.append(Object.assign(document.createElement('input'), {type: 'number', min: '1', step: '1', required: true}));
        group.append(field);
      }
      return group;
    }));
  }

  function integer(raw, minimum) {
    if (!/^[0-9]{1,12}$/.test(raw) || BigInt(raw) < minimum) throw Error('請填合理的整數數量及金幣');
    return BigInt(raw);
  }

  $('arbRecalculate').onclick = () => {
    try {
      const original = integer(value('arbAmount'), 1n);
      if (original > 1_000_000_000n) throw Error('投入數量最多為十億');
      let amount = original, unusedStart = 0n;
      const leftovers = [];
      const fields = [...$('arbLegs').querySelectorAll('input')];
      for (let index = 0; index < 3; index++) {
        const paid = integer(fields[2 * index].value, 1n);
        const received = integer(fields[2 * index + 1].value, 1n);
        const leftover = amount % paid;
        if (index === 0) unusedStart = leftover;
        else if (leftover > 0n) leftovers.push(leftover.toLocaleString() + ' ' + label(path[index]));
        amount = amount / paid * received;
      }
      const net = amount + unusedStart - original;
      const gold = value('arbGold') === '' ? '未填寫' : integer(value('arbGold'), 0n).toLocaleString();
      $('arbManualResult').textContent = '收回 ' + amount.toLocaleString() + ' ' + label(path[0]) +
        ' ｜ 起始幣未用 ' + unusedStart.toLocaleString() + ' ｜ 起始幣淨變動 ' + net.toLocaleString() +
        ' ｜ 其他剩餘 ' + (leftovers.join('、') || '無') + ' ｜ 金幣成本 ' + gold;
    } catch (error) {
      $('arbManualResult').textContent = error.message;
    }
  };

  async function refresh(event) {
    if (!routes.includes(route) || document.hidden || !realm) return;
    const request = ++revision;
    const selected = route;
    const params = {realm, league};
    if (route === 'overview') params.mode = 'summary';
    if (route === 'rates') {
      Object.assign(params, {mode: 'rates', from: value('rateFrom'), to: event?.target.id === 'rateFrom' ? '' : value('rateTo')});
    } else if (route === 'arbitrage') {
      Object.assign(params, {from: value('arbStart'), return: value('arbReturn'), volume: value('arbVolume'), sort: value('arbSort')});
      result = null;
      $('arbResults').replaceChildren();
      $('arbManual').hidden = true;
    }
    const status = $(route === 'rates' ? 'rateStatus' : route === 'arbitrage' ? 'arbStatus' : 'overviewArbitrage');
    status.textContent = '讀取本機行情中';
    try {
      const response = await fetch('/exchange?' + new URLSearchParams(params));
      const data = await response.json();
      if (request !== revision || route !== selected) return;
      if (!response.ok) throw Error(data.error || '本機匯率無法讀取');
      if (route === 'rates' && data.items) {
        rateRows(data);
        return;
      }
      if (data.status !== 'ok') {
        status.textContent = '缺少最近完整小時資料，等待 ' + utc(data.expected) + ' GGG 行情。';
        if (route === 'rates') {
          for (const id of ['rateFrom', 'rateTo', 'rateChart', 'rateHistory']) $(id).replaceChildren();
        }
        if (route === 'arbitrage') {
          result = null;
          arbitrationRows();
          $('arbManual').hidden = true;
        }
        return;
      }
      status.textContent = utc(data.hour) + ' ｜ ' + data.total + ' 條歷史理論路徑';
      if (route === 'overview') {
        if (data.best != null) status.textContent += ' ｜ 最高理論收益率 ' + percentage((data.best - 1) * 100);
      } else {
        result = data;
        status.textContent += ' ｜ 顯示前 ' + data.rows.length + ' 筆';
        options($('arbStart'), ['', ...order(data.items)], value('arbStart'), id => id ? label(id) : '混沌石與神聖石');
        arbitrationRows();
        $('arbManual').hidden = true;
      }
    } catch (error) {
      if (request === revision) status.textContent = error.message;
    }
  }

  $('rateFrom').onchange = $('rateTo').onchange = refresh;
  $('arbStart').onchange = $('arbSort').onchange = $('arbFilter').onclick = refresh;
  $('arbAmount').oninput = () => {
    clearManualResult();
    arbitrationRows();
  };
  $('arbLegs').oninput = $('arbGold').oninput = clearManualResult;
  window.showExchangePage = next => {
    route = next;
    revision++;
    contextKey = '';
    $('exchangeRates').hidden = route !== 'rates';
    $('exchangeArbitrage').hidden = route !== 'arbitrage';
  };
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && d.realm) window.exchangeContext(d.realm, d.league, d.market_feed.latest_hour);
  });
  window.exchangeContext = (game, season, latest) => {
    const key = JSON.stringify([game, season, latest, Math.floor(Date.now() / (hour * 1000))]);
    if (key === contextKey || !routes.includes(route) || document.hidden) return;
    contextKey = key;
    if (realm !== game || league !== season) {
      for (const id of ['rateFrom', 'rateTo', 'rateChart', 'rateHistory', 'arbResults']) $(id).replaceChildren();
      $('arbStart').value = '';
      $('arbManual').hidden = true;
      result = null;
    }
    realm = game;
    league = season;
    refresh();
  };
})();
