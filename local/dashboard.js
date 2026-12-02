'use strict';

const $ = id => document.getElementById(id);
const fmt = (value, digits = 2) => value == null || !Number.isFinite(+value) ? '—' :
  (+value).toLocaleString('en-US', {maximumFractionDigits: digits});
const date = value => new Date(value * 1000).toLocaleString('zh-TW');
let d = {}, loadRevision = 0;

function sign(value) {
  if (value == null) return '—';
  const text = textElement('span', (value > 0 ? '+' : '') + fmt(value) + '%');
  text.className = value >= 0 ? 'positive' : 'negative';
  return text;
}

function textElement(tag, value) {
  const element = document.createElement(tag);
  element.textContent = value ?? '';
  return element;
}

function table(id, heads, rows) {
  function appendRow(section, tag, values) {
    const row = section.insertRow();
    for (const value of values) {
      const cell = textElement(tag, value instanceof Node ? '' : value);
      if (value instanceof Node) cell.append(value);
      row.append(cell);
    }
  }
  const target = typeof id === 'string' ? $(id) : id;
  target.replaceChildren();
  appendRow(target.createTHead(), 'th', heads);
  const body = target.createTBody();
  for (const row of rows) appendRow(body, 'td', row);
}

function chart(id, title, points, maxGap = Infinity, timeLabel = date) {
  const target = $(id);
  points = points.filter(([time, value]) => Number.isFinite(time) && Number.isFinite(value));
  if (!points.length) {
    target.replaceChildren(textElement('p', title + '：尚無資料'));
    target.firstChild.className = 'muted';
    return;
  }
  function svg(tag, attributes, value) {
    const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, val] of Object.entries(attributes)) element.setAttribute(key, val);
    if (value != null) element.textContent = value;
    return element;
  }
  const lo = Math.min(...points.map(point => point[1]));
  const hi = Math.max(...points.map(point => point[1]));
  const xmin = points[0][0], xmax = points.at(-1)[0];
  const xAt = x => 70 + (x - xmin) / (xmax - xmin || 1) * 710;
  const yAt = y => 150 - (y - lo) / (hi - lo || 1) * 115;
  const path = points.map(([x, y, gap], index) => {
    const contiguous = index > 0 && !gap && x - points[index - 1][0] <= maxGap;
    return [contiguous ? 'L' : 'M', xAt(x), yAt(y)].join(' ');
  }).join(' ');
  const figure = svg('svg', {viewBox: '0 0 820 185', role: 'img', 'aria-label': title});
  figure.append(svg('path', {d: 'M70 25V150H780', fill: 'none', stroke: '#46565a'}),
    svg('path', {d: 'M70 35H780', stroke: '#46565a', 'stroke-dasharray': '4 4'}));
  const labels = svg('g', {fill: '#a8b8b9', 'font-size': 11});
  labels.append(svg('text', {x: 5, y: 38}, fmt(hi)), svg('text', {x: 5, y: 150}, fmt(lo)),
    svg('text', {x: 70, y: 170}, timeLabel(xmin)),
    svg('text', {x: 780, y: 170, 'text-anchor': 'end'}, timeLabel(xmax)));
  figure.append(labels, svg('path', {d: path, stroke: '#8ed8bd', 'stroke-width': 2.5, fill: 'none'}));
  for (const [x, y] of points) {
    const dot = svg('circle', {cx: xAt(x), cy: yAt(y), r: 3, fill: '#8ed8bd'});
    dot.append(svg('title', {}, timeLabel(x) + '：' + fmt(y)));
    figure.append(dot);
  }
  target.replaceChildren(textElement('p', title), figure);
}

function options(element, values, selected, label = value => value) {
  element.replaceChildren(...values.map(value => new Option(label(value), value, false, value === selected)));
}

