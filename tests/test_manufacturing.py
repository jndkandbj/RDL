import json
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from rdl.artifacts import bundle, finalize_report_pdf, report_text, save
from rdl.drc import check
from rdl.gds import write, verify
from rdl.process_rules import normalize
from rdl.professional_report import build as professional_report
from rdl.router import prepare
from rdl.tables import guess


def payload(**rules):
    mapping = guess(['ID', 'Net', 'X', 'Y', 'Width', 'Height'])
    return {'bump': {'rows': [['B', 'N', 0, 0, 10, 10]], 'mapping': mapping},
            'pad': {'rows': [['P', 'N', 20, 0, 10, 10]], 'mapping': mapping},
            'rules': rules}


def result_fixture():
    rules = normalize({'unit': 'um', 'width': 2, 'spacing': 1, 'pitch': 5, 'min_width': 2,
                       'precision': 0.001, 'boundary': [-20, -20, 40, 20],
                       'layer_number': 7, 'datatype': 0})
    rules['pitch'] = 5
    rules['boundary_source'] = 'explicit'
    terminals = [
        {'id': 'B', 'kind': 'bump', 'net': 'N', 'x': 0, 'y': 0, 'diameter': 10},
        {'id': 'P', 'kind': 'pad', 'net': 'N', 'x': 20, 'y': 0, 'diameter': 10},
    ]
    route = {'net': 'N', 'bump': 'B', 'pad': 'P', 'source_kind': 'bump', 'target_kind': 'pad',
             'source': [0, 0], 'target': [20, 0], 'points': [(0, 0), (20, 0)],
             'width': 2, 'status': 'routed', 'reason': ''}
    return {'rules': rules, 'boundary': rules['boundary'], 'terminals': terminals,
            'routes': [route], 'networks': [{'net': 'N', 'status': 'routed'}],
            'stats': {'routed': 1, 'total': 1, 'net_routed': 1, 'net_total': 1,
                      'unmatched_endpoints': 0, 'seconds': 0},
            'analysis': {'pending_thickening': [], 'unmatched': []},
            'engine': {'name': 'test-router', 'upstream': 'fixture'},
            'agent': {'rules_confirmed': True, 'profile_name': '', 'history': [],
                      'plan': {'findings': []}, 'diagnosis': {'items': []}}}


class ProcessRuleTests(unittest.TestCase):
    def test_gds_fields_are_limited_to_signed_int2(self):
        with self.assertRaises(ValueError):
            normalize({'layer_number': 32768})
        with self.assertRaises(ValueError):
            normalize({'datatype': 32768})

    def test_explicit_boundary_must_contain_terminal_copper(self):
        with self.assertRaisesRegex(ValueError, 'outside the explicit hard boundary'):
            prepare(payload(width=2, pitch=2, boundary=[-2, -2, 25, 2]))

    def test_keepout_must_be_inside_boundary_and_clear_of_terminals(self):
        with self.assertRaisesRegex(ValueError, 'conflicts with keepout'):
            prepare(payload(width=2, pitch=2, boundary=[-10, -10, 30, 10],
                            keepouts=[{'name': 'KO', 'rect': [-2, -2, 2, 2]}]))


