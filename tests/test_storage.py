import json
import tempfile
import time
import unittest
from pathlib import Path

from rdl.storage import SQLiteStore


class SQLiteStoreTests(unittest.TestCase):
    def test_settings_survive_store_recreation(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp)/'rdl.sqlite3'
            config = {'provider': 'openai-compatible', 'endpoint': 'https://relay.example/v1',
                      'full_url': False, 'model': 'example-model', 'api_key': 'test-secret'}
            SQLiteStore(database).set_setting('llm_config', config)
            restored = SQLiteStore(database).get_setting('llm_config')
            self.assertEqual(restored, config)

    def test_job_metadata_and_artifacts_survive_store_recreation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            artifact_dir = root/'rdl-job-1'
            artifact_dir.mkdir()
            result = {'stats': {'routed': 1}, 'drc': {'summary': {'errors': 0}}}
            (artifact_dir/'result.json').write_text(json.dumps(result), encoding='utf-8')
            (artifact_dir/'report.md').write_text('report', encoding='utf-8')
            store = SQLiteStore(root/'rdl.sqlite3')
            store.save_job({'id': 'job-1', 'status': 'done', 'created': time.time(),
                            'finished': time.time(), 'artifact_directory': str(artifact_dir),
                            'result': result, 'logs': ['complete']})

            restored = SQLiteStore(root/'rdl.sqlite3').get_job('job-1')
            self.assertEqual(restored['status'], 'done')
            self.assertEqual(restored['result'], result)
            self.assertEqual(restored['logs'], ['complete'])
            self.assertEqual({item['name'] for item in store.list_artifacts('job-1')},
                             {'result.json', 'report.md'})

    def test_interrupted_job_is_marked_after_restart(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp)/'rdl.sqlite3'
            store = SQLiteStore(database)
            store.save_job({'id': 'job-2', 'runtime': 'web', 'status': 'running',
                                            'created': time.time(), 'logs': []})
            store.recover_active_jobs('web')
            restored = store.get_persisted_job('job-2')
            self.assertEqual(restored['status'], 'error')
            self.assertIn('服务重启', restored['error'])

    def test_recovery_does_not_interrupt_other_server_type(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp)/'rdl.sqlite3'
            store = SQLiteStore(database)
            store.save_job({'id': 'mcp-job', 'runtime': 'mcp', 'status': 'running',
                            'created': time.time()})
            store.recover_active_jobs('web')
            self.assertEqual(store.get_persisted_job('mcp-job')['status'], 'running')


if __name__ == '__main__':
    unittest.main()