let pageLoading = false;
async function load(reset = false, publicOnly = false) {
  if (publicOnly && pageLoading) return;
  if (!publicOnly) pageLoading = true;
  const revision = ++loadRevision;
  const page = document.documentElement.dataset.page || 'overview';
  const scopeChanging = reset && (d.realm !== $('realm').value || d.league !== $('league').value);
  if (scopeChanging) {
    $('msg').textContent = '切換遊戲或聯盟中…';
    window.clearExchangeScope?.();
    window.clearModuleScope?.();
    $('builds').replaceChildren();
  }
  try {
    const q = new URLSearchParams({
      realm: $('realm').value, league: $('league').value, quote: reset ? '' : (d.quote || ''),
      series: '0', view: publicOnly ? 'context' : page,
    });
    const res = await fetch('/data?' + q);
    if (!res.ok) throw Error('讀取本機資料失敗');
    const incoming = await res.json();
    if (revision !== loadRevision || $('realm').value !== incoming.realm) return;
    if (publicOnly && (incoming.realm !== d.realm || incoming.league !== d.league)) return;
    if (!publicOnly && ['overview', 'market', 'research', 'arbitrage'].includes(page)) {
      const warning = await ItemNames.load(incoming.realm, incoming.name_version);
      if (revision !== loadRevision || $('realm').value !== incoming.realm) return;
      if (warning) $('msg').textContent = warning;
    }
    if (publicOnly) {
      Object.assign(d, {market_feed: incoming.market_feed, status: incoming.status, enabled: incoming.enabled});
    } else {
      d = incoming;
      $('league').value = d.league;
      options($('leagues'), d.leagues);
      if (page === 'research') options($('materials'), d.market.map(r => r.item), null, id => ItemNames.label(d.realm, id));
    }
    if (page === 'settings') renderMarketSettings();
    if (!publicOnly && page === 'research') render();
    window.moduleContext?.(d.realm, d.league, d.market_feed.latest_hour);
    window.exchangeContext?.(d.realm, d.league, d.market_feed.latest_hour);
    if (scopeChanging && $('msg').textContent === '切換遊戲或聯盟中…') $('msg').textContent = '';
  } catch (error) {
    if (revision === loadRevision) $('msg').textContent = error.message;
  } finally {
    if (!publicOnly && revision === loadRevision) pageLoading = false;
  }
}

function renderMarketSettings() {
  if (document.activeElement !== $('repo')) $('repo').value = d.cloud_repo || '';
  $('enabled').checked = d.enabled;
  $('status').textContent = d.status;
  const feed = d.market_feed;
  const info = ['更新來源 ' + feed.source];
  if (feed.latest_hour != null) info.push('最新完整時段 ' + date(feed.latest_hour) +
    (feed.last_hour_status === 'zero_trades' ? '（零成交）' : ''));
  if (feed.last_success_at != null) info.push('本機最後成功 ' + date(feed.last_success_at));
  if (feed.names_checked) info.push('該時段雙語名稱 ' +
    (feed.names_checked - feed.names_missing) + '／' + feed.names_checked);
  if (feed.upstream_success_at != null) info.push('雲端最後成功 ' + date(feed.upstream_success_at));
  if (feed.pending_hour != null) info.push((feed.state === 'missing' ? '缺少時段 ' : '待同步時段 ') + date(feed.pending_hour));
  if (feed.retry_at != null) info.push('暫緩至 ' + date(feed.retry_at));
  if (feed.detail) info.push(feed.detail);
  $('marketFeed').textContent = info.join(' ｜ ');
}

function render(){table('builds',['日期','流派','裝備','詞綴','採用人數 / 樣本','採用率','變動 pp','前次樣本日','關聯材料','價格 24h','成交量較昨日同時段'],d.builds.map(r=>[r.day,r.build,r.item,r.affix,r.players+' / '+r.sample,fmt(r.players/r.sample*100)+'%',r.delta_pp==null?'—':fmt(r.delta_pp)+' pp',r.previous_day||'—',r.material ? ItemNames.label(d.realm,r.material) : r.item,sign(d.market.find(x=>x.item===(r.material||r.item))?.change24),sign(d.market.find(x=>x.item===(r.material||r.item))?.volume24)]))}
async function post(path,extra){try{let res=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':d.csrf},body:JSON.stringify({realm:$('realm').value,league:$('league').value,...extra})});let a=await res.json();if(!res.ok)throw Error(a.error);$('msg').textContent='已提交';await load();return true}catch(e){$('msg').textContent=e.message;return false}}
$('saveCloud').onclick = () => post('/cloud', {repo: $('repo').value});
$('bday').value = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
$('addBuild').onclick = () => {
  const row = Object.fromEntries(['day', 'build', 'item', 'affix', 'material', 'players', 'sample']
    .map(key => [key, $('b' + key).value]));
  if (!row.day || !row.build || !row.item || row.players === '' || !row.sample) {
    $('msg').textContent = '請填日期、流派、裝備、人數及樣本';
    return;
  }
  post('/build', {rows: [row]});
};
$('importCsv').onclick = async () => {
  const file = $('buildFile').files[0];
  if (file) post('/build_csv', {csv: await file.text()});
  else $('msg').textContent = '請先選擇 CSV 檔案';
};
$('importBuild').onclick = () => {
  try { post('/build', {rows: JSON.parse($('buildJson').value)}); }
  catch (error) { $('msg').textContent = error.message; }
};
$('apply').onclick = () => load(true);
$('realm').onchange = () => { $('league').value = ''; load(true); };
$('enabled').onchange = () => post('/enable', {enabled: $('enabled').checked});
$('refresh').onclick = () => post('/refresh', {});
setInterval(() => {
  if (!document.hidden && ['overview', 'market', 'arbitrage', 'settings'].includes(document.documentElement.dataset.page)) {
    load(false, true);
  }
}, 60000);
