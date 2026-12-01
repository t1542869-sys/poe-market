"""Future optional provider contract. The published engine has no provider dependency."""
from typing import Protocol


class ResearchProvider(Protocol):
    def cost_upper_bound(self, event: dict) -> int:
        """Return the worst-case charge in the budget's configured minor units."""

    def annotate(self, event: dict, max_cost: int) -> dict:
        """Return an annotation with event_id, observations, and evidence_refs."""


def annotation(event, provider=None, *, enabled=False, budget_remaining=0):
    if not enabled or provider is None:
        return {'status':'disabled','event_id':event['id']}
    if event.get('source_type') != 'exchange_trade' or budget_remaining <= 0:
        return {'status':'gated','event_id':event['id']}
    # The provider gets only selected public facts, never the local database or tooling.
    allowed = ('id','realm','league','as_of','observed_at','item_id','quote_id',
               'source_type','source_refs','quality','price','units','changes_pct')
    payload = {name:event[name] for name in allowed if name in event}
    upper = provider.cost_upper_bound(payload)
    if type(upper) is not int or not 0 <= upper <= budget_remaining:
        return {'status':'over_budget','event_id':event['id']}
    try:
        result = provider.annotate(payload,max_cost=upper)
        valid_paths = {ref['raw_path'] for ref in payload['source_refs']}
        refs = result['evidence_refs']
        if (result['event_id'] != event['id'] or not isinstance(refs,list)
                or not all(ref in valid_paths for ref in refs)
                or not isinstance(result['observations'],list)
                or len(result['observations']) > 12
                or any(not isinstance(x,str) or len(x)>1000 for x in result['observations'])):
            raise ValueError('invalid annotation contract')
    except Exception:
        return {'status':'rejected','event_id':event['id'],'budget_reserved':upper}
    return {'status':'needs_human_review','event_id':event['id'],'budget_reserved':upper,
            'observations':result['observations'],'evidence_refs':refs}
