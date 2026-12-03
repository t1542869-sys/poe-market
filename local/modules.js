'use strict';
(() => {
  const state={realm:'',league:'',offset:0,read:0,scope:null};
  const main=$('modules'), rows=$('moduleResults'), details=$('moduleEvidence'), note=$('moduleStatus');
  const storageKey='poe-module-watch-v1';
  let watch=new Set();
  let page = '', route = '', contextKey = '';
  const active = () => !main.hidden && !document.hidden;
  try {watch=new Set(JSON.parse(localStorage.getItem(storageKey)||'[]'));} catch {}
  const time=ts=>ts==null?'未知':new Date(ts*1000).toISOString().slice(0,16).replace('T',' ')+' UTC';
  const name = id => ItemNames.label(state.realm,id);
  const reference = id => typeof id === 'string' && /^Metadata\/Items\//i.test(id) ? name(id) : id;
  const pretty=v=>v==null?'未知':Array.isArray(v)?v.join('／'):String(v);
  const statusText={ok:'已讀取',cached:'使用已驗證快取',stale:'離線或來源無回應，顯示最後快取',
    not_published:'雲端尚未發布',source_unavailable:'資料來源目前不可用',not_configured:'外部來源待配置',
    manual_or_unavailable:'尚無合法樣本',manual_import:'人工合法樣本',authorized_inbox:'授權樣本批次',
    not_cached:'本機沒有此交易路徑的歷史，可在本機儲存補回已發布時段',private:'私人執行資料',
    league_unavailable:'該聯盟沒有可用報告',deferred:'已排入限流等待',error:'上次更新失敗',
    not_read:'尚未讀取快取',not_due:'尚未到期',settled:'已結算',unknown:'到期資料缺失',
    blocked:'來源存取受限',backlog:'尚待補齊',waiting:'等待發布',missing:'缺少時段',
    not_available_as_of:'當時未有可用資料',missing_latest_file:'缺少最新時段檔',
    awaiting_authorized_batch:'等待授權樣本',no_authorized_automatic_source:'未配置合法自動來源',
    attempted:'已執行檢查'};
  const node=(tag,value)=>Object.assign(document.createElement(tag),{textContent:pretty(value)});
  const button=(label, handler)=>{
    const result=node('button',label);
    result.onclick=()=>Promise.resolve(handler()).catch(error=>{note.textContent=error.message;});
    return result;
  };
  function source(url,label) {
    const a=node('a',label);
    try {
      const target = new URL(url);
      if (target.protocol === 'https:' && !target.username && !target.password) {
        a.href = target.href;
        a.rel = 'noopener noreferrer';
        a.target = '_blank';
      }
    } catch { /* Invalid sources stay visible as text. */ }
    return a;
  }
  function makeTable(root,titles,data) {
    const table=document.createElement('table');
    const heading=document.createElement('tr');
    heading.append(...titles.map(name=>node('th',name)));
    table.append(heading);
    for(const row of data) {
      const tr=document.createElement('tr');
      for(const value of row) {
        const td=node('td',value instanceof Node?'':value);
        if(value instanceof Node)td.append(value);
        tr.append(td);
      }
      table.append(tr);
    }
    root.replaceChildren(table);
  }
  async function fetchJSON(url,options) {
    const response=await fetch(url,options), data=await response.json();
    if(!response.ok)throw Error(data.error||'資料讀取失敗');
    return data;
  }
  function get(name,parameters={}) {
    return fetchJSON('/modules?'+new URLSearchParams({name,realm:state.realm,league:state.league,...parameters}));
  }
  function describe(data) {
    const parts=[state.realm,state.league,statusText[data.status]||data.status];
    if(data.observed_at!=null)parts.push('資料 '+time(data.observed_at));
    if(data.verified_at!=null)parts.push('最近驗證 '+time(data.verified_at));
    note.textContent=parts.filter(Boolean).join(' ｜ ');
  }
  function showDetail(title) {
    $('moduleItem').hidden=false;
    $('moduleMarketRange').hidden=true;
    $('moduleItemLabel').textContent=title;
    for(const id of ['modulePrice','moduleVolume','moduleEvidence'])$(id).replaceChildren();
  }
  const marketKey=row=>JSON.stringify([state.realm,state.league,row.item_id,row.quote_id]);
  function selectedWatch() {
    const quote = $('moduleCoin').value;
    const expected = quote === 'C' ? 'CurrencyRerollRare' : 'CurrencyModValues';
    const prefix = 'Metadata/Items/Currency/';
    const result = [];
    let total = 0;
    for (const entry of watch) {
      try {
        const [realm, league, item, coin] = JSON.parse(entry);
        if (realm !== state.realm || league !== state.league || coin !== prefix + expected ||
            typeof item !== 'string' || !item.length || item.length > 300) continue;
        total += encodeURIComponent(item).length + 12;
        if (total > 3000 || result.length === 30) return {items:result, limited:true};
        result.push(item);
      } catch { /* Skip invalid local watch entries. */ }
    }
    return {items:result, limited:false};
  }
  const percent = value => value == null ? '未知' : fmt(value, 2) + '%';

  function watchSummary(data) {
    const root = $('moduleWatchRows');
    const selected = selectedWatch();
    const rows = (data.watch_rows || []).filter(row => watch.has(marketKey(row)))
      .sort((left, right) => Math.abs(right.changes['4'] ?? 0) - Math.abs(left.changes['4'] ?? 0));
    root.replaceChildren();
    if (!rows.length) root.append(node('p', selected.items.length ? '此時段沒有可用的自選行情' : '尚未加入自選道具'));
    else makeTable(root, ['道具', '1h 價變', '4h 價變', '24h 成交量變化', '相對量'],
      rows.map(row => [button(name(row.item_id), () => marketDetail(row)), percent(row.changes['1']),
        percent(row.changes['4']), percent(row.volume24_change), fmt(row.relative_volume)]));
    if (selected.limited) root.append(node('p', '摘要顯示此聯盟及計價幣的前 30 筆自選，或以可讀取的長度為限。'));
  }

  async function loadHealth() {
    if (page !== 'settings' || document.hidden || !$('moduleHealth').open || !state.realm) return;
    const {realm, league} = state;
    const root = $('moduleHealthRows');
    try {
      const data = await get('health');
      if (realm !== state.realm || league !== state.league || page !== 'settings' || !$('moduleHealth').open) return;
      const feed = d.market_feed;
      const market = {name:'本機公開市場', status:feed.status,
        observed_at:feed.latest_hour, checked_at:feed.last_success_at};
      makeTable(root, ['來源', '狀態', '資料時間', '最近記錄'], [market, ...data.rows].map(row => [
        row.name, statusText[row.status] || row.status || '未知', time(row.observed_at), time(row.checked_at),
      ]));
    } catch (error) {
      if (realm === state.realm && league === state.league) root.textContent = error.message;
    }
  }
  const marketStates = {
    trades: 'GGG 直接成交', converted: '同小時折算', zero_trades: '確認零成交',
    missing: '時段缺失', unreported: '此交易對未回報', unavailable_path: '缺少折算路徑',
  };
  const money = (value, unit, digits) => value == null ? '—' : fmt(value, digits) + ' ' + unit;
  let marketSelection = null;
  let chartRequest = 0;

  function marketChart(id, title, points, key, bars) {
    const target = $(id);
    const svg = (tag, attributes, label) => {
      const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
      Object.entries(attributes).forEach(([name,value]) => el.setAttribute(name, value));
      if (label != null) el.textContent = label;
      return el;
    };
    target.replaceChildren(textElement('h4', title));
    if (!points.length) return;
    const values = points.map(row => row[key]).filter(Number.isFinite);
    const hi = values.length ? Math.max(...values) : 0;
    const lo = bars ? 0 : values.length ? Math.min(...values) : 0;
    const axis = svg('svg', {viewBox:'0 0 860 172', role:'img', 'aria-label':title});
    const x = index => 78 + index * 746 / Math.max(points.length-1, 1);
    const y = value => 140 - (value-lo)/(hi-lo || 1)*112;
    axis.append(svg('path',{d:'M78 18V140H824',fill:'none',stroke:'#596e75'}));
    const labels = svg('g',{fill:'#b5c6c8','font-size':12});
    labels.append(svg('text',{x:4,y:26},fmt(hi,6)),svg('text',{x:4,y:138},fmt(lo,6)),
      svg('text',{x:78,y:160},time(points[0].hour)),
      svg('text',{x:824,y:160,'text-anchor':'end'},time(points.at(-1).hour)));
    axis.append(labels);
    if (!bars) {
      let path = '', previous = -2;
      points.forEach((row,i) => {
        if (!Number.isFinite(row[key])) return;
        path += (i === previous+1 ? 'L' : 'M') + x(i) + ' ' + y(row[key]);
        previous = i;
      });
      axis.append(svg('path',{d:path,fill:'none',stroke:'#9defcd','stroke-width':2.4}));
    }
    const width = Math.max(2, Math.min(20, 500/points.length));
    points.forEach((row,i) => {
      const value = row[key];
      if (!Number.isFinite(value)) return;
      const marker = bars ? svg('rect',{x:x(i)-width/2,y:Math.min(y(value),139),width,
        height:Math.max(1,140-y(value)),fill:'#72ade1','data-hour':row.hour,'data-units':value})
        : svg('circle',{cx:x(i),cy:y(value),r:points.length>72?1.8:3,
          fill:'#9defcd','data-hour':row.hour,'data-price':value});
      marker.append(svg('title',{},time(row.hour)+' ・ '+fmt(value,6)+' ・ '+(marketStates[row.state] || row.state)));
      axis.append(marker);
    });
    target.append(axis);
  }

  async function marketDetail(row, hour = state.marketHour) {
    if (!Number.isInteger(hour)) return;
    const request = ++chartRequest;
    const revision = state.read;
    marketSelection = {row,hour};
    showDetail(name(row.item_id)+' ／ '+row.quote+' ｜ '+time(hour));
    $('moduleMarketRange').hidden=false;
    const bridge = row.source_type === 'exchange_trade_converted' ? (row.quote === 'C' ? 'D' : 'C') : '';
    const result=await get('history',{item:row.item_id,coin:row.quote,bridge,end:hour,duration:$('moduleDuration').value});
    if (request !== chartRequest || revision !== state.read) return;
    const basis = bridge ? '（'+bridge+' 交易對）' : '（'+row.quote+' 交易對）';
    details.append(node('p', '單位為每件道具的 '+row.quote+'；成交量以道具件數計算'+basis+'。缺檔或未回報留白，確認零成交以基線短柱表示。'));
    if(bridge) details.append(node('p','價格以同小時 '+bridge+' 作橋接折算，成交總額以直接成交為準。'));
    if (row.state === 'trades' && Math.min(row.units, row.quote_units) <= 5) {
      details.append(node('p', '此時段較小一側成交 ' + fmt(Math.min(row.units, row.quote_units)) +
        ' 件，少量成交可能使均價出現較大波動。'));
    }
    if (result.status !== 'ok') details.append(node('p',statusText[result.status]||result.status));
    if (result.rows.length) {
      const points = result.rows;
      const gaps = points.filter(point => ['missing', 'unreported', 'unavailable_path'].includes(point.state)).length;
      const zero = points.filter(point => point.state === 'zero_trades').length;
      details.append(node('p', '兩圖共用時軸 ' + time(points[0].hour) + ' ～ ' + time(points.at(-1).hour) +
        ' ｜ 缺值或缺折算路徑 ' + gaps + ' ｜ 確認零成交 ' + zero));
    }
    const label = name(row.item_id) + ' ｜ ';
    marketChart('modulePrice',label+'成交均價 '+row.quote+'／件',result.rows,'price',false);
    marketChart('moduleVolume',label+'成交量（道具件數）'+basis,result.rows,'units',true);
  }

  function market(data) {
    describe(data);
    const latestComplete = Math.floor(Date.now() / 3600000) * 3600 - 3600;
    if (!$('moduleHour').value && data.observed_at != null && data.observed_at < latestComplete) {
      note.textContent += ' ｜ 顯示較早時段，最近完整小時仍待同步';
    }
    state.marketHour=data.observed_at;
    if (route === 'watch') watchSummary(data);
    const category = $('moduleCategory');
    if (data.categories) options(category,['',...data.categories],category.value,value=>value || '全部');
    if(data.coverage!=null)note.textContent+=' ｜ 涵蓋 '+data.coverage+' 個道具';
    if(data.leagues?.length&&data.status==='league_unavailable')note.textContent+=' ｜ 可用聯盟 '+data.leagues.join('、');
    const entries=data.rows.filter(row=>!$('moduleOnlyWatch').checked||watch.has(marketKey(row)));
    makeTable(rows,['道具','品類','自選','均價／件','價變 1h／4h／24h／7d','成交量（件）','成交總額',
      '成交量較昨日同時段','相對成交量','資料口徑'],entries.map(row=>[
        button(name(row.item_id),()=>marketDetail(row,data.observed_at)),row.category,
        button(watch.has(marketKey(row))?'移除':'加入',()=>{
          const key=marketKey(row);
          if(watch.has(key)) {
            watch.delete(key);
            data.watch_rows = (data.watch_rows || []).filter(item => marketKey(item) !== key);
          } else {
            watch.add(key);
            data.watch_rows = [...data.watch_rows || [], row];
          }
          localStorage.setItem(storageKey,JSON.stringify([...watch]));
          if ($('moduleOnlyWatch').checked) return refresh();
          market(data);
        }),
        money(row.price,row.quote,6),
        [1,4,24,168].map(h=>percent(row.changes[h])).join(' ／ '),
        fmt(row.units),money(row.quote_units,row.quote,2),percent(row.volume24_change),
        row.relative_volume == null ? '—' : fmt(row.relative_volume)+'×（'+row.observed_hours+' 小時）',
        (marketStates[row.state] || row.state) +
          (row.source_type==='exchange_trade_converted'?'；量為 '+(row.quote==='C'?'D':'C')+' 交易對':''),
      ]));
    const listingNote = state.realm === 'poe1' ? '掛單估價可在「流派裝備分析」的「裝備與掛牌估價」查看。' : '';
    rows.append(node('p','價變以各指定前一時段同一路徑比較；成交量變化以 24 小時前同一時段比較；相對量以之前 24 小時可比成交量的中位數為基準。' + listingNote));
    $('modulePaging').hidden=!data.total||data.total<=50;
    $('modulePrev').disabled=state.offset===0;
    $('moduleNext').disabled=state.offset+50>=data.total;
  }
  function listingLabel(row) {
    return ItemNames.knownLabel(state.realm,row.id) ||
      (row.name_zh && row.name_zh + ' · ' + row.name) ||
      (row.category === 'BaseType' && ItemNames.exactEnglish(state.realm,row.name)) ||
      row.name + '（繁中名稱未知）';
  }
  function listingBase(row) {
    return row.base_type ? ItemNames.exactEnglish(state.realm,row.base_type) ||
      row.base_type + '（繁中基底名稱未知）' : '未知';
  }
  async function estimateHistory(item) {
    const revision=state.read;
    const data=await get('estimates',{league_id:state.scope[1],category:state.scope[2],item_key:item.item_key});
    if (revision !== state.read) return;
    showDetail(listingLabel(item)+'（估價）');
    makeTable(details,['觀測時間','Chaos 估價','Divine 估價','掛單數','真實成交'],
      data.rows.map(row=>[time(row.observed_at),row.value?.values?.chaosValue,row.value?.values?.divineValue,
                         row.value?.listing_count,'未知']));
  }
  function estimates(data) {
    describe(data);
    const scope=$('moduleScope');
    scope.replaceChildren(...(data.scopes||[]).map(v=>new Option(v.slice(1).join(' ／ '),JSON.stringify(v))));
    state.scope=data.scope;
    if(data.scope)scope.value=JSON.stringify(data.scope);
    $('moduleEstimateFilter').hidden=!data.scopes?.length;
    makeTable(rows,['道具','裝備基底','變體','Chaos 估價','Divine 估價','參考幣估價','掛單數','真實成交'],
      data.rows.map(row=>[button(listingLabel(row),()=>estimateHistory(row)),listingBase(row),JSON.stringify(row.variant),
                        row.values.chaosValue,row.values.divineValue,row.values.primaryValue,row.listing_count,'未知']));
  }
  function adoption(data) {
    describe(data);
    makeTable(rows,['道具／技能','類別','部位／基底','詞綴','製作材料','使用率與樣本','6h / 24h / 7d pp','資料時點','來源'],
      data.rows.map(row=>[reference(row.feature.id),row.feature.kind,[row.feature.slot,reference(row.feature.base)].filter(Boolean),
        (row.feature.affixes||[]).map(affix=>affix.id).join('、'), reference(row.feature.material),
        percent(row.rate * 100) + '（' + row.sample + '／' + row.denominator + (row.low_sample ? '，小樣本' : '') + '）',
        [6,24,168].map(h=>fmt(row.changes[h].pp)).join(' / '),time(row.observed_at),source(row.source,'查看來源')]));
  }
  async function guideDetail(guide) {
    const revision = state.read;
    showDetail(guide.build);
    makeTable(details, ['角色', '種類', '項目／基底', '指定詞綴或變體', '研究關聯', '證據'], guide.claims.map(row => [
      row.role, row.kind, [reference(row.id), reference(row.base)].filter(Boolean),
      row.affixes ? JSON.stringify(row.affixes) : row.variant ? JSON.stringify(row.variant) : '未知',
      [row.relation, reference(row.related_item_id)].filter(Boolean), row.evidence,
    ]));
    details.append(source(guide.source_url, '查看攻略來源'));
    const cost = node('p', '核對本機裝備掛牌估價中');
    details.append(cost);
    const result = await get('radar', {guide: guide.id});
    if (revision !== state.read || !cost.isConnected || !active()) return;
    cost.textContent = !result.total ? '攻略未明列必要裝備，整套造價未知。' : '掛牌估價覆蓋 ' + result.coverage + '／' + result.total + ' 項 ｜ 已知小計 ' +
      (result.subtotal == null ? '未知' : fmt(result.subtotal) + ' C') +
      ' ｜ 整套造價未知。此小計僅含同聯盟、同道具及同變體的掛牌估價，材料、製作與實際成交成本仍待資料。';
    const priceStates = {
      priced: '掛牌估價', no_local_listings: '尚無本機掛牌資料', ambiguous: '多筆估價無法唯一核對',
      unspecified_variant: '攻略缺少變體', no_exact_listing: '無同聯盟與變體的掛牌估價',
      rare_profile_unavailable: '缺乏相符的基底、物品等級與詞綴階級估價',
    };
    const listings = document.createElement('div');
    makeTable(listings, ['裝備', '部位', '變體', '掛牌估價 C', '資料狀態', '觀測時間'], result.rows.map(row => [
      row.name ? listingLabel({...row, id:row.item}) : reference(row.item),
      row.slot, row.variant ? JSON.stringify(row.variant) : '未知',
      row.price == null ? '未知' : fmt(row.price), priceStates[row.state], time(row.observed_at),
    ]));
    if (result.total) details.append(listings);
    if (result.materials?.length) {
      const materials = document.createElement('div');
      makeTable(materials, ['製作材料', 'GGG 直接成交均價 C', '相較 24h 前', '成交量', '狀態及時間'],
        result.materials.map(row => [name(row.item_id), fmt(row.price, 6), percent(row.change24), fmt(row.units),
          ({direct: '最新完整小時', older_cached_hour: '較早快取', zero_trades: '零成交',
            incomplete_volume: '成交量缺漏或不一致', unreported: '未回報',
            missing_hour: '缺檔'})[row.quality] + ' ｜ ' + time(row.observed_at)]));
      materials.prepend(node('p', '攻略明列的製作材料（' + result.materials.length + '／' + result.material_count + '）'));
      details.append(materials);
    }
  }

  let radarData;
  function radar(data) {
    radarData = data;
    describe(data);
    const filter = $('moduleGuideSearch').value.trim().toLowerCase();
    const kind = $('moduleGuideKind').value;
    const guides = data.guides.filter(guide => !filter || (kind === 'build' ? [guide.build] :
      guide.claims.filter(claim => claim.kind === kind || kind === 'skill' && claim.kind === 'gem')
        .flatMap(claim => [claim.id, reference(claim.id)]))
      .some(value => String(value).toLowerCase().includes(filter)));
    makeTable(rows,['類別','標題或流派','發布時間','取得時間','資料','來源'], [
      ...(!filter ? data.videos : []).map(row=>['YouTube 原始資料',row.title,time(row.published_at),time(row.observed_at),
                              '原始觀看數 '+pretty(row.original_views),source(row.source_url,'影片')]),
      ...guides.map(row=>['合法攻略',button(row.build,()=>guideDetail(row)),time(row.published_at),time(row.available_at),
                              row.evidence,source(row.source_url,'證據')]),
    ]);
  }
  let eventVersion = 0;
  async function eventDetail(entry) {
    const version = ++eventVersion, revision = state.read;
    const current = () => version === eventVersion && revision === state.read && active();
    const data = await get('research', {event:entry.path});
    if (!current()) return;
    if (!data.event) throw Error(statusText[data.status] || data.status);
    const event = data.event, hypothesis = event.hypothesis;
    showDetail(name(event.item_id));
    const quote = event.quote_id.endsWith('/CurrencyModValues') ? 'D' : 'C';
    details.append(
      node('p', '成交觀察 ｜ 4h 價變 ' + percent(event.changes_pct?.['4']) + ' ｜ 24h 價變 ' +
        percent(event.changes_pct?.['24']) + ' ｜ 成交量 ' + fmt(event.units?.item) +
        ' ｜ 相對量 ' + fmt(event.signal_inputs?.relative_volume)),
      node('p', '待驗證關聯 ｜ ' + (hypothesis?.description || '未知，待研究')),
      node('p', '後續觀察 ｜ ' + (hypothesis?.observe || event.observations_next?.[0] || '未知')),
      node('p', '證據強度 ' + (hypothesis?.confidence || '目前無充分證據') + ' ｜ 資料品質 ' + event.quality)
    );

    const more = document.createElement('details');
    more.append(node('summary', '展開數據、證據與回測'));
    more.append(node('p', 'GGG 成交均價 ' + fmt(event.price, 6) + ' ' + quote + ' ｜ 資料時段 ' +
      time(event.observed_at) + ' ｜ 報告時間 ' + time(event.as_of) +
      ' ｜ 基準 ' + pretty(event.baseline_window_hours) + ' 小時'));
    if (event.conditions?.length) more.append(node('p', event.conditions.join('；')));
    for (const candidate of event.hypotheses || (hypothesis ? [hypothesis] : [])) {
      more.append(node('h4', candidate.kind), node('p', candidate.description), node('p', candidate.observe));
      for (const contrary of candidate.counter || []) more.append(node('p', '反證 ' + contrary));
    }
    for (const ref of event.support || []) {
      const proof = node('p', '支持證據 ' + (ref.evidence || (ref.item_id && name(ref.item_id)) || ref.source_type) + ' ／ ');
      proof.append(source(ref.url, '查看來源（' + time(ref.observed_at) + '）'));
      if (Number.isFinite(ref.observed_at) && Number.isFinite(event.observed_at)) {
        proof.append(node('span', ' ｜ 觀測時間差（市場－證據） ' +
          fmt((event.observed_at - ref.observed_at) / 3600, 1) + 'h'));
      }
      more.append(proof);
    }
    if (event.relationship_edges?.length) {
      const relations = document.createElement('div');
      makeTable(relations, ['流派', '關聯項目', '類型與角色', '證據', '日期／來源'],
        event.relationship_edges.map(edge => [edge.build, reference(edge.item_id),
          edge.kind + '／' + edge.role, edge.evidence,
          source(edge.source, time(edge.observed_at))]));
      more.append(relations);
    }
    for (const contrary of event.counter_evidence || []) more.append(node('p', '反證 ' + contrary));
    for (const [kind, reason] of Object.entries(event.missing_sources || {})) {
      if (reason != null) more.append(node('p', kind + ' 尚無符合範圍的證據'));
    }
    for (const ref of event.source_refs || []) {
      if (/^[0-9a-f]{40}$/.test(ref.source_commit) && /^market\/(poe1|poe2)\/[0-9]+\.json\.gz$/.test(ref.raw_path)) {
        more.append(source('https://github.com/t1542869-sys/poe-market/blob/' + ref.source_commit + '/' + ref.raw_path,
          'GGG 固定來源'), node('br', ''));
      }
    }
    const backtest = node('p', '模型推論與事後查核 ｜ 權重 ' + event.weight_state + ' ｜ ' +
      Object.entries(event.forecasts || {}).map(([horizon, forecast]) => horizon + 'h ' + forecast.status).join('／'));
    const outcomes = document.createElement('div');
    more.append(backtest, outcomes);
    more.addEventListener('toggle', async () => {
      if (!more.open || outcomes.childNodes.length || !current()) return;
      outcomes.textContent = '正在讀取已到期的觀測結果';
      try {
        const result = await get('research', {event:entry.path, outcomes:'1'});
        if (current()) makeTable(outcomes, ['觀測期限', '結果狀態', '實際價變', '結算時間'],
          result.outcomes.map(row => [row.horizon + 'h', statusText[row.status] || row.status,
            percent(row.change), time(row.evaluated_at)]));
      } catch (error) {
        if (current()) outcomes.textContent = error.message;
      }
    });
    details.append(more);
  }
  function research(data) {
    describe(data);
    const index=data.index;
    if(index)note.textContent+=' ｜ 報告 '+time(index.as_of)+' ｜ GGG 資料 '+time(index.health.latest_hour);
    if(data.health)note.textContent+=' ｜ 已結算訓練樣本 '+data.health.mature_labels;
    const current=(index?.events||[]).filter(row=>row.league===state.league);
    makeTable(rows,['事件','資料品質','研究優先度','狀態'],
      current.map(row=>[button(name(row.item_id),()=>eventDetail(row)),row.quality,fmt(row.priority,4),row.research_state]));
    if(data.notices?.length)rows.append(node('p','本機提醒 '+data.notices.filter(n=>n.id.startsWith(state.realm+'|'+state.league+'|')).length+' 筆'));
  }
  const render={market,estimates,adoption,radar,research};
  async function refresh() {
    if(!active()||!state.realm)return;
    const revision=++state.read, selected=$('moduleName').value;
    $('moduleItem').hidden=true;
    marketSelection=null;
    $('modulePaging').hidden=true;
    $('moduleFilters').hidden=selected!=='market';
    $('moduleWatch').hidden=route!=='watch';
    $('moduleEstimateFilter').hidden=true;
    radarData = null;
    $('moduleGuideFilter').hidden = selected !== 'radar';
    $('moduleImport').hidden=!['adoption','radar'].includes(selected);
    const params={};
    if(selected==='market') {
      Object.assign(params,{coin:$('moduleCoin').value,search:$('moduleSearch').value,category:$('moduleCategory').value,
        sort:$('moduleSort').value,trade_state:$('moduleTradeState').value,offset:state.offset});
      const selected = selectedWatch();
      if (selected.items.length) params.watch = JSON.stringify(selected.items);
      if ($('moduleOnlyWatch').checked && !selected.limited) params.only_watch = '1';
      if($('moduleHour').value)params.hour=Date.parse($('moduleHour').value+'Z')/1000;
    }
    if(selected==='estimates'&&state.scope)Object.assign(params,{league_id:state.scope[1],category:state.scope[2]});
    try {
      const data=await get(selected,params);
      if(revision===state.read&&active())render[selected](data);
    } catch(error) { if(revision===state.read)note.textContent=error.message; }
  }
  async function overviewMarket() {
    if (document.hidden) return;
    const revision = ++state.read;
    const market = $('overviewMarket'), watchRoot = $('overviewWatch');
    market.textContent = '讀取市場摘要中';
    watchRoot.replaceChildren();
    const selected = selectedWatch();
    try {
      const data = await get('market', {coin: $('moduleCoin').value, watch: JSON.stringify(selected.items), summary: '1'});
      if (page !== 'overview' || revision !== state.read) return;
      const recent = (data.watch_rows || []).filter(row => watch.has(marketKey(row)))
        .sort((a, b) => Math.abs(b.changes['4'] ?? 0) - Math.abs(a.changes['4'] ?? 0)).slice(0, 3);
      market.textContent = data.observed_at == null ? '此聯盟暫無可用行情' : time(data.observed_at) + ' ｜ ' + $('moduleCoin').value;
      if (data.movers?.length) {
        const movers = document.createElement('div');
        makeTable(movers, ['道具', '4h 價變', '相對成交量'], data.movers.map(row => [
          name(row.item_id), percent(row.changes['4']), row.relative_volume == null ? '未知' : fmt(row.relative_volume) + '×',
        ]));
        market.append(movers);
      } else if (data.observed_at != null) market.append(node('p', '此時段暫無可比較的直接成交價變'));
      if (recent.length) {
        makeTable(watchRoot, ['道具', '4h 價變'], recent.map(row => [name(row.item_id), percent(row.changes['4'])]));
      } else {
        watchRoot.textContent = selected.items.length ? '此時段沒有可用的自選行情' : '此聯盟及計價幣尚無自選道具';
      }
    } catch (error) {
      if (page === 'overview' && revision === state.read) market.textContent = error.message;
    }
  }

  async function overviewResearch() {
    if (document.hidden) return;
    const revision = state.read, root = $('overviewResearch');
    root.textContent = '讀取供需摘要中';
    try {
      const data = await get('research', {summary: '1'});
      if (page !== 'overview' || revision !== state.read) return;
      root.textContent = data.events.length ? '報告 ' + time(data.as_of) : '此聯盟暫無供需研究事件';
      if (data.events.length) {
        const events = document.createElement('div');
        makeTable(events, ['道具', '需求研究狀態'], data.events.map(row => [name(row.item_id), row.research_state]));
        root.append(events);
      }
      if (data.adoption.length) {
        const adoption = document.createElement('div');
        makeTable(adoption, ['流派／裝備樣本', '採用率', '24h 採用變化 (pp)'], data.adoption.map(row => [
          reference(row.feature.id), percent(row.rate * 100), fmt(row.changes['24']?.pp),
        ]));
        root.append(adoption);
      } else root.append(node('p', '此聯盟尚無已授權的採用率樣本'));
    } catch (error) {
      if (page === 'overview' && revision === state.read) root.textContent = error.message;
    }
  }

  const selectedByPage = {market: 'market', research: 'research'};
  const sections = {market: ['market'], research: ['adoption', 'estimates', 'radar', 'research']};
  window.clearModuleScope = () => {
    state.read++;
    state.realm = '';
    contextKey = '';
    radarData = null;
    marketSelection = null;
    rows.replaceChildren();
    $('moduleItem').hidden = true;
    for (const id of ['moduleWatchRows', 'overviewMarket', 'overviewWatch', 'overviewResearch', 'modulePrice',
      'moduleVolume', 'moduleEvidence', 'moduleItemLabel', 'moduleHealthRows']) $(id).replaceChildren();
    note.textContent = '';
  };
  window.showModulesPage = (nextPage, nextRoute) => {
    if (!main.hidden && route !== 'watch') selectedByPage[page] = $('moduleName').value;
    page = nextPage;
    route = nextRoute;
    contextKey = '';
    state.read++;
    main.hidden = !sections[page] || route === 'rates' || route === 'arbitrage';
    if (main.hidden) return;
    $(page + 'Modules').append(main);
    const allowed = route === 'watch' ? ['market'] : sections[page];
    const selector = $('moduleName');
    for (const entry of selector.options) entry.disabled = entry.hidden = !allowed.includes(entry.value);
    selector.value = allowed.includes(selectedByPage[page]) ? selectedByPage[page] : allowed[0];
    selector.parentElement.hidden = allowed.length === 1;
    $('moduleOnlyWatch').checked = route === 'watch';
    $('moduleWatch').open = route === 'watch';
    rows.replaceChildren();
    note.textContent = '';
    $('moduleItem').hidden = true;
    $('modulePaging').hidden = true;
    $('moduleFilters').hidden = true;
    $('moduleWatch').hidden = true;
    $('moduleEstimateFilter').hidden = true;
    $('moduleImport').hidden = true;
  };

  window.moduleContext = (realm, league, latestHour) => {
    const followsMarket = page === 'overview' || route === 'market' || route === 'watch';
    const hour = followsMarket ? latestHour : null;
    const nextKey = JSON.stringify([realm, league, hour]);
    if (contextKey === nextKey) return;
    const sameView = contextKey && state.realm === realm && state.league === league;
    contextKey = nextKey;
    if (!sameView) Object.assign(state, {realm, league, offset: 0, scope: null});
    if (page === 'overview') {
      overviewMarket();
      if (realm === 'poe1') overviewResearch();
    } else if (page === 'settings') loadHealth();
    else if (!sameView || $('moduleName').value === 'market') refresh();
  };
  $('moduleGuideSearch').oninput = $('moduleGuideKind').onchange = () => {
    if (radarData) radar(radarData);
  };
  $('moduleName').onchange=()=>{state.offset=0;refresh();};
  $('moduleLoad').onclick=()=>{state.offset=0;refresh();};
  $('modulePrev').onclick=()=>{state.offset=Math.max(0,state.offset-50);refresh();};
  $('moduleNext').onclick=()=>{state.offset+=50;refresh();};
  $('moduleScope').onchange=()=>{state.scope=JSON.parse($('moduleScope').value);refresh();};
  $('moduleOnlyWatch').onchange=()=>{state.offset=0;refresh();};
  for (const field of ['moduleCategory','moduleTradeState','moduleSort','moduleHour']) {
    $(field).onchange=()=>{state.offset=0;refresh();};
  }
  $('moduleSearch').onkeydown=event=>{
    if(event.key==='Enter'){event.preventDefault();state.offset=0;refresh();}
  };
  $('moduleDuration').onchange=()=>{
    if (marketSelection) marketDetail(marketSelection.row,marketSelection.hour).catch(error=>{note.textContent=error.message;});
  };
  $('moduleCoin').onchange=()=>{state.offset=0;refresh();};
  $('moduleHealth').addEventListener('toggle', loadHealth);
  $('moduleImportSave').onclick=async()=>{
    const {read,realm,league}=state;
    const name=$('moduleName').value;
    const csrf=d.csrf;
    try {
      const file=$('moduleFile').files[0];
      if(!file||file.size>1_000_000)throw Error('請選擇小於 1 MB 的 JSON 資料檔');
      const payload=JSON.parse(await file.text());
      if (state.read !== read) return;
      await fetchJSON('/modules/import',{method:'POST',headers:{'Content-Type':'application/json',
        'X-CSRF-Token':csrf},body:JSON.stringify({name,realm,league,payload})});
      if (state.read === read) await refresh();
    } catch(error){if (state.read === read) note.textContent=error.message;}
  };
})();
