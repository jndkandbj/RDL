"""JSON bridge to the extracted OpenROAD C++ RDLRouter; no Python search fallback."""
import json
import math
import queue
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path

from .router import Cancelled, path_length, turns
from .geometry import (SpatialIndex, bounds, segment_circle_distance,
                       segment_distance, segment_rect_distance, simplify)

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT/'native/bin/rdl_router.exe'
UPSTREAM = '5df43f4989fe7c323a66b26c78e5f488f0c1e549'
ALGORITHM = f'OpenROAD RDLRouter standalone source adaptation ({UPSTREAM}); circular geometry and exact occupancy filter.'
TIME_LIMIT = 300


class Components:
    def __init__(self, count):
        self.parent = list(range(count))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, a, b):
        a, b = self.find(a), self.find(b)
        if a == b:
            return False
        self.parent[a] = b
        return True


class Router:
    def __init__(self, ts, pairs, rules, cancel=None, report=None, routing_options=None):
        self.ts, self.pairs, self.rules = ts, pairs, rules
        self.cancel, self.report = cancel, report or (lambda **kw: None)
        self.routing_options = routing_options or {'strategy': 'full'}
        self.logs = []
        self.started = time.monotonic()
        self.attempts = Counter()
        self.failure_events = {}
        self.completed = 0
        for i, t in enumerate(ts):
            t['key'] = i

    def optimization_payload(self):
        known_nets = {pair['net'] for pair in self.pairs}

        def net_list(name):
            raw = self.routing_options.get(name, [])
            if not isinstance(raw, list):
                raise ValueError(f'{name} must be a list')
            values = []
            for value in raw:
                if not isinstance(value, str) or value not in known_nets:
                    raise ValueError(f'{name} contains an unknown network')
                if value not in values:
                    values.append(value)
            return values

        order = net_list('net_order')
        reroute = net_list('reroute_nets')
        fixed = self.routing_options.get('fixed_routes', [])
        if not isinstance(fixed, list) or len(fixed) > len(self.pairs):
            raise ValueError('fixed_routes has an invalid size')
        terminals = {(t['kind'], t['id']): i for i, t in enumerate(self.ts)}
        native_fixed, obstacles = [], []
        for route in fixed:
            if not isinstance(route, dict) or route.get('status') != 'routed' or route.get('net') not in known_nets:
                raise ValueError('fixed_routes contains an invalid route')
            points = route.get('points')
            width = route.get('width')
            if (not isinstance(points, list) or len(points) < 2 or not isinstance(width, (int, float))
                    or not math.isfinite(width) or width <= 0):
                raise ValueError('fixed route geometry is invalid')
            try:
                source = terminals[(route['source_kind'], route['bump'])]
                target = terminals[(route['target_kind'], route['pad'])]
            except (KeyError, TypeError):
                raise ValueError('fixed route references an unknown terminal') from None
            clean_points = []
            for point in points:
                if (not isinstance(point, (list, tuple)) or len(point) != 2
                        or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in point)):
                    raise ValueError('fixed route contains an invalid point')
                clean_points.append([float(point[0]), float(point[1])])
            native_fixed.append({'source': source, 'target': target, 'net': route['net'],
                                 'points': clean_points})
            obstacles.append({'net': route['net'], 'width': width, 'points': clean_points})
        if fixed and not reroute:
            raise ValueError('fixed routes require an explicit reroute network list')
        if set(reroute) & {route['net'] for route in fixed}:
            raise ValueError('a network cannot be both frozen and rerouted')
        return {'strategy': str(self.routing_options.get('strategy', 'full'))[:40],
                'net_order': order, 'reroute_nets': reroute,
                'fixed_routes': obstacles}, native_fixed

    def log(self, text, **event):
        self.logs.append(text)
        self.report(log=text, diagnostic=event or None)

    def checkpoint(self):
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled('布线任务已取消。')

    def run(self):
        self.checkpoint()
        if not ENGINE.is_file():
            raise RuntimeError(f'找不到本地 OpenROAD RDL 引擎：{ENGINE}；请恢复该文件或运行 python native/build.py。')
        if self.rules['width'] < .001 or self.rules['pitch'] < .001:
            raise ValueError('本地引擎线宽和网格步长至少为 0.001 输入单位；更精细的尺寸请将坐标及规则统一换算为 µm。')
        optimization, native_fixed = self.optimization_payload()
        self.log(f'启动 OpenROAD RDLRouter 独立源码引擎，版本 {UPSTREAM[:12]}。',
                 kind='engine_start', executable=str(ENGINE), upstream=UPSTREAM, rules=self.rules)
        if optimization['reroute_nets']:
            self.log(f'局部重布：冻结 {len(native_fixed)} 条已通过线路，重布 '
                     f'{len(optimization["reroute_nets"])} 个问题网络。',
                     kind='local_reroute_start', reroute_nets=optimization['reroute_nets'],
                     frozen_routes=len(native_fixed))
        if self.rules['analysis']['pending_thickening']:
            self.log('加粗要求待设置，本次使用基础线宽预览；不能视为已满足加粗要求。')
        for warning in self.rules['analysis']['warnings']:
            self.log(warning)
        requested_limit = self.routing_options.get('time_limit', TIME_LIMIT)
        if type(requested_limit) not in (int, float) or not math.isfinite(requested_limit):
            raise ValueError('routing time limit must be a finite number')
        time_limit = 0.0 if requested_limit <= 0 else min(TIME_LIMIT, float(requested_limit))
        payload = {'terminals': self.ts, 'pairs': self.pairs, 'rules': self.rules,
                   'routing_options': optimization, 'time_limit': time_limit}
        events = queue.Queue()
        errors = []
        creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        process = subprocess.Popen([str(ENGINE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding='utf-8',
                                   creationflags=creationflags, cwd=ROOT)

        def reader():
            try:
                for line in process.stdout:
                    events.put(json.loads(line))
            except Exception as exc:
                events.put(exc)
            finally:
                events.put(None)

        def stderr_reader():
            for line in process.stderr:
                errors.append(line.rstrip())

        out_thread = threading.Thread(target=reader, daemon=True)
        err_thread = threading.Thread(target=stderr_reader, daemon=True)
        out_thread.start()
        err_thread.start()
        result = None
        try:
            process.stdin.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))
            process.stdin.close()
            while True:
                self.checkpoint()
                if time.monotonic()-self.started > time_limit+30:
                    raise RuntimeError('本地引擎超过响应时限，已停止；请查看运行日志。')
                try:
                    event = events.get(timeout=.1)
                except queue.Empty:
                    continue
                if event is None:
                    break
                if isinstance(event, Exception):
                    raise RuntimeError(f'本地引擎输出协议错误：{event}')
                kind = event.get('event')
                diagnostic = {**event, 'kind': kind}
                for side in ('source', 'target'):
                    index = event.get(side)
                    if isinstance(index, int) and 0 <= index < len(self.ts):
                        terminal = self.ts[index]
                        diagnostic[side+'_terminal'] = {k: terminal[k] for k in ('id', 'kind', 'net', 'x', 'y', 'diameter')}
                if kind == 'result':
                    result = event
                elif kind == 'route_started':
                    self.attempts[event['source']] += 1
                    self.report(current=event['net'], completed=self.completed, total=len(self.pairs),
                                attempts=sum(self.attempts.values()), diagnostic=diagnostic)
                elif kind == 'route_result':
                    ok = event['routed']
                    diagnostic['status'] = 'routed' if ok else 'failed'
                    if not ok:
                        self.failure_events[event['source']] = event
                    message = f'{"布线成功" if ok else "连接尝试失败"}：{event["net"]} · 端点索引 {event["source"]} → {event["target"]}；累计扩展 {event["expanded"]}，{event["seconds"]:.2f} 秒。'
                    self.log(message, **diagnostic)
                elif kind == 'best':
                    self.completed = event['routed']
                    self.report(completed=self.completed, total=len(self.pairs), diagnostic=diagnostic)
                elif kind == 'ripup':
                    self.log(f'第 {event["iteration"]} 轮拆线重布：{event["failed"]} 条失败，拆除 {event["removed"]} 条线路。', **diagnostic)
                elif kind == 'message':
                    self.log(event['message'], **diagnostic)
                else:
                    self.report(diagnostic=diagnostic)
            process.wait(timeout=5)
            err_thread.join(timeout=2)
            if process.returncode or result is None:
                raise RuntimeError(f'本地 OpenROAD 引擎异常退出（{process.returncode}）：'+('；'.join(errors)[-4000:] or '没有返回结果'))
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            out_thread.join(timeout=2)
            err_thread.join(timeout=2)
            process.stdout.close()
            process.stderr.close()
            if not process.stdin.closed:
                process.stdin.close()
        result['routes'] = native_fixed+result['routes']
        return self.finish(result)

    def finish(self, native):
        """Independently verify geometry and actual terminal connectivity."""
        rules = self.rules
        width = native['effective_width']
        widths = {p['net']: p.get('width', rules['width']) for p in self.pairs}
        # Native occupancy conservatively reserves max width for every network.
        if width > rules['width']:
            self.log(f'混合线宽：避障按最大线宽 {width:g} 保守预留，输出按各网络指定线宽。')
        routes, removed = [], []
        dynamic = SpatialIndex(max(rules['pitch']*4, width*2+rules['spacing']*2, 1))
        components = Components(len(self.ts))
        tolerance = 1e-7
        for item in native['routes']:
            a, b = item['source'], item['target']
            if not (isinstance(a, int) and isinstance(b, int) and 0 <= a < len(self.ts) and 0 <= b < len(self.ts)):
                raise RuntimeError('引擎返回了无效端点索引。')
            src, dst = self.ts[a], self.ts[b]
            net = item['net']
            if src['net'] != net or dst['net'] != net or net not in widths:
                raise RuntimeError('引擎返回了跨网络连接。')
            points = simplify([tuple(p) for p in item['points']])
            if len(points) == 1 and (src['x'], src['y']) == (dst['x'], dst['y']):
                points = [(src['x'], src['y']), (dst['x'], dst['y'])]
            if len(points) < 2 or any(len(p) != 2 or not all(math.isfinite(v) for v in p) for p in points):
                raise RuntimeError('引擎返回了无效路径。')
            if points[0] != (src['x'], src['y']) or points[-1] != (dst['x'], dst['y']):
                # Native precision is 0.001 input unit; original centers are retained.
                if math.dist(points[0], (src['x'], src['y'])) > .00071 or math.dist(points[-1], (dst['x'], dst['y'])) > .00071:
                    raise RuntimeError('引擎路径没有连接到声明的端点。')
                points[0], points[-1] = (src['x'], src['y']), (dst['x'], dst['y'])
            why = ''
            w = widths[net]
            for c, d in zip(points, points[1:]):
                x0, y0, x1, y1 = rules['boundary']
                if any(not (x0+w/2-tolerance <= p[0] <= x1-w/2+tolerance and y0+w/2-tolerance <= p[1] <= y1-w/2+tolerance) for p in (c, d)):
                    why = '输出复核：线路超出布线边界。'
                    break
                if any(t['net'] != net and segment_circle_distance(c, d, (t['x'], t['y']), t['diameter']/2) < w/2+rules['spacing']-tolerance for t in self.ts):
                    why = '输出复核：线路至异网圆形端点净距不足。'
                    break
                if any(segment_rect_distance(c, d, keepout['rect']) < w/2+rules['spacing']-tolerance
                       for keepout in rules.get('keepouts', [])):
                    why = '输出复核：线路侵入禁布区。'
                    break
                if any(other['net'] != net and segment_distance(c, d, e, f) < (w+other['width'])/2+rules['spacing']-tolerance
                       for _, (other, e, f) in dynamic.query(bounds(c, d, width+rules['spacing']))):
                    why = '输出复核：异网线路净距不足。'
                    break
            if why:
                removed.append((a, b, why))
                self.log(f'{net} · {src["id"]} → {dst["id"]}：{why}', kind='audit_rejected')
                continue
            if not components.join(a, b):
                # Extra same-net geometric joins are allowed, but not counted as
                # an additional independent connection toward n-1 completion.
                continue
            route = self.route_record(a, b, points, w)
            routes.append(route)
            for j, (c, d) in enumerate(zip(points, points[1:])):
                dynamic.add((len(routes), j), bounds(c, d), (route, c, d))
        counts = Counter(r['net'] for r in routes)
        networks = []
        for n in rules['analysis']['nets']:
            ids = [i for i, t in enumerate(self.ts) if t['net'] == n['net']]
            connected = len({components.find(i) for i in ids}) == 1
            networks.append({**n, 'routed_branches': counts[n['net']], 'status': 'routed' if connected else 'incomplete'})
            candidates = sorted((math.dist((self.ts[a]['x'], self.ts[a]['y']), (self.ts[b]['x'], self.ts[b]['y'])), a, b)
                                for j, a in enumerate(ids) for b in ids[j+1:] if components.find(a) != components.find(b))
            for _, a, b in candidates:
                if components.join(a, b):
                    reason = '达到总时间上限，网络仍有未连接的分量。' if native['timed_out'] else 'OpenROAD 拆线重布后仍未找到合法路径，网络仍有未连接的分量。'
                    if not native['timed_out'] and any(
                        math.dist((self.ts[i]['x'], self.ts[i]['y']), (t['x'], t['y'])) < t['diameter']/2+widths[n['net']]/2+rules['spacing']-tolerance
                        for i in (a, b) for t in self.ts if t['net'] != n['net']):
                        reason = '端点无合法出线通道：中心位于异网圆形端点的禁布范围内。'
                    matching = [why for c, d, why in removed if {c, d} == {a, b}]
                    if matching:
                        reason = matching[0]
                    failed = self.route_record(a, b, [], widths[n['net']], reason)
                    routes.append(failed)
                    self.log(f'最终未布通：{n["net"]} · {failed["bump"]} → {failed["pad"]}；{reason}', kind='final_failure', **failed)
        routed = sum(r['status'] == 'routed' for r in routes)
        failed = len(routes)-routed
        reasons = Counter(r['reason'] for r in routes if r['status'] == 'failed')
        self.log(f'完成：{routed}/{len(routes)} 条布通；{failed} 条未布通。已独立复核几何净距及全部端点连通性。', kind='native_summary', upstream=UPSTREAM)
        return {'terminals': self.ts, 'routes': routes, 'rules': rules, 'analysis': rules['analysis'],
                'networks': networks, 'boundary': rules['boundary'], 'logs': self.logs,
                'algorithm': ALGORITHM, 'engine': {'name': 'OpenROAD RDLRouter standalone', 'upstream': UPSTREAM},
                'optimization': {'strategy': self.routing_options.get('strategy', 'full'),
                                 'reroute_nets': list(self.routing_options.get('reroute_nets', [])),
                                 'frozen_routes': len(self.routing_options.get('fixed_routes', []))},
                'stats': {'total': len(routes), 'routed': routed, 'failed': failed,
                          'net_total': len(networks), 'net_routed': sum(n['status'] == 'routed' for n in networks),
                          'unmatched_endpoints': rules['analysis']['unmatched_endpoints'],
                          'total_length': sum(r['length'] for r in routes), 'bends': sum(r['bends'] for r in routes),
                          'seconds': round(time.monotonic()-self.started, 3), 'expanded': native['expanded'],
                          'audit_violations_removed': len(removed), 'timed_out': native['timed_out'], 'failure_reasons': dict(reasons)}}

    def route_record(self, a, b, points, width, reason=''):
        src, dst = self.ts[a], self.ts[b]
        return {'net': src['net'], 'bump': src['id'], 'pad': dst['id'],
                'source_kind': src['kind'], 'target_kind': dst['kind'], 'width': width,
                'source': [src['x'], src['y']], 'target': [dst['x'], dst['y']],
                'status': 'routed' if points else 'failed', 'points': points,
                'length': path_length(points), 'bends': turns(points),
                'attempts': self.attempts[a], 'reason': reason}
