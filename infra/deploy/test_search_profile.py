"""Resolve Compose locally; never starts containers or contacts Azure."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('deployment_profile', Path(__file__).with_name('azure.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@unittest.skipUnless(shutil.which('docker'), 'Docker CLI is needed to resolve Compose config')
class SearchProfile(unittest.TestCase):
    def resolve(self, filename, overrides=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('ML_', 'AZURE_', 'GOOGLE_', 'HF_', 'ADMIN_'))}
        env.update(APP_DOMAIN='test.example.org', ACME_EMAIL='ops@example.org', ADMIN_EMAIL='admin@example.org',
                   DATABASE_PASSWORD='fixture-only', KEYCLOAK_DB_PASSWORD='fixture-only',
                   KEYCLOAK_ADMIN_PASSWORD='fixture-only', KEYCLOAK_PROVISIONER_SECRET='fixture-only',
                   AZURE_STORAGE_ACCOUNT='fixtureaccount')
        env.update(overrides or {})
        return json.loads(subprocess.check_output(
            ['docker', 'compose', '--env-file', os.devnull, '-f', str(ROOT / filename), 'config', '--format', 'json'],
            env=env, text=True))['services']

    def test_cloud_and_local_use_same_search_pipeline(self):
        local = self.resolve('compose.yaml')
        cloud = self.resolve('compose.deploy.yaml')
        for service in ['ml-api', 'ml-worker']:
            for key in ['ML_EMBEDDING_MODEL', 'ML_VERIFY_CAPTIONS', 'ML_VERIFICATION_TIMEOUT_SECONDS',
                        'ML_SEARCH_MIN_SIMILARITY', 'ML_CAPTION_MODEL']:
                self.assertEqual(local[service]['environment'][key], cloud[service]['environment'][key], key)
            self.assertEqual(cloud[service]['environment']['ML_EMBEDDING_MODEL'], 'embeddinggemma2')
            self.assertEqual(cloud[service]['depends_on']['gemma-embed']['condition'], 'service_healthy')
            self.assertNotIn('ML_AZURE_EMULATOR_ENDPOINT', cloud[service]['environment'])
        self.assertEqual(local['backend']['environment']['ML_REQUEST_TIMEOUT'], cloud['backend']['environment']['ML_REQUEST_TIMEOUT'])
        self.assertEqual(cloud['gemma-embed']['command'], local['gemma-embed']['command'])
        self.assertNotIn('ports', cloud['gemma-embed'])
        self.assertIn('AZURE_STORAGE_ACCOUNT', cloud['backend']['environment'])
        self.assertNotIn('AZURE_EMULATOR_ENDPOINT', cloud['backend']['environment'])

    def test_score_override_is_shared_by_backend_and_verifier(self):
        cloud = self.resolve('compose.deploy.yaml', {'ML_SEARCH_MIN_SIMILARITY': '0.73', 'ML_REQUEST_TIMEOUT': '50s'})
        for service in ['backend', 'ml-api', 'ml-worker']:
            self.assertEqual(cloud[service]['environment']['ML_SEARCH_MIN_SIMILARITY'], '0.73')
        self.assertEqual(cloud['backend']['environment']['ML_REQUEST_TIMEOUT'], '50s')


class MigrationDispatch(unittest.TestCase):
    def test_runtime_updates_apply_current_model_threshold_and_deadline(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / 'deploy.env'
            env.write_text('DATABASE_PASSWORD=preserved\nML_SEARCH_MIN_SIMILARITY=0.25\nML_REQUEST_TIMEOUT=1500ms\n')
            def remote(state, command, **kwargs):
                script = kwargs['input'].replace('/opt/mediamesh/shared/runtime/deploy.env', str(env))
                exec(compile(script, '<settings>', 'exec'), {})
            settings = dict(admin_email='a@example.com', certificate_email='a@example.com',
                            search_min_similarity='0.67', request_timeout='40s')
            credentials = dict(GOOGLE_CLIENT_ID='id', GOOGLE_CLIENT_SECRET='secret', ML_OPENROUTER_API_KEY='key')
            with patch.object(module, 'ssh', side_effect=remote):
                module.sync_runtime(settings, credentials)
            actual = module.read_env(env)
            self.assertEqual(actual['ML_SEARCH_MIN_SIMILARITY'], '0.67')
            self.assertEqual(actual['ML_REQUEST_TIMEOUT'], '40s')
            self.assertEqual(actual['DATABASE_PASSWORD'], 'preserved')

    def test_reindex_backfills_vectors_then_captions_without_resetting(self):
        with patch('sys.argv', ['azure.py', 'reindex']), patch.object(module, 'load_config', return_value={'subscription': 'sub'}), patch.object(module, 'az', return_value={'id': 'sub'}), patch.object(module, 'state', return_value={}), patch.object(module, 'refresh_connection', return_value=True), patch.object(module, 'ssh') as ssh:
            module.main()
        command = ssh.call_args.args[1]
        self.assertIn('mediamesh_ml.reindex &&', command)
        self.assertIn('mediamesh_ml.captions backfill', command)
        self.assertNotIn('clean', command)
        self.assertNotIn('volume rm', command)


if __name__ == '__main__':
    unittest.main()
