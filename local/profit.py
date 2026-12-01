"""Local sessions, inventory snapshots, and reproducible profit accounting."""

import csv
import io
import json
import math
import re
import sqlite3
from contextlib import contextmanager

COINS = {
    'C': 'Metadata/Items/Currency/CurrencyRerollRare',
    'D': 'Metadata/Items/Currency/CurrencyModValues',
}
HOUR = 3600
MAX_PRICE_AGE = 4 * HOUR
MAX_TICK_GAP = 20
MAX_ITEMS = 200
MAX_UNITS = 2**53 - 1
MAX_PRICE = 1e18
SCHEMA_VERSION = 4
MAX_STASH_ITEMS = 3000


def migrate(db, now):
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if not 0 <= version <= SCHEMA_VERSION:
        raise ValueError('本機資料庫版本不相容')
    if version < 1:
        migrate_initial(db, now)
    if version < 2:
        migrate_boundaries(db)
    if version < 3:
        with write(db):
            db.execute('ALTER TABLE profit_sessions ADD COLUMN exilence_scope TEXT')
            db.execute('ALTER TABLE profit_snapshots ADD COLUMN captured_ms INTEGER')
            db.execute('ALTER TABLE profit_snapshots ADD COLUMN operated_at INTEGER')
            db.execute('PRAGMA user_version = 3')
    if version < 4:
        with write(db):
            db.execute("ALTER TABLE profit_sessions ADD COLUMN item_mode TEXT NOT NULL DEFAULT 'fixed'")
            db.execute('PRAGMA user_version = 4')


def migrate_initial(db, now):
    db.executescript(f"""
        BEGIN IMMEDIATE;
        ALTER TABLE market ADD COLUMN observed_at INTEGER;
        ALTER TABLE market ADD COLUMN price_origin TEXT;
        UPDATE market SET observed_at = {int(now)}, price_origin = 'GGG（既有本機資料）';
        CREATE TABLE profit_sessions(
            id INTEGER PRIMARY KEY, realm TEXT NOT NULL, league TEXT NOT NULL,
            quote TEXT NOT NULL, strategy TEXT NOT NULL, scope TEXT NOT NULL,
            items TEXT NOT NULL, tabs TEXT NOT NULL, cadence INTEGER NOT NULL,
            created_at INTEGER NOT NULL, state TEXT NOT NULL, ended_at INTEGER,
            elapsed INTEGER NOT NULL DEFAULT 0, clock_at INTEGER,
            retry_at INTEGER, status TEXT, revision INTEGER NOT NULL DEFAULT 0
        );
        CREATE UNIQUE INDEX profit_running ON profit_sessions(state) WHERE state = 'running';
        CREATE UNIQUE INDEX profit_open ON profit_sessions(realm, league) WHERE state <> 'ended';
        CREATE TABLE profit_snapshots(
            id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES profit_sessions(id),
            ts INTEGER NOT NULL, elapsed INTEGER NOT NULL, source TEXT NOT NULL,
            request_id TEXT NOT NULL, complete INTEGER NOT NULL, reviewed INTEGER NOT NULL,
            maps INTEGER NOT NULL, valuation TEXT NOT NULL,
            UNIQUE(session_id, request_id), UNIQUE(session_id, elapsed)
        );
        CREATE TABLE profit_items(
            snapshot_id INTEGER NOT NULL REFERENCES profit_snapshots(id),
            item TEXT NOT NULL, units INTEGER, price TEXT NOT NULL,
            PRIMARY KEY(snapshot_id, item)
        );
        CREATE TABLE profit_flows(
            snapshot_id INTEGER NOT NULL REFERENCES profit_snapshots(id),
            kind TEXT NOT NULL, item TEXT NOT NULL, units INTEGER NOT NULL,
            note TEXT NOT NULL, price TEXT NOT NULL
        );
        CREATE TABLE profit_trades(
            id INTEGER PRIMARY KEY, realm TEXT NOT NULL, league TEXT NOT NULL,
            quote TEXT NOT NULL, ts INTEGER NOT NULL, kind TEXT NOT NULL,
            item TEXT NOT NULL, units INTEGER NOT NULL, settlement REAL NOT NULL,
            basis REAL, fees REAL NOT NULL, note TEXT NOT NULL,
            request_id TEXT NOT NULL UNIQUE
        );
        CREATE INDEX profit_trades_context ON profit_trades(realm, league, ts);
        PRAGMA user_version = 1;
        COMMIT;
    """)


