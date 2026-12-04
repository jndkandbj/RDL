import json
import io
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import app
from rdl.router import Cancelled
from rdl.tables import guess


def routing_payload(blocked=False):
    bumps = [['B1', '测试网', 0, 0, 20, 20]]
    pads = [['P1', '测试网', 200, 0, 20, 20]]
    if blocked:
        bumps.append(['B2', '阻挡网', 0, 0, 40, 40])
        pads.append(['P2', '阻挡网', -200, 0, 20, 20])
    mapping = guess(['ID', 'Net', 'X', 'Y', 'Width', 'Height'])
    return {'bump': {'rows': bumps, 'mapping': mapping},
            'pad': {'rows': pads, 'mapping': mapping}}


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.log_dir = Path(self.temp.name)/'logs'
        self.log_patch = patch.object(app, 'LOG_DIR', self.log_dir)
        self.log_patch.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.log_patch.stop()
        self.temp.cleanup()

    def request(self, path, payload=None):
        req = urllib.request.Request(
            self.base+path, data=json.dumps(payload).encode() if payload is not None else None,
            headers={'Content-Type': 'application/json'})
        try:
            response = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as exc:
            response = exc
        with response:
            return response.status, json.loads(response.read())

    def route(self, blocked=False):
        code, created = self.request('/api/route', routing_payload(blocked))
        self.assertEqual(code, 202, created)
        deadline = time.monotonic()+10
        while time.monotonic() < deadline:
            _, job = self.request('/api/jobs/'+created['id'])
            if job['status'] not in ('queued', 'running'):
                break
            time.sleep(.01)
        else:
            self.fail('Routing did not finish')
        # Observing a terminal status must guarantee that the summary is on disk.
        path = Path(job['log_path'])
        records = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        self.assertEqual(records[0]['event'], 'created')
        self.assertEqual(records[-1]['event'], 'finished')
        self.assertEqual(records[-1]['status'], job['status'])
        return job, records

    def test_success_and_restart_preserve_durable_utf8_log(self):
        app.initialize_logging()
        _, health = self.request('/api/health')
        self.assertTrue(health['diagnostic_logging'])
        self.assertEqual(health['log_directory'], str(self.log_dir))
        job, records = self.route()
        self.assertEqual(job['status'], 'done')
        self.assertIsNone(job['log_error'])
        self.assertEqual(records[-1]['stats']['routed'], 1)
        results = [r['diagnostic'] for r in records if (r.get('diagnostic') or {}).get('kind') == 'route_result']
        self.assertEqual(results[0]['net'], '测试网')
        self.assertEqual(results[0]['status'], 'routed')
        path = Path(job['log_path'])
        before = path.read_bytes()
        app.initialize_logging()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len((self.log_dir/'rdl-server.jsonl').read_text().splitlines()), 2)

    def test_failed_branches_include_endpoints_and_reasons(self):
        job, records = self.route(blocked=True)
        self.assertEqual(job['status'], 'done')
        self.assertEqual(records[-1]['stats']['failed'], 2)
        failures = records[-1]['failed_routes']
        self.assertEqual(len(failures), 2)
        for route in failures:
            self.assertIn('端点无合法出线通道', route['reason'])
            self.assertTrue(route['bump'])
            self.assertTrue(route['pad'])
            self.assertEqual(len(route['source']), 2)
            self.assertEqual(len(route['target']), 2)
        self.assertTrue(any('最终未布通' in (r.get('message') or '') for r in records))

    def test_cannot_create_log_rejects_job_with_clear_error(self):
        with patch.object(app, 'persist_job_event', side_effect=PermissionError('read-only')):
            code, result = self.request('/api/route', routing_payload())
        self.assertEqual(code, 500)
        self.assertIn('无法创建本地日志', result['error'])

    def test_midrun_write_failure_remains_visible_after_recovery(self):
        original = app.persist_job_event

        def fail_one_result(job_id, event, **details):
            if (details.get('diagnostic') or {}).get('kind') == 'route_result':
                raise OSError('disk full')
            return original(job_id, event, **details)

        with patch.object(app, 'persist_job_event', side_effect=fail_one_result):
            job, records = self.route()
        self.assertEqual(job['status'], 'done')
        self.assertIn('disk full', job['log_error'])
        self.assertEqual(job['log_write_failures'], 1)
        self.assertEqual(records[-1]['stats']['routed'], 1)

    def test_cancel_and_exception_are_persisted(self):
        for exc, status in [(Cancelled('用户取消'), 'cancelled'), (RuntimeError('诊断异常'), 'error')]:
            with self.subTest(status=status), patch.object(app.Router, 'run', side_effect=exc):
                job, records = self.route()
                self.assertEqual(job['status'], status)
                self.assertEqual(records[-1]['error'], str(exc))
                if status == 'error':
                    self.assertIn('RuntimeError', records[-1]['traceback'])

    def test_final_summary_write_failure_is_reported(self):
        original = app.persist_job_event

        def fail_summary(job_id, event, **details):
            if event == 'finished':
                raise OSError('summary write failed')
            return original(job_id, event, **details)

        with patch.object(app, 'persist_job_event', side_effect=fail_summary):
            code, created = self.request('/api/route', routing_payload())
            self.assertEqual(code, 202)
            deadline = time.monotonic()+10
            while time.monotonic() < deadline:
                _, job = self.request('/api/jobs/'+created['id'])
                if job['status'] == 'done':
                    break
                time.sleep(.01)
            else:
                self.fail('Routing did not finish')
        self.assertIn('summary write failed', job['log_error'])
        self.assertEqual(job['log_write_failures'], 1)
        records = [json.loads(line) for line in Path(job['log_path']).read_text(encoding='utf-8').splitlines()]
        self.assertFalse(any(record['event'] == 'finished' for record in records))

    def test_timeout_summary_classifies_unfinished_branches(self):
        with patch('rdl.native_router.TIME_LIMIT', 0):
            job, records = self.route()
        self.assertEqual(job['status'], 'done')
        self.assertTrue(records[-1]['stats']['timed_out'])
        self.assertEqual(sum(records[-1]['stats']['failure_reasons'].values()), 1)
        self.assertIn('时间上限', records[-1]['failed_routes'][0]['reason'])

    def test_startup_fails_if_log_directory_is_unwritable(self):
        with patch.object(app, 'persist_job_event', side_effect=PermissionError('read-only')):
            with self.assertRaises(PermissionError):
                app.initialize_logging()


    def test_web_route_publishes_html_then_background_pdf_and_complete_bundle(self):
        def fake_pdf(_html, pdf):
            Path(pdf).write_bytes(b'%PDF-fake test artifact')
            return Path(pdf)
        with patch('rdl.professional_report.render_pdf', side_effect=fake_pdf):
            code, created = self.request('/api/route', routing_payload())
            self.assertEqual(code, 202)
            job_id = created['id']
            deadline = time.monotonic()+10
            while time.monotonic() < deadline:
                _, job = self.request('/api/jobs/'+job_id)
                if job.get('result', {}).get('professional_report', {}).get('status') == 'ready':
                    break
                time.sleep(.02)
            self.assertEqual(job['result']['professional_report']['status'], 'ready')
            html_request = urllib.request.urlopen(self.base+'/api/jobs/'+job_id+'/professional_report.html', timeout=10)
            with html_request:
                self.assertEqual(html_request.status, 200)
                self.assertIn('frame-ancestors \'self\'', html_request.headers['Content-Security-Policy'])
                self.assertIn('RDL 布线专业评审报告', html_request.read().decode('utf-8'))
            pdf_request = urllib.request.urlopen(self.base+'/api/jobs/'+job_id+'/professional_report.pdf', timeout=10)
            with pdf_request:
                self.assertEqual(pdf_request.status, 200)
                self.assertTrue(pdf_request.read().startswith(b'%PDF-'))
            bundle_request = urllib.request.urlopen(self.base+'/api/jobs/'+job_id+'/bundle', timeout=10)
            with bundle_request, zipfile.ZipFile(io.BytesIO(bundle_request.read())) as archive:
                self.assertIn('professional_report.html', archive.namelist())
                self.assertIn('professional_report.pdf', archive.namelist())


if __name__ == '__main__':
    unittest.main()
