"""Local stdio MCP adapter for the shared RDL services.

Uploaded design data is passed as tool arguments. This server never accepts
arbitrary filesystem paths from the MCP client.
"""
import base64
import argparse
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import agent, artifacts, service
from .router import prepare
from .storage import SQLiteStore

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / 'logs'
_LOCK = threading.RLock()
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rdl-mcp')
_JOBS = {}
_ACTIVE_JOB = None
_ARTIFACTS = {'report.md', 'professional_report.html', 'professional_report.pdf',
              'layout.svg', 'paths.csv', 'drc.json', 'result.json', 'layout.gds'}


def _store():
    return SQLiteStore(LOG_DIR / 'rdl.sqlite3')


def _snapshot(job):
    data = {key: value for key, value in job.items()
            if key not in ('cancel', 'future', 'result')}
    if job.get('result') is not None:
        result = job['result']
        data['summary'] = {
            'stats': result.get('stats'),
            'drc': result.get('drc', {}).get('summary'),
            'manufacturing_ready': result.get('drc', {}).get('manufacturing_ready', False),
            'artifact_files': sorted(name for name in _ARTIFACTS
                                     if (Path(job['artifact_directory']) / name).is_file()),
        }
    return data


def _report(job_id, **updates):
    with _LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        message = updates.pop('log', None)
        if message:
            job['logs'].append(str(message))
            job['logs'] = job['logs'][-100:]
        job.update(updates)
        _store().save_job(job)


def _run_job(job_id, inputs, options, plan):
    global _ACTIVE_JOB
    with _LOCK:
        job = _JOBS[job_id]
        job['status'] = 'running'
        _store().save_job(job)
    try:
        result = service.route(inputs, options, plan, job['cancel'],
                               lambda **kw: _report(job_id, **kw))
        if job['cancel'].is_set():
            with _LOCK:
                job.update(status='cancelled', finished=time.time())
            return
        directory = LOG_DIR / f'rdl-{job_id}'
        service.save_result(directory, result)
        with _LOCK:
            job.update(status='done', result=result, finished=time.time(),
                       artifact_directory=str(directory))
            _store().save_job(job)
    except Exception as exc:
        with _LOCK:
            job.update(status='error', error=str(exc), finished=time.time())
            _store().save_job(job)
    finally:
        with _LOCK:
            if _ACTIVE_JOB == job_id:
                _ACTIVE_JOB = None


def start_route(payload):
    """Validate a design and enqueue a route; return immediately with a job ID."""
    global _ACTIVE_JOB
    if not isinstance(payload, dict):
        raise ValueError('payload must be a JSON object')
    inputs = prepare(payload)
    options = agent.options(payload.get('agent'))
    plan = agent.preflight(inputs, options, payload)
    if not plan['can_route']:
        raise ValueError('Preflight did not pass; confirm consistent units and rules first.')
    if not inputs[1]:
        raise ValueError('No matched networks are available to route.')
    _store().recover_active_jobs('mcp')
    for saved in _store().list_jobs():
        if saved['id'] not in _JOBS:
            saved['cancel'] = threading.Event()
            _JOBS[saved['id']] = saved
    with _LOCK:
        if _store().has_active_job():
            raise RuntimeError('Another routing job is already queued or running.')
        if _ACTIVE_JOB:
            active = _JOBS.get(_ACTIVE_JOB)
            if active and active['status'] in ('queued', 'running'):
                raise RuntimeError('Another routing job is already queued or running.')
        now = time.time()
        for key in list(_JOBS):
            if _JOBS[key].get('finished', now) + 3600 < now:
                del _JOBS[key]
        job_id = uuid.uuid4().hex
        _JOBS[job_id] = {'id': job_id, 'runtime': 'mcp', 'status': 'queued', 'created': now,
                         'logs': [], 'completed': 0, 'total': len(inputs[1]),
                         'current': '', 'attempts': 0, 'cancel': threading.Event(),
                         'agent_stage': 'queued', 'artifact_directory': None,
                         'error': None, 'result': None}
        _store().save_job(_JOBS[job_id])
        _ACTIVE_JOB = job_id
        _JOBS[job_id]['future'] = _POOL.submit(_run_job, job_id, inputs, options, plan)
        return {'id': job_id, 'status': 'queued', 'total': len(inputs[1]),
                'preflight': plan}


