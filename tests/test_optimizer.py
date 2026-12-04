import copy
import threading
import unittest

from rdl.agent import evaluate, local_scope, priority_order, quality_scope, route_quality, run
from rdl.drc import check
from rdl.native_router import Router
from rdl.router import prepare
from rdl.tables import guess


def payload():
    mapping = guess(['ID', 'Net', 'X', 'Y', 'Width', 'Height'])
    return {
        'bump': {'rows': [['B1', 'N1', -100, 0, 10, 10],
                          ['B2', 'N2', 0, -100, 10, 10]], 'mapping': mapping},
        'pad': {'rows': [['P1', 'N1', 100, 0, 10, 10],
                         ['P2', 'N2', 0, 100, 10, 10]], 'mapping': mapping},
        'rules': {'width': 4, 'spacing': 2, 'pitch': 5,
                  'boundary': [-130, -130, 130, 130]}}


class OptimizerTests(unittest.TestCase):
    def base_result(self):
        ts, pairs, rules = prepare(payload())
        return Router(ts, pairs, rules).run()

    def test_legal_incomplete_beats_complete_result_with_hard_drc(self):
        legal_incomplete = self.base_result()
        failed = next(route for route in legal_incomplete['routes'] if route['net'] == 'N2')
        failed.update(status='failed', points=[], length=0, bends=0, reason='fixture')
        legal_incomplete['stats'].update(routed=1, failed=1, net_routed=1)
        next(net for net in legal_incomplete['networks'] if net['net'] == 'N2')['status'] = 'incomplete'
        legal_obj = evaluate(legal_incomplete, True)

        complete_but_illegal = self.base_result()
        complete_but_illegal['routes'][0]['points'][1] = (complete_but_illegal['boundary'][2]+50, 0)
        complete_obj = evaluate(complete_but_illegal, True)
        self.assertGreater(complete_obj['hard_drc_errors'], 0)
        self.assertGreater(tuple(-v for v in legal_obj['values']),
                           tuple(-v for v in complete_obj['values']))

    def test_problem_networks_are_prioritized_and_clean_routes_frozen(self):
        result = self.base_result()
        n2 = next(route for route in result['routes'] if route['net'] == 'N2')
        n2.update(status='failed', points=[], length=0, bends=0, reason='fixture')
        result['stats'].update(routed=1, failed=1, net_routed=1)
        next(net for net in result['networks'] if net['net'] == 'N2')['status'] = 'incomplete'
        result['drc'] = check(result)
        self.assertEqual(priority_order(result)[0], 'N2')
        focus, fixed = local_scope(result)
        self.assertEqual(focus, ['N2'])
        self.assertTrue(fixed)
        self.assertEqual({route['net'] for route in fixed}, {'N1'})

    def test_detour_quality_is_measured_and_drives_local_reroute(self):
        result = self.base_result()
        route = next(route for route in result['routes'] if route['net'] == 'N1')
        route.update(points=[(-100, 0), (-100, 100), (100, 100), (100, 0)],
                     length=400, bends=2)
        result['stats']['total_length'] = sum(item['length'] for item in result['routes'])
        result['stats']['bends'] = sum(item['bends'] for item in result['routes'])
        result['drc'] = {'violations': [], 'summary': {'errors': 0, 'warnings': 0}}

        quality = route_quality(result)
        self.assertEqual(quality['branches_over_1_5x'], 1)
        self.assertEqual(quality['max_detour_ratio'], 2)
        focus, fixed = local_scope(result)
        self.assertEqual(focus, ['N1'])
        self.assertEqual({item['net'] for item in fixed}, {'N2'})

    def test_complete_candidate_with_lower_detour_beats_shorter_total_only_candidate(self):
        baseline = self.base_result()
        detoured = copy.deepcopy(baseline)
        route = detoured['routes'][0]
        direct = ((route['target'][0]-route['source'][0])**2 +
                  (route['target'][1]-route['source'][1])**2) ** .5
        route['length'] = direct*2.1
        detoured['stats']['total_length'] = sum(item['length'] for item in detoured['routes'])
        clean_obj = evaluate(baseline, True)
        detour_obj = evaluate(detoured, True)
        self.assertGreater(tuple(-v for v in clean_obj['values']),
                           tuple(-v for v in detour_obj['values']))

    def test_post_drc_quality_search_is_limited_to_one_bounded_candidate(self):
        inputs = prepare(payload())
        calls, routing_options = [], []

        class FixedRouter:
            def __init__(self, result):
                self.result = result

            def run(self):
                return copy.deepcopy(self.result)

        def factory(terminals, pairs, rules, **kwargs):
            calls.append(rules['pitch'])
            routing_options.append(kwargs['routing_options'])
            return FixedRouter(self.base_result())

        result = run(inputs, {'max_passes': 3, 'rules_confirmed': True,
                              'use_ai': False, 'profile_name': ''}, {},
                     threading.Event(), lambda **kwargs: None, factory)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(result['agent']['history']), 2)
        self.assertEqual(result['agent']['history'][0]['drc']['errors'], 0)
        self.assertEqual(routing_options[1]['time_limit'], 45)
        self.assertEqual(result['agent']['stop_reason'], 'quality_no_improvement')

    def test_improved_quality_candidate_is_adopted_without_a_third_pass(self):
        inputs = prepare(payload())
        clean = self.base_result()
        detoured = copy.deepcopy(clean)
        route = detoured['routes'][0]
        route['length'] *= 2.1
        detoured['stats']['total_length'] = sum(item['length'] for item in detoured['routes'])
        candidates = [detoured, clean]

        class FixedRouter:
            def __init__(self, result):
                self.result = result

            def run(self):
                return copy.deepcopy(self.result)

        def factory(terminals, pairs, rules, **kwargs):
            return FixedRouter(candidates.pop(0))

        result = run(inputs, {'max_passes': 3, 'rules_confirmed': True,
                              'use_ai': False, 'profile_name': ''}, {},
                     threading.Event(), lambda **kwargs: None, factory)
        self.assertEqual(len(result['agent']['history']), 2)
        self.assertEqual(result['agent']['selected_pass'], 2)
        self.assertEqual(result['agent']['stop_reason'], 'quality_improved')

    def test_quality_scope_is_capped_to_small_worst_net_set(self):
        routes = [{'net': f'N{i}', 'status': 'routed', 'source': [0, 0], 'target': [100, 0],
                   'length': 300+i, 'bends': 10} for i in range(100)]
        focus = quality_scope({'routes': routes})
        self.assertEqual(len(focus), 6)
        self.assertEqual(focus[0], 'N99')

    def test_local_reroute_respects_frozen_wire_and_passes_drc(self):
        ts, pairs, rules = prepare(payload())
        base = Router(ts, pairs, rules).run()
        fixed = copy.deepcopy(next(route for route in base['routes'] if route['net'] == 'N1'))
        fixed['points'] = [(-100, 0), (100, 0)]
        events = []
        local = Router(ts, pairs, rules, report=lambda **kw: events.append(kw),
                       routing_options={'strategy': 'local_reroute', 'reroute_nets': ['N2'],
                                        'net_order': ['N2', 'N1'], 'fixed_routes': [fixed]}).run()
        n1 = next(route for route in local['routes'] if route['net'] == 'N1')
        n2 = next(route for route in local['routes'] if route['net'] == 'N2')
        self.assertEqual(n1['points'], fixed['points'])
        self.assertEqual(n2['status'], 'routed')
        self.assertTrue(any(abs(point[0]) > 5 for point in n2['points']))
        self.assertEqual(check(local)['summary']['errors'], 0)

    def test_native_queue_honors_network_priority(self):
        ts, pairs, rules = prepare(payload())
        events = []
        Router(ts, pairs, rules, report=lambda **kw: events.append(kw),
               routing_options={'strategy': 'full_priority', 'net_order': ['N2', 'N1']}).run()
        started = [event['diagnostic']['net'] for event in events
                   if event.get('diagnostic', {}).get('kind') == 'route_started']
        self.assertTrue(started)
        self.assertEqual(started[0], 'N2')


if __name__ == '__main__':
    unittest.main()
