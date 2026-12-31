import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from relay import health, registry
from relay.adapters import dsh_sqlite


class HealthTests(unittest.TestCase):
    def test_checks_all_sources_without_reading_real_sources_or_claiming_vendor_resume(self):
        with patch.object(registry,'get',side_effect=AssertionError('must not inspect user data')):
            result=health.report()
        self.assertEqual(result['ok'], dsh_sqlite.supports_native_schema())
        self.assertCountEqual([row['agent'] for row in result['adapters']], registry._ADAPTERS.keys())
        for row in result['adapters']:
            if row['agent'] == 'dsh_sqlite' and not dsh_sqlite.supports_native_schema():
                self.assertEqual(row['status'], 'unavailable')
                self.assertIn('3.38', row['error'])
            else:
                self.assertEqual(row['status'],'passed')
            self.assertIsNone(row['client_version'])
            self.assertEqual(row['native_resume'],'not-tested')

    def test_old_sqlite_runtime_is_reported_before_trying_the_dsh_fixture(self):
        with patch.object(dsh_sqlite, 'supports_native_schema', return_value=False), \
                patch.object(health, '_dsh_sqlite_fixture', side_effect=AssertionError('unsupported runtime')):
            row = health.check('dsh_sqlite')
        self.assertEqual(row['status'], 'unavailable')
        self.assertEqual(row['read'], 'not-tested')
        self.assertEqual(row['error'].code, 'err.dsh_db_runtime')

    def test_export_contains_evidence_and_failure_is_not_hidden(self):
        with patch.object(registry._ADAPTERS['codex'],'read',side_effect=ValueError('fixture failure')):
            result=health.report()
        self.assertFalse(result['ok'])
        with tempfile.TemporaryDirectory() as root:
            health.export(result,root)
            self.assertIn('fixture failure',(Path(root)/'index.html').read_text(encoding='utf-8'))
            self.assertEqual(json.loads((Path(root)/'health.json').read_text(encoding='utf-8'))['ok'],False)
