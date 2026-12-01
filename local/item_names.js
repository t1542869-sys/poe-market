'use strict';

const ItemNames = (() => {
  const tables = new Map();
  const pending = new Map();
  const observed = new Map();
  const normalize = value => String(value ?? '').normalize('NFKC').trim().toLowerCase();
  const get = (realm, id) => {
    const table = tables.get(realm);
    return table && Object.hasOwn(table, id) ? table[id] : undefined;
  };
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
        observed.set(realm, result.ids || []);
        return result.warning || '';
      }).catch(() => {
        pending.delete(realm);
        return '名稱資料目前無法載入，暫以原始識別顯示';
      }));
    }
    return pending.get(realm);
  }
  function search(realm, ids, query, limit = 80) {
    const needle = normalize(query);
    const values = [...new Set(ids)];
    const exact = id => {
      const row = get(realm, id);
      return [id, row?.en, row?.zh, ...(row?.aliases || [])].some(v => normalize(v) === needle);
    };
    return values.filter(id => matches(realm, id, query))
      .sort((a, b) => Number(exact(b)) - Number(exact(a)) ||
        Number(Boolean(get(realm, b))) - Number(Boolean(get(realm, a))) || label(realm, a).localeCompare(label(realm, b)))
      .slice(0, limit);
  }
  return {label, matches, search, load, ids: realm => [...new Set([...(observed.get(realm) || []), ...Object.keys(tables.get(realm) || {})])], get};
})();
