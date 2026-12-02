'use strict';
const assert = require('node:assert/strict');
const {execFileSync, spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {tmpdir} = require('node:os');
const {setTimeout: sleep} = require('node:timers/promises');
const {chromium} = require(process.env.POE_PLAYWRIGHT || 'playwright');

const root = path.resolve(__dirname, '..');
const privateRoot = fs.mkdtempSync(path.join(tmpdir(), 'poe-browser-'));
const env = {...process.env, POE_PRIVATE_ROOT: privateRoot, POE_REPORT_FIXTURE_ROOT: root, POE_ITEM_NAMES_OFFLINE: '1'};
const python = process.env.POE_PYTHON || 'python3';
const base = 'http://127.0.0.1:8765/';
const coin = 'Metadata/Items/Currency/CurrencyRerollRare';

function resources(pid) {
  if (process.platform !== 'linux') return {};
  const stat = fs.readFileSync('/proc/' + pid + '/stat', 'utf8').split(') ')[1].split(' ');
  const status = fs.readFileSync('/proc/' + pid + '/status', 'utf8');
  const rss = Number(status.match(/^VmRSS:\s+(\d+)/m)?.[1]);
  const bytes = fs.readdirSync(privateRoot).reduce((total, name) => total + fs.statSync(path.join(privateRoot, name)).size, 0);
  return {ticks: Number(stat[11]) + Number(stat[12]), rssKiB: rss, bytes};
}

async function main() {
  fs.writeFileSync(path.join(privateRoot, 'browser-fixture'), '');
  const server = spawn(python, ['local/app.py'], {cwd: root, env, stdio: ['ignore','pipe','ignore']});
  let browser, page;
  try {
    const startup = new Promise((resolve, reject) => {
      server.once('error', reject);
      server.once('exit', code => reject(Error('Client exited: ' + code)));
      server.stdout.on('data', data => { if (String(data).includes(base.slice(0,-1))) resolve(); });
    });
    await Promise.race([startup, sleep(8000).then(() => { throw Error('Server startup timed out'); })]);
    browser = await chromium.launch({executablePath: process.env.CHROMIUM_BIN, args:['--no-sandbox']});
    page = await browser.newPage();
    page.setDefaultTimeout(8000);
    const requests = [], errors = [];
    page.on('pageerror', error => errors.push(String(error)));
    page.on('request', request => requests.push(new URL(request.url())));
    const field = id => page.locator('#' + id);
    const has = (id,text) => field(id).filter({hasText:text}).waitFor();
    let game = 'poe1';
    const nav = route => page.locator('#navigation a[href="#/' + game + '/' + route + '"]').click();
    const market = route => page.locator('main > [data-page="market"] a[href="#/' + game + '/' + route + '"]').click();

    await page.goto(base + '#settings');
    const groups = [
      ['navPoE1', ['市場總覽', '市場分析', '通貨匯率', '套利分析', '供需研究']],
      ['navPoE2', ['市場總覽', '市場分析', '通貨匯率', '套利分析']],
      ['navShared', ['系統設定']],
    ];
    for (const [group, labels] of groups) {
      assert.deepEqual(await page.locator('[aria-labelledby="' + group + '"] a').allTextContents(), labels);
    }
    await page.locator('#itemNameSetup > summary').click();
    await has('itemNameStatus','16／');
    await field('itemNameRealm').selectOption('poe2');
    await has('itemNameStatus','6／');
    assert.equal((await page.request.get(base + 'profit')).status(), 404);
    execFileSync(python, ['-m', 'integration.browser_seed'], {cwd: root, env});

    await nav('market');
    await has('moduleStatus', 'Browser Fixture');
    await field('moduleCoin').selectOption('D');
    await field('moduleSearch').fill('崇高石');
    await field('moduleSearch').press('Enter');
    await has('moduleResults', 'Exalted Orb');
    await field('moduleResults').getByRole('button', {name:'加入',exact:true}).first().click();
    await market('watch');
    await has('moduleWatchRows','崇高石');
    await field('moduleWatchRows').getByRole('button',{name:/Exalted Orb/}).click();
    await has('moduleEvidence','兩圖共用時軸');
    await field('modulePrice').locator('svg').waitFor();
    await field('moduleVolume').locator('svg').waitFor();
    await nav('rates');
    await field('rateHistory').locator('tbody tr').first().waitFor();

    await nav('arbitrage');
    await field('arbResults').locator('h3').first().waitFor();
    assert.equal(await field('arbResults').locator('h3').count(), 2);
    await field('arbStart').selectOption(coin);
    await has('arbPending','請套用篩選');
    await field('arbFilter').click();
    await has('arbResults','顯示 1 筆');
    await field('arbResults').locator('summary').first().click();
    await has('arbResults','篩選本金上限');
    await field('arbResults').getByText('查看此路徑過去 24 小時',{exact:true}).click();
    await has('arbResults','有連續時段達標');
    await field('arbReturn').selectOption('custom');
    await has('arbPending','篩選條件無效');
    assert.equal(await field('arbResults').isVisible(),false);
    await field('arbReturnCustom').fill('20');
    await field('arbFilter').click();
    await field('arbResults').getByRole('button',{name:'輸入報價'}).click();
    await field('arbAmount').fill('11');
    for (const [i, quote] of ['3','7','5','2','3','6'].entries()) await field('arbLegs').locator('input').nth(i).fill(quote);
    await field('arbGold').fill('1000');
    await field('arbRecalculate').click();
    await has('arbManualResult','淨收益 3（27.2727%）');

    game = 'poe2';
    await nav('arbitrage');
    await page.waitForFunction(() => document.getElementById('league').value === 'PoE2 Fixture');
    assert.equal(await field('arbManual').isVisible(),false);
    assert.equal(await field('arbAmount').inputValue(), '1');
    assert.equal(await field('arbReturn').inputValue(), '0');
    assert.equal(await page.locator('#pageScope select').count(), 0);
    await nav('market');
    await has('moduleStatus', 'PoE2 Fixture');
    assert.equal(await field('moduleSearch').inputValue(), '');
    assert.equal(await field('moduleCoin').inputValue(), 'C');
    await field('moduleSearch').fill('Exalted Orb');
    await field('moduleSearch').press('Enter');
    await has('moduleResults', '崇高石 · Exalted Orb');
    for (const name of ['research', 'radar', 'adoption', 'estimates']) {
      const result = await page.request.get(base + 'modules?realm=poe2&name=' + name);
      assert.equal(result.status(), 404);
    }

    let unblock;
    const gate = new Promise(resolve => { unblock = resolve; });
    let requested;
    const entered = new Promise(resolve => { requested = resolve; });
    const oldMarket = url => url.pathname === '/modules' && url.searchParams.get('realm') === 'poe2' &&
      url.searchParams.get('name') === 'market' && url.searchParams.get('search') === '混沌石';
    await page.route(oldMarket, async route => {
      const data = await route.fetch();
      requested();
      await gate;
      await route.fulfill({response:data});
    });
    await field('moduleSearch').fill('混沌石');
    await field('moduleSearch').press('Enter');
    await entered;
    game = 'poe1';
    await nav('market');
    await has('moduleStatus', 'Browser Fixture');
    assert.equal(await field('moduleSearch').inputValue(), '崇高石');
    assert.equal(await field('moduleCoin').inputValue(), 'D');
    const finished = page.waitForResponse(response => oldMarket(new URL(response.url())));
    unblock();
    await finished;
    await page.unroute(oldMarket);
    await has('moduleStatus', 'Browser Fixture');
    assert.equal(await field('moduleResults').textContent().then(value => value.includes('PoE2 Fixture')), false);
    await nav('arbitrage');
    assert.equal(await field('arbAmount').inputValue(), '11');
    assert.equal(await field('arbReturnCustom').inputValue(), '20');
    await page.reload();
    await page.waitForFunction(() => document.getElementById('league').value === 'Browser Fixture');
    assert.equal(await field('arbAmount').inputValue(), '11');
    await nav('research');
    await field('moduleName').selectOption('radar');
    await field('moduleGuideSearch').fill('測試');
    await field('moduleResults').getByRole('button',{name:'測試流派'}).click();
    await has('moduleEvidence','整套造價未知');
    await has('moduleEvidence','GGG 直接成交均價');

    await nav('overview');
    await has('overviewMarket','UTC');
    assert.deepEqual(errors, []);
    assert(requests.every(url => url.origin === base.slice(0,-1)));
    console.log('Chromium clean profile smoke passed. Browser requests: ' + requests.length + ', external: 0.');
    const seconds = Number(process.env.POE_IDLE_SECONDS || 0);
    if (seconds > 0) {
      const initial = resources(server.pid), browserRequests = requests.length;
      await sleep(seconds * 1000);
      const end = resources(server.pid);
      const idleRequests = requests.length - browserRequests;
      await page.reload();
      await has('overviewMarket','UTC');
      assert.deepEqual(errors, []);
      assert(requests.every(url => url.origin === base.slice(0,-1)));
      console.log(JSON.stringify({seconds, initial, end, browserRequestsDuringIdle:idleRequests}));
    }
  } catch (error) {
    if (page) console.error(await page.evaluate(() => ({
      page: document.documentElement.dataset.page, scope: currentScope, realm: d.realm,
      league: d.league, hidden: document.hidden, message: $('msg').textContent,
      status: $('moduleStatus').textContent, requests: performance.getEntriesByType('resource').slice(-8).map(r => r.name),
    })));
    throw error;
  } finally {
    if (browser) await browser.close();
    if (server.exitCode == null && server.signalCode == null) {
      await new Promise(resolve => {
        server.once('exit', resolve);
        server.kill();
      });
    }
    fs.rmSync(privateRoot,{recursive:true,force:true});
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
