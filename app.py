"""Local RDL routing workbench. Run: python app.py"""
import argparse
import copy
import json
import mimetypes
import os
import re
import socket
import threading
import time
import traceback
import uuid
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from rdl.router import Cancelled, prepare
from rdl.native_router import Router, ENGINE, UPSTREAM
from rdl import agent, artifacts
from rdl import service
from rdl.storage import SQLiteStore

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT/'logs'
VERSION = '3.2'
JOBS = {}
LOCK = threading.Lock()
POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rdl')
REPORT_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rdl-report')
MAX_BODY = 24*1024*1024


class LocalHTTPServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR permits another listener on an occupied port.
    # Requests can then keep reaching an older workbench process.
    allow_reuse_address = False
    allow_reuse_port = False

    def server_bind(self):
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def persist_job_event(job_id, event, **details):
    """Append one durable, machine-readable event to this routing job's log."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    record = {'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
              'job_id': job_id, 'event': event, **details}
    path = LOG_DIR/f'rdl-{job_id}.jsonl'
    with path.open('a', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False)+'\n')
        stream.flush()
        os.fsync(stream.fileno())


def persist_model_test_event(**details):
    """Persist model connection diagnostics without ever recording credentials."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    record = {'time': datetime.now(timezone.utc).isoformat(timespec='milliseconds'),
              'event': 'model_connection_test', **details}
    path = LOG_DIR/'model-connection.jsonl'
    with path.open('a', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False)+'\n')
        stream.flush()
        os.fsync(stream.fileno())


def initialize_logging():
    # Check the actual destination before accepting any routing requests.
    store = SQLiteStore(LOG_DIR/'rdl.sqlite3')
    store.initialize()
    agent.set_model_config(store.get_setting('llm_config'))
    store.recover_active_jobs('web')
    with LOCK:
        for job in store.list_jobs():
            if job['id'] not in JOBS:
                job['cancel'] = threading.Event()
                JOBS[job['id']] = job
    persist_job_event('server', 'startup', version=VERSION, root=str(ROOT),
                      log_directory=str(LOG_DIR))
    with LOCK:
        pending_reports = [job['id'] for job in JOBS.values()
                           if job.get('result', {}).get('professional_report', {}).get('status') == 'pending_pdf']
    for job_id in pending_reports:
        REPORT_POOL.submit(render_job_report_pdf, job_id, LOG_DIR/f'rdl-{job_id}')


def save_job_event(job_id, event, **details):
    """Called with LOCK held; surface write failures in the job API and UI."""
    job = JOBS[job_id]
    try:
        persist_job_event(job_id, event, **details)
    except (OSError, ValueError, TypeError) as exc:
        error = f'日志保存曾失败，部分事件可能缺失：{job["log_path"]}：{exc}'
        job['log_error'] = error
        job['log_write_failures'] += 1
        print(error, flush=True)


def demo():
    headers = ['ID', 'Net', 'X', 'Y', 'Width', 'Height']
    bump, pad = [], []
    # Ordered escape from an inner array to an outer perimeter, with one off-grid row.
    for i in range(5):
        for side in range(4):
            offset = (i-2)*55
            n = f'IO_{side*5+i+1:02d}'
            if side == 0:
                b, p = (offset, 145), (offset*1.65, 350)
            elif side == 1:
                b, p = (145, offset), (350, offset*1.65)
            elif side == 2:
                b, p = (offset, -145), (offset*1.65, -350)
            else:
                b, p = (-145, offset), (-350, offset*1.65)
            bump.append([f'B{side*5+i+1:02d}', n, *b, 20, 20])
            pad.append([f'P{side*5+i+1:02d}', n, *p, 30, 30])
    return {'bump': {'name': 'demo_bump.csv', 'sheets': [{'name': 'Bump', 'rows': [headers]+bump}], 'warnings': []},
            'pad': {'name': 'demo_pad.csv', 'sheets': [{'name': 'Pad', 'rows': [headers]+pad}], 'warnings': []}}