class DrcAndGdsTests(unittest.TestCase):
    def test_professional_report_uses_current_result_values_not_previous_job_literals(self):
        result = result_fixture()
        result['routes'][0].update(length=20, bends=2)
        result['stats'].update(total_length=20, bends=2)
        result['drc'] = check(result)
        report = professional_report(result)
        self.assertIn('1/1 分支', report)
        self.assertIn('1/1 网络', report)
        self.assertNotIn('156/156', report)
        self.assertNotIn('VREG_GATE', report)
        self.assertIn('明确边界', report)

    def test_professional_report_uses_print_layout_on_a4_pages(self):
        result = result_fixture()
        result['drc'] = {'manufacturing_blockers': ['rules_not_confirmed']}
        report = professional_report(result)
        self.assertIn('@media print{.metrics{grid-template-columns:repeat(4,1fr)}', report)
        self.assertIn('h2,h3{break-after:avoid-page;page-break-after:avoid}', report)
        self.assertIn('工艺规则尚未由用户或封装厂确认', report)

    def test_professional_report_compares_candidates_and_marks_selected_pass(self):
        result = result_fixture()
        result['drc'] = check(result)
        result['agent']['history'] = [
            {'pass': 1, 'strategy': 'full', 'selected': False,
             'drc': {'errors': 0}, 'stats': {'routed': 1, 'total': 1,
                                             'total_length': 35, 'bends': 7},
             'objective': {'route_quality': {'p95_detour_ratio': 1.75,
                                             'branches_over_2x': 1}}},
            {'pass': 2, 'strategy': 'quality_local', 'selected': True,
             'drc': {'errors': 0}, 'stats': {'routed': 1, 'total': 1,
                                             'total_length': 22, 'bends': 3},
             'objective': {'route_quality': {'p95_detour_ratio': 1.10,
                                             'branches_over_2x': 0}}},
        ]

        report = professional_report(result)

        self.assertIn('候选方案比较与自动选优', report)
        self.assertIn('2 · 采用', report)
        self.assertIn('quality_local', report)
        self.assertIn('1.10x', report)

    def test_report_is_concise_and_separates_routing_drc_and_manufacturing(self):
        result = result_fixture()
        result['drc'] = check(result)
        result['manufacturing'] = {'format': 'GDSII'}
        result['agent']['seconds'] = 1.25
        report = report_text(result)

        self.assertIn('布线：**全部布通**', report)
        self.assertIn('软件独立 DRC：**通过**', report)
        self.assertIn('GDS 制造输出：**已生成并通过回读验证**', report)
        self.assertIn('线宽 / 最小间距：2.0 / 1.0 µm', report)
        self.assertIn('layout.gds', report)
        self.assertIn('不替代封装厂完整工艺 DRC', report)
        self.assertNotIn('## 每次布线', report)
        self.assertNotIn('优化停止原因', report)

    def test_report_shows_quality_metrics_and_actual_ai_analysis(self):
        result = result_fixture()
        result['routes'][0].update(length=20, bends=2)
        result['stats'].update(total_length=20, bends=2)
        result['drc'] = check(result)
        result['agent']['advice'] = {'mode': 'model', 'model': 'test-model',
                                     'text': '路径已全部布通，存在 2 次转弯；请结合设计目标复核最长路径。'}

        report = report_text(result)

        self.assertIn('## 布线质量指标', report)
        self.assertIn('总计 20.000 µm；平均 20.000 µm；最长 20.000 µm', report)
        self.assertIn('共 2 次；平均每条已布通分支 2.00 次', report)
        self.assertIn('## AI 分析', report)
        self.assertIn(result['agent']['advice']['text'], report)

    def test_report_does_not_claim_ai_analysis_when_it_was_not_generated(self):
        result = result_fixture()
        result['drc'] = check(result)
        report = report_text(result)
        self.assertIn('本次结果未附带 AI 分析', report)

        result['agent']['advice'] = {'mode': 'local_rules', 'text': '本地分析'}
        report = report_text(result)
        self.assertIn('本次未获得 AI 模型分析', report)

    def test_report_explains_manufacturing_blockers(self):
        result = result_fixture()
        result['agent']['rules_confirmed'] = False
        result['rules']['boundary_source'] = 'terminal_margin'
        result['drc'] = check(result)
        result['manufacturing'] = {'status': 'blocked'}
        report = report_text(result)
        self.assertIn('工艺规则尚未确认', report)
        self.assertIn('未设置明确布线边界', report)
        self.assertIn('尚未确认（当前结果仅供预览）', report)

    def test_independent_connectivity_does_not_trust_network_summary(self):
        result = result_fixture()
        result['networks'][0]['status'] = 'incomplete'
        drc = check(result)
        self.assertEqual(drc['summary']['errors'], 0)
        result['routes'][0]['pad'] = 'missing'
        drc = check(result)
        self.assertIn('CONNECTIVITY_RECORD', {v['code'] for v in drc['violations']})
        self.assertIn('DISCONNECTED_NET', {v['code'] for v in drc['violations']})

    def test_gds_single_layer_roundtrip_and_manufacturing_gate(self):
        result = result_fixture()
        result['drc'] = check(result)
        self.assertTrue(result['drc']['manufacturing_ready'])
        raw, info = write(result)
        self.assertTrue(info['readback']['valid'])
        self.assertEqual(verify(raw, 7, 0, info['polygon_count'])['boundaries'], info['polygon_count'])
        with tempfile.TemporaryDirectory() as directory:
            def fake_pdf(_html, pdf):
                Path(pdf).write_bytes(b'%PDF-fake test artifact')
                return Path(pdf)
            with patch('rdl.professional_report.render_pdf', side_effect=fake_pdf):
                save(Path(directory), result)
            self.assertTrue((Path(directory)/'layout.gds').is_file())
            self.assertTrue((Path(directory)/'professional_report.html').is_file())
            self.assertTrue((Path(directory)/'professional_report.pdf').is_file())
            self.assertEqual(result['professional_report']['status'], 'ready')
            with zipfile.ZipFile(io.BytesIO(bundle(Path(directory), Path(directory)/'missing.log'))) as archive:
                self.assertIn('professional_report.html', archive.namelist())
                self.assertIn('professional_report.pdf', archive.namelist())
            blocked = result_fixture()
            blocked['agent']['rules_confirmed'] = False
            blocked['drc'] = check(blocked)
            save(Path(directory), blocked)
            self.assertFalse((Path(directory)/'layout.gds').exists())
            stored = json.loads((Path(directory)/'result.json').read_text(encoding='utf-8'))
            self.assertEqual(stored['manufacturing']['status'], 'blocked')
            with zipfile.ZipFile(io.BytesIO(bundle(Path(directory), Path(directory)/'missing.log'))) as archive:
                self.assertNotIn('layout.gds', archive.namelist())


    def test_report_pdf_can_be_finalized_after_route_artifacts_are_saved(self):
        result = result_fixture()
        result['drc'] = check(result)
        with tempfile.TemporaryDirectory() as directory:
            save(Path(directory), result, render_report_pdf=False)
            self.assertEqual(result['professional_report']['status'], 'pending_pdf')
            self.assertTrue((Path(directory)/'professional_report.html').is_file())
            self.assertFalse((Path(directory)/'professional_report.pdf').exists())
            def fake_pdf(_html, pdf):
                Path(pdf).write_bytes(b'%PDF-fake test artifact')
                return Path(pdf)
            with patch('rdl.professional_report.render_pdf', side_effect=fake_pdf):
                finalized = finalize_report_pdf(Path(directory), result)
            self.assertEqual(finalized['status'], 'ready')
            self.assertTrue((Path(directory)/'professional_report.pdf').is_file())
            stored = json.loads((Path(directory)/'result.json').read_text(encoding='utf-8'))
            self.assertEqual(stored['professional_report']['status'], 'ready')


if __name__ == '__main__':
    unittest.main()
