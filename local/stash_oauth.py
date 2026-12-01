"""Optional PoE1 official stash OAuth, with process-only access tokens."""

import base64
import hashlib
import json
import re
import secrets
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

if __package__:
    from .market_data import USER_AGENT, retry_after
else:
    from market_data import USER_AGENT, retry_after

AUTH = 'https://www.pathofexile.com/oauth'
API = 'https://api.pathofexile.com'
REDIRECT = 'http://127.0.0.1:8765/oauth/callback'
SCOPE = 'account:stashes'
TAB_ID = re.compile(r'[0-9a-f]{10}')


class StashError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(url, fields=None, token=None):
    headers = {'Accept': 'application/json', 'User-Agent': USER_AGENT}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    req = Request(url, data=urlencode(fields).encode() if fields is not None else None, headers=headers)
    with build_opener(NoRedirect()).open(req, timeout=15) as response:
        raw = response.read(16_000_001)
        if len(raw) > 16_000_000:
            raise StashError('GGG 回應大小超出上限')
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise StashError('GGG 回應格式有誤')
        return value, response.headers


def quota_delay(headers):
    delay = 0
    for rule in headers.get('X-Rate-Limit-Rules', '').split(','):
        rule = rule.strip()
        if not rule:
            continue
        prefix = f'X-Rate-Limit-{rule}'
        try:
            limits = {period: limit for limit, period, _ in
                      (map(int, entry.split(':')) for entry in headers.get(prefix, '').split(','))}
            for count, period, penalty in (
                map(int, entry.split(':')) for entry in headers.get(prefix + '-State', '').split(',')
            ):
                delay = max(delay, penalty, period if period in limits and count >= limits[period] else 0)
        except ValueError:
            continue
    return delay