def migrate_boundaries(db):
    # A new baseline can share the previous phase's final elapsed time.
    db.execute('PRAGMA foreign_keys=OFF')
    try:
        db.executescript("""
            BEGIN IMMEDIATE;
            ALTER TABLE profit_sessions ADD COLUMN phase INTEGER NOT NULL DEFAULT 0;
            ALTER TABLE profit_sessions ADD COLUMN stopped_at INTEGER;
            UPDATE profit_sessions SET phase=1 WHERE state='paused';
            CREATE TABLE profit_snapshots_next(
                id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES profit_sessions(id),
                ts INTEGER NOT NULL, elapsed INTEGER NOT NULL, source TEXT NOT NULL,
                request_id TEXT NOT NULL, complete INTEGER NOT NULL, reviewed INTEGER NOT NULL,
                maps INTEGER NOT NULL, valuation TEXT NOT NULL, phase INTEGER NOT NULL,
                UNIQUE(session_id, request_id), UNIQUE(session_id, phase, elapsed)
            );
            INSERT INTO profit_snapshots_next SELECT *, 0 FROM profit_snapshots;
            DROP TABLE profit_snapshots;
            ALTER TABLE profit_snapshots_next RENAME TO profit_snapshots;
            PRAGMA user_version = 2;
        """)
        if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
            raise ValueError('收益資料遷移後的關聯驗證失敗')
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.execute('PRAGMA foreign_keys=ON')


@contextmanager
def write(db):
    try:
        db.execute('BEGIN IMMEDIATE')
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def text(value, limit=200, required=True):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError('文字欄位格式或長度無效')
    value = value.strip()
    if required and not value:
        raise ValueError('請填寫必填欄位')
    return value


def item_id(value):
    value = text(value, 300)
    return COINS.get(value.upper(), value)


def integer(value, minimum=0, maximum=MAX_UNITS):
    if isinstance(value, str) and re.fullmatch(r'[0-9]{1,16}', value.strip()):
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'請輸入 {minimum} 至 {maximum} 的整數')
    return value


def amount(value, optional=False):
    if optional and value in (None, ''):
        return None
    if isinstance(value, bool):
        raise ValueError('請輸入有效的非負金額')
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('請輸入有效的非負金額') from None
    if not math.isfinite(result) or not 0 <= result <= MAX_PRICE:
        raise ValueError('請輸入有效的非負金額')
    return result


def recover(db):
    with db:
        db.execute("""
            UPDATE profit_sessions SET state='paused', stopped_at=clock_at, clock_at=NULL,
                status='程式重啟，恢復後請建立新基準', phase=phase+1, revision=revision+1
            WHERE state='running'
        """)


def advance(db, now):
    """Credit short, consecutive checkpoints while the local process is running."""
    row = db.execute("SELECT id,clock_at FROM profit_sessions WHERE state='running'").fetchone()
    if row is None:
        return
    gap = now - row['clock_at']
    if 0 <= gap <= MAX_TICK_GAP:
        db.execute('UPDATE profit_sessions SET elapsed=elapsed+?, clock_at=? WHERE id=?',
                   (gap, now, row['id']))
    else:
        db.execute("""
            UPDATE profit_sessions SET state='paused', stopped_at=clock_at, clock_at=NULL,
                status='計時中斷，恢復後請建立新基準', phase=phase+1, revision=revision+1 WHERE id=?
        """, (row['id'],))


def session_row(db, sid, realm, league):
    session = db.execute('SELECT * FROM profit_sessions WHERE id=? AND realm=? AND league=?',
                         (sid, realm, league)).fetchone()
    if session is None:
        raise ValueError('找不到這個遊戲及聯盟的收益場次')
    return session


def parse_items(raw_items):
    items = {}
    for line in text(raw_items, 40_000).splitlines():
        if not line.strip():
            continue
        raw, _, match = line.partition('|')
        item = item_id(raw)
        if item in items:
            raise ValueError('監控道具 ID 重複')
        items[item] = text(match, required=False)
    if not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError(f'請選擇 1 至 {MAX_ITEMS} 種道具')
    return items


def start(db, realm, league, form, now, capture=None):
    league = text(league)
    quote = form['quote']
    cadence = integer(form['cadence'])
    if realm not in ('poe1', 'poe2') or quote not in COINS or cadence not in (15, 30):
        raise ValueError('遊戲、計價幣或提醒間隔無效')
    auto_items = capture is not None and form.get('auto_items') is True
    mode = 'stash' if auto_items else 'editable' if realm == 'poe2' and form.get('editable') is True else 'fixed'
    items = {item: '' for item in capture.values} if auto_items else parse_items(form['items'])
    if auto_items and not 0 < len(items) <= MAX_STASH_ITEMS:
        raise ValueError('最新快照沒有可辨識的道具，或道具數超出上限')
    tabs = form.get('tabs', [])
    if (not isinstance(tabs, list) or len(tabs) > 8
            or any(not isinstance(t, str) or not re.fullmatch(r'[0-9a-f]{10}(?:/[0-9a-f]{10})?', t) for t in tabs)
            or len(set(tabs)) != len(tabs)
            or any('/' in tab and tab.split('/')[0] in tabs for tab in tabs)):
        raise ValueError('請選擇最多 8 個互不重疊的倉庫頁')
    if capture is not None and (tabs or realm != 'poe1'):
        raise ValueError('Exilence 場次僅供 PoE1，來源須一致')
    if tabs and (realm != 'poe1' or not all(items.values()) or len(set(items.values())) != len(items)):
        raise ValueError('PoE1 自動讀取需要為每種道具指定唯一的官方英文 baseType')
    with write(db):
        advance(db, now)
        try:
            result = db.execute("""
                INSERT INTO profit_sessions(realm,league,quote,strategy,scope,items,tabs,cadence,
                                            created_at,state,clock_at,exilence_scope,item_mode)
                VALUES(?,?,?,?,?,?,?,?,?,'running',?,?,?)
            """, (realm, league, quote, text(form['strategy']), text(form['scope']),
                  json.dumps(items, ensure_ascii=False), json.dumps(sorted(tabs)), cadence * 60, now, now,
                  capture.scope if capture is not None else None, mode))
        except sqlite3.IntegrityError:
            raise ValueError('請先暫停正在計時的場次，或結束同聯盟的既有場次') from None
        sid = result.lastrowid
        if capture is not None:
            save_snapshot(db, realm, league, sid, '', {}, now, 'exilence', capture=capture)
        return sid