def work(job_id, inputs, agent_options=None, plan=None):
    def report(**kw):
        message = kw.pop('log', None)
        diagnostic = kw.pop('diagnostic', None)
        with LOCK:
            job = JOBS[job_id]
            if message is not None:
                job['logs'].append(message)
            job.update(kw)
            snapshot = {key: job[key] for key in ('current', 'completed', 'total', 'attempts')}
            snapshot.update({k: kw[k] for k in ('agent_stage', 'agent_pass', 'agent_history') if k in kw})
            save_job_event(job_id, 'update', message=message, diagnostic=diagnostic, **snapshot)
            try:
                SQLiteStore(LOG_DIR/'rdl.sqlite3').save_job(job)
            except (OSError, ValueError, TypeError) as exc:
                job['database_error'] = f'任务数据库更新失败：{exc}'
    with LOCK:
        job = JOBS[job_id]
        event = job['cancel']
        job['status'] = 'running'
        save_job_event(job_id, 'status', status='running')
    try:
        result = service.route(inputs, agent_options, plan, event, report, Router)
        artifact_error = None
        if not event.is_set():
            try:
                service.save_result(LOG_DIR/f'rdl-{job_id}', result, render_report_pdf=False)
            except (OSError, ValueError, TypeError) as exc:
                artifact_error = f'结果文件保存失败，网页仍保留结果：{exc}'
        with LOCK:
            if event.is_set():
                terminal = {'status': 'cancelled', 'error': '布线任务已取消。'}
            else:
                terminal = {
                    'status': 'done',
                    'stats': result['stats'],
                    'agent': result.get('agent'), 'artifact_error': artifact_error,
                    'failed_routes': [
                        {'net': route['net'], 'bump': route['bump'], 'pad': route['pad'],
                         'source': route['source'], 'target': route['target'], 'width': route['width'],
                         'attempts': route['attempts'], 'reason': route['reason']}
                        for route in result['routes'] if route['status'] == 'failed'
                    ],
                }
            # Persist the final summary before polling clients can see "done".
            save_job_event(job_id, 'finished', **terminal)
            if terminal['status'] == 'done':
                job.update(status='done', result=result, completed=result['stats']['routed'], agent_stage='done',
                           artifact_error=artifact_error, artifact_directory=str(LOG_DIR/f'rdl-{job_id}'),
                           bundle_url=None if artifact_error else f'/api/jobs/{job_id}/bundle',
                           professional_report=result.get('professional_report'),
                           professional_report_url=f'/api/jobs/{job_id}/professional_report.html',
                           professional_report_pdf_url=f'/api/jobs/{job_id}/professional_report.pdf')
            else:
                job.update(terminal)
            try:
                SQLiteStore(LOG_DIR/'rdl.sqlite3').save_job(job)
            except (OSError, ValueError, TypeError) as exc:
                job['database_error'] = f'任务数据库更新失败：{exc}'
        if terminal['status'] == 'done' and result.get('professional_report', {}).get('status') == 'pending_pdf':
            REPORT_POOL.submit(render_job_report_pdf, job_id, LOG_DIR/f'rdl-{job_id}')
    except Cancelled as exc:
        with LOCK:
            save_job_event(job_id, 'finished', status='cancelled', error=str(exc))
            job.update(status='cancelled', error=str(exc))
            SQLiteStore(LOG_DIR/'rdl.sqlite3').save_job(job)
    except Exception as exc:
        with LOCK:
            save_job_event(job_id, 'finished', status='error', error=str(exc),
                           traceback=traceback.format_exc())
            job.update(status='error', error=f'布线失败：{exc}')
    finally:
        with LOCK:
            job['finished'] = time.time()


def render_job_report_pdf(job_id, directory):
    """Render the PDF off the single-threaded routing queue, then publish status."""
    with LOCK:
        job = JOBS.get(job_id)
        if not job or not job.get('result'):
            return
        result = copy.deepcopy(job['result'])
    try:
        info = artifacts.finalize_report_pdf(directory, result)
    except Exception as exc:
        info = {'status': 'html_only', 'html': 'professional_report.html',
                'pdf': None, 'error': str(exc)}
        result['professional_report'] = info
    with LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        job['professional_report'] = info
        if job.get('result') is not None:
            job['result']['professional_report'] = info
        try:
            SQLiteStore(directory.parent/'rdl.sqlite3').save_job(job)
        except (OSError, ValueError, TypeError) as exc:
            job['database_error'] = f'任务数据库更新失败：{exc}'


