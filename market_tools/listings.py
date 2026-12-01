"""Aggregate an authorized, complete listing observation without retaining sellers."""
import collections
import json
import math
from statistics import median, quantiles

REALMS = ('poe1', 'poe2')


def summarize(payload, previous=None):
    if (payload['realm'] not in REALMS or type(payload['observed_at']) is not int
            or not payload['league'] or payload.get('complete') is not True):
        raise ValueError('須提供同遊戲及聯盟的完整授權掛單樣本')
    groups = collections.defaultdict(list)
    identities = {}
    for row in payload['listings']:
        if any(not row.get(key) for key in ('id','item_id','quote_id')):
            raise ValueError('缺少掛單、道具或計價識別碼')
        ident = str(row['id'])
        if ident in identities:
            if identities[ident] != row:
                raise ValueError('重複掛單內容不同')
            continue
        value = row.get('price')
        if type(value) not in (int,float) or value <= 0 or not math.isfinite(value):
            raise ValueError('無效掛單價格')
        fields = {key:row.get(key) for key in
                  ('item_id','quote_id','base','variant','corrupted','affixes')}
        key = json.dumps(fields,ensure_ascii=False,sort_keys=True,separators=(',', ':'))
        groups[key].append((value,row.get('seller_ref')))
        identities[ident] = row
    old = {}
    if previous is not None:
        if (previous['realm'],previous['league']) != (payload['realm'],payload['league']):
            raise ValueError('掛單比較須使用同遊戲、聯盟')
        if previous['observed_at'] >= payload['observed_at']:
            raise ValueError('掛單觀測時間未前進')
        old = {entry['key']:entry['listing_count'] for entry in previous['rows']}
    entries = []
    for key, values in sorted(groups.items()):
        prices = sorted(x[0] for x in values)
        counts = collections.Counter(x[1] for x in values if x[1])
        bounds = quantiles(prices,n=4,method='inclusive') if len(prices) >= 2 else [None] * 3
        entries.append(dict(key=key, **json.loads(key), source_type='official_listing_sample',
            listing_count=len(prices), observed_at=payload['observed_at'], median=median(prices),
            q25=bounds[0], q75=bounds[2], top_seller_share=max(counts.values())/len(prices)
            if counts and sum(counts.values())==len(prices) else None,
            listing_change=len(prices)-old[key] if key in old else None,
            units_traded=None, removed_is_sale=False))
    return dict(schema_version=1,realm=payload['realm'],league=payload['league'],
                observed_at=payload['observed_at'], source=payload['source'],rows=entries)
