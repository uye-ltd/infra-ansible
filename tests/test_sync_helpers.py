"""User sync helpers: strict parsers, and passwords only on stdin of `docker exec -i`."""
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

FILES = Path(__file__).resolve().parents[1] / 'roles/uye_deploy/files'
PASSWORD = 'a' * 64
OTHER = 'b' * 64


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace('-', '_'), str(FILES / name))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


mongo = load('uye-mongodb-sync')
rabbit = load('uye-rabbitmq-sync')

GO_WORKER = """# comment
USER_TAGS=

USER_VHOST=/
USER_CONFIGURE='^(tasks|tasks\\.dlq)$'
USER_WRITE='^(tasks|tasks\\.dlx|tasks\\.dlq)$'  # trailing comment
USER_READ='^(tasks|tasks\\.dlq)$'
"""


class Completed:
    def __init__(self, stdout='', returncode=0):
        self.stdout, self.returncode, self.stderr = stdout, returncode, ''


class TempFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def write(self, name, text, mode=0o600):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(path, mode)
        return path


class RabbitDescriptorTest(unittest.TestCase):
    def test_valid_descriptor(self):
        self.assertEqual(rabbit.parse_descriptor('go-worker', GO_WORKER), {
            'name': 'go-worker', 'tags': [], 'vhost': '/',
            'configure': '^(tasks|tasks\\.dlq)$', 'write': '^(tasks|tasks\\.dlx|tasks\\.dlq)$',
            'read': '^(tasks|tasks\\.dlq)$'})

    def test_defaults_and_tags(self):
        item = rabbit.parse_descriptor('app', "USER_TAGS='monitoring,management'\n")
        self.assertEqual(item['tags'], ['monitoring', 'management'])
        self.assertEqual((item['vhost'], item['configure'], item['write'], item['read']), ('/', '', '', ''))

    def test_rejected_lines(self):
        cases = {
            'unknown key': 'VAULT_PATH=rabbitmq/apps/go-worker\n',
            'command substitution': 'USER_READ=$(id)\n',
            'backticks': 'USER_READ=`id`\n',
            'double quotes': 'USER_READ="^x$"\n',
            'unterminated quote': "USER_READ='^x$\n",
            'embedded quote': "USER_READ='a'b'\n",
            'chained command': "USER_READ='x'; touch /tmp/p\n",
            'export': 'export USER_READ=x\n',
            'spaces around equals': 'USER_READ = x\n',
            'duplicate key': 'USER_READ=a\nUSER_READ=b\n',
            'lowercase key': 'user_read=x\n',
            'option-like regex': "USER_READ='-x'\n",
            'bad tag': "USER_TAGS='admin;rm'\n",
            'bad vhost': "USER_VHOST='a b'\n",
            'control character': "USER_READ='a\tb'\n",
        }
        for label, text in cases.items():
            with self.subTest(label), self.assertRaises(rabbit.SyncError):
                rabbit.parse_descriptor('app', text)

    def test_rejected_names(self):
        for name in ('App', '1app', 'app-', 'a b', '../x', ''):
            with self.subTest(name=name), self.assertRaises(rabbit.SyncError):
                rabbit.parse_descriptor(name, '')

    def test_env_key(self):
        self.assertEqual(rabbit.env_key('go-worker'), 'RABBITMQ_USER_GO_WORKER')