def set_session_state(db, row, state, now):
    leaving_play = row['state'] == 'running' and state != 'running'
    pause_boundary = leaving_play and state == 'paused'
    stopped_at = now if leaving_play else row['stopped_at']
    try:
        db.execute("""
            UPDATE profit_sessions SET state=?,clock_at=?,stopped_at=?,ended_at=?,status=NULL,
                phase=phase+?,revision=revision+1 WHERE id=?
        """, (state, now if state == 'running' else None, stopped_at,
              now if state == 'ended' else None, pause_boundary, row['id']))
    except sqlite3.IntegrityError:
        raise ValueError('請先暫停其他正在計時的場次') from None


def transition(db, realm, league, sid, action, now, discard=False, capture=None):
    with write(db):
        advance(db, now)
        row = session_row(db, sid, realm, league)
        transitions = {('running', 'pause'): 'paused', ('paused', 'pause'): 'paused',
                       ('paused', 'resume'): 'running', ('running', 'end'): 'ended',
                       ('paused', 'end'): 'ended'}
        state = transitions.get((row['state'], action))
        if state is None:
            raise ValueError('這個場次無法執行該操作')
        if state == 'ended' and discard is not True:
            last = preceding(db, sid)
            if last is None:
                raise ValueError('尚無期初快照，請先建立基準或明確略過快照後結束')
            if last['elapsed'] < row['elapsed']:
                raise ValueError('仍有未快照的有效時間，請儲存最後快照或確認略過')
        if action == 'resume' and row['exilence_scope']:
            if capture is None or capture.captured_ms <= (row['stopped_at'] or 0) * 1000:
                raise ValueError('請等待暫停後的下一筆 Exilence 快照，再繼續統計')
        set_session_state(db, row, state, now)
        if capture is not None:
            save_snapshot(db, realm, league, sid, '', {}, now, 'exilence', capture=capture)


def market_leg(db, realm, league, item, quote, at):
    row = db.execute("""
        SELECT hour,observed_at,price,price_origin FROM market
        WHERE realm=? AND league=? AND item=? AND quote=?
          AND hour BETWEEN ? AND ? AND observed_at<=? AND price>0
        ORDER BY hour DESC LIMIT 1
    """, (realm, league, item, quote, at - HOUR - MAX_PRICE_AGE, at - HOUR, at)).fetchone()
    if row is None:
        return None
    return dict(row, start=item, end=quote)


def price_at(db, session, item, at, manual=None):
    quote = COINS[session['quote']]
    if item == quote:
        return {'value': 1, 'source': 'quote', 'legs': []}
    realm, league = session['realm'], session['league']
    direct = market_leg(db, realm, league, item, quote, at)
    if direct:
        return {'value': direct['price'], 'source': 'exchange', 'legs': [direct]}
    bridge = COINS['D' if session['quote'] == 'C' else 'C']
    if bridge != item:
        first = market_leg(db, realm, league, item, bridge, at)
        second = market_leg(db, realm, league, bridge, quote, at) if first else None
        if first and second:
            return {'value': first['price'] * second['price'], 'source': 'exchange', 'legs': [first, second]}
    if manual is not None:
        return {'value': manual, 'source': 'manual', 'legs': [], 'at': at}
    old = db.execute("""
        SELECT 1 FROM market WHERE realm=? AND league=? AND item=? AND quote IN (?,?)
          AND hour<=? AND observed_at<=? LIMIT 1
    """, (realm, league, item, quote, bridge, at - HOUR, at)).fetchone()
    return {'value': None, 'source': 'stale_or_no_route' if old else 'missing', 'legs': []}


