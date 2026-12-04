"""Explicit name reconciliation and deterministic multi-terminal tree planning."""
import json
import math
import re
from collections import defaultdict
from pathlib import Path


# Project connections explicitly confirmed by the user; exact names only.
CONFIRMED_ALIASES = json.loads(Path(__file__).with_name('confirmed_aliases.json').read_text(encoding='utf-8'))


def plan(bumps, pads, aliases, width, thick_width):
    groups = {kind: defaultdict(list) for kind in ('bump', 'pad')}
    for t in bumps+pads:
        if not t['net']:
            raise ValueError(f'{t["kind"]} 有空白网络名称，请选择 Ball Name / PADName 对应列。')
        t['original_net'] = t['net']
        groups[t['kind']][t['net']].append(t)
    missing_b = set(groups['bump'])-set(groups['pad'])
    missing_p = set(groups['pad'])-set(groups['bump'])
    if aliases is None:
        aliases = [alias for alias in CONFIRMED_ALIASES
                   if alias['bump'] in missing_b and alias['pad'] in missing_p]
    if not isinstance(aliases, list):
        raise ValueError('名称确认列表格式错误。')
    accepted = []
    for alias in aliases:
        b, p = alias.get('bump'), alias.get('pad')
        if b not in missing_b or p not in missing_p:
            raise ValueError('只能确认两表尚未匹配且不重复的网络名称。')
        missing_b.remove(b)
        missing_p.remove(p)
        for t in groups['pad'].pop(p):
            t['net'] = b
            groups['pad'][b].append(t)
        accepted.append({'bump': b, 'pad': p})
    suggestions = []
    for b in sorted(missing_b):
        candidate = re.sub(r'^RXIN(\d+)$', r'RX\1', b)
        if candidate == b:
            candidate = {'OTP_VPP': 'VPP_OTP', 'VSS_SW': 'VSS_VSW'}.get(b)
        if candidate in missing_p:
            suggestions.append({'bump': b, 'pad': candidate})
    pairs, nets = [], []
    for name in sorted(set(groups['bump']) & set(groups['pad'])):
        ts = groups['bump'][name]+groups['pad'][name]
        thick = any(t['thicken'] for t in ts)
        net_width = thick_width if thick and thick_width else width
        # Prim's Euclidean minimum spanning tree includes EVERY physical terminal.
        # Edges may join bump–bump or pad–pad; same-net copper can merge in routing.
        nearest = {j: (math.dist((ts[0]['x'], ts[0]['y']), (t['x'], t['y'])), 0)
                   for j, t in enumerate(ts) if j}
        while nearest:
            j = min(nearest, key=lambda k: (nearest[k][0], k))
            _, i = nearest.pop(j)
            pairs.append({'net': name, 'bump': ts[i], 'pad': ts[j], 'width': net_width})
            for k in nearest:
                distance = math.dist((ts[j]['x'], ts[j]['y']), (ts[k]['x'], ts[k]['y']))
                if distance < nearest[k][0]:
                    nearest[k] = (distance, j)
        nets.append({'net': name, 'bumps': len(groups['bump'][name]),
                     'pads': len(groups['pad'][name]), 'branches': len(ts)-1,
                     'width': net_width, 'thicken': thick})
    unmatched = [{'kind': kind, 'net': name, 'count': len(groups[kind][name])}
                 for kind, names in [('bump', missing_b), ('pad', missing_p)]
                 for name in sorted(names)]
    thickened = sorted({t['net'] for t in bumps+pads if t['thicken']})
    analysis = {'bump_count': len(bumps), 'pad_count': len(pads), 'net_count': len(nets),
                'branch_count': len(pairs), 'nets': nets, 'unmatched': unmatched,
                'unmatched_endpoints': sum(item['count'] for item in unmatched),
                'alias_suggestions': suggestions, 'accepted_aliases': accepted,
                'thickened_nets': thickened,
                'pending_thickening': thickened if not thick_width else [],
                'warnings': ['加粗按指定固定线宽执行，尚未实现“加粗到 space 极限”的自动优化。'] if thickened else []}
    return pairs, analysis
