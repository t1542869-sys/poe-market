'use strict';
(() => {
  const pages = [...document.querySelectorAll('[data-page]')];
  const links = [...$('navigation').querySelectorAll('a')];
  let route;

  function navigate() {
    const hash = location.hash.slice(1);
    const marketPage = ['watch', 'rates', 'arbitrage'].includes(hash);
    const requested = marketPage ? 'market' : hash;
    const page = pages.some(section => section.dataset.page === requested) ? requested : 'overview';
    const next = marketPage ? hash : page;
    if (route === next) return;
    route = next;
    document.documentElement.dataset.page = page;
    for (const section of pages) section.hidden = section.dataset.page !== page;
    for (const link of links) {
      if (link.hash === '#' + page) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    window.showModulesPage(page, route);
    window.showExchangePage(route);
    if (page === 'profit' || page === 'settings') {
      $(page === 'profit' ? 'profitMessage' : 'settingsProfitMessage').append($('pMessage'));
      $('pMessage').hidden = false;
    }
    load();
  }

  window.addEventListener('hashchange', navigate);
  navigate();
})();
