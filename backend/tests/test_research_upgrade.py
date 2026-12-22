"""Upgrade safety boundaries; no database or external process is used."""
from backend.tests.private_file_checks import assert_private_file
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url

from backend.utils import research_dual_path_schema as upgrade


class ResearchUpgradeTests(TestCase):
    def report(self):
        return {'target': {'database': 'quant_test', 'schema': 'public'},
                'counts': {'strategies': 2}, 'active_work': {'backtest_jobs': 0},
                'active_worker_locks': []}

    def test_wrong_target_or_active_work_prevents_backup_and_mutation(self):
        for changed in ({'database': 'another_database'}, {'work': 1}, {'worker': 761840395}):
            report = self.report()
            if 'database' in changed:
                report['target']['database'] = changed['database']
            if 'work' in changed:
                report['active_work']['backtest_jobs'] = changed['work']
            if 'worker' in changed:
                report['active_worker_locks'] = [changed['worker']]
            connection = Mock()
            with self.subTest(changed=changed), patch.object(upgrade, 'preflight', return_value=report), \
                    patch.object(upgrade, 'backup') as backup:
                with self.assertRaises(RuntimeError):
                    upgrade.apply(connection, expected_database='quant_test', expected_schema='public', backup_path='/unused')
                backup.assert_not_called()
                connection.execute.assert_not_called()

    def test_failed_backup_prevents_schema_execution(self):
        connection = Mock()
        connection.scalar.return_value = True
        with patch.object(upgrade, 'preflight', return_value=self.report()), \
                patch.object(upgrade, 'inspect') as inspector, \
                patch.object(upgrade, 'backup', side_effect=RuntimeError('backup failed')), \
                patch.object(upgrade, 'ddl') as ddl:
            inspector.return_value.get_table_names.return_value = ['strategies']
            with self.assertRaisesRegex(RuntimeError, 'backup failed'):
                upgrade.apply(connection, expected_database='quant_test', expected_schema='public', backup_path='/unused')
            ddl.assert_not_called()

    def test_backup_is_private_checked_and_keeps_credentials_out_of_arguments(self):
        connection = SimpleNamespace(dialect=postgresql.dialect(),
            engine=SimpleNamespace(url=make_url('postgresql+psycopg://user:fixture-secret@localhost/quant_test')))
        calls = []

        def command(args, **kwargs):
            calls.append((args, kwargs))
            if args[0] == '/tools/pg_dump':
                kwargs['stdout'].write(b'fixture archive')
            return SimpleNamespace(returncode=0)

        with TemporaryDirectory() as directory, patch.object(upgrade.shutil, 'which', side_effect=lambda name: '/tools/' + name), \
                patch.object(upgrade.subprocess, 'run', side_effect=command):
            destination = Path(directory) / 'backup.dump'
            result = upgrade.backup(connection, self.report(), destination)
            self.assertEqual(result['sha256'], hashlib.sha256(b'fixture archive').hexdigest())

            manifest = destination.with_suffix('.dump.json')
            for file in (destination, manifest):
                assert_private_file(self, file)
            self.assertEqual(json.loads(manifest.read_text()), result)
            self.assertEqual(calls[1][0], ['/tools/pg_restore', '--list', str(destination.resolve())])
            self.assertNotIn('fixture-secret', str([args for args, _ in calls]))
            self.assertEqual(calls[0][1]['env']['PGDATABASE'], 'quant_test')
            self.assertNotIn('fixture-secret', manifest.read_text())
            with self.assertRaises(FileExistsError):
                upgrade.backup(connection, self.report(), destination)

    def test_reviewed_sql_matches_the_explicit_upgrade(self):
        expected = Path(upgrade.__file__).with_name('research_dual_path.sql').read_text()
        self.assertEqual(expected, upgrade.ddl())
        self.assertTrue(upgrade.RuntimeArtifact.__table__.c.expires_at.nullable)
        self.assertIn('ALTER TABLE research_runtime_artifacts ALTER COLUMN expires_at DROP NOT NULL;', expected)
