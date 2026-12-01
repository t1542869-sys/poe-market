'use strict';

(() => {
  const state = {
    realm: '', league: '', data: null, sessionKey: '', csv: null,
    snapshotKey: null, savingSnapshot: false, tradeKey: null, review: null, version: 0,
  };
  const sources = {manual: '手動', csv: 'CSV', auto: '自動（GGG 倉庫）', exilence: 'Exilence CE（本機）', unsaved: '未快照'};
  const classifications = {
    baseline: '期初基準', incomplete: '數量或估價缺失', unclassified: '未分類資產變動', farming: '已核對刷圖收益',
    unsnapped: '待快照・未統計', discarded: '已結束・尾段未統計', unbaselined: '已結束・無期初快照',
  };
  const flowKinds = {in: '範圍外轉入', out: '轉往範圍外', inside_cost: '範圍內消耗',
    outside_cost: '範圍外支付成本', internal: '範圍內移轉'};
  const tradeKinds = {sale: '出售', buy: '買入', exchange: '換幣'};
  const show = (id, visible) => { $(id).hidden = !visible; };
  const message = text => { $('pMessage').textContent = text; };
  const context = () => ({realm: state.realm, league: state.league});
  const itemName = item => ItemNames.label(state.realm, item);
  const drawValue = (value, unit) => value == null ? '—' : fmt(value, 4) + ' ' + unit;
  const key = () => crypto.randomUUID();
  const mappingReasons = {
    reference_missing: '未匯入身分參照', unknown_name: '參照沒有相同名稱', variant_evidence: '變體欄位無法確認',
    unknown_art: '快照未提供可核對的圖示路徑', art_mismatch: '圖示路徑與參照不符',
    ambiguous: '同名且共用圖示', unsupported_class: '道具類別或框型無法確認',
    conflicting_mapping: '本機對照衝突', multiple_definitions: '多個快照定義對到同一個 ID',
  };
  const mappingText = mapping => '快照辨識 ' + mapping.matched + '／' + mapping.total + ' 個道具定義' +
    Object.entries(mapping.reasons).map(([reason,count]) => ' ／ ' + (mappingReasons[reason] || reason) + ' ' + count).join('');
  const question = extra => new URLSearchParams({...context(), ...extra});
  const zone = () => state.data?.timezone || 'Asia/Taipei';

  function timeAt(ts) {
    if (ts == null) return '—';
    const date = new Date(ts * 1000);
    try {
      return date.toLocaleString('zh-TW', {timeZone: zone()});
    } catch {
      return date.toLocaleString('zh-TW', {timeZone: 'Asia/Taipei'});
    }
  }

  async function fetchJson(path, options) {
    const res = await fetch(path, options);
    const result = await res.json();
    if (!res.ok) throw Error(result.error);
    return result;
  }

  async function send(action, fields) {
    if (!state.data) throw Error('請先選擇遊戲與聯盟');
    return fetchJson('/profit/' + action, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-CSRF-Token': state.data.csrf},
      body: JSON.stringify({...context(), ...fields}),
    });
  }

  function bind(id, action) {
    $(id).onclick = async () => {
      $(id).disabled = true;
      try {
        await action();
      } catch (error) {
        message(error.message);
      } finally {
        $(id).disabled = false;
      }
    };
  }

  let loadedReports = '';
  let insightsVersion = 0;
  let insightsKey = '';
  const page = () => document.documentElement.dataset.page;
  const visible = () => page() === 'profit' && !document.hidden;
  let clockFetched = 0;
  async function refresh(full = true) {
    if (!visible()) return;
    const version = ++state.version;
    try {
      const data = await fetchJson('/profit?' + question(full ? {} : {history: 0}));
      if (version !== state.version || !visible()) return;
      if (!full && [data.session?.id, data.session?.last_snapshot_id].join('/') !==
          [state.data?.session?.id, state.data?.session?.last_snapshot_id].join('/')) {
        return refresh();
      }
      if (!full && data.session && state.data?.session) data.session.previous = state.data.session.previous;
      clockFetched = Date.now();
      if (full && state.data) {
        for (const key of ['history', 'trades']) {
          const ids = new Set(data[key].map(record => record.id ?? 'tail-' + record.session_id));
          const older = (state.data[key] || []).filter(record => !ids.has(record.id ?? 'tail-' + record.session_id));
          if (older.length && state.data[key].length > 100) {
            data[key].push(...older);
            const cursor = key === 'history' ? 'next_history' : 'next_trade';
            data[cursor] = state.data[cursor];
          }
        }
      }
      state.data = {...state.data, ...data};
      renderSession();
      const reportVersion = JSON.stringify([data.timezone, state.data.history, state.data.trades, data.pending]);
      if (reportVersion !== loadedReports) {
        loadedReports = reportVersion;
        renderReports();
      }
    } catch (error) {
      if (version === state.version) message(error.message);
    }
  }

  async function refreshSettings() {
    if (page() !== 'settings' || document.hidden) return;
    const version = ++state.version;
    show('pOAuth', state.realm === 'poe1');
    show('pExilenceSetup', state.realm === 'poe1' && !!state.league);
    show('manualStashSettings', state.realm === 'poe2');
    if (state.realm !== 'poe1') return;
    try {
      const data = await fetchJson('/profit?' + question({settings: 1}));
      if (version !== state.version || page() !== 'settings') return;
      state.data = {...state.data, ...data};
      renderStashSettings(data);
    } catch (error) {
      if (version === state.version && page() === 'settings') message(error.message);
    }
  }

  window.loadProfit = (realm, league, target) => {
    if (target !== 'profit' && target !== 'settings') {
      state.version++;
      return;
    }
    if ($('pItemPicker').dataset.realm !== realm) {
      $('pItemSearch').value = '';
      $('pItemPicker').dataset.realm = realm;
    }
    if (state.realm === realm && state.league === league) {
      if (target === 'settings') refreshSettings();
      else {
        updatePickers();
        refresh();
      }
      return;
    }
    state.version++;
    Object.assign(state, {realm, league, data: null, csv: null, snapshotKey: null, tradeKey: null, review: null,
      setupApplied: false});
    $('pContext').textContent = (realm === 'poe2' ? 'PoE2' : 'PoE1') + ' ／ ' + (league || '請先輸入聯盟並切換');
    $('pTabs').replaceChildren();
    $('pFromExilence').checked = false;
    $('pExilenceAck').checked = false;
    $('pRawItems').open = realm === 'poe1';
    if (target === 'profit') updatePickers();
    show('pExilenceScope', false);
    show('pDetail', false);
    show('pActive', false);
    show('pNew', false);
    show('pOAuth', realm === 'poe1');
    for (const id of ['pCoverage', 'pCurve', 'pDaily', 'pHistory', 'pTrades', 'pRealized', 'pLatest']) {
      $(id).replaceChildren();
    }
    invalidateInsights();
    loadedReports = '';
    message('');
    if (target === 'settings') refreshSettings();
    else refresh();
  };

  function resetSnapshotDraft() {
    state.csv = null;
    state.csvReading = null;
    state.snapshotKey = null;
    $('pFile').value = '';
    $('pCsvSelected').textContent = 'CSV 欄位為 item,quantity，可加 price';
    $('pReviewed').checked = false;
    $('pMaps').value = 0;
    $('pFlows').replaceChildren();
    show('pQuantities', true);
    $('pQuantities').querySelectorAll('input').forEach(input => { input.value = ''; });
  }

  function itemPool() {
    return [...ItemNames.ids(state.realm), ...(d.market || []).map(row => row.item)];
  }

  function updatePickers() {
    for (const [picker, input] of [['pItemPicker', 'pItemSearch'], ['pSessionItemPicker', 'pSessionItemSearch']]) {
      const el = $(picker);
      options(el, ItemNames.search(state.realm, itemPool(), $(input).value), el.value, itemName);
      for (const option of el.options) option.title = option.value;
    }
  }

  function normalizedItem(token) {
    const raw = token.split('|')[0].trim();
    return ItemNames.coinId(raw);
  }

  function draftItems() {
    const raw = $('pItems');
    $('pDraftItems').replaceChildren(...raw.value.split('\n').filter(line => line.trim()).map(line => {
      const ident = normalizedItem(line);
      const button = textElement('button', itemName(ident) + ' ×');
      button.setAttribute('aria-label', '移除 ' + itemName(ident));
      button.onclick = () => {
        raw.value = raw.value.split('\n').filter(entry => entry !== line).join('\n');
        draftItems();
      };
      return button;
    }));
  }

  function addQuantity(item, session) {
    if (Array.from($('pQuantities').rows).some(row => row.dataset.item === item)) return;
    const row = $('pQuantities').insertRow();
    row.dataset.item = item;
    row.insertCell().textContent = itemName(item);
    for (const [label, step] of [['數量', '1'], ['人工單價', 'any']]) {
      const input = Object.assign(document.createElement('input'), {type: 'number', min: '0', step});
      input.setAttribute('aria-label', itemName(item) + ' ' + label);
      row.insertCell().append(input);
    }
    row.cells[2].append(textElement('small', ''));
    if (session.item_mode === 'editable') {
      const remove = textElement('button', '移除');
      remove.setAttribute('aria-label', '從快照移除 ' + itemName(item));
      remove.onclick = () => row.remove();
      row.insertCell().append(remove);
    }
  }

  async function showPrices(items, session) {
    if (!items.length) return;
    const result = await send('price', {items, quote: session.quote});
    if (state.data?.session?.id !== session.id) return;
    for (const row of $('pQuantities').rows) {
      const price = result.prices[row.dataset.item];
      if (!price) continue;
      const input = row.cells[2].querySelector('input');
      row.cells[2].querySelector('small').textContent = price.value == null ? ' 缺行情，可人工估價' :
        ' ' + fmt(price.value, 6) + ' ' + session.quote +
        (price.source === 'quote' ? '（計價單位）' : price.legs.length > 1 ? '（GGG 折算）' : '（GGG 成交）');
      input.disabled = price.value != null;
    }
  }

  function showStashInventory() {
    const container = $('pStashInventory');
    const session = state.data?.session;
    if (!container.open || !session?.exilence_scope) return;
    const entries = Object.entries(session.previous || {});
    const tableNode = document.createElement('table');
    table(tableNode, ['道具', '最近數量'], entries.slice(0, 100).map(([id,r]) =>
      [itemName(id), r.units == null ? '未知' : fmt(r.units, 0)]));
    $('pStashInventoryRows').replaceChildren(tableNode);
    if (entries.length > 100) $('pStashInventoryRows').append(textElement('p', '此處顯示前 100 筆，完整數量可在快照明細核對。'));
  }

  function renderStashSettings(data) {
    const oauth = data.stash;
    const status = oauth.connected ? 'PoE1 已授權（權杖僅存於本次執行的記憶體）' :
      oauth.configured ? '尚未授權。請在 GGG 官網確認授權範圍。' :
        '待設定本專案獲 GGG 核准的公開 client_id，目前可使用手動或 CSV。';
    $('pConnect').disabled = !oauth.configured || oauth.connected || oauth.retry_at * 1000 > Date.now();
    $('pLogout').disabled = !oauth.configured;
    $('pOAuthState').textContent = status + (oauth.retry_at * 1000 > Date.now() ? ' 暫停至 ' + timeAt(oauth.retry_at) : '');
    show('pExilenceSetup', state.realm === 'poe1' && !!state.league);
    $('pExilenceStatus').textContent = data.exilence_status || '可在此選擇本機 PoE1 設定檔與倉庫頁。';
    show('pExilenceCheckMapping', data.exilence);
  }

  function renderSession() {
    const data = state.data;
    const session = data.session;
    const sessionKey = JSON.stringify([state.realm, state.league, session?.id, session?.phase, session?.item_mode === 'editable' ? Object.keys(session.items) : []]);
    const oauth = data.stash;
    if (document.activeElement !== $('pZone')) $('pZone').value = data.timezone;
    show('pStashChoices', state.realm === 'poe1' && oauth.connected);
    show('pExilenceSettingsLink', state.realm === 'poe1');
    show('pExilenceChoice', data.exilence);
    $('pExilenceConnection').textContent = state.realm === 'poe1' ?
      (data.exilence ? '倉庫來源 Exilence CE 本機唯讀・已設定' : '倉庫來源 Exilence CE 本機唯讀・尚未啟用') +
      (data.exilence_status ? ' ｜ ' + data.exilence_status : '') : '倉庫來源 手動／CSV';
    show('pItemEntry', !data.exilence || !$('pFromExilence').checked);
    show('pNew', !session);
    show('pActive', !!session);
    const latest = session?.latest || data.latest;
    const activeState = session ? session.state === 'paused' ? '已暫停' : '統計中' : '尚無進行中的場次';
    $('pLatest').textContent = [
      activeState,
      latest ? '最近快照 ' + timeAt(latest.ts) + ' ／ ' + sources[latest.source] +
        ' ／ ' + (latest.complete ? '數量完整' : '數量有缺漏') +
        (latest.exilence_mapping ? ' ／ ' + mappingText(latest.exilence_mapping) :
          latest.unmapped ? ' ／ 未識別 ' + latest.unmapped + ' 種' : '') +
        (latest.operated_at == null ? '' : ' ／ 操作 ' + timeAt(latest.operated_at) +
          ' ／ 操作時間差 ' + (latest.operated_at - latest.ts) + ' 秒') :
        '尚未儲存快照',
    ].join(' ｜ ');
    if (!state.setupApplied) {
      state.setupApplied = true;
      const setup = data.setup;
      $('pStrategy').value = setup?.strategy ?? '';
      $('pScope').value = setup?.scope ?? '';
      $('pItems').value = setup?.item_mode === 'stash' ? 'C\nD' : (setup?.items ?? 'C\nD');
      if (data.exilence && setup?.item_mode === 'stash') {
        $('pFromExilence').checked = true;
        show('pItemEntry', false);
      }
      $('pCoin').value = setup?.quote ?? 'C';
      $('pCadence').value = setup?.cadence ?? 30;
      draftItems();
    }
    if (sessionKey !== state.sessionKey) {
      state.sessionKey = sessionKey;
      resetSnapshotDraft();
      show('pFinishPanel', false);
      if (session) {
        $('pReportCoin').value = session.quote;
        loadedReports = '';
        $('pQuantities').replaceChildren();
        if (!session.exilence_scope) {
          const ids = Object.keys(session.items);
          for (const item of ids) addQuantity(item, session);
          if (session.item_mode === 'editable') showPrices(ids, session).catch(error => message(error.message));
        }
      }
    }
    if (!session) return;
    const running = session.state === 'running';
    const auto = session.tabs.length > 0;
    $('pEnd').textContent = session.exilence_scope ? '結束統計' : '略過末段並結束';
    $('pSession').textContent = [session.strategy, session.scope, session.quote,
      session.exilence_scope ? 'Exilence CE 近似快照' : auto ? '倉庫自動快照' : '手動／CSV'].join(' ｜ ');
    show('pManualCapture', !session.exilence_scope);
    show('pEditItems', session.item_mode === 'editable');
    show('pStashInventory', !!session.exilence_scope);
    if (session.exilence_scope && $('pStashInventory').dataset.snapshot !== String(session.last_snapshot_id)) {
      $('pStashInventory').dataset.snapshot = session.last_snapshot_id;
      showStashInventory();
    }
    show('pPause', running);
    show('pResume', !running);
    show('pCapture', running);
    show('pEntryReview', session.has_baseline);
    show('pReuseCosts', !!data.setup?.costs.length);
    show('pReuse', !!session.last_snapshot_id);
    $('pBoundaryHint').textContent = running
      ? '休息前可儲存快照並暫停，留下本段收益；直接暫停會把未保存的時間列為未統計。更換監控範圍請另開場次。'
      : '繼續後請先拍新基準，再開始刷圖。休息時的庫存增減會留在新基準；買賣可另登記為真實交易。';
    if (session.exilence_scope) $('pBoundaryHint').textContent =
      '開始、繼續及快照操作會讀取本機最近一次已完成的 Exilence 快照。上次快照已使用時請等下一筆。';
    $('pSnapshotHeading').textContent = session.has_baseline ? '儲存區間快照' :
      session.phase ? '建立恢復後的新基準' : '建立期初快照';
    renderFinishOptions();
    const clock = seconds => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
    const wait = !running ? '已暫停' : !session.has_baseline ? '尚待建立期初快照' :
      session.remaining ? '距下次快照 ' + clock(Math.max(0, session.remaining - Math.min(15, Math.floor((Date.now() - clockFetched) / 1000)))) :
        auto && oauth.connected ? '自動快照待處理' : '時間到，請儲存快照';
    const note = session.status || (auto && !oauth.connected ? '倉庫未授權，可繼續手動記錄' : '');
    const delta = running ? Math.min(15, Math.floor(Math.max(0, Date.now() - clockFetched) / 1000)) : 0;
    $('pClock').textContent = ['有效時間 ' + clock(session.elapsed + delta), wait, note].filter(Boolean).join(' ｜ ');
    if (running && session.has_baseline && !session.remaining && (!auto || !oauth.connected || note)) {
      const marker = `poe-profit-reminder-${session.id}-${session.last_snapshot_id}`;
      if (typeof Notification !== 'undefined' && Notification.permission === 'granted'
          && sessionStorage.getItem(marker) !== 'sent') {
        sessionStorage.setItem(marker, 'sent');
        try { new Notification('PoE Analytics：請儲存收益快照'); } catch { /* The page still shows the reminder. */ }
      }
    }
  }

  function renderFinishOptions() {
    const session = state.data?.session;
    if (!session) return;
    const ending = !$('pFinishPanel').hidden;
    show('pSavePause', !ending && session.has_baseline);
    show('pSaveEnd', session.has_baseline && session.state === 'running' && (!session.exilence_scope || ending));
    if (!ending) return;
    const minutes = fmt((state.data.pending?.seconds || 0) / 60);
    const tail = '目前未快照的有效時間為 ' + minutes + ' 分鐘。略過時會保留為未統計。';
    $('pFinishHint').textContent = session.exilence_scope && session.has_baseline
      ? '有較新的 Exilence 快照時可重新儲存，或確認略過尾段。' + tail
      : session.has_baseline
      ? '請填期末數量，再按「儲存最後快照並結束」。' + tail
      : (session.last_snapshot_id ? '本段尚無恢復後的新基準。' : '場次尚無期初快照，無法計算收益。') + tail;
  }

  function addFlow(container, flow = {}) {
    const row = $('profitFlowFields').content.firstElementChild.cloneNode(true);
    const [item, units, note] = row.querySelectorAll('input');
    if (flow.item) {
      item.value = itemName(flow.item);
      item.dataset.originalId = flow.item;
    }
    item.oninput = () => {
      delete item.dataset.originalId;
      suggestItems(item.value);
    };
    units.value = flow.units ?? '';
    note.value = flow.note ?? '';
    row.querySelector('select').value = flow.kind || 'in';
    row.querySelector('button').onclick = () => row.remove();
    $(container).append(row);
  }

  function flowValues(container) {
    return Array.from($(container).children, row => {
      const [item, units, note] = row.querySelectorAll('input');
      return {kind: row.querySelector('select').value,
        item: item.dataset.originalId || ItemNames.resolve(state.realm, item.value),
        units: units.value, note: note.value};
    });
  }

  function suggestItems(query) {
    const prefix = query.trim();
    const ids = prefix ? ItemNames.search(state.realm, itemPool(), prefix, 30) : [];
    $('pProfitNameHints').replaceChildren(...ids.map(id => new Option(itemName(id), itemName(id))));
  }

  $('pTradeItem').oninput = () => suggestItems($('pTradeItem').value);

  function renderReports() {
    if (!state.data) return;
    const coin = $('pReportCoin').value;
    const {history, daily, totals, points} = profitReport.build(
      state.data.history, state.data.pending, coin, zone(),
    );
    const coverage = row => row.seconds ? fmt(row.known / row.seconds * 100, 2) + '%' : '—';
    const duration = seconds => fmt(seconds / 60);
    const summarize = row => [
      row.known ? drawValue(row.amount, coin) + (row.known < row.seconds ? '（部分）' : '') : '—',
      drawValue(row.known ? row.amount * 3600 / row.known : null, coin),
      drawValue(row.maps ? row.amount / row.maps : null, coin),
      duration(row.seconds), duration(row.known), duration(row.seconds - row.known),
      coverage(row), row.maps, row.intervals,
    ];
    const heads = ['淨收益', '已核對每小時', '已核對每場', '總有效分鐘', '已核對分鐘', '未知分鐘',
      '時間覆蓋率', '已核對場數', '已核對區間'];
    const partial = totals.known < totals.seconds;
    show('pOlder', !!state.data.next_history);
    show('pOlderTrades', !!state.data.next_trade);
    $('pPageNote').textContent = state.data.next_history
      ? '報表依目前載入的歷史計算，可載入較早的快照。' : '';
    $('pCoverage').textContent = [
      '總有效時間 ' + duration(totals.seconds) + ' 分鐘',
      '已核對 ' + duration(totals.known) + ' 分鐘',
      '未知 ' + duration(totals.seconds - totals.known) + ' 分鐘',
      '時間覆蓋率 ' + coverage(totals),
      partial ? '未知時段保留於歷史，收益只涵蓋已核對部分' : '',
    ].filter(Boolean).join(' ｜ ');
    table('pDaily', ['日期', ...heads], daily.map(row => [...row.label, ...summarize(row)]));
    chart('pCurve', (partial ? '部分累計刷圖淨收益' : '累計刷圖淨收益') + '（' + coin + '）',
      points, Infinity, timeAt);
    table('pHistory', ['區間止點', '策略與來源', '分類', '有效分鐘／場數', '淨收益', '每小時', '每場',
      '數量變動', '持有價差', '可比資產變化', '外部淨流入', '範圍內耗材', '範圍外成本', '估價覆蓋', '明細'],
      history.map(row => {
        const v = row.valuation;
        const category = v.state === 'baseline' ? (row.phase ? '恢復後新基準' : '期初基準') +
          (row.seconds ? '・前段未統計' : '') : classifications[v.state];
        return [
          timeAt(row.ts), row.strategy + ' ／ ' + sources[row.source],
          category + (v.known_net == null ? '' : '・已知部分收益 ' + drawValue(v.known_net, coin)),
          `${duration(row.seconds)} / ${row.id == null ? '—' : row.maps}`, drawValue(v.net, coin),
          drawValue(v.net == null || !row.seconds ? null : v.net * 3600 / row.seconds, coin),
          drawValue(v.net == null || !row.maps ? null : v.net / row.maps, coin),
          ...[v.quantity, v.change, v.asset, v.external, v.inside_cost, v.outside_cost].map(value => drawValue(value, coin)),
          v.total == null || v.state === 'baseline' ? '—' : `${v.comparable} / ${v.total}`,
          row.id == null ? '—' : detailButton(row),
        ];
      }));


    const trades = state.data.trades.filter(row => row.quote === coin);
    table('pTrades', ['登記時間', '類型', '道具', '數量', '收付', '出售成本', '費用', '已實現收益', '備註'],
      trades.map(row => [timeAt(row.ts), tradeKinds[row.kind], itemName(row.item), fmt(row.units, 0),
        ...[row.settlement, row.basis, row.fees, row.realized].map(value => drawValue(value, coin)), row.note]));
    const realized = trades.filter(row => row.realized != null);
    $('pRealized').textContent = realized.length ?
      '已實現收益合計 ' + drawValue(realized.reduce((sum, row) => sum + row.realized, 0), coin) :
      '尚無成本已知的出售紀錄';
  }

  function invalidateInsights() {
    insightsVersion++;
    insightsKey = '';
    $('pStrategies').replaceChildren();
    $('pSources').replaceChildren();
    $('pInsightsStatus').textContent = $('pInsights').open ? '按「重新計算」更新統計。' : '';
  }

  async function loadInsights(force = false) {
    if (!visible() || !$('pInsights').open || !state.league) return;
    const coin = $('pReportCoin').value;
    const params = question({coin}).toString();
    if (!force && params === insightsKey) return;
    insightsKey = params;
    const version = ++insightsVersion;
    $('pInsightsStatus').textContent = '正在由本機紀錄估算';
    try {
      const result = await fetchJson('/profit/insights?' + params);
      if (version !== insightsVersion || !$('pInsights').open) return;
      if (!visible()) { insightsKey = ''; return; }
      const {strategies} = result;
      $('pInsightsStatus').textContent = strategies.length ? '估算時間 ' + timeAt(result.as_of) :
        '這個遊戲、聯盟與計價幣尚無場次';
      const minutes = seconds => fmt(seconds / 60, 1);
      table('pStrategies', ['策略／範圍', '場次／已核對地圖', '有效分鐘（已核對）', '投入成本', '歷史淨收益',
        '歷史每小時', '現價每小時', '重估覆蓋', '場次中位數／波動'], strategies.map(row => [
        row.strategy + ' ／ ' + row.scope + '（' + row.item_count + ' 種）',
        row.sessions + ' ／ ' + row.maps,
        minutes(row.seconds) + '（' + minutes(row.known_seconds) + '）',
        drawValue(row.cost, coin), drawValue(row.net, coin), drawValue(row.historical_rate, coin),
        row.current_rate == null ? '未知' : drawValue(row.current_rate, coin),
        minutes(row.comparable_seconds) + ' 分鐘' +
          (row.comparable_seconds < row.known_seconds && row.comparable_seconds ?
            '（同時段歷史 ' + drawValue(row.matched_rate, coin) + '/h）' : ''),
        drawValue(row.median_rate, coin) + ' ／ ' + drawValue(row.volatility, coin) +
          '（' + row.rated_sessions + ' 場' + (row.rated_sessions < 3 ? '，樣本少' : '') + '）',
      ]));
      $('pSources').replaceChildren(...strategies.map(row => {
        const panel = document.createElement('details');
        panel.append(textElement('summary', row.strategy + ' ／ ' + row.scope + ' 的產出及耗材'));
        if (row.products.some(item => item.extreme)) {
          panel.append(textElement('p', '極高價按區間可歸因產出估計。至少三個品項，單項達該區間中位數五倍。'));
        }
        for (const [heading, items, products] of [
          ['主要收益來源（依歷史可歸因產出）', row.products, true], ['已登記耗材', row.expenses, false],
        ]) {
          panel.append(textElement('h4', heading));
          if (!items.length) {
            panel.append(textElement('p', '無可計算的紀錄'));
            continue;
          }
          const itemTable = document.createElement('table');
          table(itemTable, ['道具', '數量', '歷史／當前單價', '價差', '當前來源時間', ...(products ? ['占比', '高價標記'] : [])],
            items.map(item => [itemName(item.item), fmt(item.units),
              drawValue(item.historical_price, coin) + (item.historical_manual ? '（含人工估價）' : '') +
                ' ／ ' + drawValue(item.price, coin),
              item.change == null ? '未知' : fmt(item.change) + '%',
              item.price_hour == null ? (item.price_source === 'quote' ? '計價幣' : '未知') : timeAt(item.price_hour),
              ...(products ? [item.share == null ? '未知' : fmt(item.share * 100) + '%',
                item.extreme ? item.extreme + ' 段極高價產出' : '—'] : [])]));
          panel.append(itemTable);
        }
        return panel;
      }));
    } catch (error) {
      if (version === insightsVersion) {
        insightsKey = '';
        $('pInsightsStatus').textContent = error.message;
      }
    }
  }

  function detailButton(row) {
    const button = textElement('button', '查看');
    button.type = 'button';
    button.onclick = () => details(row).catch(error => message(error.message));
    return button;
  }

  function priceLabel(price) {
    if (price.source === 'quote') return '計價幣';
    if (price.source === 'manual') return '人工估價 ' + timeAt(price.at);
    if (price.source === 'stale_or_no_route') return '未估價：價格過期或缺少換算路徑';
    if (price.source === 'missing') return '未估價：無成交價';
    if (price.source === 'internal') return '範圍內移轉';
    return price.legs.map(leg => {
      const origin = leg.price_origin + ' ';
      return origin + itemName(leg.start) + ' → ' + itemName(leg.end) + ' @ ' + timeAt(leg.hour) +
        '（本機取得 ' + timeAt(leg.observed_at) + '）';
    }).join('；');
  }

  async function details(row) {
    const requestContext = state.sessionKey;
    const result = await fetchJson('/profit/snapshot?' + question({sid: row.session_id, snapshot: row.id}));
    if (state.sessionKey !== requestContext) return;
    state.review = row;
    show('pDetail', true);
    show('pReview', !result.baseline);
    const v = result.valuation;
    const warnings = [...new Set([...v.unknown, ...v.unpriced, ...v.missing])];
    $('pDetailTime').textContent = timeAt(row.ts) + ' ｜ ' + row.scope +
      (result.operated_at == null ? '' : ' ｜ 操作 ' + timeAt(result.operated_at) +
        ' ｜ 時差 ' + (result.operated_at - row.ts) + ' 秒') +
      (v.state === 'incomplete' ? ' ｜ 可比道具 ' + v.comparable + '／' + v.total +
        (v.known_net == null ? '' : ' ｜ 已知部分收益 ' + drawValue(v.known_net, row.quote)) : '') +
      (warnings.length ? ' ｜ 缺失或不可比 ' + warnings.map(itemName).join('、') : '');
    if (v.exilence_mapping) $('pDetailTime').textContent += ' ｜ ' + mappingText(v.exilence_mapping);
    const items = Object.entries(result.items).map(([item, value]) => {
      const reference = v.references[item];
      return [itemName(item), value.units == null ? '缺失' : fmt(value.units, 0),
        drawValue(value.price.value, row.quote), priceLabel(value.price),
        reference ? drawValue(reference.value, row.quote) + ' 期初參考（期初數量 0；' +
          timeAt(reference.reference_at) + '）' : '—'];
    });
    table('pDetailsTable', ['道具', '數量', '估值單價', '來源、路徑與價格時段', '新增品項參考價'], items);
    table('pFlowTable', ['移轉／耗材', '道具', '數量', '基準單價', '來源與時間', '備註'],
      result.flows.map(flow => [flowKinds[flow.kind], itemName(flow.item), fmt(flow.units, 0),
        drawValue(flow.price.value, row.quote), priceLabel(flow.price), flow.note]));
    show('pFlowTable', result.flows.length > 0);
    $('pReviewChecked').checked = result.reviewed;
    $('pReviewMaps').value = result.maps;
    $('pReviewFlows').replaceChildren();
    result.flows.forEach(flow => addFlow('pReviewFlows', flow));
    $('pDetail').scrollIntoView({block: 'nearest'});
  }

  async function resync(action, fields, confirmation) {
    await send(action, fields);
    invalidateInsights();
    message(confirmation);
    if (page() === 'settings') await refreshSettings();
    else await refresh();
  }

  bind('pSetZone', async () => {
    const timezone = $('pZone').value.trim();
    new Intl.DateTimeFormat('zh-TW', {timeZone: timezone});
    await resync('timezone', {timezone}, '時區已儲存');
  });
  bind('pNotify', async () => {
    if (typeof Notification === 'undefined') throw Error('這個瀏覽器未提供桌面通知');
    const permission = await Notification.requestPermission();
    message(permission === 'granted' ? '已啟用桌面提醒' : '提醒會顯示在此頁');
  });
  bind('pConnect', async () => {
    const response = await send('oauth_begin', {});
    const url = new URL(response.url);
    if (url.origin !== 'https://www.pathofexile.com' || url.pathname !== '/oauth/authorize'
        || url.username || url.password) throw Error('無效的 GGG 授權目的地');
    window.location.assign(url.href);
  });
  bind('pLogout', async () => {
    $('pTabs').replaceChildren();
    await resync('oauth_logout', {}, '已清除本機授權。需要撤銷時，可在 GGG 的應用程式頁面操作。');
  });
  bind('pLoadTabs', async () => {
    const {league, realm} = context();
    const {tabs} = await send('stash_tabs', {});
    if (state.league !== league || state.realm !== realm) return;
    if (!tabs.length) {
      $('pTabs').textContent = '此聯盟沒有可選倉庫頁';
      return;
    }
    $('pTabs').replaceChildren(...tabs.map(tab => {
      const label = document.createElement('label');
      label.append(Object.assign(document.createElement('input'), {type: 'checkbox', value: tab.id,
        checked: !!state.data?.setup?.tabs.includes(tab.id)}),
        document.createTextNode(tab.name));
      return label;
    }));
  });
  bind('pPickItem', () => {
    const id = $('pItemPicker').value;
    if (!id) throw Error('此聯盟沒有可選的市場道具');
    const field = $('pItems');
    if (field.value.split('\n').some(line => normalizedItem(line) === id)) return;
    field.value = [field.value.trim(), id].filter(Boolean).join('\n');
    draftItems();
  });
  $('pItems').oninput = draftItems;
  $('pItemSearch').oninput = updatePickers;
  $('pSessionItemSearch').oninput = updatePickers;
  $('pStashInventory').addEventListener('toggle', showStashInventory);
  $('pFromExilence').onchange = () => show('pItemEntry', !$('pFromExilence').checked);
  bind('pSessionAdd', async () => {
    const item = $('pSessionItemPicker').value;
    const session = state.data?.session;
    if (!item || session?.item_mode !== 'editable') return;
    addQuantity(item, session);
    await showPrices([item], session);
  });
  let exilenceProfiles = [];
  bind('pExilenceReference', async () => {
    const file = $('pExilenceReferenceFile').files[0];
    if (!file || file.size > 4*1024*1024) throw Error('請選擇 4 MiB 以內的 PoE1 原始參照 JSON 檔');
    const result = await fetchJson('/profit/exilence_reference', {
      method:'POST', headers:{'Content-Type':'application/json', 'X-CSRF-Token':state.data.csrf}, body:file,
    });
    $('pExilenceMapping').textContent = '參照已匯入。具單一可核對特徵的行情 ID ' + result.eligible +
      '／' + result.market_total + '；實際辨識率以快照為準。';
  });
  bind('pExilenceCheckMapping', async () => {
    const result = await send('exilence_mapping', {});
    $('pExilenceMapping').textContent = mappingText(result);
  });
  let savedExilenceTabs = [];
  function drawExilenceTabs() {
    const profile = exilenceProfiles.find(row => row.id === $('pExilenceProfile').value);
    $('pExilenceTabs').replaceChildren(...(profile?.tabs || []).map(tab => {
      const label = document.createElement('label');
      const field = Object.assign(document.createElement('input'), {
        type: 'checkbox', value: tab.id, checked: !savedExilenceTabs.length || savedExilenceTabs.includes(tab.id),
      });
      label.append(field, document.createTextNode(' ' + tab.name));
      return label;
    }));
  }
  $('pExilenceProfile').onchange = () => { savedExilenceTabs = []; drawExilenceTabs(); };
  const exilenceForm = () => ({database: $('pExilencePath').value.trim(),
    acknowledge_upload: $('pExilenceAck').checked});
  bind('pExilenceInspect', async () => {
    show('pExilenceScope', false);
    const league = state.league;
    const result = await send('exilence_inspect', exilenceForm());
    if (state.realm !== 'poe1' || state.league !== league) return;
    if (!result.profiles.length) throw Error('此聯盟沒有可用的設定檔，請先在 Exilence 配置倉庫頁。');
    exilenceProfiles = result.profiles;
    $('pExilenceProfile').replaceChildren(...exilenceProfiles.map(row => new Option(row.name, row.id)));
    const saved = exilenceProfiles.some(row => row.id === result.saved_profile);
    if (saved) $('pExilenceProfile').value = result.saved_profile;
    savedExilenceTabs = saved ? result.saved_tabs : [];
    $('pExilenceExecutable').value = result.saved_executable;
    drawExilenceTabs();
    show('pExilenceScope', true);
  });
  bind('pExilenceSave', async () => {
    await resync('exilence_setup', {...exilenceForm(), profile: $('pExilenceProfile').value,
      tabs: Array.from($('pExilenceTabs').querySelectorAll('input:checked'), field => field.value),
      executable: $('pExilenceExecutable').value.trim()}, '已儲存 Exilence 設定');
    if (state.data?.exilence) {
      $('pFromExilence').checked = true;
      show('pItemEntry', false);
    }
    $('pExilenceSetup').open = false;
  });
  bind('pStart', async () => {
    const exilence = !$('pExilenceChoice').hidden && $('pFromExilence').checked;
    const tabs = exilence ? [] : Array.from($('pTabs').querySelectorAll('input:checked'), input => input.value);
    await resync('start', {tabs, items: $('pItems').value, strategy: $('pStrategy').value,
      scope: $('pScope').value, quote: $('pCoin').value, cadence: $('pCadence').value, exilence,
      auto_items: exilence, editable: state.realm === 'poe2'}, '開始計時');
  });
  for (const [id, action, label] of [
    ['pPause', 'pause', '計時已暫停'], ['pResume', 'resume', '已恢復計時，請先建立新基準'],
  ]) {
    bind(id, () => resync(action, {session_id: state.data.session.id}, label));
  }
  bind('pEnd', async () => {
    const session = state.data.session;
    if (session.exilence_scope && session.state === 'running' && session.has_baseline) {
      try {
        await saveSnapshot('end');
        return;
      } catch (error) {
        show('pFinishPanel', true);
        renderFinishOptions();
        throw error;
      }
    }
    show('pFinishPanel', true);
    renderFinishOptions();
  });
  bind('pCancelEnd', () => {
    show('pFinishPanel', false);
    renderFinishOptions();
  });
  bind('pDiscardEnd', () => {
    if (state.savingSnapshot) throw Error('請等快照儲存完成');
    return resync('end', {session_id: state.data.session.id, discard: true}, '場次已結束');
  });
  bind('pReuse', async () => {
    resetSnapshotDraft();
    const session = state.data.session;
    const previous = session.previous;
    if (session.item_mode === 'editable') {
      $('pQuantities').replaceChildren();
      for (const item of Object.keys(previous)) addQuantity(item, session);
      await showPrices(Object.keys(previous), session);
    }
    $('pQuantities').querySelectorAll('tr').forEach(row => {
      row.querySelector('input').value = previous[row.dataset.item]?.units ?? '';
    });
    message('已帶入上期數量，請核對本期變動');
  });
  bind('pReadCsv', async () => {
    const file = $('pFile').files[0];
    if (!file || file.size > 250_000) throw Error('請選擇 250 KB 以內的 CSV 檔');
    const session = state.sessionKey;
    state.csvReading = file;
    try {
      const contents = await file.text();
      if (state.sessionKey !== session || $('pFile').files[0] !== file) return;
      state.csv = contents;
    } finally {
      if (state.csvReading === file) state.csvReading = null;
    }
    state.snapshotKey = null;
    $('pCsvSelected').textContent = '本次將匯入 ' + file.name + ' 的數量與人工價格';
    show('pQuantities', false);
    message('準備完成，請儲存快照');
  });
  $('pFile').onchange = () => {
    state.csv = null;
    $('pCsvSelected').textContent = '按「選用 CSV 快照」載入，或填寫下方數量';
    show('pQuantities', true);
  };
  $('pAddFlow').onclick = () => addFlow('pFlows');
  bind('pReuseCosts', () => {
    if ($('pFlows').children.length) throw Error('已有移轉或耗材列，請先核對現有內容');
    for (const flow of state.data.setup.costs) addFlow('pFlows', flow);
    message('已帶入耗材，請核對本段實際用量');
  });
  $('pReviewAdd').onclick = () => addFlow('pReviewFlows');
  async function saveSnapshot(finish) {
    if (state.savingSnapshot) return;
    if (state.csvReading) throw Error('請等 CSV 載入完成');
    state.savingSnapshot = true;
    try {
      const session = state.data.session;
      if (!state.snapshotKey || state.snapshotKey.finish !== finish) state.snapshotKey = {finish, id: key()};
      const fields = {session_id: session.id, key: state.snapshotKey.id, finish,
        expected_phase: session.phase, expected_snapshot: session.last_snapshot_id};
      if (!session.exilence_scope && state.csv !== null) fields.csv = state.csv;
      else if (!session.exilence_scope) {
        fields.values = Object.fromEntries(Array.from($('pQuantities').rows, row => {
          const [quantity, price] = row.querySelectorAll('input');
          return [row.dataset.item, {quantity: quantity.value, price: price.value}];
        }));
      }
      if (session.has_baseline) Object.assign(fields, {
        reviewed: $('pReviewed').checked, maps: $('pMaps').value, flows: flowValues('pFlows'),
      });
      await send('snapshot', fields);
      invalidateInsights();
      resetSnapshotDraft();
      show('pQuantities', true);
      message(finish === 'end' ? '最後快照已保存，場次已結束' :
        finish === 'pause' ? '快照已保存，計時已暫停' : '快照已保存');
      await refresh();
    } finally {
      state.savingSnapshot = false;
    }
  }
  bind('pSaveSnapshot', () => saveSnapshot());
  bind('pSavePause', () => saveSnapshot('pause'));
  bind('pSaveEnd', () => saveSnapshot('end'));
  bind('pReviewSave', async () => {
    const row = state.review;
    await resync('review', {session_id: row.session_id, snapshot_id: row.id,
      reviewed: $('pReviewChecked').checked, maps: $('pReviewMaps').value, flows: flowValues('pReviewFlows')}, '區間分類已儲存');
    await details(row);
  });
  bind('pTradeSave', async () => {
    const fields = {key: state.tradeKey ||= key(), quote: $('pReportCoin').value};
    for (const [name, id] of Object.entries({
      kind: 'pTradeKind', item: 'pTradeItem', units: 'pTradeUnits', settlement: 'pSettlement',
      basis: 'pBasis', fees: 'pFees', note: 'pTradeNote',
    })) fields[name] = $(id).value;
    fields.item = ItemNames.resolve(state.realm, fields.item);
    await send('trade', fields);
    state.tradeKey = null;
    for (const id of ['pTradeItem', 'pTradeUnits', 'pSettlement', 'pBasis', 'pTradeNote']) $(id).value = '';
    message('交易已保存');
    await refresh();
  });
  async function older(kind) {
    const marker = kind === 'history' ? 'next_history' : 'next_trade';
    const cursor = state.data[marker];
    if (!cursor) return;
    const scope = question().toString();
    const params = kind === 'history' ? {before: cursor.join(',')} : {before_trade: cursor};
    const data = await fetchJson('/profit?' + question(params));
    if (scope !== question().toString()) return;
    const ids = new Set(state.data[kind].map(record => record.id ?? 'tail-' + record.session_id));
    state.data[kind].push(...data[kind].filter(record => !ids.has(record.id ?? 'tail-' + record.session_id)));
    state.data[marker] = data[marker];
    renderReports();
  }
  bind('pOlder', () => older('history'));
  bind('pOlderTrades', () => older('trades'));
  bind('pRefreshInsights', () => loadInsights(true));
  $('pInsights').addEventListener('toggle', () => {
    if ($('pInsights').open) loadInsights();
    else invalidateInsights();
  });
  document.addEventListener('visibilitychange', () => { if (visible()) refresh(); });

  async function storage() {
    const data = await fetchJson('/storage');
    const mib = size => fmt(size / 1048576) + ' MiB';
    $('storageUsage').textContent = [
      '公開快取實體 ' + mib(data.public_bytes), '有效資料 ' + mib(data.public_live_bytes), '私人資料庫 ' + mib(data.private_bytes),
      '可回收 ' + mib(data.public_free_bytes), '到期列數 ' + data.expired_rows,
      '遷移備份 ' + mib(data.backup_bytes),
      data.oldest == null ? '暫無公開行情' : '本機時段 ' + timeAt(data.oldest) + ' ～ ' + timeAt(data.latest),
    ].join(' ｜ ');
    $('cacheDays').value = data.days;
    $('cacheMib').value = data.mib;
    $('cacheBackup').hidden = !data.backup_bytes;
  }
  function storageAction(path, data) {
    return fetchJson('/storage/' + path, {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': d.csrf},
      body: JSON.stringify({realm: d.realm, ...data}),
    });
  }
  bind('cacheRestore', async () => {
    try {
      const first = Date.parse($('cacheStart').value + 'Z') / 1000;
      if (!Number.isInteger(first) || first % 3600) throw Error('請選擇 UTC 整點');
      const result = await storageAction('restore', {first, count: $('cacheHours').value});
      $('storageResult').textContent = '已補回 ' + result.restored.length + '，已有 ' +
        result.cached.length + '，缺失 ' + result.missing.length + ' 個小時';
      await storage();
    } catch (error) {
      $('storageResult').textContent = error.message;
    }
  });
  bind('cacheBackup', async () => {
    if (!window.confirm('移除遷移前的備份？請先確認你已保留所需的備份副本。')) return;
    try {
      await storageAction('backup', {confirm: '清理遷移備份'});
      await storage();
    } catch (error) {
      $('storageResult').textContent = error.message;
    }
  });
  $('storage').addEventListener('toggle', () => { if (page() === 'settings' && $('storage').open) storage().catch(console.error); });
  for (const [id, clean] of [['cacheSave', false], ['cacheClean', true]]) {
    bind(id, async () => {
      try {
        await fetchJson('/storage', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': d.csrf},
          body: JSON.stringify({realm: d.realm, days: $('cacheDays').value, mib: $('cacheMib').value, clean})});
        await storage();
      } catch (error) {
        $('storageUsage').textContent = error.message;
      }
    });
  }
  $('pReportCoin').onchange = () => {
    show('pDetail', false);
    renderReports();
    invalidateInsights();
    loadInsights();
  };
  if (d.realm) window.loadProfit(d.realm, d.league);
  setInterval(() => {
    if (visible() && state.data?.session?.state === 'running') refresh(false);
  }, 15000);
  setInterval(() => {
    if (visible() && state.data?.session?.state === 'running') renderSession();
  }, 1000);
})();