def csv_items(raw, resolve=item_id):
    reader = csv.DictReader(io.StringIO(raw.lstrip('\ufeff'), newline=''))
    if reader.fieldnames not in (['item', 'quantity'], ['item', 'quantity', 'price']):
        raise ValueError('CSV 欄位需為 item,quantity 或 item,quantity,price')
    items = {}
    for row in reader:
        if None in row or row['quantity'] is None:
            raise ValueError('CSV 欄位數量不符')
        item = resolve(row['item'])
        if item in items:
            raise ValueError('CSV 道具 ID 重複')
        items[item] = {'quantity': row['quantity'], 'price': row.get('price')}
    return items


def item_values(db, session, given, source, now, items):
    if not isinstance(given, dict) or given.keys() - items.keys():
        raise ValueError('快照含監控範圍以外的道具')
    result = {}
    for item in items:
        row = given.get(item, {})
        raw = row.get('quantity')
        units = None if raw in (None, '') else integer(raw)
        price = price_at(db, session, item, now, amount(row.get('price'), optional=True))
        result[item] = {'units': units, 'price': price}
    if all(row['units'] is None for row in result.values()):
        raise ValueError('請填寫至少一種道具的數量，確認為零時請輸入 0')
    if source == 'auto' and any(row['units'] is None for row in result.values()):
        raise ValueError('倉庫資料不完整，本次未保存')
    return result


def saved_items(db, snapshot_id):
    return {
        row['item']: {'units': row['units'], 'price': json.loads(row['price'])}
        for row in db.execute('SELECT * FROM profit_items WHERE snapshot_id=? ORDER BY item', (snapshot_id,))
    }


def preceding(db, sid, snapshot_id=None, phase=None):
    return db.execute("""
        SELECT * FROM profit_snapshots WHERE session_id=?
            AND (? IS NULL OR id<?) AND (? IS NULL OR phase=?)
        ORDER BY id DESC LIMIT 1
    """, (sid, snapshot_id, snapshot_id, phase, phase)).fetchone()


def interval(db, session, previous, current, at, flows, reviewed, preserved_prices=None, unmapped=0):
    unknown = [item for item, row in current.items() if row['units'] is None]
    unpriced = [item for item, row in current.items() if row['units'] and row['price']['value'] is None]
    summary = dict(state='baseline', unknown=unknown, unpriced=unpriced, comparable=0, total=0,
                   quantity=None, change=None, asset=None, external=None, outside_cost=None, inside_cost=None, net=None,
                   missing=[], references={}, covered_values={}, unmapped=unmapped)
    if previous is None:
        if flows:
            raise ValueError('期初快照尚無區間可登記移轉或成本')
        return summary, []

    old = saved_items(db, previous['id'])
    base_prices = {}
    net_qty, price_change = [], []
    missing = []
    changed = current.keys() ^ old.keys()
    coverage_items = changed | {item for item in current.keys() & old.keys()
                                if current[item]['units'] != 0 or old[item]['units'] != 0}
    for item in coverage_items:
        if item in changed:
            missing.append(item)
            continue
        q0, q1 = old[item]['units'], current[item]['units']
        p0, p1 = old[item]['price'], current[item]['price']
        if q0 is None or q1 is None:
            missing.append(item)
            continue
        if p0['value'] is None and q0 == 0 and p1['value'] is not None:
            p0 = dict(p1, reference_at=at)
            summary['references'][item] = p0
        if p0['value'] is None or (q1 != 0 and p1['value'] is None):
            missing.append(item)
            continue
        base_prices[item] = p0
        quantity_value = (q1 - q0) * p0['value']
        hold_value = q1 * (p1['value'] - p0['value']) if q1 else 0
        net_qty.append(quantity_value)
        price_change.append(hold_value)
        summary['covered_values'][item] = {'quantity': quantity_value, 'change': hold_value}

    priced_flows = []
    external, covered_external, costs, inside = [], [], [], []
    flow_missing = False
    preserved_prices = preserved_prices or {}
    for flow in flows:
        kind = flow['kind']
        if kind not in ('in', 'out', 'outside_cost', 'inside_cost', 'internal'):
            raise ValueError('移轉或成本類型無效')
        item = item_id(flow['item'])
        units = integer(flow['units'], minimum=1)
        if kind == 'internal':
            price = {'value': None, 'source': 'internal', 'legs': []}
        else:
            if kind != 'outside_cost' and item not in current:
                raise ValueError('轉入或轉出的道具須在此場次的監控範圍內')
            price = base_prices.get(item) or (old[item]['price'] if item in old else
                                            preserved_prices.get((kind, item)) or
                                            price_at(db, session, item, previous['ts']))
            value = price['value']
            if value is None:
                if kind != 'inside_cost':
                    flow_missing = True
                    missing.append(item)
            elif kind == 'inside_cost':
                inside.append(units * value)
            elif kind == 'outside_cost':
                costs.append(units * value)
            else:
                movement = units * value * (1 if kind == 'in' else -1)
                external.append(movement)
                if item in base_prices:
                    covered_external.append(movement)
        priced_flows.append((kind, item, units, text(flow.get('note', ''), required=False), price))

    has_trades = db.execute("""
        SELECT 1 FROM profit_trades WHERE realm=? AND league=? AND ts>=? AND ts<=? LIMIT 1
    """, (session['realm'], session['league'], previous['ts'], at)).fetchone() is not None
    comparable = len(net_qty)
    scope_complete = not unknown and not unmapped and previous['complete']
    qty_value = math.fsum(net_qty) if comparable or not coverage_items else None
    holding = math.fsum(price_change) if qty_value is not None else None
    outside = math.fsum(costs) if not flow_missing else None
    net_external = math.fsum(external) if not flow_missing else None
    if not scope_complete or missing:
        state = 'incomplete'
    elif not reviewed or has_trades:
        state = 'unclassified'
    else:
        state = 'farming'
    known_net = (qty_value - math.fsum(covered_external) - math.fsum(costs)
                 if state == 'incomplete' and reviewed and not has_trades and comparable else None)
    summary.update(state=state, comparable=comparable, total=len(coverage_items) + unmapped,
                   quantity=qty_value, change=holding, asset=qty_value + holding if holding is not None else None,
                   external=net_external, outside_cost=outside,
                   inside_cost=None if any(f[0] == 'inside_cost' and f[4]['value'] is None for f in priced_flows)
                   else math.fsum(inside),
                   net=qty_value - net_external - outside if state == 'farming' else None,
                   known_net=known_net,
                   missing=sorted(set(missing)))
    return summary, priced_flows


