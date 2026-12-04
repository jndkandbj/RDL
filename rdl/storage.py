"""SQLite metadata index for local projects, routing jobs, and file artifacts."""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


ARTIFACT_NAMES = ('report.md', 'professional_report.html', 'professional_report.pdf',
                  'layout.svg', 'paths.csv', 'drc.json', 'result.json', 'layout.gds')


class SQLiteStore:
    """Small per-operation SQLite repository; large result data stays in files."""

    def __init__(self, database):
        self.database = Path(database)

    def _connect(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        connection.execute('PRAGMA busy_timeout = 10000')
        return connection

    @contextmanager
    def _session(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self):
        with self._session() as connection:
            connection.execute('PRAGMA journal_mode = WAL')
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(id),
                    status TEXT NOT NULL,
                    created REAL NOT NULL,
                    updated REAL NOT NULL,
                    finished REAL,
                    result_path TEXT,
                    metadata_json TEXT NOT NULL,
                    summary_json TEXT
                );
                CREATE INDEX IF NOT EXISTS jobs_project_created
                    ON jobs(project_id, created DESC);
                CREATE TABLE IF NOT EXISTS artifacts (
                    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    path TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    PRIMARY KEY(job_id, name)
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
            ''')
            connection.execute(
                'INSERT OR IGNORE INTO projects(id, name, created) VALUES (?, ?, ?)',
                ('local', '本地项目', time.time()))

    def get_setting(self, key, default=None):
        self.initialize()
        with self._session() as connection:
            row = connection.execute('SELECT value FROM settings WHERE key=?', (str(key),)).fetchone()
        return json.loads(row['value']) if row else default

    def set_setting(self, key, value):
        self.initialize()
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        with self._session() as connection:
            connection.execute('''
                INSERT INTO settings(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value
            ''', (str(key), encoded))

    def save_job(self, job, project_id='local'):
        self.initialize()
        data = {key: value for key, value in job.items()
                if key not in ('cancel', 'future', 'result')}
        result = job.get('result')
        result_path = None
        if result is not None:
            directory = Path(job.get('artifact_directory') or '')
            candidate = directory / 'result.json'
            if candidate.is_file():
                result_path = str(candidate.resolve())
        summary = None
        if result is not None:
            drc = result.get('drc', {})
            summary = {'stats': result.get('stats'), 'drc': drc.get('summary'),
                       'manufacturing_ready': drc.get('manufacturing_ready', False),
                       'manufacturing': result.get('manufacturing')}
        now = time.time()
        with self._session() as connection:
            connection.execute('''
                INSERT INTO projects(id, name, created) VALUES (?, ?, ?)
                ON CONFLICT(id) DO NOTHING
            ''', (project_id, '本地项目', now))
            connection.execute('''
                INSERT INTO jobs(id, project_id, status, created, updated, finished,
                                 result_path, metadata_json, summary_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status=excluded.status, updated=excluded.updated,
                    finished=excluded.finished, result_path=excluded.result_path,
                    metadata_json=excluded.metadata_json, summary_json=excluded.summary_json
            ''', (str(job['id']), project_id, str(job.get('status', 'queued')),
                  float(job.get('created', now)), now, job.get('finished'), result_path,
                  json.dumps(data, ensure_ascii=False, allow_nan=False),
                  json.dumps(summary, ensure_ascii=False, allow_nan=False) if summary is not None else None))
            if result_path:
                directory = Path(result_path).parent
                for name in ARTIFACT_NAMES:
                    path = directory / name
                    if path.is_file():
                        connection.execute('''
                            INSERT INTO artifacts(job_id, name, path, size) VALUES (?, ?, ?, ?)
                            ON CONFLICT(job_id, name) DO UPDATE SET path=excluded.path, size=excluded.size
                        ''', (str(job['id']), name, str(path.resolve()), path.stat().st_size))

    def _legacy_get_job_with_restart_recovery(self, job_id):
        self.initialize()
        with self._session() as connection:
            row = connection.execute('SELECT * FROM jobs WHERE id=?', (str(job_id),)).fetchone()
        if row is None:
            return None
        data = json.loads(row['metadata_json'])
        if row['status'] in ('queued', 'running'):
            data.update(status='error', error='服务重启时任务尚未结束；结果未完成，请重新提交。',
                        finished=time.time())
            self.save_job(data)
        result_path = row['result_path']
        if row['status'] == 'done' and result_path and Path(result_path).is_file():
            data['result'] = json.loads(Path(result_path).read_text(encoding='utf-8'))
        return data

    def list_jobs(self, project_id='local'):
        self.initialize()
        with self._session() as connection:
            rows = connection.execute('SELECT * FROM jobs WHERE project_id=? ORDER BY created',
                                      (project_id,)).fetchall()
        jobs = []
        for row in rows:
            data = json.loads(row['metadata_json'])
            result_path = row['result_path']
            if row['status'] == 'done' and result_path and Path(result_path).is_file():
                data['result'] = json.loads(Path(result_path).read_text(encoding='utf-8'))
            jobs.append(data)
        return jobs

    def recover_active_jobs(self, runtime):
        """Mark only this server type's abandoned jobs after its process starts."""
        self.initialize()
        with self._session() as connection:
            rows = connection.execute(
                "SELECT id, metadata_json FROM jobs WHERE status IN ('queued', 'running')").fetchall()
            for row in rows:
                data = json.loads(row['metadata_json'])
                if data.get('runtime') != runtime:
                    continue
                data.update(status='error', error='服务重启时任务尚未结束；结果未完成，请重新提交。',
                            finished=time.time())
                connection.execute('''
                    UPDATE jobs SET status='error', updated=?, finished=?, metadata_json=? WHERE id=?
                ''', (time.time(), data['finished'], json.dumps(data, ensure_ascii=False), row['id']))

    def get_persisted_job(self, job_id):
        """Read a job without interpreting active states owned by another process."""
        self.initialize()
        with self._session() as connection:
            row = connection.execute('SELECT * FROM jobs WHERE id=?', (str(job_id),)).fetchone()
        if row is None:
            return None
        data = json.loads(row['metadata_json'])
        if row['status'] == 'done' and row['result_path'] and Path(row['result_path']).is_file():
            data['result'] = json.loads(Path(row['result_path']).read_text(encoding='utf-8'))
        return data

    def get_job(self, job_id):
        return self.get_persisted_job(job_id)

    def list_artifacts(self, job_id):
        self.initialize()
        with self._session() as connection:
            rows = connection.execute('SELECT name, path, size FROM artifacts WHERE job_id=?',
                                      (str(job_id),)).fetchall()
        return [dict(row) for row in rows]

    def has_active_job(self):
        self.initialize()
        with self._session() as connection:
            return connection.execute(
                "SELECT 1 FROM jobs WHERE status IN ('queued', 'running') LIMIT 1").fetchone() is not None