class RabbitSecretsTest(TempFiles):
    def setUp(self):
        super().setUp()
        trusted = patch.object(rabbit, 'trusted_file')
        trusted.start()
        self.addCleanup(trusted.stop)

    def test_env_parser(self):
        path = self.write('rabbitmq.env', f'# c\nRABBITMQ_ADMIN_USER=admin\nRABBITMQ_ADMIN_PASSWORD={PASSWORD}\n')
        self.assertEqual(rabbit.read_env(path)['RABBITMQ_ADMIN_PASSWORD'], PASSWORD)
        for text in (f'A={PASSWORD}\nA={PASSWORD}\n', 'export A=1\n', 'a=1\n', 'A = 1\n'):
            with self.subTest(text=text), self.assertRaises(rabbit.SyncError):
                rabbit.read_env(self.write('bad.env', text))

    def test_secret_file_must_be_private(self):
        path = self.write('rabbitmq.env', f'RABBITMQ_ADMIN_USER=admin\nRABBITMQ_ADMIN_PASSWORD={PASSWORD}\n', 0o640)
        with self.assertRaisesRegex(rabbit.SyncError, 'readable by others'):
            rabbit.read_env(path)

    def test_admin_credentials_are_validated(self):
        for text in ('RABBITMQ_ADMIN_USER=admin\nRABBITMQ_ADMIN_PASSWORD=short\n',
                     f'RABBITMQ_ADMIN_USER=bad name\nRABBITMQ_ADMIN_PASSWORD={PASSWORD}\n',
                     f'RABBITMQ_ADMIN_PASSWORD={PASSWORD}\n'):
            with self.subTest(text=text), patch.object(rabbit, 'ADMIN_ENV', self.write('rabbitmq.env', text)):
                with self.assertRaises(rabbit.SyncError):
                    rabbit.admin_credentials()

    def test_plan_skips_missing_and_rejects_invalid(self):
        items = [rabbit.parse_descriptor('a', ''), rabbit.parse_descriptor('b', '')]
        ready, skipped = rabbit.plan(items, {'RABBITMQ_USER_A': PASSWORD}, 'admin')
        self.assertEqual([item['name'] for item, _ in ready], ['a'])
        self.assertEqual(skipped, ['b'])
        with self.assertRaisesRegex(rabbit.SyncError, 'invalid password'):
            rabbit.plan(items[:1], {'RABBITMQ_USER_A': 'x'}, 'admin')
        with self.assertRaisesRegex(rabbit.SyncError, 'administrator'):
            rabbit.plan([rabbit.parse_descriptor('admin', '')], {}, 'admin')


