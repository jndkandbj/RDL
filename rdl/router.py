"""Single-layer grid A* with geometric clearance and bounded rip-up/reroute.

Inspired by OpenROAD RDLRouter; independent implementation, no OpenDB dependency.
All coordinates, dimensions, spacing and costs share the input's length unit.
"""
import heapq
import math
import time
from collections import Counter, deque

from .geometry import (EPS, SpatialIndex, bounds, segment_distance,
                       segment_circle_distance, segment_rect_distance, simplify)
from .tables import number, terminals
from .networks import plan
from .process_rules import normalize as normalize_process_rules

ROUTE_TIME_LIMIT_SECONDS = 300
MAX_GRID_POINTS = 1_000_000
MAX_GRID_AXIS_POINTS = 2_000


class Cancelled(Exception):
    pass


def rect(t):
    return (t['x']-t['width']/2, t['y']-t['height']/2,
            t['x']+t['width']/2, t['y']+t['height']/2)


def direction(a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = math.hypot(dx, dy)
    return (round(dx/length, 6), round(dy/length, 6)) if length > EPS else None


def turns(points):
    dirs = [direction(a, b) for a, b in zip(points, points[1:]) if a != b]
    return sum(a != b for a, b in zip(dirs, dirs[1:]))


def path_length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def prepare(payload):
    rules = payload.get('rules', {})
    process = normalize_process_rules(rules, rules.get('unit', 'µm')) if isinstance(rules, dict) else {}
    if not isinstance(rules, dict):
        raise ValueError('布线参数格式错误。')
    parsed = {k: number(rules.get(k, default), k, True)
              for k, default in [('width', 4), ('pitch', 10), ('margin', 100)]}
    for kind, default in [('bump', 20), ('pad', 30)]:
        metadata = payload.get(kind, {}).get('metadata', {})
        size = metadata.get('size', [default, default])
        parsed[kind+'_size'] = number(rules.get(kind+'_size', size[0]), kind+' 宽度', True)
        parsed[kind+'_height'] = number(rules.get(kind+'_height', rules.get(kind+'_size', size[1])), kind+' 高度', True)
    parsed['thick_width'] = number(rules['thick_width'], '加粗线宽', True) if rules.get('thick_width') not in (None, '') else None
    if parsed['thick_width'] is not None and parsed['thick_width'] < parsed['width']:
        raise ValueError('加粗线宽不能小于基础线宽。')
    parsed['spacing'] = number(rules.get('spacing', 4), 'spacing')
    parsed['bend_penalty'] = number(rules.get('bend_penalty', 15), 'bend_penalty')
    if parsed['spacing'] < 0 or parsed['bend_penalty'] < 0:
        raise ValueError('间距和转弯惩罚不能为负数。')
    if parsed['width'] < 1e-5 or parsed['pitch'] < 1e-5:
        raise ValueError('线宽和网格步长不能小于 0.00001。')
    parsed['diagonal'] = rules.get('diagonal', True) is True
    parsed.update(process)
    parsed['unit'] = 'mm' if rules.get('unit') == 'mm' else 'µm'
    bumps = terminals(payload.get('bump', {}), 'bump', [parsed['bump_size'], parsed['bump_height']])
    pads = terminals(payload.get('pad', {}), 'pad', [parsed['pad_size'], parsed['pad_height']])
    for t in bumps+pads:
        if t['diameter']/2+process['etch_bias'] <= 0:
            raise ValueError(f"etch_bias makes terminal {t['id']} copper diameter non-positive")
    if len(bumps)+len(pads) > 800:
        raise ValueError('当前版本最多 800 个端点；请分区布线。')
    pairs = []
    if payload.get('pairing', 'net') == 'row':
        if len(bumps) != len(pads):
            raise ValueError('按行配对需要 bump 和 pad 有效数据行数相同。')
        for i, (b, p) in enumerate(zip(bumps, pads)):
            name = f'{b["net"] or p["net"] or "NET"} · {i+1}'
            b['original_net'], p['original_net'] = b['net'], p['net']
            b['net'] = p['net'] = name
            pairs.append({'net': name, 'bump': b, 'pad': p, 'width': parsed['width']})
        parsed['analysis'] = {'bump_count': len(bumps), 'pad_count': len(pads), 'net_count': len(pairs),
                              'branch_count': len(pairs), 'nets': [{'net': p['net'], 'branches': 1} for p in pairs],
                              'unmatched': [], 'unmatched_endpoints': 0, 'alias_suggestions': [],
                              'accepted_aliases': [], 'thickened_nets': [], 'pending_thickening': [],
                              'warnings': ['按行模式忽略表中名称关系与加粗标记，仅用于已明确逐行对应的文件。']}
    else:
        pairs, parsed['analysis'] = plan(bumps, pads, payload.get('aliases'), parsed['width'], parsed['thick_width'])
    metadata = [payload.get(k, {}).get('metadata', {}) for k in ('bump', 'pad')]
    dies = [(m['die_width'], m['die_height']) for m in metadata
            if m.get('origin') == 'die_center' and 'die_width' in m and 'die_height' in m]
    if dies and len(set(dies)) == 1:
        dw, dh = (number(v, 'Die 尺寸', True) for v in dies[0])
        parsed['die'] = [-dw/2, -dh/2, dw/2, dh/2]
    elif len(set(dies)) > 1:
        raise ValueError('两表的 Die 尺寸不一致，请核对坐标系。')
    boxes = [rect(t) for t in bumps+pads]
    pitch, margin = parsed['pitch'], parsed['margin']
    if process['boundary']:
        x0, y0, x1, y1 = process['boundary']
        nx, ny = math.floor((x1-x0)/pitch)+1, math.floor((y1-y0)/pitch)+1
        if nx < 2 or ny < 2:
            raise ValueError('explicit boundary must span at least two routing grid points per axis')
    else:
        x0 = math.floor((min(r[0] for r in boxes)-margin)/pitch)*pitch
        y0 = math.floor((min(r[1] for r in boxes)-margin)/pitch)*pitch
        nx = math.ceil((max(r[2] for r in boxes)+margin-x0)/pitch)+1
        ny = math.ceil((max(r[3] for r in boxes)+margin-y0)/pitch)+1
        x1, y1 = x0+(nx-1)*pitch, y0+(ny-1)*pitch
    if nx*ny > MAX_GRID_POINTS or max(nx, ny) > MAX_GRID_AXIS_POINTS:
        raise ValueError(
            f'网格过密（{nx} × {ny}，共 {nx*ny:,} 个格点）。'
            f'最多 {MAX_GRID_POINTS:,} 个格点，单方向最多 {MAX_GRID_AXIS_POINTS:,} 个；'
            '请增大网格步长或减小边界余量。')
    parsed['boundary'] = [x0, y0, x1, y1]
    # Validate copper landings and keepout geometry against the actual hard boundary.
    if process['boundary']:
        for t in bumps+pads:
            radius = t['diameter']/2
            if (t['x']-radius < x0-EPS or t['y']-radius < y0-EPS or
                    t['x']+radius > x1+EPS or t['y']+radius > y1+EPS):
                raise ValueError(f"terminal {t['id']} copper lies outside the explicit hard boundary")
    for keepout in process['keepouts']:
        kx0, ky0, kx1, ky1 = keepout['rect']
        if kx0 < x0-EPS or ky0 < y0-EPS or kx1 > x1+EPS or ky1 > y1+EPS:
            raise ValueError(f"keepout {keepout['name']} must lie inside the routing boundary")
        for t in bumps+pads:
            cx = min(max(t['x'], kx0), kx1)
            cy = min(max(t['y'], ky0), ky1)
            if math.dist((cx, cy), (t['x'], t['y'])) < t['diameter']/2+parsed['spacing']-EPS:
                raise ValueError(f"terminal {t['id']} conflicts with keepout {keepout['name']}")
    parsed['grid'] = [nx, ny]
    return bumps+pads, pairs, parsed


class Router:
    def __init__(self, ts, pairs, rules, cancel=None, report=None):
        self.ts, self.pairs, self.rules = ts, pairs, rules
        self.cancel, self.report = cancel, report or (lambda **kw: None)
        self.started = time.monotonic()
        self.deadline = self.started+ROUTE_TIME_LIMIT_SECONDS
        self.logs = []
        self.p = rules['pitch']
        self.w = rules['width']
        self.clear = self.w/2+rules['spacing']
        self.sep = self.w+rules['spacing']
        self.max_width = max([p.get('width', self.w) for p in pairs]+[self.w])
        self.net = None
        self.penalty = rules['bend_penalty']
        self.nx, self.ny = rules['grid']
        self.x0, self.y0, _, _ = rules['boundary']
        # Bounded bucket count even for a large terminal or a long diagonal.
        cell = max(self.p*4, (rules['boundary'][2]-self.x0)/40,
                   (rules['boundary'][3]-self.y0)/40, self.sep*2)
        self.static = SpatialIndex(cell)
        self.dynamic = SpatialIndex(cell)
        self.rects = {}
        for i, t in enumerate(ts):
            t['key'] = i
            self.rects[i] = rect(t)
            self.static.add(i, rect(t), rect(t))
        self.edge_cache = {}
        self.committed = {}
        self.segment_keys = {}
        self.access_cache = {}
        self.dirs = [(1, 0), (0, 1), (-1, 0), (0, -1)]
        if rules['diagonal']:
            self.dirs += [(1, 1), (-1, 1), (-1, -1), (1, -1)]
        self.expanded = 0

    def checkpoint(self):
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled('布线任务已取消。')
        if time.monotonic() > self.deadline:
            raise TimeoutError(f'达到 {ROUTE_TIME_LIMIT_SECONDS} 秒计算上限，保留已完成线路。')

    def log(self, msg, **diagnostic):
        self.logs.append(msg)
        self.report(log=msg, diagnostic=diagnostic or None)

    def point(self, node):
        return (self.x0+node[0]*self.p, self.y0+node[1]*self.p)

    def inside(self, p):
        x0, y0, x1, y1 = self.rules['boundary']
        return x0-EPS <= p[0] <= x1+EPS and y0-EPS <= p[1] <= y1+EPS

    def valid(self, a, b, ignore=(), dynamic=True):
        if not self.inside(a) or not self.inside(b):
            return False
        if any(segment_rect_distance(a, b, item['rect']) < self.clear-EPS
               for item in self.rules.get('keepouts', [])):
            return False
        for key, box in self.static.query(bounds(a, b, self.clear)):
            if key not in ignore and self.ts[key]['net'] != self.net:
                t = self.ts[key]
                dist = segment_circle_distance(a, b, (t['x'], t['y']), t['diameter']/2)
                if dist < self.clear-EPS or dist < EPS:
                    return False
        if dynamic:
            for _, (index, c, d) in self.dynamic.query(bounds(a, b, (self.w+self.max_width)/2+self.rules['spacing'])):
                other = self.pairs[index]
                if other['net'] == self.net:
                    continue
                dist = segment_distance(a, b, c, d)
                if dist < (self.w+other.get('width', self.w))/2+self.rules['spacing']-EPS or dist < EPS:
                    return False
        return True

    def access(self, t):
        """Off-grid escape; shapes on the same electrical net can be joined."""
        key = t['key']
        cache = (key, self.net, self.w)
        if cache not in self.access_cache:
            x, y = t['x'], t['y']
            r = self.rects[key]
            ix, iy = round((x-self.x0)/self.p), round((y-self.y0)/self.p)
            left = math.floor((r[0]-self.clear-self.x0)/self.p)
            right = math.ceil((r[2]+self.clear-self.x0)/self.p)
            bottom = math.floor((r[1]-self.clear-self.y0)/self.p)
            top = math.ceil((r[3]+self.clear-self.y0)/self.p)
            nodes = {(i, j) for i in (left, right) for j in range(iy-1, iy+2)}
            nodes |= {(i, j) for j in (bottom, top) for i in range(ix-1, ix+2)}
            candidates = []
            for node in sorted(nodes):
                if not (0 <= node[0] < self.nx and 0 <= node[1] < self.ny):
                    continue
                p = self.point(node)
                if not self.valid(p, p, dynamic=False):
                    continue
                for via in [(x, p[1]), (p[0], y)]:
                    pts = simplify([(x, y), via, p])
                    if all(self.valid(a, b, (key,), False) for a, b in zip(pts, pts[1:] or pts)):
                        candidates.append((node, pts))
            self.access_cache[cache] = candidates
        return [(n, pts) for n, pts in self.access_cache[cache]
                if all(self.valid(a, b, (key,)) for a, b in zip(pts, pts[1:] or pts))]

    def search(self, pair):
        self.activate(pair)
        search_started = time.monotonic()
        start, end = pair['bump'], pair['pad']
        a, b = (start['x'], start['y']), (end['x'], end['y'])
        candidates = [[a, (a[0], b[1]), b], [a, (b[0], a[1]), b]]
        if self.rules['diagonal']:
            dx, dy = b[0]-a[0], b[1]-a[1]
            d = min(abs(dx), abs(dy))
            offset = (math.copysign(d, dx), math.copysign(d, dy))
            candidates += [[a, (a[0]+offset[0], a[1]+offset[1]), b],
                           [a, (b[0]-offset[0], b[1]-offset[1]), b]]
        candidates = sorted((simplify(pts) for pts in candidates), key=lambda pts: path_length(pts)+self.penalty*turns(pts))
        for pts in candidates:
            if all(self.valid(c, d) for c, d in zip(pts, pts[1:] or pts)):
                return pts, ''
        sources, targets = self.access(start), self.access(end)
        if not sources or not targets:
            return None, (f'端点无合法出线通道：起点可用通道 {len(sources)} 个，'
                          f'终点可用通道 {len(targets)} 个；检查端点尺寸、线宽、间距或网格。')
        goals = {}
        for node, pts in targets:
            goals.setdefault(node, []).append(list(reversed(pts)))
        target = (end['x'], end['y'])
        heap, costs, parent = [], {}, {}
        for node, pts in sources:
            last = direction(pts[-2], pts[-1]) if len(pts) > 1 else None
            state = (*node, last)
            cost = path_length(pts)+self.penalty*turns(pts)
            if cost < costs.get(state, math.inf):
                costs[state] = cost
                parent[state] = (None, pts)
                heapq.heappush(heap, (cost+math.dist(self.point(node), target), len(parent), cost, state))
        best, winner, tail = math.inf, None, None
        seq, local = len(parent), 0
        while heap:
            f, _, cost, state = heapq.heappop(heap)
            if f >= best:
                break
            if cost != costs.get(state):
                continue
            local += 1
            if local % 256 == 0:
                self.checkpoint()
            if local % 10000 == 0:
                elapsed = time.monotonic()-search_started
                self.log(f'A* 搜索中：{pair["net"]} · 已扩展 {local} 个状态 · '
                         f'候选 {len(heap)} 个 · 已发现 {len(costs)} 个 · 已耗时 {elapsed:.1f} 秒',
                         kind='search_progress', net=pair['net'], bump=start['id'], pad=end['id'],
                         expanded=local, candidates=len(heap), discovered=len(costs), seconds=elapsed)
            if local > 180000:
                self.expanded += local
                return None, (f'单网搜索达到状态上限：已扩展 {local} 个状态；'
                              '可调粗网格或减小边界。')
            node, incoming = state[:2], state[2]
            point = self.point(node)
            for pts in goals.get(node, []):
                first = direction(pts[0], pts[1]) if len(pts) > 1 else None
                total = cost+path_length(pts)+self.penalty*(turns(pts)+(incoming != first if incoming and first else 0))
                if total < best:
                    best, winner, tail = total, state, pts
            for dx, dy in self.dirs:
                other = (node[0]+dx, node[1]+dy)
                if not (0 <= other[0] < self.nx and 0 <= other[1] < self.ny):
                    continue
                cache_key = (node, other) if node < other else (other, node)
                q = self.point(other)
                if cache_key not in self.edge_cache:
                    self.edge_cache[cache_key] = self.valid(point, q, dynamic=False)
                if not self.edge_cache[cache_key]:
                    continue
                if not self.valid(point, q):
                    continue
                newdir = direction(point, q)
                newcost = cost+math.dist(point, q)+(self.penalty if incoming and incoming != newdir else 0)
                ns = (*other, newdir)
                if newcost+EPS < costs.get(ns, math.inf):
                    costs[ns] = newcost
                    parent[ns] = (state, None)
                    seq += 1
                    heapq.heappush(heap, (newcost+math.dist(q, target), seq, newcost, ns))
        self.expanded += local
        if winner is None:
            return None, (f'当前单层边界内没有合法路径：扩展 {local} 个状态，'
                          f'起点通道 {len(sources)} 个，终点通道 {len(targets)} 个；'
                          '可能拥塞或连接拓扑不可布通。')
        nodes = []
        state = winner
        while parent[state][0] is not None:
            nodes.append(self.point(state[:2]))
            state = parent[state][0]
        points = simplify(parent[state][1]+list(reversed(nodes))+tail[1:])
        return points, ''

    def activate(self, pair):
        width = pair.get('width', self.rules['width'])
        if (self.net, self.w) != (pair['net'], width):
            self.edge_cache.clear()
        self.net, self.w = pair['net'], width
        self.clear = width/2+self.rules['spacing']
        self.sep = width+self.rules['spacing']

    def commit(self, index, points):
        self.remove(index)
        self.committed[index] = points
        keys = []
        for j, (a, b) in enumerate(zip(points, points[1:] or points)):
            key = (index, j)
            self.dynamic.add(key, bounds(a, b), (index, a, b))
            keys.append(key)
        self.segment_keys[index] = keys

    def remove(self, index):
        for key in self.segment_keys.pop(index, []):
            self.dynamic.remove(key)
        self.committed.pop(index, None)

    def audit(self):
        """Independently check completed polylines, including endpoint escapes."""
        violations = []
        for index, pts in self.committed.items():
            pair = self.pairs[index]
            self.activate(pair)
            ignore = {pair['bump']['key'], pair['pad']['key']}
            for a, b in zip(pts, pts[1:] or pts):
                if not self.valid(a, b, ignore, False):
                    violations.append((index, '端点或边界净距复核失败'))
                    break
                for _, (other, c, d) in self.dynamic.query(bounds(a, b, (self.w+self.max_width)/2+self.rules['spacing'])):
                    if self.pairs[other]['net'] != pair['net']:
                        dist = segment_distance(a, b, c, d)
                        sep = (self.w+self.pairs[other].get('width', self.w))/2+self.rules['spacing']
                        if dist < sep-EPS or dist < EPS:
                            violations.append((index, '线间净距复核失败'))
                            break
        return list(set(violations))

    def run(self):
        count = len(self.pairs)
        order = sorted(range(count), key=lambda i: math.dist(
            (self.pairs[i]['bump']['x'], self.pairs[i]['bump']['y']),
            (self.pairs[i]['pad']['x'], self.pairs[i]['pad']['y'])))
        queue = deque(order)
        attempts, priority, reasons = Counter(), Counter(), {}
        best, best_cost = {}, math.inf
        analysis = self.rules['analysis']

        def failure_category(reason):
            if '端点无合法出线通道' in reason:
                return '端点出线通道'
            if '单网搜索达到状态上限' in reason:
                return '单网搜索达到上限'
            if '时间上限' in reason or ('达到' in reason and '秒计算上限' in reason):
                return '总时间达到上限'
            if '几何净距复核失败' in reason:
                return '几何净距复核失败'
            if '线间净距复核失败' in reason:
                return '线间净距复核失败'
            if '没有合法路径' in reason:
                return '路径被拥塞或边界阻断'
            return '重布后仍未恢复'

        self.log(f'建立 {self.nx} × {self.ny} 网格，{analysis["net_count"]} 个网络，共 {count} 条树分支。')
        self.log(f'布线参数：网格步长 {self.p:g}，基础线宽 {self.rules["width"]:g}，'
                 f'间距 {self.rules["spacing"]:g}，对角搜索 {"开" if self.rules["diagonal"] else "关"}，'
                 f'单网状态上限 180000，总时限 {ROUTE_TIME_LIMIT_SECONDS} 秒。')
        if analysis['unmatched']:
            self.log(f'{analysis["unmatched_endpoints"]} 个端点名称尚未匹配，不参与布线但保留为障碍。')
        if analysis['pending_thickening']:
            self.log('加粗要求待设置，本次使用基础线宽预览；不能视为已满足加粗要求。')
        for warning in analysis['warnings']:
            self.log(warning)
        self.log('使用 A* 搜索、几何净距检查和局部拆线重布；Bump 和 Pad 按圆形边界处理。')
        timed_out = False
        try:
            while queue:
                self.checkpoint()
                index = queue.popleft()
                attempts[index] += 1
                pair = self.pairs[index]
                self.report(current=pair['net'], completed=len(self.committed), total=count,
                            attempts=sum(attempts.values()))
                if attempts[index] > 1:
                    self.log(f'开始重试：{pair["net"]} · {pair["bump"]["id"]} → {pair["pad"]["id"]} '
                             f'（第 {attempts[index]} 次）')
                self.report(diagnostic={'kind': 'route_started', 'branch': index, 'net': pair['net'],
                                        'bump': pair['bump']['id'], 'pad': pair['pad']['id'],
                                        'source': [pair['bump']['x'], pair['bump']['y']],
                                        'target': [pair['pad']['x'], pair['pad']['y']],
                                        'width': pair.get('width', self.rules['width']),
                                        'attempt': attempts[index]})
                route_started = time.monotonic()
                expanded_before = self.expanded
                points, reason = self.search(pair)
                expanded = self.expanded-expanded_before
                elapsed = time.monotonic()-route_started
                if points:
                    self.commit(index, points)
                    reasons.pop(index, None)
                    self.log(f'布线成功：{pair["net"]} · {pair["bump"]["id"]} → {pair["pad"]["id"]} '
                             f'（第 {attempts[index]} 次，线宽 {pair.get("width", self.rules["width"]):g}{self.rules["unit"]}，'
                             f'路径 {path_length(points):g}，转弯 {turns(points)}，'
                             f'A* 新扩展 {expanded} 个状态，耗时 {elapsed:.2f} 秒）',
                             kind='route_result', branch=index, net=pair['net'],
                             bump=pair['bump']['id'], pad=pair['pad']['id'], status='routed',
                             attempt=attempts[index], expanded=expanded, seconds=elapsed,
                             length=path_length(points), bends=turns(points))
                    self.report(current=pair['net'], completed=len(self.committed), total=count,
                                attempts=sum(attempts.values()))
                else:
                    reasons[index] = reason
                    self.log(f'布线失败：{pair["net"]} · {pair["bump"]["id"]} → {pair["pad"]["id"]} '
                             f'（第 {attempts[index]} 次，线宽 {pair.get("width", self.rules["width"]):g}{self.rules["unit"]}，'
                             f'已布通 {len(self.committed)}/{count}，'
                             f'A* 新扩展 {expanded} 个状态，耗时 {elapsed:.2f} 秒）原因：{reason}',
                             kind='route_result', branch=index, net=pair['net'],
                             bump=pair['bump']['id'], pad=pair['pad']['id'], status='failed',
                             attempt=attempts[index], expanded=expanded, seconds=elapsed, reason=reason)
                    self.report(current=pair['net'], completed=len(self.committed), total=count,
                                attempts=sum(attempts.values()))
                    if attempts[index] < 6:
                        # Widen the local rip-up corridor gradually for congested nets.
                        a = (pair['bump']['x'], pair['bump']['y'])
                        b = (pair['pad']['x'], pair['pad']['y'])
                        corridor = self.p*(3+attempts[index]*3)+self.sep
                        blockers = {}
                        for _, (other, c, d) in self.dynamic.query(bounds(a, b, corridor)):
                            distance = segment_distance(a, b, c, d)
                            if (self.pairs[other]['net'] != pair['net']
                                    and priority[other] <= priority[index]
                                    and attempts[other] < 6 and distance < corridor):
                                blockers[other] = min(blockers.get(other, math.inf), distance)
                        if blockers:
                            blockers = sorted(blockers, key=lambda other: (blockers[other], other))[:6]
                            priority[index] += 1
                            names = ', '.join(self.pairs[other]['net'] for other in blockers)
                            self.log(f'{pair["net"]} 拥塞，走廊 {corridor:g}，拆除 {len(blockers)} 条邻近线路重试：{names}')
                            for other in blockers:
                                self.remove(other)
                                if other not in queue:
                                    queue.append(other)
                            queue.appendleft(index)
                        else:
                            self.log(f'{pair["net"]} 未找到可拆除的邻近线路（走廊 {corridor:g}），停止继续扩大重布。')
                cost = sum(path_length(pts) for pts in self.committed.values())
                if len(self.committed) > len(best) or (len(self.committed) == len(best) and cost < best_cost):
                    best, best_cost = dict(self.committed), cost
        except TimeoutError as exc:
            timed_out = True
            self.log(str(exc))
        for index in list(self.committed):
            self.remove(index)
        for index, pts in best.items():
            self.commit(index, pts)
        violations = self.audit()
        for index, why in violations:
            self.remove(index)
            reasons[index] = why
        routes = []
        for i, pair in enumerate(self.pairs):
            pts = self.committed.get(i, [])
            routes.append({'net': pair['net'], 'bump': pair['bump']['id'], 'pad': pair['pad']['id'],
                           'source_kind': pair['bump']['kind'], 'target_kind': pair['pad']['kind'],
                           'width': pair.get('width', self.rules['width']),
                           'source': [pair['bump']['x'], pair['bump']['y']],
                           'target': [pair['pad']['x'], pair['pad']['y']],
                           'status': 'routed' if pts else 'failed', 'points': pts,
                           'length': path_length(pts), 'bends': turns(pts), 'attempts': attempts[i],
                           'reason': '' if pts else reasons.get(i, '计算达到时间上限，尚未完成。' if timed_out else '重布后未恢复该连接。')})
        routed = len(self.committed)
        counts = Counter(r['net'] for r in routes if r['status'] == 'routed')
        networks = [{**n, 'routed_branches': counts[n['net']],
                     'status': 'routed' if counts[n['net']] == n['branches'] else 'incomplete'} for n in analysis['nets']]
        failed_routes = [r for r in routes if r['status'] == 'failed']
        failure_summary = Counter(failure_category(r['reason']) for r in failed_routes)
        if failed_routes:
            summary = '；'.join(f'{kind} {number} 条' for kind, number in failure_summary.items())
            self.log(f'失败诊断汇总：{summary}')
            for route in failed_routes:
                self.log(f'最终未布通：{route["net"]} · {route["bump"]} → {route["pad"]} · '
                         f'尝试 {route["attempts"]} 次 · {route["reason"]}')
        self.log(f'完成：{routed}/{count} 条布通；{count-routed} 条未布通。已复核输出线路的几何净距。')
        return {'terminals': self.ts, 'routes': routes, 'rules': self.rules, 'analysis': analysis, 'networks': networks,
                'boundary': self.rules['boundary'], 'logs': self.logs,
                'stats': {'total': count, 'routed': routed, 'failed': count-routed,
                          'net_total': len(networks), 'net_routed': sum(n['status'] == 'routed' for n in networks),
                          'unmatched_endpoints': analysis['unmatched_endpoints'],
                          'total_length': sum(r['length'] for r in routes),
                          'bends': sum(r['bends'] for r in routes),
                          'seconds': round(time.monotonic()-self.started, 3),
                          'expanded': self.expanded, 'audit_violations_removed': len(violations),
                          'timed_out': timed_out, 'failure_reasons': dict(failure_summary)},
                'algorithm': 'Independent grid A* + sequential routing + bounded local rip-up/reroute, inspired by OpenROAD RDLRouter.'}
