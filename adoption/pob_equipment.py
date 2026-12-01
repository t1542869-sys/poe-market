"""Read only gear expressly equipped by the exported PoB item set."""
import re


def equipped(root):
    items = root.find('Items')
    if items is None:
        return []
    itemsets = items.findall('ItemSet')
    if itemsets:
        active = items.get('activeItemSet')
        chosen = next((value for value in itemsets if value.get('id') == active), None)
        if chosen is None and len(itemsets) == 1:
            chosen = itemsets[0]
        slots = chosen.findall('Slot') if chosen is not None else []
    else:
        slots = items.findall('Slot')
    descriptions = {node.get('id'): node.text or '' for node in items.findall('Item')}
    rows = []
    for slot in slots:
        name = slot.get('name')
        if not name or name.startswith('Weapon Swap'):
            continue
        lines = [line.strip() for line in descriptions.get(slot.get('itemId'), '').splitlines() if line.strip()]
        if len(lines) < 3 or lines[0] not in ('Rarity: RARE', 'Rarity: UNIQUE'):
            continue
        unique = lines[0] == 'Rarity: UNIQUE'
        row = dict(kind='unique' if unique else 'rare', id=lines[1] if unique else lines[2],
                   slot=name, base=lines[2], role='unknown')
        variant = next((line.partition(':')[2].strip() for line in lines[3:]
                        if line.startswith('Selected Variant:')), '')
        if 'Corrupted' in lines:
            variant = (variant+' corrupted').strip()
        if variant:
            row['variant'] = variant
        marker = next((i for i,line in enumerate(lines) if line.startswith('Implicits:')), None)
        if marker is not None:
            row['affixes'] = parse_affixes(lines[marker+1:])
        rows.append(row)
    return rows


def parse_affixes(lines):
    skip = {'Variant','Selected Variant','Item Level','Quality','LevelReq','Sockets','Note','Crafted'}
    result = []
    for line in lines:
        if line.partition(':')[0] in skip or line in ('Corrupted','Mirrored','Fractured','Synthesised'):
            continue
        clean = re.sub(r'\{[^{}]*\}', '', line).strip()
        if not clean or clean.startswith('#'):
            continue
        pattern = r'[+-]?\d+(?:\.\d+)?'
        values = [float(value) for value in re.findall(pattern,clean)]
        observed = values[0] if len(values) == 1 else None
        result.append(dict(id=re.sub(pattern,'{}',clean),min=observed,max=observed,type='unknown',
                           observed_numbers=values))
    return result