class RabbitBrokerTest(TempFiles):
    def run_main(self, existing):
        users = self.root / 'users'
        self.write('users/go-worker.user', GO_WORKER, 0o644)
        self.write('users/no-secret.user', '', 0o644)
        admin = self.write('rabbitmq.env', f'RABBITMQ_ADMIN_USER=admin\nRABBITMQ_ADMIN_PASSWORD={PASSWORD}\n')
        apps = self.write('rabbitmq-users.env', f'RABBITMQ_USER_GO_WORKER={OTHER}\n')
        calls = []

        def docker(argv, **kwargs):
            calls.append((argv, kwargs))
            if argv[1] == 'ps':
                return Completed('cid\n')
            if 'list_users' in argv:
                return Completed(json.dumps([{'user': name, 'tags': []} for name in existing]))
            return Completed()

        with patch.object(rabbit, 'USERS', users), patch.object(rabbit, 'ADMIN_ENV', admin), \
             patch.object(rabbit, 'USERS_ENV', apps), patch.object(rabbit, 'trusted_file'), \
             patch.object(rabbit.subprocess, 'run', side_effect=docker):
            with self.assertRaisesRegex(rabbit.SyncError, 'no password for: no-secret'):
                rabbit.main()
        return calls

    def test_plaintext_passwords_never_leave_the_helper(self):
        calls = self.run_main(existing=['admin'])
        for argv, kwargs in calls:
            for secret in (PASSWORD, OTHER):
                self.assertNotIn(secret, ' '.join(argv))
                self.assertNotIn(secret, kwargs.get('input') or '')
            self.assertNotIn('-e', argv)
            self.assertEqual(kwargs['env'], rabbit.ENV)
        documents = [json.loads(kwargs['input']) for argv, kwargs in calls if kwargs.get('input')]
        self.assertEqual(len(documents), 1)
        users = {u['name']: u for u in documents[0]['users']}
        self.assertEqual(users['admin']['password_hash'], rabbit.password_hash('admin', PASSWORD))
        self.assertEqual(users['go-worker']['password_hash'], rabbit.password_hash('go-worker', OTHER))
        self.assertEqual({u['hashing_algorithm'] for u in users.values()}, {'rabbit_password_hashing_sha256'})

    def test_password_hash_is_rabbitmq_sha256_and_stable(self):
        import base64
        import hashlib
        raw = base64.b64decode(rabbit.password_hash('go-worker', OTHER))
        self.assertEqual(raw[4:], hashlib.sha256(raw[:4] + OTHER.encode()).digest())
        self.assertEqual(rabbit.password_hash('go-worker', OTHER), rabbit.password_hash('go-worker', OTHER))
        self.assertNotEqual(rabbit.password_hash('go-worker', OTHER), rabbit.password_hash('other', OTHER))

    def test_commands_write_import_and_remove_definitions(self):
        calls = self.run_main(existing=[])
        execs = [argv[2:] for argv, _ in calls if argv[1] == 'exec']
        path = '/tmp/uye-definitions.json'
        self.assertEqual(execs, [
            ['-i', 'cid', 'timeout', '90', 'rabbitmqctl', '-q', 'await_startup'],
            ['-i', 'cid', 'sh', '-c', f'umask 077; cat > {path}'],
            ['-i', 'cid', 'timeout', '90', 'rabbitmqctl', '-q', 'import_definitions', path,
             '--format', 'json', '--skip-if-unchanged'],
            ['cid', 'rm', '-f', path],
        ])
        document = json.loads(next(kwargs['input'] for argv, kwargs in calls if kwargs.get('input')))
        self.assertEqual(document['permissions'], [
            {'user': 'admin', 'vhost': '/', 'configure': '.*', 'write': '.*', 'read': '.*'},
            {'user': 'go-worker', 'vhost': '/', 'configure': '^(tasks|tasks\\.dlq)$',
             'write': '^(tasks|tasks\\.dlx|tasks\\.dlq)$', 'read': '^(tasks|tasks\\.dlq)$'},
        ])
        self.assertEqual({u['name']: u['tags'] for u in document['users']},
                         {'admin': ['administrator'], 'go-worker': []})
        ps = calls[0][0]
        self.assertIn('label=com.docker.compose.project=infra-rabbitmq', ps)
        self.assertIn('label=com.docker.compose.service=rabbitmq', ps)

    def test_requires_exactly_one_running_container(self):
        for output in ('', 'a\nb\n'):
            with self.subTest(output=output), \
                 patch.object(rabbit.subprocess, 'run', return_value=Completed(output)):
                with self.assertRaisesRegex(rabbit.SyncError, 'exactly one'):
                    rabbit.container()


