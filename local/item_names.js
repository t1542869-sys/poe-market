'use strict';

const ItemNames = (() => {
  const tables = new Map();
  const pending = new Map();
  const coinIds = {
    C: 'Metadata/Items/Currency/CurrencyRerollRare',
    D: 'Metadata/Items/Currency/CurrencyModValues',
  };
  const normalize = value => String(value ?? '').normalize('NFKC').trim().toLowerCase();
  const compare = new Intl.Collator('zh-Hant').compare;
  const get = (realm, id) => tables.get(realm)?.rows.get(id);
  const label = (realm, id) => get(realm, id)?.label ?? '雙語名稱待匯入';
  const coinId = value => Object.hasOwn(coinIds, value) ? coinIds[value] : value;

  function index(items) {
    const rows = new Map();
    const same = new Map();
    const names = new Map();
    const record = (form, id) => {
      if (!names.has(form)) names.set(form, new Set());
      names.get(form).add(id);
    };
    for (const id of Object.keys(items).sort()) {
      const item = items[id];
      const row = {id, label: item.zh + ' · ' + item.en, forms: [normalize(item.zh), normalize(item.en)]};
      rows.set(id, row);
      const pair = JSON.stringify(row.forms);
      if (!same.has(pair)) same.set(pair, []);
      same.get(pair).push(row);
      for (const form of row.forms) record(form, id);
    }
    for (const group of same.values()) {
      if (group.length > 1) {
        group.forEach((row, i) => { row.label += '（同名 ' + (i + 1) + '／' + group.length + '）'; });
      }
    }
    for (const row of rows.values()) record(normalize(row.label), row.id);
    return {rows, names};
  }

  function load(realm) {
    if (!pending.has(realm)) {
      pending.set(realm, fetch('/item-names?' + new URLSearchParams({realm})).then(response => {
        if (!response.ok) throw Error('名稱資料無法載入');
        return response.json();
      }).then(result => {
        tables.set(realm, index(result.items));
        return result.warning || '';
      }).catch(() => {
        pending.delete(realm);
        return '名稱資料無法載入，請從「雙語道具名稱」檢查或匯入';
      }));
    }
    return pending.get(realm);
  }

  function search(realm, ids, query, limit = 80) {
    const needle = normalize(query);
    const hits = [];
    for (const id of new Set(ids)) {
      const row = get(realm, id);
      if (row?.forms.some(form => form.includes(needle))) {
        hits.push({row, exact: row.forms.includes(needle)});
      }
    }
    hits.sort((a,b) => Number(b.exact)-Number(a.exact) || compare(a.row.label, b.row.label));
    return hits.slice(0,limit).map(hit => hit.row.id);
  }

  function resolve(realm, raw) {
    const candidate = coinId(raw.trim());
    if (get(realm, candidate)) return candidate;
    const hits = tables.get(realm)?.names.get(normalize(raw));
    if (hits?.size > 1) throw Error('有多個同名道具，請用清單選擇正確變體');
    return hits?.size === 1 ? hits.values().next().value : candidate;
  }

  return {label, search, load, coinId, resolve, ids: realm => [...(tables.get(realm)?.rows.keys() || [])]};
})();

(() => {
  const el = id => document.getElementById(id);
  const panel = el('itemNameSetup');
  const realm = el('itemNameRealm');
  const status = el('itemNameStatus');
  const submit = el('itemNameImport');
  let request = 0;

  function explain(result) {
    const unresolved = result.unresolved || [];
    const prefix = result.saved === false ? '覆蓋不足，已保留原名稱資料。' : '';
    const total = result.catalogue == null ? '' : '　可選雙語道具 ' + result.catalogue + ' 筆。';
    const versions = Object.values(result.hashes || {});
    const version = versions.length ? '　' + (result.pinned ? '已核對建議版本' : '本機版本') +
      ' · ' + versions.map(sha => sha.slice(0, 8)).join(' / ') : '';
    status.textContent = prefix + '市場名稱 ' + result.bilingual + '／' + result.observed + '。' + total + version;
    el('itemNameUnresolved').hidden = !unresolved.length;
    el('itemNameMissing').value = unresolved.join('\n');
    el('itemNameReload').hidden = !result.saved;
  }

  async function audit() {
    const version = ++request;
    try {
      const response = await fetch('/item-names/status?' + new URLSearchParams({realm:realm.value}));
      const data = await response.json();
      if (version !== request) return;
      if (!response.ok) throw Error(data.error || '無法讀取名稱覆蓋');
      el('itemNameEnSource').href = data.sources.english;
      el('itemNameZhSource').href = data.sources.traditional;
      explain(data);
    } catch (error) {
      if (version === request) status.textContent = error.message;
    }
  }

  panel.addEventListener('toggle', () => {
    if (panel.open) {
      realm.value = el('realm').value;
      audit();
    }
  });
  realm.addEventListener('change', () => {
    el('itemNameEnglish').value = '';
    el('itemNameTraditional').value = '';
    audit();
  });
  el('itemNameAudit').onclick = audit;
  el('itemNameReload').onclick = () => window.location.reload();
  submit.onclick = async () => {
    const en = el('itemNameEnglish').files[0], zh = el('itemNameTraditional').files[0];
    if (!en || !zh || en.size > 900000 || zh.size > 900000) {
      status.textContent = '請各選一份不超過 900 KB 的英文及繁中 base_items JSON 檔。';
      return;
    }
    const version = ++request;
    submit.disabled = true;
    realm.disabled = true;
    status.textContent = '正在以完整 ID 核對兩份語言檔…';
    try {
      const payload = {realm:realm.value, english:await en.text(), traditional:await zh.text()};
      const response = await fetch('/item-names/import', {
        method:'POST', headers:{'Content-Type':'application/json', 'X-CSRF-Token':d.csrf},
        body:JSON.stringify(payload),
      });
      const result = await response.json();
      if (version !== request) return;
      if (!response.ok && response.status !== 422) throw Error(result.error || '名稱匯入失敗');
      explain(result);
    } catch (error) {
      if (version === request) status.textContent = error.message;
    } finally {
      submit.disabled = false;
      realm.disabled = false;
    }
  };
})();
