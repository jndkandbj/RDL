import base64
import sys
import time
import types
import unittest
from unittest.mock import patch

from rdl import mcp_server, service


class McpServiceTests(unittest.TestCase):
    def test_streamable_http_transport_configuration(self):
        calls = {}

        class FakeFastMCP:
            def __init__(self, name, **kwargs):
                calls['server'] = (name, kwargs)
                self.tools = []

            def tool(self):
                def register(function):
                    self.tools.append(function.__name__)
                    return function
                return register

            def run(self, *, transport):
                calls['transport'] = transport

        mcp_package = types.ModuleType('mcp')
        server_package = types.ModuleType('mcp.server')
        fastmcp_module = types.ModuleType('mcp.server.fastmcp')
        fastmcp_module.FastMCP = FakeFastMCP
        with patch.dict(sys.modules, {
            'mcp': mcp_package,
            'mcp.server': server_package,
            'mcp.server.fastmcp': fastmcp_module,
        }):
            mcp_server.main(['--transport', 'streamable-http', '--host', '0.0.0.0',
                             '--port', '9911', '--path', '/mcp/rdl'])

        self.assertEqual(calls['server'], ('RDL Router', {
            'host': '0.0.0.0', 'port': 9911, 'streamable_http_path': '/mcp/rdl'}))
        self.assertEqual(calls['transport'], 'streamable-http')

    def test_import_table_uses_shared_cleaner_and_rejects_invalid_base64(self):
        csv_data = base64.b64encode(b'ID,Net,X,Y\nb1,N1,1,2\n').decode('ascii')
        imported = service.import_table('bump.csv', csv_data)
        self.assertEqual(imported['name'], 'bump.csv')
        self.assertEqual(imported['sheets'][0]['rows'][1][1], 'N1')
        with self.assertRaises(ValueError):
            service.import_table('bump.csv', 'not base64')

    def test_mcp_async_route_lifecycle(self):
        payload = {
            'bump': {'rows': [['b1', 'N1', 3.5, 2.25]],
                     'mapping': {'id': 0, 'net': 1, 'x': 2, 'y': 3}},
            'pad': {'rows': [['p1', 'N1', 203.75, 108.5]],
                    'mapping': {'id': 0, 'net': 1, 'x': 2, 'y': 3}},
            'rules': {'width': 1, 'spacing': 1, 'pitch': 10, 'margin': 10},
        }
        with patch.object(service, 'save_result'):
            started = mcp_server.start_route(payload)
            self.assertEqual(started['status'], 'queued')
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                job = mcp_server.get_job(started['id'])
                if job['status'] in ('done', 'error', 'cancelled'):
                    break
                time.sleep(.02)
        self.assertEqual(job['status'], 'done', job)
        result = mcp_server.get_result(started['id'])
        self.assertEqual(result['routes'][0]['status'], 'routed')
        self.assertEqual(result['drc']['summary']['errors'], 0)

    def test_unknown_jobs_and_unallowlisted_artifacts_rejected(self):
        with self.assertRaises(ValueError):
            mcp_server.get_job('not-a-job')
        with self.assertRaises(ValueError):
            mcp_server.get_artifact('not-a-job', '..\\app.py')


if __name__ == '__main__':
    unittest.main()