class MongoSpecTest(TempFiles):
    def setUp(self):
        super().setUp()
        trusted = patch.object(mongo, 'trusted_file')
        trusted.start()
        self.addCleanup(trusted.stop)

    def spec(self, name, value):
        return self.write(f'users/{name}.json', json.dumps(value) if not isinstance(value, str) else value, 0o644)

    def test_valid_spec(self):
        value = {'user': 'orders-api', 'db': 'orders', 'roles': [{'role': 'readWrite', 'db': 'orders'}, 'read']}
        self.assertEqual(mongo.parse_spec(self.spec('orders-api', value)), value)

    def test_rejected_specs(self):
        cases = {
            'name mismatch': ('orders-api', {'user': 'other', 'db': 'orders', 'roles': []}),
            'missing db': ('a', {'user': 'a', 'roles': []}),
            'missing roles': ('a', {'user': 'a', 'db': 'x'}),
            'extra field': ('a', {'user': 'a', 'db': 'x', 'roles': [], 'pwd': 'p'}),
            'roles not list': ('a', {'user': 'a', 'db': 'x', 'roles': 'readWrite'}),
            'role extra key': ('a', {'user': 'a', 'db': 'x', 'roles': [{'role': 'r', 'db': 'x', 'x': 1}]}),
            'role injection': ('a', {'user': 'a', 'db': 'x', 'roles': ["r'); db.dropDatabase(); ('"]}),
            'bad db': ('a', {'user': 'a', 'db': 'x.y', 'roles': []}),
            'invalid json': ('a', '{'),
            'not object': ('a', '[]'),
        }
        for label, (name, value) in cases.items():
            with self.subTest(label), self.assertRaises(mongo.SyncError):
                mongo.parse_spec(self.spec(name, value))

    def test_env_key(self):
        self.assertEqual(mongo.env_key('orders-api'), 'MONGO_USER_ORDERS_API')

    def test_plan_and_script(self):
        specs = [{'user': 'a', 'db': 'x', 'roles': ['read']}, {'user': 'b', 'db': 'x', 'roles': []}]
        ready, skipped = mongo.plan(specs, {'MONGO_USER_A': OTHER})
        self.assertEqual(skipped, ['b'])
        script = mongo.script(('root', PASSWORD), ready)
        self.assertTrue(script.startswith(f'db.getSiblingDB(\'admin\').auth("root", "{PASSWORD}");'))
        payload = json.loads(script.split('const users = ', 1)[1].split(';\n', 1)[0])
        self.assertEqual(payload, [{'user': 'a', 'db': 'x', 'roles': ['read'], 'pwd': OTHER}])
        self.assertNotIn('dropUser', script)
        with self.assertRaisesRegex(mongo.SyncError, 'invalid password'):
            mongo.plan(specs[:1], {'MONGO_USER_A': 'x'})

    def test_root_credentials_are_validated(self):
        for text in ('MONGO_ROOT_USERNAME=root\nMONGO_ROOT_PASSWORD=x\n', f'MONGO_ROOT_PASSWORD={PASSWORD}\n'):
            with self.subTest(text=text), patch.object(mongo, 'ROOT_ENV', self.write('mongodb.env', text)):
                with self.assertRaises(mongo.SyncError):
                    mongo.root_credentials()

    def test_main_uses_stdin_and_reports_skipped(self):
        self.spec('a', {'user': 'a', 'db': 'x', 'roles': []})
        self.spec('b', {'user': 'b', 'db': 'x', 'roles': []})
        root = self.write('mongodb.env', f'MONGO_ROOT_USERNAME=root\nMONGO_ROOT_PASSWORD={PASSWORD}\n')
        users = self.write('mongodb-users.env', f'MONGO_USER_A={OTHER}\n')
        calls = []

        def docker(argv, **kwargs):
            calls.append((argv, kwargs))
            return Completed('cid\n' if argv[1] == 'ps' else 'created: a@x\n')

        with patch.object(mongo, 'USERS', self.root / 'users'), patch.object(mongo, 'ROOT_ENV', root), \
             patch.object(mongo, 'USERS_ENV', users), patch.object(mongo.subprocess, 'run', side_effect=docker):
            with self.assertRaisesRegex(mongo.SyncError, 'no password for: b'):
                mongo.main()
        exec_argv, exec_kwargs = calls[1]
        self.assertEqual(exec_argv, ['docker', 'exec', '-i', 'cid', 'mongosh', '--quiet', '--file', '/dev/stdin'])
        self.assertIn(OTHER, exec_kwargs['input'])
        self.assertIn(PASSWORD, exec_kwargs['input'])
        for argv, kwargs in calls:
            self.assertNotIn(PASSWORD, ' '.join(argv))
            self.assertNotIn(OTHER, ' '.join(argv))
            self.assertEqual(kwargs['env'], mongo.ENV)
        self.assertIn('label=com.docker.compose.service=mongodb', calls[0][0])

    def test_no_specs_is_a_no_op(self):
        with patch.object(mongo, 'USERS', self.root / 'missing'), patch.object(mongo.subprocess, 'run') as command:
            self.assertEqual(mongo.main(), 0)
        command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