class Handler(BaseHTTPRequestHandler):
    server_version = f'RDLWorkbench/{VERSION}'

    def log_message(self, fmt, *args):
        if '/api/jobs/' not in args[0]:
            super().log_message(fmt, *args)

    def send(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_bytes(code, data, 'application/json; charset=utf-8')

    def send_bytes(self, code, data, mime, filename=None):
        self.send_response(code)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; script-src 'self'; connect-src 'self'; frame-ancestors 'self'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/api/llm-config':
            status = agent.model_status()
            return self.send(200, {k: status[k] for k in ('configured', 'provider', 'endpoint', 'full_url', 'api_format', 'reasoning_effort', 'model', 'has_api_key')})
        if path == '/api/health':
            return self.send(200, {'ok': True, 'version': VERSION,
                                   'engine': 'OpenROAD RDLRouter standalone', 'upstream': UPSTREAM,
                                   'engine_available': ENGINE.is_file(),
                                   'agent_available': True, 'ai': agent.model_status(),
                                   'diagnostic_logging': True, 'log_directory': str(LOG_DIR),
                                   'database': str(LOG_DIR/'rdl.sqlite3')})
        if path == '/api/demo':
            return self.send(200, demo())
        download = re.fullmatch(r'/api/jobs/([a-f0-9]{32})/bundle', path)
        if download:
            ident = download.group(1)
            with LOCK:
                job = JOBS.get(ident)
                running = job and job['status'] in ('queued', 'running')
                report_pending = job and (job.get('result') or {}).get('professional_report', {}).get('status') == 'pending_pdf'
            if report_pending:
                return self.send(409, {'error': '专业报告 PDF 正在后台生成，请稍后下载完整结果包。'})
            if running:
                return self.send(409, {'error': '请等待任务结束后下载。'})
            try:
                data = artifacts.bundle(LOG_DIR/f'rdl-{ident}', LOG_DIR/f'rdl-{ident}.jsonl')
                return self.send_bytes(200, data, 'application/zip', f'rdl-{ident}.zip')
            except OSError:
                return self.send(404, {'error': '结果包尚未保存或文件不可读。'})
        professional = re.fullmatch(r'/api/jobs/([a-f0-9]{32})/(professional_report\.html|professional_report\.pdf)', path)
        if professional:
            ident, filename = professional.groups()
            target = LOG_DIR/f'rdl-{ident}'/filename
            if not target.is_file():
                return self.send(404, {'error': '专业评审报告尚未生成或文件不可读。'})
            mime = 'text/html; charset=utf-8' if filename.endswith('.html') else 'application/pdf'
            return self.send_bytes(200, target.read_bytes(), mime,
                                   filename if filename.endswith('.pdf') else None)
        if path.startswith('/api/jobs/'):
            with LOCK:
                job = JOBS.get(path.split('/')[-1])
                data = {k: v for k, v in job.items() if k != 'cancel'} if job else None
                if data is None:
                    data = SQLiteStore(LOG_DIR/'rdl.sqlite3').get_persisted_job(path.split('/')[-1])
            return self.send(200 if data else 404, data or {'error': '任务不存在或已过期。'})
        files = {'/': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css',
                 '/workflow.css': 'workflow.css'}
        if path in files:
            file = ROOT/'web'/files[path]
            mime = mimetypes.guess_type(file.name)[0] or 'application/octet-stream'
            return self.send_bytes(200, file.read_bytes(), mime+'; charset=utf-8')
        return self.send(404, {'error': '页面不存在。'})

    def do_POST(self):
        try:
            # A local workbench: no third-party web origins or cross-site writes.
            origin = self.headers.get('Origin')
            if origin and urlsplit(origin).netloc != self.headers.get('Host'):
                return self.send(403, {'error': '不接受跨站请求。'})
            if 'application/json' not in self.headers.get('Content-Type', ''):
                raise ValueError('请求必须是 JSON。')
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= MAX_BODY:
                return self.send(413, {'error': '请求过大或为空，单文件上限 8 MB。'})
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError('请求格式错误。')
            path = urlsplit(self.path).path
            if path == '/api/llm-config':
                previous = agent.model_config()
                config = agent.validate_model_config(payload, previous)
                SQLiteStore(LOG_DIR/'rdl.sqlite3').set_setting('llm_config', config)
                agent.set_model_config(config)
                status = agent.model_status()
                return self.send(200, {k: status[k] for k in ('configured', 'provider', 'endpoint', 'full_url', 'api_format', 'reasoning_effort', 'model', 'has_api_key')})
            if path == '/api/llm-test':
                previous = agent.model_config()
                try:
                    result = agent.test_model_connection(payload, previous)
                    persist_model_test_event(**result['diagnostic'])
                    return self.send(200, result)
                except agent.ModelConnectionError as exc:
                    try:
                        persist_model_test_event(**exc.diagnostic)
                    except OSError:
                        self.log_error('Could not persist model connection diagnostics')
                    return self.send(502, {'error': str(exc), 'diagnostic': exc.diagnostic})
            if path == '/api/import':
                name = str(payload.get('name', ''))
                table = service.import_table(name, payload.get('data', ''))
                return self.send(200, table)
            if path == '/api/agent/advice':
                if not agent.options(payload.get('agent'))['use_ai']:
                    raise ValueError('请先勾选允许发送摘要给模型。')
                plan = None
                try:
                    inputs = prepare(payload)
                    plan = agent.preflight(inputs, agent.options(payload.get('agent')), payload)
                except ValueError:
                    pass  # Column advice is useful even before all fields are mapped.
                return self.send(200, agent.model_advice(agent.advice_context(payload, plan)))
            if path == '/api/agent/rule-suggestions':
                if not agent.options(payload.get('agent'))['use_ai']:
                    raise ValueError('请先勾选允许使用 AI。')
                # prepare() validates the mapped coordinates/rules; only its aggregate summary
                # is sent to the remote model, never the spreadsheet rows.
                context = agent.rule_advice_context(payload)
                return self.send(200, agent.model_advice(context, rules_mode=True))
            if path == '/api/analyze':
                return self.send(200, service.analyze(payload))
            if path == '/api/route':
                inputs = prepare(payload)
                opts = agent.options(payload.get('agent'))
                plan = agent.preflight(inputs, opts, payload)
                if not plan['can_route']:
                    raise ValueError('单位检查未通过，请先统一两表与规则的数值单位。')
                if not inputs[1]:
                    raise ValueError('没有可布线的匹配网络，请先确认网络名称对应关系。')
                with LOCK:
                    now = time.time()
                    for key in list(JOBS):
                        if JOBS[key].get('finished', now)+3600 < now:
                            del JOBS[key]
                    if any(j['status'] in ('running', 'queued') for j in JOBS.values()) or \
                            SQLiteStore(LOG_DIR/'rdl.sqlite3').has_active_job():
                        return self.send(409, {'error': '已有布线任务运行，请等待完成或先取消。'})
                    while len(JOBS) >= 15:
                        del JOBS[next(iter(JOBS))]
                    ident = uuid.uuid4().hex
                    log_file = f'logs/rdl-{ident}.jsonl'
                    try:
                        persist_job_event(ident, 'created', status='queued', total=len(inputs[1]),
                                          version=VERSION, log_file=log_file, rules=inputs[2], agent_options=opts, preflight=plan)
                    except OSError as exc:
                        return self.send(500, {'error': f'无法创建本地日志 {LOG_DIR}：{exc}。请检查目录权限。'})
                    JOBS[ident] = {'id': ident, 'runtime': 'web', 'status': 'queued', 'created': now,
                                   'logs': [], 'completed': 0, 'total': len(inputs[1]),
                                   'current': '', 'attempts': 0, 'log_file': log_file,
                                   'agent_stage': 'queued', 'agent_pass': 0, 'agent_history': [],
                                   'log_path': str(LOG_DIR/f'rdl-{ident}.jsonl'), 'log_error': None,
                                   'log_write_failures': 0,
                                   'cancel': threading.Event()}
                    try:
                        SQLiteStore(LOG_DIR/'rdl.sqlite3').save_job(JOBS[ident])
                    except (OSError, ValueError, TypeError) as exc:
                        del JOBS[ident]
                        return self.send(500, {'error': f'无法保存任务数据库 {LOG_DIR / "rdl.sqlite3"}：{exc}'})
                POOL.submit(work, ident, inputs, opts, plan)
                return self.send(202, {'id': ident, 'version': VERSION, 'log_file': log_file,
                                       'log_path': str(LOG_DIR/f'rdl-{ident}.jsonl')})
            if path.startswith('/api/jobs/') and path.endswith('/cancel'):
                ident = path.split('/')[-2]
                with LOCK:
                    job = JOBS.get(ident)
                    if job:
                        job['cancel'].set()
                return self.send(200 if job else 404, {'ok': bool(job)})
            return self.send(404, {'error': '接口不存在。'})
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
            return self.send(400, {'error': str(exc) or '输入格式错误。'})
        except Exception as exc:
            self.log_error('Request failed: %r', exc)
            return self.send(500, {'error': '读取数据失败，请确认文件和参数有效。'})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Local RDL routing web workbench')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    try:
        server = LocalHTTPServer(('127.0.0.1', args.port), Handler)
    except OSError as exc:
        parser.exit(1, f'Cannot listen on 127.0.0.1:{args.port}: {exc}\n'
                    'Stop the existing service with Ctrl+C in its terminal, '
                    'or use another port: python app.py --port 8766\n')
    try:
        initialize_logging()
    except OSError:
        server.server_close()
        raise
    print(f'RDL Workbench {VERSION}: http://127.0.0.1:{args.port}', flush=True)
    print(f'Diagnostic logs: {LOG_DIR}', flush=True)
    print('Press Ctrl+C to stop. AI is opt-in; see README for model configuration.', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with LOCK:
            for job in JOBS.values():
                job['cancel'].set()
        server.server_close()
        POOL.shutdown(wait=True, cancel_futures=True)
        REPORT_POOL.shutdown(wait=True, cancel_futures=True)
