"""Exercise the actual extracted executable and the independent output audit."""
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from app import demo
from rdl.native_router import Components, Router, UPSTREAM
from rdl.router import Cancelled, prepare
from rdl.geometry import segment_rect_distance
from rdl.tables import guess


def payload(bumps, pads, **rules):
    mapping = guess(['ID', 'Net', 'X', 'Y', 'Width', 'Height'])
    return {'bump': {'rows': bumps, 'mapping': mapping},
            'pad': {'rows': pads, 'mapping': mapping}, 'rules': rules}


class NativeTests(unittest.TestCase):
    def test_native_search_routes_around_keepout(self):
        p = payload([['B', 'N', 0, 0, 10, 10]], [['P', 'N', 100, 0, 10, 10]],
                    width=4, spacing=2, pitch=5, boundary=[-20, -40, 120, 40],
                    keepouts=[{'name': 'CENTER', 'rect': [40, -15, 60, 15]}])
        result = Router(*prepare(p)).run()
        self.assertEqual(result['stats']['failed'], 0)
        route = result['routes'][0]
        self.assertTrue(any(abs(point[1]) > 15 for point in route['points']))
        self.assertTrue(all(segment_rect_distance(a, b, [40, -15, 60, 15]) >= 4
                            for a, b in zip(route['points'], route['points'][1:])))

    def test_nested_same_net_circles_and_all_terminal_connectivity(self):
        p = payload([['B', 'N', 0, 0, 200, 200]],
                    [['P1', 'N', 3, 28, 50, 50], ['P2', 'N', 300, 0, 50, 50]], width=1, spacing=1)
        result = Router(*prepare(p)).run()
        self.assertEqual(result['stats']['routed'], 2)
        self.assertEqual(result['stats']['net_routed'], 1)
        self.assertEqual(result['stats']['audit_violations_removed'], 0)
        self.assertEqual(result['engine']['upstream'], UPSTREAM)
        components = Components(3)
        coordinates = {(t['x'], t['y']): i for i, t in enumerate(result['terminals'])}
        for route in result['routes']:
            components.join(coordinates[tuple(route['source'])], coordinates[tuple(route['target'])])
        self.assertEqual(len({components.find(i) for i in range(3)}), 1)

    def test_coincident_same_net_terminals(self):
        p = payload([['B1', 'N', 0, 0, 20, 20], ['B2', 'N', 0, 0, 20, 20]],
                    [['P', 'N', 100, 0, 20, 20]])
        result = Router(*prepare(p)).run()
        self.assertEqual(result['stats']['routed'], 2)
        self.assertEqual(result['stats']['net_routed'], 1)

    def test_demo_through_native_engine(self):
        p = {k: {'rows': v['sheets'][0]['rows'][1:], 'mapping': guess(v['sheets'][0]['rows'][0])}
             for k, v in demo().items()}
        result = Router(*prepare(p)).run()
        self.assertEqual(result['stats']['routed'], 20)
        self.assertEqual(result['stats']['audit_violations_removed'], 0)

    def test_missing_executable_has_no_python_fallback(self):
        p = payload([['B', 'N', 0, 0, 20, 20]], [['P', 'N', 100, 0, 20, 20]])
        with patch('rdl.native_router.ENGINE', Path('missing-native-engine.exe')):
            with self.assertRaisesRegex(RuntimeError, '找不到本地'):
                Router(*prepare(p)).run()

    def test_cancel_before_launch(self):
        cancel = threading.Event()
        cancel.set()
        p = payload([['B', 'N', 0, 0, 20, 20]], [['P', 'N', 100, 0, 20, 20]])
        with self.assertRaises(Cancelled):
            Router(*prepare(p), cancel=cancel).run()

    def test_audit_rejects_crossing_foreign_routes(self):
        p = payload([['B1', 'N1', -100, 0, 10, 10], ['B2', 'N2', 0, -100, 10, 10]],
                    [['P1', 'N1', 100, 0, 10, 10], ['P2', 'N2', 0, 100, 10, 10]])
        router = Router(*prepare(p))
        result = router.finish({'effective_width': 4, 'timed_out': False, 'expanded': 0, 'routes': [
            {'source': 0, 'target': 2, 'net': 'N1', 'points': [[-100, 0], [100, 0]]},
            {'source': 1, 'target': 3, 'net': 'N2', 'points': [[0, -100], [0, 100]]}]})
        self.assertEqual(result['stats']['audit_violations_removed'], 1)
        self.assertEqual(result['stats']['routed'], 1)
        self.assertEqual(result['stats']['failed'], 1)

    def test_covering_all_terminals_does_not_mean_connected(self):
        p = payload([['B1', 'N', 0, 0, 10, 10], ['B2', 'N', 100, 0, 10, 10]],
                    [['P1', 'N', 200, 0, 10, 10], ['P2', 'N', 300, 0, 10, 10]])
        result = Router(*prepare(p)).finish({'effective_width': 4, 'timed_out': False, 'expanded': 0, 'routes': [
            {'source': 0, 'target': 1, 'net': 'N', 'points': [[0, 0], [100, 0]]},
            {'source': 2, 'target': 3, 'net': 'N', 'points': [[200, 0], [300, 0]]}]})
        self.assertEqual(result['stats']['net_routed'], 0)
        self.assertEqual(result['stats']['failed'], 1)


if __name__ == '__main__':
    unittest.main()
