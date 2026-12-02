'use strict';
(() => {
  const pages = [...document.querySelectorAll('[data-page]')];
  const links = [...$('navigation').querySelectorAll('a')];
  const gameLinks = [...document.querySelectorAll('[data-game-route]')];
  const views = new Set(['overview', 'market', 'watch', 'rates', 'arbitrage', 'research']);
  let route;

  function navigate() {
    const hash = location.hash.slice(1);
    const match = /^\/(poe[12])\/(\w+)$/.exec(hash);
    const settings = hash === '/settings' || hash === 'settings';
    const realm = match?.[1] || currentScope.realm;
    let view = settings ? 'settings' : match?.[2] || hash;
    if (!settings && (!views.has(view) || view === 'research' && realm !== 'poe1')) view = 'overview';
    const next = settings ? '#/settings' : '#/' + realm + '/' + view;
    if (location.hash !== next) history.replaceState(null, '', next);
    if (route === next) return;
    route = next;
    const page = view === 'watch' ? 'market' : view;
    if (settings) $('settingsRealm').value = realm;
    setViewScope(realm, savedLeague(realm));
    document.documentElement.dataset.page = page;
    document.documentElement.dataset.realm = realm;
    $('pageScope').hidden = settings;
    $('currentRealm').textContent = realm.toUpperCase();
    $('overviewResearchSection').hidden = realm !== 'poe1';
    for (const section of pages) section.hidden = section.dataset.page !== page;
    for (const link of links) {
      if (link.hash === (settings ? next : '#/' + realm + '/' + page)) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    for (const link of gameLinks) link.href = '#/' + realm + '/' + link.dataset.gameRoute;
    window.showModulesPage(page, view);
    window.showExchangePage(view);
    load();
  }

  window.addEventListener('hashchange', navigate);
  navigate();
})();
