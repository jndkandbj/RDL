"""Independent, deterministic single-layer RDL design-rule checker."""
import math

from .geometry import segment_circle_distance, segment_distance, segment_rect_distance


def check(result):
    rules, boundary = result['rules'], result['boundary']
    terminals, routes = result['terminals'], result['routes']
    spacing = rules['spacing']
    bias = rules.get('etch_bias', 0)
    violations = []

    # Connectivity is recomputed from endpoint identities and routed records;
    # the router's own network-status summary is deliberately not trusted.
    terminal_by_id = {(t['kind'], t['id']): t for t in terminals}
    parent = {(t['kind'], t['id']): (t['kind'], t['id']) for t in terminals}

    def find(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def join(a, b):
        a, b = find(a), find(b)
        if a != b:
            parent[a] = b

    def add(code, message, severity='error', **details):
        violations.append({'code': code, 'severity': severity, 'message': message, **details})

    for route in routes:
        if route['status'] != 'routed':
            add('UNROUTED', f"{route['net']}: route is not complete", net=route['net'])
            continue
        points, width = route['points'], route['width']
        if len(points) < 2:
            add('INVALID_PATH', f"{route['net']}: path has fewer than two points", net=route['net'])
            continue
        endpoints_match = (tuple(points[0]) == tuple(route['source']) and
                           tuple(points[-1]) == tuple(route['target']))
        if not endpoints_match:
            add('ENDPOINT', f"{route['net']}: path does not land on both terminal centers", net=route['net'])
        copper_width = route.get('width', 0)+2*bias
        if copper_width + 1e-9 < rules.get('min_width', 0):
            add('MIN_WIDTH', f"{route['net']}: route is narrower than process minimum", net=route['net'])
        source = terminal_by_id.get((route.get('source_kind'), route.get('bump')))
        target = terminal_by_id.get((route.get('target_kind'), route.get('pad')))
        if not source or not target or source['net'] != route['net'] or target['net'] != route['net']:
            add('CONNECTIVITY_RECORD', f"{route['net']}: route references invalid or cross-net terminals", net=route['net'])
        elif endpoints_match:
            terminal_match = (math.dist(points[0], (source['x'], source['y'])) <= 0.00071 and
                              math.dist(points[-1], (target['x'], target['y'])) <= 0.00071)
            if terminal_match:
                join((source['kind'], source['id']), (target['kind'], target['id']))
            else:
                add('ENDPOINT_RECORD', f"{route['net']}: path endpoints do not match referenced terminals", net=route['net'])
        for index, (a, b) in enumerate(zip(points, points[1:])):
            length = math.dist(a, b)
            if length + 1e-9 < rules.get('min_segment_length', 0):
                add('MIN_SEGMENT', f"{route['net']}: segment is shorter than minimum", net=route['net'], segment=index)
            if (min(a[0], b[0]) < boundary[0] + copper_width/2 - 1e-8 or
                    max(a[0], b[0]) > boundary[2] - copper_width/2 + 1e-8 or
                    min(a[1], b[1]) < boundary[1] + copper_width/2 - 1e-8 or
                    max(a[1], b[1]) > boundary[3] - copper_width/2 + 1e-8):
                add('BOUNDARY', f"{route['net']}: copper crosses the hard routing boundary", net=route['net'], segment=index)
            for keepout in rules.get('keepouts', []):
                if segment_rect_distance(a, b, keepout['rect']) < copper_width/2 + spacing - 1e-8:
                    add('KEEPOUT', f"{route['net']}: copper violates {keepout['name']}", net=route['net'], segment=index, keepout=keepout['name'])
        for t in terminals:
            if t['net'] == route['net']:
                continue
            if any(segment_circle_distance(a, b, (t['x'], t['y']), t['diameter']/2+bias) < copper_width/2+spacing-1e-8
                   for a, b in zip(points, points[1:])):
                add('TRACE_TERMINAL_CLEARANCE', f"{route['net']}: insufficient clearance to terminal {t['id']}", net=route['net'], terminal=t['id'])
    routed = [r for r in routes if r['status'] == 'routed']
    for i, a_route in enumerate(routed):
        for b_route in routed[i+1:]:
            if a_route['net'] == b_route['net']:
                continue
            required = (a_route['width'] + b_route['width'])/2 + 2*bias + spacing
            if any(segment_distance(a, b, c, d) < required-1e-8
                   for a, b in zip(a_route['points'], a_route['points'][1:])
                   for c, d in zip(b_route['points'], b_route['points'][1:])):
                add('TRACE_CLEARANCE', f"{a_route['net']} and {b_route['net']}: insufficient trace clearance",
                    net=a_route['net'], other_net=b_route['net'])
    for i, a in enumerate(terminals):
        x0, y0, x1, y1 = boundary
        radius = a['diameter']/2+bias
        if (a['x']-radius < x0-1e-8 or a['y']-radius < y0-1e-8 or
                a['x']+radius > x1+1e-8 or a['y']+radius > y1+1e-8):
            add('TERMINAL_BOUNDARY', f"{a['id']}: terminal copper exceeds hard boundary", terminal=a['id'])
        for keepout in rules.get('keepouts', []):
            if segment_circle_distance((a['x'], a['y']), (a['x'], a['y']),
                                       (min(max(a['x'], keepout['rect'][0]), keepout['rect'][2]),
                                       min(max(a['y'], keepout['rect'][1]), keepout['rect'][3])), 0) < radius+spacing-1e-8:
                add('TERMINAL_KEEPOUT', f"{a['id']}: terminal violates {keepout['name']}", terminal=a['id'], keepout=keepout['name'])
        for b in terminals[i+1:]:
            if a['net'] == b['net']:
                continue
            actual = math.dist((a['x'], a['y']), (b['x'], b['y'])) - (a['diameter']+b['diameter'])/2-2*bias
            if actual < spacing-1e-8:
                add('TERMINAL_CLEARANCE', f"{a['id']} and {b['id']}: insufficient terminal clearance",
                    net=a['net'], other_net=b['net'], actual=actual, required=spacing)
    for keepout in rules.get('keepouts', []):
        kx0, ky0, kx1, ky1 = keepout['rect']
        if kx0 < boundary[0] or ky0 < boundary[1] or kx1 > boundary[2] or ky1 > boundary[3]:
            add('KEEPOUT_BOUNDARY', f"{keepout['name']}: keepout lies outside the hard boundary", keepout=keepout['name'])
    failed = sum(r['status'] != 'routed' for r in routes)
    expected_nets = {t['net'] for t in terminals}
    for net in expected_nets:
        ids = [(t['kind'], t['id']) for t in terminals if t['net'] == net]
        if ids and len({find(item) for item in ids}) != 1:
            add('DISCONNECTED_NET', f"{net}: independently recomputed terminal connectivity is incomplete", net=net)
    if result['stats'].get('unmatched_endpoints'):
        add('UNMATCHED_ENDPOINTS', 'Unmatched endpoints remain', count=result['stats']['unmatched_endpoints'])
    errors = sum(v['severity'] == 'error' for v in violations)
    confirmed = bool(result.get('agent', {}).get('rules_confirmed'))
    explicit_boundary = rules.get('boundary_source') == 'explicit'
    manufacturing_ready = errors == 0 and failed == 0 and confirmed and explicit_boundary
    return {'checker': 'rdl-independent-drc', 'version': 1, 'violations': violations,
            'summary': {'errors': errors, 'warnings': 0},
            'manufacturing_ready': manufacturing_ready,
            'manufacturing_blockers': ([x for x, ok in [('rules_not_confirmed', confirmed),
                ('explicit_boundary_missing', explicit_boundary), ('unrouted_or_drc_errors', errors == 0 and failed == 0)] if not ok])}