def save_flows(db, snapshot_id, flows):
    db.execute('DELETE FROM profit_flows WHERE snapshot_id=?', (snapshot_id,))
    db.executemany('INSERT INTO profit_flows VALUES(?,?,?,?,?,?)', [
        (snapshot_id, kind, item, units, note, json.dumps(price, ensure_ascii=False))
        for kind, item, units, note, price in flows
    ])


def review_fields(form):
    reviewed = form.get('reviewed', False)
    if type(reviewed) is not bool:
        raise ValueError('分類格式無效')
    maps = integer(form.get('maps', 0), maximum=100_000)
    flows = form.get('flows', [])
    if not isinstance(flows, list) or len(flows) > MAX_ITEMS:
        raise ValueError('移轉記錄數量無效')
    return reviewed, maps, flows


def snapshot(db, realm, league, sid, key, form, now, source='manual', due_from=None, revision=None, capture=None,
             csv_values=None):
    with write(db):
        advance(db, now)
        return save_snapshot(db, realm, league, sid, key, form, now, source, due_from, revision, capture, csv_values)


def save_snapshot(db, realm, league, sid, key, form, now, source,
                  due_from=None, revision=None, capture=None, csv_values=None):
    finish = form.get('finish')
    if finish not in (None, 'pause', 'end') or (finish and source == 'auto'):
        raise ValueError('快照操作無效')
    session = session_row(db, sid, realm, league)
    using_exilence = capture is not None
    if using_exilence != bool(session['exilence_scope']) or using_exilence != (source == 'exilence'):
        raise ValueError('此場次須沿用原本的快照來源')
    at = now
    captured_ms = operated_at = None
    if capture is not None:
        if session['exilence_scope'] != capture.scope:
            raise ValueError('Exilence 設定檔、倉庫或道具範圍已變更，請另開場次')
        captured_ms, operated_at = capture.captured_ms, now
        at = captured_ms // 1000
        key = f'exilence-{capture.id}'
        form = dict(form, values=capture.values)
    existing = db.execute('SELECT id FROM profit_snapshots WHERE session_id=? AND request_id=?',
                          (sid, key)).fetchone()
    if existing:
        if capture is not None:
            raise ValueError('此筆 Exilence 快照已使用，請等待下一筆')
        return existing['id']
    last = preceding(db, sid)
    previous = preceding(db, sid, phase=session['phase'])
    mapping = capture.mapping if capture is not None else None
    if mapping is not None and last:
        last_mapping = json.loads(last['valuation']).get('exilence_mapping') or {}
        if last_mapping.get('reference') and last_mapping['reference'] != mapping['reference']:
            raise ValueError('Exilence 身分參照已變更，請確認尾段後另開場次')
    if source == 'auto':
        if (session['state'] != 'running' or revision != session['revision']
                or (previous['id'] if previous else 0) != due_from):
            return None
        if previous and session['elapsed'] - previous['elapsed'] < session['cadence']:
            return None
    if session['state'] != 'running':
        raise ValueError('場次已結束' if session['state'] == 'ended' else '請先繼續計時，再建立新基準')
    if ('expected_phase' in form and form['expected_phase'] != session['phase']
            or 'expected_snapshot' in form and form['expected_snapshot'] != (last['id'] if last else 0)):
        raise ValueError('場次或上一筆快照已更新，請核對本段後再儲存')
    if finish and previous is None:
        raise ValueError('尚無本段的期初快照，請先建立基準')
    if capture is not None and last and captured_ms <= last['captured_ms']:
        raise ValueError('Exilence 快照時間須晚於上一筆')
    if (previous and session['elapsed'] <= previous['elapsed']) or (last and at < last['ts']):
        raise ValueError('本區間尚無新增有效時間，請先繼續計時')
    tracked = json.loads(session['items'])
    given = (csv_values if csv_values is not None else csv_items(form['csv'])) if source == 'csv' else form['values']
    if session['item_mode'] == 'stash':
        tracked.update(dict.fromkeys(given, ''))
        if len(tracked) > MAX_STASH_ITEMS:
            raise ValueError('倉庫監控道具數超出上限')
    if session['item_mode'] == 'editable' and source in ('manual', 'csv'):
        if not isinstance(given, dict) or not 1 <= len(given) <= MAX_ITEMS:
            raise ValueError(f'請選擇 1 至 {MAX_ITEMS} 種道具')
        if source == 'csv':
            tracked.update(dict.fromkeys(given, ''))
            if len(tracked) > MAX_ITEMS:
                raise ValueError(f'請選擇 1 至 {MAX_ITEMS} 種道具')
        else:
            tracked = dict.fromkeys(given, '')
            if any(item_id(ident) != ident for ident in tracked):
                raise ValueError('請使用選單選擇道具')
    items = item_values(db, session, given, source, at, tracked)
    reviewed, maps, flows = review_fields(form)
    unmapped = capture.unmapped if capture is not None else 0
    summary, priced_flows = interval(db, session, previous, items, at, flows, reviewed, unmapped=unmapped)
    if mapping is not None:
        summary['exilence_mapping'] = mapping
    result = db.execute("""
        INSERT INTO profit_snapshots(session_id,ts,elapsed,source,request_id,complete,reviewed,maps,valuation,phase,
                                     captured_ms,operated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
    """, (sid, at, session['elapsed'], source, key, not summary['unknown'] and not unmapped, reviewed, maps,
          json.dumps(summary, ensure_ascii=False), session['phase'], captured_ms, operated_at))
    snapshot_id = result.lastrowid
    db.executemany('INSERT INTO profit_items VALUES(?,?,?,?)', [
        (snapshot_id, item, row['units'], json.dumps(row['price'], ensure_ascii=False))
        for item, row in items.items()
    ])
    save_flows(db, snapshot_id, priced_flows)
    db.execute('UPDATE profit_sessions SET retry_at=NULL, status=NULL, items=? WHERE id=?',
               (json.dumps(tracked, ensure_ascii=False), sid))
    if finish:
        set_session_state(db, session, 'paused' if finish == 'pause' else 'ended', now)
    return snapshot_id


