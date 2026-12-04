import base64
import json
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from app import Handler, LocalHTTPServer, ROOT
from rdl.tables import guess


class ServerBindingTests(unittest.TestCase):
    def test_cannot_share_port_with_legacy_reuse_address_server(self):
        # Reproduce the old service's Windows socket options exactly.
        with socket.socket() as legacy:
            legacy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            legacy.bind(('127.0.0.1', 0))
            legacy.listen()
            with self.assertRaises(OSError):
                LocalHTTPServer(legacy.getsockname(), Handler)
            result = subprocess.run(
                [sys.executable, str(ROOT/'app.py'), '--port', str(legacy.getsockname()[1])],
                capture_output=True, text=True, timeout=15)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Cannot listen', result.stderr)
            self.assertNotIn('RDL Workbench', result.stdout)

    def test_new_server_rejects_legacy_listener(self):
        server = LocalHTTPServer(('127.0.0.1', 0), Handler)
        try:
            with socket.socket() as legacy:
                legacy.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                with self.assertRaises(OSError):
                    legacy.bind(server.server_address)
                    legacy.listen()
        finally:
            server.server_close()


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def request(self, path, data=None, origin=None):
        headers = {'Content-Type': 'application/json'}
        if origin:
            headers['Origin'] = origin
        request = urllib.request.Request(self.base+path, data=json.dumps(data).encode() if data is not None else None, headers=headers)
        try:
            response = urllib.request.urlopen(request, timeout=15)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            content = response.read()
            return response.status, json.loads(content) if 'application/json' in response.headers['Content-Type'] else content

    def test_import_route_and_job_result(self):
        payload = {}
        for kind, coords in [('bump', (3.5, 2.25)), ('pad', (203.75, 108.5))]:
            csv = f'ID,Net,X,Y\n{kind}1,N1,{coords[0]},{coords[1]}\n'
            status, imported = self.request('/api/import', {'name': kind+'.csv', 'data': base64.b64encode(csv.encode()).decode()})
            self.assertEqual(status, 200)
            sheet = imported['sheets'][0]
            self.assertEqual(sheet['header'], 0)
            payload[kind] = {'rows': sheet['rows'][1:], 'mapping': sheet['guesses']}
        status, analysis = self.request('/api/analyze', payload)
        self.assertEqual(status, 200)
        self.assertEqual(analysis['net_count'], 1)
        self.assertEqual(analysis['branch_count'], 1)
        status, job = self.request('/api/route', payload)
        self.assertEqual(status, 202)
        deadline = time.monotonic()+10
        while time.monotonic() < deadline:
            status, result = self.request('/api/jobs/'+job['id'])
            if result['status'] in ('done', 'error', 'cancelled'):
                break
            time.sleep(.02)
        self.assertEqual(result['status'], 'done', result)
        route = result['result']['routes'][0]
        self.assertEqual(route['status'], 'routed')
        self.assertEqual(route['points'][0], [3.5, 2.25])
        self.assertEqual(route['points'][-1], [203.75, 108.5])
        self.assertNotIn('cancel', result)

    def test_static_and_bad_requests(self):
        for path in ['/', '/app.js', '/style.css']:
            status, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertGreater(len(body), 100)
        self.assertEqual(self.request('/api/health')[1]['ok'], True)
        self.assertEqual(self.request('/../app.py')[0], 404)
        self.assertEqual(self.request('/api/jobs/missing')[0], 404)
        self.assertEqual(self.request('/api/import', {'name': 'bad.xls', 'data': 'YQ=='})[0], 400)
        self.assertEqual(self.request('/api/route', {})[0], 400)
        self.assertEqual(self.request('/api/route', {}, 'https://example.org')[0], 403)


if __name__ == '__main__':
    unittest.main()
