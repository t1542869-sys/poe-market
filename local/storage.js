'use strict';

(() => {
  async function fetchJson(path, options) {
    const response = await fetch(path, options);
    const data = await response.json();
    if (!response.ok) throw Error(data.error);
    return data;
  }

  function bind(id, action) {
    $(id).onclick = async () => {
      $(id).disabled = true;
      try {
        await action();
      } finally {
        $(id).disabled = false;
      }
    };
  }

  async function storage() {
    const scope = currentScope.revision;
    const data = await fetchJson('/storage');
    if (scope !== currentScope.revision) return;
    const mib = size => fmt(size / 1048576) + ' MiB';
    $('storageUsage').textContent = [
      '公開快取實體 ' + mib(data.public_bytes), '有效資料 ' + mib(data.public_live_bytes), '私人資料庫 ' + mib(data.private_bytes),
      '可回收 ' + mib(data.public_free_bytes), '到期列數 ' + data.expired_rows,
      '遷移備份 ' + mib(data.backup_bytes),
      data.oldest == null ? '暫無公開行情' : '本機時段 ' + date(data.oldest) + ' ～ ' + date(data.latest),
    ].join(' ｜ ');
    $('cacheDays').value = data.days;
    $('cacheMib').value = data.mib;
    $('cacheBackup').hidden = !data.backup_bytes;
  }
  function storageAction(path, data) {
    if (d.realm !== currentScope.realm) throw Error('請等候設定載入');
    return fetchJson('/storage/' + path, {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': d.csrf},
      body: JSON.stringify({realm: currentScope.realm, ...data}),
    });
  }
  bind('cacheRestore', async () => {
    const scope = currentScope.revision;
    try {
      const first = Date.parse($('cacheStart').value + 'Z') / 1000;
      if (!Number.isInteger(first) || first % 3600) throw Error('請選擇 UTC 整點');
      const result = await storageAction('restore', {first, count: $('cacheHours').value});
      if (scope !== currentScope.revision) return;
      $('storageResult').textContent = '已補回 ' + result.restored.length + '，已有 ' +
        result.cached.length + '，缺失 ' + result.missing.length + ' 個小時';
      await storage();
    } catch (error) {
      if (scope === currentScope.revision) $('storageResult').textContent = error.message;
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
  $('storage').addEventListener('toggle', () => { if (document.documentElement.dataset.page === 'settings' && $('storage').open) storage().catch(console.error); });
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
})();
