"""Tenant job is unprivileged and keeps passwords out of argv and logs."""
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'roles/uye_deploy/files/uye-postgres-provision'
loader = importlib.machinery.SourceFileLoader('uye_postgres_provision', str(SCRIPT))
spec = importlib.util.spec_from_loader(loader.name, loader)
module = importlib.util.module_from_spec(spec)
loader.exec_module(module)


class ProvisionTest(unittest.TestCase):
    def test_psql_arguments_never_contain_password(self):
        password = 'a' * 64
        with patch.object(module.subprocess, 'run') as command:
            command.return_value.returncode = 0
            command.return_value.stdout = '1\n'
            module.psql(['-At', '-c', 'SELECT 1'], {'PATH': '/usr/bin:/bin', 'PGPASSWORD': password})
        argv = command.call_args.args[0]
        self.assertNotIn(password, ' '.join(argv))
        self.assertEqual(command.call_args.kwargs['env']['PGPASSWORD'], password)
        self.assertEqual(command.call_args.kwargs['stderr'], module.subprocess.DEVNULL)

    def test_one_tenant_failure_is_blocking(self):
        with patch.object(module.subprocess, 'run') as command:
            command.return_value.returncode = 1
            command.return_value.stdout = ''
            with self.assertRaisesRegex(ValueError, 'psql failed'):
                module.psql(['-f', '/etc/uye-deploy/postgres/tenant.sql'], {'PATH': '/usr/bin:/bin'})

    def test_descriptor_rejects_command_substitution(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'billing.conf'
            path.write_text('EXTENSIONS="$(id)"\n')
            with patch.object(Path, 'stat') as stat:
                stat.return_value.st_uid = 0
                stat.return_value.st_mode = 0o100644
                with self.assertRaisesRegex(ValueError, 'invalid tenant descriptor'):
                    module.descriptor(path)


if __name__ == '__main__':
    unittest.main()
