'use strict';
(() => {
  const state={realm:'',league:'',offset:0,read:0,scope:null};
  const main=$('modules'), rows=$('moduleResults'), details=$('moduleEvidence'), note=$('moduleStatus');
  const storageKey='poe-module-watch-v1';
  let watch=new Set();
  try {watch=new Set(JSON.parse(localStorage.getItem(storageKey)||'[]'));} catch {}
  const time=ts=>ts==null?'未知':new Date(ts*1000).toISOString().slice(0,16).replace('T',' ')+' UTC';
  const pretty=v=>v==null?'未知':Array.isArray(v)?v.join('／'):String(v);
  const statusText={ok:'已讀取',cached:'使用已驗證快取',stale:'離線或來源無回應，顯示最後快取',
    not_published:'雲端尚未發布',source_unavailable:'資料來源目前不可用',not_configured:'外部來源待配置',
    manual_or_unavailable:'尚無合法樣本',manual_import:'人工合法樣本',authorized_inbox:'授權樣本批次',
    not_cached:'本機沒有此交易對的歷史，可在本機儲存補回已發布時段',private:'私人執行資料',
    league_unavailable:'該聯盟沒有可用報告',deferred:'已排入限流等待',error:'上次 更新失敗'};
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
    $('moduleItemLabel').textContent=title;
    for(const id of ['modulePrice','moduleVolume','moduleEvidence'])$(id).replaceChildren();
  }
  const marketKey=row=>JSON.stringify([state.realm,state.league,row.item_id,row.quote_id]);
  async function marketDetail(row) {
    const result=await get('history',{item:row.item_id,coin:row.quote});
    showDetail(row.item_id+' ／ '+row.quote);
    if(row.exchange_path) details.append(node('p','折算路徑 '+row.exchange_path.map(leg=>leg.item_id+' → '+leg.quote_id).join('；')));
    details.append(node('p',statusText[result.status]||result.status));
    chart('modulePrice','本機直接交易均價',result.rows.filter(point=>point.price!=null).map(point=>[point.hour,point.price]),3600);
    chart('moduleVolume','本機成交道具量',result.rows.filter(point=>point.units!=null).map(point=>[point.hour,point.units]),3600);
  }
  function market(data) {
    describe(data);
    if(data.coverage!=null)note.textContent+=' ｜ 涵蓋 '+data.coverage+' 個道具，包括未有直接報價的品項';
    if(data.leagues?.length&&data.status==='league_unavailable')note.textContent+=' ｜ 可用聯盟 '+data.leagues.join('、');
    const entries=data.rows.filter(row=>!$('moduleOnlyWatch').checked||watch.has(marketKey(row)));
    makeTable(rows,['道具','品類','自選','均價','道具量','計價側量','價變 1h / 4h / 24h / 7d','相對量','來源'],
      entries.map(row=>[
        button(row.item_id,()=>marketDetail(row)),row.category,
        button(watch.has(marketKey(row))?'移除':'加入',()=>{
          const key=marketKey(row);
          if(watch.has(key))watch.delete(key);else watch.add(key);
          localStorage.setItem(storageKey,JSON.stringify([...watch]));
          market(data);
        }),
        fmt(row.price,5),fmt(row.units),fmt(row.quote_units),
        [1,4,24,168].map(h=>fmt(row.changes[h],2)).join(' / '),fmt(row.relative_volume),
        row.source_type==='exchange_trade_converted'?'同小時折算':row.state==='zero_trades'?'確認無成交':'GGG 真實成交',
      ]));
    $('modulePaging').hidden=!data.total||data.total<=50;
    $('modulePrev').disabled=state.offset===0;
    $('moduleNext').disabled=state.offset+50>=data.total;
  }
  async function estimateHistory(item) {
    const data=await get('estimates',{league_id:state.scope[1],category:state.scope[2],item_key:item.item_key});
    showDetail(item.name+'（估價）');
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
    makeTable(rows,['道具','變體','Chaos 估價','Divine 估價','參考幣估價','掛單數','真實成交'],
      data.rows.map(row=>[button(row.name,()=>estimateHistory(row)),JSON.stringify(row.variant),
                        row.values.chaosValue,row.values.divineValue,row.values.primaryValue,row.listing_count,'未知']));
  }
  function adoption(data) {
    describe(data);
    makeTable(rows,['道具／技能','類別','部位／基底','詞綴','採用人數','分母','6h / 24h / 7d pp','資料時點','來源'],
      data.rows.map(row=>[row.feature.id,row.feature.kind,[row.feature.slot,row.feature.base].filter(Boolean),
        (row.feature.affixes||[]).map(affix=>affix.id).join('、'),row.sample,row.denominator,
        [6,24,168].map(h=>fmt(row.changes[h].pp)).join(' / '),time(row.observed_at),source(row.source,'查看來源')]));
  }
  function radar(data) {
    describe(data);
    makeTable(rows,['類別','標題或流派','發布時間','取得時間','資料','來源'], [
      ...data.videos.map(row=>['YouTube 原始資料',row.title,time(row.published_at),time(row.observed_at),
                              '原始觀看數 '+pretty(row.original_views),source(row.source_url,'影片')]),
      ...data.guides.map(row=>['合法攻略',row.build,time(row.published_at),time(row.available_at),
                              row.evidence,source(row.source_url,'證據')]),
    ]);
  }
  async function eventDetail(entry) {
    const data=await get('research',{event:entry.path});
    if(!data.event)throw Error(statusText[data.status]||data.status);
    const event=data.event;
    showDetail(event.item_id+' ／ '+time(event.observed_at));
    details.append(node('p',['GGG 成交均價 '+fmt(event.price,6),'單位 '+event.quote_id,
      '品質 '+event.quality,'權重 '+event.weight_state,'原因 '+(event.hypothesis?.description||'未知，待研究')].join(' ｜ ')));
    for(const candidate of event.hypotheses||[]) {
      details.append(node('h4',candidate.kind),node('p',candidate.description),node('p',candidate.observe));
      for(const ref of candidate.support||[])details.append(source(ref.url,ref.source_type),node('br',''));
    }
    for(const text of event.counter_evidence||[])details.append(node('p',text));
    for(const ref of event.source_refs||[])if(/^[0-9a-f]{40}$/.test(ref.source_commit)) {
      details.append(source('https://github.com/t1542869-sys/poe-market/blob/'+ref.source_commit+'/'+ref.raw_path,'GGG 固定來源'),node('br',''));
    }
  }
  function research(data) {
    describe(data);
    const index=data.index;
    if(index)note.textContent+=' ｜ 報告 '+time(index.as_of)+' ｜ GGG 資料 '+time(index.health.latest_hour);
    if(data.health)note.textContent+=' ｜ 已結算訓練樣本 '+data.health.mature_labels;
    const current=(index?.events||[]).filter(row=>row.league===state.league);
    makeTable(rows,['事件','資料品質','研究優先度','狀態'],
      current.map(row=>[button(row.item_id,()=>eventDetail(row)),row.quality,fmt(row.priority,4),row.research_state]));
    if(data.notices?.length)rows.append(node('p','本機提醒 '+data.notices.filter(n=>n.id.startsWith(state.realm+'|'+state.league+'|')).length+' 筆'));
  }
  const render={market,estimates,adoption,radar,research};
  async function refresh() {
    if(!main.open||document.hidden||!state.realm)return;
    const revision=++state.read, selected=$('moduleName').value;
    $('moduleItem').hidden=true;
    $('modulePaging').hidden=true;
    $('moduleFilters').hidden=selected!=='market';
    $('moduleEstimateFilter').hidden=true;
    $('moduleImport').hidden=!['adoption','radar'].includes(selected);
    const params={};
    if(selected==='market') {
      Object.assign(params,{coin:$('moduleCoin').value,search:$('moduleSearch').value,offset:state.offset});
      if($('moduleHour').value)params.hour=Date.parse($('moduleHour').value+'Z')/1000;
    }
    if(selected==='estimates'&&state.scope)Object.assign(params,{league_id:state.scope[1],category:state.scope[2]});
    try {
      const data=await get(selected,params);
      if(revision===state.read&&main.open)render[selected](data);
    } catch(error) { if(revision===state.read)note.textContent=error.message; }
  }
  window.moduleContext=(realm,league)=>{
    if(state.realm===realm&&state.league===league)return;
    Object.assign(state,{realm,league,offset:0,scope:null});
    refresh();
  };
  if(d?.realm)window.moduleContext(d.realm,d.league);
  $('moduleName').onchange=()=>{state.offset=0;refresh();};
  $('moduleLoad').onclick=()=>{state.offset=0;refresh();};
  $('modulePrev').onclick=()=>{state.offset=Math.max(0,state.offset-50);refresh();};
  $('moduleNext').onclick=()=>{state.offset+=50;refresh();};
  $('moduleScope').onchange=()=>{state.scope=JSON.parse($('moduleScope').value);refresh();};
  $('moduleOnlyWatch').onchange=refresh;
  $('moduleCoin').onchange=()=>{state.offset=0;refresh();};
  main.addEventListener('toggle',()=>{if(main.open)refresh();else state.read++;});
  $('moduleImportSave').onclick=async()=>{
    try {
      const file=$('moduleFile').files[0];
      if(!file||file.size>1_000_000)throw Error('請選擇小於 1 MB 的 JSON 資料檔');
      const payload=JSON.parse(await file.text());
      await fetchJSON('/modules/import',{method:'POST',headers:{'Content-Type':'application/json',
        'X-CSRF-Token':d.csrf},body:JSON.stringify({name:$('moduleName').value,realm:state.realm,league:state.league,payload})});
      await refresh();
    } catch(error){note.textContent=error.message;}
  };
})();