def review(db, realm, league, sid, snapshot_id, form):
    with write(db):
        session = session_row(db, sid, realm, league)
        row = db.execute('SELECT * FROM profit_snapshots WHERE id=? AND session_id=?', (snapshot_id, sid)).fetchone()
        if row is None:
            raise ValueError('找不到這筆快照')
        previous = preceding(db, sid, snapshot_id, phase=row['phase'])
        if previous is None:
            raise ValueError('期初快照沒有區間可分類')
        reviewed, maps, flows = review_fields(form)
        items = saved_items(db, snapshot_id)
        preserved = {(flow['kind'], flow['item']): json.loads(flow['price']) for flow in
                     db.execute('SELECT kind,item,price FROM profit_flows WHERE snapshot_id=?', (snapshot_id,))}
        prior_valuation = json.loads(row['valuation'])
        unmapped = prior_valuation.get('unmapped', 0)
        summary, priced_flows = interval(db, session, previous, items, row['ts'], flows, reviewed, preserved, unmapped)
        if 'exilence_mapping' in prior_valuation:
            summary['exilence_mapping'] = prior_valuation['exilence_mapping']
        save_flows(db, snapshot_id, priced_flows)
        db.execute('UPDATE profit_snapshots SET reviewed=?,maps=?,valuation=? WHERE id=?',
                   (reviewed, maps, json.dumps(summary, ensure_ascii=False), snapshot_id))


def trade(db, realm, league, form, now):
    quote, kind = form['quote'], form['kind']
    if quote not in COINS or kind not in ('sale', 'buy', 'exchange'):
        raise ValueError('計價幣或交易類型無效')
    basis = amount(form.get('basis'), optional=True) if kind == 'sale' else None
    with db:
        db.execute("""
            INSERT INTO profit_trades(realm,league,quote,ts,kind,item,units,settlement,basis,fees,note,request_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(request_id) DO NOTHING
        """, (realm, text(league), quote, now, kind, item_id(form['item']), integer(form['units'], 1),
              amount(form['settlement']), basis, amount(form.get('fees', 0)),
              text(form.get('note', ''), required=False), text(form['key'], 100)))


