import json
import urllib.error
import unittest
from unittest.mock import MagicMock, patch

from rdl import agent


class AgentModelConfigTests(unittest.TestCase):
    def test_deepseek_provider_keeps_official_endpoint_and_model(self):
        config = agent.validate_model_config({
            'provider': 'deepseek', 'endpoint': 'https://api.deepseek.com',
            'model': 'deepseek-chat', 'api_key': 'secret'
        })
        self.assertEqual(config['provider'], 'deepseek')

    @patch('rdl.agent.urllib.request.build_opener')
    def test_connection_test_calls_deepseek_compatible_path(self, build_opener):
        response = MagicMock()
        response.read.return_value = json.dumps({'choices': [{'message': {'content': 'OK'}}]}).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        build_opener.return_value = opener

        result = agent.test_model_connection({
            'provider': 'deepseek', 'endpoint': 'https://api.deepseek.com',
            'model': 'deepseek-chat', 'api_key': 'secret'
        })

        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'https://api.deepseek.com/chat/completions')
        self.assertEqual(request.get_header('User-agent'), 'OpenAI/Python')
        self.assertEqual(request.get_header('Accept'), 'application/json')
        self.assertTrue(result['ok'])

    @patch('rdl.agent.urllib.request.build_opener')
    def test_connection_test_calls_custom_openai_compatible_path(self, build_opener):
        response = MagicMock()
        response.read.return_value = json.dumps({'choices': [{'message': {'content': 'OK'}}]}).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        build_opener.return_value = opener

        agent.test_model_connection({
            'endpoint': 'https://relay.example', 'model': 'relay-model', 'api_key': 'secret'
        })

        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'https://relay.example/chat/completions')
        self.assertEqual(request.get_header('User-agent'), 'OpenAI/Python')

    @patch('rdl.agent.urllib.request.build_opener')
    def test_responses_connection_uses_responses_path_and_payload(self, build_opener):
        response = MagicMock()
        response.read.return_value = json.dumps({'output': [{'content': [
            {'type': 'output_text', 'text': 'OK'}]}]}).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        build_opener.return_value = opener

        result = agent.test_model_connection({
            'api_format': 'responses', 'endpoint': 'https://relay.example/v1',
            'model': 'gpt-5.6-sol', 'api_key': 'secret'
        })

        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'https://relay.example/v1/responses')
        self.assertEqual(request.get_header('User-agent'), 'OpenAI/Python')
        payload = json.loads(request.data)
        self.assertEqual(payload['input'], 'Reply with exactly: OK')
        self.assertEqual(payload['max_output_tokens'], 16)
        self.assertEqual(payload['reasoning'], {'effort': 'high'})
        self.assertFalse(payload['store'])
        self.assertTrue(result['ok'])

    @patch('rdl.agent.urllib.request.build_opener')
    def test_responses_root_endpoint_does_not_insert_v1(self, build_opener):
        response = MagicMock()
        response.read.return_value = json.dumps({'output_text': 'OK'}).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = response
        build_opener.return_value = opener

        agent.test_model_connection({
            'api_format': 'responses', 'endpoint': 'https://ai.tkapi.site/',
            'model': 'gpt-5.6-sol', 'api_key': 'secret', 'reasoning_effort': 'high'
        })

        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, 'https://ai.tkapi.site/responses')

    @patch('rdl.agent.urllib.request.build_opener')
    def test_connection_error_reports_cloudflare_ray_without_leaking_key(self, build_opener):
        headers = {'CF-Ray': 'ray-id-123', 'Server': 'cloudflare'}
        error = urllib.error.HTTPError('https://relay.example/v1/responses', 403,
                                       'Forbidden', headers, None)
        error.read = lambda size=-1: b'{"error":"error code: 1010"}'
        opener = MagicMock()
        opener.open.side_effect = error
        build_opener.return_value = opener

        with self.assertRaises(agent.ModelConnectionError) as caught:
            agent.test_model_connection({
                'api_format': 'responses', 'endpoint': 'https://relay.example/v1',
                'model': 'gpt-5.6-sol', 'api_key': 'do-not-log-this'
            })

        self.assertEqual(caught.exception.diagnostic['cf_ray'], 'ray-id-123')
        self.assertNotIn('do-not-log-this', json.dumps(caught.exception.diagnostic))
        self.assertIn('尚未到达模型 API', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
