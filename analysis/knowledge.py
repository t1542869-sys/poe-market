"""Declarative, source-scoped candidate explanations, with unknowns explicit."""
from urllib.parse import urlsplit

KINDS = ('authorized_guide','player_adoption','listing_estimate')
RELATIONS = {
    'required': ('需求','攻略所列必備品可能受到採用帶動','核對玩家採用率與實際成交量是否同步'),
    'alternative': ('替代','可替代品的採用可能分散原道具需求','觀察原物及替代品的相對量價'),
    'crafts': ('製作','製作活動可能改變所耗材料的需求','觀察材料與成品成交是否同時變化'),
    'drop_supply': ('供給','遊戲規則所述的掉落來源可能改變可用供給','核對補丁日期與上市供給代理的持續性'),
}


def permitted(row, as_of, private=False):
    if not isinstance(row,dict) or row.get('source_type') not in KINDS:
        return False
    observed, available = row.get('observed_at'), row.get('available_at')
    url = row.get('source_url') or row.get('source') or ''
    parsed = urlsplit(url) if isinstance(url,str) else urlsplit('')
    return (type(observed) is int and type(available) is int and 0 < observed <= available <= as_of
            and parsed.scheme == 'https' and bool(parsed.hostname) and parsed.username is None
            and (private or row.get('public_aggregation_allowed') is True)
            and (row['source_type'] != 'listing_estimate' or private))


def explain(rows, realm, league, item, direction, quality):
    hypotheses, missing = [], {}
    evidence = []
    adoption = []
    listings = []
    matches = [row for row in rows if row.get('realm')==realm and row.get('league')==league]
    for row in matches:
        kind = row['source_type']
        url = row.get('source_url') or row.get('source')
        ref = dict(source_type=kind,url=url,observed_at=row['observed_at'],available_at=row['available_at'],
                   scope=dict(realm=realm,league=league,patch=row.get('patch')))
        if kind == 'authorized_guide':
            for claim in row.get('claims',[]):
                if claim.get('id') != item and claim.get('related_item_id') != item:
                    continue
                relation = claim.get('relation') or ('required' if claim.get('role')=='required' else None)
                if relation not in RELATIONS or not claim.get('evidence'):
                    continue
                label, caption, observe = RELATIONS[relation]
                proof = dict(ref,item_id=claim['id'],related_item_id=claim.get('related_item_id'),
                             relation=relation,evidence=claim['evidence'])
                evidence.append(proof)
                hypotheses.append(dict(kind=label,description=caption,support=[proof],
                                       counter=['發布先後及共同事件仍可能解釋關聯'],
                                       observe=observe,confidence='待交叉驗證'))
        elif kind == 'player_adoption':
            feature = row.get('feature',{})
            changes = row.get('changes',{})
            change = changes.get('6',changes.get(6,{})).get('pp')
            if item in (feature.get('id'),feature.get('material')) and row.get('denominator'):
                proof=dict(ref,item_id=feature.get('id'),material=feature.get('material'),
                           denominator=row['denominator'],sample=row.get('sample'),delta_pp=change)
                evidence.append(proof)
                if type(change) in (int,float) and not row.get('low_sample'):
                    adoption.append(change)
                    if change > 0 and direction == '偏強':
                        label='製作' if feature.get('material') == item else '需求'
                        hypotheses.append(dict(kind=label,description='樣本的採用增加可能伴隨消耗需求',
                            support=[proof],counter=['樣本組成及同一補丁可能同時影響價格和採用率'],
                            observe='再對照下一期採用率及實際成交',confidence='代理證據'))
        elif kind == 'listing_estimate' and row.get('ggg_item_id') == item:
            decline=row.get('listing_decline_pct')
            evidence.append(dict(ref,listing_count=row.get('listing_count'),decline_pct=decline,
                                 units_traded=None))
            if type(decline) in (float,int):
                listings.append(decline)
                if decline > 0 and direction == '偏強':
                    hypotheses.append(dict(kind='供給',description='同變體可見掛單減少，可能降低可取得供給',
                        support=[evidence[-1]],counter=['撤單、改價或下架均可能使掛單數下降'],
                        observe='跟蹤同口徑掛單與實際成交量',confidence='掛單代理'))
    for source in KINDS:
        if not any(ref['source_type']==source for ref in evidence):
            missing[source]='no_scoped_authorized_observation'
    if quality != 'ok':
        hypotheses = []
    strongest=lambda values:max(values,key=abs) if values else None
    return dict(hypothesis=hypotheses[0] if hypotheses else None,hypotheses=hypotheses[:8],
                evidence=evidence[:12],missing=missing,
                adoption_pp=strongest(adoption),listings_decline=strongest(listings))