def automatic_candidate(db, now):
    with write(db):
        advance(db, now)
        session = db.execute("""
            SELECT * FROM profit_sessions WHERE state='running' AND tabs<>'[]'
            AND (retry_at IS NULL OR retry_at<=?)
        """, (now,)).fetchone()
        if session is None:
            return None
        last = preceding(db, session['id'], phase=session['phase'])
        if last and session['elapsed'] - last['elapsed'] < session['cadence']:
            return None
        return session, last['id'] if last else 0


def automatic_failure(db, sid, message, retry_at):
    with db:
        db.execute('UPDATE profit_sessions SET status=?, retry_at=? WHERE id=? AND state=\'running\'',
                   (message, retry_at, sid))


def scope_key(session):
    return json.dumps([session['scope'], [] if session['item_mode'] == 'stash' else sorted(json.loads(session['items'])),
                       json.loads(session['tabs']), session['exilence_scope']], ensure_ascii=False)


def unsaved_interval(session, last):
    elapsed = session['elapsed'] - (last['elapsed'] if last else 0)
    ended = session['state'] == 'ended'
    if not elapsed and (not ended or last):
        return None
    state = ('unbaselined' if last is None else 'discarded') if ended else 'unsnapped'
    cutoff = session['clock_at'] or session['stopped_at'] or session['ended_at']
    return dict(id=None, session_id=session['id'], ts=cutoff or session['created_at'],
                seconds=elapsed, maps=0, source='unsaved', phase=session['phase'],
                strategy=session['strategy'], scope=session['scope'], quote=session['quote'],
                scope_key=scope_key(session), valuation=dict(state=state, net=None))


def active_session(db, realm, league, include_items=True):
    row = db.execute("SELECT * FROM profit_sessions WHERE realm=? AND league=? AND state<>'ended'",
                     (realm, league)).fetchone()
    if row is None:
        return None, None
    last = preceding(db, row['id'])
    previous = last if last and last['phase'] == row['phase'] else None
    session = dict(row)
    session['items'] = json.loads(session['items'])
    session['tabs'] = json.loads(session['tabs'])
    if include_items:
        session['previous'] = saved_items(db, last['id']) if last else {}
    session['has_baseline'] = previous is not None
    session['last_snapshot_id'] = last['id'] if last else 0
    valuation = json.loads(last['valuation']) if last else {}
    session['latest'] = dict(ts=last['ts'], source=last['source'], complete=bool(last['complete']),
                             operated_at=last['operated_at'],
                             unmapped=valuation.get('unmapped', 0),
                             exilence_mapping=valuation.get('exilence_mapping')) if last else None
    session['remaining'] = max(0, session['cadence'] - (session['elapsed'] - previous['elapsed'])) if previous else None
    return session, unsaved_interval(row, last)


def last_setup(db, realm, league):
    row = db.execute("""
        SELECT strategy,scope,quote,cadence,items,tabs,exilence_scope,item_mode FROM profit_sessions
        WHERE realm=? AND league=? ORDER BY id DESC LIMIT 1
    """, (realm, league)).fetchone()
    if row is None:
        return None
    snapshot = db.execute("""
        SELECT p.id FROM profit_snapshots p JOIN profit_sessions s ON p.session_id=s.id
        WHERE s.realm=? AND s.league=? AND s.strategy=? AND s.scope=? AND s.quote=?
          AND s.items=? AND s.tabs=? AND s.exilence_scope IS ?
          AND EXISTS (SELECT 1 FROM profit_flows f WHERE f.snapshot_id=p.id
                      AND f.kind IN ('inside_cost','outside_cost'))
        ORDER BY p.id DESC LIMIT 1
    """, (realm, league, row['strategy'], row['scope'], row['quote'], row['items'], row['tabs'], row['exilence_scope'])).fetchone()
    costs = [dict(flow) for flow in db.execute("""
        SELECT kind,item,units FROM profit_flows WHERE snapshot_id=?
        AND kind IN ('inside_cost','outside_cost')
    """, (snapshot['id'],))] if snapshot else []
    items = json.loads(row['items'])
    return dict(strategy=row['strategy'], scope=row['scope'], quote=row['quote'], cadence=row['cadence'] // 60,
                items='\n'.join(f'{item} | {match}' if match else item for item, match in items.items()),
                tabs=json.loads(row['tabs']), costs=costs, item_mode=row['item_mode'])


