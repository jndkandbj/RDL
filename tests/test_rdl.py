import base64
import io
import json
import threading
import unittest
import zipfile
from collections import Counter
from pathlib import Path

from app import demo
from rdl.geometry import segment_distance, segment_rect_distance
from rdl.router import Cancelled, Router, prepare
from rdl.tables import guess, inspect_sheet, read_table, terminals


def payload(bumps, pads, **rules):
    headers = ['ID', 'Net', 'X', 'Y', 'Width', 'Height']
    return {'bump': {'rows': bumps, 'mapping': guess(headers)},
            'pad': {'rows': pads, 'mapping': guess(headers)}, 'rules': rules}


class GeometryTests(unittest.TestCase):
    def test_diagonal_crossing_and_clearance(self):
        self.assertEqual(segment_distance((0, 0), (10, 10), (0, 10), (10, 0)), 0)
        self.assertEqual(segment_distance((0, 0), (10, 0), (0, 4), (10, 4)), 4)
        self.assertEqual(segment_rect_distance((-3, 0), (3, 0), (-1, -1, 1, 1)), 0)
        self.assertEqual(segment_rect_distance((-3, 5), (3, 5), (-1, -1, 1, 1)), 4)


class ImportTests(unittest.TestCase):
    def test_chinese_csv_and_units(self):
        t = read_table('pins.csv', '编号,网络名,X (um),Y (um)\nB1,N1,1.5,-2\n'.encode('utf-8-sig'))
        rows = t['sheets'][0]['rows']
        ts = terminals({'rows': rows[1:], 'mapping': guess(rows[0])}, 'bump', 20)
        self.assertEqual((ts[0]['x'], ts[0]['y'], ts[0]['width']), (1.5, -2, 20))

    def test_xlsx_shared_inline_and_missing_formula_cache(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as z:
            z.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Pins" sheetId="1" r:id="r1"/></sheets></workbook>')
            z.writestr('xl/_rels/workbook.xml.rels', '<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>')
            z.writestr('xl/sharedStrings.xml', '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>X</t></si></sst>')
            z.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>Y</t></is></c></row><row r="2"><c r="A2"><v>12.5</v></c><c r="B2"><f>1+2</f></c></row></sheetData></worksheet>')
        table = read_table('t.xlsx', out.getvalue())
        self.assertEqual(table['sheets'][0]['rows'], [['X', 'Y'], ['12.5', '#FORMULA_NO_CACHE']])
        self.assertTrue(table['warnings'])

    def test_invalid_coordinates_and_legacy_format(self):
        with self.assertRaises(ValueError):
            read_table('a.xls', b'bad')
        with self.assertRaises(ValueError):
            terminals({'rows': [['NaN', '0']], 'mapping': {'x': 0, 'y': 1}}, 'bump', 20)

    def test_gb18030_and_utf16(self):
        text = '编号,网络名,X,Y\n引脚一,信号,12,-4\n'
        for encoding in ('gb18030', 'utf-16'):
            table = read_table('pins.csv', text.encode(encoding))
            self.assertEqual(table['sheets'][0]['rows'][1], ['引脚一', '信号', '12', '-4'])


class RoutingTests(unittest.TestCase):
    def test_demo_and_final_clearance(self):
        d = demo()
        p = {k: {'rows': v['sheets'][0]['rows'][1:], 'mapping': guess(v['sheets'][0]['rows'][0])} for k, v in d.items()}
        engine = Router(*prepare(p))
        result = engine.run()
        self.assertEqual(result['stats']['routed'], 20)
        self.assertEqual(engine.audit(), [])
        # Separate pairwise check of exported line segments.
        for i, route in enumerate(result['routes']):
            self.assertEqual(route['points'][0], tuple(route['source']))
            self.assertEqual(route['points'][-1], tuple(route['target']))
            for other in result['routes'][i+1:]:
                for a, b in zip(route['points'], route['points'][1:]):
                    for c, d in zip(other['points'], other['points'][1:]):
                        self.assertGreaterEqual(segment_distance(a, b, c, d)+1e-8, result['rules']['width']+result['rules']['spacing'])

    def test_off_grid_access_and_orthogonal_segments(self):
        p = payload([['B', 'N', 3.25, 7.5, 20, 20]], [['P', 'N', 183.5, 121.25, 30, 30]], diagonal=False)
        r = Router(*prepare(p)).run()['routes'][0]
        self.assertEqual(r['status'], 'routed')
        self.assertEqual(r['points'][0], (3.25, 7.5))
        self.assertEqual(r['points'][-1], (183.5, 121.25))
        self.assertTrue(all(a[0] == b[0] or a[1] == b[1] for a, b in zip(r['points'], r['points'][1:])))

    def test_foreign_terminal_blocks_escape(self):
        p = payload([['B1', 'N1', 0, 0, 20, 20], ['B2', 'N2', 0, 0, 40, 40]],
                    [['P1', 'N1', 200, 0, 20, 20], ['P2', 'N2', -200, 0, 20, 20]])
        result = Router(*prepare(p)).run()
        self.assertEqual(result['stats']['routed'], 0)
        self.assertTrue(all(not r['points'] and r['reason'] for r in result['routes']))

    def test_multiterminal_tree_connects_all_and_allows_same_net_overlap(self):
        p = payload([['B1', 'N', 0, 0, 20, 20], ['B2', 'N', 0, 0, 20, 20]],
                    [['P1', 'N', 100, 0, 20, 20], ['P2', 'N', 200, 0, 20, 20]])
        engine = Router(*prepare(p))
        result = engine.run()
        self.assertEqual(result['stats']['total'], 3)
        self.assertEqual(result['stats']['routed'], 3)
        self.assertEqual(result['stats']['net_routed'], 1)
        reached = {0}
        edges = [(x['bump']['key'], x['pad']['key']) for x in engine.pairs]
        for _ in range(4):
            for a, b in edges:
                if a in reached or b in reached:
                    reached.update((a, b))
        self.assertEqual(reached, {0, 1, 2, 3})
        self.assertEqual(engine.audit(), [])

    def test_unmatched_and_explicit_alias(self):
        p = payload([['B', 'RXIN1', 0, 0, 20, 20]], [['P', 'RX1', 200, 0, 20, 20]])
        p['aliases'] = []  # Explicitly disable the project's confirmed aliases.
        _, pairs, rules = prepare(p)
        self.assertEqual(pairs, [])
        self.assertEqual(rules['analysis']['unmatched_endpoints'], 2)
        self.assertEqual(rules['analysis']['alias_suggestions'], [{'bump': 'RXIN1', 'pad': 'RX1'}])
        p['aliases'] = rules['analysis']['alias_suggestions']
        ts, pairs, rules = prepare(p)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(rules['analysis']['unmatched'], [])
        self.assertEqual(ts[1]['original_net'], 'RX1')
        self.assertEqual(ts[1]['net'], 'RXIN1')
        p['aliases'] *= 2
        with self.assertRaises(ValueError):
            prepare(p)

    def test_per_net_width_and_foreign_clearance(self):
        p = payload([['B1', 'N1', 0, 0, 20, 20], ['B2', 'N2', 0, 60, 20, 20]],
                    [['P1', 'N1', 200, 0, 20, 20, '是，加粗到space极限'],
                     ['P2', 'N2', 200, 60, 20, 20]], thick_width=24)
        p['pad']['mapping']['thicken'] = 6
        engine = Router(*prepare(p))
        result = engine.run()
        self.assertEqual(result['stats']['routed'], 2)
        self.assertEqual({r['net']:r['width'] for r in result['routes']}, {'N1': 24, 'N2': 4})
        a, b = result['routes']
        for c, d in zip(a['points'], a['points'][1:]):
            for e, f in zip(b['points'], b['points'][1:]):
                self.assertGreaterEqual(segment_distance(c, d, e, f)+1e-8, 18)
        engine.activate(engine.pairs[0])
        self.assertFalse(engine.valid((50, 43), (150, 43)))
        self.assertTrue(engine.valid((50, 42), (150, 42)))
        self.assertEqual(engine.audit(), [])
        self.assertEqual(result['analysis']['pending_thickening'], [])
        del p['rules']['thick_width']
        self.assertEqual(prepare(p)[2]['analysis']['pending_thickening'], ['N1'])

    def test_grid_limits(self):
        with self.assertRaises(ValueError):
            prepare(payload([['B', 'N', 0, 0, 20, 20]], [['P', 'N', 200, 0, 20, 20]], pitch=.01))

    def test_real_workbook_recognition_and_network_counts(self):
        base = Path(__file__).resolve().parents[2]
        if not all((base/name).is_file() for name in ['Bump List.xlsx', 'Pad List.xlsx']):
            self.skipTest('用户原始 Excel 不在本机')
        p = {}
        for kind, name in [('bump', 'Bump List.xlsx'), ('pad', 'Pad List.xlsx')]:
            sheet = read_table(name, (base/name).read_bytes())['sheets'][0]
            info = inspect_sheet(sheet)
            p[kind] = {'rows': sheet['rows'][info['header']+1:], 'mapping': info['guesses'], 'metadata': info['metadata']}
            self.assertEqual(info['header'], 0)
            self.assertEqual(info['guesses']['net'], 1)
        ts, pairs, rules = prepare(p)
        self.assertEqual(Counter(t['kind'] for t in ts), {'bump': 66, 'pad': 146})
        self.assertEqual({t['width'] for t in ts if t['kind']=='bump'}, {200})
        self.assertEqual({t['height'] for t in ts if t['kind']=='pad'}, {50})
        self.assertEqual(rules['die'], [-1775, -1640, 1775, 1640])
        self.assertEqual(rules['analysis']['net_count'], 56)
        self.assertEqual(len(rules['analysis']['accepted_aliases']), 13)
        self.assertEqual(len(pairs), 156)
        p['aliases'] = []
        _, pairs, rules = prepare(p)
        self.assertEqual(rules['analysis']['net_count'], 43)
        self.assertEqual(len(rules['analysis']['alias_suggestions']), 13)
        p['aliases'] = rules['analysis']['alias_suggestions']
        _, pairs, rules = prepare(p)
        self.assertEqual(rules['analysis']['net_count'], 56)
        self.assertEqual(rules['analysis']['unmatched_endpoints'], 0)
        self.assertEqual(len(pairs), 156)

    def test_cancel(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(Cancelled):
            Router(*prepare(payload([['B', 'N', 0, 0, 20, 20]], [['P', 'N', 200, 0, 20, 20]])), cancel=event).run()


if __name__ == '__main__':
    unittest.main()