def get_job(job_id):
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if not job:
            job = _store().get_persisted_job(job_id)
            if job:
                job['cancel'] = threading.Event()
                _JOBS[str(job_id)] = job
        if not job:
            raise ValueError('Unknown or expired job ID.')
        return _snapshot(job)


def cancel_job(job_id):
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if not job:
            raise ValueError('Unknown or expired job ID.')
        if job['status'] in ('queued', 'running'):
            job['cancel'].set()
            return {'id': job['id'], 'cancel_requested': True}
        return {'id': job['id'], 'cancel_requested': False,
                'status': job['status']}


def get_result(job_id):
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if not job:
            raise ValueError('Unknown or expired job ID.')
        if job['status'] != 'done':
            raise ValueError(f"Job has no completed result (status: {job['status']}).")
        return job['result']


def get_artifact(job_id, filename):
    with _LOCK:
        job = _JOBS.get(str(job_id))
        if not job:
            raise ValueError('Unknown or expired job ID.')
        if job['status'] != 'done':
            raise ValueError('Artifacts are available after a job completes.')
        if filename not in _ARTIFACTS:
            raise ValueError(f'Unsupported artifact; choose one of {sorted(_ARTIFACTS)}.')
        path = Path(job['artifact_directory']) / filename
        if not path.is_file():
            raise ValueError('Requested artifact is not present (GDS may be blocked by DRC).')
        data = path.read_bytes()
        return {'filename': filename, 'mime_type': 'application/octet-stream' if filename.endswith('.gds') else 'text/plain; charset=utf-8',
                'content_base64': base64.b64encode(data).decode('ascii')}


def main(argv=None):
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise SystemExit('MCP support is optional. Install it with: python -m pip install -r requirements-mcp.txt') from exc

    parser = argparse.ArgumentParser(description='RDL MCP server')
    parser.add_argument('--transport', choices=('stdio', 'streamable-http'), default='stdio',
                        help='MCP transport (stdio for local clients; streamable-http for remote MCP clients)')
    parser.add_argument('--host', default='127.0.0.1',
                        help='HTTP bind address; use 0.0.0.0 only on a trusted network')
    parser.add_argument('--port', type=int, default=8767, help='HTTP bind port')
    parser.add_argument('--path', default='/mcp', help='Streamable HTTP MCP endpoint path')
    args = parser.parse_args(argv)

    _store().recover_active_jobs('mcp')
    mcp = FastMCP('RDL Router', host=args.host, port=args.port,
                  streamable_http_path=args.path)

    @mcp.tool()
    def rdl_import_table(name: str, content_base64: str) -> dict:
        """Import a CSV/TSV/XLSX attachment supplied as Base64; no local path access."""
        return service.import_table(name, content_base64)

    @mcp.tool()
    def rdl_analyze(payload: dict) -> dict:
        """Validate mapped Bump/Pad tables and process rules before routing."""
        return service.analyze(payload)

    @mcp.tool()
    def rdl_start_route(payload: dict) -> dict:
        """Start asynchronous routing. Poll rdl_get_job for progress and status."""
        return start_route(payload)

    @mcp.tool()
    def rdl_get_job(job_id: str) -> dict:
        """Get progress, status, diagnostics, and a completed-job summary."""
        return get_job(job_id)

    @mcp.tool()
    def rdl_cancel_job(job_id: str) -> dict:
        """Request cancellation of a queued or running route."""
        return cancel_job(job_id)

    @mcp.tool()
    def rdl_get_result(job_id: str) -> dict:
        """Get full structured route and DRC result after completion."""
        return get_result(job_id)

    @mcp.tool()
    def rdl_get_artifact(job_id: str, filename: str) -> dict:
        """Get an allowlisted report/CSV/SVG/DRC/JSON/GDS artifact as Base64."""
        return get_artifact(job_id, filename)

    mcp.run(transport=args.transport)


if __name__ == '__main__':
    main()