def view(db, realm, league, include_history=True, before=None, before_trade=None, limit=None):
    session, pending = active_session(db, realm, league, include_history)
    if not include_history:
        return dict(session=session, pending=pending)
    before = before or (2**63 - 1, 2**63 - 1)
    max_rows = limit + 1 if limit is not None else -1
    rows = db.execute("""
        WITH records AS (
            SELECT p.id AS sort_id,p.id,p.session_id,p.ts,p.elapsed,p.maps,p.complete,p.source,p.valuation,p.phase,
                   s.strategy,s.scope,s.quote,s.items,s.tabs,s.exilence_scope,s.item_mode,
                   p.elapsed-COALESCE((SELECT prior.elapsed FROM profit_snapshots prior WHERE prior.session_id=s.id
                                      AND prior.id<p.id ORDER BY prior.id DESC LIMIT 1),0) AS seconds
            FROM profit_snapshots p JOIN profit_sessions s ON p.session_id=s.id
            WHERE s.realm=? AND s.league=? AND (p.ts,p.id)<(?,?)
            UNION ALL
            SELECT -s.id,NULL,s.id,COALESCE(s.stopped_at,s.ended_at,s.created_at),
                   s.elapsed,0,NULL,'unsaved',NULL,s.phase,s.strategy,s.scope,s.quote,s.items,s.tabs,s.exilence_scope,s.item_mode,
                   s.elapsed-COALESCE(p.elapsed,0)
            FROM profit_sessions s LEFT JOIN profit_snapshots p ON p.id=(
                SELECT last.id FROM profit_snapshots last WHERE last.session_id=s.id ORDER BY last.id DESC LIMIT 1)
            WHERE s.realm=? AND s.league=? AND s.state='ended' AND (p.id IS NULL OR s.elapsed>p.elapsed)
              AND (COALESCE(s.stopped_at,s.ended_at,s.created_at),-s.id)<(?,?)
        )
        SELECT * FROM records ORDER BY ts DESC, sort_id DESC LIMIT ?
    """, (realm, league, *before, realm, league, *before, max_rows)).fetchall()
    more_history = limit is not None and len(rows) > limit
    if more_history:
        rows = rows[:-1]
    history = []
    for row in rows:
        record = dict(row)
        if row['valuation'] is None:
            state = 'discarded' if row['seconds'] < row['elapsed'] else 'unbaselined'
            # A baseline at elapsed=0 and a never-captured session have equal elapsed.
            if row['id'] is None and preceding(db, row['session_id']) is not None:
                state = 'discarded'
            record['valuation'] = dict(state=state, net=None)
        else:
            valuation = json.loads(row['valuation'])
            record['valuation'] = {name: valuation[name] for name in ('state', 'total', 'comparable', 'net',
                                   'quantity', 'change', 'asset', 'external', 'inside_cost', 'outside_cost')}
            if valuation.get('known_net') is not None:
                record['valuation']['known_net'] = valuation['known_net']
        record['scope_key'] = scope_key(record)
        del record['items'], record['tabs']
        history.append(record)
    trade_rows = db.execute("""
        SELECT * FROM profit_trades WHERE realm=? AND league=? AND id<?
        ORDER BY id DESC LIMIT ?
    """, (realm, league, before_trade or 2**63 - 1, max_rows)).fetchall()
    more_trades = limit is not None and len(trade_rows) > limit
    if more_trades:
        trade_rows = trade_rows[:-1]
    trades = []
    for row in trade_rows:
        trade_row = dict(row)
        trade_row['realized'] = (row['settlement'] - row['basis'] - row['fees']
                                 if row['kind'] == 'sale' and row['basis'] is not None else None)
        del trade_row['request_id']
        trades.append(trade_row)
    latest = db.execute("""
        SELECT p.ts,p.source,p.complete,p.operated_at,p.valuation
        FROM profit_snapshots p JOIN profit_sessions s ON p.session_id=s.id
        WHERE s.realm=? AND s.league=? ORDER BY p.ts DESC,p.id DESC LIMIT 1
    """, (realm, league)).fetchone()
    latest = dict(latest) if latest else None
    if latest:
        valuation = json.loads(latest.pop('valuation'))
        latest.update(unmapped=valuation.get('unmapped'), exilence_mapping=valuation.get('exilence_mapping'))
    return dict(session=session, pending=pending, history=history, trades=trades,
                latest=latest, setup=last_setup(db, realm, league),
                next_history=[rows[-1]['ts'], rows[-1]['sort_id']] if more_history else None,
                next_trade=trade_rows[-1]['id'] if more_trades else None)


def detail(db, realm, league, sid, snapshot_id):
    session_row(db, sid, realm, league)
    row = db.execute('SELECT * FROM profit_snapshots WHERE id=? AND session_id=?', (snapshot_id, sid)).fetchone()
    if row is None:
        raise ValueError('找不到這筆快照')
    flows = [dict(flow, price=json.loads(flow['price'])) for flow in
             db.execute('SELECT kind,item,units,note,price FROM profit_flows WHERE snapshot_id=?', (snapshot_id,))]
    return dict(items=saved_items(db, snapshot_id), flows=flows, reviewed=bool(row['reviewed']),
                maps=row['maps'], valuation=json.loads(row['valuation']),
                operated_at=row['operated_at'], captured_ms=row['captured_ms'],
                baseline=preceding(db, sid, snapshot_id, phase=row['phase']) is None)
