"""Audit-tool regression tests; no live downloads, Azure or image processing."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('seed_audit', Path(__file__).resolve().parents[1] / 'demo/pin-jpeg-content.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SeedAudit(unittest.TestCase):
    def test_pins_correct_entries_when_sha_is_last_field(self):
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / 'manifest.json'
            original = {'items': [dict(id='first', filename='first.jpg', sha256='a' * 64),
                                  dict(id='second', filename='second.jpg', sha256='b' * 64)]}
            manifest.write_text(json.dumps(original, indent=2))
            def audit(item, directory):
                return item['id'], ('c' if item['id'] == 'first' else 'd') * 64, None
            with patch('sys.argv', ['pin', '--manifest', str(manifest), '--cache', folder, '--write']), patch.object(module, 'audit', side_effect=audit):
                self.assertEqual(module.main(), 0)
            updated = json.loads(manifest.read_text())['items']
            self.assertEqual(updated[0]['jpeg_content_sha256'], 'c' * 64)
            self.assertEqual(updated[1]['jpeg_content_sha256'], 'd' * 64)
            self.assertEqual([i['sha256'] for i in updated], ['a' * 64, 'b' * 64])

    def test_unverified_source_never_updates_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / 'manifest.json'
            original = json.dumps({'items': [dict(id='first', filename='first.jpg', sha256='a' * 64)]})
            manifest.write_text(original)
            with patch('sys.argv', ['pin', '--manifest', str(manifest), '--cache', folder, '--write']), patch.object(module, 'audit', return_value=('first', None, 'Unknown source checksum')):
                self.assertEqual(module.main(), 1)
            self.assertEqual(manifest.read_text(), original)


if __name__ == '__main__':
    unittest.main()