class StashOAuth:
    def __init__(self, request=request_json, clock=time.time, cooldown=None, set_cooldown=None):
        self.request = request
        self.clock = clock
        self.lock = threading.Lock()
        self.client_id = ''
        self.pending = None
        self.token = None
        self.expiry = 0
        self.retry_at = 0
        self.cooldown = cooldown or (lambda: 0)
        self.set_cooldown = set_cooldown or (lambda _: None)

    def blocked_until(self):
        return max(self.retry_at, self.cooldown())

    def status(self):
        # The network worker may hold the lock while fetching multiple pages.
        return dict(configured=bool(self.client_id), connected=bool(self.token and self.expiry > self.clock()),
                    retry_at=self.blocked_until())

    def refuse_if_limited(self):
        if self.clock() < self.blocked_until():
            raise StashError('GGG 已限制請求，請於暫停時間結束後重試')

    def begin(self, realm, client_id):
        if realm != 'poe1':
            raise StashError('PoE2 請使用手動／CSV 快照')
        if not isinstance(client_id, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', client_id):
            raise StashError('請填入已向 GGG 註冊的公開 OAuth client_id')
        with self.lock:
            self.refuse_if_limited()
            if self.token and self.expiry > self.clock():
                raise StashError('帳號已授權，請先登出再變更連線')
            verifier = secrets.token_urlsafe(48)
            state = secrets.token_urlsafe(32)
            digest = hashlib.sha256(verifier.encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).decode().rstrip('=')
            self.client_id = client_id
            self.pending = (state, verifier, self.clock() + 300)
            return AUTH + '/authorize?' + urlencode({
                'client_id': client_id, 'response_type': 'code', 'scope': SCOPE, 'state': state,
                'redirect_uri': REDIRECT, 'code_challenge': challenge, 'code_challenge_method': 'S256',
            })

    def callback(self, state, code):
        with self.lock:
            if self.pending is None or not state.isascii() or not secrets.compare_digest(self.pending[0], state):
                raise StashError('GGG 授權 state 驗證失敗')
            _, verifier, expires = self.pending
            self.pending = None
            if self.clock() > expires or not code:
                raise StashError('GGG 授權已逾時或已取消')
            data = self.call(AUTH + '/token', fields={
                'client_id': self.client_id, 'grant_type': 'authorization_code', 'scope': SCOPE,
                'redirect_uri': REDIRECT, 'code': code, 'code_verifier': verifier,
            })
            token = data.get('access_token')
            lifetime = data.get('expires_in')
            if (not isinstance(token, str) or not token or '\r' in token or '\n' in token
                    or type(lifetime) is not int or lifetime <= 0
                    or str(data.get('token_type', '')).lower() != 'bearer'
                    or SCOPE not in str(data.get('scope', SCOPE)).split()):
                raise StashError('GGG 未提供有效的倉庫讀取授權')
            self.token = token
            self.expiry = self.clock() + lifetime

    def logout(self):
        with self.lock:
            self.pending = self.token = None
            self.expiry = 0

    def call(self, url, fields=None, authenticated=False):
        self.refuse_if_limited()
        if authenticated and (not self.token or self.clock() >= self.expiry):
            self.token = None
            raise StashError('請先授權 PoE1 倉庫讀取')
        now = int(self.clock())
        try:
            data, headers = self.request(url, fields=fields, token=self.token if authenticated else None)
        except HTTPError as error:
            if error.code in (401, 403):
                self.token = None
                message = f'GGG 授權已失效或權限不足（HTTP {error.code}），請重新授權'
            elif error.code == 429:
                self.retry_at = max(retry_after(error, now), now + quota_delay(error.headers))
                self.set_cooldown(self.retry_at)
                message = 'GGG 已限制請求（HTTP 429）'
            else:
                message = f'GGG 回應 HTTP {error.code}，本次讀取失敗'
            error.close()
            raise StashError(message) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise StashError('GGG 連線或資料讀取失敗') from None
        delay = quota_delay(headers)
        if delay:
            self.retry_at = now + delay
            self.set_cooldown(self.retry_at)
        return data

    def stash_url(self, realm, league, path=''):
        if realm != 'poe1':
            raise StashError('PoE2 未開放倉庫讀取')
        return f'{API}/stash/{quote(league, safe="")}' + ('/' + path if path else '')

    def list_tabs(self, realm, league):
        with self.lock:
            data = self.call(self.stash_url(realm, league), authenticated=True)
            raw = data.get('stashes')
            if not isinstance(raw, list):
                raise StashError('GGG 沒有回傳可用的倉庫頁清單')
            tabs = {}
            for tab in raw:
                if not isinstance(tab, dict) or not TAB_ID.fullmatch(str(tab.get('id', ''))):
                    raise StashError('GGG 倉庫頁識別碼格式有誤')
                tab_id = tab['id']
                if tab.get('parent'):
                    parent = str(tab['parent'])
                    if not TAB_ID.fullmatch(parent):
                        raise StashError('GGG 倉庫子頁識別碼格式有誤')
                    tabs[f'{parent}/{tab_id}'] = str(tab.get('name', tab_id))
                elif not tab.get('metadata', {}).get('folder') and not tab.get('children'):
                    tabs[tab_id] = str(tab.get('name', tab_id))
                for child in tab.get('children', []):
                    child_id = str(child.get('id', ''))
                    if not TAB_ID.fullmatch(child_id):
                        raise StashError('GGG 倉庫子頁識別碼格式有誤')
                    tabs[f'{tab_id}/{child_id}'] = f'{tab.get("name", tab_id)} / {child.get("name", child_id)}'
            return [{'id': path, 'name': name} for path, name in tabs.items()]

    def counts(self, realm, league, paths, matches, still_active=lambda: True):
        if not paths or not matches or not all(matches.values()) or len(set(matches.values())) != len(matches):
            raise StashError('請設定可識別的道具及選定的倉庫頁')
        if len(set(paths)) != len(paths):
            raise StashError('倉庫頁選擇重複')
        # A result is usable only after every selected leaf confirmed its items array.
        keys = {base: item for item, base in matches.items()}
        counts = {item: 0 for item in matches}
        seen = set()
        with self.lock:
            for path in paths:
                if not still_active():
                    raise StashError('場次已停止，取消其餘倉庫請求')
                parts = path.split('/')
                if len(parts) > 2 or not all(TAB_ID.fullmatch(part) for part in parts):
                    raise StashError('倉庫頁識別碼格式有誤')
                data = self.call(self.stash_url(realm, league, path), authenticated=True)
                tab = data.get('stash')
                if not isinstance(tab, dict) or tab.get('id') != parts[0]:
                    raise StashError('選定的倉庫頁無法讀取')
                if len(parts) == 2:
                    tab = next((c for c in tab.get('children', []) if c.get('id') == parts[1]), {})
                items = tab.get('items')
                if not isinstance(items, list):
                    raise StashError('GGG 未確認選定倉庫頁的物品內容')
                for row in items:
                    if not isinstance(row, dict) or not isinstance(row.get('baseType'), str):
                        raise StashError('GGG 回傳的倉庫道具不完整')
                    item = keys.get(row['baseType'])
                    if item is None:
                        continue
                    quantity = row.get('stackSize', 1)
                    stash_item_id = row.get('id')
                    if (type(quantity) is not int or quantity < 1 or not isinstance(stash_item_id, str)
                            or not stash_item_id or stash_item_id in seen):
                        raise StashError('倉庫道具堆疊或識別碼不一致，請停止移動道具後重試')
                    seen.add(stash_item_id)
                    counts[item] += quantity
        return counts
