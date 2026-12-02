'use strict';
(() => {
  const hour = 3600;
  const routes = ['overview', 'rates', 'arbitrage'];
  let route, realm, league, contextKey, rates, path, revision = 0;
  let filtersPending = false, scopePending = false, arbItems = [];
  const label = id => ItemNames.label(realm, id);
  const value = id => $(id).value;
  const utc = seconds => new Date(seconds * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  const quantity = number => fmt(number, 6);
  const price = number => number != null && Math.abs(number) < 0.000001 ? number.toPrecision(4) : quantity(number);
  const percentage = number => fmt(number, 4) + '%';
  const order = ids => [...ids].sort((a, b) => label(a).localeCompare(label(b), 'zh-Hant'));
  const clearManualResult = () => { $('arbManualResult').textContent = ''; };

  function namedOptions(id, ids, selected, blank) {
    const query = value(id + 'Search').trim();
    const matches = query ? ItemNames.search(realm, ids, query) : order(ids);
    const choices = selected && !matches.includes(selected) ? [selected, ...matches] : matches;
    options($(id), blank ? ['', ...choices] : choices, selected, key => key ? label(key) : blank);
  }

  function rateRows(data) {
    rates = data;
    const latest = data.history.at(-1);
    $('rateStatus').textContent = (data.status === 'stale' ? '上次快取 ｜ ' : '') +
      utc(data.hour) + (!data.target ? ' ｜ 此聯盟沒有直接成交交易對' :
        latest?.hour !== data.hour ? ' ｜ 此交易對於該時段無資料' :
          latest.rate == null ? ' ｜ 此交易對於該時段零成交' : ' ｜ 顯示該時段直接成交均價');
    namedOptions('rateFrom', data.items, data.source);
    namedOptions('rateTo', data.targets, data.target);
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

  function routeDetail(row, data) {
    const detail = document.createElement('details');
    detail.append(textElement('summary', row.path.map(label).join(' → ')));
    detail.addEventListener('toggle', () => {
      if (!detail.open || detail.children.length > 1) return;
      const currency = label(row.path[0]);
      const volume = row.volume;
      let input = data.amount;
      const legs = document.createElement('table');
      table(legs, ['交換', '每單位兌換', '理論投入', '理論取得', '兩側成交量', '理論本金容量（起始幣）'],
        row.legs.map(([rate, paid, received], index) => {
          const from = label(row.path[index]), to = label(row.path[index + 1]);
          const output = input * rate;
          const cells = [
            from + ' → ' + to, price(rate) + ' ' + to, quantity(input), quantity(output),
            fmt(paid, 0) + ' ' + from + '／' + fmt(received, 0) + ' ' + to,
            quantity(row.normalized[index]) + ' ' + currency + (row.normalized[index] === volume ? '（瓶頸）' : ''),
          ];
          input = output;
          return cells;
        }));
      const history = [1, 4, 24].map(hours => {
        const {trades, zero, missing} = row.continuity[hours];
        return hours + 'h：有成交 ' + trades + '／確認零成交 ' + zero + '／未回報或缺資料 ' + missing;
      });
      detail.append(textElement('p', utc(data.hour) + ' ｜ 起始幣 ' + currency + ' ｜ 本金是瓶頸成交量的 ' +
        percentage(data.amount / volume * 100)), legs, textElement('p', history.join(' ｜ ')),
        textElement('p', '匯率波動為前三個小時各段匯率相對本時段的最大偏差。'));
      detail.append(textElement('p', data.multiple > 0 ?
        '按 ' + fmt(data.multiple) + ' 倍門檻的篩選本金上限 ' + fmt(Math.floor(volume / data.multiple), 0) + ' ' + currency :
        '目前未設定成交量倍數。'));
      detail.append(routeHistoryPanel(row, data));
    });
    return detail;
  }

  function routeHistoryPanel(row, data) {
    const panel = document.createElement('details');
    panel.append(textElement('summary', '查看此路徑過去 24 小時'));
    const body = document.createElement('div');
    panel.append(body);
    let loaded = false;
    const scope = {realm, league};
    panel.addEventListener('toggle', async () => {
      if (!panel.open || loaded) return;
      loaded = true;
      const request = revision;
      const current = () => request === revision && panel.isConnected && !filtersPending;
      body.textContent = '讀取路徑歷史…';
      try {
        const query = new URLSearchParams({...scope, mode: 'route_history', path: JSON.stringify(row.path), end: data.hour});
        const response = await fetch('/exchange?' + query), report = await response.json();
        if (!current()) {
          loaded = false;
          return;
        }
        if (!response.ok) throw Error(report.error || '路徑歷史讀取失敗');
        const qualify = point => point.state === 'trades' && point.ratio > 1 + 1e-10 &&
          (point.ratio - 1) * 100 + 1e-8 >= data.minimum_return && point.volume >= data.minimum_volume;
        const available = report.rows.filter(point => point.state === 'trades').length;
        const matched = report.rows.filter(qualify).length;
        const consecutive = report.rows.some((point, i) => i > 0 && qualify(point) && qualify(report.rows[i - 1]));
        const summary = matched === 0 ? '未達條件' : matched === 1 ? '窗口內僅一次' :
          consecutive ? '有連續時段達標' : '多次出現但未連續';
        body.textContent = summary + ' ｜ 價差及本金門檻達標 ' + matched + '／' + available +
          ' 個三段皆有成交的小時。這是回看目前路徑的歷史觀察，實際成交仍須核對遊戲內報價。';
        const grid = document.createElement('table');
        table(grid, ['資料時間', '狀態', '理論收益率', '瓶頸（起始幣）', '價差及本金門檻'],
          report.rows.slice().reverse().map(point => [
            utc(point.hour), ({trades:'三段有成交', zero_trades:'至少一段零成交',
              unreported:'至少一段未回報', missing:'缺檔'})[point.state],
            point.ratio == null ? '未知' : percentage((point.ratio - 1) * 100),
            point.volume == null ? '未知' : quantity(point.volume) + ' ' + label(row.path[0]),
            point.state !== 'trades' ? '未知' : qualify(point) ? '達標' : '未達',
          ]));
        body.append(grid);
      } catch (error) {
        if (current()) body.textContent = error.message;
        loaded = false;
      }
    });
    return panel;
  }

  function arbitrationRows(data) {
    const container = $('arbResults');
    container.replaceChildren();
    for (const group of data.groups) {
      const currency = label(group.currency);
      const rows = data.rows.filter(row => row.path[0] === group.currency);
      container.append(textElement('h3', currency));
      container.append(textElement('p', '本金 ' + fmt(data.amount, 0) + ' ' + currency +
        ' ｜ 符合 ' + group.total + ' 筆 ｜ 顯示 ' + rows.length + ' 筆'));
      if (!rows.length) continue;
      const scroll = document.createElement('div');
      scroll.className = 'scroll';
      const grid = document.createElement('table');
      table(grid, ['交換順序與路徑詳情', '理論收益（起始幣）', '收益率', '瓶頸成交量',
        '成交量／本金', '最大匯率波動', '即時報價'], rows.map(row => {
        const recalculate = textElement('button', '輸入報價');
        recalculate.onclick = () => manual(row.path);
        return [routeDetail(row, data), quantity(data.amount * (row.ratio - 1)),
          percentage((row.ratio - 1) * 100), quantity(row.volume) + ' ' + currency,
          fmt(row.volume / data.amount, 2) + ' 倍', row.stability == null ? '樣本不足' : percentage(row.stability),
          recalculate];
      }));
      scroll.append(grid);
      container.append(scroll);
    }
    container.hidden = false;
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
        leftovers.push('第 ' + (index + 1) + ' 段 ' + leftover.toLocaleString() + ' ' + label(path[index]));
        amount = amount / paid * received;
      }
      const net = amount + unusedStart - original;
      const gold = value('arbGold') === '' ? '未填寫' : integer(value('arbGold'), 0n).toLocaleString();
      $('arbManualResult').textContent = '收回 ' + amount.toLocaleString() + ' ' + label(path[0]) +
        ' ｜ 起始幣期末合計 ' + (amount + unusedStart).toLocaleString() +
        ' ｜ 淨收益 ' + net.toLocaleString() + '（' + percentage(Number(net) / Number(original) * 100) + '）' +
        ' ｜ 剩餘 ' + leftovers.join('、') + ' ｜ 金幣成本 ' + gold;
    } catch (error) {
      $('arbManualResult').textContent = error.message;
    }
  };

  const preset = id => value(id) === 'custom' ? value(id + 'Custom') : value(id);
  const customPresets = ['arbReturn', 'arbMultiple'];

  function validFilters() {
    return /^[0-9]{1,12}$/.test(value('arbAmount')) &&
      ['arbAmount', 'arbVolume', 'arbStability'].every(id => $(id).checkValidity()) &&
      customPresets.every(id => value(id) !== 'custom' ||
        (value(id + 'Custom') && $(id + 'Custom').checkValidity()));
  }

  function markFiltersPending(event) {
    revision++;
    filtersPending = true;
    $('arbResults').hidden = true;
    $('arbStatus').textContent = '';
    $('arbPending').textContent = validFilters() ? '篩選條件已變更，請套用篩選。' :
      '篩選條件無效，請修正後再套用。';
    $('arbPending').hidden = false;
    clearManualResult();
    if (event?.target.id === 'arbStart') $('arbManual').hidden = true;
  }

  async function refresh(event) {
    if (!routes.includes(route) || document.hidden || !realm || scopePending) return;
    const request = ++revision;
    const selected = route;
    const params = {realm, league};
    if (route === 'overview') params.mode = 'summary';
    if (route === 'rates') {
      Object.assign(params, {mode: 'rates', from: value('rateFrom'), to: event?.target.id === 'rateFrom' ? '' : value('rateTo')});
    } else if (route === 'arbitrage') {
      if (!validFilters()) {
        markFiltersPending();
        return;
      }
      filtersPending = false;
      Object.assign(params, {from: value('arbStart'), return: preset('arbReturn'), volume: value('arbVolume'),
        amount: value('arbAmount'), multiple: preset('arbMultiple'), window: value('arbWindow'),
        stability: value('arbStability'), sort: value('arbSort'), limit: value('arbLimit')});
      $('arbPending').hidden = true;
      $('arbResults').hidden = true;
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
          rates = null;
          for (const id of ['rateFrom', 'rateTo', 'rateChart', 'rateHistory']) $(id).replaceChildren();
        }
        return;
      }
      status.textContent = utc(data.hour) + ' ｜ ' + data.total + ' 條歷史理論路徑';
      if (route === 'overview') {
        status.textContent = utc(data.hour) + ' ｜ 各組本金 1、瓶頸至少 20 倍 ｜ ' +
          data.groups.map(group => label(group.currency) + ' ' + group.total + ' 筆' +
            (group.best == null ? '' : '，最高 ' + percentage((group.best - 1) * 100))).join(' ／ ');
      } else {
        arbItems = data.items;
        namedOptions('arbStart', arbItems, value('arbStart'), '混沌石與神聖石');
        arbitrationRows(data);
      }
    } catch (error) {
      if (request === revision) status.textContent = error.message;
    }
  }

  $('rateFromSearch').oninput = () => {
    if (rates) namedOptions('rateFrom', rates.items, value('rateFrom'));
  };
  $('rateToSearch').oninput = () => {
    if (rates) namedOptions('rateTo', rates.targets, value('rateTo'));
  };
  $('arbStartSearch').oninput = () => {
    namedOptions('arbStart', arbItems, value('arbStart'), '混沌石與神聖石');
  };
  $('rateFrom').onchange = $('rateTo').onchange = refresh;
  $('arbFilter').onclick = refresh;
  for (const id of ['arbStart', 'arbSort', 'arbLimit', 'arbWindow']) $(id).onchange = markFiltersPending;
  for (const id of ['arbAmount', 'arbVolume', 'arbStability', 'arbReturnCustom', 'arbMultipleCustom']) {
    $(id).oninput = markFiltersPending;
  }
  for (const id of customPresets) {
    $(id).onchange = event => {
      $(id + 'CustomLabel').hidden = value(id) !== 'custom';
      markFiltersPending(event);
    };
  }
  $('arbLegs').oninput = $('arbGold').oninput = clearManualResult;
  window.clearExchangeScope = () => {
    revision++;
    scopePending = true;
    contextKey = '';
    $('arbResults').hidden = true;
    $('arbManual').hidden = true;
    clearManualResult();
    for (const id of ['arbStatus', 'rateStatus', 'overviewArbitrage', 'rateHistory', 'rateChart']) {
      $(id).replaceChildren();
    }
  };
  window.showExchangePage = next => {
    route = next;
    revision++;
    contextKey = '';
    $('exchangeRates').hidden = route !== 'rates';
    $('exchangeArbitrage').hidden = route !== 'arbitrage';
  };
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !scopePending && d.realm) window.exchangeContext(d.realm, d.league, d.market_feed.latest_hour);
  });
  window.exchangeContext = (game, season, latest) => {
    const key = JSON.stringify([game, season, latest, Math.floor(Date.now() / (hour * 1000))]);
    if (key === contextKey || !routes.includes(route) || document.hidden) return;
    contextKey = key;
    if (realm !== game || league !== season) {
      for (const id of ['rateFrom', 'rateTo', 'rateChart', 'rateHistory', 'arbResults']) $(id).replaceChildren();
      for (const id of ['rateFromSearch', 'rateToSearch', 'arbStartSearch', 'arbStart']) $(id).value = '';
      options($('arbStart'), [''], '', () => '混沌石與神聖石');
      $('arbManual').hidden = true;
      $('arbResults').hidden = true;
      rates = null;
      arbItems = [];
    }
    realm = game;
    league = season;
    scopePending = false;
    if (route !== 'arbitrage' || !filtersPending) refresh();
  };
})();
