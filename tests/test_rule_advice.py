import json
import unittest
from unittest.mock import MagicMock, patch

from rdl import agent


def payload():
    headers = ['ID', 'Net', 'X', 'Y']
    return {
        'bump': {'headers': headers, 'rows': [['B1', 'N1', 0, 0]],
                 'mapping': {'id': 0, 'net': 1, 'x': 2, 'y': 3}},
        'pad': {'headers': headers, 'rows': [['P1', 'N1', 100, 50]],
                'mapping': {'id': 0, 'net': 1, 'x': 2, 'y': 3}},
        'rules': {'width': 4, 'spacing': 4, 'pitch': 10, 'margin': 100,
                  'bump_size': 20, 'pad_size': 30, 'bend_penalty': 15,
                  'diagonal': True, 'unit': 'µm'},
        'agent': {'use_ai': True},
    }


class RuleAdviceTests(unittest.TestCase):
    def test_context_contains_aggregate_geometry_not_source_rows(self):
        context = agent.rule_advice_context(payload())
        self.assertEqual(context['design']['terminal_count'], 2)
        self.assertEqual(context['design']['coordinate_bounds'], [0, 0, 100, 50])
        self.assertNotIn('tables', context)
        self.assertNotIn('B1', json.dumps(context))
        self.assertEqual(context['current_rules']['width'], 4)
        self.assertIn('declared_type_counts', context['design'])
        self.assertIn('design_findings', context)

    def test_design_intent_prefers_uploaded_type_and_flags_conflict(self):
        terminals = [
            {'net': 'VDDAP', 'kind': 'bump', 'type': '', 'thicken': False, 'thicken_note': ''},
            {'net': 'VDDAP', 'kind': 'pad', 'type': 'Power', 'thicken': True, 'thicken_note': '是'},
            {'net': 'VDDAP', 'kind': 'pad', 'type': 'GND', 'thicken': True, 'thicken_note': '是'},
            {'net': 'CTRL', 'kind': 'bump', 'type': '', 'thicken': False, 'thicken_note': ''},
            {'net': 'CTRL', 'kind': 'pad', 'type': 'Signal', 'thicken': False, 'thicken_note': ''},
        ]
        analysis = {'alias_suggestions': [], 'unmatched_endpoints': 0,
                    'accepted_aliases': [], 'thickened_nets': ['VDDAP']}

        intent = agent.infer_design_intent(terminals, analysis)

        self.assertEqual(intent['type_conflicts'][0]['net'], 'VDDAP')
        control = next(n for n in intent['networks'] if n['net'] == 'CTRL')
        self.assertEqual(control['role'], 'signal')
        self.assertEqual(control['confidence'], 'high')
        self.assertIn('set_thick_width', [r['code'] for r in intent['recommendations']])

    @patch('rdl.agent.urllib.request.build_opener')
    @patch('rdl.agent.model_config')
    @patch('rdl.agent.model_status')
    def test_model_returns_only_allowed_editable_search_rules(self, status, config, build_opener):
        status.return_value = {'configured': True, 'model': 'test-model', 'api_format': 'chat_completions'}
        config.return_value = {'endpoint': 'https://relay.example/v1', 'api_key': 'secret',
                               'api_format': 'chat_completions'}
        response = MagicMock()
        response.read.return_value = json.dumps({'choices': [{'message': {'content': json.dumps({
            'summary': '按设计范围建议较细搜索网格。',
            'rule_suggestions': {'pitch': 5, 'margin': 80, 'bend_penalty': 12, 'diagonal': False},
        })}}]}).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        build_opener.return_value = opener

        result = agent.model_advice(agent.rule_advice_context(payload()), rules_mode=True)
        self.assertEqual(result['mode'], 'model')
        self.assertEqual(result['rule_suggestions']['pitch'], 5)
        body = json.loads(opener.open.call_args.args[0].data)
        self.assertNotIn('B1', json.dumps(body))
        self.assertNotIn('rows', json.dumps(body))

    @patch('rdl.agent.urllib.request.build_opener')
    @patch('rdl.agent.model_config')
    @patch('rdl.agent.model_status')
    def test_model_cannot_override_process_rules(self, status, config, build_opener):
        status.return_value = {'configured': True, 'model': 'test-model', 'api_format': 'chat_completions'}
        config.return_value = {'endpoint': 'https://relay.example/v1', 'api_key': 'secret',
                               'api_format': 'chat_completions'}
        response = MagicMock()
        response.read.return_value = json.dumps({'choices': [{'message': {'content': json.dumps({
            'summary': '建议', 'rule_suggestions': {'width': 1},
        })}}]}).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        build_opener.return_value = opener

        result = agent.model_advice(agent.rule_advice_context(payload()), rules_mode=True)
        self.assertEqual(result['mode'], 'local_rules')
        self.assertNotIn('rule_suggestions', result)


if __name__ == '__main__':
    unittest.main()
