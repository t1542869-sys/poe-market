'use strict';

const ItemNames = (() => {
  const tables = new Map();
  const pending = new Map();
  const normalize = value => String(value ?? '').normalize('NFKC').trim().toLowerCase();
  const get = (realm, id) => tables.get(realm)?.[id];
  const label = (realm, id) => {
    const row = get(realm, id);
    return row ? row.zh + ' · ' + row.en : String(id ?? '').split('/').pop();
  };
  function matches(realm, id, query) {
    const row = get(realm, id);
    const needle = normalize(query);
    return [id, row?.en, row?.zh, ...(row?.aliases || [])].some(value => normalize(value).includes(needle));
  }
  function load(realm) {
    if (!pending.has(realm)) {
      pending.set(realm, fetch('/item-names?' + new URLSearchParams({realm})).then(response => {
        if (!response.ok) throw Error('名稱資料無法載入');
        return response.json();
      }).then(result => {
        tables.set(realm, result.items);
        return result.warning || '';
      }).catch(() => {
        pending.delete(realm);
        return '名稱資料目前無法載入，暫以原始識別顯示';
      }));
    }
    return pending.get(realm);
  }
  return {label, matches, load, ids: realm => Object.keys(tables.get(realm) || {}), get};
})();
